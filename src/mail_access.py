import imaplib
import secrets
import ssl
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from flask import g

import app_metadata
from language import tr
from operations import Admin, audit, can_receive, password_list
from poste import Problem, address, generate_password
from store import models, Session, decrypt, digest, encrypt
import webmail


def account(client, email):
    return digest(client.endpoint.geturl() + '\n' + email)


def unlock(secret, prefix):
    if secret:
        try:
            data = decrypt(secret)
            if data.startswith(prefix):
                return data[len(prefix):]
        except InvalidToken:
            pass
    return ''


def remember(client, email, uid, password):
    key = account(client, email)
    with Session.begin() as db:
        db.merge(models().MailAccess(account=key, app_id=uid, secret=encrypt(key + ':' + uid + ':' + password)))
        login = db.get(models().MailLogin, key)
        if login and login.mode == 'app':
            login.automatic = 0


def forget(client, email, uid):
    key = account(client, email)
    with Session.begin() as db:
        row = db.get(models().MailAccess, key)
        if row and row.app_id == uid:
            db.delete(row)
            login = db.get(models().MailLogin, key)
            if login and login.mode == 'app':
                login.automatic = 0
    webmail.invalidate_delegated(client.endpoint.geturl(), email)


def clear_password(client, email):
    with Session.begin() as db:
        login = db.get(models().MailLogin, account(client, email))
        if login:
            login.secret = ''
            if login.mode == 'password':
                login.automatic = 0
    webmail.invalidate_delegated(client.endpoint.geturl(), email)


def settings(key):
    with Session() as db:
        login = db.get(models().MailLogin, key)
        app = db.get(models().MailAccess, key)
        mode = login.mode if login else 'app'
        saved = bool(login and unlock(login.secret, key + ':password:'))
        available = bool(app and unlock(app.secret, key + ':' + app.app_id + ':'))
        return dict(mode=mode, saved=saved, stored=bool(login and login.secret), appSaved=available,
                    automatic=bool(login and login.automatic and (saved if mode == 'password' else available)))


def save_settings(key, mode, automatic, password=''):
    with Session.begin() as db:
        login = db.get(models().MailLogin, key)
        if not login:
            login = models().MailLogin(account=key)
            db.add(login)
        login.mode = mode
        login.automatic = int(automatic)
        if password:
            login.secret = encrypt(key + ':password:' + password)
    audit('保存 WebMail 登录设置', f'{g.mail_user} · {mode} · auto={automatic} · save={bool(password)}')


def fallback(key, mode, message):
    with Session.begin() as db:
        login = db.get(models().MailLogin, key)
        if login and login.mode == mode:
            login.automatic = 0
    audit('WebMail 登录降级', g.mail_user + ' · ' + mode)
    return dict(mailboxLogin=True, error=message), 409


def credential(client, email, create):
    path = '/admin/box/' + email + '/app-passwords'
    with Admin(client) as admin:
        page, result = app_metadata.live_list(admin, email)
        items = result['items']
        entries = [item for item in items if item['name'] == 'WebMail']
        readers = [item for item in items if can_receive(item)]
        if len(readers) > 1:
            raise Problem(tr('该邮箱有多条收信应用密码，IMAP 认证可能失败。请使用邮箱密码，或核对已有应用密码。',
                             'Multiple app passwords have read access. IMAP authentication may fail. Use the mailbox password or review app passwords.'), 409)
        if not entries and readers:
            raise Problem(tr('已有其他应用密码允许收信。创建 WebMail 可能导致两个客户端都无法登录。请使用邮箱密码，或先核对已有应用密码。',
                             'Another app password already has read access. Adding WebMail could prevent both clients from signing in. Use the mailbox password or review app passwords.'), 409)
        if not entries:
            if not create:
                with Session.begin() as db:
                    stale = db.get(models().MailAccess, account(client, email))
                    if stale:
                        db.delete(stale)
                raise Problem(tr('WebMail 应用密码已失效，请使用邮箱密码或重新确认创建。', 'WebMail is unavailable. Use the mailbox password or confirm creation again.'), 409)
            secret = generate_password()
            data = {'name': 'WebMail', 'password': secret, 'scopes[]': ['read', 'write'], '_token': admin.token(page)}
            app_metadata.store(email, None, error='pending')
            updated = admin.submit(path + '/new', data, path)
            items = password_list(updated, path)
            app_metadata.observed(email, items)
            created = [item for item in items if item['name'] == 'WebMail']
            if len(created) != 1:
                raise Problem(tr('未能确认 WebMail 应用密码创建结果，请检查应用密码列表。', 'Check the app password list. WebMail creation could not be verified.'), 409)
            remember(client, email, created[0]['id'], secret)
            audit('创建应用密码', email + ' · WebMail')
            if not can_receive(created[0]) or sum(map(can_receive, items)) != 1:
                raise Problem(tr('收信权限异常或冲突，请核对应用密码。', 'Missing or conflicting read access. Check app passwords.'), 409)
            return secret
    key = account(client, email)
    with Session() as db:
        row = db.get(models().MailAccess, key)
        if len(entries) == 1 and can_receive(entries[0]) and row and row.app_id == entries[0]['id']:
            secret = unlock(row.secret, key + ':' + row.app_id + ':')
            if secret:
                return secret
    raise Problem(tr('已有 WebMail 应用密码，但密文或收信权限不可用。请使用邮箱密码，或在“编辑 → 应用密码”核对。',
                     'An existing WebMail password lacks a matching secret or read access. Use the mailbox password or check Edit → App passwords.'), 409)


def option(name):
    value = g.body.get(name, False)
    if not isinstance(value, bool):
        raise Problem(tr('选项格式不正确', 'Invalid option'))
    return value


def register(app, poste, field, fresh, lock):
    @app.post('/api/webmail')
    def enter_webmail():
        email = address(field('email'))
        action = field('action') or ('password' if 'password' in g.body else 'options')
        if action not in ('options', 'save', 'clear', 'auto', 'create', 'app', 'password', 'saved'):
            raise Problem(tr('未知登录操作', 'Unknown sign-in action'))
        if action != 'options':
            fresh()
        with lock:
            client = poste()
            if action == 'options':
                import sync_service
                box = sync_service.box(email)['profile']
            else:
                box = client.call('boxes/' + quote(email))
            if box.get('address', '').lower() != email or (box.get('super_admin') and email != g.admin):
                raise Problem(tr('此账号不可通过当前管理员登录 WebMail。', 'This mailbox cannot be opened by the current administrator.'), 403)
            key = account(client, email)
            if action == 'options':
                return settings(key)
            if action == 'clear':
                clear_password(client, email)
                audit('清除 WebMail 邮箱密码', email)
                return settings(key)
            if box.get('disabled') or box.get('redirect_only'):
                raise Problem(tr('此邮箱已停用或仅转发。', 'This mailbox is disabled or forward-only.'), 403)
            webmail.connection_settings()
            g.mail_user = email
            automatic = option('automatic')
            password = field('password', 1024, False)
            if action == 'save':
                mode = field('mode')
                if mode not in ('password', 'app') or (mode == 'app' and password):
                    raise Problem(tr('登录设置无效', 'Invalid sign-in settings'))
                if not password and not automatic:
                    save_settings(key, mode, False)
                    return settings(key)
            elif action == 'auto':
                current = settings(key)
                if not current['automatic']:
                    return dict(mailboxLogin=True, error=tr('自动登录不可用，请重新登录。', 'Automatic sign-in unavailable. Sign in again.')), 409
                mode = current['mode']
            else:
                mode = 'password' if action in ('password', 'saved') else 'app'
            manual = action == 'password' or (action == 'save' and password)
            save = action == 'save' or (action == 'password' and option('save'))
            if manual:
                if not password or (automatic and not save):
                    raise Problem(tr('请输入邮箱密码，自动登录需保存密码。', 'Enter the mailbox password. Automatic sign-in requires saving it.'))
                webmail.check_rate('webmail.login', g.ip)
                g.password = password
            elif mode == 'password':
                with Session() as db:
                    login = db.get(models().MailLogin, key)
                    g.password = unlock(login.secret, key + ':password:') if login else ''
                if not g.password:
                    return fallback(key, mode, tr('已保存的邮箱密码不可用，请重新输入。', 'Saved password unavailable. Enter it again.'))
            else:
                try:
                    g.password = credential(client, email, action == 'create')
                except Problem as exc:
                    if exc.code == 409:
                        return fallback(key, mode, exc.message)
                    raise
            tab = secrets.token_hex(16)
            g.mail_sid = digest(g.sid + ':' + tab)
            try:
                with webmail.imap():
                    if action != 'save':
                        webmail.profile()
            except ssl.SSLError:
                raise Problem(tr('IMAP 证书验证失败，请核对邮件主机及邮件 TLS 设置。',
                                 'IMAP certificate verification failed. Check the mail host and mail TLS settings.'), 502) from None
            except (OSError, imaplib.IMAP4.error):
                raise Problem(tr(f'无法连接 IMAP，请检查管理后台到 {g.imap_host}:{g.imap_port} 的直连和服务状态。',
                                 f'IMAP unavailable. Check the direct connection to {g.imap_host}:{g.imap_port}.'), 502) from None
            except Problem as exc:
                if exc.code not in (401, 503):
                    raise
                if manual:
                    audit('WebMail 邮箱密码验证失败', email)
                    if exc.code == 503:
                        raise
                    raise Problem(tr('邮箱登录被拒绝，请核对邮箱密码和账号状态。', 'IMAP sign-in rejected. Check the mailbox password and account status.'), 403) from None
                if exc.code == 401 and mode == 'password':
                    clear_password(client, email)
                message = tr('凭据未通过 IMAP 验证，请重新输入邮箱密码或核对应用密码。', 'IMAP authentication failed. Enter the mailbox password or check app passwords.')
                return fallback(key, mode, exc.message if exc.code == 503 else message)
            if action != 'auto' and (not manual or save):
                save_settings(key, mode, automatic, password if manual else '')
            if action == 'save':
                return settings(key)
            audit('管理员打开 WebMail / Admin opened WebMail', email + ' · ' + action + ' · ' + mode)
            webmail.save_session(g.mail_sid, delegated=True)
            return dict(slot=tab)
