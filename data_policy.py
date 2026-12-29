import os

from flask import g, request
from sqlalchemy import select

from poste import Problem
from store import DATA, ConsoleSetting, Session, console_save, engine, log


LIMITS = {
    'cacheDays': (32, 1, 32), 'protocol': (7, 0, 32), 'controls': (30, 1, 365),
    'interval': (300, 60, 86400), 'trend': (300, 0, 3600), 'runs': (500, 10, 5000),
    'auditDays': (0, 0, 3650), 'archiveMiB': (96, 8, 192),
}


def read(db):
    values = dict(db.execute(select(ConsoleSetting.name, ConsoleSetting.value).where(
        ConsoleSetting.name.in_(tuple(LIMITS)))).all())
    if os.getenv('PEM_AUDIT_DAYS'):
        raw = os.environ['PEM_AUDIT_DAYS']
        values['auditDays'] = raw if raw.isdecimal() and len(raw) <= 4 and int(raw) <= 3650 else '0'
    return {key: int(values.get(key, rule[0])) for key, rule in LIMITS.items()}


def get(key):
    with Session() as db:
        return read(db)[key]


def register(app, fresh, lock):
    @app.route('/api/data-policy', methods=['GET', 'POST'])
    def data_settings():
        managed = bool(os.getenv('PEM_AUDIT_DAYS'))
        if request.method == 'POST':
            fresh()
            with lock, Session.begin() as db:
                if not g.body or not g.body.keys() <= LIMITS.keys() or managed and 'auditDays' in g.body:
                    raise Problem('数据保留设置无效或已由服务器管理')
                for name, n in g.body.items():
                    _, low, high = LIMITS[name]
                    if type(n) is not int or not low <= n <= high:
                        raise Problem('请检查保留期限和同步间隔')
                    console_save(db, name, str(n))
                log(db, g.ip, '修改数据保留设置', ', '.join(f'{k}={v}' for k, v in g.body.items()))
        with Session() as db:
            settings = read(db)
        import collector_cache
        with collector_cache._database(g.site) as db:
            import detail_store
            detail_store.prepare(db, settings)
            count, used = db.execute('SELECT count(*),coalesce(sum(bytes),0) FROM protocol_archive').fetchone()
            page = db.execute('PRAGMA page_size').fetchone()[0]
            size = db.execute('PRAGMA page_count').fetchone()[0] * page
        return dict(values=settings, limits=LIMITS, auditManaged=managed, count=count, used=used, size=size,
                    primary=engine.url.database, backend=engine.dialect.name,
                    events=str(DATA / 'collector' / g.site / 'events.sqlite'))
