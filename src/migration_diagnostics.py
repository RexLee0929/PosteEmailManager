import hashlib
import re
from email.parser import BytesHeaderParser

from bs4 import BeautifulSoup
from flask import Response

import mail_content
import mail_imap
from language import tr
from poste import Problem


_HEADER_LIMIT = 256 * 1024
_TEXT_LIMIT = 100000


def _read(im, uid, section, limit):
    if isinstance(uid, str) and re.fullmatch(r'[1-9][0-9]{0,9}', uid):
        uid = int(uid)
    if not mail_imap._uid(uid):
        raise ValueError('UID')
    attrs = f'(UID INTERNALDATE BODY.PEEK[{section}]<0.{limit + 1}>)'
    rows = list(mail_imap._fetch(im, [uid], attrs))
    if len(rows) != 1:
        raise ValueError('FETCH')
    _, meta, literals = rows[0]
    pattern = rb'BODY\[' + section.encode() + rb'\](?:<0>)? \{([0-9]+)\}'
    match = re.search(pattern, meta, re.I)
    if not match or len(literals) != 1 or re.findall(rb'(?:\(| )UID (\d+)\b', meta, re.I) != [str(uid).encode()]:
        raise ValueError('FETCH')
    raw = literals[0]
    if not raw or len(raw) != int(match[1]) or len(raw) > limit:
        raise ValueError('literal size')
    stamp = re.search(rb'INTERNALDATE "([^"]{1,40})"', meta, re.I)
    date = mail_imap._date(stamp[1].decode('ascii')) if stamp else ''
    return raw, date


def _fields(raw, date, size):
    block = re.split(br'\r?\n\r?\n', raw[:_HEADER_LIMIT + 4], maxsplit=1)[0]
    if len(block) > _HEADER_LIMIT:
        raise ValueError('header size')
    headers = {}
    for key, value in BytesHeaderParser().parsebytes(block).raw_items():
        headers.setdefault(key.lower(), value[:8192])
    if not headers:
        raise ValueError('header')

    def field(key):
        return mail_imap._header(headers.get(key, '')).replace('\x00', '')

    return dict(subject=field('subject'), sender=field('from'), recipient=field('to'),
                date=date or mail_imap._date(field('date')), size=int(size), messageId=field('message-id'))


def header(im, uid, size):
    raw, date = _read(im, uid, 'HEADER', _HEADER_LIMIT)
    return _fields(raw, date, size)


def inspect_message(im, uid, size, download=False):
    raw, date = _read(im, uid, '', mail_content.MAX_MESSAGE)
    if download:
        return Response(raw, content_type='message/rfc822', headers={
            'Content-Disposition': f'attachment; filename="message-{int(uid)}.eml"',
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
        })
    result = _fields(raw, date, size)
    plain, rich, files = mail_content.parts(mail_content.parse(raw))
    text = mail_content.body_text(plain or rich)
    truncated = len(text) > 500000
    if not plain and rich:
        text = BeautifulSoup(text[:500000], 'html.parser').get_text('\n', strip=True)
    result.update(actualSize=len(raw), text=text[:_TEXT_LIMIT].replace('\x00', ''),
                  textTruncated=truncated or len(text) > _TEXT_LIMIT,
                  attachments=[dict(name=info['name'], size=info['size']) for info, _, _ in files])
    return result


def lookup(im, uids):
    sizes = {}
    for uid, meta, _ in mail_imap._fetch(im, list(map(int, uids)), '(UID RFC822.SIZE)'):
        match = re.search(rb'\bRFC822\.SIZE (\d+)\b', meta, re.I)
        if match:
            sizes[str(uid)] = int(match[1])
    results = []
    for uid in uids:
        try:
            fields = header(im, uid, sizes.get(uid, 0))
        except (ValueError, IndexError, Problem):
            fields = dict(unavailable=True)
        fields.update(uid=uid, size=sizes.get(uid))
        results.append(fields)
    return results


def _literal(im, uid, section, offset=None, count=0):
    partial = '' if offset is None else f'<{offset}.{count}>'
    attrs = 'UID FLAGS INTERNALDATE' if not section and offset is None else 'UID'
    query = f'({attrs} BODY.PEEK[{section}]{partial})'
    rows = list(mail_imap._fetch(im, [int(uid)], query))
    if len(rows) != 1:
        raise ValueError('FETCH')
    _, meta, literals = rows[0]
    origin = b'' if offset is None else f'<{offset}>'.encode()
    pattern = rb'BODY\[' + section.encode() + rb'\]' + origin + rb' \{(\d+)\}'
    lengths = re.findall(pattern, meta, re.I)
    if (re.findall(rb'(?:\(| )UID (\d+)\b', meta, re.I) != [uid.encode()]
            or len(literals) != 1 or not isinstance(literals[0], bytes)
            or lengths != [str(len(literals[0])).encode()]
            or len(literals[0]) > (count or mail_content.MAX_MESSAGE)):
        raise ValueError('literal')
    return literals[0], meta


def _segments(im, uid, chunk, check):
    data = bytearray()
    for _ in range(mail_content.MAX_MESSAGE // chunk + 1):
        check()
        try:
            block, _ = _literal(im, uid, '', len(data), chunk)
        except (ValueError, Problem, IndexError):
            return None
        if len(data) + len(block) > mail_content.MAX_MESSAGE:
            return None
        data.extend(block)
        if len(block) < chunk:
            return data
    return None


def _verify(im, uid, size, check):
    checks = []
    result = dict(subject='', sender='', recipient='', date='', messageId='', size=size,
                  actualSize=0, text='', attachments=[], checks=checks, compatible=False,
                  reason=tr('无法确认邮件完整性', 'Message integrity could not be confirmed'))

    def record(name, ok, length=0, detail=''):
        checks.append(dict(name=name, ok=bool(ok), size=length, detail=detail or (
            tr('通过', 'Passed') if ok else tr('读取失败或数据不一致', 'Read failed or inconsistent data'))))

    if not re.fullmatch(r'[1-9]\d{0,9}', uid, re.ASCII) or not mail_imap._uid(int(uid)) or not 0 < size <= mail_content.MAX_MESSAGE:
        record(tr('读取限制', 'Read limits'), False, size, tr('UID 或邮件大小超出范围', 'UID or size out of range'))
        return result, None

    def read(section):
        check()
        try:
            return _literal(im, uid, section)
        except (ValueError, Problem, IndexError):
            return None, b''

    raw, meta = read('')
    length = result['actualSize'] = len(raw or b'')
    record(tr('标准 BODY.PEEK[]', 'Standard BODY.PEEK[]'), raw, length)
    for chunk in (256 * 1024, 1024 * 1024):
        data = _segments(im, uid, chunk, check)
        record(tr('分段读取', 'Partial read') + f' {chunk // 1024} KiB',
               raw and data == raw, len(data or b''))
        del data
    headers, _ = read('HEADER')
    body, _ = read('TEXT')
    split = re.search(br'\r?\n\r?\n', (raw or b'')[:_HEADER_LIMIT + 4])
    record(tr('独立 HEADER', 'Independent HEADER'), split and headers == raw[:split.end()], len(headers or b''))
    record(tr('独立 TEXT', 'Independent TEXT'), split and body == raw[split.end():], len(body or b''))
    del body
    stamps = re.findall(rb'INTERNALDATE ("[ 0-9]\d-[a-z]{3}-\d{4} \d\d:\d\d:\d\d [+-](?:[01]\d|2[0-3])[0-5]\d")', meta, re.I)
    date = stamps[0].decode() if len(stamps) == 1 else ''
    received = mail_imap._date(date[1:-1]) if date else ''
    record(tr('收件时间', 'Received time'), received, detail=received)
    groups = re.findall(rb'FLAGS \(([^()]*)\)', meta, re.I)
    record(tr('邮件标记', 'Message flags'), len(groups) == 1)
    flags = ' '.join(flag.decode() for flag in (groups[0].split() if groups else [])
                     if flag.lower() in (b'\\seen', b'\\answered', b'\\flagged', b'\\draft')
                     or re.fullmatch(rb'[a-zA-Z0-9$._+-]{1,100}', flag))
    check()
    valid = False
    try:
        result.update(_fields(raw or headers or b'', received, size))
        msg = mail_content.parse(raw)
        plain, rich, files = mail_content.parts(msg)
        text = mail_content.body_text(plain or rich)
        if not plain and rich:
            text = BeautifulSoup(text[:500000], 'html.parser').get_text('\n', strip=True)
        result['text'] = text.replace('\x00', '')[:4000]
        result['attachments'] = [dict(name=info['name'], size=len(data)) for info, data, _ in files]
        for part in msg.walk():
            if not part.is_multipart():
                part.get_payload(decode=True)
            if part.defects:
                break
        else:
            valid = True
    except (Problem, ValueError, TypeError, LookupError, RecursionError, AttributeError):
        pass
    record(tr('MIME 与附件', 'MIME and attachments'), valid, sum(item['size'] for item in result['attachments']))
    consistent = all(item['ok'] for item in checks)
    stable = bool(raw and split and received and len(groups) == 1 and b'\x00' not in raw
                  and not re.search(br'(?<!\r)\n|\r(?!\n)', raw))
    result['compatible'] = stable and consistent and abs(length - size) <= 4 and (length == size or length >= 1024)
    result['manual'] = stable and length != size and not result['compatible']
    if result['manual']:
        result['digest'] = hashlib.sha256(raw).hexdigest()
    record(tr('声明大小 RFC822.SIZE', 'Reported RFC822.SIZE'), length == size, size,
           tr(f'声明 {size} 字节，实际 {length} 字节', f'Reported {size} bytes, read {length} bytes'))
    if result['compatible']:
        result['reason'] = (tr('交叉读取一致，大小偏差在 4 字节内，可确认后兼容迁移。', 'Reads agree within 4 bytes. Confirm to copy.')
                            if length != size else tr('各读取方式的字节一致', 'All reads agree'))
        return result, (raw, flags, date)
    if 0 < length < size:
        result['reason'] = tr('实际字节少于声明大小，可能已截断', 'Fewer bytes than reported; possible truncation')
    return result, (raw, flags, date) if result['manual'] else None


def diagnose(im, uid, size, check=lambda: None):
    return _verify(im, uid, size, check)[0]


def compatible_message(im, uid, size, job, output):
    report, verified = _verify(im, uid, size, job.check)
    manual = job.mode == 'retain'
    if manual:
        allowed = report.get('manual') and report['digest'] == job.review_digest
    else:
        allowed = report['compatible'] and (report['actualSize'] == size or job.mode in ('compat', 'compatAll'))
    if not allowed or verified is None:
        raise ValueError('inconsistent')
    raw, flags, date = verified
    if manual:
        raw = b'X-PEM-Migration: possibly-incomplete\r\n' + raw
        flags = (flags + ' \\Flagged').strip() if '\\flagged' not in flags.lower() else flags
    job.check()
    if output.write(raw) != len(raw):
        output.seek(0)
        output.truncate()
        raise OSError('short write')
    return flags, date
