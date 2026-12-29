import json
import os
import re
import stat
from email import policy
from email.parser import BytesParser, BytesHeaderParser
from pathlib import Path

from bs4 import BeautifulSoup
from activity import _open
from site_context import site_env
from poste import Problem


def folder(*parts):
    root = site_env('PEM_POSTE_DATA')
    if not root:
        raise Problem('需要在服务器接入 Poste.io 的只读数据目录 PEM_POSTE_DATA', 503)
    path = Path(root)
    if not path.is_absolute() or path.is_symlink():
        raise Problem('请配置只读数据目录的绝对路径', 503)
    for part in parts:
        path /= part
        if path.is_symlink() or not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
            raise Problem('邮件目录不可用，请检查只读挂载和权限', 503)
    return path


def mail_stream(path):
    root = Path(site_env('PEM_POSTE_DATA'))
    return _open(root, *path.relative_to(root).parts)


def read_mail(path, queued, header_only=False):
    try:
        with mail_stream(path) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Problem('邮件文件不可用')
            if queued:
                offset = int.from_bytes(f.read(4), 'big')
                if not 0 < offset < min(info.st_size, 2_000_000):
                    raise Problem('队列文件格式不兼容')
                f.seek(offset, 1)
            limit = 65536 if header_only else 6 * 1024 * 1024
            raw = f.read(limit)
            if raw.lower().count(b'content-type: multipart/') > 30 or raw.count(b'\n--') > 800 or raw.count(b'\n') > 150000:
                raise Problem('邮件结构过于复杂，已停止预览')
            parser = BytesHeaderParser if header_only else BytesParser
            mail = parser(policy=policy.default).parsebytes(raw)
            result = dict(file=path.name, size=info.st_size, modified=int(info.st_mtime * 1000),
                          subject=str(mail.get('Subject', ''))[:512], sender=str(mail.get('From', ''))[:512],
                          recipients=[str(mail.get('To', ''))[:1024]], truncated=f.tell() < info.st_size)
            if header_only:
                return result
            result['headers'] = [[k, str(v)[:2048]] for k, v in list(mail.items())[:80]]
            result['attachments'] = [dict(name=str(p.get_filename() or '未命名')[:250], type=p.get_content_type(),
                                          size=len(p.get_payload(decode=True) or b'')) for p in mail.walk()
                                     if p.get_filename() or p.get_content_disposition() == 'attachment'][:64]
            body = mail.get_body(preferencelist=('plain', 'html'))
            text = ''
            if body:
                try:
                    text = body.get_content(errors='replace')
                except LookupError:
                    text = (body.get_payload(decode=True) or b'').decode(errors='replace')
                if body.get_content_type() == 'text/html':
                    text = BeautifulSoup(text[:400000], 'html.parser').get_text(' ', strip=True)
            result['truncated'] |= len(text) > 200000
            result['text'] = text[:200000]
            return result
    except OSError as exc:
        raise Problem('邮件已移出或当前服务没有读取权限', 409) from exc
    except (ValueError, RecursionError, TypeError, UnicodeError, IndexError) as exc:
        raise Problem('无法安全解析这封邮件', 422) from exc


def envelope(file):
    meta = file.with_name(file.name + '.meta')
    try:
        with mail_stream(meta) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            data = json.loads(f.read(65536))
            if not isinstance(data, dict) or data.get('transaction') != file.name or not isinstance(data.get('to'), list):
                return None
            return dict(ip=str(data.get('ip', ''))[:64], sender=str(data.get('from', ''))[:254],
                        recipients=[str(v)[:254] for v in data['to'][:40]])
    except (OSError, ValueError, RecursionError):
        return None


def matches_mail(row, query):
    envelope = row.get('envelope') or {}
    fields = [row.get(k) for k in ('file', 'sender', 'subject', 'domain', 'uid', 'kind')]
    fields.extend([envelope.get('ip'), envelope.get('sender')])
    fields.extend(row.get('recipients') or [])
    fields.extend(envelope.get('recipients') or [])
    return any(query in str(v).casefold() for v in fields if v)


def quarantine_files(day, page=1, size=20, query='', offset=None):
    base = folder('quarantine')
    days = sorted((p.name for p in base.iterdir() if re.fullmatch(r'\d{8}', p.name) and p.is_dir() and not p.is_symlink()), reverse=True)
    if not days:
        return dict(days=[], day='', items=[], errors=0, more=False, total=0, page=1, size=size)
    if day not in days:
        day = days[0]
    files = sorted((f for f in folder('quarantine', day).iterdir() if re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', f.name) and not f.name.endswith('.meta') and f.is_file() and not f.is_symlink()), reverse=True)
    items, errors = [], 0
    start = offset if offset is not None else (page - 1) * size
    end = start
    for file in files[start:start + (500 if query else size)]:
        try:
            row = dict(read_mail(file, False, True), kind='quarantine', day=day, envelope=envelope(file))
            if not query or matches_mail(row, query):
                if len(items) == size:
                    break
                items.append(row)
        except Problem:
            errors += 1
        end += 1
    return dict(days=days, day=day, items=items, errors=errors, total=len(files), size=size,
                next=end, more=end < len(files))


def message(kind, day, filename):
    location = folder('quarantine', day) if kind == 'quarantine' else folder('queue', kind)
    return read_mail(location / filename, kind != 'quarantine')
