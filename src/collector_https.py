import base64
import hashlib
import logging
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID

from poste import Problem


PREFIX = '/pem-collector'
_seen = OrderedDict()
_guard = threading.Lock()


def check_host(host):
    from poste import domain
    try:
        if '.' in host and not re.fullmatch('[0-9.]+', host) and domain(host) == host:
            return host
    except Problem:
        pass
    raise ValueError('Expected a DNS name without scheme or port')


def _message(host, path, stamp, nonce, body):
    return '\n'.join(('PEM-Collector-1', 'POST', host, PREFIX + path, stamp, nonce, hashlib.sha256(body).hexdigest())).encode('ascii')


class Signer:
    def __init__(self, cert, key):
        public = x509.load_pem_x509_certificate(Path(cert).read_bytes())
        self.key = serialization.load_pem_private_key(Path(key).read_bytes(), password=None)
        if (not isinstance(self.key, ec.EllipticCurvePrivateKey) or not isinstance(self.key.curve, ec.SECP256R1)
                or public.public_key() != self.key.public_key()):
            raise ValueError('Collector identity mismatch')
        self.cert = base64.b64encode(public.public_bytes(serialization.Encoding.DER)).decode('ascii')

    def headers(self, host, path, body):
        stamp, nonce = str(int(time.time())), secrets.token_hex(16)
        signature = self.key.sign(_message(host, path, stamp, nonce, body), ec.ECDSA(hashes.SHA256()))
        return {'X-PEM-Certificate': self.cert, 'X-PEM-Time': stamp, 'X-PEM-Nonce': nonce,
                'X-PEM-Signature': base64.b64encode(signature).decode('ascii')}


def verify(host, path, headers, body):
    stamp, nonce = headers.get('X-PEM-Time', ''), headers.get('X-PEM-Nonce', '')
    if (not re.fullmatch('[0-9]{10}', stamp) or abs(time.time() - int(stamp)) > 90
            or not re.fullmatch('[0-9a-f]{32}', nonce)):
        raise ValueError()
    raw, sig = headers.get('X-PEM-Certificate', ''), headers.get('X-PEM-Signature', '')
    if not raw or len(raw) > 4096 or not sig or len(sig) > 256:
        raise ValueError()
    cert = x509.load_der_x509_certificate(base64.b64decode(raw, validate=True))
    now = datetime.now(timezone.utc)
    if (not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc
            or ExtendedKeyUsageOID.CLIENT_AUTH not in cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value):
        raise ValueError()
    key = cert.public_key()
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError()
    key.verify(base64.b64decode(sig, validate=True), _message(host, path, stamp, nonce, body), ec.ECDSA(hashes.SHA256()))
    return cert.fingerprint(hashes.SHA256()).hex(), nonce


def application(host):
    import collector_hub as hub
    from flask import Flask, request
    app = Flask(__name__, static_folder=None)
    app.config['MAX_CONTENT_LENGTH'] = max(hub._limits.values())

    @app.post(PREFIX + '/v1/<action>')
    def receive(action):
        path = '/v1/' + action
        if path not in hub._limits or request.headers.get('Host', '').lower() != host or request.query_string:
            return {}, 404
        if 'Cookie' in request.headers or 'Authorization' in request.headers:
            return {}, 403
        if request.mimetype != 'application/json' or not 0 < (request.content_length or 0) <= hub._limits[path]:
            return {}, 413
        try:
            fp, nonce = verify(host, path, request.headers, request.get_data())
            data = request.get_json()
            site = data.get('site') if isinstance(data, dict) else None
            if not isinstance(site, str) or not re.fullmatch('default|[a-f0-9]{16}', site) or hub.paired(site) != fp:
                return {}, 403
            with _guard:
                now = time.monotonic()
                while _seen and next(iter(_seen.values())) < now:
                    _seen.popitem(last=False)
                if (fp, nonce) in _seen:
                    return {}, 409
                if len(_seen) >= 32768:
                    return {}, 429
                _seen[fp, nonce] = now + 185
            return hub.receive(path, data, fp)
        except (TypeError, ValueError, OverflowError, RecursionError, InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound, x509.DuplicateExtension):
            return {}, 403
        except Problem as exc:
            logging.warning('Collector HTTPS operation=%s status=%s', path, exc.code)
            return {}, exc.code

    @app.after_request
    def secure(response):
        if request.endpoint == 'receive':
            from system_logs import collector_received
            collector_received('collector_https', '/v1/' + request.view_args['action'], response.status_code)
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    return app


@contextmanager
def listener():
    import collector_hub as hub
    from store import module_overrides
    host = os.getenv('PEM_COLLECTOR_HTTPS_HOST', '').strip().lower()
    if not host or module_overrides['collector'] is False:
        yield
        return
    from waitress import create_server
    try:
        check_host(host)
    except ValueError:
        raise SystemExit('PEM_COLLECTOR_HTTPS_HOST 请填写 PEM 管理后台域名或独立域名，不含协议和端口') from None
    bind = os.getenv('PEM_COLLECTOR_HTTPS_BIND', '127.0.0.1')
    if bind not in ('127.0.0.1', '0.0.0.0'):
        raise SystemExit('请检查 PEM_COLLECTOR_HTTPS_BIND')
    try:
        port = int(os.getenv('PEM_COLLECTOR_HTTPS_PORT', '8791'))
        if (not 1 <= port <= 65535 or port == int(os.getenv('PEM_PORT', '8787'))
                or (os.getenv('PEM_COLLECTOR_BIND') and port == int(os.getenv('PEM_COLLECTOR_PORT', '8790')))):
            raise ValueError()
    except ValueError:
        raise SystemExit('PEM_COLLECTOR_HTTPS_PORT 需为 1–65535 的独立端口') from None
    from system_logs import record
    try:
        server = create_server(application(host), host=bind, port=port, threads=4, channel_timeout=20,
                               connection_limit=48, max_request_header_size=16384, max_request_body_size=4194305)
    except OSError:
        record('collector', 'collector_https', 'listener_error')
        raise
    thread = threading.Thread(target=server.run, name='collector-https', daemon=True)
    thread.start()
    hub.https_running = True
    record('collector', 'collector_https', 'listener_started')
    logging.info('Collector HTTPS domain=%s upstream=%s:%s signed requests enabled', host, bind, port)
    try:
        yield
    finally:
        hub.https_running = False
        server.close()
        thread.join(timeout=3)
