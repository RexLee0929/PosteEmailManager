import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import sites
from language import tr
from operations import Admin, PasswordPageMissing, password_list
from poste import Poste, Problem, address
from site_context import using_site
from store import Session, decrypt, sync_scope, value
from sync_service import _one, _put, _rows


_KIND = 'app-passwords'
_FIELDS = ('id', 'name', 'permissions', 'created', 'used')
_pool = ThreadPoolExecutor(1, thread_name_prefix='pem-app-meta')
_guard = threading.Lock()
_pending = set()
_stop = threading.Event()
_log = logging.getLogger('pem.app-meta')


def _eligible(row, admin):
    return row and (not row.get('super_admin') or row['address'].lower() == admin)


def read(email):
    with Session() as db:
        scope = sync_scope(db)
        box = _one(db, scope, 'mailbox', email)
        if not box:
            raise Problem(tr('请先同步邮箱列表。', 'Sync mailboxes first.'), 404)
        if not _eligible(box, value(db, 'admin')):
            raise Problem('请使用对应管理员身份操作', 403)
        data = _one(db, scope, _KIND, email) or {}
        batch = _one(db, scope, _KIND) or {}
    status = data.get('status', 'pending')
    if batch.get('error') and batch['started'] > data.get('revision', 0):
        status = batch['error']
    return dict(items=data.get('items', []), checked=data.get('checked', 0), status=status)


def reserve_refresh(email):
    read(email)
    with _guard, Session.begin() as db:
        scope = sync_scope(db)
        batch = _one(db, scope, _KIND) or {}
        now = int(time.time())
        if now - batch.get('manual', 0) < 5:
            raise Problem(tr('请稍后再从邮局刷新。', 'Wait a few seconds before refreshing from Poste.io.'), 429)
        _put(db, scope, _KIND, '', dict(batch, manual=now))


def store(email, items, *, started=None, error=''):
    with _guard, Session.begin() as db:
        scope = sync_scope(db)
        if not _eligible(_one(db, scope, 'mailbox', email), value(db, 'admin')):
            return
        old = _one(db, scope, _KIND, email) or {}
        if started and old.get('revision', 0) >= started:
            return
        data = dict(revision=time.time_ns(), status=error or 'ok')
        if items is not None:
            data.update(checked=int(time.time()), items=[{k: item[k] for k in _FIELDS} for item in items])
        elif error != 'pending':
            data.update(checked=old.get('checked', 0), items=old.get('items', []))
        _put(db, scope, _KIND, email, data)


def live_list(web, email):
    path = '/admin/box/' + email + '/app-passwords'
    try:
        page = web.request(path)
        items = password_list(page, path)
    except Problem as exc:
        store(email, None, error='unavailable' if isinstance(exc, PasswordPageMissing) else 'failed')
        raise
    return page, observed(email, items)


def observed(email, items):
    try:
        store(email, items)
    except Exception as exc:
        _log.warning('metadata update: %s', type(exc).__name__)
    return dict(items=items, checked=int(time.time()), status='ok')


def _batch(scope, version, manual):
    started = time.time_ns()
    with Session() as db:
        if scope != sync_scope(db) or (_one(db, scope, 'checkpoint', 'mail') or {}).get('version') != version:
            return
        control = _one(db, scope, _KIND) or {}
        delay = 3600 if control.get('error') else 900
        if manual:
            delay = 300
        if started - control.get('started', 0) < delay * 10**9:
            return
        admin = value(db, 'admin')
        snapshots = _rows(db, scope, _KIND)
        def previous(name):
            return snapshots.get(name, {}).get('revision', 0)
        candidates = []
        for name, row in _rows(db, scope, 'mailbox').items():
            if not _eligible(row, admin) or started - previous(name) < delay * 10**9:
                continue
            try:
                if address(name) == name:
                    candidates.append(name)
            except Problem:
                continue
        if not candidates:
            return
        names = sorted(candidates, key=lambda name: (previous(name), name))[:100]
        policy = value(db, 'tls')
        client = Poste(value(db, 'server'), admin, decrypt(value(db, 'password')),
                       tls=json.loads(decrypt(policy)) if policy else {'mode': 'system'})
    error = 'failed'
    try:
        with Admin(client) as web:
            for index, email in enumerate(names):
                if _stop.wait(0.25 if index else 0) or time.time_ns() - started > 90 * 10**9:
                    break
                path = '/admin/box/' + email + '/app-passwords'
                try:
                    items = password_list(web.request(path), path)
                except Problem as exc:
                    error = 'unavailable' if isinstance(exc, PasswordPageMissing) else 'failed'
                    store(email, None, started=started, error=error)
                    break
                store(email, items, started=started)
                error = ''
    finally:
        with _guard, Session.begin() as db:
            control = _one(db, scope, _KIND) or {}
            _put(db, scope, _KIND, '', dict(control, started=started, error=error))


def _run(site, scope, version, manual):
    try:
        with using_site(site):
            with sites.gate, Session() as db:
                if _stop.is_set() or scope != sync_scope(db) or not value(db, 'server'):
                    return
                sites.active[site] += 1
            try:
                _batch(scope, version, manual)
            finally:
                with sites.gate:
                    sites.active[site] -= 1
                    if not sites.active[site]:
                        del sites.active[site]
    except Exception as exc:
        _log.warning('metadata sync %s: %s', site, type(exc).__name__)
    finally:
        with _guard:
            _pending.discard(site)


def enqueue(site, scope, version, manual):
    with _guard:
        if site not in _pending and not _stop.is_set():
            _pending.add(site)
            _pool.submit(_run, site, scope, version, manual)


def shutdown():
    _stop.set()
    _pool.shutdown(wait=True, cancel_futures=True)
