import ipaddress
import json
import re

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

import database_transfer
import store
from language import tr
from poste import Problem


def parse(backend, data):
    try:
        fields = {'host', 'port', 'account', 'password', 'db', 'tls'}
        if not isinstance(data, dict) or data.keys() != fields:
            raise ValueError
        host = data['host'].strip().lower().removeprefix('[').removesuffix(']')
        try:
            host = str(ipaddress.ip_address(host))
            if '%' in host:
                raise ValueError
        except ValueError:
            host = host.rstrip('.')
            if not host or len(host) > 253 or not all(
                    re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in host.split('.')):
                raise ValueError from None
        port, account, password, db, tls = (data[key] for key in ('port', 'account', 'password', 'db', 'tls'))
        if (type(port) is not int or not 1 <= port <= 65535 or tls not in ('tls', 'lan') or
                any(not isinstance(text, str) or len(text) > limit or '\0' in text
                    for text, limit in ((account, 128), (password, 512))) or account != account.strip()):
            raise ValueError
        if backend == 'mysql':
            if (not account or not password or not isinstance(db, str) or not re.fullmatch('[A-Za-z0-9_-]{1,64}', db)
                    or db.lower() in ('mysql', 'sys', 'performance_schema', 'information_schema')):
                raise ValueError
        elif type(db) is not int or not 0 <= db <= 2147483647:
            raise ValueError
        return dict(host=host, port=port, account=account, password=password, db=db, tls=tls)
    except (ValueError, AttributeError, TypeError):
        raise Problem(tr('请核对主机、端口、账户、密码、数据库及 TLS 设置。',
                         'Check the host, port, credentials, database and TLS settings.')) from None


def source(key):
    return 'config' if key in store.file_keys else 'env'


def mysql_source(active):
    if store.MYSQL_URL and (not active or store.backend == 'mysql' or store.active_file.exists()):
        return source('PEM_MYSQL_URL')
    if active and store.mysql_direct:
        return source('PEM_DATABASE')
    if active or store.mysql_config_file.exists():
        return 'web'
    return source('PEM_DATABASE_TYPE') if store.backend else 'default'


def redis_config(token):
    return json.loads(store.decrypt(token))


def redis_client(token='', config=None):
    args = dict(socket_connect_timeout=2, socket_timeout=2, retry=Retry(NoBackoff(), 0), max_connections=12)
    if config is None:
        if store.REDIS_URL:
            if not store.REDIS_URL.startswith(('redis://', 'rediss://')):
                raise ValueError('PEM_REDIS_URL')
            return Redis.from_url(store.REDIS_URL, ssl_check_hostname=True, **args) if store.REDIS_URL.startswith('rediss://') else Redis.from_url(store.REDIS_URL, **args)
        config = redis_config(token)
    if config['tls'] == 'tls':
        args.update(ssl=True, ssl_cert_reqs='required', ssl_check_hostname=True)
    return Redis(host=config['host'], port=config['port'], username=config['account'] or None,
                 password=config['password'] or None, db=config['db'], **args)


def public_fields(backend, token=''):
    if backend == 'mysql':
        config = database_transfer.web_connection()
    else:
        config = redis_config(token)
    return {name: config[name] for name in ('host', 'port', 'account', 'db', 'tls')}
