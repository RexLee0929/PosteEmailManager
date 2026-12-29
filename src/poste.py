import base64
import json
import os
import re
import secrets
import ssl
import string
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPException, RemoteDisconnected
from queue import Empty, LifoQueue
from urllib.parse import quote, urlencode, urlsplit

from site_context import site_env
from cryptography import x509
from cryptography.hazmat.primitives import hashes


EMPTY_SIEVE = '# No custom filters'


class Problem(Exception):
    def __init__(self, message, code=400):
        self.message = message
        self.code = code
        super().__init__(message)


class InvalidLogin(Problem):
    def __init__(self):
        super().__init__('管理员账号或密码错误', 401)


def origin(url, local=False):
    try:
        u = urlsplit(url)
        ok = u.scheme == 'https' or (local and u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1', '::1'))
        if ok and u.hostname and u.username is None and u.path in ('/', '') and not u.query and not u.fragment and re.fullmatch(r'[a-zA-Z0-9.\-:\[\]]+', u.netloc):
            if u.port != 0 and not u.netloc.endswith(':'):
                host = f'[{u.hostname}]' if ':' in u.hostname else u.hostname
                port = '' if u.port in (None, 443 if u.scheme == 'https' else 80) else f':{u.port}'
                return f'{u.scheme}://{host}{port}'
    except ValueError:
        pass
    raise Problem('请填写 HTTPS 站点地址，可带端口，请勿包含路径或账号')


def domain(text):
    name = text.lower()
    if len(name) > 253 or not all(re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in name.split('.')):
        raise Problem('域名格式不正确，请使用 ASCII 或 Punycode 域名')
    return name


def address(text):
    user, _, host = text.lower().partition('@')
    if len(text) > 254 or len(user) > 64 or not re.fullmatch(r'[a-z0-9_-]+(?:\.[a-z0-9_-]+)*', user):
        raise Problem('请检查邮箱格式和长度')
    return user + '@' + domain(host)


def generate_password():
    groups = (string.ascii_lowercase, string.ascii_uppercase, string.digits, '!@#$%&*+-=?_')
    pool = ''.join(groups)
    result = [secrets.choice(group) for group in groups] + [secrets.choice(pool) for _ in range(12)]
    secrets.SystemRandom().shuffle(result)
    return ''.join(result)


def render_script(script, email):
    user, host = email.split('@')
    for key, replacement in [('user', user), ('domain', host), ('email', email)]:
        script = script.replace('{{' + key + '}}', replacement)
    if len(script.encode()) > 60000 or not script.strip() or '\x00' in script:
        raise Problem('规则内容为空、包含无效字符或超过 60 KB')
    return script


def local_testing():
    return os.getenv('PEM_LOCAL_TEST', '').lower() in ('true', '1')


def tls_policy(server, mode, ca='', pin='', confirmed=False):
    if mode in ('public', 'system'):
        return {'mode': mode}
    if mode == 'ca':
        try:
            if not re.fullmatch(r'(?:-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\s]+-----END CERTIFICATE-----\s*)+', ca):
                raise ValueError()
            certs = x509.load_pem_x509_certificates(ca.encode('ascii'))
            if not certs or not all(c.extensions.get_extension_for_class(x509.BasicConstraints).value.ca for c in certs):
                raise ValueError()
        except (ValueError, x509.ExtensionNotFound, x509.DuplicateExtension):
            raise Problem('请上传 PEM 格式的 CA 公共证书，文件中只允许包含 CA 证书') from None
        return {'mode': mode, 'ca': ca}
    if mode == 'pin':
        fingerprint = re.sub(r'[:\s]', '', pin).lower()
        if not re.fullmatch('[a-f0-9]{64}', fingerprint):
            raise Problem('请填写 64 位十六进制 SHA-256 证书指纹')
        if fingerprint == '54ea10957d7018ade475ca084c1cadd14030d460cd6eed62f7cedcda15974e1c':
            raise Problem('检测到 Poste.io 镜像通用证书，请先签发实例独有证书')
        return {'mode': mode, 'pin': fingerprint}
    if mode == 'test':
        if not local_testing() or not confirmed:
            raise Problem('请在服务器启用本地测试并确认风险', 403)
        if urlsplit(server).hostname not in ('127.0.0.1', '::1'):
            raise Problem('跳过验证仅限同机测试，请填写 https://127.0.0.1 或 https://[::1] 和端口')
        return {'mode': mode}
    raise Problem('未知的证书验证方式')


def tls_context(policy):
    mode = policy['mode']
    try:
        if mode == 'public':
            context = ssl.create_default_context()
        elif mode == 'system':
            context = ssl.create_default_context(cafile=site_env('PEM_CA') or None)
        elif mode == 'ca':
            context = ssl.create_default_context(cadata=policy['ca'])
        else:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
    except (OSError, ValueError):
        raise Problem('无法加载 CA 证书，请检查证书格式和读取权限', 502) from None
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class Poste:
    def __init__(self, server, admin, password, monitor='', tls=None, *, proxy='configured'):
        server = origin(server)
        from outbound import configured
        self.endpoint = urlsplit(server)
        self.proxy = configured(server, self.endpoint.hostname) if proxy == 'configured' else proxy
        self.auth = (admin, password)
        self.monitor = monitor
        self.tls = tls_policy(server, **(tls or {'mode': 'system'}), confirmed=True)
        if self.proxy and self.tls['mode'] == 'test':
            raise Problem('使用代理前请启用 TLS 证书校验')
        self.context = tls_context(self.tls)
        self._idle = None

    @contextmanager
    def reuse_connections(self):
        idle = self._idle = LifoQueue()
        try:
            yield
        finally:
            self._idle = None
            while not idle.empty():
                idle.get_nowait().close()

    def connect(self):
        from outbound import https
        conn = https(self.endpoint.hostname, self.endpoint.port, self.context, self.proxy)
        try:
            conn.connect()
            cert = x509.load_der_x509_certificate(conn.sock.getpeercert(binary_form=True))
            fingerprint = cert.fingerprint(hashes.SHA256())
            if self.tls['mode'] == 'pin':
                if not secrets.compare_digest(fingerprint.hex(), self.tls['pin']):
                    raise Problem('服务器证书指纹不符，已在发送凭据前中止连接', 502)
                if not cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc:
                    raise Problem('服务器证书已过期或尚未生效', 502)
            return conn, cert, fingerprint
        except Exception:
            conn.close()
            raise

    def call(self, path, method='GET', body=None, params=None, login=False, probe=False):
        monitoring = path == 'monitoring/health'
        headers = {'Accept': 'application/json'}
        target = '/admin/api/v1/' + path
        if params:
            target += '?' + urlencode({k: v for k, v in params.items() if v is not None})
        conn = None
        try:
            idle = self._idle if method == 'GET' and not (login or probe or monitoring) else None
            if not probe:
                if monitoring:
                    headers['Authorization'] = 'Bearer ' + self.monitor
                else:
                    credentials = ':'.join(self.auth).encode('utf-8')
                    headers['Authorization'] = 'Basic ' + base64.b64encode(credentials).decode('ascii')
            if body is not None:
                headers['Content-Type'] = 'application/json'
                body = json.dumps(body).encode('utf-8')
            if idle is not None:
                try:
                    conn = idle.get_nowait()
                except Empty:
                    pass
            while True:
                reused = conn is not None
                if not reused:
                    conn, cert, fingerprint = self.connect()
                    conn.auto_open = False
                    conn.sock.settimeout(16)
                try:
                    conn.request(method, target, body=body, headers=headers)
                    response = conn.getresponse()
                    break
                except (RemoteDisconnected, ConnectionResetError, BrokenPipeError, ssl.SSLEOFError):
                    if not reused:
                        raise
                    conn.close()
                    conn = None
            with response as r:
                if probe:
                    if r.status != 401 or not r.getheader('WWW-Authenticate', '').lower().startswith('basic '):
                        raise Problem(f'HTTPS 已连接，管理 API 未返回预期的身份验证请求（HTTP {r.status}）', 502)
                    return dict(mode=self.tls['mode'], fingerprint=fingerprint.hex(':').upper(),
                                expires=cert.not_valid_after_utc.isoformat())
                if login and r.status == 401:
                    raise InvalidLogin()
                if r.status in (401, 403):
                    raise Problem('监控令牌无效' if monitoring else 'Poste.io 拒绝访问，请检查凭据与权限', 502)
                if r.status == 404 and monitoring:
                    raise Problem('请在 Poste.io 系统设置中启用远程监控，并确认版本支持此接口', 502)
                if r.status in (400, 409, 422):
                    raise Problem('Poste.io 拒绝了提交，请检查地址是否重复、密码策略或规则格式', 422)
                if not 200 <= r.status < 300:
                    raise Problem(f'Poste.io 接口返回 HTTP {r.status}', 502)
                if method != 'GET':
                    return
                raw = r.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise Problem('Poste.io 响应过大', 502)
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise ValueError()
                if idle is not None and conn.sock and not r.will_close and r.isclosed():
                    idle.put(conn)
                    conn = None
                return result
        except ssl.SSLCertVerificationError as err:
            msg = {62: '域名与证书不匹配', 64: 'IP 地址与证书不匹配', 10: '证书已过期', 9: '证书尚未生效'}
            detail = '证书链验证失败，请检查 CA 及服务器证书'
            if err.verify_code in (18, 19, 20, 21):
                if self.tls['mode'] == 'system' and site_env('PEM_CA'):
                    detail = '服务器指定的 PEM_CA 无法验证此证书。公网邮局请改选系统公信 CA。'
                elif self.tls['mode'] == 'ca':
                    detail = '上传的 CA 无法验证此证书，请核对 CA 和服务器中间证书。'
                else:
                    detail = '系统无法验证此证书。请检查服务器是否提供完整证书链，私有邮局可改用指定 CA。'
            raise Problem(msg.get(err.verify_code, detail), 502) from None
        except ssl.SSLError:
            raise Problem('TLS 握手失败，请检查是否使用了邮局 HTTPS 端口', 502) from None
        except (HTTPException, OSError, ValueError):
            raise Problem('无法确认 Poste.io 响应，请检查地址、端口和邮局状态', 502) from None
        finally:
            if conn:
                conn.close()

    def verify_admin(self):
        data = self.call('boxes/' + quote(self.auth[0], safe=''), login=True)
        if data.get('super_admin') is not True or data.get('disabled') or data.get('address', '').lower() != self.auth[0]:
            raise Problem('需要启用状态的 Poste.io 超级管理员账号', 403)

    def domains(self):
        items = []
        for page in range(1, 101):
            data = self.call('domains', params={'page': page, 'paging': 100})
            items.extend({'name': d['name'], 'disabled': bool(d.get('disabled'))} for d in data['results'])
            if page >= data['last_page']:
                return items
        raise Problem('域名列表超过 100 页', 502)
