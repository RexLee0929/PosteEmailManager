import json
import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import copy_context
from urllib.parse import quote

from flask import g, request
from sqlalchemy import delete, func, select

import sites
import storage_backend
import version_monitor
from language import tr, translate
from management import box_fields
from poste import Poste, Problem
from site_context import using_site
from store import (Session, Snapshot, SyncRun, console_value, decrypt, encrypt, site_list,
                   sync_scope, value)


KINDS = ('mail', 'health')
INTERVALS = {'mail': ('sync', 300), 'health': ('refresh', 60)}
LOG_LIMIT = 500
_guard = threading.RLock()
_running = set()
_dirty = {}
_wake = threading.Event()
_jobs = ThreadPoolExecutor(4, thread_name_prefix='pem-sync')
_PARALLEL = 6
_PROFILE = ('redirect_to', 'copy_to_sent', 'strict_from_disabled')
_reads = ThreadPoolExecutor(_PARALLEL, thread_name_prefix='pem-detail')
_log = logging.getLogger('pem.sync')


def _encode(data):
    return encrypt(json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False))


def _decode(data):
    return json.loads(decrypt(data))


def _one(db, scope, kind, name=''):
    row = db.get(Snapshot, (scope, kind, name))
    return _decode(row.data) if row else None


def _put(db, scope, kind, name, data):
    db.merge(Snapshot(scope=scope, kind=kind, name=name, data=_encode(data)))


def _rows(db, scope, kind):
    rows = db.execute(select(Snapshot.name, Snapshot.data).where(Snapshot.scope == scope, Snapshot.kind == kind))
    return {name: _decode(raw) for name, raw in rows}


def _interval(db, kind):
    key, default = INTERVALS[kind]
    return int(value(db, key) or default)


def _checkpoint(db, scope, kind):
    meta = _one(db, scope, 'checkpoint', kind) or dict(lastAttempt=0, lastSuccess=0, version=0, error='')
    if 'lastSnapshot' not in meta:
        meta['lastSnapshot'] = meta['lastSuccess']
        if meta.get('status') == 'partial':
            meta['lastSuccess'] = 0
    meta.setdefault('lastFullAttempt', meta['lastAttempt'])
    interval = _interval(db, kind)
    meta['next'] = max(int(time.time()), meta['lastFullAttempt'] + interval) if interval else 0
    return meta


def _pending(meta):
    return translate(meta['error']) if meta['error'] else tr('等待首次同步，请在设置中查看定时同步或立即同步。', 'Waiting for initial sync. Check Scheduled sync in Settings or run it now.')


def _directory(kind):
    with Session() as db:
        scope = sync_scope(db)
        meta = _checkpoint(db, scope, 'mail')
        if not meta['lastSnapshot']:
            raise Problem(_pending(meta), 503)
        ttl = storage_backend.options(db)['readCacheSeconds']
    def read():
        with Session() as db:
            return _rows(db, scope, kind)
    return storage_backend.cached(g.site, [scope, kind, meta['version']], read, ttl,
                                  request.headers.get('X-PEM-Refresh') == '1')


def domains():
    return sorted(_directory('domain').values(), key=lambda row: row['name'])


def mailboxes():
    return _directory('mailbox')


def scripts(emails):
    if not emails:
        return {}
    with Session() as db:
        rows = db.execute(select(Snapshot.name, Snapshot.data).where(
            Snapshot.scope == sync_scope(db), Snapshot.kind == 'detail', Snapshot.name.in_(emails)))
        return {name: _decode(data).get('script') for name, data in rows}


def box(email):
    with Session() as db:
        scope = sync_scope(db)
        row = _one(db, scope, 'mailbox', email)
        if not row:
            raise Problem(tr('本地快照中没有此邮箱，请检查同步日志。', 'Mailbox missing from the local snapshot. Check the sync log.'), 404)
        extra = _one(db, scope, 'detail', email) or {}
    detail = extra.get('error', '')
    if not extra:
        detail = tr('配额和规则等待后台同步。', 'Quota and rules are waiting for background sync.')
    return dict(profile=dict(row, **extra.get('profile', {})), quota=extra.get('quota'),
                script=extra.get('script'), stats=None, detail=translate(detail),
                sieveReadFailed='script: Poste.io 接口返回 HTTP 500' in detail)


def health():
    with Session() as db:
        scope = sync_scope(db)
        meta = _checkpoint(db, scope, 'health')
        data = _one(db, scope, 'health') or dict(api=False, ms=None, report=None)
        instance = (data.get('report') or {}).get('instance') or {}
        data['release'] = version_monitor.status(db, instance.get('version'))
    data['sampledAt'] = meta['lastSuccess']
    data['detail'] = translate(meta['error']) if meta['lastSuccess'] else _pending(meta)
    if meta['error']:
        data['api'] = False
    return data


def _difference(old, new, fields):
    allowed = {'name', 'address', 'created', 'updated', 'disabled', 'super_admin', 'domain_admin', 'internal_only',
               'password_blocked', 'redirect_only', 'copy_to_sent', 'strict_from_disabled', 'discard', 'storage_usage',
               'storage_limit', 'count_limit', 'count_usage', 'api', 'status'}
    def safe(v):
        return v is None or type(v) in (bool, int, float) or (isinstance(v, str) and len(v) <= 120)
    return {k: [old.get(k), new.get(k)] for k in fields if (k in allowed or k.startswith('services.'))
            and safe(old.get(k)) and safe(new.get(k))}


def _changes(before, after, kind):
    for name in sorted(before.keys() | after.keys()):
        fields = []
        if name not in before:
            action = 'add'
        elif name not in after:
            action = 'remove'
        else:
            action = 'update'
            old, new = before[name], after[name]
            fields = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
            if not fields:
                continue
        values = _difference(before[name], after[name], fields) if fields else {}
        yield dict(kind=kind, name=name, action=action, fields=fields, values=values)


def _inventory(client, resource, profiles=None):
    result = {}
    total = pages = None
    for page in range(1, 501):
        data = client.call(resource, params={'page': page, 'paging': 100})
        last = data['last_page']
        rows = data['results']
        if (not isinstance(rows, list) or type(last) is not int or last < 0 or
                (page > 1 and last != pages) or (not rows and (page > 1 or last > 1))):
            raise ValueError()
        pages = last
        if page == 1:
            total = data.get('results_count')
        for item in rows:
            if resource == 'domains':
                name = item['name'].lower()
                row = dict(name=name, disabled=bool(item.get('disabled')))
            else:
                name = item['address'].lower()
                row = box_fields(item)
                if profiles is not None and all(key in item for key in _PROFILE):
                    profiles[name] = {key: item[key] for key in _PROFILE}
            if not name or len(name) > 254 or name in result:
                raise ValueError()
            result[name] = row
        if page >= pages:
            if total is not None and int(total) != len(result):
                raise ValueError()
            return result
    raise Problem('邮局列表超过同步上限', 503)


def _details(client, email, row, old, profile):
    path = 'boxes/' + quote(email, safe='')
    result = dict(old)
    errors = []
    for key, suffix in [('profile', ''), ('quota', '/quota'), ('script', '/sieve')]:
        if key == 'profile' and profile is not None:
            result[key] = profile
            continue
        if key == 'quota' and row['disabled']:
            result[key] = None
            continue
        try:
            obj = client.call(path + suffix)
            if key == 'profile':
                if obj['address'].lower() != email:
                    raise ValueError()
                result[key] = {k: obj.get(k) for k in _PROFILE}
            elif key == 'quota':
                result[key] = {k: obj.get(k) for k in ('storage_usage', 'storage_limit', 'count_usage', 'count_limit')}
            else:
                script = obj.get('script') or ''
                if not isinstance(script, str):
                    raise ValueError()
                result[key] = script
        except Problem as exc:
            errors.append(key + ': ' + exc.message)
        except (KeyError, TypeError, ValueError, AttributeError):
            errors.append(key + ': 邮局响应不完整')
    result['error'] = ' / '.join(errors)
    result['checked'] = int(time.time())
    return result


def _fetch_details(client, order, boxes, details, profiles):
    pending, updates = {}, {}
    names = iter(order)
    try:
        while len(updates) < len(order):
            while len(pending) < _PARALLEL and (name := next(names, None)) is not None:
                future = _reads.submit(copy_context().run, _details, client, name, boxes[name],
                                       details.get(name, {}), profiles.get(name))
                pending[future] = name
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                updates[pending.pop(future)] = future.result()
    finally:
        for future in pending:
            future.cancel()
        if pending:
            wait(pending)
    return updates


def _mail(client, scope, focus):
    with client.reuse_connections():
        return _sync_mail(client, scope, focus)


def _sync_mail(client, scope, focus):
    profiles = {}
    names = _inventory(client, 'domains')
    boxes = _inventory(client, 'boxes', profiles)
    with Session() as db:
        old_names = _rows(db, scope, 'domain')
        old_boxes = _rows(db, scope, 'mailbox')
        details = _rows(db, scope, 'detail')
    changes = list(_changes(old_names, names, 'domain')) + list(_changes(old_boxes, boxes, 'mailbox'))
    by_email = {item['name']: item for item in changes if item['kind'] == 'mailbox'}
    changed = set(by_email)
    order = sorted(boxes, key=lambda name: (name not in focus, name not in changed, details.get(name, {}).get('checked', 0), name))
    failures = []
    if focus:
        order = [name for name in order if name in focus or name in changed]
    updates = _fetch_details(client, order, boxes, details, profiles)
    for name in order:
        extra, old = updates[name], details.get(name, {})
        if extra['error']:
            failures.append(name + ' · ' + extra['error'])
        if name in by_email and by_email[name]['action'] == 'add':
            continue
        fields = ['script'] if extra.get('script') != old.get('script') else []
        if extra.get('quota') != old.get('quota'):
            fields.extend(k for k in ('storage_limit', 'storage_usage', 'count_limit', 'count_usage')
                          if (extra.get('quota') or {}).get(k) != (old.get('quota') or {}).get(k))
        fields.extend(key for key, val in extra.get('profile', {}).items() if val != old.get('profile', {}).get(key))
        if fields:
            values = _difference({**old.get('profile', {}), **(old.get('quota') or {})},
                                 {**extra.get('profile', {}), **(extra.get('quota') or {})}, fields)
            if name in by_email:
                by_email[name]['fields'].extend(fields)
                by_email[name]['values'].update(values)
            else:
                changes.append(dict(kind='mailbox', name=name, action='update', fields=fields, values=values))
    def persist(db):
        for item in changes:
            kind, name = item['kind'], item['name']
            if item['action'] == 'remove':
                kinds = ('mailbox', 'detail', 'app-passwords') if kind == 'mailbox' else ('domain',)
                db.execute(delete(Snapshot).where(Snapshot.scope == scope, Snapshot.kind.in_(kinds), Snapshot.name == name))
            elif kind == 'domain':
                _put(db, scope, kind, name, names[name])
            elif name in changed:
                _put(db, scope, kind, name, boxes[name])
        for name, extra in updates.items():
            if any(extra.get(k) != details.get(name, {}).get(k) for k in ('profile', 'quota', 'script', 'error')) or name not in details:
                _put(db, scope, 'detail', name, extra)
    def summary(errors):
        return f'{len(errors)} 个邮箱详情同步不完整：' + '；'.join(errors[:3]) if errors else ''
    pending = failures.copy()
    if focus:
        pending.extend(name + ' · ' + data['error'] for name, data in details.items()
                       if name in boxes and name not in updates and data.get('error'))
    return changes, persist, summary(failures), summary(pending)


def _health(client, scope):
    start = time.monotonic()
    client.call('domains', params={'paging': 1})
    data = dict(api=True, ms=round((time.monotonic() - start) * 1000), report=None)
    if client.monitor:
        report = client.call('monitoring/health')
        data['report'] = {k: report[k] for k in ('status', 'timestamp', 'summary', 'services', 'storage', 'certificate', 'queue', 'instance', 'inventory') if k in report}
        data['report'].get('instance', {}).pop('id', None)
    def metrics(snapshot):
        report = snapshot.get('report') or {}
        result = {k: report[k] for k in ('status', 'inventory', 'summary') if k in report}
        for key, fields in {'queue': ('messages', 'status'), 'storage': ('used_percent', 'status'),
                            'instance': ('version',), 'certificate': ('not_after', 'status')}.items():
            if report.get(key):
                result[key] = [report[key].get(field) for field in fields]
        result.update({'services.' + k: v.get('status') for k, v in (report.get('services') or {}).items()})
        return {'Poste.io': dict(api=snapshot['api'], **result)}
    with Session() as db:
        old = _one(db, scope, 'health')
    changes = list(_changes(metrics(old) if old else {}, metrics(data), 'health'))
    return changes, lambda db: _put(db, scope, 'health', '', data), '', ''


def _record(site, scope, kind, reason, started, clock, changes, persist, error, pending, targeted):
    now = int(time.time())
    status = ('partial' if error else 'ok') if persist else 'failed'
    counts = {key: sum(c['action'] == action for c in changes) for key, action in
              [('added', 'add'), ('updated', 'update'), ('removed', 'remove')]}
    info = dict(kind=kind, reason=reason, status=status, started=started, finished=now,
                ms=round((time.monotonic() - clock) * 1000), error=error[:1000], **counts,
                changes=changes[:200], truncated=len(changes) > 200)
    with Session.begin() as db:
        if scope != sync_scope(db):
            return
        if persist:
            persist(db)
        row = SyncRun(scope=scope, kind=kind, data=_encode(info))
        db.add(row)
        db.flush()
        previous = _checkpoint(db, scope, kind)
        meta = dict(lastAttempt=now, lastFullAttempt=previous['lastFullAttempt'] if targeted else now,
                    lastSnapshot=now if persist else previous['lastSnapshot'],
                    lastSuccess=now if not targeted and status == 'ok' else previous['lastSuccess'],
                    version=row.id, error=pending[:1000], status='partial' if persist and pending else status)
        _put(db, scope, 'checkpoint', kind, meta)
        cutoff = db.scalar(select(SyncRun.id).where(SyncRun.scope == scope, SyncRun.kind == kind)
                           .order_by(SyncRun.id.desc()).offset(int(console_value(db, 'runs') or LOG_LIMIT)).limit(1))
        if cutoff:
            db.execute(delete(SyncRun).where(SyncRun.scope == scope, SyncRun.kind == kind, SyncRun.id <= cutoff))
    if kind == 'mail' and persist:
        storage_backend.invalidate(site)
        if not targeted and reason != 'write':
            import app_metadata
            app_metadata.enqueue(site, scope, row.id, reason == 'manual')


def _job(site, kind, reason, focus):
    with using_site(site):
        started, clock = int(time.time()), time.monotonic()
        try:
            with Session() as db:
                scope = sync_scope(db)
                server = value(db, 'server')
                if not server:
                    return
            try:
                with Session() as db:
                    policy = value(db, 'tls')
                    client = Poste(server, value(db, 'admin'), decrypt(value(db, 'password')), decrypt(value(db, 'monitor')),
                                   json.loads(decrypt(policy)) if policy else {'mode': 'system'})
                result = _mail(client, scope, focus) if kind == 'mail' else _health(client, scope)
                _record(site, scope, kind, reason, started, clock, *result, targeted=bool(focus))
            except Exception as exc:
                message = exc.message if isinstance(exc, Problem) else '同步失败，请核对邮局响应或数据库状态。'
                _log.warning('sync %s %s: %s', site, kind, type(exc).__name__)
                _record(site, scope, kind, reason, started, clock, [], None, message, message, targeted=bool(focus))
        except Exception as exc:
            _log.error('sync storage %s %s: %s', site, kind, type(exc).__name__)
        finally:
            with sites.gate, _guard:
                sites.active[site] -= 1
                if not sites.active[site]:
                    del sites.active[site]
                _running.discard((site, kind))
                follow = _dirty.pop((site, kind), None)
                if follow is not None:
                    enqueue(site, kind, 'write', follow)


def enqueue(site, kind='all', reason='manual', focus=()):
    with sites.gate, _guard:
        for target in KINDS if kind == 'all' else (kind,):
            key = site, target
            if key in _running:
                if reason == 'write':
                    _dirty.setdefault(key, set()).update(focus)
                continue
            _running.add(key)
            sites.active[site] += 1
            _jobs.submit(_job, site, target, reason, set(focus))


def _tick():
    with Session() as db:
        registered = site_list(db)
    for row in registered:
        site = row['id']
        with using_site(site), Session() as db:
            scope = sync_scope(db)
            for kind in KINDS:
                meta = _checkpoint(db, scope, kind)
                if meta['next'] and meta['next'] <= int(time.time()):
                    enqueue(site, kind, 'timer' if meta['lastAttempt'] else 'initial')
    return bool(registered)


_last_tick = None


def scheduler_healthy():
    tick = _last_tick
    return tick is not None and time.monotonic() - tick < 30


@contextmanager
def scheduler():
    global _last_tick
    stop = threading.Event()
    def run():
        global _last_tick
        release = None
        next_check = 0
        while not stop.is_set():
            _wake.clear()
            try:
                registered = _tick()
                _last_tick = time.monotonic()
                if release and release.done():
                    completed, release = release, None
                    next_check = time.time() + 60
                    next_check = completed.result()
                if registered and release is None and time.time() >= next_check:
                    release = _jobs.submit(version_monitor.check)
            except Exception as exc:
                _log.error('sync scheduler: %s', type(exc).__name__)
            _wake.wait(3)
    thread = threading.Thread(target=run, daemon=True, name='pem-scheduler')
    thread.start()
    try:
        yield
    finally:
        stop.set()
        _wake.set()
        thread.join()
        _last_tick = None
        _jobs.shutdown(wait=True)
        _reads.shutdown(wait=True)
        import app_metadata
        app_metadata.shutdown()


def status(db, site):
    scope = sync_scope(db)
    info = {kind: _checkpoint(db, scope, kind) for kind in KINDS}
    with _guard:
        active = [kind for kind in KINDS if (site, kind) in _running]
    checked = version_monitor.checked_at(db)
    version = ':'.join([str(info[k]['version']) for k in KINDS] + [str(checked)])
    return dict(running=bool(active), kind='all' if len(active) == 2 else next(iter(active), ''),
                version=version, releaseChecked=checked, **info)


def register(app):
    @app.route('/api/sync', methods=['GET', 'POST'])
    def sync_status():
        if request.method == 'POST':
            if set(g.body) != {'kind'} or g.body['kind'] not in ('mail', 'health', 'all'):
                raise Problem(tr('同步任务无效。', 'Invalid sync task.'))
            enqueue(g.site, g.body['kind'])
            return dict(ok=True, running=True)
        page = request.args.get('page', type=int) if 'page' in request.args else 1
        if page is None or not 1 <= page <= 1000:
            raise Problem(tr('请检查页码', 'Check the page number.'))
        with Session() as db:
            info = status(db, g.site)
            if request.args.get('brief') == '1':
                return info
            scope = SyncRun.scope == sync_scope(db)
            if request.args.get('kind'):
                scope = scope & (SyncRun.kind == request.args['kind'])
            text = request.args.get('query', '').strip()
            if len(text) > 200:
                raise Problem('搜索词过长')
            ids = None
            if text or request.args.get('from') or request.args.get('to'):
                from datetime import datetime
                from runtime_status import _day
                start = datetime.fromisoformat(_day(request.args['from'])).timestamp() if request.args.get('from') else None
                end = datetime.fromisoformat(_day(request.args['to'], end=True)).timestamp() if request.args.get('to') else None
                if start is not None and end is not None and start >= end:
                    raise Problem(tr('开始日期不能晚于结束日期。', 'The start date must be on or before the end date.'))
                text = text.casefold()
                ids = []
                candidates = select(SyncRun.id, SyncRun.data).where(scope).execution_options(yield_per=20)
                for key, payload in db.execute(candidates):
                    raw = decrypt(payload)
                    if text and text not in raw.casefold():
                        continue
                    started = json.loads(raw)['started']
                    if (start is None or started >= start) and (end is None or started < end):
                        ids.append(key)
                total = len(ids)
            else:
                total = db.scalar(select(func.count()).select_from(SyncRun).where(scope))
            last = max(1, (total + 9) // 10)
            page = min(page, last)
            offset = (page - 1) * 10
            if ids is not None:
                scope = scope & SyncRun.id.in_(sorted(ids, reverse=True)[offset:offset + 10])
                offset = 0
            logs = db.scalars(select(SyncRun).where(scope).order_by(SyncRun.id.desc()).offset(offset).limit(10))
            rows = [dict(id=row.id, **_decode(row.data)) for row in logs]
            for row in rows:
                row['error'] = translate(row['error'])
            return dict(info, page=page, last_page=last, total=total, more=page < last, runs=rows)

    @app.after_request
    def refresh_writes(response):
        if request.method == 'POST' and response.status_code < 300 and g.get('login'):
            if request.endpoint == 'bind_site':
                enqueue(response.get_json()['site'], reason='initial')
            elif request.endpoint == 'preferences':
                _wake.set()
            elif g.get('site'):
                if request.endpoint in ('create_box', 'account', 'sieve', 'status') or (
                        request.endpoint == 'sieve_batch' and g.body.get('action') == 'apply'):
                    emails = g.body.get('emails') if isinstance(g.body.get('emails'), list) else [g.body.get('email')]
                    enqueue(g.site, 'mail', 'write', [s.lower() for s in emails if isinstance(s, str)])
                elif request.endpoint in ('monitor', 'change_tls'):
                    enqueue(g.site, 'health' if request.endpoint == 'monitor' else 'all', 'write')
        return response
