import re
from email.parser import BytesHeaderParser

from bs4 import BeautifulSoup
from flask import Response

import mail_content
import mail_imap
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
