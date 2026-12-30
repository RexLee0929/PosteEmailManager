import hashlib
import os
import re
import secrets
import tempfile
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import database_transfer
from site_context import current_site, using_site

from cryptography.fernet import Fernet
from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, Text, create_engine, delete, select
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker

os.umask(0o077)
root = Path(__file__).resolve().parent
config = Path(os.environ.get('PEM_CONFIG') or root / 'settings.toml')
file_keys = set()
if config.exists() or os.getenv('PEM_CONFIG'):
    with config.open('rb') as f:
        for key, item in tomllib.load(f).items():
            if key not in {'PEM_DATA', 'PEM_DATABASE', 'MYSQL_DATABASE', 'PEM_REDIS_URL', 'PEM_SYSTEM_PROXY', 'PEM_ORIGIN', 'PEM_BIND', 'PEM_PORT', 'PEM_CA', 'PEM_LOCAL_TEST', 'PEM_SETUP_SERVER',
                           'PEM_DATABASE_TYPE', 'PEM_MYSQL_URL', 'PEM_REDIS_ENABLED', 'PEM_WEBMAIL_ENABLED', 'PEM_COLLECTOR_ENABLED',
                           'PEM_READ_CACHE_SECONDS', 'PEM_REDIS_CACHE_ENABLED',
                           'PEM_COLLECTOR_BIND', 'PEM_COLLECTOR_PORT', 'PEM_COLLECTOR_CA', 'PEM_COLLECTOR_CERT', 'PEM_COLLECTOR_KEY',
                           'PEM_COLLECTOR_HTTPS_HOST', 'PEM_COLLECTOR_HTTPS_BIND', 'PEM_COLLECTOR_HTTPS_PORT', 'PEM_AUDIT_DAYS',
                           'PEM_PASSKEY_ONLY', 'PEM_ACCESS_FILE', 'PEM_MAIL_HOST', 'PEM_IMAP_PORT', 'PEM_SMTP_PORT',
                           'PEM_IMAP_HOST', 'PEM_SMTP_HOST', 'PEM_IMAP_SECURITY', 'PEM_SMTP_SECURITY',
                           'PEM_POSTE_DATA', 'PEM_POSTE_SSH', 'PEM_DOCTOR_SERVER', 'PEM_DOCTOR_DOMAINS', 'PEM_DOCTOR_HOSTS'} and not re.fullmatch(
                               r'PEM_(?:POSTE_DATA|POSTE_SSH|DOCTOR_SERVER|DOCTOR_DOMAINS|DOCTOR_HOSTS|CA|MAIL_HOST|'
                               r'(?:IMAP|SMTP)_(?:HOST|PORT|SECURITY))_[a-f0-9]{16}', key):
                raise RuntimeError(f'未知配置项 {key}')
            if not os.environ.get(key):
                os.environ[key] = str(item)
                file_keys.add(key)
DATA = Path(os.getenv('PEM_DATA', root / 'data')).resolve()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
key_file = DATA / 'master.key'
mysql_config_file = DATA / 'mysql.connection'
pending_file = DATA / 'mysql.pending'
active_file = DATA / 'mysql.active'
if not key_file.exists() and (database_transfer.offline or mysql_config_file.exists() or pending_file.exists() or active_file.exists()):
    raise SystemExit('数据库切换需要原 PEM_DATA/master.key，请先恢复。')
if not key_file.exists():
    try:
        with key_file.open('xb') as f:
            f.write(Fernet.generate_key())
    except PermissionError:
        raise SystemExit(f'PEM 无法创建 {key_file}，请检查 PEM_DATA 挂载为可写，并授予容器用户该目录的写入权限。') from None
try:
    cipher = Fernet(key_file.read_bytes())
except PermissionError:
    raise SystemExit(f'PEM 无法读取 {key_file}，请核对现有密钥属主和目录权限。') from None


def setting_flag(name, default):
    raw = os.getenv(name, '').strip().lower()
    if not raw:
        return default
    if raw in ('true', '1', 'yes', 'on'):
        return True
    if raw in ('false', '0', 'no', 'off'):
        return False
    raise RuntimeError(f'{name} 需要指定 true 或 false')


MODULES = {'webmail': 'PEM_WEBMAIL_ENABLED', 'collector': 'PEM_COLLECTOR_ENABLED'}
module_overrides = {name: setting_flag(key, None) for name, key in MODULES.items()}
WEBMAIL_AVAILABLE = module_overrides['webmail'] is not False
collector_default = any(val and re.fullmatch(r'PEM_POSTE_(DATA|SSH)(_[a-f0-9]{16})?', key) for key, val in os.environ.items())
REDIS_URL = os.getenv('PEM_REDIS_URL', '').strip()
MYSQL_URL = os.getenv('PEM_MYSQL_URL', '').strip()
REDIS_CONNECTION = 'redisConnection'
_cache_seconds = os.getenv('PEM_READ_CACHE_SECONDS', '').strip()
if _cache_seconds and (not re.fullmatch('[0-9]{1,3}', _cache_seconds) or int(_cache_seconds) > 600):
    raise RuntimeError('PEM_READ_CACHE_SECONDS 需要指定 0–600 的整数')
storage_overrides = dict(redisEnabled=setting_flag('PEM_REDIS_ENABLED', None),
                         cacheEnabled=setting_flag('PEM_REDIS_CACHE_ENABLED', None),
                         readCacheSeconds=int(_cache_seconds) if _cache_seconds else None)
PASSKEY_ONLY = setting_flag('PEM_PASSKEY_ONLY', None)
backend = os.getenv('PEM_DATABASE_TYPE', '').strip().lower()
url = os.getenv('PEM_DATABASE') or 'sqlite:///' + (DATA / 'manager.sqlite').as_posix()
if backend == 'mysql':
    url = MYSQL_URL or url
    if not url.startswith('mysql+pymysql://'):
        raise RuntimeError('启用 MySQL 需要配置 PEM_MYSQL_URL 并指定数据库名')
elif backend == 'sqlite':
    if not url.startswith('sqlite:///'):
        url = 'sqlite:///' + (DATA / 'manager.sqlite').as_posix()
elif backend:
    raise RuntimeError('PEM_DATABASE_TYPE 仅支持 sqlite 或 mysql')
if not url.startswith(('mysql+pymysql://', 'sqlite:///')):
    raise RuntimeError('PEM_DATABASE 仅支持 mysql+pymysql 或 sqlite')
mysql_direct = url.startswith('mysql+pymysql://')
try:
    if mysql_direct:
        url = make_url(url)
        database = os.getenv('MYSQL_DATABASE')
        if database:
            if len(database) > 64 or not database.replace('_', 'a').replace('-', 'a').isalnum():
                raise ValueError
            url = url.set(database=database)
        if not url.database:
            raise ValueError
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
except Exception:
    raise SystemExit('请核对数据库连接配置、驱动及数据库名。') from None
Session = sessionmaker(engine, expire_on_commit=False)


class Control(DeclarativeBase):
    pass


class Attempt(Control):
    __tablename__ = 'attempts'
    ip = Column(String(45), primary_key=True)
    failures = Column(Integer, nullable=False)


class Site(Control):
    __tablename__ = 'pem_sites'
    id = Column(String(16), primary_key=True)
    label = Column(String(40), unique=True)
    server = Column(String(320), unique=True)


class CollectorPair(Control):
    __tablename__ = 'pem_collectors'
    site = Column(String(16), primary_key=True)
    fingerprint = Column(String(64), unique=True, nullable=False)


class Snapshot(Control):
    __tablename__ = 'pem_snapshots'
    scope = Column(String(64), primary_key=True)
    kind = Column(String(16), primary_key=True)
    name = Column(String(255), primary_key=True)
    data = Column(Text().with_variant(MEDIUMTEXT(), 'mysql'), nullable=False)


class SyncRun(Control):
    __tablename__ = 'pem_sync_runs'
    id = Column(Integer, primary_key=True)
    scope = Column(String(64), index=True, nullable=False)
    kind = Column(String(16), nullable=False)
    data = Column(Text().with_variant(MEDIUMTEXT(), 'mysql'), nullable=False)


class ConsoleSetting(Control):
    __tablename__ = 'pem_settings'
    name = Column(String(50), primary_key=True)
    value = Column(Text, nullable=False)


class ConsoleUser(Control):
    __tablename__ = 'pem_users'
    email = Column(String(254), primary_key=True)
    handle = Column(String(64), unique=True, nullable=False)
    password = Column(Text, nullable=False)
    role = Column(String(16), nullable=False)
    enabled = Column(Integer, nullable=False, default=1)


class ConsoleLogin(Control):
    __tablename__ = 'pem_logins'
    owner = Column(String(64), nullable=False, default='', server_default='')
    token = Column(String(64), primary_key=True)
    ip = Column(String(45), nullable=False)
    via = Column(String(20), nullable=False)
    issued = Column(BigInteger, nullable=False)
    last_seen = Column(BigInteger, nullable=False)
    verified = Column(BigInteger, nullable=False, default=0)


class ConsolePasskey(Control):
    __tablename__ = 'pem_passkeys'
    owner = Column(String(64), nullable=False, default='', server_default='')
    uid = Column(String(64), primary_key=True)
    credential = Column(Text, nullable=False)
    public = Column(Text, nullable=False)
    counter = Column(BigInteger, nullable=False)
    name = Column(String(80), nullable=False)


@lru_cache(maxsize=64)
def site_models(site):
    if site != 'default' and not re.fullmatch('[0-9a-f]{16}', site):
        raise ValueError('Invalid site id')
    prefix = '' if site == 'default' else f'p_{site}_'

    class Base(DeclarativeBase):
        pass


    class Setting(Base):
        __tablename__ = prefix + 'settings'
        name = Column(String(50), primary_key=True)
        value = Column(Text, nullable=False)


    class Rule(Base):
        __tablename__ = prefix + 'templates'
        domain = Column(String(253), primary_key=True)
        script = Column(Text, nullable=False)


    class Template(Base):
        __tablename__ = prefix + 'sieve_templates'
        id = Column(String(32), primary_key=True)
        domain = Column(String(253), index=True, nullable=False, default='')
        name = Column(String(80), nullable=False)
        script = Column(Text().with_variant(MEDIUMTEXT(), 'mysql'), nullable=False)
        position = Column(Integer, nullable=False)
        is_default = Column(Integer, nullable=False)
        revision = Column(Integer, nullable=False, default=1)
        bindings = relationship('TemplateDomain', cascade='all, delete-orphan')


    class TemplateDomain(Base):
        __tablename__ = prefix + 'sieve_template_domains'
        template_id = Column(String(32), ForeignKey(prefix + 'sieve_templates.id'), primary_key=True)
        domain = Column(String(253), primary_key=True, index=True)


    class Login(Base):
        __tablename__ = prefix + 'logins'
        token = Column(String(64), primary_key=True)
        ip = Column(String(45), nullable=False)
        via = Column(String(20), nullable=False)
        issued = Column(BigInteger, nullable=False)
        last_seen = Column(BigInteger, nullable=False)


    class Passkey(Base):
        __tablename__ = prefix + 'passkeys'
        uid = Column(String(64), primary_key=True)
        credential = Column(Text, nullable=False)
        public = Column(Text, nullable=False)
        counter = Column(BigInteger, nullable=False)
        name = Column(String(80), nullable=False)


    class MailLogin(Base):
        __tablename__ = prefix + 'webmail_login'
        account = Column(String(64), primary_key=True)
        mode = Column(String(10), nullable=False, default='app')
        automatic = Column(Integer, nullable=False, default=0)
        secret = Column(Text, nullable=False, default='')


    class MailAccess(Base):
        __tablename__ = prefix + 'webmail_access'
        account = Column(String(64), primary_key=True)
        app_id = Column(String(32), nullable=False)
        secret = Column(Text, nullable=False)


    class MailProfile(Base):
        __tablename__ = prefix + 'webmail_profiles'
        account = Column(String(64), primary_key=True)
        preferences = Column(Text, nullable=False, default='')
        identities = Column(Text().with_variant(MEDIUMTEXT(), 'mysql'), nullable=False, default='')


    class Event(Base):
        __tablename__ = prefix + 'events'
        id = Column(Integer, primary_key=True)
        time = Column(String(35), nullable=False)
        ip = Column(String(45), nullable=False)
        action = Column(String(80), nullable=False)
        target = Column(String(320), nullable=False)

    return SimpleNamespace(Base=Base,
                           Setting=Setting,
                           Rule=Rule,
                           Template=Template,
                           TemplateDomain=TemplateDomain,
                           Login=Login,
                           Passkey=Passkey,
                           MailLogin=MailLogin,
                           MailAccess=MailAccess,
                           MailProfile=MailProfile,
                           Event=Event)


def models():
    return site_models(current_site.get())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def value(db, name):
    item = db.get(models().Setting, name)
    return item.value if item else ''


def save(db, name, data):
    db.merge(models().Setting(name=name, value=data))


def console_value(db, name):
    item = db.get(ConsoleSetting, name)
    return item.value if item else ''


def console_save(db, name, data):
    db.merge(ConsoleSetting(name=name, value=data))


def encrypt(text):
    return cipher.encrypt(text.encode()).decode()


def decrypt(text):
    return cipher.decrypt(text.encode()).decode() if text else ''


TEMPLATE_MIGRATIONS = ('named_templates', 'shared_templates')


def archived_default(db):
    site = db.get(Site, 'default')
    return site is not None and site.server is None


def migrate_templates():
    m = models()
    with Session.begin() as db:
        if current_site.get() == 'default' and archived_default(db):
            return
        if not value(db, 'named_templates'):
            existing = select(m.Template.id).where(m.Template.domain == m.Rule.domain).exists()
            for old in db.scalars(select(m.Rule).where(~existing)):
                db.add(m.Template(id=secrets.token_hex(16), domain=old.domain, name='原默认模板',
                                  script=old.script, is_default=1, position=0))
            save(db, 'named_templates', '1')
        if not value(db, 'shared_templates'):
            t, d = m.Template, m.TemplateDomain
            missing = (select(t.id, t.domain)
                       .outerjoin(d, (d.template_id == t.id) & (d.domain == t.domain))
                       .where(t.domain != '', d.template_id.is_(None)))
            db.execute(d.__table__.insert().from_select(['template_id', 'domain'], missing))
            save(db, 'shared_templates', '1')


def site_list(db):
    rows = db.scalars(select(Site).where(Site.server.is_not(None)).order_by(Site.id != 'default', Site.label))
    return [dict(id=row.id, label=row.label) for row in rows]


def prepare_site():
    models().Base.metadata.create_all(engine)
    migrate_templates()


def log(db, ip, action, target=''):
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
    event = models().Event
    days = os.getenv('PEM_AUDIT_DAYS') or console_value(db, 'auditDays')
    if days and days.isdecimal() and len(days) <= 4 and 1 <= int(days) <= 3650:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat(timespec='seconds')
        oldest = db.execute(select(event.id, event.time).order_by(event.id).limit(1)).first()
        if oldest and oldest.time < cutoff:
            ids = db.scalars(select(event.id).where(event.time < cutoff).order_by(event.id).limit(500)).all()
            db.execute(delete(event).where(event.id.in_(ids)))
    db.add(event(time=stamp, ip=ip, action=action, target=target[:320]))


def storage_snapshot(db):
    rows = dict(db.execute(select(ConsoleSetting.name, ConsoleSetting.value).where(
        ConsoleSetting.name.in_((*storage_overrides, 'cacheEpoch', REDIS_CONNECTION)))).all())
    settings = dict(redisEnabled=bool(REDIS_URL), cacheEnabled=False, readCacheSeconds=60)
    for name, override in storage_overrides.items():
        if override is not None:
            settings[name] = override
        elif name in rows:
            settings[name] = int(rows[name]) if name == 'readCacheSeconds' else rows[name] == 'on'
    if storage_overrides['redisEnabled'] is not None:
        source = 'config' if 'PEM_REDIS_ENABLED' in file_keys else 'env'
    else:
        source = 'web' if 'redisEnabled' in rows else 'default'
    settings['cacheEnabled'] = settings['redisEnabled'] and settings['cacheEnabled']
    return settings, source, rows.get('cacheEpoch', ''), rows.get(REDIS_CONNECTION, '')


def storage_settings(db):
    return storage_snapshot(db)[:3]


def module_settings(db):
    rows = dict(db.execute(select(ConsoleSetting.name, ConsoleSetting.value).where(
        ConsoleSetting.name.in_((*MODULES, 'mail_epoch', 'reauthMinutes', 'webmailIdle', 'cacheDays')))).all())
    settings = dict(reauthMinutes=int(rows.get('reauthMinutes', 5)), webmailIdle=int(rows.get('webmailIdle', 30)),
                    cacheDays=int(rows.get('cacheDays', 32)))
    for name, key in MODULES.items():
        active = module_overrides[name]
        if active is not None:
            source = 'config' if key in file_keys else 'env'
        elif name in rows:
            active, source = rows[name] == 'on', 'web'
        else:
            active, source = name == 'webmail' or collector_default, 'default'
        settings[name + 'Enabled'] = active
        settings[name + 'Source'] = source
    return settings, rows.get('mail_epoch', '')


LOGIN_MODES = ('passwordFirst', 'passkeyFirst', 'passwordOnly', 'passkeyOnly')


def login_mode(db):
    if PASSKEY_ONLY is not None:
        return 'passkeyOnly' if PASSKEY_ONLY else 'passwordFirst'
    if console_value(db, 'only') == 'on':
        return 'passkeyOnly'
    return console_value(db, 'loginMode') or 'passwordFirst'


def save_login_mode(db, mode):
    if mode not in LOGIN_MODES:
        raise ValueError('login mode')
    console_save(db, 'only', 'on' if mode == 'passkeyOnly' else 'off')
    console_save(db, 'loginMode', mode)


def passkey_only(db):
    return login_mode(db) == 'passkeyOnly'


def sync_scope(db):
    return digest('\n'.join((current_site.get(), value(db, 'server'), value(db, 'admin'))))


def unlink_site(db, row, ip):
    scope = sync_scope(db)
    db.execute(delete(Snapshot).where(Snapshot.scope == scope))
    db.execute(delete(SyncRun).where(SyncRun.scope == scope))
    pair = db.get(CollectorPair, row.id)
    import collector_hub
    collector_hub.forget(row.id)
    if pair:
        db.delete(pair)
    m = models()
    for table in (m.Login, m.Passkey, m.MailAccess, m.MailLogin, m.MailProfile):
        db.execute(delete(table))
    db.execute(delete(m.Setting).where(m.Setting.name.not_in(TEMPLATE_MIGRATIONS)))
    log(db, ip, '解除邮局绑定', row.server)
    row.label = row.server = None


def issue_setup(db):
    if console_value(db, 'admin'):
        raise SystemExit('PEM 管理员已设置')
    token = secrets.token_urlsafe(24)
    console_save(db, 'setup', digest(token))
    console_save(db, 'expires', str(int(time.time()) + 900))
    return token


def write_secret(path, text):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=DATA, prefix=path.name + '.', delete=False) as f:
            temp = Path(f.name)
            f.write(cipher.encrypt(text.encode()))
            f.flush()
            os.fsync(f.fileno())
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


@contextmanager
def service_lock(*, exclusive=False):
    with (DATA / 'service.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit('无法获取 PEM 服务锁，请先停服并确认其他离线操作已结束。') from None
        yield


if pending_file.exists() or active_file.exists():
    if backend == 'sqlite':
        raise SystemExit('SQLite 配置与切换标记冲突，请停服核对 PEM_DATA/mysql.pending 或 mysql.active。')
    engine = database_transfer.startup()
    Session.configure(bind=engine)

if not database_transfer.offline:
    from sqlalchemy import inspect
    import system_logs
    system_logs.use_database(DATA, engine)
    Control.metadata.create_all(engine)
    with engine.begin() as connection:
        for table in (ConsoleLogin.__tablename__, ConsolePasskey.__tablename__):
            if 'owner' not in {col['name'] for col in inspect(connection).get_columns(table)}:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN owner VARCHAR(64) NOT NULL DEFAULT ''")
    prepare_site()
    with Session.begin() as db:
        if not db.get(Site, 'default') and value(db, 'admin'):
            db.add(Site(id='default', label='Poste.io 01', server=value(db, 'server')))
        registered = site_list(db)
    for entry in registered:
        if entry['id'] != 'default':
            with using_site(entry['id']):
                prepare_site()


def reset_admin_password(db):
    from getpass import getpass
    from werkzeug.security import generate_password_hash

    if not console_value(db, 'admin'):
        raise SystemExit('请先设置 PEM 管理员')
    password = getpass('PEM 管理员新密码：')
    if not 8 <= len(password) <= 256 or not password.strip():
        raise SystemExit('密码长度须为 8–256 个字符，且不能全为空白')
    if password != getpass('再次输入新密码：'):
        raise SystemExit('两次输入的密码不一致')
    console_save(db, 'password', generate_password_hash(password))
    db.execute(delete(ConsoleLogin).where(ConsoleLogin.owner == ''))
    log(db, 'CLI', '重置 PEM 管理员密码')


def cli():
    import argparse
    import ipaddress
    from release import VERSION
    parser = argparse.ArgumentParser(description=f'PosteEmailManager {VERSION}')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('setup-token', help='生成有效期 15 分钟的初始化口令')
    commands.add_parser('blocked', help='列出自动封禁的地址')
    commands.add_parser('unblock').add_argument('ip')
    policy = commands.add_parser('passkey-only')
    policy.add_argument('mode', choices=['on', 'off'])
    policy.add_argument('--site', help=argparse.SUPPRESS)
    commands.add_parser('status', help='显示 PEM 后端和有效开关')
    commands.add_parser('sites', help='列出绑定的邮局 ID、名称和地址')
    commands.add_parser('reset-admin-password', help='重置初始 PEM 管理员密码并吊销该账户的全部会话')
    unlink = commands.add_parser('unlink', help='停服后解除指定邮局绑定')
    unlink.add_argument('--site', required=True, metavar='ID')
    unlink.add_argument('--confirm', required=True, metavar='URL')
    migrate = commands.add_parser('database-migrate', help='停服后从 SQLite 迁移到 MySQL')
    migrate.add_argument('--check', action='store_true', help='仅检查目标库')
    args = parser.parse_args()
    if args.action == 'database-migrate':
        from database_transfer import transfer
        with service_lock(exclusive=not args.check):
            return transfer(check_only=args.check)
    if args.action == 'unlink':
        with service_lock(exclusive=True), Session.begin() as db:
            row = db.get(Site, args.site)
            if not row or not row.server or row.id != args.site or row.server != args.confirm:
                raise SystemExit('邮局 ID 或确认地址不匹配，请用 sites 核对')
            with using_site(row.id):
                unlink_site(db, row, 'CLI')
        print('已解除邮局绑定')
        return
    with Session.begin() as db:
        if args.action == 'status':
            print('数据库:', engine.dialect.name)
            storage, source, _ = storage_settings(db)
            print('Redis:', 'on' if storage['redisEnabled'] else 'off', source)
            print('Redis 读缓存:', 'on' if storage['cacheEnabled'] else 'off')
            print('管理后台读缓存秒数:', storage['readCacheSeconds'])
            settings, _ = module_settings(db)
            for name in MODULES:
                print(name, 'on' if settings[name + 'Enabled'] else 'off', settings[name + 'Source'])
            print('仅通行密钥登录:', 'on' if passkey_only(db) else 'off')
            print('PEM 管理员:', '已设置' if console_value(db, 'admin') else '未设置')
            print('站点数:', len(site_list(db)))
        elif args.action == 'sites':
            for row in db.scalars(select(Site).where(Site.server.is_not(None)).order_by(Site.label)):
                print(row.id, row.label, row.server, sep='\t')
        elif args.action == 'reset-admin-password':
            reset_admin_password(db)
        elif args.action == 'setup-token':
            print(issue_setup(db))
        elif args.action == 'blocked':
            for ip in db.scalars(select(Attempt.ip).where(Attempt.failures >= 2)):
                print(ip)
        elif args.action == 'unblock':
            ip = str(ipaddress.ip_address(args.ip))
            db.execute(delete(Attempt).where(Attempt.ip == ip))
            log(db, 'CLI', '解除自动封禁', ip)
        elif args.action == 'passkey-only':
            if args.site is not None:
                parser.error('passkey-only 已改为 PEM 全局设置，请移除 --site 参数')
            if args.mode == 'on' and not db.scalar(select(ConsolePasskey.uid).where(ConsolePasskey.owner == '').limit(1)):
                raise SystemExit('请先在网页中注册 PEM 通行密钥')
            save_login_mode(db, 'passkeyOnly' if args.mode == 'on' else 'passwordFirst')
            db.execute(delete(ConsoleLogin))
            if PASSKEY_ONLY is not None:
                print('PEM_PASSKEY_ONLY 覆盖数据库设置，当前生效:', 'on' if PASSKEY_ONLY else 'off')
            log(db, 'CLI', '仅通行密钥登录', args.mode)
