import json
import os
import re
import ssl

from sqlalchemy import MetaData, create_engine, func, inspect, select, tuple_
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool

starting = offline = False


class InvalidTargetCharset(SystemExit):
    pass


def web_connection():
    import store
    return json.loads(store.cipher.decrypt(store.mysql_config_file.read_bytes()))


def web_url(config):
    return URL.create('mysql+pymysql', username=config['account'], password=config['password'], host=config['host'],
                      port=config['port'], database=config['db'],
                      query=dict(charset='utf8mb4', pem_tls=config['tls']))


def target_url():
    import store
    if not store.MYSQL_URL:
        try:
            return web_url(web_connection())
        except Exception:
            raise SystemExit('请检查 PEM_DATA/mysql.connection 和 master.key，或在服务器配置 PEM_MYSQL_URL。') from None
    try:
        url = make_url(store.MYSQL_URL)
    except Exception:
        raise SystemExit('请检查 PEM_MYSQL_URL 格式。') from None
    if url.drivername != 'mysql+pymysql':
        raise SystemExit('PEM_MYSQL_URL 必须使用 mysql+pymysql。')
    name = os.getenv('MYSQL_DATABASE') or url.database
    if not name or len(name) > 64 or not name.replace('_', 'a').replace('-', 'a').isalnum():
        raise SystemExit('请指定有效的目标库名（1–64 个字母、数字、连字符或下划线）。')
    if name.lower() in {'mysql', 'sys', 'performance_schema', 'information_schema'}:
        raise SystemExit('禁止使用 MySQL 系统库。')
    allowed = {'charset', 'ssl_ca', 'ssl_cert', 'ssl_key', 'ssl_check_hostname', 'connect_timeout'}
    if set(url.query) - allowed:
        raise SystemExit('目标 URL 仅支持 utf8mb4、TLS 证书及连接超时参数。')
    if url.query.get('charset', 'utf8mb4') != 'utf8mb4':
        raise InvalidTargetCharset('目标 URL 必须使用 utf8mb4。')
    return url.set(database=name).update_query_dict({'charset': 'utf8mb4'})


def target_engine(url, **kwargs):
    mode = url.query.get('pem_tls')
    connect_args = kwargs.pop('connect_args', {})
    if mode:
        url = url.difference_update_query(['pem_tls'])
        connect_args['password'] = url.password.encode('utf-8')
        if mode == 'tls':
            connect_args['ssl'] = ssl.create_default_context()
        elif mode == 'lan':
            connect_args['ssl_disabled'] = True
        else:
            raise ValueError('Invalid MySQL TLS mode')
    return create_engine(url, hide_parameters=True, connect_args=connect_args, **kwargs)


def _identity(source, url):
    import store
    handle = source.scalar(select(store.ConsoleSetting.value).where(store.ConsoleSetting.name == 'handle'))
    if not handle:
        raise SystemExit('未找到已初始化的管理后台，请核对源库。')
    return store.digest(repr((handle, url.host, url.port or 3306, url.database)))


def _connection_identity(url):
    import store
    return store.digest(url.render_as_string(hide_password=False))


def schedule(url):
    import store
    with store.engine.connect() as source:
        identity = _identity(source, url)
    store.write_secret(store.pending_file, identity + '\n' + _connection_identity(url))


def startup():
    import store
    pending = store.pending_file.exists()
    if pending and (not starting or store.active_file.exists() or store.backend or store.engine.dialect.name != 'sqlite'):
        raise SystemExit('有待执行的数据库切换，请使用原 SQLite 配置启动 app.py，或停服移走 PEM_DATA/mysql.pending。')
    try:
        url = store.url if not pending and store.mysql_direct and not store.MYSQL_URL else target_url()
        if pending:
            with store.service_lock(exclusive=True):
                transfer(pending=True, url=url)
                store.pending_file.replace(store.active_file)
        engine = target_engine(url, pool_pre_ping=True, connect_args=dict(connect_timeout=5))
        with engine.connect() as target:
            if store.cipher.decrypt(store.active_file.read_bytes()).decode().split('\n', 1)[0] != _identity(target, url):
                raise SystemExit('MySQL 库与已迁移的管理后台不匹配，请恢复原配置。')
        return engine
    except Exception:
        raise SystemExit('无法启用已安排的 MySQL，请检查原 PEM_DATA、master.key、目标连接和迁移状态。') from None


def _schema(source):
    import store
    inspector = inspect(source)
    names = set(inspector.get_table_names())
    sites = {'default', *source.scalars(select(store.Site.id))}
    sites.update(match[1] for name in names if (match := re.match('p_([0-9a-f]{16})_', name)))
    schema = MetaData()
    for metadata in [store.Control.metadata, *(store.site_models(site).Base.metadata for site in sites)]:
        for table in metadata.tables.values():
            new = table.to_metadata(schema)
            new.dialect_options['mysql'].update(engine='InnoDB', charset='utf8mb4')
    if names != set(schema.tables):
        raise SystemExit('SQLite 表不完整或含未知表，请核对源库和程序版本。')
    for table in schema.tables.values():
        if {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
            raise SystemExit('SQLite 字段与当前版本不符，请先检查源库结构。')
    return schema


def _copy(source, target, table):
    query = select(table)
    if table.name == 'settings' or table.name.endswith('_settings'):
        query = query.where(table.c.name.not_in(('setup', 'expires')))
    count = 0
    if table.name != 'logins' and not table.name.endswith('_logins'):
        keys = list(table.primary_key)
        for rows in source.execute(query).partitions(250):
            target.execute(table.insert(), [dict(row._mapping) for row in rows])
            ids = [tuple(row._mapping[key] for key in keys) for row in rows]
            actual = target.execute(select(table).where(tuple_(*keys).in_(ids)))
            if set(actual) != set(rows):
                raise SystemExit('目标字段校验失败，请检查 MySQL 字段长度、字符集及数值范围。')
            count += len(rows)
    if target.scalar(select(func.count()).select_from(table)) != count:
        raise SystemExit('目标行数校验失败，请检查目标是否有其他写入。')
    return count


def transfer(check_only=False, pending=False, url=None):
    import store
    if store.engine.dialect.name != 'sqlite':
        raise SystemExit('请保持 PEM_DATABASE 指向原 SQLite，仅用 PEM_MYSQL_URL 指定新 MySQL。')
    if not check_only and not os.path.isfile(store.engine.url.database or ''):
        raise SystemExit('未找到 SQLite 源文件，请核对 PEM_DATABASE 和 PEM_DATA。')
    print('实迁移前请停服、停止所有写入并备份 SQLite 和 PEM_DATA；切换后须沿用同一 PEM_DATA 和 master.key。')
    if not check_only:
        print('请独占目标库。MySQL 建表会自动提交，失败后请核查目标库，重试须使用新空库。')
    stage = '解析 MySQL 配置，请核对连接地址及参数'
    try:
        url = url if url is not None else target_url()
        if pending:
            identity, _, connection = store.cipher.decrypt(store.pending_file.read_bytes()).decode().partition('\n')
            if connection != _connection_identity(url) and (connection or not store.MYSQL_URL):
                raise SystemExit('目标连接参数与确认时不符，请停服核对 mysql.pending 和配置。')
        stage = '连接 MySQL，请检查驱动、地址、凭据和目标库权限'
        engine = target_engine(url, poolclass=NullPool, connect_args=dict(connect_timeout=5))
        with engine.connect() as target:
            if target.exec_driver_sql('SELECT DATABASE()').scalar_one() != url.database:
                raise SystemExit('实际连接的 MySQL 库与指定库不一致。')
            if not check_only:
                stage = '锁定目标库，请检查权限或其他迁移进程'
                if target.exec_driver_sql("SELECT GET_LOCK(CONCAT('pem:', MD5(DATABASE())), 0)").scalar_one() != 1:
                    raise SystemExit('目标库正被其他迁移占用或无法取得迁移锁。')
            stage = '检查目标库，请检查 MySQL 权限'
            if target.exec_driver_sql('SHOW FULL TABLES').first() is not None:
                raise SystemExit('目标 MySQL 库已有表或视图，请使用新空库。')
            if check_only:
                print('MySQL 目标库连接成功，未发现表或视图。')
                return
            stage = '锁定并检查 SQLite，请确认已停服并使用正确的源库'
            with store.engine.connect() as source:
                source.exec_driver_sql('BEGIN IMMEDIATE')
                if pending and identity != _identity(source, url):
                    raise SystemExit('源库或目标与确认时不符，请停服核对 mysql.pending 和配置。')
                if source.exec_driver_sql('PRAGMA quick_check(1)').scalar() != 'ok':
                    raise SystemExit('SQLite 完整性检查失败。')
                schema = _schema(source)
                if source.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
                    raise SystemExit('SQLite 存在失效外键，请检查模板与域名绑定。')
                stage = '创建目标表，请检查建表权限、索引及 InnoDB 支持'
                schema.create_all(target, checkfirst=False)
                target.commit()
                with target.begin():
                    tables = target.exec_driver_sql('SELECT TABLE_NAME, ENGINE FROM information_schema.TABLES '
                                                    'WHERE TABLE_SCHEMA = DATABASE()')
                    if dict(tables.all()) != dict.fromkeys(schema.tables, 'InnoDB'):
                        raise SystemExit('目标表或存储引擎校验失败，请使用独占的 InnoDB 空库。')
                    stage = '写入及校验数据，请检查外键、排序规则、字段长度及写入权限'
                    count = sum(_copy(source, target, table) for table in schema.sorted_tables)
                    stage = '提交目标事务，请核对目标数据和连接状态'
    except Exception:
        raise SystemExit(f'迁移工具失败：{stage}。') from None
    print(f'迁移完成，已校验 {len(schema.tables)} 张表、{count} 行。原 SQLite 已保留。')
