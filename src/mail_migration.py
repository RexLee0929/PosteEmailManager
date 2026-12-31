import hashlib
import imaplib
import mmap
import re
import secrets
import ssl
import tempfile
from contextlib import contextmanager, suppress
from threading import RLock, Thread
from urllib.parse import quote

from flask import g, request

import mail_imap
import sites
import webmail
from language import tr
from poste import Problem, address
from release import VERSION
from site_context import using_site
from store import Session, log, value


_jobs = {}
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
        self.server = g.server
        self.data = dict(id=secrets.token_hex(16), provider=provider, source=source, target=target,
                         state='running', phase='target', folder='', folders=0, finished=0,
                         copied=0, empty=0, total=0, failed=0, errors=[], stopping=False)

    def update(self, **fields):
        with _guard:
            self.data.update(fields)

    def check(self):
        if self.data['stopping']:
            raise Cancelled()

    def issue(self, code, uid=''):
        with _guard:
            self.data['failed'] += 1
            if len(self.data['errors']) < 20:
                self.data['errors'].append(dict(folder=self.data['folder'], code=code, uid=uid))

    def audit(self, state):
        d = self.data
        with Session.begin() as db:
            log(db, self.ip, '邮箱迁移 · ' + state,
                f"{d['source']} → {d['target']} · +{d['copied']} / ={d['empty']} / !{d['failed']}")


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


def require_empty(job, dst, name=None):
    job.update(phase='check', folder='')
    try:
        folders = folder_list(dst) if name is None else [name]
        for folder in folders:
            job.check()
            job.update(folder=mail_imap._decode_name(folder, dst.utf8_enabled))
            result = mail_imap._ok(dst.select(mail_imap._quote(folder), readonly=True))
            if not result or not isinstance(result[0], bytes) or not result[0].isdigit():
                raise ValueError('EXISTS')
            if int(result[0]):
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
        if offset > size or not raw:
            raise ValueError('partial message')


def append_file(im, name, flags, date, file):
    if file.tell() <= _chunk:
        file.seek(0)
        return im.append(name, flags, date, file.read())
    file.flush()
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as literal:
        im.literal = literal
        return im._simple_command('APPEND', name, f'({flags})', imaplib.Time2Internaldate(date))


def copy_folder(job, src, dst, name, dest, exists):
    job.update(phase='scan', folder=mail_imap._decode_name(name, False))
    count = int(mail_imap._ok(src.select(mail_imap._quote(name), readonly=True))[0])
    if not count:
        job.update(empty=job.data['empty'] + 1)
        return
    job.update(total=job.data['total'] + count)
    messages = message_sizes(src, count, job)
    target = mail_imap._quote(dest)
    ready = False
    job.update(phase='copy')
    for uid, size in messages.items():
        try:
            with tempfile.SpooledTemporaryFile(max_size=_chunk) as file:
                flags, date = read_message(src, uid, size, job, file)
                job.check()
                if not ready:
                    if not job.data['copied']:
                        exists = dest in require_empty(job, dst)
                    elif exists:
                        require_empty(job, dst, dest)
                    job.update(phase='copy', folder=mail_imap._decode_name(name, False))
                    if not exists:
                        mail_imap._ok(dst.create(target))
                        mail_imap._ok(dst.subscribe(target))
                    ready = True
                job.check()
                status, response = append_file(dst, target, flags, date, file)
                if status != 'OK':
                    if 'QUOTA' in str(response).upper():
                        job.issue('quota', uid)
                        raise QuotaExceeded()
                    job.issue('append', uid)
                    continue
                job.update(copied=job.data['copied'] + 1)
        except (ValueError, IndexError, Problem):
            job.issue('message', uid)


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
                existing = require_empty(job, dst)
                job.update(phase='source')
                with source(d['source'], source_password) as src:
                    job.update(phase='folders')
                    plan = list(folder_plan(src, dst, existing))
                    job.update(folders=len(plan))
                    for item in plan:
                        job.check()
                        try:
                            copy_folder(job, src, dst, *item)
                        except QuotaExceeded:
                            return
                        except (ValueError, IndexError, Problem):
                            job.issue('folder')
                        job.update(finished=d['finished'] + 1)
                    state = 'partial' if d['failed'] else 'done'
        except TargetCheckFailed as exc:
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
                    job.update(state=state)


def register(app, poste, field, fresh, lock):
    @app.route('/api/webmail/migration', methods=['GET', 'POST'])
    def mail_migration():
        with Session() as db:
            server = value(db, 'server')
        key = g.site, server, g.owner
        if request.method == 'GET':
            with _guard:
                job = _jobs.get(key)
                return dict(job=job.data.copy() if job else None)
        action = field('action')
        if action == 'cancel':
            with _guard:
                job = _jobs.get(key)
                if not job or job.data['id'] != field('id'):
                    raise Problem(tr('任务已变更，请刷新。', 'The job changed. Refresh to continue.'), 409)
                if job.data['state'] == 'running':
                    job.update(stopping=True)
                return dict(job=job.data.copy())
        fresh()
        provider, source, target = field('provider'), address(field('source')), address(field('target'))
        if action != 'start' or provider not in ('163', 'poste') or source == target:
            raise Problem(tr('请选择不同的源邮箱和目标邮箱。', 'Choose distinct source and target mailboxes.'))
        if provider == '163' and not source.endswith('@163.com'):
            raise Problem(tr('请填写 @163.com 邮箱。', 'Enter an @163.com mailbox.'))
        passwords = field('sourcePassword', 1024, False), field('targetPassword', 1024, False)
        if any(not p or '\r' in p or '\n' in p for p in passwords) or (provider == '163' and not passwords[0].isascii()):
            raise Problem(tr('请检查密码或授权码。', 'Check the passwords or authorization code.'))
        webmail.check_rate('webmail.login', g.ip)
        client = poste()
        for email in ([target, source] if provider == 'poste' else [target]):
            box = client.call('boxes/' + quote(email))
            if (box.get('address', '').lower() != email or box.get('disabled') or box.get('redirect_only')
                    or (box.get('super_admin') and email != g.admin)):
                raise Problem(tr('请选择当前邮局可用的收信邮箱。', 'Choose an active mailbox on this server.'), 403)
        with lock, sites.gate, _guard:
            running = [task for task in _jobs.values() if task.data['state'] == 'running']
            if len(running) >= 3 or any(task.site == g.site for task in running):
                raise Problem(tr('已有迁移任务运行中，请稍后重试。', 'A migration is running. Try again later.'), 409)
            webmail.connection_settings()
            config = {k: getattr(g, k) for k in ('server', 'imap_policy', 'imap_host', 'imap_port', 'imap_security')}
            job = Job(provider, source, target)
            job.audit('start')
            sites.active[g.site] += 1
            try:
                Thread(target=run, args=(app, job, config, *passwords), daemon=True, name='pem-migration').start()
            except RuntimeError:
                sites.active[g.site] -= 1
                raise
            _jobs[key] = job
            return dict(job=job.data.copy())
