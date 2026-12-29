import re
import stat
import struct
import zipfile
import zlib
from io import BytesIO

import mail_content as content
import mail_imap as mailbox
from language import tr
from poste import Problem


MAX_FILES = 100
MAX_MESSAGES = 200
MAX_EXPANDED = 64 * content.MIB
MAX_ENTRIES = 1000
MAX_RATIO = 100
_ENVELOPE = re.compile(br'(?m)^From [^\r\n]{1,998}\r?\n')
_HEADER = re.compile(br'[!-9;-~]{1,998}:')
_DATE = re.compile(br'\b\d{1,2}:\d\d(?::\d\d)?\b')


def _invalid_zip():
    raise Problem(tr('ZIP 损坏、路径不安全或格式不支持。仅支持未加密的存储和 Deflate。',
                     'Damaged ZIP, unsafe path or unsupported format. Use unencrypted Store or Deflate.'))


def _check_directory(raw):
    # Bound the central directory before ZipFile allocates one ZipInfo per entry.
    end = raw.rfind(b'PK\x05\x06', max(0, len(raw) - 65557))
    if end < 0 or len(raw) < end + 22 or raw[max(0, end - 20):end].startswith(b'PK\x06\x07'):
        _invalid_zip()
    disk, start, local, total, size, offset, comment = struct.unpack_from('<4H2IH', raw, end + 4)
    if disk or start or local != total or offset + size != end or end + 22 + comment != len(raw):
        _invalid_zip()
    if total > MAX_ENTRIES or size > content.MIB:
        raise Problem(tr('ZIP 最多 1000 项，中央目录上限 1 MiB。', 'ZIP limit: 1,000 entries and a 1 MiB central directory.'))
    for _ in range(total):
        if offset + 46 > end or raw[offset:offset + 4] != b'PK\x01\x02':
            _invalid_zip()
        offset += 46 + sum(struct.unpack_from('<3H', raw, offset + 28))
    if offset != end:
        _invalid_zip()


def _members(archive):
    names = set()
    expanded = 0
    for item in archive.infolist():
        name = item.orig_filename
        path = name.removesuffix('/').split('/')
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (len(name) > 512 or re.search(r'[\x00-\x1f\x7f\\]|^[A-Za-z]:', name)
                or any(part in ('', '.', '..') for part in path) or name in names
                or kind not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                or item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            _invalid_zip()
        names.add(name)
        expanded += item.file_size
        if expanded > MAX_EXPANDED or item.file_size > MAX_RATIO * item.compress_size:
            raise Problem(tr('ZIP 解压总量上限 64 MiB，单项压缩比上限 100:1。',
                             'ZIP limit: 64 MiB expanded and 100:1 compression per entry.'))
        if item.is_dir() or '__MACOSX' in path or path[-1].startswith('._') or 'tmp' in path[:-1]:
            continue
        if len(path) > 1 and path[-2] in ('cur', 'new'):
            yield item, 'eml'
        elif name.lower().endswith('.eml'):
            yield item, 'eml'
        elif name.lower().endswith(('.mbox', '.mbx')):
            yield item, 'mbox'
        elif '.' not in path[-1]:
            yield item, 'auto'


def _mbox(raw):
    first = _ENVELOPE.match(raw)
    if not first:
        raise Problem(tr('Mbox 缺少有效的 From 分隔行。', 'Missing valid Mbox From separator.'))
    start = first.end()
    for match in _ENVELOPE.finditer(raw, start):
        if _DATE.search(match[0]) or _HEADER.match(raw, match.end()):
            yield raw[start:match.start()]
            start = match.end()
    yield raw[start:]


def _add(messages, name, raw, kind):
    if kind == 'auto' and not raw.startswith(b'From '):
        return
    for index, message in enumerate((raw,) if kind == 'eml' else _mbox(raw), 1):
        if len(messages) >= MAX_MESSAGES:
            raise Problem(tr('单批最多 200 封，请拆分后导入。', 'Split into batches of up to 200 messages.'))
        if kind == 'eml':
            messages.append((name, message))
        else:
            message = re.sub(br'(?m)^>(?=>*From )', b'', message)
            messages.append((f'{name} #{index}', message))


def _unpack(raw, name):
    messages = []
    _check_directory(raw)
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            entries = list(_members(archive))
            for item, kind in entries:
                with archive.open(item) as stream:
                    data = stream.read(item.file_size + 1)
                if len(data) != item.file_size:
                    _invalid_zip()
                _add(messages, f'{name} / {item.filename}', data, kind)
    except (zipfile.BadZipFile, RuntimeError, ValueError, EOFError, OSError, struct.error, zlib.error):
        _invalid_zip()
    if not messages:
        raise Problem(tr('ZIP 中未找到 EML、Mbox 或 Maildir 的 cur/new 邮件。',
                         'No EML, Mbox or Maildir cur/new messages found in ZIP.'))
    return messages


def _messages(files):
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise Problem(tr('每批请选择 1–100 个文件。', 'Select 1–100 files per batch.'))
    messages = []
    size = 0
    for item in files:
        if not isinstance(item, dict):
            content.invalid()
        name = content.line(item.get('name'), 512)
        raw = content.decode(item.get('raw'), content.MAX_MESSAGE)
        size += len(raw)
        if size > content.MAX_MESSAGE:
            raise Problem(tr('每批文件总量上限 20 MiB。', 'Maximum combined file size: 20 MiB per batch.'), 413)
        if name.lower().endswith('.eml'):
            _add(messages, name, raw, 'eml')
        elif len(files) != 1:
            raise Problem(tr('Mbox 和 ZIP 须单独提交。', 'Submit Mbox and ZIP files individually.'))
        elif name.lower().endswith('.zip'):
            return _unpack(raw, name)
        elif name.lower().endswith(('.mbox', '.mbx')) or raw.startswith(b'From '):
            _add(messages, name, raw, 'mbox')
        else:
            raise Problem(tr('请选择 EML、Mbox 或 ZIP。', 'Select EML, Mbox or ZIP.'))
    return messages


def import_files(body, imap):
    folder = body.get('folder')
    if 'files' not in body:
        raw = content.decode(body.get('raw'), content.MAX_MESSAGE)
        content.parse(raw)
        with imap() as im:
            mailbox.append_message(im, folder, raw, seen=False)
        return dict(ok=True)

    try:
        messages = _messages(body['files'])
    except Problem as exc:
        return dict(ok=True, rejected=exc.message)
    imported = 0
    uncertain = False
    failures = []
    with imap() as im:
        for name, raw in messages:
            try:
                content.parse(raw)
                mailbox.append_message(im, folder, raw, seen=False)
                imported += 1
            except Problem as exc:
                failures.append(dict(name=name, reason=exc.message))
                if exc.__cause__ is not None and exc.code == 502:
                    uncertain = True
                    break
    return dict(ok=True, imported=imported, failures=failures, uncertain=uncertain,
                skipped=len(messages) - imported - len(failures))
