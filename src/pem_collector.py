import argparse
import hashlib
import json
import logging
import os
import re
import ssl
import sys
import time
import tomllib
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

import activity
import collector
from release import COLLECTOR_VERSION as VERSION


FOLDERS = ('log/auth', 'log/delivery', 'queue/smtp', 'queue/submission', 'quarantine')
MAX_BATCH = 1024 * 1024
MAX_RESPONSE = 64 * 1024
MAX_LINE = 8192


def settings(path, fingerprint=False):
    values = {}
    if path:
        with open(path, 'rb') as stream:
            values = tomllib.load(stream)

    def get(name, default=''):
        return os.environ.get(name, values.get(name, default))

    cert = get('PEM_COLLECTOR_CERT', '/etc/pem-collector/client.pem')
    if fingerprint:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        if not Path(cert).is_absolute():
            raise ValueError()
        return x509.load_pem_x509_certificate(Path(cert).read_bytes()).fingerprint(hashes.SHA256()).hex()

    url = get('PEM_COLLECTOR_URL')
    origin = urlsplit(url)
    if (not re.fullmatch(r'https://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?/?', url)
            or not origin.hostname or origin.port == 0):
        raise ValueError()
    site = get('PEM_COLLECTOR_SITE', 'default')
    interval = str(get('PEM_COLLECTOR_INTERVAL', 10))
    preview = str(get('PEM_COLLECTOR_PREVIEW', False)).lower()
    if (not re.fullmatch('default|[a-f0-9]{16}', site) or preview not in ('true', 'false', '1', '0')
            or not re.fullmatch('[0-9]{1,5}', interval) or not 1 <= int(interval) <= 86400):
        raise ValueError()
    root = Path(get('PEM_POSTE_DATA', '/data'))
    ca = get('PEM_COLLECTOR_CA', '/etc/pem-collector/ca.pem')
    key = get('PEM_COLLECTOR_KEY', '/etc/pem-collector/client.key')
    mode = get('PEM_COLLECTOR_TRANSPORT', 'mtls')
    if mode == 'https':
        from collector_https import check_host
        check_host(origin.hostname)
    elif mode != 'mtls' or not Path(ca).is_absolute():
        raise ValueError()
    if not all(Path(p).is_absolute() for p in (root, cert, key)) or '..' in root.parts:
        raise ValueError()
    os.environ['PEM_POSTE_DATA'] = str(root)
    agent = Agent(origin, site, root, ca, cert, key, int(interval), preview in ('true', '1'))
    agent.mode = mode
    agent.details = str(get('PEM_COLLECTOR_DETAILS', True)).lower() in ('true', '1') and agent.interval <= 10
    agent.locked = [key for key in ('interval', 'preview', 'details') if get('PEM_COLLECTOR_' + key.upper(), None) is not None]
    agent.defaults = dict(interval=agent.interval, preview=agent.preview, details=agent.details)
    agent.https_ca = get('PEM_COLLECTOR_HTTPS_CA') or None
    return agent


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def describe(stream, kind, day):
    info = os.fstat(stream.fileno())
    if info.st_nlink != 1:
        raise OSError()
    first = hashlib.sha256()
    remaining = info.st_size
    while remaining:
        chunk = stream.readline(min(65536, remaining))
        if not chunk:
            raise OSError()
        first.update(chunk)
        remaining -= len(chunk)
        if chunk.endswith(b'\n'):
            break
    schema = 'delivery-v2:' if kind == 'delivery' else ''
    identity = hashlib.sha256(f'{schema}{info.st_dev}:{info.st_ino}:{first.hexdigest()}'.encode()).hexdigest()
    return dict(kind=kind, day=day, identity=identity, size=info.st_size)


def log_file(root, kind, day):
    folder, suffix = activity.SOURCES[kind]
    return activity._open(root, 'log', folder, day + suffix)


def inventory(root, preview=False):
    folders, files = {}, []
    for folder in FOLDERS:
        if not preview and not folder.startswith('log/'):
            folders[folder] = False
            continue
        try:
            with activity._open(root, *folder.split('/'), directory=True) as fd, os.scandir(fd) as entries:
                next(entries, None)
                folders[folder] = True
        except OSError:
            folders[folder] = False
    today = datetime.now(timezone.utc).date()
    for age in range(32):
        day = (today - timedelta(days=age)).isoformat()
        for kind, (folder, _) in activity.SOURCES.items():
            if folders['log/' + folder]:
                try:
                    with log_file(root, kind, day) as stream:
                        files.append(describe(stream, kind, day))
                except FileNotFoundError:
                    continue
                except OSError:
                    folders['log/' + folder] = False
    return folders, files


def batches(root, site, file, start):
    kind, day, size = file['kind'], file['day'], file['size']
    if type(start) is not int or not 0 <= start <= size:
        raise ValueError()
    if start == size:
        return
    with log_file(root, kind, day) as stream:
        current = describe(stream, kind, day)
        if current['identity'] != file['identity'] or current['size'] < size:
            raise OSError()
        stream.seek(max(0, start - 1))
        if start and stream.read(1) != b'\n':
            raise ValueError()
        payload = dict(site=site, kind=kind, day=day, identity=file['identity'])
        rows, skipped, end, used = [], 0, start, 512
        while stream.tell() < size:
            line = stream.readline(min(MAX_LINE + 1, size - stream.tell()))
            if not line:
                raise OSError()
            chunk = line
            while not chunk.endswith(b'\n') and stream.tell() < size:
                chunk = stream.readline(min(65536, size - stream.tell()))
                if not chunk:
                    raise OSError()
            if not chunk.endswith(b'\n'):
                break
            row = None
            if len(line) <= MAX_LINE:
                try:
                    row = activity._parse(kind, line)
                    if row and ('%' in row['ip'] or not re.fullmatch(
                            day + r'T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z', row['time'])):
                        row = None
                except (ValueError, OverflowError):
                    pass
            cost = len(encode(row)) + 1 if row else 0
            if len(rows) + skipped == 500 or used + cost > MAX_BATCH:
                yield dict(payload, start=start, end=end, rows=rows, skipped=skipped)
                rows, skipped, start, used = [], 0, end, 512
            if row:
                rows.append(row)
                used += cost
            else:
                skipped += 1
            end = stream.tell()
        if end > start:
            yield dict(payload, start=start, end=end, rows=rows, skipped=skipped)


def execute(op, args):
    if not isinstance(args, dict):
        raise ValueError()
    if op == 'logDetail':
        return collector.local(op, args)
    day = args.get('day', '')
    if day != '':
        if not re.fullmatch('[0-9]{8}', day):
            raise ValueError()
        date.fromisoformat(day)
    if op == 'quarantine':
        if args.keys() - {'day', 'page', 'size', 'query', 'offset'}:
            raise ValueError()
        for name, low, high in [('page', 1, 100000), ('offset', 0, 10000000)]:
            value = args.get(name, low)
            if name == 'offset' and value is None:
                continue
            if type(value) is not int or not low <= value <= high:
                raise ValueError()
        collector.page_size(args.get('size', 50))
        query = args.get('query', '')
        if not isinstance(query, str) or len(query) > 200 or not query.isprintable():
            raise ValueError()
    elif op == 'preview':
        kind, name = args.get('kind'), args.get('file')
        if (args.keys() - {'kind', 'day', 'file'} or kind not in ('quarantine', 'smtp', 'submission')
                or (kind == 'quarantine') != bool(day)
                or not re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}', name)
                or name.lower().endswith(('.meta', '.'))
                or re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?', name)):
            raise ValueError()
    else:
        raise ValueError()
    return collector.local(op, args)


class Agent:
    def __init__(self, origin, site, root, ca, cert, key, interval, preview):
        self.origin, self.site, self.root = origin, site, root
        self.ca, self.cert, self.key = ca, cert, key
        self.interval, self.preview = interval, preview
        self.enabled = False
        self.context = None

    def post(self, path, data):
        body = encode(data)
        if len(body) > (MAX_BATCH if path == '/v1/logs' else collector.LIMIT):
            raise ValueError()
        conn = HTTPSConnection(self.origin.hostname, self.origin.port, timeout=15, context=self.context)
        try:
            headers = {'Content-Type': 'application/json'}
            if self.mode == 'https':
                from collector_https import PREFIX
                headers.update(self.signer.headers(self.origin.hostname, path, body))
                path = PREFIX + path
            conn.request('POST', path, body, headers)
            with conn.getresponse() as response:
                if not 200 <= response.status < 300:
                    import logging
                    logging.warning('Collector HTTP status=%d path=%s', response.status, path)
                if response.status == 403:
                    raise PermissionError('Check collector certificate fingerprint and site')
                if not 200 <= response.status < 300 or (response.length or 0) > MAX_RESPONSE:
                    raise ValueError()
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE or response.length:
                    raise ValueError()
                result = json.loads(raw.decode())
                if not isinstance(result, dict) or (not path.endswith('/v1/poll') and result.get('ok') is not True):
                    raise ValueError()
                return result
        finally:
            conn.close()

    def reply(self, job):
        token = job['id']
        if not isinstance(token, str) or not re.fullmatch('[A-Za-z0-9_-]{1,128}', token):
            raise ValueError()
        data = dict(site=self.site, id=token)
        if not (self.details if job.get('op') == 'logDetail' else self.preview):
            data['error'] = 'Access disabled'
        else:
            try:
                if job.keys() != {'id', 'op', 'args'}:
                    raise ValueError()
                result = execute(job['op'], job['args'])
                if not isinstance(result, dict) or len(encode(dict(data, result=result))) > collector.LIMIT:
                    raise ValueError()
                data['result'] = result
            except Exception:
                data['error'] = 'Invalid request or unavailable mail'
        self.post('/v1/reply', data)

    def poll(self, folders, files):
        interval = min(10, self.interval) if self.preview else self.interval
        result = self.post('/v1/poll', dict(site=self.site, folders=folders, files=files, preview=self.preview,
                                            interval=interval, version=VERSION, details=self.details, locked=self.locked))
        if type(result.get('enabled')) is not bool:
            raise ValueError()
        self.enabled = result['enabled']
        if self.enabled and result.get('job') is not None:
            self.reply(result['job'])
        return result

    def cycle(self):
        if self.mode == 'https':
            from collector_https import Signer
            self.signer = Signer(self.cert, self.key)
            context = ssl.create_default_context(cafile=self.https_ca)
        else:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cafile=self.ca)
            context.load_cert_chain(self.cert, self.key, password=b'')
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.total = self.skipped = self.files = 0
        self.context = context
        probe = self.post('/v1/poll', dict(site=self.site, probe=True, folders=dict.fromkeys(FOLDERS, False),
                                           files=[], preview=self.preview, interval=self.interval))
        if type(probe.get('enabled')) is not bool:
            raise ValueError()
        self.enabled = probe['enabled']
        if not self.enabled:
            return max(60, self.interval)
        policy = probe.get('policy', self.defaults)
        if (not isinstance(policy, dict) or type(policy.get('interval')) is not int or not 1 <= policy['interval'] <= 86400
                or type(policy.get('preview')) is not bool or type(policy.get('details')) is not bool):
            raise ValueError()
        effective = {k: v if k in self.locked else policy[k] for k, v in self.defaults.items()}
        self.interval = effective['interval']
        self.preview = effective['preview'] and (self.interval <= 10 or 'preview' in self.locked)
        if self.preview:
            self.interval = min(10, self.interval)
        self.details = effective['details'] and self.interval <= 10
        folders, files = inventory(self.root, self.preview)
        self.files = len(files)
        self.unreadable = [name for name, ok in folders.items() if not ok and (self.preview or name.startswith('log/'))]
        if probe.get('job') is not None:
            self.reply(probe['job'])
        response = self.poll(folders, files)
        if not self.enabled:
            return max(60, self.interval)
        cursors = response['cursors']
        if not isinstance(cursors, dict):
            raise ValueError()
        count = 0
        for file in files:
            offset = cursors.get(file['kind'] + ':' + file['day'], 0)
            for batch in batches(self.root, self.site, file, offset):
                self.post('/v1/logs', batch)
                self.total += len(batch['rows'])
                self.skipped += batch['skipped']
                count += 1
                if count == 8:
                    return 1
        return min(10, self.interval) if self.preview else self.interval


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description='PEM Collector · outbound signed HTTPS or mTLS',
        epilog='Set PEM_COLLECTOR_URL to the PEM admin HTTPS origin (e.g. https://manager.example.com) or a dedicated origin. '
               'Set PEM_COLLECTOR_TRANSPORT=https for signed HTTPS with client.pem and client.key in /etc/pem-collector. For direct mTLS (default) set '
               'PEM_COLLECTOR_TRANSPORT=mtls, include the listener port in the URL and supply ca.pem. '
               'PEM_COLLECTOR_SITE defaults to default and PEM_POSTE_DATA to /data.')
    parser.add_argument('--config', default=os.getenv('PEM_COLLECTOR_CONFIG'), help='TOML file; environment takes precedence')
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--once', action='store_true', help='Run one synchronization cycle and report folder access')
    actions.add_argument('--fingerprint', action='store_true', help='Print SHA-256 of the public client certificate only')
    args = parser.parse_args()
    try:
        if args.fingerprint:
            print(settings(args.config, fingerprint=True))
            return 0
        agent = settings(args.config)
    except Exception:
        print('Check PEM_COLLECTOR_CERT and config.' if args.fingerprint else 'Invalid collector configuration. See --help.', file=sys.stderr)
        return 2
    import logging
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.info('PEM Collector %s site=%s host=%s transport=%s host_overrides=%s', VERSION, agent.site, agent.origin.hostname, agent.mode, ','.join(agent.locked) or '-')
    heartbeat, previous = 0, None
    delay = 2
    while True:
        try:
            wait = agent.cycle()
        except Exception as exc:
            if isinstance(exc, ssl.SSLError):
                message = 'TLS failed. Check the CA, host name, certificate and key.'
            elif isinstance(exc, PermissionError):
                message = 'Access denied. Check the site ID, certificate pairing and permissions.'
            elif isinstance(exc, OSError):
                message = 'Connection or file access failed. Check listener and read permissions.'
            else:
                message = 'Synchronization failed. Check collector status and retry.'
            logging.warning('%s %s retry=%ss', type(exc).__name__, message, delay)
            previous = None
            agent.enabled = False
            if args.once:
                return 1
            wait, delay = delay, min(delay * 2, 300)
        else:
            state = agent.enabled, agent.unreadable if agent.enabled else []
            if previous != state or agent.total or agent.skipped or time.monotonic() >= heartbeat:
                logging.info('sync enabled=%s files=%d rows=%d skipped=%d unreadable=%s', agent.enabled, agent.files, agent.total, agent.skipped, ','.join(state[1]) or '-')
                heartbeat, previous = time.monotonic() + 300, state
            if args.once:
                if not agent.enabled:
                    print('Collector disabled in PEM administration.', file=sys.stderr)
                    return 1
                if agent.unreadable:
                    print('Unreadable directories: ' + ', '.join(agent.unreadable), file=sys.stderr)
                    return 1
                print('Collector paired. Synchronization cycle complete.')
                return 0
            delay = 2
        time.sleep(wait)


if __name__ == '__main__':
    sys.exit(main())
