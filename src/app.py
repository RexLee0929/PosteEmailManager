import logging
import ipaddress
import json
import os
import secrets
import sys
import time
from collections import OrderedDict
from pathlib import Path
from threading import RLock
from werkzeug.security import check_password_hash, generate_password_hash
from urllib.parse import quote, urlsplit

from flask import Flask, g, jsonify, request
from sqlalchemy import delete, select
from werkzeug.exceptions import HTTPException
from webauthn import (base64url_to_bytes, generate_authentication_options, generate_registration_options,
                      options_to_json, verify_authentication_response, verify_registration_response)
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                     ResidentKeyRequirement, UserVerificationRequirement)

from release import COMPONENT_VERSIONS, IMAGE, VERSION

if __name__ == '__main__' and len(sys.argv) == 1:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s PEM %(message)s')
    logging.info('PosteEmailManager %s starting uid=%s', VERSION, getattr(os, 'getuid', lambda: 'Windows')())

import database_transfer
import system_logs

system_logs.enabled = __name__ != '__main__' or len(sys.argv) == 1
database_transfer.starting = __name__ == '__main__' and len(sys.argv) == 1
if __name__ == '__main__' and sys.argv[1:2] == ['database-migrate']:
    database_transfer.offline = True
    import store
    store.cli()
    raise SystemExit

from poste import (InvalidLogin, Poste, Problem, address, generate_password, local_testing,
                   origin, tls_policy)
import activity
import console_users
import collector_hub
import collector_https
import runtime_status
import data_policy
import detail_store
import doctor
import maintenance
import operations
import sieve_batch
from language import translate, tr
import templates_api
from templates_api import selected_script
from management import list_boxes, mailbox_pins, register_pins
import sync_service
from site_context import current_site, site_env, using_site
import storage_backend
import outbound
from store import (DATA, PASSKEY_ONLY, WEBMAIL_AVAILABLE, Attempt, Session, Site,
                   ConsoleLogin, ConsolePasskey, cli, console_save, console_value, decrypt, digest,
                   encrypt, engine, log, login_mode, save_login_mode, LOGIN_MODES, passkey_only,
                   prepare_site, save, service_lock, site_list,
                   unlink_site, value, models, MODULES, module_settings, module_overrides)
import sites

if WEBMAIL_AVAILABLE:
    import mail_access
    import mail_migration
    import webmail

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 128 * 1024
PUBLIC = origin(os.getenv('PEM_ORIGIN', 'http://localhost:8787'), local=True)
RP = urlsplit(PUBLIC).hostname
SECURE = PUBLIC.startswith('https:')
COOKIE = '__Host-pem' if SECURE else 'pem_dev'
POLICY = Path(os.getenv('PEM_ACCESS_FILE') or DATA / 'access.json')
if not POLICY.exists():
    if os.getenv('PEM_ACCESS_FILE'):
        raise SystemExit(f'PEM 无法访问策略文件 {POLICY}。请检查 ./policy/access.json 只读挂载、目录遍历权限和文件读取权限。')
    with Session() as db:
        if site_list(db) or console_value(db, 'admin'):
            raise RuntimeError('缺少 access.json，请恢复访问策略')
    with os.fdopen(os.open(POLICY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
        json.dump({'trusted_proxies': ['127.0.0.1/32', '::1/128'] if SECURE else [],
                   'allow_lan': True, 'allow': [], 'deny': []}, f, indent=2)
if not POLICY.is_file() or not os.access(POLICY, os.R_OK):
    raise SystemExit(f'PEM 访问策略 {POLICY} 需要是可读的 JSON 文件，请核对挂载及权限。')
lock = RLock()
challenges = OrderedDict()
rates = OrderedDict()
if __name__ != '__main__' or len(sys.argv) == 1:
    storage_backend.start()


def field(name, limit=320, strip=True):
    text = g.body.get(name, '')
    if not isinstance(text, str) or len(text) > limit or '\x00' in text:
        raise Problem('字段类型或长度错误')
    return text.strip() if strip else text


def flag(name):
    item = g.body.get(name, False)
    if not isinstance(item, bool):
        raise Problem('选项格式不正确')
    return item


def get_ip():
    from client_ip import CLOUDFLARE, PROXY_IP_HEADER, read_policy, resolve
    try:
        networks = read_policy(POLICY)
    except (OSError, ValueError, TypeError):
        raise Problem('请在服务器检查 access.json 配置', 503) from None
    try:
        explicit = networks['use_proxy_ip_header']
        ip, peer, source, trusted = resolve(request.remote_addr, request.headers, networks['trusted_proxies'],
                                            allow_lan=networks['allow_lan'], use_proxy_ip_header=explicit)
        g.ip_route = dict(peer=str(peer), source=source, trusted=trusted)
        if request.endpoint == 'state':
            g.ip_route.update(policyFile=str(POLICY), explicitHeader=explicit,
                              proxyHeaderReceived=PROXY_IP_HEADER in request.headers,
                              forwardedHeaderReceived='X-Forwarded-For' in request.headers,
                              cloudflareEdge=any(ip in network for network in CLOUDFLARE))
    except ValueError:
        raise Problem('无法识别客户端 IP', 403) from None
    if any(ip in n for n in networks['deny']) or (networks['allow'] and not any(ip in n for n in networks['allow'])):
        raise Problem('此地址无权访问', 403)
    return str(ip)


def throttle():
    if storage_backend.throttle(g.ip, PUBLIC):
        return
    with lock:
        now = time.monotonic()
        start, count = rates.pop(g.ip, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        rates[g.ip] = start, count + 1
        if len(rates) > 4096:
            rates.popitem(last=False)
        if count >= 45:
            raise Problem('请求频繁，请稍后再试', 429)


def blocked(db):
    attempt = db.get(Attempt, g.ip)
    if attempt and attempt.failures >= 2:
        raise Problem('此地址已被封禁，请联系服务器管理员', 403)


SESSION_MAX = 8 * 3600
SESSION_IDLE = 30 * 60


def session_problem(login, ip, mode, now):
    if not login:
        return 'missing'
    if login.ip != ip:
        return 'ip_changed'
    if login.issued + SESSION_MAX <= now:
        return 'expired'
    if login.last_seen + SESSION_IDLE <= now:
        return 'idle'
    if mode == 'passkeyOnly' and login.via != 'passkey':
        return 'passkey_required'
    if mode == 'passwordOnly' and login.via != 'password':
        return 'password_required'
    return ''


def session_marker():
    return digest('console-view:' + g.sid)[:32]


app.teardown_request(sites.release_site)


@app.before_request
def protect():
    g.start = time.monotonic()
    if request.host.lower() != urlsplit(PUBLIC).netloc:
        raise Problem('访问地址与 PEM_ORIGIN 不一致', 403)
    g.ip = get_ip()
    if request.path.startswith(('/webmail', '/api/', '/static/webmail.html')):
        with Session() as db:
            g.modules, g.mail_epoch = module_settings(db)
        g.webmail_enabled = g.modules['webmailEnabled']
        g.collector_enabled = g.modules['collectorEnabled']
        if not g.webmail_enabled and request.path.startswith(('/webmail', '/api/webmail', '/api/sites/mail', '/static/webmail.html')):
            raise Problem(tr('WebMail 已关闭。', 'WebMail is disabled.'), 404)
    if request.method == 'POST':
        if request.headers.get('Origin') != PUBLIC or request.headers.get('X-PEM') != '1' or not request.is_json:
            raise Problem('请求来源无效', 403)
        if request.blueprint == 'webmail':
            webmail.check_rate(request.endpoint, g.ip)
        else:
            throttle()
            g.body = request.get_json()
            if not isinstance(g.body, dict):
                raise Problem('需要 JSON 对象')
    if request.path.startswith(('/api/', '/webmail/api/')):
        sites.select_site()
    g.sid = digest(request.cookies.get(COOKIE, ''))
    now = int(time.time())
    with Session.begin() as db:
        blocked(db)
        delegated = request.blueprint == 'webmail' and webmail.slot()
        if not request.path.startswith('/api/') and not delegated:
            return
        g.manager = console_value(db, 'admin')
        g.admin = value(db, 'admin') if g.site else ''
        g.login_mode = login_mode(db)
        g.login = db.get(ConsoleLogin, g.sid) if g.manager else None
        reason = session_problem(g.login, g.ip, g.login_mode, now)
        if not reason:
            user = console_users.account(db, owner=g.login.owner)
            if user:
                g.manager, g.role, g.owner = user.email, user.role, user.owner
            else:
                reason = 'revoked'
        if reason:
            g.login = None
        elif request.headers.get('X-PEM-Session', session_marker()) != session_marker():
            return jsonify(error=tr('登录账户已切换，请刷新页面。', 'Session changed. Reload the page.'), sessionError='changed'), 409
        elif now - g.login.last_seen >= 60 and not (request.endpoint == 'sync_status' and request.args.get('brief') == '1'):
            g.login.last_seen = now
        if delegated and g.login and g.role != 'admin':
            raise Problem(tr('测试员不能代登录邮箱。', 'Testers cannot open delegated mailboxes.'), 403)
        if not delegated:
            if request.endpoint in ('state', 'setup', 'login', 'options', 'finish'):
                return
            if not g.login:
                message = tr('访问 IP 已变化，请重新登录并检查反向代理配置。', 'Client IP changed. Sign in again and check your reverse proxy.') if reason == 'ip_changed' else tr('会话已过期，请重新登录。', 'Session expired. Sign in again.')
                return jsonify(error=message, sessionError=reason), 401
            console_users.authorize()
            if not g.site and request.endpoint not in ('runtime', 'logout', 'manager_password', 'login_policy', 'remove', 'bind_site', 'site_probe', 'database', 'storage', 'modules', 'verify_session', 'console_users', *system_logs.ENDPOINTS):
                raise Problem(tr('请先添加邮局。', 'Add a mail server first.'), 409)


def gateway_page(filename, server):
    from markupsafe import escape
    g.gateway = origin(server)
    html = (Path(app.static_folder) / filename).read_text(encoding='utf-8')
    return html.replace('<head>', f'<head><meta name="pem-poste" content="{escape(g.gateway)}">', 1)


@app.before_request
def direct_mail_page():
    if request.endpoint != 'webmail.home' or request.args.get('route') != 'direct':
        return
    site = request.args.get('site', '')
    with Session() as db:
        entry = db.get(Site, site)
        if SECURE and entry and entry.server:
            with using_site(site):
                if value(db, 'gatewayOrigin') == entry.server:
                    return gateway_page('webmail.html', entry.server)
    raise Problem(tr('此站点尚未启用邮局直连，请在管理后台设置中配置。', 'Configure direct WebMail in console settings first.'), 409)


@app.after_request
def headers(response):
    ms = int((time.monotonic() - g.get('start', time.monotonic())) * 1000)
    system_logs.request_finished(response.status_code, ms)
    if response.status_code >= 400 or ms >= 1000 or request.endpoint in ('login', 'setup', 'finish', 'collector_pair', 'mail_ops', 'smtp_list'):
        logging.log(logging.WARNING if response.status_code >= 400 else logging.INFO,
                    '%s %s status=%d time=%dms ip=%s site=%s', request.method, request.endpoint or 'unknown',
                    response.status_code, ms, g.get('ip', '-'), g.get('site', '-'))
    if request.method == 'POST' and g.get('login') and g.get('site') and request.path in {
        '/api/boxes', '/api/account', '/api/status', '/api/connection/tls', '/api/template', '/api/sites/remove',
        '/api/monitor', '/api/sieve', '/api/sieve/batch', '/api/collector/pair', '/api/collector/source'
    }:
        storage_backend.invalidate(g.site)
    response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                             'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
                             'Content-Security-Policy': "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'",
                             'Permissions-Policy': 'camera=(), microphone=(), geolocation=()'})
    if request.endpoint == 'webmail.home':
        response.headers['Content-Security-Policy'] = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                       "img-src 'self' data: https:; frame-src 'self' about:; object-src 'none'; "
                                                       "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    if g.get('gateway'):
        response.headers['Content-Security-Policy'] += f"; connect-src 'self' {g.gateway}/pem-mail/webmail/api/"
    if SECURE:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    return response


@app.errorhandler(Problem)
def problem(error):
    return jsonify(error=translate(error.message)), error.code


@app.errorhandler(HTTPException)
def http_error(error):
    return jsonify(error=translate('请求格式、大小或路径错误')), error.code


@app.errorhandler(Exception)
def internal(error):
    app.logger.error('服务错误 %s %s', request.endpoint, type(error).__name__)
    return jsonify(error=translate('服务异常，请检查服务端配置及数据库')), 500


@app.get('/release.js')
def release_script():
    versions = ', '.join(f'{key.upper()}_VERSION={json.dumps(value)}' for key, value in COMPONENT_VERSIONS.items())
    script = f'const {versions}, PEM_IMAGE={json.dumps(IMAGE)};'
    return app.response_class(script, mimetype='application/javascript')


@app.get('/')
def home():
    if SECURE:
        with Session() as db:
            login = db.get(ConsoleLogin, g.sid)
            now = time.time()
            if not session_problem(login, g.ip, login_mode(db), now):
                ids = [row['id'] for row in site_list(db)]
                if ids:
                    site = request.args.get('site')
                    return gateway_page('index.html', db.get(Site, site if site in ids else ids[0]).server)
    return app.send_static_file('index.html')


@app.get('/api/state')
def state():
    with Session() as db:
        keys = [dict(id=k.uid, name=k.name) for k in console_users.keys(db, g.owner)] if g.login else []
        has_key = bool(keys) if g.login else bool(db.scalar(select(ConsolePasskey.uid).limit(1)))
        data = dict(site=g.site, sites=g.sites if g.login else [], initialized=bool(g.manager),
                    authenticated=bool(g.login), loginMode=g.login_mode,
                    passkeyOnly=g.login_mode == 'passkeyOnly', hasPasskey=has_key,
                    role=g.get('role'), readOnly=g.get('role') != 'admin',
                    webmailEnabled=g.webmail_enabled, title=value(db, 'page_title') if g.site else '')
        if g.login:
            first = not db.get(Site, 'default')
            data.update(**g.modules, manager=g.manager, sessionId=session_marker(), clientIp=g.ip,
                        keys=keys, via=g.login.via, localTest=local_testing(),
                        serverCA=bool(site_env('PEM_CA')), newServerCA=first and bool(os.getenv('PEM_CA')),
                        suggestedServer=os.getenv('PEM_SETUP_SERVER', '') if first else '',
                        newMailDefaults=sites.mail_defaults() if first and g.webmail_enabled else {},
                        collectorListener=collector_hub.listening(),
                        database=engine.dialect.name, passkeyManaged=PASSKEY_ONLY is not None)
            data.update(storage_backend.options(db))
            if g.role == 'admin':
                data['ipRoute'] = g.ip_route
        if g.login and g.site:
            data['network'] = outbound.options(db)
            data['syncStatus'] = sync_service.status(db, g.site)
            policy = saved_tls(db)
            mode = 'public' if policy['mode'] == 'system' and not data['serverCA'] else policy['mode']
            data.update(admin=g.admin, server=value(db, 'server'), monitor=bool(value(db, 'monitor')),
                        settings=operations.settings(db), tlsMode=mode, pin=policy.get('pin', ''))
            if g.webmail_enabled:
                data.update(webmail.mail_settings(db))
        return data


def new_session(db, via, owner=''):
    user = console_users.account(db, owner=owner)
    if not user:
        raise Problem('账户不可用', 403)
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    db.execute(delete(ConsoleLogin).where((ConsoleLogin.token == g.sid) | (ConsoleLogin.issued <= now - SESSION_MAX) | (ConsoleLogin.last_seen <= now - SESSION_IDLE)))
    db.add(ConsoleLogin(token=digest(token), owner=owner, ip=g.ip, issued=now, verified=now, last_seen=now, via=via))
    db.execute(delete(Attempt).where(Attempt.ip == g.ip))
    log(db, g.ip, '通行密钥登录' if via == 'passkey' else '密码登录', user.email)
    response = jsonify(ok=True, site=current_site.get())
    response.set_cookie(COOKIE, token, secure=SECURE, httponly=True, samesite='Strict', max_age=SESSION_MAX)
    return response


def monitor_token():
    token = field('monitorToken', 1024)
    if token and (not token.isascii() or not token.isprintable() or ' ' in token):
        raise Problem('监控令牌格式错误')
    return token


def record_failure():
    with Session.begin() as db:
        tries = db.get(Attempt, g.ip)
        count = tries.failures + 1 if tries else 1
        db.merge(Attempt(ip=g.ip, failures=count))
        log(db, g.ip, '密码错误，自动封禁' if count >= 2 else '密码错误')
        if count >= 2:
            db.execute(delete(ConsoleLogin).where(ConsoleLogin.ip == g.ip))
    if count >= 2:
        raise Problem('连续两次密码错误，此 IP 已被封禁', 403)
    raise Problem(tr('PEM 管理员邮箱或密码错误。', 'Incorrect PEM administrator email or password.'), 401)


def saved_tls(db):
    policy = value(db, 'tls')
    return json.loads(decrypt(policy)) if policy else {'mode': 'system'}


def submitted_tls(server):
    return tls_policy(server, field('tlsMode', 12) or 'public', field('ca', 24576),
                      field('pin', 128), flag('confirmTest'))


@app.post('/api/setup')
def setup():
    with lock, Session.begin() as db:
        blocked(db)
        if console_value(db, 'admin'):
            raise Problem('已完成初始化', 409)
        token = console_value(db, 'setup')
        if not token or not secrets.compare_digest(digest(field('token')), token) or int(console_value(db, 'expires')) <= time.time():
            raise Problem('初始化口令无效或已过期，请在服务器重新生成', 403)
        if passkey_only(db):
            raise Problem(tr('请先在服务器关闭 PEM_PASSKEY_ONLY，注册 PEM 通行密钥后再启用。',
                             'Disable PEM_PASSKEY_ONLY on the server until a PEM passkey is registered.'), 409)
        manager = address(field('admin'))
        password = field('password', 256, False)
        if len(password) < 8 or not password.strip():
            raise Problem(tr('PEM 密码至少需要 8 个字符，且不能全为空白。', 'Use at least 8 characters including a non-space character.'))
        console_save(db, 'admin', manager)
        console_save(db, 'auditDays', '180')
        console_save(db, 'password', generate_password_hash(password))
        console_save(db, 'handle', secrets.token_urlsafe(32))
        console_save(db, 'setup', '')
        console_save(db, 'expires', '0')
        log(db, g.ip, '创建 PEM 管理员', manager)
        return new_session(db, 'password')


@app.post('/api/connection/test')
def probe():
    with Session() as db:
        server = value(db, 'server')
        policy = saved_tls(db) if flag('current') else submitted_tls(server)
    return Poste(server, '', '', tls=policy).call('domains', params={'paging': 1}, probe=True)


@app.post('/api/connection/tls')
def change_tls():
    fresh()
    with lock:
        with Session() as db:
            blocked(db)
            server = value(db, 'server')
        policy = submitted_tls(server)
        password = field('password', 1024, False)
        if not password:
            raise Problem('请输入邮局管理员密码以确认变更')
        client = Poste(server, g.admin, password, tls=policy)
        try:
            client.verify_admin()
        except InvalidLogin:
            raise Problem(tr('Poste.io 拒绝了管理员凭据，请核对邮局邮箱和密码。',
                             'Poste.io rejected the mail server administrator credentials.'), 422) from None
        with Session.begin() as db:
            save(db, 'tls', encrypt(json.dumps(policy)))
            save(db, 'password', encrypt(password))
            log(db, g.ip, '修改 TLS 验证方式', policy['mode'])
    return {'ok': True}


@app.post('/api/sites/probe')
def site_probe():
    server = origin(field('server'))
    with Session() as db:
        site = 'new' if db.get(Site, 'default') else 'default'
    with using_site(site):
        result = Poste(server, '', '', tls=submitted_tls(server)).call('domains', params={'paging': 1}, probe=True)
        return dict(result, server=server)


@app.post('/api/sites/add')
def bind_site():
    fresh()
    with lock:
        with Session() as db:
            blocked(db)
            site = 'default' if not db.get(Site, 'default') else secrets.token_hex(8)
            label = field('label', 40)
            if not label or not label.isprintable():
                raise Problem(tr('请填写有效的邮局名称。', 'Enter a valid server name.'))
            server = origin(field('server'))
            if db.scalar(select(Site.id).where((Site.server == server) | (Site.label == label))):
                raise Problem(tr('邮局名称或地址已绑定。', 'This name or server is already connected.'), 409)
            if len(site_list(db)) >= 32:
                raise Problem(tr('最多同时绑定 32 个邮局。', 'Up to 32 servers can be connected.'))
        admin = address(field('admin'))
        password, monitor = field('password', 1024, False), monitor_token()
        if not password:
            raise Problem('请填写管理员密码')
        policy = submitted_tls(server)
        fingerprint = collector_hub.normalize_fingerprint(field('collectorFingerprint', 192))
        if fingerprint and not g.collector_enabled:
            raise Problem('采集器已关闭', 403)
        with using_site(site):
            mail = sites.mail_options(server, field) if g.webmail_enabled else {'mailDefaults': 'domain'}
            client = Poste(server, admin, password, monitor, policy)
        try:
            client.verify_admin()
        except InvalidLogin:
            raise Problem(tr('Poste.io 拒绝了管理员凭据，请核对邮局邮箱和密码。',
                             'Poste.io rejected the mail server administrator credentials.'), 422) from None
        client.call('domains', params={'paging': 1})
        if monitor:
            client.call('monitoring/health')
        with using_site(site):
            prepare_site()
        with collector_hub.gate, Session.begin() as db:
            if g.site:
                log(db, g.ip, '添加邮局', label)
            db.add(Site(id=site, label=label, server=server))
            with using_site(site):
                if fingerprint:
                    if not module_settings(db)[0]['collectorEnabled']:
                        raise Problem('采集器已关闭', 403)
                    collector_hub.bind_certificate(db, site, fingerprint)
                    log(db, g.ip, '绑定采集端', site)
                for k, v in dict(server=server, admin=admin, password=encrypt(password), monitor=encrypt(monitor) if monitor else '',
                                 tls=encrypt(json.dumps(policy)), **mail).items():
                    save(db, k, v)
                log(db, g.ip, '绑定邮局', server)
                return dict(ok=True, site=site)


@app.post('/api/sites/remove')
def remove_site():
    fresh()
    with lock, sites.gate, collector_hub.gate:
        if sites.active[g.site] != 1:
            raise Problem(tr('该邮局仍有请求运行，请稍后重试。', 'Requests are in progress. Try again shortly.'), 409)
        with Session.begin() as db:
            row = db.get(Site, g.site)
            server = value(db, 'server')
            if not row or not server or row.server != server or field('server') != server:
                raise Problem(tr('请输入当前邮局的完整地址。', 'Enter the full URL of the current server.'))
            unlink_site(db, row, g.ip)
            remaining = site_list(db)
        response = jsonify(site=remaining[0]['id'] if remaining else '')
        if WEBMAIL_AVAILABLE:
            webmail.invalidate_site(server)
            response.delete_cookie(webmail.cookie(), secure=SECURE, httponly=True, samesite='Strict')
        return response


@app.post('/api/network')
def change_network():
    fresh()
    kind = field('kind')
    with lock:
        with Session() as db:
            server, policy = value(db, 'server'), saved_tls(db)
        if kind == 'gateway' and set(g.body) == {'kind', 'enabled'}:
            enabled = flag('enabled')
            if enabled and (not SECURE or not g.webmail_enabled or server == PUBLIC):
                raise Problem(tr('请使用独立的 HTTPS 管理后台和邮局地址并启用 WebMail。', 'Enable WebMail and use separate HTTPS origins for PEM and Poste.io.'))
            updates = {'gatewayOrigin': server if enabled else ''}
            event = '允许 WebMail 邮局直连' if enabled else '关闭 WebMail 邮局直连入口'
        elif kind == 'proxy' and set(g.body) == {'kind', 'mode', 'address'}:
            mode = field('mode')
            if mode not in ('off', 'system', 'custom'):
                raise Problem('请选择有效的代理模式')
            address = field('address', 320) if mode == 'custom' else ''
            if mode != 'off':
                if policy['mode'] == 'test':
                    raise Problem('使用代理前请启用 TLS 证书校验')
                proxy = outbound.resolve(mode, address, urlsplit(server).hostname)
                client = Poste(server, '', '', tls=policy, proxy=proxy)
                client.call('domains', params={'paging': 1}, probe=True)
            updates = {'proxyMode': mode, 'proxyAddress': address}
            event = '修改邮局出站代理 · ' + mode
        else:
            raise Problem('请检查网络设置')
        with Session.begin() as db:
            for key, item in updates.items():
                save(db, key, item)
            log(db, g.ip, event)
            return outbound.options(db)


@app.post('/api/modules')
def modules():
    fresh()
    options = {name + 'Enabled': name for name in MODULES}
    limits = {'reauthMinutes': range(1, 121), 'webmailIdle': (15, 30, 60), 'cacheDays': range(1, 33)}
    if not g.body or not g.body.keys() <= options.keys() | limits.keys():
        raise Problem(tr('请指定有效的模块。', 'Select a valid module.'))
    with lock, collector_hub.gate:
        with Session.begin() as db:
            for key, item in g.body.items():
                if key in limits:
                    if type(item) is not int or item not in limits[key]:
                        raise Problem(tr('请检查设置的时间范围。', 'Check the time range.'))
                    console_save(db, key, str(item))
                    log(db, g.ip, '更新管理后台设置', f'{key} {item}')
                    continue
                name = options[key]
                if module_overrides[name] is not None:
                    raise Problem(tr('此开关由服务器配置管理。', 'This switch is managed by the server.'), 409)
                status = 'on' if flag(key) else 'off'
                console_save(db, name, status)
                log(db, g.ip, '更改 PEM 模块设置', name + ' ' + status)
            if g.body.get('webmailEnabled') is False:
                console_save(db, 'mail_epoch', secrets.token_hex(16))
        if g.body.get('collectorEnabled') is False:
            collector_hub.pause()
        if g.body.get('webmailEnabled') is False:
            webmail.end_sessions()
    return dict(ok=True)


def verify_current(db, via):
    session = db.get(ConsoleLogin, g.sid)
    if not session or session.ip != g.ip:
        raise Problem('请先登录', 401)
    session.verified = int(time.time())
    db.execute(delete(Attempt).where(Attempt.ip == g.ip))
    log(db, g.ip, 'PEM 身份复核', via)
    return dict(ok=True)


@app.post('/api/verify', endpoint='verify_session')
@app.post('/api/login')
def login():
    with lock:
        with Session() as db:
            blocked(db)
            if not g.manager or passkey_only(db):
                raise Problem('密码登录不可用', 403)
            email = field('admin').lower()
            user = console_users.account(db, email=email)
            verifier = user.password if user else console_value(db, 'password')
        valid = check_password_hash(verifier, field('password', 256, False))
        verifying = request.endpoint == 'verify_session'
        if not valid or not user or (verifying and user.owner != g.owner):
            record_failure()
        with Session.begin() as db:
            blocked(db)
            if passkey_only(db) or user != console_users.account(db, owner=user.owner):
                raise Problem('密码登录不可用', 403)
            if verifying:
                return verify_current(db, 'password')
            return new_session(db, 'password', user.owner)


@app.post('/api/manager/login-policy')
def login_policy():
    fresh()
    mode = field('mode', 20)
    if mode not in LOGIN_MODES:
        raise Problem(tr('请选择有效的登录方式。', 'Choose a valid sign-in method.'))
    if PASSKEY_ONLY is not None:
        raise Problem(tr('登录方式由服务器 PEM_PASSKEY_ONLY 管理。', 'PEM_PASSKEY_ONLY controls sign-in on the server.'), 409)
    with lock, Session.begin() as db:
        user = console_users.account(db, owner=g.owner)
        current = login_mode(db)
        if not user or user.role != 'admin' or session_problem(db.get(ConsoleLogin, g.sid), g.ip, current, time.time()):
            raise Problem('请先登录', 401)
        if current != field('previous', 20):
            raise Problem(tr('登录方式已变更，请刷新后重试。', 'Sign-in settings changed. Refresh and try again.'), 409)
        if mode == current:
            return dict(ok=True, signedOut=False)
        if mode == 'passkeyOnly' and any(not console_users.keys(db, owner) for owner in {'', g.owner}):
            raise Problem(tr('当前管理员和初始管理员都需要先绑定通行密钥。',
                             'Both you and the initial administrator need a registered passkey.'), 409)
        save_login_mode(db, mode)
        signed_out = mode.endswith('Only') or current.endswith('Only')
        if signed_out:
            db.execute(delete(ConsoleLogin))
            challenges.clear()
        log(db, g.ip, '更改 PEM 登录方式', f'{g.manager} · {current} → {mode}')
    response = jsonify(ok=True, signedOut=signed_out)
    if signed_out:
        response.delete_cookie(COOKIE, secure=SECURE, httponly=True, samesite='Strict')
    return response


@app.post('/api/manager/password')
def manager_password():
    fresh()
    old = field('currentPassword', 256, False)
    new = field('newPassword', 256, False)
    if not old or len(new) < 12 or not new.strip() or old == new:
        raise Problem(tr('请输入当前密码及不同的 12～256 位新密码。', 'Enter the current password and a different new password of 12–256 characters.'))
    with lock:
        with Session() as db:
            blocked(db)
            user = console_users.account(db, owner=g.owner)
            if not user or not db.get(ConsoleLogin, g.sid):
                raise Problem('请先登录', 401)
            verifier = user.password
        if not check_password_hash(verifier, old):
            try:
                record_failure()
            except Problem as exc:
                if exc.code == 401:
                    raise Problem(tr('当前密码错误，再次输错将封禁此 IP。', 'Incorrect current password. Another failure will block this IP.'), 403) from None
                raise
        updated = generate_password_hash(new)
        with Session.begin() as db:
            blocked(db)
            if not db.get(ConsoleLogin, g.sid) or user != console_users.account(db, owner=g.owner):
                raise Problem('请先登录', 401)
            console_users.save_password(db, g.owner, updated)
            db.execute(delete(Attempt).where(Attempt.ip == g.ip))
            log(db, g.ip, '修改 PEM 登录密码', g.manager)
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, secure=SECURE, httponly=True, samesite='Strict')
    return response


@app.post('/api/logout')
def logout():
    with Session.begin() as db:
        db.execute(delete(ConsoleLogin).where(ConsoleLogin.token == g.sid))
        log(db, g.ip, '退出登录')
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, secure=SECURE, httponly=True, samesite='Strict')
    return response


def poste():
    with Session() as db:
        return Poste(value(db, 'server'), g.admin, decrypt(value(db, 'password')),
                     decrypt(value(db, 'monitor')), saved_tls(db))


class VerificationRequired(Problem):
    pass


@app.errorhandler(VerificationRequired)
def verification_required(error):
    return jsonify(error=error.message, reauth=True, reauthMinutes=g.modules['reauthMinutes']), 403


def fresh():
    minutes = g.modules['reauthMinutes']
    if not g.login or time.time() - g.login.verified >= minutes * 60:
        raise VerificationRequired(tr(f'此操作需要在最近 {minutes} 分钟内验证管理员身份。',
                                      f'Verify your administrator identity to continue. Verification lasts {minutes} min.'), 403)


@app.post('/api/collector/policy')
def collector_policy():
    fresh()
    with lock:
        collector_hub.set_policy(g.site, g.body, g.ip)
    return dict(ok=True)


def passkey_mode():
    mode = field('mode')
    if not g.manager or mode not in ('register', 'login', 'verify') or (mode != 'login' and not g.login):
        raise Problem('无法执行此操作')
    if mode == 'register':
        fresh()
    elif g.login_mode == 'passwordOnly':
        raise Problem(tr('仅允许账户密码登录和复核。', 'Only password sign-in and verification are allowed.'), 403)
    return mode


@app.post('/api/passkey/options')
def options():
    mode = passkey_mode()
    uv = UserVerificationRequirement.REQUIRED
    if mode == 'register':
        with Session() as db:
            exclude = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(k.credential)) for k in console_users.keys(db, g.owner)]
            if len(exclude) >= 12:
                raise Problem('最多注册 12 个通行密钥')
            opts = generate_registration_options(rp_id=RP, rp_name='PosteEmailManager', user_name=g.manager,
                user_id=base64url_to_bytes(g.owner or console_value(db, 'handle')), exclude_credentials=exclude,
                authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                    require_resident_key=True, user_verification=uv))
    else:
        opts = generate_authentication_options(rp_id=RP, user_verification=uv)
    token = secrets.token_urlsafe(32)
    with lock:
        challenges[digest(token)] = (mode, g.ip, g.sid, time.monotonic(), opts.challenge, g.site)
        while len(challenges) > 1024:
            challenges.popitem(last=False)
    response = jsonify(json.loads(options_to_json(opts)))
    response.set_cookie(COOKIE + '_challenge', token, secure=SECURE, httponly=True, samesite='Strict', max_age=120)
    return response


@app.post('/api/passkey/finish')
def finish():
    mode = passkey_mode()
    credential = g.body.get('credential')
    with lock:
        entry = challenges.pop(digest(request.cookies.get(COOKIE + '_challenge', '')), None)
        if not entry or entry[5] != g.site or entry[:3] != (mode, g.ip, g.sid) or time.monotonic() - entry[3] > 120:
            raise Problem('通行密钥请求已失效，请重试', 403)
        args = dict(credential=credential, expected_challenge=entry[4], expected_rp_id=RP,
                    expected_origin=PUBLIC, require_user_verification=True)
        try:
            with Session.begin() as db:
                blocked(db)
                if mode == 'register':
                    result = verify_registration_response(**args)
                    cid = bytes_to_base64url(result.credential_id)
                    name = field('name', 80) or '通行密钥'
                    if db.get(ConsolePasskey, digest(cid)):
                        raise Problem('该通行密钥已经注册')
                    if not db.get(ConsoleLogin, g.sid) or len(console_users.keys(db, g.owner)) >= 12:
                        raise Problem('通行密钥请求已失效，请重试', 403)
                    db.add(ConsolePasskey(uid=digest(cid), owner=g.owner, credential=cid, name=name,
                                   public=bytes_to_base64url(result.credential_public_key), counter=result.sign_count))
                    log(db, g.ip, '注册通行密钥', g.manager + ' · ' + name)
                    return {'ok': True}
                if login_mode(db) == 'passwordOnly':
                    raise Problem(tr('仅允许账户密码登录和复核。', 'Only password sign-in and verification are allowed.'), 403)
                key = db.get(ConsolePasskey, digest(credential['id']))
                user = console_users.account(db, owner=key.owner) if key else None
                if not user or credential['response'].get('userHandle') != user.handle or (mode == 'verify' and key.owner != g.owner):
                    raise Problem('通行密钥验证失败', 403)
                result = verify_authentication_response(**args, credential_public_key=base64url_to_bytes(key.public),
                                                        credential_current_sign_count=key.counter)
                if result.credential_id != base64url_to_bytes(key.credential):
                    raise Problem('通行密钥验证失败', 403)
                key.counter = result.new_sign_count
                if mode == 'verify':
                    return verify_current(db, 'passkey')
                return new_session(db, 'passkey', key.owner)
        except (WebAuthnException, ValueError, TypeError, AttributeError, KeyError, IndexError):
            raise Problem('通行密钥验证失败', 403) from None


@app.post('/api/passkey/remove')
def remove():
    fresh()
    with lock, Session.begin() as db:
        key = db.get(ConsolePasskey, field('id', 64))
        if not key or key.owner != g.owner or (passkey_only(db) and len(console_users.keys(db, g.owner)) <= 1):
            raise Problem('通行密钥不存在或必须保留最后一把密钥')
        db.delete(key)
        db.execute(delete(ConsoleLogin).where(ConsoleLogin.owner == g.owner, ConsoleLogin.token != g.sid))
        log(db, g.ip, '移除通行密钥', g.manager + ' · ' + key.name)
    return {'ok': True}


console_users.register(app, field, fresh, lock)
templates_api.register(app, poste, field, flag, lock)
if WEBMAIL_AVAILABLE:
    mail_access.register(app, poste, field, fresh, lock)
    mail_migration.register(app, poste, field, fresh, lock)
    sites.register_mail(app, field, fresh, lock)
    webmail.register(app, saved_tls, SECURE, lock)
maintenance.register(app, fresh, lock)
storage_backend.register(app, fresh, lock)
sync_service.register(app)
operations.register(app, poste, field, flag, fresh, lock)
activity.register(app, poste)
sieve_batch.register(app, poste, field, flag, lock)
doctor.register(app, poste)
register_pins(app, field, flag, lock)


@app.get('/api/boxes')
def boxes():
    mailboxes = sync_service.mailboxes()
    listing = list_boxes(mailboxes, request.args, mailbox_pins(mailboxes))
    scripts = sync_service.scripts([item['address'].lower() for item in listing['results']])
    for item in listing['results']:
        item['effect'] = sieve_batch.effect(scripts.get(item['address'].lower()), request.headers.get('X-PEM-Lang') != 'zh')
    return listing


@app.post('/api/password')
def password():
    return {'password': generate_password()}


@app.post('/api/boxes')
def create_box():
    email = address(field('email'))
    password = field('password', 256, False) or generate_password()
    if len(password) < 12 or not password.isprintable():
        raise Problem('自定义密码至少 12 位，请使用可打印字符')
    script = selected_script(email) if flag('apply') else ''
    client = poste()
    client.call('boxes', 'POST', {'email': email, 'name': field('name', 100), 'passwordPlaintext': password})
    status, warning = 'skipped', ''
    if script:
        try:
            client.call('boxes/' + quote(email) + '/sieve', 'PATCH', {'script': script})
            status = 'applied'
        except Problem as error:
            status, warning = 'failed', translate(error.message)
    with Session.begin() as db:
        log(db, g.ip, {'applied': '创建邮箱并应用规则', 'skipped': '创建邮箱', 'failed': '创建邮箱，规则应用失败'}[status], email)
    return dict(email=email, password=password, sieve=status, warning=warning, retry=script if warning else '')


@app.get('/api/box')
def box():
    email = address(request.args.get('email', ''))
    result = sync_service.box(email)
    if g.collector_enabled and request.args.get('stats') != '0':
        try:
            result['stats'] = activity.daily(email)
        except Problem as error:
            result['detail'] = ' / '.join(filter(None, (result['detail'], translate(error.message))))
    return result


@app.get('/api/box/activity')
def box_activity():
    email = address(request.args.get('email', ''))
    return detail_store.trend(email)


@app.post('/api/sieve')
def sieve():
    email = address(field('email'))
    script = selected_script(email)
    poste().call('boxes/' + quote(email) + '/sieve', 'PATCH', {'script': script})
    with Session.begin() as db:
        log(db, g.ip, '更新 Sieve 规则', email)
    return {'ok': True}


@app.post('/api/status')
def status():
    email = address(field('email'))
    if 'disabled' not in g.body:
        raise Problem('请指定目标状态')
    disabled = flag('disabled')
    client = poste()
    path = 'boxes/' + quote(email)
    if email == g.admin or client.call(path).get('super_admin'):
        raise Problem('无法在此处更改管理员状态', 403)
    client.call(path, 'PATCH', {'disabled': disabled})
    with Session.begin() as db:
        log(db, g.ip, '停用邮箱' if disabled else '启用邮箱', email)
    return {'ok': True}


@app.post('/api/monitor')
def monitor():
    token = monitor_token()
    if token:
        client = poste()
        client.monitor = token
        client.call('monitoring/health')
    with Session.begin() as db:
        save(db, 'monitor', encrypt(token) if token else '')
        log(db, g.ip, '更新监控令牌' if token else '关闭详细监控')
    return {'ok': True}


@app.get('/api/health')
def health():
    data = sync_service.health()
    if data['report']:
        from collector import collect, mode
        if mode() in ('push', 'local', 'ssh'):
            try:
                data['report']['today'] = collect('today')
            except Problem as exc:
                data['detail'] += ' ' + translate(exc.message)
        data['report'].pop('counters', None)
    return data


@app.get('/api/audit')
def audit():
    return runtime_status.audit()


runtime_status.register(app)
system_logs.register(app, fresh)
data_policy.register(app, fresh, lock)


if __name__ == '__main__':
    if len(sys.argv) > 1:
        cli()
    else:
        from waitress import serve
        host = os.getenv('PEM_BIND', '127.0.0.1')
        if not SECURE and not ipaddress.ip_address(host).is_loopback:
            raise SystemExit('非回环监听需要配置 HTTPS PEM_ORIGIN 和 TLS 反向代理')
        with service_lock(exclusive=True), collector_hub.listener(), collector_https.listener(), sync_service.scheduler():
            import operations_sync
            operations_sync.start(app, poste)
            logging.info('PosteEmailManager %s bind=%s:%s collector=%s', VERSION, host, os.getenv('PEM_PORT', '8787'), collector_hub.listening())
            serve(app, host=host, port=int(os.getenv('PEM_PORT', '8787')), threads=8, clear_untrusted_proxy_headers=False,
                  max_request_body_size=29 * 1024 * 1024, max_request_header_size=16384, channel_timeout=40, expose_tracebacks=False)
