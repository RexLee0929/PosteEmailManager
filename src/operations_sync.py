import logging
import threading
import time
from contextlib import ExitStack

from flask import g

import data_policy
import operations_cache
import sites
from collector import mode
from operations import Admin, LISTS, control_rows, quarantine_rows
from store import Session, module_settings, site_list, value


_guard = threading.Lock()
_worker = None


def sync_site(app, poste, site, interval):
    with app.test_request_context('/api/mail-ops', method='POST', headers={'X-PEM-Site': site}):
        sites.select_site()
        with Session() as db:
            g.admin = value(db, 'admin')
            g.collector_enabled = module_settings(db)[0]['collectorEnabled']
        with ExitStack() as session:
            web = login_error = None

            def load(kind):
                nonlocal web, login_error
                if login_error is not None:
                    raise login_error
                if web is None:
                    try:
                        web = session.enter_context(Admin(poste(), controls=True))
                    except Exception as exc:
                        login_error = exc
                        raise
                return control_rows(web, kind)

            for kind in ('queue', *LISTS):
                try:
                    operations_cache.sync(kind, lambda: load(kind), interval=interval)
                except Exception as exc:
                    logging.warning('Control sync failed site=%s kind=%s error=%s status=%s',
                                    site, kind, type(exc).__name__, getattr(exc, 'code', 500))
        if mode() != 'off':
            operations_cache.sync('quarantine', quarantine_rows, interval=interval)


def run_once(app, poste, interval):
    with Session() as db:
        entries = site_list(db)
    for entry in entries:
        try:
            sync_site(app, poste, entry['id'], interval)
        except Exception as exc:
            logging.warning('Control sync failed site=%s error=%s', entry['id'], type(exc).__name__)


def _loop(app, poste):
    last = None
    while True:
        try:
            interval = data_policy.get('interval')
            if interval > 0 and (last is None or time.monotonic() - last >= interval):
                try:
                    run_once(app, poste, interval)
                finally:
                    last = time.monotonic()
        except Exception as exc:
            logging.warning('Control scheduler failed error=%s', type(exc).__name__)
        time.sleep(5)


def start(app, poste):
    global _worker
    with _guard:
        if not _worker or not _worker.is_alive():
            _worker = threading.Thread(target=_loop, args=(app, poste), name='control-sync', daemon=True)
            _worker.start()
        return _worker
