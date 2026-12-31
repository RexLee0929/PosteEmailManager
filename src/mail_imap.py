import base64
import hashlib
import imaplib
import re
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.errors import HeaderParseError, MessageError
from email.header import decode_header
from email.parser import BytesHeaderParser, BytesParser
from email.utils import parsedate_to_datetime
from functools import wraps
from html.parser import HTMLParser

from language import tr
from poste import Problem
from timezones import zone


_FOLDERS = {
    'inbox': ('收件箱', 'INBOX'),
    'drafts': ('草稿箱', 'Drafts', 'Draft', '草稿'),
    'sent': ('已发送', 'Sent', 'Sent Messages', 'Sent Items', '已发送邮件'),
    'junk': ('垃圾邮件', 'Junk', 'Spam', 'Junk E-mail'),
    'trash': ('垃圾桶', 'Trash', 'Deleted Messages', 'Deleted Items', '已删除', '废纸篓'),
    'archive': ('归档', 'Archive', 'Archives', 'All Mail'),
}
_SORT = {'date': 'DATE', 'from': 'FROM', 'to': 'TO', 'subject': 'SUBJECT',
         'size': 'SIZE', 'arrival': 'ARRIVAL'}
_FLAGS = {'read': '+FLAGS.SILENT', 'unread': '-FLAGS.SILENT',
          'flag': '+FLAGS.SILENT', 'unflag': '-FLAGS.SILENT'}
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
_MAX_UID = 2**32 - 1
_MAX_BYTES = 20 * 1024 * 1024
_WINDOW = 512
_SORT_WINDOW = 10000


def _guard(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (imaplib.IMAP4.error, OSError, EOFError, ValueError, IndexError, OverflowError) as exc:
            raise Problem(tr('邮件服务器通信或响应异常', 'IMAP communication or response error'), 502) from exc
    return call


def _require(condition):
    if not condition:
        raise Problem(tr('邮箱操作参数无效', 'Invalid mailbox parameters'))


def _ok(result):
    status, data = result
    if status != 'OK':
        raise Problem(tr('邮件服务器拒绝操作', 'IMAP operation rejected'), 502)
    return data


def _caps(im):
    if not hasattr(im, '_mail_caps'):
        im._mail_caps = frozenset(b' '.join(_ok(im.capability())).upper().split())
    return set(im._mail_caps)


def validate_folder(folder):
    _require(isinstance(folder, str) and (folder in _FOLDERS or re.fullmatch(r'custom-[a-f0-9]{64}', folder)))


def _quote(name):
    if re.search(rb'[\x00-\x1f\x7f]', name):
        raise ValueError('mailbox')
    return b'"' + name.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'


def _decode_name(name, utf8):
    if utf8:
        return name.decode('utf-8', 'replace')

    def shift(match):
        token = match[1].replace(',', '/')
        if not token:
            return '&'
        return base64.b64decode(token + '=' * (-len(token) % 4)).decode('utf-16-be')
    return re.sub(r'&([A-Za-z0-9+,]*)-', shift, name.decode('ascii'))


class Mailboxes(dict):
    def __init__(self):
        super().__init__(inbox=b'INBOX')
        self.labels = {}


@_guard
def mailboxes(im, statuses=None, *, custom=True):
    found = Mailboxes()
    selectable = {}
    aliases = {}
    prefix = b''
    listing = None
    if statuses is not None and ('LIST-STATUS' in getattr(im, 'capabilities', ()) or b'LIST-STATUS' in _caps(im)):
        try:
            im.response('STATUS')
            code, data = im.list('""', '* RETURN (STATUS (MESSAGES UNSEEN UIDVALIDITY UIDNEXT))')
            if code == 'OK':
                listing = data
                for raw in im.response('STATUS')[1]:
                    if not isinstance(raw, bytes):
                        continue
                    name, sep, fields = raw.rpartition(b' (')
                    if sep and fields.endswith(b')'):
                        if name.startswith(b'"') and name.endswith(b'"'):
                            name = re.sub(rb'\\(.)', rb'\1', name[1:-1])
                        statuses[b'INBOX' if name.upper() == b'INBOX' else name] = fields
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            listing = None
    if listing is None:
        listing = _ok(im.list('""', '*'))
    for item in listing:
        line = item[0] if isinstance(item, tuple) else item
        if not line:
            continue
        match = re.fullmatch(rb'\(([^)]*)\) (NIL|"(?:\\.|[^"\\])*") (.+)', line, re.I)
        if not match:
            continue
        flags, delimiter, name = match.groups()
        flags = flags.lower().split()
        if b'\\noselect' in flags or b'\\nonexistent' in flags:
            continue
        if isinstance(item, tuple):
            name = item[1]
        elif name.startswith(b'"') and name.endswith(b'"'):
            name = re.sub(rb'\\(.)', rb'\1', name[1:-1])
        if not name or name.upper() == b'INBOX':
            continue
        sep = re.sub(rb'\\(.)', rb'\1', delimiter[1:-1]) if delimiter.startswith(b'"') else b''
        selectable[name] = sep
        if sep and name.upper().startswith(b'INBOX' + sep):
            prefix = name[:5 + len(sep)]
        special = next((key for key in _FOLDERS if key != 'inbox' and b'\\' + key.encode() in flags), None)
        if special:
            found.setdefault(special, name)
    if prefix and not all(name.startswith(prefix) for name in selectable):
        prefix = b''
    assigned = set(found.values())
    for name, sep in selectable.items():
        if name in assigned:
            continue
        leaf = name[len(prefix):]
        if sep and sep in leaf:
            continue
        try:
            aliases[_decode_name(leaf, im.utf8_enabled).casefold()] = name
        except ValueError:
            continue
    for key, names in _FOLDERS.items():
        for alias in (*names[1:], names[0]):
            if alias.casefold() in aliases:
                found.setdefault(key, aliases[alias.casefold()])
                break
    if custom:
        assigned = set(found.values())
        for name, sep in selectable.items():
            if name in assigned:
                continue
            key = 'custom-' + hashlib.sha256(name).hexdigest()
            found[key] = name
            parts = name.split(sep) if sep else [name]
            try:
                found.labels[key] = ' / '.join(_decode_name(part, im.utf8_enabled) for part in parts)
            except ValueError:
                found.labels[key] = name.decode('utf-8', 'replace')
    return found, prefix


def _target(im, folder, boxes, prefix):
    if folder in boxes:
        return _quote(boxes[folder])
    if folder not in _FOLDERS:
        _stale()
    name = _quote(prefix + _FOLDERS[folder][1].encode())
    result = im.create(name)
    if result[0] != 'OK':
        existing, _ = mailboxes(im)
        if folder in existing:
            return _quote(existing[folder])
        _ok(result)
    return name


@_guard
def ensure_folders(im, targets):
    if not targets:
        return
    boxes, prefix = mailboxes(im)
    for folder in targets:
        _require(folder in ('archive', 'trash', 'junk'))
        name = _target(im, folder, boxes, prefix)
        if name != _quote(_FOLDERS[folder][1].encode()):
            raise Problem(tr('目标文件夹与 Poste.io 默认名称不一致，请检查邮箱设置。',
                             'The destination differs from the Poste.io folder name. Check your mailbox settings.'), 409)


@_guard
def folders(im: imaplib.IMAP4_SSL, boxes=None, statuses=None) -> list[dict]:
    if statuses is None:
        statuses = {}
    if boxes is None:
        boxes, _ = mailboxes(im, statuses)
    result = []
    labels = {key: tr(names[0], names[1] if key != 'inbox' else 'Inbox') for key, names in _FOLDERS.items()}
    labels.update(sorted(boxes.labels.items(), key=lambda item: item[1].casefold()))
    for key, label in labels.items():
        total = unread = 0
        counts = {}
        if key in boxes:
            fields = statuses.get(boxes[key])
            if fields is None:
                data = _ok(im.status(_quote(boxes[key]), '(MESSAGES UNSEEN UIDVALIDITY UIDNEXT)'))
                if not data or not isinstance(data[-1], bytes):
                    raise ValueError('STATUS')
                fields = data[-1]
            counts = dict(re.findall(rb'(MESSAGES|UNSEEN|UIDVALIDITY|UIDNEXT) (\d+)', fields.upper()))
            if not {b'MESSAGES', b'UNSEEN', b'UIDVALIDITY', b'UIDNEXT'} <= counts.keys():
                raise ValueError('STATUS')
            total, unread = int(counts[b'MESSAGES']), int(counts[b'UNSEEN'])
        result.append(dict(id=key, name=label,
                           unread=unread, total=total, validity=counts.get(b'UIDVALIDITY', b'').decode(),
                           uidNext=int(counts.get(b'UIDNEXT', 0))))
    return result


def _uid(value):
    return type(value) is int and 1 <= value <= _MAX_UID


def _validity(value):
    _require(isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,9}', value) and _uid(int(value)))


def validate_message(folder, uid, validity):
    validate_folder(folder)
    _require(_uid(uid))
    _validity(validity)


def _stale():
    raise Problem(tr('邮件或文件夹已变更，请刷新', 'Message or mailbox changed; refresh the list'), 409)


def _select(im, name, expected=None, write=False):
    exists = _ok(im.select(_quote(name), readonly=not write))[0]
    if not exists or not exists.isdigit():
        raise ValueError('EXISTS')
    count = int(exists)
    token = im.response('UIDVALIDITY')[1][0]
    if not token or not token.isdigit() or not _uid(int(token)):
        raise ValueError('UIDVALIDITY')
    validity = str(int(token))
    if expected is not None and expected != validity:
        _stale()
    return count, validity


def _fetch(im, ids, attrs):
    requested = set(ids)
    parts = []
    literals = []
    for item in _ok(im.uid('FETCH', ','.join(map(str, ids)), attrs)):
        if isinstance(item, tuple):
            parts.append(item[0])
            literals.append(item[1])
            continue
        if item is None:
            continue
        parts.append(item)
        meta = b' '.join(parts)
        match = re.search(rb'\bUID (\d+)\b', meta, re.I)
        if match and int(match[1]) in requested:
            yield int(match[1]), meta, literals
        parts, literals = [], []
    if parts:
        raise ValueError('FETCH')


def _header(value):
    if not value:
        return ''
    text = value.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')
    try:
        chunks = []
        for part, charset in decode_header(text):
            if isinstance(part, bytes):
                try:
                    part = part.decode(charset or 'utf-8', 'replace')
                except (LookupError, ValueError):
                    part = part.decode('utf-8', 'replace')
            chunks.append(part)
        text = ''.join(chunks)
    except (ValueError, HeaderParseError):
        pass
    return ' '.join(text.split())[:1024]


def _date(value):
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, IndexError):
        return ''


def _flags(im, ids):
    result = {}
    if ids:
        for uid, meta, _ in _fetch(im, ids, '(UID FLAGS)'):
            match = re.search(rb'\bFLAGS \(([^)]*)\)', meta, re.I)
            if match:
                bits = match[1].lower().split()
                result[uid] = dict(seen=b'\\seen' in bits, flagged=b'\\flagged' in bits)
    return result


@_guard
def message_flags(im, folder, validity, ids, write=False):
    _require(isinstance(ids, list) and 1 <= len(ids) <= 100 and all(map(_uid, ids)))
    if folder == 'inbox':
        _validity(validity)
        _select(im, b'INBOX', validity, write)
    else:
        _source(im, folder, validity, write=write)
    return _flags(im, ids)


def _rows(im, ids, structure=True):
    attrs = '(UID FLAGS INTERNALDATE RFC822.SIZE ' + ('BODYSTRUCTURE ' if structure else '') + \
            'BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT)]<0.16384>)'
    rows = {}
    for start in range(0, len(ids), 40):
        for uid, meta, literals in _fetch(im, ids[start:start + 40], attrs):
            if not literals:
                continue
            index = next((i for i, part in enumerate(re.split(rb'\{\d+\}', meta)[:-1])
                          if b'BODY[HEADER.FIELDS' in part.upper()), None)
            if index is None:
                continue
            parsed = BytesHeaderParser().parsebytes(literals[index])
            header = {name.title(): value for name, value in parsed.raw_items()}
            flags = re.search(rb'\bFLAGS \(([^)]*)\)', meta, re.I)
            size = re.search(rb'\bRFC822\.SIZE (\d+)', meta, re.I)
            arrival = re.search(rb'\bINTERNALDATE "([^"]+)"', meta, re.I)
            if not flags or not size or not arrival:
                raise ValueError('FETCH metadata')
            received = _date(arrival[1].decode('ascii').replace('-', ' ', 2))
            bits = flags[1].lower().split()
            attachment = bool(re.search(rb'"(?:ATTACHMENT|(?:FILE)?NAME(?:\*\d*)?\*?)"', meta, re.I))
            rows[uid] = dict(uid=uid, subject=_header(header.get('Subject')), sender=_header(header.get('From')),
                             to=_header(header.get('To')), date=_date(str(header.get('Date', ''))) or received,
                             size=int(size[1]), seen=b'\\seen' in bits, flagged=b'\\flagged' in bits,
                             attachment=attachment, arrival=received)
    return rows


class _HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ('head', 'script', 'style', 'template'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ('head', 'script', 'style', 'template'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _summary(text):
    if re.search(r'[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]', text):
        return ''
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if re.match(r'^(?:--\S+|(?:Content-(?:Type|Disposition|Transfer-Encoding)|MIME-Version):)', line, re.I):
            break
        if re.fullmatch(r'[A-Za-z0-9+/]{6,}={1,2}', line):
            break
        if re.search(r'(?:^|\s)[A-Za-z0-9+/]{32,}={0,2}(?:\s|$)|(?:=[0-9A-Fa-f]{2}){5,}', line):
            break
        lines.append(line)
    text = ' '.join(' '.join(lines).split())[:256].rstrip('\ufffd')
    return '' if '\ufffd' in text else text


def _mime_preview(header, body):
    if not header.strip() and not header.endswith(b'\n'):
        return ''
    if body.lower().count(b'content-type:') > 40 or body.count(b'\n--') > 80:
        return ''
    try:
        message = BytesParser(policy=policy.default).parsebytes(header.rstrip(b'\r\n') + b'\r\n\r\n' + body)
        part = message.get_body(preferencelist=('plain', 'html'))
        if part is None or part.get_filename() or part.get_content_type() not in ('text/plain', 'text/html'):
            return ''
        encoding = str(part.get('Content-Transfer-Encoding', '7bit')).lower().strip()
        if encoding not in ('7bit', '8bit', 'base64', 'quoted-printable'):
            return ''
        if encoding == 'base64':
            encoded = b''.join(part.get_payload().encode('ascii').split())
            payload = base64.b64decode(encoded[:len(encoded) // 4 * 4], validate=True)
        else:
            payload = part.get_payload(decode=True)
        if not payload:
            return ''
        charset = part.get_content_charset() or 'utf-8'
        text = payload.decode('gb18030' if charset in ('gb2312', 'gbk') else charset, 'replace')
        if part.get_content_type() == 'text/html':
            parser = _HtmlText()
            parser.feed(text)
            text = ' '.join(parser.parts)
        return _summary(text)
    except (ValueError, TypeError, LookupError, MessageError, RecursionError, AssertionError):
        return ''


def _previews(im, caps, rows):
    for row in rows:
        row['preview'] = ''
    by_uid = {row['uid']: row for row in rows}
    ids = list(by_uid)
    for start in range(0, len(ids), 40):
        batch = ids[start:start + 40]
        if b'PREVIEW' in caps:
            try:
                for uid, meta, literals in _fetch(im, batch, '(UID PREVIEW)'):
                    match = re.search(rb'\bPREVIEW "((?:[^"\\]|\\.)*)"', meta, re.I)
                    if match:
                        raw = re.sub(rb'\\(.)', rb'\1', match[1])
                    elif literals and re.search(rb'\bPREVIEW \{\d+\}', meta, re.I):
                        raw = literals[0]
                    else:
                        continue
                    by_uid[uid]['preview'] = _summary(raw[:4096].decode('utf-8', 'replace'))
            except imaplib.IMAP4.abort:
                raise
            except (imaplib.IMAP4.error, Problem):
                caps.discard(b'PREVIEW')
        missing = [uid for uid in batch if not by_uid[uid]['preview']]
        if not missing:
            continue
        attrs = ('(UID BODY.PEEK[HEADER.FIELDS (CONTENT-TYPE CONTENT-TRANSFER-ENCODING '
                 'CONTENT-DISPOSITION)]<0.2048> BODY.PEEK[TEXT]<0.8192>)')
        for uid, meta, literals in _fetch(im, missing, attrs):
            fields = {}
            for info, data in zip(re.split(rb'\{\d+\}', meta), literals):
                if b'BODY[HEADER.FIELDS' in info.upper():
                    fields['header'] = data
                elif b'BODY[TEXT]' in info.upper():
                    fields['body'] = data
            if len(fields) == 2 and len(fields['header']) < 2048:
                by_uid[uid]['preview'] = _mime_preview(**fields)


SEARCH_FIELDS = {'all': 'TEXT', 'subject': 'SUBJECT', 'from': 'FROM', 'to': 'TO', 'body': 'BODY', 'contains': None}


def _subject_matches(im, ids, offset, query, folder, validity, cache, generation):
    end = min(offset + 200, len(ids))
    matches = []
    needle = query.casefold()
    for start in range(offset // 100 * 100, end, 100):
        group = ids[start:start + 100]
        key = ('subjects', folder, validity, tuple(group))
        subjects = cache.get(*key) if cache else None
        if subjects is None:
            subjects = {}
            for uid, _, parts in _fetch(im, group, '(UID BODY.PEEK[HEADER.FIELDS (SUBJECT)]<0.16384>)'):
                if parts:
                    header = BytesHeaderParser().parsebytes(parts[0])
                    text = next((value for name, value in header.raw_items() if name.lower() == 'subject'), '')
                    subjects[str(uid)] = _header(text).casefold()
            if cache:
                cache.put(generation, 300, subjects, *key)
        matches.extend(uid for uid in ids[max(start, offset):min(start + 100, end)]
                       if needle in subjects.get(str(uid), ''))
    return matches, ids[end - 1] if end < len(ids) else 0


def _criteria(lo, hi, window, query, search_field):
    args = ['UID', f'{lo}:{hi}', 'UNDELETED']
    for op, day in zip(('SINCE', 'BEFORE'), window):
        if day:
            args.extend((op, f'{day.day:02}-{_MONTHS[day.month - 1]}-{day.year}'))
    if query:
        args.append(SEARCH_FIELDS[search_field])
    return args


def _search(im, command, args, query):
    if query:
        im.literal = query.encode('utf-8')
    try:
        return im.uid(command, *args)
    finally:
        im.literal = None


def _bounds(im, caps, lo, hi, window, query, search_field):
    if b'ESEARCH' not in caps:
        return lo, hi, hi - lo + 1
    args = ['RETURN', '(MIN MAX COUNT)']
    if query and not im.utf8_enabled:
        args.extend(('CHARSET', 'UTF-8'))
    im.response('ESEARCH')
    _ok(_search(im, 'SEARCH', args + _criteria(lo, hi, window, query, search_field), query))
    data = im.response('ESEARCH')[1][0]
    if not data:
        raise ValueError('ESEARCH')
    stats = dict(re.findall(rb'\b(MIN|MAX|COUNT) (\d+)', data.upper()))
    if b'COUNT' not in stats:
        raise ValueError('ESEARCH COUNT')
    count = int(stats[b'COUNT'])
    if count == 0:
        return lo, hi, 0
    minimum, maximum = int(stats.get(b'MIN', 0)), int(stats.get(b'MAX', 0))
    if not lo <= minimum <= maximum <= hi:
        raise ValueError('ESEARCH range')
    return minimum, maximum, count


def _ordered(im, caps, criteria, query, sort, descending):
    data = None
    if b'SORT' in caps:
        key = ('REVERSE ' if descending else '') + _SORT[sort]
        try:
            status, result = _search(im, 'SORT', [f'({key})', 'UTF-8', *criteria], query)
            if status == 'OK':
                data = result
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            pass
        if data is None:
            return None
    fallback = data is None
    if fallback:
        charset = ['CHARSET', 'UTF-8'] if query and not im.utf8_enabled else []
        data = _ok(_search(im, 'SEARCH', charset + criteria, query))
    ids = [int(token) for line in data if line for token in line.split()]
    if len(ids) > (_WINDOW if fallback else _SORT_WINDOW) or not all(map(_uid, ids)):
        raise ValueError('UID result')
    if fallback and len(ids) > 1:
        rows = _rows(im, ids, structure=False)
        field = 'sender' if sort == 'from' else sort
        ids = sorted(rows, key=lambda uid: rows[uid][field] if sort == 'size' else rows[uid][field].casefold(),
                     reverse=descending)
    return ids


def today():
    return datetime.now(zone()).date()


def _page(cursor, key, validity, ceiling, days):
    if not cursor:
        return ((today() - timedelta(days=days - 1),) if days else ()), 1, ceiling, 0, 0, False, False, False
    fields = cursor.split('.')
    _require(len(fields) == 11 and key == fields[0] and all(re.fullmatch(r'[0-9]{1,10}', x) for x in fields[1:]))
    if fields[1] != validity:
        _stale()
    day, end, lo, hi, last, split, partial, fallback, more = map(int, fields[2:])
    _require(((days and 1 <= day <= today().toordinal() and (not end or day < end <= day + 365))
              or (not days and day == end == 0))
             and 1 <= lo <= hi <= ceiling and (not last or lo <= last <= hi)
             and partial in (0, 1) and fallback in (0, 1) and more in (0, 1)
             and split in (0, _WINDOW if fallback else _SORT_WINDOW)
             and (not split or (last and partial and hi - lo >= split)))
    return tuple(date.fromordinal(n) for n in (day, end) if n), lo, hi, last, split, bool(partial), bool(fallback), bool(more)


@_guard
def listing(im: imaplib.IMAP4_SSL, folder: str, query: str, sort: str, descending: bool,
            cursor: str, limit: int, preview: bool = False, days=0, step=7, boxes=None, cache=None, generation=None,
            search_field='all') -> dict:
    _require(isinstance(search_field, str) and search_field in SEARCH_FIELDS)
    _require(type(days) is int and 0 <= days <= 365 and type(step) is int and 1 <= step <= 365)
    validate_folder(folder)
    _require(type(preview) is bool and isinstance(query, str) and len(query) <= 256 and all(c.isprintable() for c in query)
             and isinstance(sort, str) and sort in _SORT and type(descending) is bool
             and isinstance(cursor, str) and len(cursor) <= 128 and type(limit) is int and 1 <= limit <= 100)
    query = query.strip()
    if boxes is None:
        boxes, _ = mailboxes(im)
    empty = dict(rows=[], next='', validity='', partialSort=False)
    if folder not in boxes:
        if cursor:
            _stale()
        return empty
    count, validity = _select(im, boxes[folder])
    empty['validity'] = validity
    if not count:
        if cursor:
            _stale()
        return empty
    uidnext = im.response('UIDNEXT')[1][0]
    if not uidnext or not uidnext.isdigit() or not _uid(int(uidnext) - 1):
        raise ValueError('UIDNEXT')
    ceiling = int(uidnext) - 1
    key = hashlib.sha256(f'{folder}:{sort}:{descending}:{days}:{step}:{search_field}:{query}'.encode()).hexdigest()[:16]
    fragment = query if search_field == 'contains' else ''
    if fragment:
        query = ''
    window, lo, hi, last, split, partial, fallback, more = _page(cursor, key, validity, ceiling, days)
    caps = _caps(im)
    if fallback:
        caps.discard(b'SORT')
    elif last and b'SORT' not in caps:
        _stale()

    def token():
        start = window[0].toordinal() if window else 0
        end = window[1].toordinal() if len(window) == 2 else 0
        return (f'{key}.{validity}.{start}.{end}.{lo}.{hi}.{last}.{split}.'
                f'{int(partial)}.{int(b"SORT" not in caps)}.{int(more)}')

    def advance():
        nonlocal lo, hi, window, more
        if lo <= hi:
            return True
        if not window or window[0] == date.min:
            return False
        end = window[0]
        lo, hi = 1, ceiling
        older = (None, end)
        if b'ESEARCH' in caps:
            if not _bounds(im, caps, lo, hi, older, query, search_field)[2]:
                return False
        elif not more:
            return False
        more = False
        window = (date.fromordinal(max(1, end.toordinal() - step)), end)
        return True

    def search_key():
        return ('search', folder, validity, ceiling, count, key, lo, hi, split, b'SORT' in caps)

    initial = window
    for _ in range(8):
        ids = cache.get(*search_key()) if cache and (query or fragment) and last else None
        if ids is None and not split:
            lo, hi, matches = _bounds(im, caps, lo, hi, window, query, search_field)
            if not matches:
                if last:
                    _stale()
                lo = hi + 1
                return dict(rows=[], next=token() if advance() else '', validity=validity, partialSort=partial)
            width = _SORT_WINDOW if b'SORT' in caps else _WINDOW
            if min(count, matches) > width:
                split = width
                partial = True
        left, right = lo, hi
        if split:
            if descending:
                left = hi - split + 1
            else:
                right = lo + split - 1
        if ids is None:
            criteria = _criteria(left, right, window, query, search_field)
            ids = _ordered(im, caps, criteria, query, sort, descending)
            if cache and (query or fragment) and ids and len(ids) > limit:
                cache.put(generation, 60, ids, *search_key())
        if ids is None:
            if last:
                _stale()
            caps.discard(b'SORT')
            split = 0
            continue
        offset = scanned = 0
        if last:
            if last not in ids:
                _stale()
            offset = ids.index(last) + 1
        if fragment:
            ids, scanned = _subject_matches(im, ids, offset, fragment, folder, validity, cache, generation)
        elif offset:
            ids = ids[offset:]
        if len(ids) > limit or scanned:
            last = ids[limit - 1] if len(ids) > limit else scanned
            following = token()
        else:
            if window and b'ESEARCH' not in caps and not more:
                charset = ['CHARSET', 'UTF-8'] if query and not im.utf8_enabled else []
                older = _criteria(left, right, (None, window[0]), query, search_field)
                more = any(_ok(_search(im, 'SEARCH', charset + older, query)))
            last = split = 0
            if descending:
                hi = left - 1
            else:
                lo = right + 1
            following = token() if advance() else ''
        if ids or scanned or not following or window != initial:
            page = ids[:limit]
            saved = {}
            if cache:
                for uid in page:
                    row = cache.get('row', folder, validity, uid, preview)
                    if row is not None:
                        saved[uid] = row
            fetched = _rows(im, [uid for uid in page if uid not in saved])
            for row in fetched.values():
                row.pop('arrival')
            if preview and fetched:
                _previews(im, caps, list(fetched.values()))
            if cache:
                for uid, row in fetched.items():
                    cache.put(generation, 28800, row, 'row', folder, validity, uid, preview)
            for uid, flags in _flags(im, list(saved)).items():
                fetched[uid] = dict(saved[uid], **flags)
            rows = [fetched[uid] for uid in page if uid in fetched]
            return dict(rows=rows, next=following, validity=validity, partialSort=partial)
    return dict(rows=[], next=token(), validity=validity, partialSort=partial)


def _source(im, folder, validity, write=False):
    validate_folder(folder)
    _validity(validity)
    boxes, prefix = mailboxes(im)
    if folder not in boxes:
        _stale()
    _select(im, boxes[folder], validity, write)
    return boxes, prefix


def _too_large():
    raise Problem(tr('单封邮件上限为 20 MiB', 'The message size limit is 20 MiB'), 413)


@_guard
def read_message(im, folder, uid, validity, write=False):
    _require(_uid(uid))
    if folder == 'inbox':
        _select(im, b'INBOX', validity, write)
    else:
        _source(im, folder, validity, write=write)
    for _, meta, literals in _fetch(im, [uid], '(UID FLAGS RFC822.SIZE BODY.PEEK[]<0.65536>)'):
        size = re.search(rb'\bRFC822\.SIZE (\d+)', meta, re.I)
        if not size:
            continue
        expected = int(size[1])
        if expected > _MAX_BYTES:
            _too_large()
        flags = re.search(rb'\bFLAGS \(([^)]*)\)', meta, re.I)
        seen = bool(flags and b'\\seen' in flags[1].lower().split())
        if len(literals) == 1 and len(literals[0]) == expected:
            return literals[0], seen
        for _, _, literals in _fetch(im, [uid], f'(UID BODY.PEEK[]<0.{_MAX_BYTES + 1}>)'):
            if len(literals) != 1:
                continue
            raw = literals[0]
            if len(raw) > _MAX_BYTES:
                _too_large()
            if len(raw) != expected:
                raise Problem(tr('邮件读取不完整', 'Incomplete message received'), 502)
            return raw, seen
    _stale()


def raw_message(im, folder, uid, validity):
    return read_message(im, folder, uid, validity)[0]


@_guard
def mark_seen(im, uid):
    _require(_uid(uid))
    _ok(im.uid('STORE', str(uid), '+FLAGS.SILENT', r'(\Seen)'))


@_guard
def mutate(im: imaplib.IMAP4_SSL, folder: str, uids: list[int], validity: str,
           action: str, destination: str = '') -> None:
    _require(isinstance(uids, list) and 1 <= len(uids) <= 100 and all(map(_uid, uids))
             and len(set(uids)) == len(uids) and isinstance(action, str)
             and action in (*_FLAGS, 'move', 'copy', 'delete') and isinstance(destination, str))
    if action in ('move', 'copy'):
        validate_folder(destination)
        _require(folder != destination)
    else:
        _require(not destination)
    if action == 'delete' and folder != 'trash':
        action, destination = 'move', 'trash'
    boxes, prefix = _source(im, folder, validity, write=True)
    if {uid for uid, _, _ in _fetch(im, uids, '(UID)')} != set(uids):
        _stale()
    ids = ','.join(map(str, uids))
    if action in _FLAGS:
        flag = r'(\Seen)' if action in ('read', 'unread') else r'(\Flagged)'
        _ok(im.uid('STORE', ids, _FLAGS[action], flag))
        return
    caps = _caps(im)
    native = action == 'move' and b'MOVE' in caps
    if action != 'copy' and not native and b'UIDPLUS' not in caps:
        raise Problem(tr('服务器不支持安全移除指定邮件', 'Server lacks targeted message removal'), 501)
    if destination:
        target = _target(im, destination, boxes, prefix)
        if target == _quote(boxes[folder]):
            _stale()
        _ok(im.uid('MOVE' if native else 'COPY', ids, target))
        if native or action == 'copy':
            return
    _ok(im.uid('STORE', ids, '+FLAGS.SILENT', r'(\Deleted)'))
    _ok(im.uid('EXPUNGE', ids))


@_guard
def append_message(im: imaplib.IMAP4_SSL, folder: str, raw: bytes, seen: bool = True) -> None:
    validate_folder(folder)
    _require(isinstance(raw, bytes) and raw and type(seen) is bool)
    if len(raw) > _MAX_BYTES or len(raw) + raw.count(b'\r') + raw.count(b'\n') - 2 * raw.count(b'\r\n') > _MAX_BYTES:
        _too_large()
    boxes, prefix = mailboxes(im)
    target = _target(im, folder, boxes, prefix)
    flags = [r'\Seen'] if seen else []
    if folder == 'drafts':
        flags.append(r'\Draft')
    _ok(im.append(target, ' '.join(flags) or None, None, raw))
