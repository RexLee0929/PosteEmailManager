import base64
import hashlib
import json
import time
import zlib
from datetime import datetime

from flask import g, request

import activity
import collector_cache
import data_policy
from poste import Problem
from store import Session, decrypt, encrypt, sync_scope, value


def prepare(db, policy):
    db.execute('''CREATE TABLE IF NOT EXISTS protocol_archive(
        tx TEXT PRIMARY KEY, saved INTEGER NOT NULL, bytes INTEGER NOT NULL, body TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS archive_age ON protocol_archive(saved)')
    db.execute('CREATE TABLE IF NOT EXISTS protocol_pending(tx TEXT PRIMARY KEY, due INTEGER, day TEXT)')
    db.execute('CREATE INDEX IF NOT EXISTS protocol_due ON protocol_pending(due)')
    db.execute('CREATE TABLE IF NOT EXISTS trends(k TEXT PRIMARY KEY, saved INTEGER, body TEXT)')
    now = int(time.time())
    db.execute('DELETE FROM trends WHERE saved <= ?', (now-policy['trend'],))
    db.execute('DELETE FROM protocol_archive WHERE saved <= ?', (now-policy['protocol']*86400,))
    db.execute("DELETE FROM protocol_pending WHERE day < date('now',?) OR ?=0", ('-%d days' % max(0, policy['cacheDays']-1), policy['protocol']))
    limit = policy['archiveMiB'] * 1048576
    if db.execute('SELECT coalesce(sum(bytes),0) FROM protocol_archive').fetchone()[0] > limit:
        db.execute('''DELETE FROM protocol_archive WHERE tx IN (SELECT tx FROM (
            SELECT tx,sum(bytes) OVER (ORDER BY saved DESC,rowid DESC) AS used FROM protocol_archive) WHERE used>?)''', (limit,))


def policy():
    with Session() as db:
        return data_policy.read(db)


def schedule(site, batch):
    if batch['kind'] != 'delivery' or not batch['rows']:
        return
    settings = policy()
    if not settings['protocol']:
        return
    with collector_cache._database(site) as db:
        prepare(db, settings)
        due = int(time.time()) + 15
        db.executemany('INSERT OR IGNORE INTO protocol_pending VALUES(?,?,?)',
                       ((r['tx'], due, batch['day']) for r in batch['rows']))
        db.execute('DELETE FROM protocol_pending WHERE rowid IN (SELECT rowid FROM protocol_pending ORDER BY rowid DESC LIMIT -1 OFFSET 20000)')


def pending(site):
    settings = policy()
    with collector_cache._database(site) as db:
        prepare(db, settings)
        now = int(time.time())
        row = db.execute('SELECT tx FROM protocol_pending WHERE due <= ? ORDER BY due LIMIT 1', (now,)).fetchone()
        if row:
            db.execute('UPDATE protocol_pending SET due=? WHERE tx=?', (now+120, row[0]))
            return row[0]


def archive(site, tx, result):
    from log_view import sanitized
    settings = policy()
    with collector_cache._database(site) as db:
        prepare(db, settings)
        db.execute('DELETE FROM protocol_pending WHERE tx=?', (tx,))
        if not settings['protocol'] or not result or not result.get('lines'):
            return
        clean = sanitized(dict(lines=result['lines'], truncated=result['truncated']))
        if not clean['lines']:
            return
        body = encrypt(base64.b64encode(zlib.compress(json.dumps(clean, ensure_ascii=False).encode())).decode())
        db.execute('INSERT OR REPLACE INTO protocol_archive VALUES(?,?,?,?)', (tx, int(time.time()), len(body), body))
        prepare(db, settings)


def protocol(tx):
    import collector
    import collector_hub
    from log_view import sanitized
    source = collector.mode()
    if source == 'off':
        raise Problem('请先启用采集器并配置数据源', 403)
    if source == 'push':
        status = collector_hub.status(g.site, source)
        if status['online'] and not status['details']:
            raise Problem('采集器未授权读取协议日志', 403)
    with Session() as session:
        scope = value(session, 'collector_source')
    key = tx if source == 'push' else scope + ':' + tx
    settings = policy()
    if settings['protocol']:
        with collector_cache._database(g.site) as db:
            prepare(db, settings)
            row = db.execute('SELECT saved,body FROM protocol_archive WHERE tx=?', (key,)).fetchone()
        if row and request.args.get('refresh') != '1':
            return sanitized(dict(json.loads(zlib.decompress(base64.b64decode(decrypt(row['body'])))), archived=row['saved']))
    result = collector.collect('logDetail', tx=tx)
    for _ in range(15):
        offset = result.pop('next', None)
        if not offset:
            break
        part = collector.collect('logDetail', tx=tx, offset=offset)
        result = dict(part, lines=result['lines'] + part['lines'])
    result.pop('next', None)
    result = sanitized(result)
    if settings['protocol']:
        archive(g.site, key, result)
    return result


def trend(email):
    import collector
    mode = collector.mode()
    if mode == 'off':
        raise Problem('请先配置采集源', 409)
    with Session() as db:
        settings = data_policy.read(db)
        scope = sync_scope(db) + value(db, 'collector_source')
    from timezones import zone
    tz = zone()
    key = hashlib.sha256(json.dumps([scope, email, tz.key, datetime.now(tz).date().isoformat(), 'mail-transactions']).encode()).hexdigest()
    now = int(time.time())
    with collector_cache._database(g.site) as db:
        prepare(db, settings)
        row = db.execute('SELECT saved,body FROM trends WHERE k=?', (key,)).fetchone()
        if row and request.headers.get('X-PEM-Refresh') != '1':
            return dict(stats=json.loads(decrypt(row['body'])), sampledAt=row['saved'], cached=True)
    stats = activity.daily(email)
    if settings['trend']:
        with collector_cache._database(g.site) as db:
            db.execute('INSERT OR REPLACE INTO trends VALUES(?,?,?)', (key, now, encrypt(json.dumps(stats))))
            db.execute('DELETE FROM trends WHERE rowid IN (SELECT rowid FROM trends ORDER BY rowid DESC LIMIT -1 OFFSET 4096)')
    return dict(stats=stats, sampledAt=now, cached=False)
