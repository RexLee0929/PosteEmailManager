import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import mail_imap
from language import tr
from poste import Problem
from store import DATA, cipher


class Changed(Exception):
    pass


def path(key):
    name = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return DATA / ('migration-' + name + '.checkpoint')


def save(job):
    key = job.site, job.server, job.owner
    payload = dict(key=key, data=job.data, folders=job.folders, inflight=job.inflight, trust=getattr(job, 'trust', None))
    sealed = cipher.encrypt(json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode())
    with tempfile.NamedTemporaryFile(dir=DATA, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(sealed)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path(key))
        finally:
            tmp.unlink(missing_ok=True)


def restore(key, factory):
    try:
        blob = path(key).read_bytes()
    except FileNotFoundError:
        return None
    record = json.loads(cipher.decrypt(blob))
    if tuple(record['key']) != key:
        raise Problem(tr('迁移检查点不匹配。', 'Migration checkpoint mismatch.'), 409)
    d = record['data']
    job = factory(d['provider'], d['source'], d['target'])
    job.server, job.folders, job.inflight = key[1], record['folders'], record['inflight']
    job.data, job.trust = d, record.get('trust')
    if d['state'] == 'running':
        job.update(state='cancelled', stopping=False)
        job.issue('interrupted')
    return job


def chain(previous, uid):
    return hashlib.sha256(f'{previous}:{uid}'.encode()).hexdigest()


def accepted(dst, folder):
    code = dst.response('APPENDUID')[1][0]
    match = re.fullmatch(rb'(\d+) (\d+)', code or b'')
    if not match or match[1].decode() != folder['targetValidity']:
        raise Changed('uncertain')
    return match[2].decode()


def file_hash(file):
    file.seek(0)
    digest = hashlib.sha256()
    for block in iter(lambda: file.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def reconcile(job, dst, existing, read_message, chunk):
    folders = {bytes.fromhex(f['dest']): (i, f) for i, f in enumerate(job.folders)}
    if any(bytes.fromhex(f['dest']) not in existing and (row['copied'] or f.get('baseline'))
           for f, row in zip(job.folders, job.data['items'])):
        raise Changed('destination')
    for name in existing:
        job.check()
        count, validity = mail_imap._select(dst, name)
        if name not in folders:
            if count:
                raise Changed('destination')
            continue
        i, f = folders[name]
        row = job.data['items'][i]
        n = f.get('baseline', 0) + row['copied']
        pending = job.inflight if job.inflight and job.inflight['index'] == i else None
        if n and f['targetValidity'] != validity or count not in (n, n + int(bool(pending))):
            raise Changed('destination')
        if not count:
            continue
        ids = mail_imap._ok(dst.uid('SEARCH', None, 'ALL'))[0].split()
        if len(ids) != count or any(not uid.isdigit() for uid in ids):
            raise Changed('destination')
        digest = ''
        for uid in ids[:n]:
            digest = chain(digest, uid.decode())
        if digest != f['chain']:
            raise Changed('destination')
        if count > n:
            if f['targetValidity'] != validity:
                raise Changed('uncertain')
            with tempfile.SpooledTemporaryFile(max_size=chunk) as out:
                read_message(dst, ids[-1].decode(), pending['size'], job, out)
                if file_hash(out) != pending['hash']:
                    raise Changed('uncertain')
            job.copied(i, pending['uid'], ids[-1].decode())
    job.inflight = None
    save(job)
