import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime

from cryptography.fernet import InvalidToken
from flask import g

import collector_cache
import data_policy
from language import tr, translate
from mail_preview import matches_mail
from poste import Problem
from store import Session, decrypt, digest, encrypt, value


_locks = [threading.RLock() for _ in range(128)]
_RETRY_SECONDS = 60
_REFRESH_RETRY_SECONDS = 10
_CONTROL_ERRORS = {
    'http': ('邮局后台返回 HTTP {status}。请核对原生后台及反向代理。',
             'Poste.io admin returned HTTP {status}. Check the native admin panel and reverse proxy.'),
    'transport': ('连接邮局后台失败或超时。请检查网络和 TLS 设置。',
                  'Connection to Poste.io admin failed or timed out. Check the network and TLS settings.'),
    'format': ('无法识别邮局后台的响应格式。请核对原生页面及版本。',
               'Unrecognized Poste.io admin response format. Check the native page and version.'),
    'pagination': ('无法确认邮局名单分页完整。请刷新重试。',
                   'The Poste.io list pagination could not be verified. Refresh to retry.'),
    'limit': ('已达到邮局管控同步读取上限，未保存本次结果。',
              'The mail control sync reached its read limit. This sync was not saved.'),
    'snapshot': ('无法读取或保存本地邮件管控快照。请检查管理后台缓存。',
                 'The local mail control snapshot could not be read or saved. Check the PEM cache.'),
}


class ControlError(Problem):
    def __init__(self, issue, status=0):
        self.issue, self.status = issue, status
        super().__init__(tr(*_CONTROL_ERRORS[issue]).format(status=status), 503 if issue == 'snapshot' else 424)


def control_error(issue, status=0):
    return ControlError(issue, status)


@contextmanager
def _database():
    try:
        with collector_cache._database(g.site) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS control_sync (
                kind TEXT PRIMARY KEY, scope TEXT, saved INTEGER, dirty INTEGER, failed INTEGER, days TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS controls (
                kind TEXT, id TEXT, day TEXT, position INTEGER, fingerprint TEXT, body TEXT,
                ended INTEGER, status TEXT, PRIMARY KEY(kind,id)) WITHOUT ROWID''')
            db.execute('CREATE INDEX IF NOT EXISTS control_page ON controls(kind,day,ended DESC,position)')
            db.execute('''CREATE TABLE IF NOT EXISTS control_attempt (
                kind TEXT PRIMARY KEY, scope TEXT, checked REAL, code INTEGER, error TEXT)''')
            yield db
    except (InvalidToken, json.JSONDecodeError) as exc:
        raise control_error('snapshot') from exc
    except Problem as exc:
        if exc.code == 503 and not isinstance(exc, ControlError):
            raise control_error('snapshot') from exc
        raise


def _scope(kind):
    identity = ''
    if kind == 'quarantine':
        from collector import mode
        source = mode()
        if source == 'off':
            raise Problem('请先启用并绑定采集源', 403)
        if source == 'push':
            import collector_hub
            info = collector_hub.status(g.site, source)
            if not info['preview'] or not info['fingerprint']:
                raise Problem('请确认采集器在线且已授权预览', 403)
            identity = info['fingerprint']
    with Session() as db:
        if kind == 'quarantine' and not identity:
            identity = value(db, 'collector_source')
        return digest(json.dumps([g.site, g.admin, value(db, 'server'), identity]))


def _lock(kind):
    return _locks[hash((g.site, kind)) % len(_locks)]


def access_denied():
    return Problem(tr('邮局后台拒绝访问，请核对原生后台登录及当前账号权限。',
                      'Poste.io admin access denied. Check the native admin login and account permissions.'), 403)


def _record_failure(kind, scope, error):
    code = error.code if isinstance(error, Problem) else 502
    message = error.message if isinstance(error, Problem) and code != 403 else ''
    if isinstance(error, ControlError):
        message = json.dumps([error.issue, error.status])
    with _database() as db:
        db.execute('INSERT OR REPLACE INTO control_attempt VALUES (?,?,?,?,?)', (kind, scope, time.time(), code, message))
        db.execute('UPDATE control_sync SET failed=1 WHERE kind=? AND scope=?', (kind, scope))


@contextmanager
def changing(kind):
    with _lock(kind):
        scope = _scope(kind)
        def invalidate(*, removed=None):
            with _database() as db:
                db.execute('UPDATE control_sync SET dirty=1 WHERE kind=? AND scope=?', (kind, scope))
                if removed is not None:
                    key = digest(json.dumps(removed.casefold()))
                    db.execute('''DELETE FROM controls WHERE kind=? AND id=? AND EXISTS (
                        SELECT 1 FROM control_sync WHERE kind=? AND scope=?)''', (kind, key, kind, scope))
        try:
            yield invalidate
        except Problem as exc:
            if exc.code == 403:
                _record_failure(kind, scope, exc)
            raise


def _expired(kind, row, now):
    if kind not in ('auto', 'karma'):
        return False
    text = row['cells'][3 if kind == 'auto' else 4]
    try:
        expiry = datetime.fromisoformat(text.replace(' UTC', '+00:00').replace(' GMT', '+00:00').replace('Z', '+00:00'))
        if expiry.tzinfo is not None and expiry.timestamp() <= now:
            return max(1, int(expiry.timestamp()))
        return 0
    except (ValueError, OverflowError, OSError):
        return False


def _partial_pages(kind, metadata):
    return metadata.get('partialPages', 0) if kind == 'karma' and isinstance(metadata, dict) else 0


def _save(kind, scope, rows, metadata):
    now = int(time.time())
    cutoff = now - data_policy.get('controls') * 86400
    partial = bool(_partial_pages(kind, metadata))
    with _database() as db:
        state, _ = _status(db, kind, scope)
        was_partial = state and kind == 'karma' and _partial_pages(kind, json.loads(state['days']))
        if partial and state and not was_partial:
            raise control_error('limit')
        if not state or was_partial:
            db.execute('DELETE FROM controls WHERE kind=?', (kind,))
        previous = {r['id']: r for r in db.execute(
            'SELECT id,fingerprint,position,ended,status FROM controls WHERE kind=?', (kind,))}
        seen = set()
        for pos, row in enumerate(rows):
            day = row.get('day', '') if kind == 'quarantine' else ''
            identity = [row['kind'], day, row['file']] if 'file' in row else row['cells'][0].casefold()
            key = digest(json.dumps(identity))
            if key in seen:
                raise control_error('snapshot')
            seen.add(key)
            body = json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False)
            fingerprint = digest(body)
            old = previous.pop(key, None)
            ended = 0 if partial else _expired(kind, row, now) or 0
            status = 'expired' if ended else ''
            if old and old['fingerprint'] == fingerprint:
                if old['ended'] != ended or old['position'] != pos or old['status'] != status:
                    db.execute('UPDATE controls SET position=?,ended=?,status=? WHERE kind=? AND id=?',
                               (pos, ended, status, kind, key))
            else:
                db.execute('INSERT OR REPLACE INTO controls VALUES (?,?,?,?,?,?,?,?)',
                           (kind, key, day, pos, fingerprint, encrypt(body), ended, status))
        for key, old in previous.items():
            if old['ended']:
                continue
            status = 'missing'
            if kind in ('auto', 'karma'):
                body = db.execute('SELECT body FROM controls WHERE kind=? AND id=?', (kind, key)).fetchone()[0]
                if _expired(kind, json.loads(decrypt(body)), now):
                    status = 'expired'
            db.execute('UPDATE controls SET ended=?,status=? WHERE kind=? AND id=?', (now, status, kind, key))
        db.execute('DELETE FROM controls WHERE ended>0 AND ended<=?', (cutoff,))
        db.execute('INSERT OR REPLACE INTO control_sync VALUES (?,?,?,0,0,?)', (kind, scope, now, json.dumps(metadata)))
        db.execute('INSERT OR REPLACE INTO control_attempt VALUES (?,?,?,0,?)', (kind, scope, time.time(), ''))


def _status(db, kind, scope):
    args = (kind, scope)
    return (db.execute('SELECT * FROM control_sync WHERE kind=? AND scope=?', args).fetchone(),
            db.execute('SELECT * FROM control_attempt WHERE kind=? AND scope=?', args).fetchone())


def _failure(attempt):
    if attempt['code'] == 403:
        return access_denied()
    message = attempt['error']
    if message and message.startswith('['):
        try:
            issue, status = json.loads(message)
            if issue in _CONTROL_ERRORS and type(status) is int:
                return control_error(issue, status)
        except (ValueError, TypeError):
            pass
    return Problem(message or '连接邮局后台失败或响应格式不兼容', attempt['code'])


def sync(kind, load, force=False, interval=0):
    started = time.time()
    with _lock(kind):
        scope = _scope(kind)
        with _database() as db:
            state, attempt = _status(db, kind, scope)
        if not force and not interval and state:
            return True
        if attempt and (attempt['checked'] >= started or (
                not force and started - attempt['checked'] < (interval or _RETRY_SECONDS)) or (
                force and attempt['code'] and started - attempt['checked'] < _REFRESH_RETRY_SECONDS)):
            return True
        if interval and not attempt and state and started - state['saved'] < interval and not state['dirty'] and not state['failed']:
            return True
        try:
            rows, metadata = load()
            if scope != _scope(kind):
                raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)
            try:
                _save(kind, scope, rows, metadata)
            except ValueError as exc:
                raise control_error('snapshot') from exc
        except Exception as exc:
            _record_failure(kind, scope, exc)
            raise
        return False


def page(kind, load, page, size, query, day='', offset=None, start_day='', end_day='', refresh=False):
    scope = _scope(kind)
    with _database() as db:
        state, attempt = _status(db, kind, scope)
    cached, error = True, None
    if refresh or not state and (not attempt or time.time() - attempt['checked'] >= _RETRY_SECONDS):
        try:
            cached = sync(kind, load, force=refresh)
        except Problem as exc:
            error = exc
        if scope != _scope(kind):
            raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)
    start = (page - 1) * size if offset is None else offset
    query = query.casefold()
    with _database() as db:
        state, attempt = _status(db, kind, scope)
        if error is not None and (not attempt or not attempt['code']):
            raise error
        if attempt and attempt['code'] and (attempt['code'] == 403 or not state):
            raise _failure(attempt)
        if not state:
            raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)
        result = dict(saved=state['saved'], cached=cached, stale=bool(state['failed'] or state['dirty']), page=page)
        if attempt and attempt['code']:
            failure = _failure(attempt)
            result['syncError'] = translate(failure.message)
            if isinstance(failure, ControlError):
                result['syncErrorKind'] = failure.issue
                if failure.status:
                    result['syncUpstreamStatus'] = failure.status
        partial = _partial_pages(kind, json.loads(state['days'])) if kind == 'karma' else 0
        if partial:
            result['partialPages'] = partial
        if kind == 'quarantine':
            days = set(json.loads(state['days']))
            days.update(r[0] for r in db.execute('SELECT DISTINCT day FROM controls WHERE kind=?', (kind,)))
            day = day if day in days else max(days, default='')
            result.update(day=day, days=sorted(days, reverse=True), errors=0)
        args = (kind, day)
        sql = ' FROM controls WHERE kind=? AND day=?'
        if kind == 'quarantine' and (start_day or g.body.get('allDays') is True):
            sql = ' FROM controls WHERE kind=? AND day BETWEEN ? AND ?'
            args = (kind, start_day or '00000000', end_day or '99999999')
            result['day'] = ''
        order = ' ORDER BY (ended>0),day DESC,ended DESC,position,id'
        items = []
        if query or start_day:
            total = 0
            if start_day:
                from timezones import bounds, zone
                first, stop = bounds(datetime.strptime(start_day, '%Y%m%d').date(), datetime.strptime(end_day, '%Y%m%d').date(), zone())
                low, high = first.timestamp()*1000, stop.timestamp()*1000
                sql, args = ' FROM controls WHERE kind=?', (kind,)
            for r in db.execute('SELECT body,ended,status' + sql + order, args):
                row = json.loads(decrypt(r['body']))
                if start_day and not low <= row.get('modified', 0) < high:
                    continue
                if query and not (matches_mail(row, query) if 'file' in row else any(query in v.casefold() for v in row['cells'])):
                    continue
                if start <= total < start + size:
                    items.append(dict(row, history=r['status'], ended=r['ended']))
                total += 1
        else:
            total = db.execute('SELECT count(*)' + sql, args).fetchone()[0]
            for r in db.execute('SELECT body,ended,status' + sql + order + ' LIMIT ? OFFSET ?', (*args, size, start)):
                items.append(dict(json.loads(decrypt(r['body'])), history=r['status'], ended=r['ended']))
        return dict(result, items=items, total=total, more=start + size < total, next=start + len(items), size=size)
