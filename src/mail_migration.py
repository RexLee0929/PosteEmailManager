import hashlib
import imaplib
import mmap
import re
import secrets
import ssl
import tempfile
import time
from contextlib import contextmanager, suppress
from copy import deepcopy
from threading import RLock, Thread
from urllib.parse import quote

from flask import g, request

import mail_access
import mail_imap
import migration_checkpoint as checkpoint
import migration_compare
import migration_diagnostics as diagnostics
import sites
import webmail
from language import tr
from poste import Problem, address
from release import VERSION
from site_context import using_site
from store import Session, log, value


_jobs = {}
_previews = {}
_guard = RLock()
_chunk = 4 * 1024 * 1024


class Cancelled(Exception):
    pass


class TargetCheckFailed(Exception):
    pass


class QuotaExceeded(Exception):
    pass


class Job:
    def __init__(self, provider, source, target):
        self.site, self.owner, self.ip = g.site, g.owner, g.ip
        self.server = getattr(g, 'server', '')
        self.folders = []
        self.inflight = None
        self.mode, self.selected = 'start', None
        self.data = dict(id=secrets.token_hex(16), provider=provider, source=source, target=target,
                         state='running', phase='target', folder='', folders=0, finished=0,
                         copied=0, empty=0, total=0, failed=0, errors=[], stopping=False, items=[])

    def snapshot(self):
        with _guard:
            d = self.data
            failed = sum(bool(e.get('token')) for e in d['errors'])
            skipped = sum(f.get('skipped', 0) for f in self.folders)
            pending = max(0, d['total'] - d['copied'] - failed - d.get('ignored', 0))
            errors = d['errors'][:10] if d['state'] == 'running' else d['errors']
            return dict(d, items=[row.copy() for row in d['items']], errors=[describe(e) for e in errors],
                        failedMessages=failed, pending=pending, skipped=skipped,
                        recoverable=d['state'] in ('cancelled', 'partial', 'failed'))

    def resolve(self, index, uid):
        d = self.data
        d['errors'] = [e for e in d['errors'] if (e.get('index'), e['uid']) != (index, uid)]
        d['failed'] = len(d['errors'])

    def copied(self, index, uid, target_uid):
        with _guard:
            folder = self.folders[index]
            folder['chain'] = checkpoint.chain(folder['chain'], target_uid)
            folder['cursor'] = max(folder['cursor'], int(uid))
            self.data['items'][index]['copied'] += 1
            self.data['copied'] += 1
            if self.inflight and self.inflight.get('decision'):
                self.data.setdefault('decisions', []).append(self.inflight['decision'])
            self.inflight = None
            if self.data['errors']:
                self.resolve(index, uid)

    def update(self, **fields):
        with _guard:
            self.data.update(fields)

    def check(self):
        if self.data['stopping']:
            raise Cancelled()

    def issue(self, code, uid='', **extra):
        with _guard:
            if uid:
                self.resolve(extra['index'], uid)
            self.data['failed'] += 1
            self.data['errors'].append(dict(folder=self.data['folder'], code=code, uid=uid, **extra))

    def failure(self, src, index, uid, size, code, actual=None):
        info = dict(size=size, token=secrets.token_hex(16), index=index)
        if actual is not None:
            info['actualSize'] = actual
        if code not in ('network', 'uncertain'):
            with suppress(Exception):
                info.update(diagnostics.header(src, uid, size))
        self.issue(code, uid, **info)
        checkpoint.save(self)

    def audit(self, state):
        d = self.data
        with Session.begin() as db:
            log(db, self.ip, '邮箱迁移 · ' + state,
                f"{d['source']} → {d['target']} · +{d['copied']} / ={d['empty']} / !{d['failed']}")


def describe(error):
    reasons = {
        'literal': ('未返回唯一的邮件数据块。', 'Missing or ambiguous IMAP literal.'),
        'UID': ('返回的 UID 与请求不符。', 'UID mismatch.'),
        'offset': ('分段读取偏移量不符。', 'Unexpected partial FETCH offset.'),
        'INTERNALDATE': ('缺少有效的收件时间。', 'Invalid or missing INTERNALDATE.'),
        'size': ('实际字节数与服务器报告不符。', 'Byte count differs from RFC822.SIZE.'),
        'message': ('源服务器拒绝读取或返回格式异常。', 'Source FETCH rejected or malformed.'),
        'append': ('目标拒绝写入，请检查单封大小和写入权限。', 'APPEND rejected. Check size and permissions.'),
        'quota': ('目标邮箱配额不足。', 'Destination quota exceeded.'),
        'network': ('IMAP 连接中断，请恢复后重试。', 'IMAP connection interrupted.'),
        'interrupted': ('进程中断，已载入加密检查点。', 'Process interrupted. Loaded the encrypted checkpoint.'),
        'uncertain': ('写入结果待核对，恢复时将比对目标邮件内容。', 'Write unconfirmed. Resume to verify destination content.'),
        'destination': ('目标目录或邮件 UID 已变化，已暂停以避免重复写入。', 'Destination changed. Stopped to prevent duplicates.'),
        'sourceChanged': ('源目录 UIDVALIDITY 或原邮件集合已变化，无法安全续传。', 'Source UIDVALIDITY or original UID set changed.'),
        'uidplus': ('目标服务器缺少 UIDPLUS，无法核对写入。', 'Destination lacks UIDPLUS.'),
        'storage': ('无法保存迁移检查点，请检查数据目录。', 'Cannot save migration checkpoint.'),
    }
    result = error.copy()
    result.pop('index', None)
    if error['code'] in reasons:
        result['detail'] = tr(*reasons[error['code']])
    return result


@contextmanager
def netease(email, password):
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    im = imaplib.IMAP4_SSL('imap.163.com', 993, ssl_context=ctx, timeout=45)
    try:
        im.login(email, password)
        if 'ID' in im.capabilities:
            mail_imap._ok(im.xatom('ID', f'("name" "PosteEmailManager" "version" "{VERSION}" "vendor" "RexLee0929")'))
        yield im
    finally:
        with suppress(OSError, imaplib.IMAP4.error):
            im.logout()


@contextmanager
def local_mail(email, password):
    g.mail_user, g.password, g.mail_sid = email, password, secrets.token_hex(32)
    with webmail.imap() as im:
        g.password = ''
        im.sock.settimeout(60)
        yield im


def folder_list(im):
    result = {}
    for item in mail_imap._ok(im.list('""', '*')):
        if not item:
            continue
        line = item[0] if isinstance(item, tuple) else item
        match = re.fullmatch(rb'\(([^)]*)\) +(NIL|"(?:\\.|[^"\\])*") +(.+)', line, re.I)
        if not match:
            raise ValueError('LIST')
        flags, delimiter, name = match.groups()
        if set(flags.lower().split()) & {b'\\noselect', b'\\nonexistent'}:
            continue
        if isinstance(item, tuple):
            name = item[1]
        elif name.startswith(b'"') and name.endswith(b'"'):
            name = re.sub(rb'\\(.)', rb'\1', name[1:-1])
        mail_imap._quote(name)
        result[b'INBOX' if name.upper() == b'INBOX' else name] = delimiter[1:-1] if delimiter.startswith(b'"') else b''
    if b'INBOX' not in result:
        raise ValueError('INBOX')
    return result


def folder_count(im, name):
    result = mail_imap._ok(im.select(mail_imap._quote(name), readonly=True))
    if not result or not isinstance(result[0], bytes) or not result[0].isdigit():
        raise ValueError('EXISTS')
    return int(result[0])


def probe(email, password, external):
    connect = netease if external else local_mail
    connected = False
    try:
        with connect(email, password) as im:
            connected = True
            items = []
            for name in folder_list(im):
                label = mail_imap._decode_name(name, im.utf8_enabled)
                try:
                    count = folder_count(im, name)
                except (Problem, ValueError, IndexError):
                    count = None
                items.append(dict(name=label, total=count))
            return dict(items=items, total=sum(row['total'] or 0 for row in items),
                        complete=all(row['total'] is not None for row in items))
    except ssl.SSLError:
        raise Problem(tr('IMAP 证书校验失败，请核对主机和证书。', 'Check the IMAP certificate and host.'), 502) from None
    except (imaplib.IMAP4.abort, OSError, EOFError):
        raise Problem(tr('无法连接 IMAP 或连接中断，请检查网络和服务状态。', 'IMAP connection failed. Check network and service status.'), 502) from None
    except (ValueError, IndexError, imaplib.IMAP4.error, Problem) as exc:
        if connected:
            raise Problem(tr('登录成功，但无法读取完整目录，请检查 IMAP 权限。', 'Signed in, but the folder list is unavailable. Check IMAP permissions.'), 502) from None
        if external:
            raise Problem(tr('163 登录失败，请检查邮箱地址、客户端授权码、IMAP 开关及网易安全提醒。', 'Check your 163 address, client authorization code, IMAP settings and security alerts.'), 403) from None
        if isinstance(exc, Problem):
            raise Problem(exc.message, 403 if exc.code == 401 else exc.code) from None
        raise Problem(tr('Poste.io 登录失败，请核对邮箱密码和收信权限。', 'Check the mailbox password and IMAP permissions.'), 403) from None


def require_empty(job, dst, name=None):
    job.update(phase='check', folder='')
    try:
        folders = folder_list(dst) if name is None else [name]
        for folder in folders:
            job.check()
            job.update(folder=mail_imap._decode_name(folder, dst.utf8_enabled))
            if folder_count(dst, folder):
                raise TargetCheckFailed('nonempty')
    except (ValueError, IndexError, Problem, imaplib.IMAP4.error) as exc:
        raise TargetCheckFailed('unchecked') from exc
    job.update(folder='')
    return folders


def folder_plan(src, dst, existing):
    folders = folder_list(src)
    source, root = mail_imap.mailboxes(src, custom=False)
    target, prefix = mail_imap.mailboxes(dst, custom=False)
    special = {name: target.get(key, prefix + mail_imap._FOLDERS[key][1].encode()) for key, name in source.items()}
    separator = existing[b'INBOX']
    used = set(special.values())
    for name, delim in folders.items():
        if name in special:
            dest = special[name]
        else:
            relative = name[len(root):] if root and name.startswith(root) else name
            parts = relative.split(delim) if delim else [relative]
            if separator and separator != delim:
                parts = [part.replace(separator, b'_') for part in parts]
            dest = prefix + (separator or b'_').join(parts)
            if dest in used:
                dest += b'-' + hashlib.sha256(name).hexdigest()[:10].encode()
            used.add(dest)
        yield name, dest, dest in existing


def message_sizes(im, count, job):
    sizes = {}
    for start in range(1, count + 1, 500):
        job.check()
        end = min(count, start + 499)
        for line in mail_imap._ok(im.fetch(f'{start}:{end}', '(UID RFC822.SIZE)')):
            if not isinstance(line, bytes):
                continue
            uid = re.search(rb'\bUID (\d+)\b', line, re.I)
            size = re.search(rb'\bRFC822\.SIZE (\d+)\b', line, re.I)
            if uid and size:
                sizes[uid[1].decode()] = int(size[1])
    if len(sizes) != count:
        raise ValueError('UID count')
    return sizes


def read_message(im, uid, size, job, output):
    offset = 0
    while True:
        job.check()
        attrs = 'UID FLAGS INTERNALDATE' if not offset else 'UID'
        partial = f'<{offset}.{_chunk}>' if size > _chunk else ''
        data = mail_imap._ok(im.uid('FETCH', uid, f'({attrs} BODY.PEEK[]{partial})'))
        literals = [entry for entry in data if isinstance(entry, tuple)]
        if len(literals) != 1:
            raise ValueError('literal')
        head, raw = literals[0]
        meta = head + b' ' + b' '.join(line for line in data if isinstance(line, bytes))
        if not re.search(rb'\bUID ' + uid.encode() + rb'\b', meta, re.I):
            raise ValueError('UID')
        origin = re.search(rb'BODY\[\]<(\d+)>', head, re.I)
        if (int(origin[1]) if origin else 0) != offset:
            raise ValueError('offset')
        if not offset:
            stamp = re.search(rb'INTERNALDATE ("[ 0-9]{2}-[a-z]{3}-\d{4} \d\d:\d\d:\d\d [+-]\d{4}")', meta, re.I)
            if not stamp:
                raise ValueError('INTERNALDATE')
            date = stamp[1].decode()
            flags = ' '.join(flag.decode() for flag in imaplib.ParseFlags(meta)
                             if flag.lower() in (b'\\seen', b'\\answered', b'\\flagged', b'\\draft')
                             or re.fullmatch(rb'[a-zA-Z0-9$._+-]{1,100}', flag))
        output.write(raw)
        offset += len(raw)
        if offset == size:
            return flags, date
        if not partial or offset > size or not raw:
            raise ValueError('size')


def append_file(im, name, flags, date, file):
    if file.tell() <= _chunk:
        file.seek(0)
        return im.append(name, flags, date, file.read())
    file.flush()
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as literal:
        im.literal = literal
        return im._simple_command('APPEND', name, f'({flags})', imaplib.Time2Internaldate(date))


def scan_plan(job, src, plan):
    for name, dest, _ in plan:
        job.check()
        job.update(phase='scan', folder=mail_imap._decode_name(name, src.utf8_enabled))
        try:
            count, validity = mail_imap._select(src, name)
        except (ValueError, IndexError, Problem):
            raise checkpoint.Changed('folder') from None
        else:
            if count:
                row = dict(name=job.data['folder'], target=mail_imap._decode_name(dest, False), total=count, copied=0)
                with _guard:
                    job.data['items'].append(row)
                    job.data['total'] += count
                job.folders.append(dict(name=name.hex(), dest=dest.hex(), validity=validity, cursor=0, chain=''))
            else:
                job.update(empty=job.data['empty'] + 1)
        job.update(finished=job.data['finished'] + 1)
    checkpoint.save(job)


def read_for_copy(src, uid, size, job, file):
    try:
        return read_message(src, uid, size, job, file)
    except ValueError as exc:
        if str(exc) not in ('size', 'offset', 'literal', 'INTERNALDATE'):
            raise
        actual = file.tell()
        file.seek(0)
        file.truncate()
        try:
            return diagnostics.compatible_message(src, uid, size, job, file)
        except ValueError:
            file.seek(actual)
            raise exc from None


def copy_folder(job, src, dst, index, existing):
    row, folder = job.data['items'][index], job.folders[index]
    special = job.mode in ('compat', 'compatAll', 'retain')
    failed = {e['uid']: e for e in job.data['errors'] if e.get('index') == index and e.get('token')}
    if special:
        failed = {uid: e for uid, e in failed.items() if e['code'] == 'size'}
    single = job.mode in ('retry', 'compat', 'retain')
    if row['copied'] + row.get('ignored', 0) == row['total'] or (single and not any(e['token'] == job.selected for e in failed.values())):
        return
    if job.mode in ('retryAll', 'compatAll') and not failed:
        return
    job.update(phase='copy', folder=row['name'])
    name, dest = bytes.fromhex(folder['name']), bytes.fromhex(folder['dest'])
    count, validity = mail_imap._select(src, name)
    scanned = folder.get('sourceCount', row['total'])
    if validity != folder['validity'] or count < scanned:
        raise checkpoint.Changed('sourceChanged')
    folder['skipped'] = count - scanned
    messages = message_sizes(src, scanned, job)
    ids = sorted(messages, key=int)
    fingerprint = hashlib.sha256(','.join(ids).encode()).hexdigest()
    if folder.setdefault('fingerprint', fingerprint) != fingerprint:
        raise checkpoint.Changed('sourceChanged')
    if 'missing' in folder:
        ids = folder['missing']
    target = mail_imap._quote(dest)
    ready = False
    ignored = set(folder.get('ignored', []))
    for uid in ids:
        if uid in ignored or (single and failed.get(uid, {}).get('token') != job.selected):
            continue
        if uid not in failed and (int(uid) <= folder['cursor'] or job.mode in ('retryAll', 'compatAll')):
            continue
        job.check()
        size = messages[uid]
        with tempfile.SpooledTemporaryFile(max_size=_chunk) as file:
            try:
                if special:
                    if size != failed[uid]['size']:
                        raise checkpoint.Changed('sourceChanged')
                    try:
                        flags, date = diagnostics.compatible_message(src, uid, size, job, file)
                    except ValueError:
                        failed[uid]['reviewFailed'] = True
                        continue
                else:
                    flags, date = read_for_copy(src, uid, size, job, file)
            except (imaplib.IMAP4.abort, OSError, EOFError):
                job.failure(src, index, uid, size, 'network', file.tell())
                raise
            except (ValueError, IndexError, Problem, imaplib.IMAP4.error) as exc:
                code = str(exc) if str(exc) in ('size', 'literal', 'UID', 'offset', 'INTERNALDATE') else 'message'
                job.failure(src, index, uid, size, code, file.tell())
                continue
            job.check()
            if not ready:
                if not job.data['copied'] and not job.data.get('smart'):
                    existing = require_empty(job, dst)
                    job.update(phase='copy', folder=row['name'])
                if dest not in existing:
                    mail_imap._ok(dst.create(target))
                    mail_imap._ok(dst.subscribe(target))
                    existing[dest] = b''
                before, epoch = mail_imap._select(dst, dest)
                if before != folder.get('baseline', 0) + row['copied'] or before and epoch != folder['targetValidity']:
                    raise checkpoint.Changed('destination')
                folder['targetValidity'] = epoch
                ready = True
            job.check()
            job.inflight = dict(index=index, uid=uid, size=file.tell(), hash=checkpoint.file_hash(file))
            if special:
                job.inflight['decision'] = dict(folder=row['name'], uid=uid, size=size, writtenSize=job.inflight['size'],
                                                action='retain' if job.mode == 'retain' else 'compat')
            checkpoint.save(job)
            try:
                status, response = append_file(dst, target, flags, date, file)
                if status == 'OK':
                    job.copied(index, uid, checkpoint.accepted(dst, folder))
                    continue
            except (imaplib.IMAP4.error, OSError, EOFError, checkpoint.Changed):
                job.failure(src, index, uid, size, 'uncertain')
                raise
            job.inflight = None
            quota = 'QUOTA' in str(response).upper()
            job.failure(src, index, uid, size, 'quota' if quota else 'append')
            if quota:
                raise QuotaExceeded()


def run(app, job, config, source_password, target_password):
    state = 'failed'
    with app.app_context(), using_site(job.site):
        try:
            for field, val in config.items():
                setattr(g, field, val)
            d = job.data
            source = netease if d['provider'] == '163' else local_mail
            with local_mail(d['target'], target_password) as dst:
                job.check()
                if b'UIDPLUS' not in b' '.join(mail_imap._ok(dst.capability())).upper().split():
                    raise checkpoint.Changed('uidplus')
                planned = bool(job.folders) and d['finished'] == d['folders']
                if job.mode == 'compare':
                    existing = folder_list(dst)
                    job.update(phase='source')
                    with source(d['source'], source_password) as src:
                        job.update(phase='folders')
                        plan = list(folder_plan(src, dst, existing))
                        migration_compare.build_plan(job, src, dst, plan, existing)
                    state = 'ready'
                    return
                if planned:
                    job.update(phase='verify')
                    existing = folder_list(dst)
                    checkpoint.reconcile(job, dst, existing, read_message, _chunk)
                else:
                    existing = require_empty(job, dst)
                job.update(phase='source')
                with source(d['source'], source_password) as src:
                    if not planned:
                        job.update(phase='folders', items=[], total=0, finished=0, empty=0)
                        job.folders = []
                        plan = list(folder_plan(src, dst, existing))
                        job.update(folders=len(plan))
                        scan_plan(job, src, plan)
                    for index in range(len(job.folders)):
                        job.check()
                        copy_folder(job, src, dst, index, existing)
                    state = 'partial' if d['failed'] or d['copied'] + d.get('ignored', 0) < d['total'] else 'done'
        except QuotaExceeded:
            pass
        except (ValueError, IndexError):
            job.issue('destination' if job.data['phase'] == 'verify' else 'folder')
        except (checkpoint.Changed, TargetCheckFailed) as exc:
            job.issue(str(exc))
        except Cancelled:
            state = 'cancelled'
        except ssl.SSLError:
            job.issue('tls')
        except (imaplib.IMAP4.abort, OSError, EOFError):
            job.issue('network')
        except (Problem, imaplib.IMAP4.error):
            job.issue('login' if job.data['phase'] in ('target', 'source') else 'imap')
        except Exception as exc:
            app.logger.error('Mailbox migration: %s', type(exc).__name__)
            job.issue('imap')
        finally:
            try:
                job.audit(state)
            finally:
                with sites.gate, _guard:
                    sites.active[job.site] -= 1
                    if not sites.active[job.site]:
                        del sites.active[job.site]
                    job.update(state=state, stopping=False)
                    if job.mode == 'compare':
                        job.expires = time.monotonic() + 900
                    else:
                        try:
                            checkpoint.save(job)
                        except OSError:
                            job.issue('storage')


def preview(key, token):
    job = _previews.get(key)
    if not job or job.data['id'] != token or job.expires < time.monotonic():
        raise Problem(tr('预览已过期，请重新比对。', 'Preview expired. Compare again.'), 409)
    return job


def current(key):
    job = _jobs.get(key)
    if not job:
        job = checkpoint.restore(key, Job)
        if job:
            _jobs[key] = job
    return job


def inspect_failure(job, error, password, action):
    folder = job.folders[error['index']]
    source = netease if job.data['provider'] == '163' else local_mail
    try:
        with source(job.data['source'], password) as src:
            mail_imap._select(src, bytes.fromhex(folder['name']), folder['validity'])
            args = src, error['uid'], error['size']
            if action == 'review':
                return dict(message=diagnostics.diagnose(*args))
            if action == 'eml':
                return diagnostics.inspect_message(*args, download=True)
            message = diagnostics.header(*args) if action == 'header' else diagnostics.inspect_message(*args)
            return dict(message=message)
    except (ValueError, IndexError, OSError, EOFError, imaplib.IMAP4.error, Problem) as exc:
        if str(exc) == 'literal size':
            raise Problem(tr('内容为空或超过读取限制（邮件 20 MiB，邮件头 256 KiB）。', 'Empty or oversized response (20 MiB mail, 256 KiB headers).')) from None
        raise Problem(tr('读取失败，请检查源邮箱凭据、目录和 UID 是否仍有效。', 'Check source credentials, folder and UID.'), 422) from None


def ignore_failure(key, job, error):
    if job.inflight or error['code'] == 'uncertain':
        raise Problem(tr('请先恢复任务核对写入结果。', 'Resume to reconcile pending writes first.'), 409)
    updated = deepcopy(job)
    index, uid = error['index'], error['uid']
    updated.resolve(index, uid)
    updated.folders[index].setdefault('ignored', []).append(uid)
    d = updated.data
    row = d['items'][index]
    row['ignored'] = row.get('ignored', 0) + 1
    d['ignored'] = d.get('ignored', 0) + 1
    d.setdefault('decisions', []).append(dict(action='ignore', folder=row['name'], uid=uid, size=error['size']))
    if not d['errors'] and d['copied'] + d['ignored'] == d['total']:
        updated.update(state='done')
    updated.update(id=secrets.token_hex(16))
    checkpoint.save(updated)
    _jobs[key] = updated
    updated.audit('ignore')
    return dict(job=updated.snapshot())


def register(app, poste, field, fresh, lock):
    @app.route('/api/webmail/migration', methods=['GET', 'POST'])
    def mail_migration():
        with Session() as db:
            server = value(db, 'server')
        key = g.site, server, g.owner
        if request.method == 'GET':
            with _guard:
                job = preview(key, request.args['comparison']) if 'comparison' in request.args else current(key)
                return dict(job=job.snapshot() if job else None)
        action = field('action')
        if action in ('cancel', 'cancelCompare'):
            with _guard:
                job = preview(key, field('id')) if action == 'cancelCompare' else _jobs.get(key)
                if not job or job.data['id'] != field('id'):
                    raise Problem(tr('任务已变更，请刷新。', 'The job changed. Refresh to continue.'), 409)
                if job.data['state'] == 'running':
                    job.update(stopping=True)
                return dict(job=job.snapshot())
        fresh()
        inspect = action in ('header', 'preview', 'eml', 'review')
        recover = action in ('retry', 'retryAll', 'resume', 'compat', 'compatAll', 'retain', 'ignore')
        if action in ('compat', 'compatAll', 'retain', 'ignore') and field('confirm') != action:
            raise Problem(tr('请先确认操作。', 'Confirm the action first.'), 409)
        job = error = None
        if inspect or recover:
            with _guard:
                job = current(key)
                if not job or job.data['id'] != field('id') or job.data['state'] in ('running', 'done'):
                    raise Problem(tr('迁移任务已变更。', 'Migration changed.'), 409)
                provider, source = job.data['provider'], job.data['source']
                target = '' if inspect else job.data['target']
                if inspect or action in ('retry', 'compat', 'retain', 'ignore'):
                    token = field('token')
                    error = next((e for e in job.data['errors'] if token and e.get('token') == token), None)
                    if not error:
                        raise Problem(tr('未找到该失败邮件。', 'Failed message not found.'), 404)
                    if action == 'ignore':
                        return ignore_failure(key, job, error)
                if action in ('compat', 'compatAll', 'retain'):
                    if not any(e.get('token') and e['code'] == 'size' for e in ([error] if error else job.data['errors'])):
                        raise Problem(tr('仅支持大小不符的失败邮件。', 'Only size mismatches are eligible.'), 409)
                    if action == 'retain' and not re.fullmatch('[0-9a-f]{64}', field('digest')):
                        raise Problem(tr('请先完整诊断此邮件。', 'Review this message first.'), 409)
        else:
            provider = field('provider')
            if action not in ('start', 'compare', 'fill', 'source', 'target', 'lookup', 'diagnose') or provider not in ('163', 'poste'):
                raise Problem(tr('请选择支持的迁移方式。', 'Choose a supported provider.'))
            source = address(field('source')) if action != 'target' else ''
            target = address(field('target')) if action not in ('source', 'lookup', 'diagnose') else ''
        if source == target:
            raise Problem(tr('请选择不同的源邮箱和目标邮箱。', 'Choose distinct source and target mailboxes.'))
        if source and provider == '163' and not source.endswith('@163.com'):
            raise Problem(tr('请填写 @163.com 邮箱。', 'Enter an @163.com mailbox.'))
        src_pwd = field('sourcePassword', 1024, False)
        dst_pwd = field('targetPassword', 1024, False)
        if (source and (not src_pwd or (provider == '163' and not src_pwd.isascii()))) or re.search(r'[\r\n]', src_pwd + dst_pwd):
            raise Problem(tr('请检查密码或授权码。', 'Check the passwords or authorization code.'))
        webmail.check_rate('webmail.login', g.ip)
        client = poste()
        for email in (source if provider == 'poste' else '', target):
            if not email:
                continue
            box = client.call('boxes/' + quote(email))
            if (box.get('address', '').lower() != email or box.get('disabled') or box.get('redirect_only')
                    or (box.get('super_admin') and email != g.admin)):
                raise Problem(tr('请选择当前邮局可用的收信邮箱。', 'Choose an active mailbox on this server.'), 403)
        if action == 'source' and provider == '163':
            return probe(source, src_pwd, True)
        launch = action in ('start', 'compare', 'fill') or recover
        with lock:
            webmail.connection_settings()
            if launch:
                with _guard:
                    for old, task in list(_previews.items()):
                        if task.expires < time.monotonic():
                            del _previews[old]
                    if recover and (_jobs.get(key) is not job or job.data['id'] != field('id')):
                        raise Problem(tr('迁移任务已变更。', 'Migration changed.'), 409)
                    running = [task for pool in (_jobs, _previews) for task in pool.values() if task.data['state'] == 'running']
                    if len(running) >= 3 or any(task.site == g.site for task in running):
                        raise Problem(tr('已有迁移任务运行中，请稍后重试。', 'A migration is running. Try again later.'), 409)
                    if recover and job.data.get('smart') and job.trust != g.trust:
                        raise Problem(tr('邮局连接已变更，请重新比对。', 'Connection changed. Compare again.'), 409)
                    if action == 'fill':
                        job = preview(key, field('id'))
                        d = job.data
                        if (d['state'] != 'ready' or not d['total'] or job.trust != g.trust or
                                (d['provider'], d['source'], d['target']) != (provider, source, target)):
                            raise Problem(tr('预览与当前邮箱不匹配，请重新比对。', 'Mailbox or preview changed. Compare again.'), 409)
            if target and not dst_pwd:
                dst_pwd = mail_access.credential(client, target, create=True)
            if launch:
                if action == 'retain':
                    job.review_digest = field('digest')
                return start_job(app, key, job or Job(provider, source, target), action,
                                 error['token'] if error else None, src_pwd, dst_pwd)
        if action in ('lookup', 'diagnose'):
            uids = list(dict.fromkeys(re.split(r'[\s,，]+', field('uids'))))
            if action == 'diagnose' and len(uids) > 5:
                raise Problem(tr('每批最多诊断 5 封邮件。', 'Diagnose up to five messages per batch.'))
            if not 1 <= len(uids) <= 20 or not all(re.fullmatch('[1-9][0-9]{0,9}', u) and mail_imap._uid(int(u)) for u in uids):
                raise Problem(tr('请填写 1 至 20 个有效 UID。', 'Enter 1–20 valid UIDs.'))
            connect = netease if provider == '163' else local_mail
            try:
                with connect(source, src_pwd) as src:
                    matches = [n for n in folder_list(src) if mail_imap._decode_name(n, src.utf8_enabled) == field('folder', 1024)]
                    if len(matches) != 1:
                        raise ValueError('folder')
                    mail_imap._select(src, matches[0])
                    messages = diagnostics.lookup(src, uids)
                    if action == 'diagnose':
                        for message in messages:
                            if message.get('size'):
                                report = diagnostics.diagnose(src, message['uid'], message['size'])
                                message.pop('unavailable', None)
                                message.update({k: v for k, v in report.items() if v != '' or k not in message})
                    return dict(messages=messages)
            except (OSError, EOFError, ValueError, IndexError, imaplib.IMAP4.error, Problem):
                raise Problem(tr('请重新验证源邮箱并检查目录。', 'Verify the source and folder again.'), 422) from None
        if inspect:
            return inspect_failure(job, error, src_pwd, action)
        return probe(source or target, src_pwd if source else dst_pwd, False)


def start_job(app, key, job, action, token, *passwords):
    with sites.gate, _guard:
        config = {k: getattr(g, k) for k in ('server', 'imap_policy', 'imap_host', 'imap_port', 'imap_security')}
        job.mode, job.selected, job.ip = action, token, g.ip
        errors = [e for e in job.data['errors'] if e.get('token')]
        job.update(id=secrets.token_hex(16), state='running', phase='target', folder='', stopping=False,
                   errors=errors, failed=len(errors))
        job.audit(action)
        if action == 'compare':
            job.expires, job.trust = float('inf'), g.trust
        else:
            job.data.pop('review', None)
            _previews.pop(key, None)
            try:
                checkpoint.save(job)
            except OSError:
                job.update(state='failed')
                raise Problem(tr('无法保存迁移检查点。', 'Cannot save migration checkpoint.'), 503) from None
        sites.active[g.site] += 1
        try:
            Thread(target=run, args=(app, job, config, *passwords), daemon=True, name='pem-migration').start()
        except RuntimeError:
            sites.active[g.site] -= 1
            job.update(state='failed')
            raise
        pool = _previews if action == 'compare' else _jobs
        pool[key] = job
        return dict(job=job.snapshot())
