import imaplib
import os
import re
import smtplib
from http.client import HTTPConnection, HTTPResponse, HTTPSConnection
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from language import tr
from poste import Problem
from site_context import current_site
from store import Session, Site, value


def system_address():
    return os.getenv('PEM_SYSTEM_PROXY') or getproxies().get('https', '')


def proxy_endpoint(raw):
    try:
        obj = urlsplit(raw)
        if (obj.scheme == 'http' and obj.hostname and obj.port and obj.path in ('', '/') and
                not obj.query and not obj.fragment and re.fullmatch(r'[A-Za-z0-9.\-:\[\]]+', obj.netloc)):
            return obj.hostname, obj.port
    except ValueError:
        pass
    raise Problem(tr('请使用 HTTP CONNECT 代理地址，例如 http://proxy.example.com:3128，地址中不能带凭据。',
                     'Use an HTTP CONNECT proxy such as http://proxy.example.com:3128 without embedded credentials.'))


def options(db):
    return dict(proxyMode=value(db, 'proxyMode') or 'off', proxyAddress=value(db, 'proxyAddress'),
                systemAvailable=bool(system_address()), gatewayEnabled=bool(value(db, 'gatewayOrigin')) and
                value(db, 'gatewayOrigin') == value(db, 'server'))


def resolve(mode, address, host):
    if mode == 'off':
        return None
    if mode == 'system':
        address = system_address()
        if not address:
            raise Problem(tr('请在 PEM 服务环境设置 HTTPS_PROXY 或 PEM_SYSTEM_PROXY。',
                             'Set HTTPS_PROXY or PEM_SYSTEM_PROXY in the PEM service environment.'))
        if proxy_bypass(host):
            return None
    return proxy_endpoint(address)


def configured(server, host):
    with Session() as db:
        site = db.get(Site, current_site.get())
        if not site or site.server != server:
            return None
        return resolve(value(db, 'proxyMode') or 'off', value(db, 'proxyAddress'), host)


def https(host, port, context, proxy):
    if not proxy:
        return HTTPSConnection(host, port, context=context, timeout=5)
    conn = HTTPSConnection(*proxy, context=context, timeout=5)
    conn.set_tunnel(host, port or 443)
    return conn


class _TunnelResponse(HTTPResponse):
    def __init__(self, sock, *args, **kwargs):
        super().__init__(sock, *args, **kwargs)
        # The same packet may contain both CONNECT headers and the IMAP/SMTP greeting.
        self.fp.close()
        self.fp = sock.makefile('rb', buffering=0)


def tunnel(proxy, host, port, timeout, source_address=None):
    conn = HTTPConnection(*proxy, timeout=timeout, source_address=source_address)
    conn.response_class = _TunnelResponse
    try:
        conn.set_tunnel(host, port)
        conn.connect()
        sock, conn.sock = conn.sock, None
        return sock
    finally:
        conn.close()


class ProxyIMAP(imaplib.IMAP4):
    def __init__(self, proxy, host, port, context, timeout):
        self.proxy = proxy
        self.context = context
        super().__init__(host, port, timeout)

    def _create_socket(self, timeout):
        sock = tunnel(self.proxy, self.host, self.port, timeout)
        if self.context:
            return self.context.wrap_socket(sock, server_hostname=self.host)
        return sock


class ProxySMTP(smtplib.SMTP):
    def __init__(self, proxy, host, port, context, timeout):
        self.proxy = proxy
        self.context = context
        super().__init__(host, port, timeout=timeout)

    def _get_socket(self, host, port, timeout):
        sock = tunnel(self.proxy, host, port, timeout, self.source_address)
        if self.context:
            return self.context.wrap_socket(sock, server_hostname=host)
        return sock
