import ipaddress
from collections import Counter
from threading import RLock
from urllib.parse import urlsplit

from flask import g, request
from sqlalchemy import delete

from language import tr
from poste import Problem, domain, tls_policy
from site_context import current_site, site_env
from store import Session, log, models, save, site_list, value


gate = RLock()
active = Counter()


def select_site():
    requested = request.headers.get('X-PEM-Site') or request.args.get('site', '')
    with gate, Session() as db:
        g.sites = site_list(db)
        ids = [item['id'] for item in g.sites]
        if requested not in ids:
            if request.endpoint in ('state', 'webmail.state', 'setup', 'login', 'logout', 'options', 'finish', 'remove', 'modules', 'storage', 'database', 'verify_session',
                                    'system_log_list', 'system_log_export', 'system_log_settings'):
                requested = ids[0] if ids else ''
            elif requested or (ids and 'default' not in ids):
                raise Problem(tr('邮局已变更，请重新选择。', 'Select a connected server again.'), 409)
            elif ids:
                requested = 'default'
        g.site = requested
        g.site_token = current_site.set(requested or 'default')
        g.site_busy = request.method == 'POST' or request.blueprint == 'webmail'
        if g.site_busy:
            active[requested] += 1


def release_site(error):
    token = g.pop('site_token', None)
    if token is not None:
        current_site.reset(token)
        if g.site_busy:
            with gate:
                active[g.site] -= 1
                if not active[g.site]:
                    del active[g.site]


def cookie(name):
    site = current_site.get()
    return name if site == 'default' else name + '-' + site


def mail_host(host):
    if not host or '%' in host:
        raise Problem(tr('邮件主机无效', 'Invalid mail host'))
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return domain(host)


def default_host(server, protocol):
    host = urlsplit(server).hostname.rstrip('.')
    if host == 'localhost':
        return host
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        prefix, _, suffix = host.partition('.')
        if prefix in ('mail', 'poste', 'posteio', 'webmail', 'smtp', 'imap', 'mx', 'www') and '.' in suffix:
            host = suffix
        return protocol + '.' + host


def mail_endpoint(protocol, host, security, port, mode, pin):
    if security not in ('tls', 'starttls'):
        raise Problem(tr('仅支持 TLS 直连或 STARTTLS。', 'Use TLS or STARTTLS.'))
    if mode not in ('inherit', 'system', 'pin'):
        raise Problem(tr('未知的证书验证方式', 'Unknown certificate verification method'))
    if port is None:
        port = {'imap': (993, 143), 'smtp': (465, 587)}[protocol][security == 'starttls']
    if isinstance(port, str) and port.isascii() and port.isdecimal() and len(port) <= 5:
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise Problem(tr('邮件端口应为 1 至 65535 的整数。', 'Enter a mail port from 1 to 65535.'))
    return {protocol + 'Host': mail_host(host), protocol + 'Security': security, protocol + 'Port': port,
            protocol + 'TLS': mode, protocol + 'Pin': pin if mode == 'pin' else ''}


def mail_defaults():
    defaults = {}
    for p in ('imap', 'smtp'):
        prefix = 'PEM_' + p.upper() + '_'
        security = site_env(prefix + 'SECURITY') or 'tls'
        defaults[p + 'Host'] = site_env(prefix + 'HOST') or site_env('PEM_MAIL_HOST')
        defaults[p + 'Security'] = security
        defaults[p + 'Port'] = site_env(prefix + 'PORT') or {'imap': (993, 143), 'smtp': (465, 587)}[p][security == 'starttls']
    return defaults


def mail_options(server, field):
    result = {}
    use_defaults = request.endpoint != 'bind_site' or current_site.get() == 'default'
    for protocol in ('imap', 'smtp'):
        prefix = 'PEM_' + protocol.upper() + '_'
        host = field(protocol + 'Host', 255) or field('mailHost', 255)
        if not host and use_defaults:
            host = site_env(prefix + 'HOST') or site_env('PEM_MAIL_HOST')
        host = host or default_host(server, protocol)
        security = field(protocol + 'Security', 10) or (site_env(prefix + 'SECURITY') if use_defaults else '') or 'tls'
        mode = field(protocol + 'TLS', 10) or field('mailTLS', 10) or 'system'
        pin = ''
        if mode == 'pin':
            pin = tls_policy(server, mode, pin=field(protocol + 'Pin', 128) or field('mailPin', 128))['pin']
        key = protocol + 'Port'
        if key in g.body and type(g.body[key]) is not int:
            raise Problem(tr('邮件端口必须是整数。', 'A mail port must be an integer.'))
        port = g.body.get(key, (site_env(prefix + 'PORT') or None) if use_defaults else None)
        result.update(mail_endpoint(protocol, host, security, port, mode, pin))
        result[key] = str(result[key])
    return result


def clear_mail_credentials(db):
    db.execute(delete(models().MailAccess))
    db.execute(delete(models().MailLogin))


def register_mail(app, field, fresh, lock):
    import webmail

    @app.post('/api/sites/mail')
    def update_mail():
        fresh()
        if g.body.get('confirm') is not True:
            raise Problem(tr('请确认 WebMail 连接变更风险。', 'Confirm the WebMail connection change.'))
        with lock:
            with Session.begin() as db:
                server = value(db, 'server')
                options = mail_options(server, field)
                current = webmail.mail_settings(db)
                if all(str(current[k]) == v for k, v in options.items()):
                    return dict(changed=False)
                for key, data in options.items():
                    save(db, key, data)
                for key in ('mailHost', 'mailTLS', 'mailPin', 'mailTrust'):
                    save(db, key, '')
                clear_mail_credentials(db)
                log(db, g.ip, '更新 WebMail 连接并清除本地邮箱凭据', server)
            webmail.invalidate_site(server)
        return dict(changed=True)
