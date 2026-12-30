import json
import logging
import re
import time
from datetime import datetime, timezone
from threading import RLock, Thread

from flask import Response, g, request
from redis.connection import Connection, SSLConnection
from sqlalchemy import event as sqlalchemy_event

from language import tr
from poste import Problem


MIB = 1024**2
DAY = 86400000
MAX_FILE_MIB = 8
MAX_TOTAL_MIB = 32
MAX_DAYS = 31
MAX_FILES = 96
DEFAULTS = dict(fileMiB=4, days=7)
SOURCES = {
    'pem': {'console': {'request', 'settings_changed'}},
    'webmail': {'pem_webmail': {'request'}},
    'collector': {'collector_mtls': {'poll', 'logs', 'reply', 'receive', 'connection_error', 'listener_started', 'listener_error'},
                  'collector_https': {'poll', 'logs', 'reply', 'receive', 'listener_started', 'listener_error'}},
    'database': {'sqlite': {'connected', 'connection_error', 'operation_error'},
                 'mysql': {'connected', 'connection_error', 'operation_error'}},
    'redis': {'redis_pool': {'connected', 'connection_error'}, 'redis_probe': {'connection_error'},
              'redis_limiter': {'operation_error'}, 'redis_cache': {'operation_error'}},
}
_METHODS = ('GET', 'HEAD', 'POST', 'OPTIONS')
_SMTP_OPERATIONS = {'manual': 'smtp_manual', 'auto': 'smtp_automatic_bans', 'karma': 'smtp_reputation'}
_OPERATIONS = {
    'pem': {'home', 'setup', 'login', 'logout', 'verify_session', 'options', 'finish', 'bind_site',
            'storage', 'database', 'runtime', 'state', 'sync_status', 'console_api', 'console_other',
            'smtp_list', *_SMTP_OPERATIONS.values()},
    'webmail': {'home', 'state', 'login', 'logout', 'connection', 'folders', 'list', 'message', 'action',
                'import', 'render', 'attachment', 'export', 'draft', 'send', 'preferences', 'identities',
                'filters', 'block', 'delegated', 'mail_api'},
}
_SEGMENT = re.compile(r'(\d{20})-(\d{6})\.jsonl', re.ASCII)
_CURSOR = re.compile(r'\d{20}:\d{8}', re.ASCII)
_ZERO = f'{0:020d}:{0:08d}'
ENDPOINTS = ('system_log_list', 'system_log_export', 'system_log_settings')
enabled = False
_store = None


def _row(at, section, source, event, *, status=None, ms=None, method=None, operation=None):
    if type(at) is not int or not 0 <= at < 10**14 or event not in SOURCES.get(section, {}).get(source, ()):
        return None
    row = dict(at=at, section=section, source=source, event=event)
    if type(status) is int and 100 <= status <= 599:
        row['status'] = status
    if type(ms) is int and 0 <= ms <= DAY:
        row['ms'] = ms
    if method in _METHODS:
        row['method'] = method
    if operation in _OPERATIONS.get(section, ()):
        row['operation'] = operation
    return row


def _unpack(line):
    try:
        raw = json.loads(line)
        return _row(raw['at'], raw['section'], raw['source'], raw['event'], status=raw.get('status'),
                    ms=raw.get('ms'), method=raw.get('method'), operation=raw.get('operation'))
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def _pack(row):
    return json.dumps(row, separators=(',', ':'), ensure_ascii=True).encode('ascii') + b'\n'


def _cursor(segment, offset):
    return f'{segment}:{offset:08d}'


def _now():
    return time.time_ns() // 1000000


class LogStore:
    def __init__(self, data):
        self.dir = data / 'system-logs'
        self.settings_file = self.dir / 'settings.json'
        self.lock = RLock()
        self.last_segment = 0
        self.reported = False

    def _settings(self):
        try:
            with self.settings_file.open('rb') as file:
                settings = json.loads(file.read(512))
            if _valid_settings(settings):
                return settings
        except (FileNotFoundError, ValueError, RecursionError):
            pass
        return DEFAULTS.copy()

    def _segments(self, cutoff):
        self.dir.mkdir(mode=0o700, exist_ok=True)
        segments = []
        for path in sorted(self.dir.glob('*.jsonl')):
            match = _SEGMENT.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            ident, day = match.groups()
            if int(day) < cutoff:
                path.unlink()
                continue
            segments.append((ident, int(day), path, path.stat().st_size))
        return segments

    def _trim(self, segments, needed=0, adding_file=False):
        total = sum(item[3] for item in segments)
        index = 0
        while (total + needed > MAX_TOTAL_MIB * MIB or len(segments) - index + int(adding_file) > MAX_FILES):
            _, _, path, size = segments[index]
            path.unlink()
            total -= size
            index += 1
        return segments[index:]

    def record(self, row):
        with self.lock:
            line = _pack(row)
            day = row['at'] // DAY
            settings = self._settings()
            cutoff = day - settings['days'] + 1
            segments = self._segments(cutoff)
            recent = segments[-1] if segments else None
            rotate = not recent or recent[1] != day or recent[3] + len(line) > settings['fileMiB'] * MIB
            if not rotate and recent[3]:
                with recent[2].open('rb') as file:
                    file.seek(-1, 2)
                    rotate = file.read(1) != b'\n'
            if rotate:
                self.last_segment = max(time.time_ns(), self.last_segment + 1, int(recent[0]) + 1 if recent else 0)
                path = self.dir / f'{self.last_segment:020d}-{day:06d}.jsonl'
            else:
                path = recent[2]
            self._trim(segments, len(line), rotate)
            with path.open('ab') as file:
                file.write(line)

    def prune(self):
        with self.lock:
            self._trim(self._segments(_now() // DAY - self._settings()['days'] + 1))

    def save(self, settings):
        with self.lock:
            self._trim(self._segments(_now() // DAY - settings['days'] + 1))
            draft = self.settings_file.with_suffix('.tmp')
            with draft.open('w', encoding='ascii') as file:
                json.dump(settings, file)
            draft.replace(self.settings_file)

    def query(self, section, start, end, snapshot, before=None, limit=None):
        with self.lock:
            settings = self._settings()
            cutoff = _now() // DAY - settings['days'] + 1
            segments = self._trim(self._segments(cutoff))
            if snapshot is None:
                snapshot = _cursor(segments[-1][0], segments[-1][3]) if segments else _ZERO
            boundary, offset = min(before or snapshot, snapshot).split(':')
            rows = [] if limit else bytearray()
            for ident, day, path, size in reversed(segments):
                if ident > boundary or not start // DAY <= day <= (end - 1) // DAY:
                    continue
                size = min(size, int(offset)) if ident == boundary else size
                with path.open('rb') as file:
                    data = file.read(size)
                pos = len(data)
                for line in reversed(data.splitlines(keepends=True)):
                    pos -= len(line)
                    row = _unpack(line)
                    if row is None or row['section'] != section or not start <= row['at'] < end:
                        continue
                    if limit:
                        if len(rows) == limit:
                            return settings, snapshot, rows[-1]['id'], rows
                        rows.append(dict(id=_cursor(ident, pos), **row))
                    else:
                        row['time'] = datetime.fromtimestamp(row['at'] / 1000, timezone.utc).isoformat(timespec='milliseconds')
                        rows.extend(_pack(row))
            return settings, snapshot, None, rows


def use_database(data, engine):
    global _store
    if not enabled or _store is not None:
        return
    _store = LogStore(data)
    source = engine.dialect.name

    @sqlalchemy_event.listens_for(engine, 'connect')
    def connected(dbapi_connection, connection_record):
        record('database', source, 'connected')

    @sqlalchemy_event.listens_for(engine, 'handle_error')
    def database_error(context):
        record('database', source, 'connection_error' if context.connection is None or context.is_pre_ping else 'operation_error')


def record(section, source, event, **details):
    if _store is None:
        return
    row = _row(_now(), section, source, event, **details)
    if row is not None:
        try:
            _store.record(row)
            _store.reported = False
        except OSError:
            if not _store.reported:
                _store.reported = True
                logging.warning('PEM system log storage unavailable')


class _LoggedRedisConnection:
    def connect_check_health(self, check_health=True, retry_socket_connect=True):
        opening = self._sock is None
        try:
            result = super().connect_check_health(check_health, retry_socket_connect)
        except Exception:
            if opening:
                record('redis', 'redis_pool', 'connection_error')
            raise
        if opening:
            record('redis', 'redis_pool', 'connected')
        return result


class _RedisConnection(_LoggedRedisConnection, Connection):
    pass


class _RedisTLSConnection(_LoggedRedisConnection, SSLConnection):
    pass


def observe_redis(client):
    pool = client.connection_pool
    pool.connection_class = {Connection: _RedisConnection, SSLConnection: _RedisTLSConnection}.get(pool.connection_class, pool.connection_class)
    return client


def request_finished(status, ms):
    endpoint = request.endpoint
    if endpoint in ('static', 'release_script', *ENDPOINTS) or endpoint in ('state', 'runtime', 'sync_status') and status < 400:
        return
    if request.blueprint == 'webmail' or request.path.startswith(('/webmail/', '/api/webmail', '/api/sites/mail')):
        action = (endpoint or '').removeprefix('webmail.')
        operation = action if action in _OPERATIONS['webmail'] else 'delegated' if endpoint == 'enter_webmail' else 'mail_api'
        record('webmail', 'pem_webmail', 'request', status=status, ms=ms, method=request.method, operation=operation)
    elif endpoint or request.path.startswith('/api/'):
        operation = endpoint if endpoint in _OPERATIONS['pem'] else 'console_api' if request.path.startswith('/api/') else 'console_other'
        if endpoint == 'smtp_list':
            kind = g.get('body', {}).get('kind')
            if isinstance(kind, str):
                operation = _SMTP_OPERATIONS.get(kind, operation)
        record('pem', 'console', 'request', status=status, ms=ms, method=request.method, operation=operation)


def collector_received(transport, path, status):
    action = {'/v1/poll': 'poll', '/v1/logs': 'logs', '/v1/reply': 'reply'}.get(path, 'receive')
    record('collector', transport, action, status=status)


def _valid_settings(item):
    return (isinstance(item, dict) and item.keys() == DEFAULTS.keys() and
            type(item['fileMiB']) is int and 1 <= item['fileMiB'] <= MAX_FILE_MIB and
            type(item['days']) is int and 1 <= item['days'] <= MAX_DAYS)


def _filters(redis_enabled, paging):
    args = request.args
    section = args.get('section', 'pem')
    if section not in SOURCES or section == 'redis' and not redis_enabled:
        raise Problem(tr('此日志来源当前不可用。', 'This log source is currently unavailable.'), 404)
    now = _now()
    snapshot, before = args.get('snapshot'), args.get('before')
    start, end, minutes = args.get('from'), args.get('to'), args.get('minutes', '5')
    invalid = False
    if start is None and end is None and not snapshot and not before and minutes in ('1', '5', '30'):
        end = now + 1
        start = end - int(minutes) * 60000
    elif start and end and re.fullmatch(r'[0-9]{1,14}', start) and re.fullmatch(r'[0-9]{1,14}', end):
        start, end = int(start), int(end)
        invalid = not (0 < end - start <= MAX_DAYS * DAY and end <= now + 60000)
    else:
        invalid = True
    if (invalid or snapshot is not None and not _CURSOR.fullmatch(snapshot) or
            before is not None and (not paging or not snapshot or not _CURSOR.fullmatch(before) or before >= snapshot)):
        raise Problem(tr('请检查时间与分页参数，时间范围最多为 31 天。', 'Check the time range and page cursor. Select up to 31 days.'))
    return section, start, end, snapshot, before


def register(app, fresh):
    from store import DATA, Session, engine, storage_settings

    use_database(DATA, engine)

    def maintenance():
        while True:
            time.sleep(3600)
            try:
                _store.prune()
            except OSError:
                if not _store.reported:
                    _store.reported = True
                    logging.warning('PEM system log storage unavailable')

    if _store is not None:
        Thread(target=maintenance, name='system-log-retention', daemon=True).start()

    def select(paging):
        with Session() as db:
            redis_enabled = storage_settings(db)[0]['redisEnabled']
        section, start, end, snapshot, before = _filters(redis_enabled, paging)
        try:
            settings, snapshot, older, rows = _store.query(section, start, end, snapshot, before, 50 if paging else None)
        except OSError:
            raise Problem(tr('无法读取系统日志，请检查 PEM_DATA 权限。', 'System logs unavailable. Check PEM_DATA permissions.'), 503) from None
        return section, start, end, settings, snapshot, older, rows, redis_enabled

    @app.get('/api/system-logs')
    def system_log_list():
        section, start, end, settings, snapshot, older, rows, redis_enabled = select(True)
        return {'section': section, 'from': start, 'to': end, 'snapshot': snapshot, 'older': older, 'rows': rows,
                'settings': settings, 'redisEnabled': redis_enabled, 'maxFileMiB': MAX_FILE_MIB,
                'maxDays': MAX_DAYS, 'maxTotalMiB': MAX_TOTAL_MIB}

    @app.get('/api/system-logs/export')
    def system_log_export():
        section, _, _, _, _, _, rows, _ = select(False)
        return Response(bytes(rows), content_type='text/plain; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="pem-system-{section}.txt"'})

    @app.post('/api/system-logs/settings')
    def system_log_settings():
        if g.get('role') != 'admin':
            raise Problem(tr('只有管理员可以修改系统日志设置。', 'Only administrators can change system log settings.'), 403)
        fresh()
        if not _valid_settings(g.body):
            raise Problem(tr('请检查单文件大小和保留天数。', 'Check the file size and retention days.'))
        try:
            _store.save(g.body)
        except OSError:
            raise Problem(tr('系统日志设置保存失败，请检查 PEM_DATA 权限。', 'Settings could not be saved. Check PEM_DATA permissions.'), 503) from None
        record('pem', 'console', 'settings_changed')
        return dict(ok=True)
