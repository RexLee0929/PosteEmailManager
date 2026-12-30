import secrets
from types import SimpleNamespace

from flask import g, request
from sqlalchemy import delete, select
from werkzeug.security import generate_password_hash

from language import tr
from poste import Problem, address
from store import (ConsoleLogin, ConsolePasskey, ConsoleUser, Session, console_save,
                   console_value, log, passkey_only)


ROLES = ('admin', 'tester')
READS = {'boxes', 'box', 'box_activity', 'domains', 'sieve_effect', 'audit', 'health', 'runtime', 'sync_status',
         'activity_logs', 'activity_summary', 'activity_detail', 'doctor_domains', 'collector_status',
         'storage', 'data_settings', 'console_users', 'system_log_list', 'system_log_export'}
QUERIES = {'mail_ops': ('list', 'preview'), 'smtp_list': ('list',), 'database': ('check',),
           'sieve_batch': ('preview',), 'passwords': ('list', 'refresh'), 'enter_webmail': ('options',)}


def authorize():
    if g.role == 'admin':
        return
    if g.role == 'tester':
        endpoint = request.endpoint
        if request.method in ('GET', 'HEAD') and endpoint in READS:
            return
        if request.method == 'POST':
            if endpoint in ('logout', 'verify_session', 'manager_password', 'remove', 'preview'):
                return
            if endpoint == 'doctor_scan' and not any(g.body.get(k) for k in ('email', 'password')):
                return
            if g.body.get('action') in QUERIES.get(endpoint, ()):
                return
    raise Problem(tr('测试员只有只读权限。', 'Testers have read-only access.'), 403)


def account(db, *, owner=None, email=None):
    primary = console_value(db, 'admin')
    if not primary:
        return None
    if owner == '' or email == primary:
        return SimpleNamespace(email=primary, handle=console_value(db, 'handle'), role='admin',
                               password=console_value(db, 'password'), owner='')
    user = db.get(ConsoleUser, email) if email else db.scalar(select(ConsoleUser).where(ConsoleUser.handle == owner))
    if user and user.enabled and user.role in ROLES:
        return SimpleNamespace(email=user.email, handle=user.handle, role=user.role, password=user.password, owner=user.handle)
    return None


def save_password(db, owner, verifier):
    if owner:
        db.scalar(select(ConsoleUser).where(ConsoleUser.handle == owner)).password = verifier
    else:
        console_save(db, 'password', verifier)
    db.execute(delete(ConsoleLogin).where(ConsoleLogin.owner == owner))


def keys(db, owner):
    return db.scalars(select(ConsolePasskey).where(ConsolePasskey.owner == owner)).all()


def register(app, field, fresh, lock):
    @app.route('/api/users', methods=['GET', 'POST'])
    def console_users():
        if request.method == 'GET':
            with Session() as db:
                rows = [dict(email=console_value(db, 'admin'), role='admin', primary=True, enabled=True)]
                rows.extend(dict(email=u.email, role=u.role, primary=False, enabled=bool(u.enabled))
                            for u in db.scalars(select(ConsoleUser).order_by(ConsoleUser.email)))
                return dict(users=rows)
        fresh()
        email, action = address(field('email')), field('action')
        role = field('role', 16)
        if action in ('create', 'role') and role not in ROLES:
            raise Problem(tr('请选择系统管理员或测试员，用户角色暂未开放。', 'Choose administrator or tester. The user role is unavailable.'))
        if action in ('create', 'reset'):
            password = field('password', 256, False)
            if len(password) < 12 or not password.strip():
                raise Problem(tr('密码需要 12 至 256 个字符。', 'Use 12 to 256 characters.'))
            verifier = generate_password_hash(password)
        with lock, Session.begin() as db:
            if not db.get(ConsoleLogin, g.sid):
                raise Problem('请先登录', 401)
            if email in (console_value(db, 'admin'), g.manager):
                raise Problem(tr('请保留初始管理员及当前账户。', 'The initial administrator and current account are protected.'), 403)
            user = db.get(ConsoleUser, email)
            if action == 'create':
                if user:
                    raise Problem(tr('账户已存在。', 'Account already exists.'), 409)
                if passkey_only(db):
                    raise Problem(tr('请先在服务器临时开放密码登录，待新账户注册通行密钥后再开启仅通行密钥。', 'Enable password sign-in on the server until the new account has registered a passkey.'), 409)
                user = ConsoleUser(email=email, role=role, password=verifier, handle=secrets.token_urlsafe(32))
                db.add(user)
            elif not user or user.email != email:
                raise Problem(tr('账户不存在。', 'Account not found.'), 404)
            elif action == 'role':
                user.role = role
            elif action in ('enable', 'disable'):
                user.enabled = int(action == 'enable')
            elif action == 'reset':
                if passkey_only(db):
                    raise Problem(tr('仅通行密钥模式下无法重置登录凭据。', 'Credential reset requires password sign-in.'), 409)
                user.password = verifier
            elif action == 'delete':
                db.delete(user)
            else:
                raise Problem('未知账户操作')
            if action != 'create':
                db.execute(delete(ConsoleLogin).where(ConsoleLogin.owner == user.handle))
            if action in ('delete', 'reset'):
                db.execute(delete(ConsolePasskey).where(ConsolePasskey.owner == user.handle))
            label = {'create': '创建', 'role': '调整角色', 'enable': '启用', 'disable': '停用', 'reset': '重置凭据', 'delete': '删除'}[action]
            log(db, g.ip, 'PEM 账户 · ' + label, f'{email} · {user.role} · {g.manager}')
        return dict(ok=True)
