import hashlib
import json
import re
import secrets
import socket
import ssl
import time
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import contextmanager
from threading import Lock
from types import SimpleNamespace

from flask import g, request
from pymysql import MySQLError
from pymysql.constants import CR, ER
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

import database_transfer
import storage_connections as connections
import store
from language import tr
from poste import Problem
from system_logs import observe_redis, record as system_event


_pool_lock = Lock()
_pool = None


def _close_pool(entry):
    try:
        entry.client.close()
    except Exception:
        pass


def _replace_pool(entry):
    global _pool
    old, _pool = _pool, entry
    if old and not old.users:
        _close_pool(old)


@contextmanager
def _use_redis():
    with _pool_lock:
        with store.Session() as db:
            settings, _, epoch, token = store.storage_snapshot(db)
        key = ('server', '') if store.REDIS_URL else ('web', token)
        if not settings['redisEnabled'] or not (store.REDIS_URL or token):
            if _pool:
                _replace_pool(None)
        elif not _pool or _pool.key != key:
            try:
                _replace_pool(SimpleNamespace(key=key, client=observe_redis(connections.redis_client(token)), users=0))
            except Exception:
                _replace_pool(None)
        entry = _pool
        if entry:
            entry.users += 1
    try:
        yield entry.client if entry else None, settings, epoch
    finally:
        if entry:
            with _pool_lock:
                entry.users -= 1
                if entry is not _pool and not entry.users:
                    _close_pool(entry)


def options(db):
    return store.storage_settings(db)[0]


def _redis_check(client, cache):
    key = 'pem:rate:' + secrets.token_hex(32)
    if not client or not client.ping():
        raise ValueError
    with client.pipeline() as pipe:
        if pipe.incr(key).expire(key, 60, nx=True).execute() != [1, True]:
            raise ValueError
    if cache:
        key = 'pem:cache:' + _instance + ':' + secrets.token_hex(32)
        value = secrets.token_bytes(16)
        if not client.set(key, value, ex=30) or client.get(key) != value:
            raise ValueError


def start():
    try:
        with _use_redis() as (client, settings, _):
            if settings['redisEnabled']:
                _redis_check(client, settings['cacheEnabled'])
    except Exception:
        system_event('redis', 'redis_probe', 'connection_error')
        raise SystemExit('无法连接 Redis 限流或缓存服务，请检查连接配置、权限和服务状态。') from None


def throttle(ip, public):
    try:
        with _use_redis() as (client, settings, _):
            if not settings['redisEnabled']:
                return False
            key = 'pem:rate:' + store.digest(public + '|' + ip)
            with client.pipeline() as pipe:
                count, _ = pipe.incr(key).expire(key, 60, nx=True).execute()
    except Exception as exc:
        if isinstance(exc, RedisError):
            system_event('redis', 'redis_limiter', 'operation_error')
        if request.endpoint in ('storage', 'login', 'verify_session', 'options', 'finish'):
            return False
        raise Problem(tr('请求限流服务不可用', 'Rate limiting is unavailable'), 503) from None
    if count > 45:
        raise Problem('请求频繁，请稍后再试', 429)
    return True


def _mysql_probe(url=None):
    engine = store.engine if url is None else database_transfer.target_engine(
        url, poolclass=NullPool, connect_args=dict(connect_timeout=3, read_timeout=3, write_timeout=3))
    try:
        with engine.connect() as conn:
            version = conn.exec_driver_sql('SELECT VERSION()').scalar_one()
            if url is not None:
                if conn.exec_driver_sql('SELECT DATABASE()').scalar_one() != url.database:
                    raise Problem(tr('MySQL 实际选中的库名与填写值不一致，请按服务器显示的库名原样填写，核对大小写。',
                                     'MySQL selected a different database name. Use the exact name and letter case reported by the server.'), 503)
                if conn.exec_driver_sql('SHOW FULL TABLES').first() is not None:
                    raise Problem(tr('目标 MySQL 库已有表或视图，请使用新空库。',
                                     'MySQL contains tables or views. Use a new empty database.'), 409)
        return version
    finally:
        if url is not None:
            engine.dispose()


def _connection_failed(backend):
    return Problem(tr(f'{backend} 连接测试失败，请检查连接配置、权限和服务状态。',
                      f'{backend} connection check failed. Check the settings, permissions and service status.'), 503)


def _mysql_connection_failed(exc):
    error = exc.orig if isinstance(exc, DBAPIError) else exc
    code = error.args[0] if isinstance(error, MySQLError) and error.args and type(error.args[0]) is int else None
    original = getattr(error, 'original_exception', None) if isinstance(error, MySQLError) else None
    if (isinstance(error, ssl.SSLError) or isinstance(original, ssl.SSLError) or
            (code == CR.CR_SERVER_LOST and isinstance(error.__context__, ssl.SSLError)) or
            code in (CR.CR_SSL_CONNECTION_ERROR, 3159)):
        message = tr('MySQL TLS 连接失败。请核对服务端 TLS 要求、证书信任及证书名称是否匹配填写的主机。',
                     'MySQL TLS connection failed. Check server TLS requirements, certificate trust and whether the host matches the certificate.')
    elif isinstance(error, socket.gaierror) or isinstance(original, socket.gaierror) or code == CR.CR_UNKNOWN_HOST:
        message = tr('无法解析 MySQL 主机。请从应用容器检查 DNS；使用服务名时，确认两个容器共享 Docker 网络。',
                     'Cannot resolve the MySQL host. Check DNS from the application container. If using a service name, verify both containers share a Docker network.')
    elif (isinstance(error, (ConnectionError, TimeoutError)) or
          code in (ER.BAD_HOST_ERROR, CR.CR_CONNECTION_ERROR, CR.CR_CONN_HOST_ERROR, CR.CR_SERVER_GONE_ERROR,
                   CR.CR_SERVER_LOST, CR.CR_SERVER_LOST_EXTENDED)):
        message = tr('无法连通 MySQL。请从应用容器检查 TCP 端口、MySQL 监听、防火墙和容器网络。',
                     'Cannot reach MySQL. From the application container, check the TCP port, MySQL listener, firewall and container network.')
    elif code in (ER.ACCESS_DENIED_ERROR, ER.HOST_IS_BLOCKED, ER.HOST_NOT_PRIVILEGED, ER.NOT_SUPPORTED_AUTH_MODE,
                  CR.CR_AUTH_PLUGIN_CANNOT_LOAD, CR.CR_AUTH_PLUGIN_ERR, 1524, 1698):
        message = tr('MySQL 拒绝认证。请核对账户大小写和密码，请 DBA 检查连接来源授权、认证插件及账户 TLS 要求。',
                     'MySQL rejected authentication. Check the exact account name and password; ask the DBA to check allowed client hosts, the authentication plugin and account TLS requirements.')
    elif code == ER.BAD_DB_ERROR:
        message = tr('MySQL 找不到指定数据库。请核对库名大小写，并请 DBA 确认目标库已创建。',
                     'MySQL could not find the specified database. Check the exact database name and case, and ask the DBA to confirm it exists.')
    elif code in (ER.DBACCESS_DENIED_ERROR, ER.TABLEACCESS_DENIED_ERROR, ER.COLUMNACCESS_DENIED_ERROR,
                  ER.SPECIFIC_ACCESS_DENIED_ERROR):
        message = tr('MySQL 拒绝访问目标库。请核对库名大小写，并请 DBA 检查目标库及迁移所需授权。',
                     'MySQL denied access to the target database. Check its exact name and case, and ask the DBA to verify the database and migration grants.')
    elif isinstance(exc, database_transfer.InvalidTargetCharset) or code in (
            ER.UNKNOWN_CHARACTER_SET, ER.COLLATION_CHARSET_MISMATCH, ER.UNKNOWN_COLLATION, CR.CR_CANT_READ_CHARSET):
        message = tr('MySQL 连接字符集或排序规则不兼容。请将连接字符集设为 utf8mb4，并核对服务端支持的排序规则。',
                     'The MySQL connection character set or collation is incompatible. Use utf8mb4 and check the collations supported by the server.')
    else:
        return _connection_failed('MySQL')
    return Problem(message, 503)


def _test(backend):
    if backend not in ('redis', 'mysql'):
        raise Problem(tr('请选择 Redis 或 MySQL。', 'Choose Redis or MySQL.'))
    try:
        if backend == 'redis':
            with store.Session() as db:
                settings, _, _, token = store.storage_snapshot(db)
            if not (token or store.REDIS_URL):
                raise Problem(tr('请先在 Redis 页面或服务器配置连接。', 'Configure a connection in the Redis tab or on the server.'))
            with connections.redis_client(token) as client:
                _redis_check(client, settings['cacheEnabled'])
                version = client.info('server')['redis_version']
        else:
            if store.engine.dialect.name == 'mysql':
                version = _mysql_probe()
            else:
                if not (store.MYSQL_URL or store.mysql_config_file.exists()):
                    raise Problem(tr('请先在 MySQL 页面或服务器配置连接。', 'Configure a connection in the MySQL tab or on the server.'))
                version = _mysql_probe(database_transfer.target_url())
        return dict(ok=True, version=re.match(r'\d{1,5}(?:\.\d{1,5}){1,3}', version).group())
    except Problem:
        raise
    except (Exception, SystemExit) as exc:
        raise (_connection_failed('Redis') if backend == 'redis' else _mysql_connection_failed(exc)) from None


def _switch(cancel):
    if store.backend or store.engine.dialect.name != 'sqlite' or store.pending_file.exists() != cancel or store.active_file.exists():
        raise Problem(tr('数据库状态已变化或由服务器锁定，请刷新。',
                         'Database changed or locked by the server. Refresh the settings.'), 409)
    if not cancel:
        try:
            url = database_transfer.target_url()
            _mysql_probe(url)
        except Problem:
            raise
        except (Exception, SystemExit) as exc:
            raise _mysql_connection_failed(exc) from None
    try:
        with store.Session.begin() as db:
            store.log(db, g.ip, '请求取消 MySQL 切换 / Request to cancel MySQL switch' if cancel else
                      '请求安排 MySQL 切换 / Request to schedule MySQL switch')
        if cancel:
            store.pending_file.unlink()
        else:
            database_transfer.schedule(url)
    except (Exception, SystemExit):
        raise Problem(tr('请检查源库、管理后台初始化状态及 PEM_DATA 写权限。',
                         'Check the source database, console setup and PEM_DATA write access.'), 503) from None


def _status():
    with store.Session() as db:
        settings, source, _, token = store.storage_snapshot(db)
    database = store.engine.dialect.name
    active, pending = database == 'mysql' or store.active_file.exists(), store.pending_file.exists()
    mysql_source = connections.mysql_source(active)
    redis_source = connections.source('PEM_REDIS_URL') if store.REDIS_URL else 'web' if token else 'default'
    result = dict(database=database, mysqlConfigured=bool(active or store.MYSQL_URL or store.mysql_config_file.exists()),
                  mysqlPending=pending,
                  databaseManaged=bool(store.backend), mysqlConnectionManaged=bool(store.backend or store.MYSQL_URL or
                       (active and mysql_source != 'web')), mysqlConnectionSource=mysql_source,
                  redisConfigured=redis_source != 'default', redisConnectionManaged=bool(store.REDIS_URL),
                  redisConnectionSource=redis_source, redisOnline=False,
                  redisManaged=store.storage_overrides['redisEnabled'] is not None,
                  cacheManaged=store.storage_overrides['cacheEnabled'] is not None,
                  readCacheManaged=store.storage_overrides['readCacheSeconds'] is not None,
                  settingsSource=source, redisCacheHits=_hits, redisCacheMisses=_misses, **settings)
    if settings['redisEnabled'] and result['redisConfigured']:
        try:
            with _use_redis() as (client, _, _):
                result['redisOnline'] = bool(client and client.ping())
        except Exception:
            system_event('redis', 'redis_probe', 'connection_error')
    if g.role == 'admin':
        for backend, selected in (('mysql', mysql_source), ('redis', redis_source)):
            if selected == 'web':
                try:
                    result[backend + 'Connection'] = connections.public_fields(backend, token)
                except Exception:
                    pass
    return result


def _clear_cache():
    with _lock:
        _memory.clear()
        _pending.clear()
        _dirty.clear()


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
    if changes.get('redisEnabled') is False and store.storage_overrides['cacheEnabled'] is None:
        changes.setdefault('cacheEnabled', False)
    with store.Session() as db:
        settings, _, _, token = store.storage_snapshot(db)
        cache = store.storage_overrides['cacheEnabled']
        if cache is None:
            cache = store.console_value(db, 'cacheEnabled') == 'on'
    enabled = changes.get('redisEnabled', settings['redisEnabled'])
    if changes.get('cacheEnabled') and not enabled:
        raise Problem(tr('请先启用 Redis。', 'Enable Redis first.'))
    if changes.get('redisEnabled') or changes.get('cacheEnabled'):
        if not (store.REDIS_URL or token):
            raise Problem(tr('请先配置 Redis 连接。', 'Configure the Redis connection first.'))
        try:
            with connections.redis_client(token) as client:
                _redis_check(client, changes.get('cacheEnabled', cache))
        except Exception:
            raise _connection_failed('Redis') from None
    with _pool_lock:
        with store.Session.begin() as db:
            for name, value in changes.items():
                raw = str(value) if name == 'readCacheSeconds' else ('on' if value else 'off')
                store.console_save(db, name, raw)
            store.console_save(db, 'cacheEpoch', secrets.token_hex(12))
            store.log(db, g.ip, '修改存储设置 / Updated storage settings', ', '.join(changes))
        if not enabled and _pool:
            _replace_pool(None)
        _clear_cache()


def _configure(backend, data):
    if backend not in ('mysql', 'redis'):
        raise Problem(tr('请选择 Redis 或 MySQL。', 'Choose Redis or MySQL.'))
    if backend == 'mysql' and (store.MYSQL_URL or store.backend or store.engine.dialect.name != 'sqlite' or
                               store.pending_file.exists() or store.active_file.exists()):
        raise Problem(tr('MySQL 已由服务器锁定、正在使用或等待迁移，不能更换连接。',
                         'MySQL is managed by the server, in use or awaiting migration. Its connection is locked.'), 409)
    if backend == 'redis' and store.REDIS_URL:
        raise Problem(tr('Redis 连接由服务器管理。', 'The Redis connection is managed by the server.'), 409)
    config = connections.parse(backend, data)
    raw = json.dumps(config, separators=(',', ':'))
    if backend == 'mysql':
        try:
            _mysql_probe(database_transfer.web_url(config))
        except Problem:
            raise
        except Exception as exc:
            raise _mysql_connection_failed(exc) from None
        with store.Session.begin() as db:
            store.log(db, g.ip, '请求更新 MySQL 连接 / Request to update MySQL connection')
        store.write_secret(store.mysql_config_file, raw)
    else:
        with store.Session() as db:
            settings = options(db)
        try:
            with connections.redis_client(config=config) as client:
                _redis_check(client, settings['cacheEnabled'])
        except Exception:
            raise _connection_failed('Redis') from None
        with _pool_lock:
            with store.Session.begin() as db:
                store.console_save(db, store.REDIS_CONNECTION, store.encrypt(raw))
                store.console_save(db, 'cacheEpoch', secrets.token_hex(12))
                store.log(db, g.ip, '更新 Redis 连接 / Updated Redis connection')
            _replace_pool(None)
            _clear_cache()


def register(app, fresh, lock):
    @app.route('/api/storage', methods=['GET', 'POST'])
    def storage():
        if request.method == 'POST':
            if g.role != 'admin':
                raise Problem(tr('只有管理员可以管理存储连接。', 'Only administrators can manage storage connections.'), 403)
            fresh()
            body = g.body.copy()
            action = body.pop('action', None)
            try:
                with lock:
                    if action == 'test' and body.keys() == {'backend'}:
                        return _test(body['backend'])
                    if action == 'configure' and body.keys() == {'backend', 'connection', 'confirm'} and body['confirm'] is True:
                        _configure(body['backend'], body['connection'])
                    elif action in ('scheduleMySQL', 'cancelMySQL') and body == {'confirm': True} and body['confirm'] is True:
                        _switch(action == 'cancelMySQL')
                    elif action == 'save':
                        _save(body)
                    else:
                        raise Problem(tr('存储操作无效。', 'Invalid storage action.'))
            except Problem:
                raise
            except (Exception, SystemExit):
                raise Problem(tr('无法保存存储设置，请检查数据库和 PEM_DATA 写权限。',
                                 'Unable to save storage settings. Check the database and PEM_DATA write access.'), 503) from None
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


def _site_key(site, epoch):
    return 'pem:cache:' + _instance + ':' + store.digest(site + ':' + epoch)


def _forget_site(site, epoch=None):
    with _lock:
        for table in (_memory, _pending):
            for key in list(table):
                if key[0] == site:
                    del table[key]
        if epoch is not None:
            _dirty[site, epoch] = secrets.token_hex(16)


def invalidate(site):
    try:
        with _use_redis() as (client, settings, epoch):
            shared = settings['cacheEnabled']
            _forget_site(site, epoch if shared else None)
            if client and shared:
                _generation(client, site, epoch)
    except Exception as exc:
        _forget_site(site)
        if isinstance(exc, RedisError):
            system_event('redis', 'redis_cache', 'operation_error')


def _generation(client, site, epoch):
    prefix = _site_key(site, epoch)
    key = site, epoch
    with _lock:
        dirty = _dirty.get(key)
    if dirty:
        client.set(prefix, secrets.token_hex(16), ex=1200)
        with _lock:
            if _dirty.get(key) == dirty:
                del _dirty[key]
    generation = client.get(prefix)
    if generation is None:
        client.set(prefix, secrets.token_hex(16), nx=True, ex=1200)
        generation = client.get(prefix)
    if not generation:
        raise ValueError
    return prefix + ':' + generation.decode('ascii')


def _read_shared(client, site, epoch, identity, ttl, refresh):
    global _hits, _misses
    try:
        name = _generation(client, site, epoch) + ':' + identity
        if refresh:
            return name, None
        token = client.get(name)
    except Exception:
        system_event('redis', 'redis_cache', 'operation_error')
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


def _load(index, load, ttl, refresh, client, epoch, future):
    name = None
    if client:
        name, raw = _read_shared(client, index[0], epoch, index[1], ttl, refresh)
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
            client.set(name, store.cipher.encrypt(name.encode() + b'\n' + raw), ex=ttl)
        except Exception:
            system_event('redis', 'redis_cache', 'operation_error')
    return raw


def cached(site, key, load, ttl, refresh=False):
    if ttl <= 0:
        return load()
    with _use_redis() as (client, settings, epoch):
        return _cached(site, key, load, ttl, refresh, client if settings['cacheEnabled'] else None, epoch)


def _cached(site, key, load, ttl, refresh, client, epoch):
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
            future.set_result(_load(index, load, ttl, refresh, client, epoch, future))
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with _lock:
                if _pending.get(index, (None,))[0] is future:
                    del _pending[index]
    return json.loads(future.result())
