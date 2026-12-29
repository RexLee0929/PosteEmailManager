import hashlib
import json
import os
import re
import secrets
import time
from collections import OrderedDict
from concurrent.futures import Future
from functools import lru_cache
from threading import Lock

from flask import g, request
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

import database_transfer
import store
from language import tr
from poste import Problem


@lru_cache(maxsize=1)
def _redis():
    if not store.REDIS_URL.startswith(('redis://', 'rediss://')):
        raise ValueError('PEM_REDIS_URL')
    return Redis.from_url(store.REDIS_URL, socket_connect_timeout=2, socket_timeout=2,
                          retry=Retry(NoBackoff(), 0), max_connections=12)


def _online():
    try:
        return bool(store.REDIS_URL and _redis().ping())
    except Exception:
        return False


def options(db):
    return store.storage_settings(db)[0]


def start():
    with store.Session() as db:
        if options(db)['redisEnabled'] and not _online():
            raise SystemExit('无法连接限流服务，请检查 PEM_REDIS_URL 和 Redis 状态')


def throttle(ip, public):
    try:
        enabled = store.storage_overrides['redisEnabled']
        if enabled is None and store.REDIS_URL:
            with store.Session() as db:
                enabled = options(db)['redisEnabled']
        if not enabled:
            return False
        key = 'pem:rate:' + store.digest(public + '|' + ip)
        with _redis().pipeline() as pipe:
            count, _ = pipe.incr(key).expire(key, 60, nx=True).execute()
    except Exception:
        raise Problem(tr('请求限流服务不可用', 'Rate limiting is unavailable'), 503) from None
    if count > 45:
        raise Problem('请求频繁，请稍后再试', 429)
    return True


def _mysql_url():
    if store.engine.dialect.name == 'mysql':
        return store.engine.url
    return os.getenv('PEM_MYSQL_URL')


def _test(backend):
    if backend not in ('redis', 'mysql'):
        raise Problem(tr('请选择 Redis 或 MySQL。', 'Choose Redis or MySQL.'))
    if not (store.REDIS_URL if backend == 'redis' else _mysql_url()):
        raise Problem(tr('请先在服务器配置连接地址。', 'Configure the connection on the server first.'))
    try:
        if backend == 'redis':
            version = _redis().info('server')['redis_version']
        else:
            migrating = store.engine.dialect.name == 'sqlite'
            url = database_transfer.target_url() if migrating else store.engine.url
            engine = create_engine(url, poolclass=NullPool, hide_parameters=True,
                                   connect_args=dict(connect_timeout=3, read_timeout=3, write_timeout=3))
            with engine.connect() as conn:
                version = conn.exec_driver_sql('SELECT VERSION()').scalar_one()
                if migrating:
                    if conn.exec_driver_sql('SELECT DATABASE()').scalar_one() != url.database:
                        raise ValueError
                    if conn.exec_driver_sql('SHOW FULL TABLES').first() is not None:
                        raise Problem(tr('目标 MySQL 库已有表或视图，请使用新空库。',
                                         'MySQL contains tables or views. Use a new empty database.'), 409)
        match = re.match(r'\d{1,5}(?:\.\d{1,5}){1,3}', version)
        return dict(ok=True, version=match.group())
    except Problem:
        raise
    except (Exception, SystemExit):
        raise Problem(tr('连接测试失败，请检查服务器配置和服务状态。',
                         'Connection test failed. Check server settings and service status.'), 503) from None


def _switch(cancel):
    if store.backend or store.engine.dialect.name != 'sqlite' or store.pending_file.exists() != cancel:
        raise Problem(tr('数据库状态已变化或由服务器锁定，请刷新。',
                         'Database changed or locked by the server. Refresh the settings.'), 409)
    if not cancel:
        _test('mysql')
    try:
        with store.Session.begin() as db:
            store.log(db, g.ip, '取消 MySQL 切换 / Cancel MySQL switch' if cancel else '安排 MySQL 切换 / Schedule MySQL switch')
        if cancel:
            store.pending_file.unlink()
        else:
            database_transfer.schedule()
    except (Exception, SystemExit):
        raise Problem(tr('请检查源库、管理后台初始化状态及 PEM_DATA 写权限。',
                         'Check the source database, console setup and PEM_DATA write access.'), 503) from None


def _status():
    with store.Session() as db:
        settings, source, _ = store.storage_settings(db)
    return dict(database=store.engine.dialect.name, mysqlConfigured=bool(_mysql_url()),
                mysqlPending=store.pending_file.exists(), databaseManaged=bool(store.backend),
                redisConfigured=bool(store.REDIS_URL), redisOnline=_online(),
                redisManaged=store.storage_overrides['redisEnabled'] is not None,
                cacheManaged=store.storage_overrides['cacheEnabled'] is not None,
                readCacheManaged=store.storage_overrides['readCacheSeconds'] is not None,
                settingsSource=source, redisCacheHits=_hits, redisCacheMisses=_misses, **settings)


def _save(changes):
    if not changes or changes.keys() - store.storage_overrides.keys():
        raise Problem(tr('存储选项无效。', 'Invalid storage options.'))
    for name, value in changes.items():
        if store.storage_overrides[name] is not None:
            raise Problem(tr('该选项由服务器管理。', 'This option is managed by the server.'), 409)
        if name == 'readCacheSeconds':
            if type(value) is not int or not 0 <= value <= 600:
                raise Problem(tr('缓存时间须为 0–600 秒的整数。', 'Cache lifetime must be an integer from 0 to 600.'))
        elif type(value) is not bool:
            raise Problem('选项格式不正确')
    if 'redisEnabled' in changes and not store.REDIS_URL:
        raise Problem(tr('请先在服务器配置 Redis。', 'Configure Redis on the server first.'))
    if changes.get('redisEnabled') is False and store.storage_overrides['cacheEnabled'] is None:
        changes.setdefault('cacheEnabled', False)
    with store.Session.begin() as db:
        if changes.get('cacheEnabled') and not changes.get('redisEnabled', options(db)['redisEnabled']):
            raise Problem(tr('请先启用 Redis。', 'Enable Redis first.'))
        if (changes.get('redisEnabled') or changes.get('cacheEnabled')) and not _online():
            raise Problem(tr('Redis 连接失败，设置未保存。', 'Redis connection failed. Settings were not saved.'), 503)
        for name, value in changes.items():
            raw = str(value) if name == 'readCacheSeconds' else ('on' if value else 'off')
            store.console_save(db, name, raw)
        store.console_save(db, 'cacheEpoch', secrets.token_hex(12))
        store.log(db, g.ip, '修改存储设置 / Updated storage settings', ', '.join(changes))
    with _lock:
        _memory.clear()
        _pending.clear()


def register(app, fresh, lock):
    @app.route('/api/storage', methods=['GET', 'POST'])
    def storage():
        if request.method == 'POST':
            body = g.body.copy()
            action = body.pop('action', None)
            if action == 'test' and body.keys() == {'backend'}:
                return _test(body['backend'])
            if action in ('scheduleMySQL', 'cancelMySQL') and body.keys() == {'confirm'} and body['confirm'] is True:
                fresh()
                with lock:
                    _switch(action == 'cancelMySQL')
                return _status()
            if action != 'save':
                raise Problem(tr('存储操作无效。', 'Invalid storage action.'))
            fresh()
            with lock:
                _save(body)
        return _status()


_instance = hashlib.sha256(b'pem:cache:' + store.key_file.read_bytes()).hexdigest()[:32]
_lock = Lock()
_memory = OrderedDict()
_pending = {}
_dirty = {}
_hits = _misses = 0
_sensitive = re.compile(r'password|passwd|secret|token|credential|privatekey|apikey|authorization|cookie|^pass$|^auth$|^pwd$', re.I)


def _safe(value):
    if isinstance(value, dict):
        return all((k == 'password_blocked' and (v is None or type(v) is bool)) or
                   (not _sensitive.search(re.sub('[^a-zA-Z]', '', str(k))) and _safe(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return all(_safe(item) for item in value)
    return True


def _site_key(site):
    return 'pem:cache:' + _instance + ':' + store.digest(site)


def invalidate(site):
    with _lock:
        for table in (_memory, _pending):
            for key in list(table):
                if key[0] == site:
                    del table[key]
        if store.REDIS_URL:
            _dirty[site] = secrets.token_hex(16)
    if store.REDIS_URL:
        try:
            with store.Session() as db:
                if options(db)['cacheEnabled']:
                    _generation(site)
        except Exception:
            pass


def _generation(site):
    prefix = _site_key(site)
    client = _redis()
    with _lock:
        dirty = _dirty.get(site)
    if dirty:
        client.set(prefix, secrets.token_hex(16), ex=1200)
        with _lock:
            if _dirty.get(site) == dirty:
                del _dirty[site]
    generation = client.get(prefix)
    if generation is None:
        client.set(prefix, secrets.token_hex(16), nx=True, ex=1200)
        generation = client.get(prefix)
    if not generation:
        raise ValueError
    return prefix + ':' + generation.decode('ascii')


def _read_shared(site, identity, ttl, refresh):
    global _hits, _misses
    try:
        name = _generation(site) + ':' + identity
        if refresh:
            return name, None
        token = _redis().get(name)
    except Exception:
        return None, None
    raw = None
    if token:
        try:
            bound, data = store.cipher.decrypt(token, ttl=ttl).split(b'\n', 1)
            if bound == name.encode():
                json.loads(data)
                raw = data
        except Exception:
            pass
    with _lock:
        if raw is None:
            _misses += 1
        else:
            _hits += 1
    return name, raw


def _load(index, load, ttl, refresh, shared, future):
    name = None
    if shared:
        name, raw = _read_shared(index[0], index[1], ttl, refresh)
        if raw is not None:
            return raw
    if not name and not refresh:
        with _lock:
            item = _memory.get(index)
            if item and item[0] > time.monotonic():
                _memory.move_to_end(index)
                return item[1]
    result = load()
    raw = json.dumps(result, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > 1024 * 1024 or not _safe(result):
        return raw
    with _lock:
        if _pending.get(index, (None,))[0] is not future:
            return raw
        _memory[index] = time.monotonic() + ttl, raw
        _memory.move_to_end(index)
        if len(_memory) > 128:
            _memory.popitem(last=False)
    if name:
        try:
            _redis().set(name, store.cipher.encrypt(name.encode() + b'\n' + raw), ex=ttl)
        except Exception:
            pass
    return raw


def cached(site, key, load, ttl, refresh=False):
    if ttl <= 0:
        return load()
    shared, epoch = False, ''
    if store.REDIS_URL:
        with store.Session() as db:
            settings, _, epoch = store.storage_settings(db)
        shared = settings['cacheEnabled']
    identity = store.digest(json.dumps([epoch, ttl, key], sort_keys=True, separators=(',', ':')))
    index = site, identity
    with _lock:
        future, refreshing = _pending.get(index, (None, False))
        leader = future is None or (refresh and not refreshing)
        if leader:
            future = Future()
            _pending[index] = future, refresh
    if leader:
        try:
            future.set_result(_load(index, load, ttl, refresh, shared, future))
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with _lock:
                if _pending.get(index, (None,))[0] is future:
                    del _pending[index]
    return json.loads(future.result())
