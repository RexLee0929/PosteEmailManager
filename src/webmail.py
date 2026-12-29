import base64
import imaplib
import json
import re
import secrets
import smtplib
import ssl
import time
import zipfile
from collections import OrderedDict
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from functools import wraps
from io import BytesIO
from threading import RLock, Timer
from urllib.parse import quote, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from flask import Blueprint, current_app, g, jsonify, request, send_file

from mail_cache import MailCache
import mail_content as content
import mail_imap as mailbox
from language import tr
from poste import Poste, Problem, address, tls_context, tls_policy
from site_context import current_site, site_env
from sites import clear_mail_credentials, default_host, mail_endpoint
from store import models, Session, decrypt, digest, encrypt, save, value


bp = Blueprint('webmail', __name__, url_prefix='/webmail')
AVATAR_SOURCES = ('duckduckgo', 'gravatar', 'libravatar')
DEFAULTS = dict(density='normal', showPreview=True, markRead=True, preferHtml=True, remote=False, showAvatars=False, avatarSource=AVATAR_SOURCES[0],
                loadMode='count', initialCount=15, scrollCount=5, searchCount=20, initialDays=7, scrollDays=7,
                showHeaders=False, fontSize=16, signature=True, saveSent=True, confirmSend=False,
                confirmDelete=True, confirmImport=True, requireTLS=False, idle=30)
_guard = RLock()
_sessions = OrderedDict()
_rates = OrderedDict()


def check_rate(endpoint, ip):
    limit = {'webmail.login': 8, 'webmail.send': 15, 'webmail.import_mail': 30}.get(endpoint, 180)
    key = (ip, endpoint if limit != 180 else 'general')
    with _guard:
        now = time.monotonic()
        start, n = _rates.get(key, (now, 0))
        if now - start >= 60:
            start, n = now, 0
        if n >= limit:
            raise Problem('请求频繁，请稍后再试', 429)
        _rates[key] = start, n + 1
        _rates.move_to_end(key)
        if len(_rates) > 8192:
            _rates.popitem(last=False)


def register(app, saved_tls, secure, lock):
    app.extensions['mailbox'] = (saved_tls, secure, lock)
    app.register_blueprint(bp)


def cookie():
    if current_app.config.get('MAIL_GATEWAY'):
        return '__Host-pem-gateway-' + g.site
    name = '__Host-pem-mail' if current_app.extensions['mailbox'][1] else 'pem_mail_dev'
    return name if current_site.get() == 'default' else name + '-' + current_site.get()


def account_key():
    return digest(g.server + '\n' + g.mail_user)


def profile():
    g.prefs = dict(DEFAULTS, idle=g.modules['webmailIdle'])
    g.identities = [dict(email=g.mail_user, name='', replyTo='', signature='')]
    with Session() as db:
        settings = db.get(models().MailProfile, account_key())
        if settings:
            if settings.preferences:
                saved = json.loads(settings.preferences)
                g.prefs.update(saved)
                if saved.get('avatarSource') not in AVATAR_SOURCES:
                    g.prefs.update(showAvatars=False, avatarSource=DEFAULTS['avatarSource'])
            if settings.identities:
                g.identities = json.loads(decrypt(settings.identities))
    return dict(user=g.mail_user, prefs=g.prefs, identities=g.identities)


def slot():
    key = request.headers.get('X-PEM-Mailbox') or request.args.get('slot', '')
    if key and not re.fullmatch('[0-9a-f]{32}', key):
        content.invalid()
    return key


def mail_settings(db):
    server = value(db, 'server')
    defaults = value(db, 'mailDefaults') == 'domain'
    legacy = value(db, 'mailHost') or site_env('PEM_MAIL_HOST')
    settings = {}
    for p in ('imap', 'smtp'):
        prefix = 'PEM_' + p.upper() + '_'
        host = value(db, p + 'Host') or site_env(prefix + 'HOST') or legacy
        if not host:
            host = default_host(server, p) if defaults else urlsplit(server).hostname
        security = value(db, p + 'Security') or site_env(prefix + 'SECURITY') or 'tls'
        port = value(db, p + 'Port') or site_env(prefix + 'PORT') or None
        mode = value(db, p + 'TLS') or value(db, 'mailTLS') or ('system' if defaults else 'inherit')
        pin = value(db, p + 'Pin') or value(db, 'mailPin')
        settings.update(mail_endpoint(p, host, security, port, mode, pin))
    return settings


def connection_settings():
    saved_tls, _, lock = current_app.extensions['mailbox']
    with lock, Session.begin() as db:
        g.server = value(db, 'server')
        if not g.server:
            raise Problem(tr('请先完成邮局绑定。', 'Connect Poste.io before using WebMail.'), 503)
        settings = mail_settings(db)
        g.api_policy = saved_tls(db)
        for p in ('imap', 'smtp'):
            mode = settings[p + 'TLS']
            policy = dict(g.api_policy, inherited=True) if mode == 'inherit' else tls_policy(g.server, mode, pin=settings[p + 'Pin'])
            setattr(g, p + '_policy', policy)
            setattr(g, p + '_host', settings[p + 'Host'])
            setattr(g, p + '_port', settings[p + 'Port'])
            setattr(g, p + '_security', settings[p + 'Security'])
        g.trust = digest(json.dumps([current_site.get(), g.server, settings, g.imap_policy, g.smtp_policy], sort_keys=True))
        previous = value(db, 'mailTrust')
        if previous != g.trust:
            external = any(site_env('PEM_' + p.upper() + '_' + key.upper()) and not value(db, p + key)
                           for p in ('imap', 'smtp') for key in ('Host', 'Port', 'Security'))
            if previous or external:
                clear_mail_credentials(db)
                invalidate_site(g.server)
            save(db, 'mailTrust', g.trust)
    g.mail_user = ''


@bp.before_request
def authorize():
    if request.endpoint == 'webmail.home':
        return
    if request.method == 'GET':
        check_rate(request.endpoint, g.ip)
    if request.endpoint == 'webmail.state' and not g.site:
        g.mail_user = ''
        return
    connection_settings()
    tab = slot()
    if tab and not g.get('login'):
        if request.endpoint == 'webmail.state':
            return
        raise Problem(tr('管理后台会话已过期。', 'Admin session expired.'), 401)
    g.mail_sid = digest(g.sid + ':' + tab) if tab else digest(request.cookies.get(cookie(), ''))
    if request.endpoint == 'webmail.login':
        if tab:
            content.invalid()
        return
    now = time.monotonic()
    with _guard:
        item = _sessions.get(g.mail_sid)
        if item and (item['ip'] != g.ip or item['epoch'] != g.mail_epoch or item['trust'] != g.trust or now > item['expires'] or now > item['deadline']):
            drop_session(g.mail_sid)
            item = None
        if item:
            g.mail_item = item
            g.mail_user, g.password = item['user'], decrypt(item['password'])
    if item and (request.headers.get('X-PEM-User', g.mail_user) != g.mail_user or
                 request.args.get('view', item['view']) != item['view']):
        return jsonify(mailboxChanged=True, error=tr('邮箱会话已切换，请重新打开邮箱。', 'The active mailbox changed. Reopen WebMail.')), 409
    if request.endpoint == 'webmail.logout':
        return
    if not item:
        if request.endpoint == 'webmail.state':
            return
        raise Problem(tr('请重新登录 WebMail。', 'Sign in to WebMail again.'), 401)
    profile()
    if request.args.get('background') != '1':
        with _guard:
            item['expires'] = now + g.prefs['idle'] * 60


@bp.before_request
def read_body():
    if request.method == 'POST':
        if request.endpoint == 'webmail.render':
            request.max_content_length = 6 * 1024 * 1024
        if request.endpoint in ('webmail.send', 'webmail.draft', 'webmail.import_mail'):
            request.max_content_length = 29 * 1024 * 1024
        g.body = request.get_json()
        if not isinstance(g.body, dict):
            raise Problem(tr('需要 JSON 对象', 'Expected a JSON object'))


@bp.errorhandler(ssl.SSLError)
def tls_error(error):
    return jsonify(error=tr('邮件服务器 TLS 验证失败，请检查主机名及证书。','Mail server TLS verification failed. Check the host and certificate.')), 502


@bp.errorhandler(imaplib.IMAP4.error)
@bp.errorhandler(OSError)
def connection_error(error):
    return jsonify(error=tr('邮件服务器未能完成请求，请检查服务和连接。', 'The mail server could not complete the request. Check the connection.')), 502


def context(policy):
    if policy['mode'] == 'test':
        raise Problem(tr('WebMail 需要验证邮件服务器证书，请选择 CA 或固定指纹。',
                         'WebMail requires certificate verification. Choose a CA or a pinned fingerprint.'), 403)
    if policy['mode'] == 'system' and not policy.get('inherited'):
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        return ctx
    return tls_context(tls_policy(g.server, policy['mode'], ca=policy.get('ca', ''), pin=policy.get('pin', '')))


def verify(sock, policy):
    if not isinstance(sock, ssl.SSLSocket) or not sock.version():
        raise ssl.SSLError('TLS required')
    if policy['mode'] == 'pin':
        cert = x509.load_der_x509_certificate(sock.getpeercert(binary_form=True))
        if not secrets.compare_digest(cert.fingerprint(hashes.SHA256()).hex(), policy['pin']) or not cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc:
            raise ssl.SSLError('Mail certificate mismatch')


_idle = OrderedDict()


def close_idle(view):
    with _guard:
        entry = _idle.pop(view, None)
        if entry:
            entry[3].cancel()
            with suppress(OSError, imaplib.IMAP4.error):
                entry[0].shutdown()


def expire_idle(view, im):
    with _guard:
        if view in _idle and _idle[view][0] is im and time.monotonic() >= _idle[view][2]:
            close_idle(view)


@contextmanager
def imap():
    from outbound import configured
    proxy = configured(g.server, g.imap_host)
    item = g.get('mail_item')
    reusable = item and request.endpoint in ('webmail.message', 'webmail.listing', 'webmail.folders')
    im = None
    if reusable:
        with _guard:
            check_session()
            entry = _idle.pop(item['view'], None)
        if entry:
            conn, route, until, timer = entry
            timer.cancel()
            try:
                if route == proxy and time.monotonic() < until and conn.noop()[0] == 'OK':
                    verify(conn.sock, g.imap_policy)
                    im = conn
            except (OSError, imaplib.IMAP4.error, EOFError):
                pass
            if im is None:
                with suppress(OSError, imaplib.IMAP4.error):
                    conn.shutdown()
    if im is None:
        im = connect_imap(proxy)
    try:
        if item:
            with _guard:
                check_session()
        yield im
        if reusable:
            with _guard:
                check_session()
                view = item['view']
                close_idle(view)
                if len(_idle) >= 32:
                    close_idle(next(iter(_idle)))
                ttl = min(45, min(item['deadline'], item['expires']) - time.monotonic())
                timer = Timer(ttl, expire_idle, (view, im))
                timer.daemon = True
                _idle[view] = im, proxy, time.monotonic() + ttl, timer
                timer.start()
                im = None
    finally:
        if im is not None:
            with suppress(OSError, imaplib.IMAP4.error):
                im.logout()


def connect_imap(proxy):
    ctx = context(g.imap_policy)
    upgrade = g.imap_security == 'starttls'
    from outbound import ProxyIMAP
    if proxy:
        im = ProxyIMAP(proxy, g.imap_host, g.imap_port, None if upgrade else ctx, timeout=15)
    elif upgrade:
        im = imaplib.IMAP4(g.imap_host, g.imap_port, timeout=15)
    else:
        im = imaplib.IMAP4_SSL(g.imap_host, g.imap_port, ssl_context=ctx, timeout=15)
    try:
        if upgrade:
            im.starttls(ssl_context=ctx)
        verify(im.sock, g.imap_policy)
        try:
            im.authenticate('PLAIN', lambda _: ('\0' + g.mail_user + '\0' + g.password).encode())
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as exc:
            if '[UNAVAILABLE]' in str(exc).upper():
                raise Problem(tr('邮局暂时无法完成 IMAP 认证。请检查 Dovecot 日志和具有收信权限的应用密码是否冲突。',
                                 'IMAP authentication is temporarily unavailable. Check Dovecot logs and conflicting read-enabled app passwords.'), 503) from None
            with _guard:
                if _sessions.get(g.mail_sid) is g.get('mail_item'):
                    drop_session(g.mail_sid)
            raise Problem(tr('邮箱登录被拒绝，请检查邮箱地址、密码和收信权限。', 'Sign-in rejected. Check the address, password and IMAP access.'), 401) from None
        g.imap_tls = im.sock.version()
        return im
    except BaseException:
        with suppress(OSError, imaplib.IMAP4.error):
            im.shutdown()
        raise


@bp.get('/')
def home():
    return current_app.send_static_file('webmail.html')


@bp.post('/api/state')
def state():
    rules = None
    if g.mail_user and g.body.get('includeFilters') is True and not current_app.config.get('MAIL_GATEWAY'):
        with _guard:
            check_session()
            rules = cached_filters(g.mail_item['filters'])
    return dict(site=g.site, sites=g.sites, user=g.mail_user, prefs=g.get('prefs', {}), identities=g.get('identities', []), filters=rules,
                connection=connection() if g.mail_user else None, viewKey=g.mail_item['view'] if g.mail_user else '',
                remaining=max(0, g.mail_item['deadline'] - time.monotonic()) if g.mail_user else 0)


@bp.post('/api/login')
def login():
    g.mail_user = address(content.line(g.body.get('email'), 254))
    g.password = g.body.get('password')
    if not isinstance(g.password, str) or not 1 <= len(g.password) <= 1024 or '\x00' in g.password:
        raise Problem(tr('请输入邮箱密码。','Enter your mailbox password.'))
    with imap():
        result = profile()
    token = secrets.token_urlsafe(32)
    save_session(digest(token))
    response = jsonify(result)
    direct = bool(current_app.config.get('MAIL_GATEWAY'))
    response.set_cookie(cookie(), token, secure=current_app.extensions['mailbox'][1], httponly=True,
                        samesite='None' if direct else 'Strict', partitioned=direct, max_age=28800)
    return response


def drop_session(sid):
    item = _sessions.pop(sid, None)
    if item:
        close_idle(item['view'])
        item['cache'].invalidate()
        item['filters'].invalidate()


def end_sessions():
    with _guard:
        for sid in list(_sessions):
            drop_session(sid)


def invalidate_site(server, email=None):
    with _guard:
        for sid, item in list(_sessions.items()):
            if item['server'] == server and (email is None or item['user'] == email):
                drop_session(sid)


def invalidate_delegated(server, email):
    with _guard:
        for sid, item in list(_sessions.items()):
            if item['delegated'] and item['server'] == server and item['user'] == email:
                drop_session(sid)


def save_session(sid, delegated=False):
    now = time.monotonic()
    with _guard:
        drop_session(g.mail_sid)
        for expired in [key for key, item in _sessions.items() if min(item['expires'], item['deadline']) < now]:
            drop_session(expired)
        drop_session(sid)
        _sessions[sid] = dict(cache=MailCache(), filters=MailCache(), view=secrets.token_hex(16), tls=g.imap_tls,
                              ip=g.ip, epoch=g.mail_epoch, trust=g.trust, user=g.mail_user, password=encrypt(g.password),
                              server=g.server, delegated=delegated, expires=now + g.prefs['idle'] * 60, deadline=now + 28800)
        if len(_sessions) > 2048:
            drop_session(next(iter(_sessions)))


@bp.post('/api/logout')
def logout():
    with _guard:
        drop_session(g.mail_sid)
    response = jsonify(ok=True)
    if not slot():
        direct = bool(current_app.config.get('MAIL_GATEWAY'))
        response.delete_cookie(cookie(), secure=current_app.extensions['mailbox'][1], httponly=True,
                               samesite='None' if direct else 'Strict', partitioned=direct)
    return response


@bp.post('/api/connection')
def connection():
    return dict(imapHost=g.imap_host, imapPort=g.imap_port, imapSecurity=g.imap_security,
                imapVerification=g.imap_policy['mode'], tls=g.mail_item['tls'],
                smtpHost=g.smtp_host, smtpPort=g.smtp_port, smtpSecurity=g.smtp_security,
                smtpVerification=g.smtp_policy['mode'])


def invalidate_account(folder=None, removed=()):
    with _guard:
        for item in _sessions.values():
            if item['server'] == g.server and item['user'] == g.mail_user:
                item['cache'].invalidate(folder, lists_only=True, removed=removed)


def writes(fn):
    @wraps(fn)
    def call():
        try:
            return fn()
        finally:
            if request.endpoint == 'webmail.import_mail':
                if isinstance(g.body.get('folder'), str):
                    invalidate_account(g.body['folder'])
            else:
                for folder in ('sent', 'drafts', 'trash'):
                    invalidate_account(folder)
    return call


def check_session():
    item = g.mail_item
    if _sessions.get(g.mail_sid) is not item or time.monotonic() >= min(item['deadline'], item['expires']):
        raise Problem(tr('请重新登录 WebMail。', 'Sign in to WebMail again.'), 401)


def cached(fn):
    @wraps(fn)
    def call():
        cache = g.mail_item['cache']
        with cache.lock:
            with _guard:
                check_session()
                g.generation = cache.generation
            try:
                result = fn(cache)
                with _guard:
                    check_session()
                    if cache.generation != g.generation:
                        raise Problem(tr('邮箱已更新，请刷新。', 'Mailbox changed. Refresh the list.'), 409)
                return result
            except Problem as exc:
                if exc.code == 409 and isinstance(g.body.get('folder'), str):
                    cache.invalidate(g.body['folder'], lists_only=True, removed=(g.body.get('uid'),))
                raise
    return call


def folder_key():
    return 'folders', '', tr('zh', 'en')


def read_folders(im, cache, boxes=None, statuses=None):
    result = mailbox.folders(im, boxes, statuses)
    with _guard:
        if cache.generation == g.generation:
            cache.observe(result, g.generation)
            g.generation = cache.generation
            cache.put(g.generation, 30, result, *folder_key())
    return result


@bp.post('/api/folders')
@cached
def folders(cache):
    result = None if g.body.get('refresh') is True else cache.get(*folder_key())
    if result is None:
        with imap() as im:
            result = read_folders(im, cache)
            folder = g.body.get('folder')
            if folder and g.body.get('uids'):
                mailbox.validate_folder(folder)
                validity = g.body.get('validity')
                if any(row['id'] == folder and row['validity'] == validity for row in result):
                    flags = mailbox.message_flags(im, folder, validity, g.body['uids'])
                    return dict(folders=result, flags=flags)
    return dict(folders=result)


@bp.post('/api/list')
@cached
def listing(cache):
    b, prefs = g.body, g.prefs
    folder, cursor = b.get('folder'), b.get('cursor', '')
    mailbox.validate_folder(folder)
    query, field = b.get('query', ''), b.get('searchField', 'all')
    if (not isinstance(query, str) or len(query) > 256 or not all(c.isprintable() for c in query)
            or not isinstance(field, str) or field not in mailbox.SEARCH_FIELDS):
        content.invalid()
    query = query.strip()
    days = prefs['initialDays'] if not query and prefs['loadMode'] == 'days' else 0
    batch = prefs['searchCount'] if query else prefs['scrollCount' if cursor else 'initialCount']
    limit = b.get('limit', 100 if days else batch)
    args = (folder, query, b.get('sort', 'date'), b.get('descending', True), cursor,
            limit, prefs['showPreview'], days, prefs['scrollDays'] if days else 7)
    key = ('list', folder, digest(json.dumps([str(mailbox.today()), field, args])))
    if b.get('refresh') is True:
        with _guard:
            check_session()
            cache.invalidate(folder, lists_only=True)
            g.generation = cache.generation
    include = b.get('includeFolders') is True
    stats = cache.get(*folder_key()) if include else None
    result = cache.get(*key)
    if result is None or (include and stats is None):
        with imap() as im:
            statuses = {} if include and stats is None else None
            boxes, _ = mailbox.mailboxes(im, statuses)
            if include and stats is None:
                stats = read_folders(im, cache, boxes, statuses)
                result = cache.get(*key)
            if result is None:
                result = mailbox.listing(im, *args, boxes=boxes, cache=cache, generation=g.generation, search_field=field)
                with _guard:
                    if cache.generation == g.generation:
                        status = cache.status.get(folder)
                        if status and status[0] != result['validity']:
                            cache.invalidate(folder)
                            g.generation = cache.generation
                            stats = None
                        cache.status.setdefault(folder, (result['validity'], 0, 0, 0))
                        cache.put(g.generation, 60, result, *key)
    return dict(result, folders=stats) if stats else result


@bp.post('/api/message')
@cached
def message(cache):
    b = g.body
    folder, uid, validity = b.get('folder'), b.get('uid'), b.get('validity')
    mailbox.validate_message(folder, uid, validity)
    draft = folder == 'drafts'
    mark = (g.prefs['markRead'] and not draft and b.get('peek') is not True
            and request.args.get('background') != '1')
    status = cache.status.get(folder)
    if status and status[0] != validity:
        raise Problem(tr('文件夹已变更，请刷新。', 'Mailbox changed. Refresh the list.'), 409)
    key = ('body', folder, validity, uid)
    saved = None if draft else cache.get(*key)
    membership = cache.membership.get(folder, 0)
    result = saved['message'] if saved else None
    if (not saved or mark or b.get('refresh') is True or saved['membership'] != membership
            or time.monotonic() - saved['checked'] >= 60):
        with imap() as im:
            if saved:
                flags = mailbox.message_flags(im, folder, validity, [uid], write=mark)
                if uid not in flags:
                    raise Problem(tr('邮件已变更，请刷新。', 'Message changed. Refresh the list.'), 409)
                seen = flags[uid]['seen']
            else:
                raw, seen = mailbox.read_message(im, folder, uid, validity, write=mark)
                result = content.preview(raw, draft=draft)
            if mark and not seen:
                with _guard:
                    check_session()
                    if cache.generation != g.generation:
                        raise Problem(tr('邮箱已更新，请刷新。', 'Mailbox changed. Refresh the list.'), 409)
                try:
                    mailbox.mark_seen(im, uid)
                finally:
                    with _guard:
                        current = cache.generation == g.generation
                        invalidate_account(folder)
                        if current:
                            g.generation = cache.generation
        if not draft:
            cache.put(g.generation, 28800, dict(message=result, membership=membership, checked=time.monotonic()), *key)
    return dict(result, uid=uid, folder=folder, validity=validity, seen=mark)


@bp.post('/api/action')
def action():
    b = g.body
    folder, operation = b.get('folder'), b.get('action')
    mailbox.validate_folder(folder)
    try:
        with imap() as im:
            mailbox.mutate(im, folder, b.get('uids'), b.get('validity'), operation, b.get('destination', ''))
    finally:
        uids = b.get('uids')
        removed = uids if operation in ('move', 'delete') and isinstance(uids, list) and len(uids) <= 100 else ()
        invalidate_account(folder, removed)
        target = 'trash' if operation == 'delete' else b.get('destination')
        if target and isinstance(target, str) and target != folder:
            invalidate_account(target)
    return dict(ok=True)


@bp.post('/api/import')
@writes
def import_mail():
    from mail_import import import_files
    return import_files(g.body, imap)


@bp.post('/api/render')
def render():
    return content.render(g.body)


def download(data, name):
    response = send_file(BytesIO(data), mimetype='application/octet-stream', as_attachment=True, download_name=name, conditional=False)
    response.headers['Cross-Origin-Resource-Policy'] = 'same-origin'
    return response


@bp.get('/api/attachment')
def attachment():
    args = request.args
    with imap() as im:
        raw = mailbox.raw_message(im, args.get('folder'), args.get('uid', type=int), args.get('validity'))
    files = content.parts(content.parse(raw))[2]
    index = args.get('index', -1, type=int)
    if not 0 <= index < len(files):
        raise Problem(tr('附件不存在。', 'Attachment not found.'), 404)
    entry, data, _ = files[index]
    return download(data, entry['name'])


@bp.get('/api/export')
def export():
    args = request.args
    ids = args.get('uids','').split(',')
    if not 1 <= len(ids) <= 100 or not all(re.fullmatch('[1-9][0-9]{0,9}', i) for i in ids):
        content.invalid()
    size, output = 0, BytesIO()
    with imap() as im, zipfile.ZipFile(output, 'w') as archive:
        for uid in dict.fromkeys(ids):
            raw = mailbox.raw_message(im, args.get('folder'), int(uid), args.get('validity'))
            size += len(raw)
            if size > 48 * content.MIB:
                raise Problem(tr('导出超过 48 MiB，请分批选择。', 'Export exceeds 48 MiB. Select fewer messages.'), 413)
            if len(ids) == 1:
                return download(raw, f'message-{uid}.eml')
            archive.writestr(f'message-{uid}.eml', raw)
    return download(output.getvalue(), 'messages.zip')


def previous_draft():
    item = g.body.get('draft')
    if item is None:
        return None
    if not isinstance(item, dict) or type(item.get('uid')) is not int or not isinstance(item.get('validity'), str):
        content.invalid()
    return item


def clean_draft(im, item, warnings):
    if item:
        try:
            mailbox.mutate(im, 'drafts', [item['uid']], item['validity'], 'delete')
        except (Problem, OSError, imaplib.IMAP4.error):
            warnings.append(tr('旧草稿未能移到已删除邮件。', 'The old draft could not be moved to Trash.'))


@bp.post('/api/draft')
@writes
def draft():
    raw, _ = content.compose(g.body, g.identities, draft=True)
    old = previous_draft()
    warnings = []
    with imap() as im:
        mailbox.append_message(im, 'drafts', raw)
        clean_draft(im, old, warnings)
    return dict(ok=True, warning=' '.join(warnings))


def poste_client():
    with Session() as db:
        return Poste(g.server, value(db, 'admin'), decrypt(value(db, 'password')), tls=g.api_policy)


@bp.post('/api/send')
@writes
def send():
    if g.prefs['requireTLS'] and g.smtp_policy['mode'] not in ('public', 'system', 'ca'):
        raise Problem(tr('加密设置要求 CA 证书校验，当前无法发信。', 'Your encryption settings require CA validation for sending.'), 403)
    raw, targets = content.compose(g.body, g.identities)
    old = previous_draft()
    warnings = []
    save_sent = g.prefs['saveSent']
    if save_sent and current_app.config.get('MAIL_GATEWAY'):
        save_sent = not current_app.config['GATEWAY_COPY_SENT']
    elif save_sent:
        try:
            save_sent = not poste_client().call('boxes/' + quote(g.mail_user)).get('copy_to_sent')
        except Problem:
            warnings.append(tr('无法核对邮局留存策略，将由 WebMail 保存副本，可能出现重复。',
                               'Could not check server copy settings. WebMail will save a copy, which may duplicate one on the server.'))
    smtp = None
    try:
        ctx = context(g.smtp_policy)
        from outbound import ProxySMTP, configured
        proxy = configured(g.server, g.smtp_host)
        upgrade = g.smtp_security == 'starttls'
        if proxy:
            smtp = ProxySMTP(proxy, g.smtp_host, g.smtp_port, None if upgrade else ctx, timeout=30)
        elif upgrade:
            smtp = smtplib.SMTP(g.smtp_host, g.smtp_port, timeout=30)
        else:
            smtp = smtplib.SMTP_SSL(g.smtp_host, g.smtp_port, timeout=30, context=ctx)
        if upgrade:
            smtp.ehlo()
            smtp.starttls(context=ctx)
        verify(smtp.sock, g.smtp_policy)
        smtp.ehlo()
        payload = base64.b64encode(('\0' + g.mail_user + '\0' + g.password).encode()).decode('ascii')
        code, reply = smtp.docmd('AUTH', 'PLAIN ' + payload)
        if code != 235:
            raise smtplib.SMTPAuthenticationError(code, reply)
        refused = smtp.sendmail(g.mail_user, targets, raw)
        if refused:
            warnings.append(tr('部分收件人被拒绝，已接受的地址无需重发。', 'Some recipients were rejected. Do not resend to accepted addresses.') + ' ' + ', '.join(refused))
    except smtplib.SMTPAuthenticationError:
        raise Problem(tr('发信认证失败，请检查 SMTP 权限。','SMTP authentication failed. Check sending permissions.'), 403) from None
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException) as exc:
        raise Problem(tr('邮局拒绝了收件人或邮件内容。','The server rejected the recipient or message.') + ' ' + str(getattr(exc, 'smtp_code', '')), 422) from None
    except smtplib.SMTPException:
        raise Problem(tr('未能确认发送结果，请先核对投递日志。','Delivery could not be confirmed. Check the delivery log first.'), 502) from None
    finally:
        if smtp:
            with suppress(OSError):
                smtp.quit()
            smtp.close()
    if old or save_sent:
        try:
            with imap() as im:
                if save_sent:
                    mailbox.append_message(im, 'sent', raw)
                clean_draft(im, old, warnings)
        except (Problem, OSError, imaplib.IMAP4.error):
            warnings.append(tr('邮局已接受邮件，保存副本或清理草稿失败。', 'Mail accepted. Saving the sent copy or cleaning up the draft failed.'))
    return dict(ok=True, warning=' '.join(warnings))


def save_profile(key, data):
    with _guard, Session.begin() as db:
        check_session()
        row = db.get(models().MailProfile, account_key())
        if not row:
            row = models().MailProfile(account=account_key())
            db.add(row)
        setattr(row, key, data)


@bp.post('/api/preferences')
def preferences():
    prefs = g.body.get('prefs')
    if isinstance(prefs, dict):
        for key in ('avatarSource', 'loadMode', 'initialCount', 'scrollCount', 'searchCount', 'initialDays', 'scrollDays'):
            prefs.setdefault(key, g.prefs[key])
    if not isinstance(prefs, dict) or prefs.keys() != DEFAULTS.keys() or any(type(prefs[k]) is not type(v) for k, v in DEFAULTS.items()):
        content.invalid()
    if prefs['avatarSource'] not in AVATAR_SOURCES or prefs['loadMode'] not in ('count', 'days'):
        content.invalid()
    if not (1 <= prefs['initialCount'] <= 100 and 1 <= prefs['scrollCount'] <= 100
            and 1 <= prefs['searchCount'] <= 100 and 1 <= prefs['initialDays'] <= 365 and 1 <= prefs['scrollDays'] <= 365):
        content.invalid()
    if prefs['density'] not in ('normal', 'compact') or not 14 <= prefs['fontSize'] <= 22 or prefs['idle'] not in (15, 30, 60):
        content.invalid()
    save_profile('preferences', json.dumps(prefs))
    with _guard:
        check_session()
        g.mail_item['expires'] = time.monotonic() + prefs['idle'] * 60
    return dict(prefs=prefs)


@bp.post('/api/identities')
def identities():
    entries = g.body.get('identities')
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise Problem(tr('请保留 1 至 20 个发件人身份。', 'Keep between 1 and 20 sender identities.'))
    items = []
    for item in entries:
        if not isinstance(item, dict) or item.get('email') != g.mail_user:
            content.invalid()
        reply = content.line(item.get('replyTo',''), 254)
        signature = item.get('signature','')
        if not isinstance(signature, str) or len(signature) > 4096 or (reply and content.recipients(reply) != [('', reply)]):
            content.invalid()
        items.append(dict(email=g.mail_user, name=content.line(item.get('name',''), 100), replyTo=reply, signature=signature))
    save_profile('identities', encrypt(json.dumps(items, ensure_ascii=False)))
    return dict(identities=items)


def cached_filters(cache):
    result = cache.get('rules', '')
    if result is not None:
        result['age'] = time.monotonic() - result.pop('at')
    return result


def my_filters(block=False):
    from mail_filters import update
    lock = current_app.extensions['mailbox'][2]
    cache = g.mail_item['filters']
    writing = block or 'rules' in g.body
    with cache.lock:
        with _guard:
            check_session()
            if not writing and g.body.get('refresh') is not True:
                result = cached_filters(cache)
                if result and result['age'] < 300:
                    return result
        with imap() as im, lock:
            with _guard:
                check_session()
            try:
                result = update(poste_client(), g.mail_user, g.body, block, lambda targets: mailbox.ensure_folders(im, targets))
            finally:
                with _guard:
                    if writing:
                        for item in _sessions.values():
                            if item['server'] == g.server and item['user'] == g.mail_user:
                                item['filters'].invalidate()
            with _guard:
                check_session()
                cache.put(cache.generation, 28800, dict(result, at=time.monotonic()), 'rules', '')
            return result


@bp.post('/api/filters')
def filters():
    return my_filters()


@bp.post('/api/block')
def block():
    return my_filters(True)
