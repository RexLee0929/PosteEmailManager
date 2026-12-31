import hashlib
import re
from collections import Counter
from email.parser import BytesHeaderParser
from email.utils import parseaddr

import mail_imap
from poste import Problem


_HEADERS = '(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT FROM TO CC DATE)])'
_LIMIT = 4194304


def _inventory(im, name, job):
    job.check()
    count, validity = mail_imap._select(im, name)
    job.check()
    data = mail_imap._ok(im.uid('SEARCH', None, 'ALL'))
    ids = sorted({int(token) for line in data if line for token in line.split()})
    if len(ids) != count or any(not mail_imap._uid(uid) for uid in ids):
        raise ValueError('UID SEARCH')
    return validity, ids


def _fetch(im, ids, attrs, job):
    job.check()
    try:
        for uid, meta, literals in mail_imap._fetch(im, ids, attrs):
            if len(literals) == 1 and isinstance(literals[0], bytes):
                yield uid, meta, literals[0]
    except Problem:
        if len(ids) > 1:
            mid = len(ids) // 2
            yield from _fetch(im, ids[:mid], attrs, job)
            yield from _fetch(im, ids[mid:], attrs, job)


def _headers(im, ids, job):
    rows = {}
    for start in range(0, len(ids), 100):
        for uid, meta, raw in _fetch(im, ids[start:start + 100], _HEADERS, job):
            size = re.search(rb'\bRFC822\.SIZE (\d+)\b', meta, re.I)
            if not size or not raw:
                continue
            msg = BytesHeaderParser().parsebytes(raw)
            if msg.defects:
                continue
            def field(key):
                return mail_imap._header(msg.get(key, ''))
            sender = field('From')
            date = field('Date')
            detail = dict(uid=str(uid), subject=field('Subject'), sender=sender,
                          date=mail_imap._date(date) or date, size=int(size[1]), messageId=field('Message-ID'))
            subject = detail['subject'].casefold()
            author = (parseaddr(sender)[1] or sender).casefold()
            recipient = field('To') or field('Cc')
            recipient = (parseaddr(recipient)[1] or recipient).casefold()
            stamp = detail['date']
            keys = []
            if detail['messageId']:
                keys.append(('id', detail['messageId'].casefold()))
            pairs = [('sd', subject, stamp), ('ad', author, stamp), ('rd', recipient, stamp)]
            if not stamp:
                pairs.extend([('sa', subject, author), ('sr', subject, recipient)])
            for tag, a, b in pairs:
                if a and b:
                    keys.append((tag, a, b))
            rows[uid] = detail, keys
    return rows


def _large(im, uid, size, job):
    digest = hashlib.sha256()
    for offset in range(0, size, _LIMIT):
        length = min(size - offset, _LIMIT)
        attrs = f'(UID BODY.PEEK[]<{offset}.{length}>)'
        for _, meta, raw in _fetch(im, [uid], attrs, job):
            if len(raw) != length or f'<{offset}>'.encode() not in meta:
                return None
            digest.update(raw)
            break
        else:
            return None
    return digest.digest()


def _hashes(im, rows, sizes, job):
    result = {}
    batch = []
    total = 0

    def flush():
        for uid, _, raw in _fetch(im, batch, '(UID BODY.PEEK[])', job):
            if len(raw) == rows[uid][0]['size']:
                result[uid] = hashlib.sha256(raw).digest()
        batch.clear()

    for uid, (detail, _) in rows.items():
        size = detail['size']
        if size not in sizes:
            continue
        if size > _LIMIT:
            result[uid] = _large(im, uid, size, job)
            continue
        if batch and (len(batch) >= 64 or total + size > _LIMIT):
            flush()
            total = 0
        batch.append(uid)
        total += size
    if batch:
        flush()
    return result


def compare_folder(src, dst, name, dest, exists, job):
    validity, ids = _inventory(src, name, job)
    target_validity, targets = _inventory(dst, dest, job) if exists else ('', [])
    out = dict(validity=validity, targetValidity=target_validity, uids=list(map(str, ids)),
               targetUids=list(map(str, targets)), missing=[], matched=0, conflicts=[], unreadable=[], details=[])
    if not ids:
        return out
    source = _headers(src, ids, job)
    target = _headers(dst, targets, job)
    sizes = {row['size'] for row, _ in source.values()} & {row['size'] for row, _ in target.values()}
    hashes = _hashes(dst, target, sizes, job)
    remaining = Counter(value for value in hashes.values() if value)
    evidence = {}
    uncertain = len(target) != len(targets)
    for uid, (row, keys) in target.items():
        job.check()
        digest = hashes.get(uid)
        if not keys or (row['size'] in sizes and not digest):
            uncertain = True
        for key in keys:
            if key in evidence and evidence[key] != digest:
                evidence[key] = None
            else:
                evidence[key] = digest
    source_hashes = _hashes(src, source, sizes, job)
    for uid in ids:
        job.check()
        if uid not in source:
            out['unreadable'].append(dict(uid=str(uid), subject='', reason='header'))
            continue
        row, keys = source[uid]
        digest = source_hashes.get(uid)
        if digest and remaining[digest]:
            remaining[digest] -= 1
            out['matched'] += 1
            continue
        candidates = [evidence[key] for key in keys if key in evidence]
        if uncertain or (targets and not keys):
            reason = 'uncertain'
        elif candidates and (not digest or any(value != digest for value in candidates)):
            reason = 'different'
        else:
            out['missing'].append(str(uid))
            out['details'].append(row)
            continue
        out['conflicts'].append(dict(uid=str(uid), subject=row['subject'], reason=reason))
    return out


def build_plan(job, src, dst, plan, existing):
    from migration_checkpoint import chain

    job.update(phase='compare', folders=len(plan), smart=True, sourceCount=0, baseline=0,
               matched=0, conflicts=0, unreadable=0)
    review = []
    mapped = set()

    def add(name, dest, result):
        ids, targets = result['uids'], result['targetUids']
        label = mail_imap._decode_name(name, src.utf8_enabled) if name else ''
        target = mail_imap._decode_name(dest, dst.utf8_enabled)
        digest = ''
        for uid in targets:
            digest = chain(digest, uid)
        missing = result['missing']
        if len(ids) != result['matched'] + len(missing) + len(result['conflicts']) + len(result['unreadable']):
            raise ValueError('incomplete comparison')
        for key, kind in [('details', 'missing'), ('conflicts', 'conflict'), ('unreadable', 'unreadable')]:
            review.extend(dict(item, folder=label, kind=kind) for item in result[key])
        folder = dict(name=name.hex(), dest=dest.hex(), validity=result['validity'], cursor=0, chain=digest,
                      targetValidity=result['targetValidity'], baseline=len(targets), sourceCount=len(ids),
                      fingerprint=hashlib.sha256(','.join(ids).encode()).hexdigest(), missing=missing)
        row = dict(name=label or target, target=target, total=len(missing), copied=0, baseline=len(targets))
        job.folders.append(folder)
        d = job.data
        job.update(items=d['items'] + [row], total=d['total'] + len(missing), sourceCount=d['sourceCount'] + len(ids),
                   baseline=d['baseline'] + len(targets), matched=d['matched'] + result['matched'],
                   conflicts=d['conflicts'] + len(result['conflicts']), unreadable=d['unreadable'] + len(result['unreadable']))

    for name, dest, exists in plan:
        job.check()
        if dest in mapped:
            raise ValueError('ambiguous destination')
        mapped.add(dest)
        job.update(folder=mail_imap._decode_name(name, src.utf8_enabled))
        result = compare_folder(src, dst, name, dest, exists, job)
        if not result['uids']:
            job.update(empty=job.data['empty'] + 1)
        if result['uids'] or result['targetUids']:
            add(name, dest, result)
        job.update(finished=job.data['finished'] + 1)
    for dest in existing.keys() - mapped:
        validity, targets = _inventory(dst, dest, job)
        if targets:
            add(b'', dest, dict(uids=[], targetUids=list(map(str, targets)), validity='', targetValidity=validity,
                                matched=0, missing=[], details=[], conflicts=[], unreadable=[]))
    job.check()
    job.update(review=review, folder='')
