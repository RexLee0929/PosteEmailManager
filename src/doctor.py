import base64
import ipaddress
import json
import re
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import copy_context
from functools import lru_cache
from http.client import HTTPConnection, HTTPException
from threading import BoundedSemaphore, Lock, Timer
from xml.etree import ElementTree as ET

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key
from flask import g

from language import tr
from site_context import site_env
from poste import Problem, address, domain


GROUPS = (
    ('收信与投递', 'Incoming mail and delivery'),
    ('发信认证与策略', 'Sender authentication and policies'),
    ('服务发现', 'Service discovery'),
    ('自动配置端点', 'Autoconfiguration endpoints'),
    ('端口与证书', 'Ports and certificates'),
    ('账号实测', 'Account test'),
)
PORTS = {25: 'SMTP', 143: 'IMAP', 465: 'SMTPS', 587: 'Submission', 993: 'IMAPS', 995: 'POP3S'}
SERVICES = {'imaps': 993, 'imap': 143, 'submission': 587, 'submissions': 465, 'autodiscover': 443}
OUTLOOK = 'http://schemas.microsoft.com/exchange/autodiscover/outlook/'
DISCOVERY = 'http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006'
MOBILE = 'http://schemas.microsoft.com/exchange/autodiscover/mobilesync/'
SLOTS = BoundedSemaphore(2)
FAKE_IP = ipaddress.ip_network('198.18.0.0/15')
DOH = (('cloudflare-dns.com', '1.1.1.1'), ('dns.google', '8.8.8.8'))


def authorized_setting(name):
    from store import Session, value
    expected = site_env('PEM_DOCTOR_SERVER').strip().rstrip('/')
    if expected:
        with Session() as db:
            if expected == value(db, 'server'):
                return site_env(name)
    return ''


def host_map():
    result = {}
    raw = authorized_setting('PEM_DOCTOR_HOSTS').strip()
    if not raw:
        return result
    try:
        pairs = (json.loads(raw).items() if raw.startswith('{') else
                 (re.split('[:=]', item) for item in re.split(r'[,;\s]+', raw)))
        for key, value in pairs:
            name, host = domain(key.strip()), domain(value.strip())
            if '.' not in host or host.rsplit('.', 1)[1].isdigit():
                raise ValueError()
            result[name] = host
    except (ValueError, AttributeError, Problem):
        raise Problem(tr('请检查服务器 PEM_DOCTOR_HOSTS 域名与主机映射',
                         'Check the domain-to-host mappings in PEM_DOCTOR_HOSTS on the server'), 503) from None
    return result


def authorized_extras():
    names = set()
    for item in re.split(r'[,;\s]+', authorized_setting('PEM_DOCTOR_DOMAINS')):
        if item:
            names.add(domain(item))
    return names


def register(app, client=None):
    attempts = {}
    lock = Lock()

    def bound_domains():
        if client:
            import sync_service
            from flask import request
            rows = sync_service.domains() if request.method == 'GET' else client().domains()
        else:
            rows = app.view_functions['domains']()['domains']
        return {domain(row['name']) for row in rows if not row.get('disabled')}

    @app.get('/api/doctor')
    def doctor_domains():
        allowed = authorized_extras()
        warning = ''
        try:
            allowed.update(bound_domains())
        except Problem:
            if not allowed:
                raise
            warning = tr('暂时无法读取邮局域名，仅显示服务器额外授权的域名。',
                         'Mail domains are temporarily unavailable. Only additional domains authorized on the server are listed.')
        return dict(domains=sorted(allowed), warning=warning,
                    hosts={k: v for k, v in host_map().items() if k in allowed})

    @app.post('/api/doctor')
    def doctor_scan():
        data = g.body
        if set(data) - {'domain', 'selector', 'email', 'password', 'target'} or any(not isinstance(v, str) for v in data.values()):
            raise Problem(tr('诊断参数无效', 'Invalid diagnostic parameters'))
        name = domain(data.get('domain', '').strip())
        if '.' not in name or name.rsplit('.', 1)[1].isdigit() or len(name) > 235:
            raise Problem(tr('请使用完整邮件域名', 'Enter a fully qualified mail domain'))
        selector = data.get('selector', '').strip().lower()
        if selector and (len(selector) + len(name) > 240 or not re.fullmatch('[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?', selector)):
            raise Problem(tr('请填写 DKIM 选择器，例如 s20240419303', 'Enter a DKIM selector, such as s20240419303'))
        email = data.get('email', '').strip()
        password = data.pop('password', '')
        if bool(password) != bool(email):
            raise Problem(tr('实测时请同时填写邮箱和密码', 'Enter both the email address and password for the account test'))
        if email:
            email = address(email)
            if email.split('@')[1] != name or len(password) > 512 or not password.isprintable():
                raise Problem(tr('请使用所选域名的邮箱，密码最长 512 个可打印字符',
                                 'Use an email address on the selected domain and a password of up to 512 printable characters'))
        if not SLOTS.acquire(blocking=False):
            raise Problem(tr('诊断任务繁忙，请稍后重试', 'Diagnostics are busy. Try again later'), 503)
        try:
            if name not in authorized_extras() and name not in bound_domains():
                raise Problem(tr('该域名未授权诊断', 'Diagnostics are not authorized for this domain'), 403)
            with lock:
                now = time.monotonic()
                for key in list(attempts):
                    if attempts[key][-1] <= now - 60:
                        del attempts[key]
                recent = [t for t in attempts.get(g.ip, []) if t > now - 60]
                if len(recent) >= 4:
                    raise Problem(tr('每分钟最多诊断 4 次，请稍后再试', 'Limit of 4 checks per minute reached. Try again later'), 429)
                attempts[g.ip] = recent + [now]
            return diagnose(name, selector, email, password, data.get('target', ''))
        finally:
            SLOTS.release()


def public_ip(value):
    ip = ipaddress.ip_address(value)
    if not ip.is_global or ip.is_multicast or ip.is_reserved or '%' in value:
        return False
    if ip.version == 6:
        return (ip in ipaddress.ip_network('2000::/3') and not ip.is_site_local and
                ip.sixtofour is None and ip.teredo is None)
    return True


@lru_cache(maxsize=1)
def trusted_tls():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name = False
    return context


def doh(host, kind, provider, ip):
    import dns.message
    import dns.rcode

    query = dns.message.make_query(host + '.', kind, id=0)
    with Connection(provider, [ip], trusted_tls()).open(443) as channel:
        conn = HTTPConnection(provider, 443)
        conn.sock = channel.sock
        conn.auto_open = False
        try:
            conn.request('POST', '/dns-query', query.to_wire(), {'Content-Type': 'application/dns-message',
                         'Accept': 'application/dns-message', 'Connection': 'close'})
            with conn.getresponse() as response:
                if response.status != 200 or response.headers.get_content_type() != 'application/dns-message':
                    raise CheckError(tr('DoH 响应无效', 'Invalid DoH response'))
                message = dns.message.from_wire(response.read(65536))
        finally:
            conn.close()
    if not query.is_response(message) or message.rcode() not in (dns.rcode.NOERROR, dns.rcode.NXDOMAIN):
        raise CheckError(tr('DoH 响应未匹配查询', 'DoH response did not match the query'))
    return message.resolve_chaining().answer or []


def resolve(host, kind, fallback=None):
    import dns.exception
    import dns.resolver

    try:
        answer = dns.resolver.resolve(host + '.', kind, lifetime=2.5, search=False)
        if kind != 'A' or not any(ipaddress.ip_address(rr.address) in FAKE_IP for rr in answer):
            return dns_values(answer, kind)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError, ValueError):
        pass
    for provider, ip in DOH:
        try:
            values = dns_values(doh(host, kind, provider, ip), kind)
            if kind == 'A' and any(ipaddress.ip_address(v) in FAKE_IP for v in values):
                continue
            if fallback is not None:
                fallback.append((host, kind, provider))
            return values
        except (CheckError, dns.exception.DNSException, HTTPException, OSError, ValueError):
            continue
    if fallback is not None:
        fallback.append((host, kind, tr('失败', 'Failed')))
    return None


def dns_values(answer, kind):
    values = []
    for rr in answer:
        if kind == 'TXT':
            value = b''.join(rr.strings).decode('utf-8', 'replace')
        elif kind == 'MX':
            value = (rr.preference, str(rr.exchange).lower().rstrip('.'))
        elif kind == 'SRV':
            value = (rr.priority, rr.weight, rr.port, str(rr.target).lower().rstrip('.'))
        else:
            value = rr.to_text().rstrip('.')
        values.append(value)
    return sorted(values)


class CheckError(Exception):
    pass


def reason(error):
    if isinstance(error, CheckError):
        return str(error)
    if isinstance(error, ssl.SSLCertVerificationError):
        return {
            62: tr('证书 SAN 未覆盖主机名', 'Certificate SAN does not cover the hostname'),
            10: tr('证书已过期', 'Certificate has expired'),
            9: tr('证书尚未生效', 'Certificate is not yet valid'),
        }.get(error.verify_code, tr('证书链验证失败', 'Certificate chain verification failed'))
    if isinstance(error, ssl.SSLError):
        return tr('TLS 握手失败', 'TLS handshake failed')
    if isinstance(error, TimeoutError):
        return tr('连接或响应超时', 'Connection or response timed out')
    if isinstance(error, ConnectionRefusedError):
        return tr('连接被拒绝', 'Connection refused')
    if isinstance(error, OSError):
        return tr('网络不可达或连接中断', 'Network unreachable or connection interrupted')
    return tr('响应格式不正确', 'Invalid response format')


class Connection:
    def __init__(self, host, addresses, context):
        self.host = host
        self.addresses = addresses
        self.context = context
        self.sock = None
        self.reader = None
        self.expired = False

    def stop(self):
        self.expired = True
        if self.sock:
            with suppress(OSError, ValueError):
                self.sock.shutdown(socket.SHUT_RDWR)

    def close(self):
        if self.reader:
            self.reader.close()
            self.reader = None
        if self.sock:
            self.sock.close()

    @contextmanager
    def open(self, port):
        if not self.addresses:
            raise CheckError(tr('缺少可用的公网 A / AAAA 记录', 'No usable public A or AAAA records'))
        if not all(public_ip(ip) for ip in self.addresses):
            raise CheckError(tr('解析包含非公网或保留地址，已阻止连接', 'Connection blocked: DNS returned a non-public or reserved address'))
        timer = Timer(6, self.stop)
        timer.start()
        try:
            for ip in self.addresses[:2]:
                family = socket.AF_INET6 if ':' in ip else socket.AF_INET
                self.sock = socket.socket(family, socket.SOCK_STREAM)
                self.sock.settimeout(2.5)
                try:
                    self.sock.connect((ip, port))
                    break
                except OSError as error:
                    self.sock.close()
                    failure = error
            else:
                raise failure
            if port in (443, 465, 993, 995):
                self.secure()
            yield self
        finally:
            timer.cancel()
            self.close()

    def secure(self):
        if self.reader:
            self.reader.close()
            self.reader = None
        self.sock = self.context.wrap_socket(self.sock, server_hostname=self.host, do_handshake_on_connect=False)
        if self.expired:
            raise TimeoutError()
        self.sock.do_handshake()

    def write(self, text):
        if self.expired:
            raise TimeoutError()
        self.sock.sendall((text + '\r\n').encode('utf-8'))

    def line(self):
        if self.expired:
            raise TimeoutError()
        if not self.reader:
            self.reader = self.sock.makefile('rb')
        line = self.reader.readline(8193)
        if not line.endswith(b'\r\n') or len(line) > 8192:
            raise CheckError(tr('邮件服务响应异常', 'Invalid response from the mail server'))
        return line[:-2].decode('ascii', 'replace').upper()

    def smtp(self, command, expected):
        if command:
            self.write(command)
        replies = []
        for _ in range(40):
            line = self.line()
            if line[:3] != expected or line[3:4] not in ('', ' ', '-'):
                raise CheckError(tr('SMTP 拒绝请求，请核对认证方式和账号状态',
                                    'SMTP request rejected. Check the authentication method and account status'))
            replies.append(line[4:])
            if line[3:4] != '-':
                return replies
        raise CheckError(tr('SMTP 响应过长', 'SMTP response too long'))

    def imap(self, tag, command):
        self.write(tag + ' ' + command)
        for _ in range(80):
            line = self.line()
            if line.startswith(tag + ' '):
                if not line.startswith(tag + ' OK '):
                    raise CheckError(tr('IMAP 拒绝请求，请核对认证方式、账号及收件箱权限',
                                        'IMAP request rejected. Check the authentication method, account and inbox permissions'))
                return
        raise CheckError(tr('IMAP 响应过长', 'IMAP response too long'))

    def handshake(self, port, email='', password=''):
        if email:
            self.sock.settimeout(5)
        if port in (25, 465, 587):
            self.smtp('', '220')
            caps = self.smtp('EHLO [127.0.0.1]', '250')
            if port != 465:
                if 'STARTTLS' not in caps:
                    raise CheckError(tr('SMTP 可连接，未提供 STARTTLS', 'SMTP is reachable but does not offer STARTTLS'))
                self.smtp('STARTTLS', '220')
                self.secure()
                caps = self.smtp('EHLO [127.0.0.1]', '250')
            if email:
                auth = {method for line in caps if line.startswith('AUTH ') for method in line.split()[1:]}
                if 'PLAIN' in auth:
                    self.smtp('AUTH PLAIN ' + encode('\0' + email + '\0' + password), '235')
                elif 'LOGIN' in auth:
                    self.smtp('AUTH LOGIN', '334')
                    self.smtp(encode(email), '334')
                    self.smtp(encode(password), '235')
                else:
                    raise CheckError(tr('服务器未提供 PLAIN 或 LOGIN 认证', 'Server offers neither PLAIN nor LOGIN authentication'))
            self.write('QUIT')
        elif port in (143, 993):
            if not self.line().startswith('* OK '):
                raise CheckError(tr('未收到 IMAP 欢迎响应', 'No IMAP greeting received'))
            if port == 143:
                self.imap('T1', 'STARTTLS')
                self.secure()
            if email:
                secret = password.replace('\\', '\\\\').replace('"', '\\"')
                self.imap('T2', f'LOGIN "{email}" "{secret}"')
                self.imap('T3', 'EXAMINE INBOX')
            self.write('T4 LOGOUT')
        elif not self.line().startswith('+OK'):
            raise CheckError(tr('未收到 POP3 欢迎响应', 'No POP3 greeting received'))
        else:
            self.write('QUIT')
        return self.certificate()

    def certificate(self):
        expires = self.sock.getpeercert()['notAfter']
        date = time.strftime('%Y-%m-%d', time.gmtime(ssl.cert_time_to_seconds(expires)))
        return self.sock.version() + tr(f' · SAN 匹配 · 有效至 {date}', f' · SAN matches · Valid until {date}')

    def fetch(self, path, payload):
        conn = HTTPConnection(self.host, 443)
        conn.auto_open = False
        conn.sock = self.sock
        try:
            conn.request('POST' if payload else 'GET', path, payload, {'Content-Type': 'text/xml; charset=utf-8', 'Connection': 'close'})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise CheckError(f'HTTP {response.status}' + (tr(' · 已阻止重定向', ' · Redirect blocked') if 300 <= response.status < 400 else ''))
                data = response.read(131073)
                if len(data) > 131072:
                    raise CheckError(tr('配置文件超过 128 KB', 'Configuration file exceeds 128 KB'))
                return data.decode('utf-8-sig')
        finally:
            conn.close()


def encode(text):
    return base64.b64encode(text.encode('utf-8')).decode('ascii')


def tags(record):
    result = {}
    for part in record.split(';'):
        if not part.strip():
            continue
        key, sep, value = part.partition('=')
        key = key.lower().strip()
        if not sep or key in result:
            return {}
        result[key] = value.strip()
    return result


def dkim_key(record):
    fields = tags(record)
    if fields.get('v', 'DKIM1') != 'DKIM1' or not fields.get('p'):
        raise ValueError()
    data = base64.b64decode(''.join(fields['p'].split()), validate=True)
    kind = fields.get('k', 'rsa').lower()
    if kind == 'ed25519' and len(data) == 32:
        return 'ok', tr('Ed25519 · 256 位', 'Ed25519 · 256 bits')
    if kind == 'rsa':
        key = load_der_public_key(data)
        if isinstance(key, RSAPublicKey):
            bits = key.key_size
            return ('ok' if bits >= 2048 else 'warning' if bits >= 1024 else 'critical'), tr(f'RSA · {bits} 位，建议至少 2048 位', f'RSA · {bits} bits; at least 2048 bits recommended')
    raise ValueError()


def validate_sts(data, mx):
    settings = {}
    hosts = []
    for line in data.splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(':')
        value = value.strip().lower()
        if not sep or key in settings:
            raise CheckError(tr('策略文件字段重复或格式错误', 'Duplicate or malformed fields in the policy file'))
        if key == 'mx':
            hosts.append(value)
        else:
            settings[key] = value
    mode = settings.get('mode')
    age = settings.get('max_age', '')
    if (settings.get('version') != 'stsv1' or mode not in ('none', 'testing', 'enforce') or
            not re.fullmatch('[0-9]{1,9}', age) or int(age) > 31557600):
        raise CheckError(tr('请核对 version、mode 与 max_age', 'Check version, mode and max_age'))
    if mode == 'none':
        raise CheckError(tr('策略为 none，未启用 MTA-STS', 'Policy mode is none. MTA-STS is disabled'))
    if not hosts or not mx or any(not any(host == pattern or (pattern.startswith('*.') and host.endswith(pattern[1:])
            and host.count('.') == pattern.count('.')) for pattern in hosts) for _, host in mx):
        raise CheckError(tr('策略未覆盖当前全部 MX 主机', 'Policy does not cover all current MX hosts'))
    return tr(f'{mode} · max_age {age} 秒 · 已覆盖 MX', f'{mode} · max_age {age} s · All MX hosts covered')


def validate_config(kind, data, name, mx):
    if kind == 'sts':
        return validate_sts(data, mx)
    if '<!ENTITY' in data.upper():
        raise CheckError(tr('拒绝含实体声明的 XML', 'XML with entity declarations rejected'))
    root = ET.fromstring(data)
    if kind == 'mozilla':
        if root.tag != 'clientConfig' or root.get('version') != '1.1':
            raise CheckError(tr('需要 clientConfig v1.1', 'clientConfig v1.1 required'))
        advertised = [(node.text or '').strip().lower() for node in root.findall('emailProvider/domain')]
        if name not in advertised:
            raise CheckError(tr(f'配置必须包含域名 {name}，实际声明：',
                                f'Configuration must include {name}. Declared domains: ') + (tr('、', ', ').join(advertised)[:240] or tr('无', 'None')))
        for provider in root.findall('emailProvider'):
            if name not in [(item.text or '').strip().lower() for item in provider.findall('domain')]:
                continue
            def supported(tag, protocol, ports):
                for entry in provider.findall(tag):
                    pair = (entry.findtext('port'), entry.findtext('socketType'))
                    host = (entry.findtext('hostname') or '').lower().replace('%emaildomain%', name)
                    if entry.get('type') == protocol and host and pair in ports and entry.findtext('username'):
                        return True
                return False
            if (supported('incomingServer', 'imap', (('993', 'SSL'), ('143', 'STARTTLS'))) and
                    supported('outgoingServer', 'smtp', (('465', 'SSL'), ('587', 'STARTTLS')))):
                return tr('已匹配域名及加密的 IMAP / SMTP 配置', 'Domain and encrypted IMAP / SMTP settings match')
        raise CheckError(tr('请核对 domain、IMAP / SMTP 主机、端口、加密与用户名',
                            'Check the domain, IMAP / SMTP hosts, ports, encryption and username'))
    if kind == 'apple':
        if root.tag == 'plist':
            for entry in root.iter('dict'):
                items = list(entry)
                values = {k.text: v for k, v in zip(items[::2], items[1::2]) if k.tag == 'key'}
                if (values.get('PayloadType') is not None and values['PayloadType'].text == 'com.apple.mail.managed'
                        and all(k in values and values[k].text for k in ('IncomingMailServerHostName', 'OutgoingMailServerHostName'))
                        and all(k in values and values[k].tag == 'true' for k in ('IncomingMailServerUseSSL', 'OutgoingMailServerUseSSL'))):
                    return tr('包含启用 TLS 的邮件账户描述文件', 'Includes a mail account profile with TLS enabled')
        raise CheckError(tr('未识别加密邮件账户的 XML 描述', 'No XML profile found for a mail account with encryption enabled'))
    ns = (MOBILE if kind == 'eas' else OUTLOOK) + 'responseschema/2006' + ('' if kind == 'eas' else 'a')
    if root.tag != '{' + DISCOVERY + '}Autodiscover':
        raise CheckError(tr('Autodiscover 根节点或响应命名空间错误', 'Invalid Autodiscover root element or response namespace'))
    response = root.find('{' + ns + '}Response')
    if response is None:
        raise CheckError(tr('Response 缺少正确命名空间：', 'Expected namespace for Response: ') + ns)
    def text(element, key):
        return (element.findtext('{' + ns + '}' + key) or '').strip()
    if kind == 'eas':
        for server in response.iter('{' + ns + '}Server'):
            if text(server, 'Type') == 'MobileSync' and text(server, 'Url').startswith('https://'):
                return tr('包含 HTTPS MobileSync 服务地址', 'Includes an HTTPS MobileSync URL')
        raise CheckError(tr('未发现 HTTPS MobileSync 服务', 'No HTTPS MobileSync service found'))
    protocols = set()
    for entry in response.iter('{' + ns + '}Protocol'):
        protocol = text(entry, 'Type').upper()
        if protocol in ('EXCH', 'EXPR') and text(entry, 'Server'):
            return tr('已识别 Exchange 配置', 'Exchange settings detected')
        if (text(entry, 'Server') and text(entry, 'Port').isdigit() and
                (text(entry, 'SSL').lower() in ('on', 'true') or text(entry, 'Encryption').upper() in ('TLS', 'STARTTLS', 'SSL'))):
            protocols.add(protocol)
    if not {'IMAP', 'SMTP'} <= protocols:
        raise CheckError(tr('响应未提供完整加密 IMAP 和 SMTP 配置', 'Response lacks complete encrypted IMAP and SMTP settings'))
    return tr('命名空间及 IMAP / SMTP 配置匹配', 'Namespace and IMAP / SMTP settings match')


def urls(name):
    auto = 'autodiscover.' + name
    yield 'mozilla', 'autoconfig.' + name, '/mail/config-v1.1.xml', None
    yield 'mozilla', name, '/.well-known/autoconfig/mail/config-v1.1.xml', None
    for kind, schema, version in [('outlook', OUTLOOK, '2006a'), ('eas', MOBILE, '2006')]:
        xml = (f'<Autodiscover xmlns="{schema}requestschema/2006"><Request><EMailAddress>postmaster@{name}</EMailAddress>'
               f'<AcceptableResponseSchema>{schema}responseschema/{version}</AcceptableResponseSchema></Request></Autodiscover>').encode()
        for host in (auto, name):
            for path in ('/autodiscover/autodiscover.xml', '/Autodiscover/Autodiscover.xml'):
                if kind == 'outlook':
                    yield kind, host, path, None
                yield kind, host, path, xml
                if kind == 'eas':
                    break
    yield 'apple', 'mail.' + name, '/email.mobileconfig', None
    yield 'apple', name, '/.well-known/apple-mail.mobileconfig', None
    yield 'sts', 'mta-sts.' + name, '/.well-known/mta-sts.txt', None


def submit(pool, task, *args):
    return pool.submit(copy_context().run, task, *args)


def diagnosis_dns(name, selectors, pool, mail, fallback):
    hosts = [name] + [prefix + '.' + name for prefix in ('mail', 'autoconfig', 'autodiscover', 'mailconf', 'mta-sts')]
    if mail not in hosts:
        hosts.append(mail)
    queries = [(h, kind) for h in hosts for kind in ('A', 'AAAA')]
    queries.extend([(name, 'MX'), (name, 'CAA'), (name, 'TXT')])
    queries.extend((p + '.' + name, 'TXT') for p in ('_dmarc', '_mta-sts', '_smtp._tls'))
    queries.extend((s + '._domainkey.' + name, 'TXT') for s in selectors)
    queries.extend(('_' + s + '._tcp.' + name, 'SRV') for s in SERVICES)
    tasks = {key: submit(pool, resolve, *key, fallback) for key in queries}
    answers = {key: task.result() for key, task in tasks.items()}
    addresses = {host: (answers[host, 'A'] or []) + (answers[host, 'AAAA'] or []) for host in hosts}
    return answers, addresses


def check_dns(name, selectors, records, addresses, pool, add, mail):
    conventional = 'mail.' + name
    if mail != conventional:
        add(0, tr('原域名邮件主机', 'Default mail host'), 'info', conventional + ' · ' + (tr('、', ', ').join(addresses[conventional]) or tr('无可用地址', 'No addresses available')))
    mx = records[name, 'MX']
    if mx is None:
        add(0, 'MX', 'warning', tr('DNS 查询失败，稍后重试', 'DNS query failed. Try again later'), 10)
    elif not mx:
        add(0, 'MX', 'critical', tr('缺少显式收信路由，确认邮件主机后添加',
                                    'No explicit incoming mail route. Confirm the mail host before adding an MX record'), 10, f'@ IN MX 10 {mail}.')
    elif any(not host for _, host in mx):
        add(0, 'MX', 'critical', tr('空 MX 明确拒收邮件',
                                    'Null MX explicitly rejects incoming mail') if mx == [(0, '')] else tr('空 MX 与其他记录冲突', 'Null MX conflicts with other records'), 10)
    else:
        add(0, 'MX', 'ok' if any(h == mail for _, h in mx) else 'warning',
            tr('、', ', ').join(f'{p} {h}' for p, h in mx) + ('' if any(h == mail for _, h in mx) else tr(f' · 端口仅验证 {mail}', f' · Ports checked only on {mail}')), 10)
    ips = addresses[mail]
    for kind in ('A', 'AAAA'):
        values = records[mail, kind]
        status = 'warning' if values is None else 'ok' if values else 'info' if ips else 'critical'
        if values and not all(map(public_ip, values)):
            status = 'critical'
        message = tr('DNS 查询失败', 'DNS query failed') if values is None else tr('、', ', ').join(values) or tr('未配置', 'Not configured')
        if status == 'critical':
            message += tr(' · 请配置真实公网地址，关闭代理转发', ' · Set a real public IP address and disable proxy forwarding')
        add(0, mail + ' · ' + kind, status, message, 8 if kind == 'A' else 3)
    reverse = {ip: submit(pool, resolve, ipaddress.ip_address(ip).reverse_pointer, 'PTR') for ip in ips[:4] if public_ip(ip)}
    for ip, task in reverse.items():
        result = task.result()
        match = any(h.lower() == mail for h in (result or []))
        message = tr('DNS 查询失败', 'DNS query failed') if result is None else tr('、', ', ').join(result) or tr('无反向记录', 'No reverse DNS record')
        add(0, 'PTR · ' + ip, 'ok' if match else 'warning', message + ('' if match else tr(' · 联系 IP 提供方核对反向解析', ' · Ask your IP provider to verify reverse DNS')), 3)

    def policy(title, prefix, version, sample, weight, missing='warning'):
        host = prefix + '.' + name if prefix else name
        values = records[host, 'TXT']
        matches = [v for v in values or [] if re.match('^v=' + version + r'(?:\s|;|$)', v.strip(), re.I)]
        if values is None:
            add(1, title, 'warning', tr('DNS 查询失败', 'DNS query failed'), weight)
        elif not matches:
            add(1, title, missing, tr('未发布，请核对后补充',
                                      'Not published. Verify the settings before adding this record'), weight, f'{prefix or "@"} IN TXT "{sample}"')
        elif len(matches) > 1:
            add(1, title, 'critical', tr('存在重复策略，请合并为一条 TXT 记录', 'Duplicate policies. Merge them into a single TXT record'), weight)
        else:
            return matches[0].strip()

    spf = policy('SPF', '', 'spf1', 'v=spf1 mx ~all', 10, 'critical')
    if spf:
        terms = spf.lower().split()[1:]
        catchall = next((v for v in terms if v.lstrip('~?+-') == 'all'), '')
        if catchall in ('all', '+all'):
            add(1, 'SPF', 'critical', tr('允许任意来源发信，请限制 all 机制', 'All senders are allowed. Restrict the SPF all mechanism'), 10)
        elif catchall in ('~all', '-all') or (not catchall and any(t.startswith('redirect=') for t in terms)):
            add(1, 'SPF', 'ok', spf, 10)
        else:
            add(1, 'SPF', 'warning', spf + tr(' · 请核对来源与最终处理策略', ' · Check authorized senders and the fallback policy'), 10)
    found = False
    for selector in selectors:
        keys = records[selector + '._domainkey.' + name, 'TXT']
        if not keys:
            continue
        found = True
        try:
            if len(keys) != 1:
                raise ValueError()
            status, detail = dkim_key(keys[0])
        except (ValueError, TypeError):
            status, detail = 'critical', tr('公钥格式、类型或记录数量异常，请重新核对 Poste.io DKIM key',
                                            'Invalid key format, key type or record count. Check the DKIM key in Poste.io')
        add(1, 'DKIM · ' + selector, status, detail, 9)
    if not found:
        detail = tr('、', ', ').join(selectors) + tr(' 未检出公钥，请从 Poste.io 核对选择器和完整公钥',
                                                      ' · No public key found. Check the selector and full public key in Poste.io')
        add(1, 'DKIM', 'warning' if len(selectors) > 1 else 'critical', detail, 9)
    dmarc = policy('DMARC', '_dmarc', 'DMARC1', 'v=DMARC1; p=none', 7, 'critical')
    if dmarc:
        mode = tags(dmarc).get('p', '').lower()
        status = 'ok' if mode in ('reject', 'quarantine') else 'warning' if mode == 'none' else 'critical'
        add(1, 'DMARC', status, dmarc + (tr(' · 当前仅监控，确认对齐后再收紧',
                                            ' · Monitoring only. Verify alignment before tightening the policy') if mode == 'none' else ''), 7)
    sts = policy('MTA-STS', '_mta-sts', 'STSv1', 'v=STSv1; id=' + time.strftime('%Y%m%d01'), 2)
    if sts:
        add(1, 'MTA-STS', 'ok' if re.fullmatch('[a-zA-Z0-9]{1,32}', tags(sts).get('id', '')) else 'critical', sts, 2)
    rpt = policy('TLS-RPT', '_smtp._tls', 'TLSRPTv1', 'v=TLSRPTv1; rua=mailto:postmaster@' + name, 2)
    if rpt:
        add(1, 'TLS-RPT', 'ok' if tags(rpt).get('rua', '').startswith(('mailto:', 'https://')) else 'warning', rpt, 2)
    caa = records[name, 'CAA']
    add(1, 'CAA', 'info', tr('DNS 查询失败', 'DNS query failed') if caa is None else tr('、', ', ').join(caa) or tr('未限制签发机构，可按实际 CA 配置', 'No issuer restrictions. Consider specifying your certificate authority'))
    for key in ('autoconfig', 'autodiscover', 'mailconf', 'mta-sts'):
        host = key + '.' + name
        values = addresses[host]
        if any(records[host, kind] is None for kind in ('A', 'AAAA')) and not values:
            add(2, key, 'warning', tr('DNS 查询失败', 'DNS query failed'))
        elif key == 'mailconf':
            conflict = values and set(values) != set(addresses['autoconfig.' + name])
            add(2, key, 'warning' if conflict else 'info', tr('与 autoconfig 指向不同，请排查旧配置',
                                                              'Addresses differ from autoconfig. Check for outdated settings') if conflict else tr('未发现地址冲突', 'No address conflicts found'))
        elif values:
            add(2, key, 'ok' if all(map(public_ip, values)) else 'critical', tr('、', ', ').join(values), 2)
        else:
            add(2, key, 'warning', tr('缺少地址，部署对应 HTTPS 服务与证书后再添加',
                                      'Missing address. Deploy the HTTPS service and certificate before adding this record'), 2, f'{key} IN CNAME {mail}.')
    srv = {}
    for key, port in SERVICES.items():
        label = '_' + key + '._tcp'
        rows = records[label + '.' + name, 'SRV']
        target = 'autodiscover.' + name if key == 'autodiscover' else mail
        srv[key] = bool(rows) and all(host and p == port for _, _, p, host in rows)
        if rows is None:
            add(2, label, 'warning', tr('DNS 查询失败', 'DNS query failed'))
        elif rows:
            detail = tr('、', ', ').join(f'{a} {b} {p} {h or "."}' for a, b, p, h in rows)
            add(2, label, 'ok' if srv[key] else 'warning', detail + ('' if srv[key] else tr(f' · 请核对目标与标准端口 {port}', f' · Check the target and standard port {port}')))
        else:
            optional = key in ('imap', 'submissions')
            add(2, label, 'info' if optional else 'warning', tr('未发布', 'Not published'), 1, '' if optional else f'{label} IN SRV 0 1 {port} {target}.')
    return srv


def diagnose(name, selector, email, password, target=''):
    conventional_host = 'mail.' + name
    mapped = host_map().get(name, conventional_host)
    if target and target not in (conventional_host, mapped):
        raise Problem(tr('收发主机未授权或已变更，请刷新页面', 'Mail host has changed or is unauthorized. Refresh the page'), 403)
    if email and mapped != conventional_host and not target:
        raise Problem(tr('请确认本次认证目标主机', 'Confirm the host for this authentication attempt'))
    mail = target or mapped
    context = trusted_tls()
    fallback = []
    groups = [dict(title=tr(*title), rows=[]) for title in GROUPS]
    zone = []
    scores = []

    def add(group, title, status, detail, weight=1, record=''):
        groups[group]['rows'].append(dict(title=title, status=status, detail=detail[:640], record=record))
        if status != 'info' and weight:
            scores.append((weight, weight * {'ok': 1, 'warning': 0.5, 'critical': 0}[status]))
        if record:
            zone.append(record)

    def endpoint(kind, host, path, payload):
        certificate = ''
        try:
            with Connection(host, addresses[host], context).open(443) as conn:
                certificate = conn.certificate()
                data = conn.fetch(path, payload)
            return True, validate_config(kind, data, name, records[name, 'MX']), certificate
        except (CheckError, OSError, HTTPException, ValueError, ET.ParseError) as error:
            return False, reason(error), certificate

    def service(port, user='', secret=''):
        try:
            with Connection(mail, addresses[mail], context).open(port) as conn:
                return True, conn.handshake(port, user, secret)
        except (CheckError, OSError, ValueError) as error:
            return False, reason(error)

    selectors = [selector] if selector else ['default', 'mail', 'dkim', 'selector1']
    with ThreadPoolExecutor(max_workers=12, thread_name_prefix='doctor') as pool:
        records, addresses = diagnosis_dns(name, selectors, pool, mail, fallback)
        mx = records[name, 'MX'] or []
        if mail != conventional_host and (not any(h == mail for _, h in mx) or any(not h for _, h in mx)):
            raise Problem(tr('实时 MX 未匹配授权主机，已停止连接。请核对解析或改选原域名邮件主机。',
                             'Connection stopped because the current MX records do not match the authorized host. Check DNS or select the default mail host.'), 409)
        if fallback:
            providers = tr('、', ', ').join(sorted({provider for _, _, provider in fallback}))
            add(0, tr('DNS 备选解析', 'DNS fallback'), 'info', tr(f'系统解析异常或返回代理虚拟地址，{len(fallback)} 项改用 DoH：{providers}',
                                                                      f'System DNS failed or returned a virtual proxy address. DoH fallback attempts: {len(fallback)} · {providers}'))
        ports = {p: submit(pool, service, p) for p in PORTS}
        urls_checked = [(item, submit(pool, endpoint, *item)) for item in urls(name)]
        srv = check_dns(name, selectors, records, addresses, pool, add, mail)
        usable = {}
        for port, task in ports.items():
            ok, detail = task.result()
            usable[port] = ok
            core = port in (25, 993)
            add(4, f'{PORTS[port]} · {port}', 'ok' if ok else 'critical' if core else 'warning', detail, 7 if core else 2)
        if email:
            smtp_port = 465 if usable[465] else 587
            tests = {p: submit(pool, service, p, email, password) for p in (993, smtp_port) if usable[p]}
            for port, title in [(993, tr('IMAP 登录并只读打开收件箱',
                                         'IMAP login and read-only inbox access')), (smtp_port, tr('SMTP 认证', 'SMTP authentication'))]:
                if port in tests:
                    ok, detail = tests[port].result()
                    add(5, f'{title} · {port}', 'ok' if ok else 'critical', detail, 6)
                else:
                    add(5, title, 'critical', tr('缺少通过 TLS 验证的服务，已跳过认证',
                                                 'Authentication skipped: no service passed TLS verification'), 6)
        else:
            add(5, tr('登录验证', 'Login check'), 'info', tr('未提供实测账号，已跳过', 'Skipped: no test account provided'))
        kinds = {'mozilla': 'Mozilla autoconfig', 'outlook': 'Outlook Autodiscover', 'eas': 'Exchange ActiveSync',
                 'apple': 'Apple mobileconfig', 'sts': tr('MTA-STS 策略', 'MTA-STS policy')}
        valid = set()
        routes = []
        certificates = {}
        for (kind, host, path, payload), task in urls_checked:
            ok, detail, certificate = task.result()
            if certificate or host not in certificates:
                certificates[host] = (bool(certificate), certificate or detail)
            if ok:
                valid.add(kind)
            routes.append(dict(kind=kinds[kind], url=host + path, method='POST' if payload else 'GET', ok=ok, detail=detail))
        for host, (ok, detail) in certificates.items():
            add(4, host + ' · 443', 'ok' if ok else 'warning', detail, 2)
        for key, title in kinds.items():
            matches = [r for r in routes if r['kind'] == title and r['ok']]
            if matches:
                add(3, title, 'ok', matches[0]['detail'], 3)
            else:
                add(3, title, 'info' if key in ('eas', 'apple') else 'warning', tr('检查路径均未通过，详见路径明细', 'All paths failed. See the HTTPS request details'), 3)

    paired = (srv['imap'] or srv['imaps']) and (srv['submission'] or srv['submissions'])
    conventional = mail == conventional_host and (usable[993] or usable[143]) and (usable[465] or usable[587])
    standard = tr('惯例配置', 'Standard settings')
    methods = {'Autodiscover': 'outlook' in valid, 'autoconfig': 'mozilla' in valid, 'SRV': paired,
               'mobileconfig': 'apple' in valid, 'Autodiscover SRV': srv['autodiscover'], standard: conventional}
    clients = []
    for title, paths in [('Thunderbird', ['autoconfig']), ('BlueMail / Spark', ['Autodiscover', 'autoconfig', 'SRV']),
                         ('Apple Mail / iOS', ['SRV', 'mobileconfig']), ('Outlook', ['Autodiscover', 'Autodiscover SRV']),
                         ('K-9 Mail / FairEmail', ['SRV']), (tr('其他客户端', 'Other clients'), [standard])]:
        clients.append(dict(title=title, paths=paths, via=next((path for path in paths if methods[path]), '')))
    score = round(100 * sum(points for _, points in scores) / sum(weight for weight, _ in scores))
    return dict(domain=name, target=mail, score=score, groups=groups, routes=routes, clients=clients,
                zone=('\n'.join(['$ORIGIN ' + name + '.', *zone]) if zone else ''))
