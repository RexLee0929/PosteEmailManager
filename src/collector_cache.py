import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from threading import Lock

import activity
from poste import Problem
from store import DATA, Session, console_value


_LOCKS = [Lock() for _ in range(64)]
_LIMIT = 1024 * 1024
_MAX_BYTES = 512 * _LIMIT
_FILES = ('events.sqlite', 'events.sqlite-journal', 'events.sqlite-wal', 'events.sqlite-shm')
_SCHEMA = '''
CREATE TABLE IF NOT EXISTS snapshots (k TEXT PRIMARY KEY, saved INTEGER, body TEXT);
DELETE FROM snapshots WHERE saved <= CAST(strftime('%s','now') AS INTEGER) - 45;
CREATE TABLE IF NOT EXISTS files (
    kind TEXT, day TEXT, announced TEXT, size INTEGER, truncated INTEGER DEFAULT 0,
    identity TEXT, offset INTEGER DEFAULT 0, digest TEXT,
    rows INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0, synced INTEGER DEFAULT 0,
    PRIMARY KEY(kind, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events (
    kind TEXT, day TEXT, seq INTEGER, body TEXT,
    PRIMARY KEY(kind, day, seq), FOREIGN KEY(kind, day) REFERENCES files ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS retired (
    kind TEXT, day TEXT, identity TEXT,
    PRIMARY KEY(kind, day, identity), FOREIGN KEY(kind, day) REFERENCES files ON DELETE CASCADE
) WITHOUT ROWID;
'''


def _check(ok):
    if not ok:
        raise Problem('采集数据格式或内容无效')


def _day(text):
    _check(isinstance(text, str) and re.fullmatch(activity.DAY, text, re.ASCII))
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise Problem('采集日期无效') from None


def _today():
    return datetime.now(timezone.utc).date()


@contextmanager
def _path(site, create=True):
    _check(isinstance(site, str) and re.fullmatch('default|[a-f0-9]{16}', site))
    root = DATA / 'collector'
    folder = root / site
    with _LOCKS[hash(site) % len(_LOCKS)]:
        try:
            for path in (root, folder):
                if create:
                    path.mkdir(mode=0o700, exist_ok=True)
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    if create:
                        raise
                    yield None
                    return
                if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise OSError()
                if os.name != 'nt' and info.st_mode & 0o077:
                    path.chmod(0o700)
            for name in _FILES:
                path = folder / name
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise OSError()
                if os.name != 'nt' and info.st_mode & 0o077:
                    path.chmod(0o600)
            yield folder
        except (OSError, sqlite3.Error) as exc:
            raise Problem('采集缓存不可用，请检查权限和剩余空间', 503) from exc


def purge(site):
    with _path(site, create=False) as folder:
        if folder is not None:
            for name in _FILES:
                (folder / name).unlink(missing_ok=True)
            if not any(folder.iterdir()):
                folder.rmdir()


def retention():
    with Session() as db:
        return int(console_value(db, 'cacheDays') or 32)


@contextmanager
def _database(site, days=None):
    days = days or retention()
    with _path(site) as folder, closing(sqlite3.connect(folder / _FILES[0])) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        page = db.execute('PRAGMA page_size').fetchone()[0]
        db.execute(f'PRAGMA max_page_count={_MAX_BYTES // page}')
        db.executescript(_SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        today = _today()
        db.execute('DELETE FROM files WHERE day < ? OR day > ?',
                   ((today - (days - 1) * activity.ONE_DAY).isoformat(), today.isoformat()))
        yield db


def _file(item, keys):
    _check(type(item) is dict and item.keys() == {'kind', 'day', 'identity'} | keys)
    kind, day, identity = item['kind'], item['day'], item['identity']
    _check(isinstance(kind, str) and kind in activity.SOURCES)
    _check(0 <= (_today() - _day(day)).days < 32)
    _check(isinstance(identity, str) and re.fullmatch('[a-f0-9]{64}', identity))
    return kind, day, identity


def cursors(site, files):
    _check(type(files) is list and len(files) <= 64)
    result = {}
    days = retention()
    with _database(site, days) as db:
        for item in files:
            kind, day, identity = _file(item, {'size'})
            size = item['size']
            key = f'{kind}:{day}'
            _check(key not in result and type(size) is int and 0 <= size < 2**63)
            if (_today() - _day(day)).days >= days:
                result[key] = size
                continue
            db.execute('''INSERT INTO files(kind, day, announced, size) VALUES(?, ?, ?, ?)
                          ON CONFLICT(kind, day) DO UPDATE SET announced=excluded.announced, size=excluded.size,
                          truncated=truncated OR (identity IS excluded.announced AND excluded.size < offset)''',
                       (kind, day, identity, size))
            current, offset, truncated = db.execute('SELECT identity, offset, truncated FROM files WHERE kind=? AND day=?',
                                                    (kind, day)).fetchone()
            result[key] = offset if current == identity and not truncated else 0
    return result


def _address(value):
    return isinstance(value, str) and value and activity._email(value) == value


def _validate(kind, day, row):
    fields = {'email', 'protocol'} if kind == 'login' else {'tx', 'user', 'sender', 'recipients', 'code', 'status'}
    _check(type(row) is dict and row.keys() == {'time', 'ip'} | fields)
    stamp, ip = row['time'], row['ip']
    _check(isinstance(stamp, str) and stamp.startswith(day) and
           re.fullmatch(activity.DAY + r'T\d\d:\d\d:\d\d(?:\.\d{1,9})?Z', stamp, re.ASCII))
    _check(isinstance(ip, str) and len(ip) <= 45 and '%' not in ip)
    try:
        datetime.fromisoformat(stamp[:-1] + '+00:00')
        _check(activity._ip(ip) == ip)
    except ValueError:
        raise Problem('采集时间或 IP 无效') from None
    if kind == 'login':
        _check(_address(row['email']) and row['protocol'] in activity.PROTOCOLS.values())
        return
    _check(isinstance(row['tx'], str) and re.fullmatch(activity.TX, row['tx'], re.ASCII))
    _check(row['user'] == '' or _address(row['user']))
    _check(row['sender'] in ('', '<>') or _address(row['sender']))
    _check(type(row['recipients']) is list and all(_address(addr) for addr in row['recipients']))
    code = row['code']
    _check(isinstance(code, str) and re.fullmatch('[245][0-9]{2}', code))
    _check(row['status'] == activity.SMTP_STATUSES[code[0]])


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False)


def ingest(site, payload):
    kind, day, identity = _file(payload, {'site', 'start', 'end', 'rows', 'skipped'})
    _check(payload['site'] == site)
    start, end, rows, skipped = (payload[key] for key in ('start', 'end', 'rows', 'skipped'))
    _check(type(rows) is list and type(skipped) is int and skipped >= 0 and 1 <= len(rows) + skipped <= 500)
    _check(type(start) is int and type(end) is int and 0 <= start < end < 2**63)
    _check(len(rows) + skipped <= end - start and (skipped or end - start <= len(rows) * 8192))
    try:
        raw = _json(payload).encode()
    except (ValueError, TypeError, RecursionError):
        raise Problem('采集数据格式无效') from None
    if len(raw) > _LIMIT:
        raise Problem('采集批次过大', 413)
    digest = hashlib.sha256(raw).hexdigest()
    for row in rows:
        _validate(kind, day, row)
    key = kind, day
    days = retention()
    _check((_today() - _day(day)).days < days)
    with _database(site, days) as db:
        state = db.execute('SELECT * FROM files WHERE kind=? AND day=?', key).fetchone()
        if not state or identity != state['announced'] or end > state['size']:
            raise Problem('请重新同步采集文件信息', 409)
        reset = identity != state['identity'] or state['truncated']
        if not reset and digest == state['digest']:
            return end
        if start != (0 if reset else state['offset']):
            raise Problem('采集进度不匹配，请重新同步', 409)
        if reset:
            if db.execute('SELECT 1 FROM retired WHERE kind=? AND day=? AND identity=?', (*key, identity)).fetchone():
                raise Problem('采集文件已被替换', 409)
            if state['identity'] and identity != state['identity']:
                db.execute('INSERT INTO retired VALUES(?, ?, ?)', (*key, state['identity']))
            db.execute('DELETE FROM events WHERE kind=? AND day=?', key)
        count = 0 if reset else state['rows']
        skipped += 0 if reset else state['skipped']
        db.executemany('INSERT INTO events VALUES(?, ?, ?, ?)',
                       ((kind, day, i, _json(row)) for i, row in enumerate(rows, count + 1)))
        db.execute('''UPDATE files SET truncated=0, identity=?, offset=?, digest=?, rows=?, skipped=?, synced=?
                      WHERE kind=? AND day=?''',
                   (identity, end, digest, count + len(rows), skipped, int(time.time()), *key))
    return end


def stats(site):
    with _database(site) as db:
        rows, skipped, synced = db.execute('SELECT sum(rows), sum(skipped), max(synced) FROM files').fetchone()
        return dict(rows=rows or 0, skipped=skipped or 0, lastSync=synced or 0)


class _Cache:
    def __init__(self, db):
        self.db = db

    def records(self, kind, cursor):
        day, _, offset = cursor.partition(':')
        budget = 2 * _LIMIT
        rows = self.db.execute('''SELECT day, seq, body FROM events
                                  WHERE kind=? AND (day, seq) <= (?, ?) ORDER BY day DESC, seq DESC''',
                               (kind, day or '9999-12-31', int(offset or '999999999999999999')))
        for day, seq, body in rows:
            token = f'{day}:{seq}'
            if budget <= 0:
                yield token, None
                return
            budget -= len(body.encode())
            yield token, json.loads(body)

    def window(self, kind, start, now, missing, deadline):
        budget = 64 * _LIMIT
        for utc_day, affected in activity.file_days(start, now):
            key = kind, utc_day.isoformat()
            file = self.db.execute('SELECT * FROM files WHERE kind=? AND day=?', key).fetchone()
            if (not file or not file['offset'] or file['skipped'] or file['truncated'] or file['offset'] != file['size']
                    or file['identity'] != file['announced']):
                missing.update(affected)
            for body, in self.db.execute('SELECT body FROM events WHERE kind=? AND day=? ORDER BY seq', key):
                if budget <= 0 or time.monotonic() >= deadline:
                    missing.update(affected)
                    break
                budget -= len(body.encode())
                row = json.loads(body)
                when = datetime.fromisoformat(row['time'][:-1] + '+00:00').astimezone(now.tzinfo)
                if start <= when.date() and when.timestamp() <= now.timestamp():
                    yield when, row


def query(site, op, args):
    _check(isinstance(args, dict))
    with _database(site) as db:
        cache = _Cache(db)
        if op == 'today':
            return activity._today(cache=cache, zone_name=args.get('zone'))
        if op == 'summary':
            days = args.get('days')
            _check(type(days) is int and 1 <= days <= 31)
            return activity._aggregate(days, cache=cache, end=args.get('end',''), zone_name=args.get('zone'))
        if op == 'daily':
            email = args.get('email')
            _check(isinstance(email, str) and activity._email(email))
            return activity._aggregate(31, email.lower(), cache=cache, zone_name=args.get('zone'))
        if op == 'logs' and 'page' in args:
            from log_view import search
            return search(args.get('kind'), args, db)
        if op == 'logs':
            kind, text, email, cursor = (args.get(k, '') for k in ('kind', 'query', 'email', 'cursor'))
            size = args.get('size', 20)
            _check(all(isinstance(v, str) for v in (kind, text, email, cursor)))
            _check(kind in activity.SOURCES and (not email or (kind == 'login' and activity._email(email))))
            _check(len(text) <= 254 and text.isprintable() and type(size) is int and size in (20, 50, 100))
            if cursor:
                _check(re.fullmatch(activity.DAY + r'(?::[0-9]{1,18})?', cursor, re.ASCII))
                _day(cursor[:10])
            return activity._logs(kind, text.casefold(), email.lower(), cursor, size, cache=cache)
        raise Problem('未知采集查询')
