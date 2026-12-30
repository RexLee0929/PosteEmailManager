import re
import sys
import platform
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import current_app, g, request
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

import collector
import collector_hub
import sync_service
from language import tr, translate
from poste import Problem
from store import Session, models
from release import COMPONENT_VERSIONS


_STARTED = time.monotonic()
_VERSION = re.compile(r'v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:[ -](dev))?', re.I)


def _memory_bytes():
    try:
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD),
                            ('peak', ctypes.c_size_t), ('workingSet', ctypes.c_size_t),
                            ('remaining', ctypes.c_size_t * 6)]

            process = ctypes.windll.kernel32.GetCurrentProcess
            process.restype = wintypes.HANDLE
            usage = Counters(cb=ctypes.sizeof(Counters))
            if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(process()), ctypes.byref(usage), usage.cb):
                return usage.workingSet
        elif sys.platform.startswith('linux'):
            for line in Path('/proc/self/status').read_text().splitlines():
                if line.startswith('VmRSS:'):
                    return int(line.split()[1]) * 1024
    except (AttributeError, IndexError, ValueError, OSError):
        pass
    return None


def _version_key(version):
    match = _VERSION.fullmatch(version) if isinstance(version, str) else None
    if match:
        return int(match[1]), int(match[2]), int(match[3]), not match[4]


def _component(name, reported=None):
    releases = current_app.config.get('PEM_RELEASES', {})
    release = releases.get(name) if isinstance(releases, dict) else None
    latest = release.get('latest') if isinstance(release, dict) else release
    version = reported if _version_key(reported) else COMPONENT_VERSIONS[name]
    key = _version_key(latest)
    return dict(version=version, latest=latest if key else None, update=bool(key and key > _version_key(version)))


def _collector():
    mode = collector.mode() if g.site and g.collector_enabled else 'off'
    data = collector_hub.status(g.site, mode) if mode == 'push' else {}
    info = _component('collector', data.get('version'))
    if not g.collector_enabled:
        status = 'disabled'
    elif not g.site:
        status = 'unlinked'
    elif mode == 'off':
        status = 'unconfigured'
    elif mode != 'push':
        status = 'configured'
    elif data.get('error'):
        status = 'warning'
    else:
        status = 'online' if data.get('online') else 'offline'
    return dict(info, status=status, mode=mode, listener=collector_hub.listening(),
                reported=bool(_version_key(data.get('version'))), lastSeen=data.get('lastSeen', 0),
                lastSync=data.get('lastSync', 0), interval=data.get('interval', 0), rows=data.get('rows', 0),
                skipped=data.get('skipped', 0), details=data.get('details', False), preview=data.get('preview', False))


def register(app):
    @app.get('/api/runtime')
    def runtime():
        if not g.get('login'):
            raise Problem('请先登录', 401)
        try:
            with Session() as db:
                database = db.scalar(select(1)) == 1
        except SQLAlchemyError:
            database = False
        scheduler = sync_service.scheduler_healthy()
        from store import DATA, engine
        disk = shutil.disk_usage(DATA)
        pem = dict(_component('pem'), status='running', health='ok' if database and scheduler and disk.free > 64*1024**2 else 'warning',
                   databaseType={'sqlite': 'SQLite', 'mysql': 'MySQL'}.get(engine.dialect.name, engine.dialect.name), diskFree=disk.free, diskTotal=disk.total,
                   system=platform.system(), architecture=platform.machine(), python=platform.python_version(),
                   threads=threading.active_count(), cpuSeconds=round(time.process_time(), 2), startedAt=int(time.time() - time.monotonic() + _STARTED),
                   database=database, scheduler=scheduler, memoryBytes=_memory_bytes(),
                   uptimeSeconds=int(time.monotonic() - _STARTED))
        web = 'disabled'
        if g.webmail_enabled:
            web = 'ready' if g.site else 'unlinked'
            if 'webmail.home' not in current_app.view_functions:
                web = 'unavailable'
        return dict(pem=pem, webmail=dict(_component('webmail'), status=web),
                    collector=_collector(), sampledAt=int(time.time()))


def _day(value, *, end=False):
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            raise ValueError
        from timezones import zone
        day = datetime.fromisoformat(value).replace(tzinfo=zone())
        return (day + timedelta(days=int(end))).astimezone(timezone.utc).isoformat(timespec='seconds')
    except (ValueError, OverflowError):
        raise Problem(tr('请检查日期。', 'Check the date.')) from None


def audit():
    args = request.args
    limit = args.get('limit', type=int) if 'limit' in args else 20
    page = args.get('page', type=int) if 'page' in args else 1
    if limit not in (20, 50, 100) or page is None or not 1 <= page <= 100000:
        raise Problem(tr('请检查分页参数', 'Check the page number and size.'))
    event = models().Event
    where = []
    for key, maximum in [('ip', 45), ('action', 80), ('target', 320)]:
        text = args.get(key, '').strip()
        if len(text) > maximum or '\x00' in text:
            raise Problem(tr('请检查筛选条件。', 'Check the filters.'))
        if text:
            where.append(event.action == text if key == 'action' else getattr(event, key).icontains(text, autoescape=True))
    start = _day(args['from']) if args.get('from') else None
    end = _day(args['to'], end=True) if args.get('to') else None
    if start and end and start >= end:
        raise Problem(tr('开始日期不能晚于结束日期。', 'The start date must be on or before the end date.'))
    if start:
        where.append(event.time >= start)
    if end:
        where.append(event.time < end)
    with Session() as db:
        actions = db.scalars(select(event.action).distinct().order_by(event.action)).all()
        total = db.scalar(select(func.count()).select_from(event).where(*where))
        last = max(1, (total + limit - 1) // limit)
        page = min(page, last)
        rows = db.scalars(select(event).where(*where).order_by(event.id.desc()).offset((page - 1) * limit).limit(limit))
        return dict(page=page, limit=limit, last_page=last, total=total, more=page < last,
                    actions=[[name, translate(name)] for name in actions],
                    events=[dict(id=row.id, time=row.time, ip=row.ip, action=translate(row.action), target=row.target)
                            for row in rows])
