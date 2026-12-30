import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sqlalchemy import select

import collector_cache
from poste import Problem
from language import tr
from site_context import using_site
from store import CollectorPair, Session, Site, log, module_overrides, module_settings, save, value


gate = threading.RLock()
_peers = {}
_running = False
https_running = False
_folders = {'log/auth', 'log/delivery', 'queue/smtp', 'queue/submission', 'quarantine'}
_limits = {'/v1/poll': 32768, '/v1/logs': 1024 * 1024, '/v1/reply': 4 * 1024 * 1024}


@dataclass
class Job:
    op: str
    args: dict
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    event: threading.Event = field(default_factory=threading.Event)
    expires: float = field(default_factory=lambda: time.monotonic() + 23)
    sent: bool = False
    background: bool = False
    result: dict | None = None
    segments: list = field(default_factory=list)


@dataclass
class Peer:
    folders: dict = field(default_factory=dict)
    jobs: dict = field(default_factory=dict)
    preview: bool = False
    version: str = ''
    details: bool = False
    locked: tuple = ('interval', 'preview', 'details')
    interval: int = 0
    seen: int = 0
    deadline: float = 0

    def cancel(self):
        for job in self.jobs.values():
            job.event.set()
        self.jobs.clear()

    def online(self):
        return listening() and time.monotonic() < self.deadline


def listening():
    return _running or https_running


def pause():
    with gate:
        for peer in _peers.values():
            peer.cancel()
        _peers.clear()


def forget(site):
    with gate:
        peer = _peers.pop(site, None)
        if peer:
            peer.cancel()
        collector_cache.purge(site)


def paired(site):
    with Session() as db:
        row = db.get(CollectorPair, site)
        return row.fingerprint if row else ''


def normalize_fingerprint(raw):
    text = re.sub(r'^\s*sha-?256\s+fingerprint\s*=\s*', '', raw, flags=re.I)
    fingerprint = re.sub(r'[:\s]', '', text).lower()
    if raw and not re.fullmatch('[a-f0-9]{64}', fingerprint):
        raise Problem('请提供客户端证书的 SHA-256 指纹')
    return fingerprint


def bind_certificate(db, site, fingerprint):
    if db.scalar(select(CollectorPair.site).where(CollectorPair.fingerprint == fingerprint)):
        raise Problem('该证书已绑定其他邮局，请为每个邮局配置独立证书。', 409)
    db.merge(CollectorPair(site=site, fingerprint=fingerprint))


def pair(site, raw, ip):
    fingerprint = normalize_fingerprint(raw)
    with gate, Session.begin() as db:
        if not module_settings(db)[0]['collectorEnabled']:
            raise Problem('采集器已关闭', 403)
        row = db.get(CollectorPair, site)
        if (row.fingerprint if row else '') == fingerprint:
            return
        if fingerprint:
            bind_certificate(db, site, fingerprint)
        else:
            db.delete(row)
        save(db, 'collector_source', '')
        forget(site)
        log(db, ip, '绑定采集端' if fingerprint else '解除采集端绑定', site)


def policy(db, site):
    with using_site(site):
        saved = value(db, 'collector_policy')
    return json.loads(saved) if saved else dict(interval=10, preview=False, details=True)


def set_policy(site, data, ip):
    interval = data.get('interval')
    if (set(data) != {'interval', 'preview', 'details'} or type(interval) is not int or not 1 <= interval <= 86400
            or type(data['preview']) is not bool or type(data['details']) is not bool):
        raise Problem(tr('请填写 1–86400 秒的整数上报间隔。', 'Enter an integer reporting interval of 1–86400 seconds.'))
    if interval > 10 and (data['preview'] or data['details']):
        raise Problem(tr('开启邮件预览或协议详情时，上报间隔最长为 10 秒。', 'Previews and protocol details require an interval of at most 10 seconds.'))
    with gate, using_site(site), Session.begin() as db:
        if not module_settings(db)[0]['collectorEnabled']:
            raise Problem('采集器已关闭', 403)
        peer = _peers.get(site)
        if peer and peer.online():
            if any(data[k] != getattr(peer, k) for k in peer.locked):
                raise Problem(tr('采集器本机配置优先，请刷新状态并核对锁定的字段。', 'Refresh status and check the fields managed by the collector host.'), 409)
            if (peer.preview and not data['preview']) or (peer.details and not data['details']):
                peer.cancel()
                peer.preview &= data['preview']
                peer.details &= data['details']
        save(db, 'collector_policy', json.dumps(data))
        log(db, ip, '更新采集器上报设置', site)


def status(site, mode):
    with gate:
        fingerprint = paired(site) if mode == 'push' else ''
        peer = _peers.get(site, Peer()) if fingerprint else Peer()
        data = dict(mode=mode, folders=peer.folders, listener=listening(), fingerprint=fingerprint,
                    version=peer.version, httpsListener=https_running, mtlsListener=_running, details=peer.details,
                    online=peer.online(), preview=peer.preview, lastSeen=peer.seen, cacheDays=collector_cache.retention(),
                    rows=0, skipped=0, lastSync=0, interval=peer.interval, locked=peer.locked)
        with Session() as db:
            data['policy'] = policy(db, site)
        if fingerprint:
            if not peer.preview:
                data['folders'] = {k: v for k, v in peer.folders.items() if k.startswith('log/')}
            try:
                data.update(collector_cache.stats(site))
            except Problem as exc:
                data['error'] = exc.message
        return data


def query(site, op, args):
    with gate:
        if not paired(site):
            raise Problem('采集端已变更，请刷新', 409)
        peer = _peers.get(site, Peer())
        if op == 'status':
            return peer.folders
        if op in ('logs', 'today', 'summary', 'daily'):
            offline = not peer.online()
            if offline and not collector_cache.stats(site)['lastSync']:
                raise Problem('采集端尚未上报日志。', 503)
            data = collector_cache.query(site, op, args)
            if offline and op == 'logs' and not data['detail']:
                data['detail'] = '采集端离线，当前显示缓存记录。'
            if offline and op in ('today', 'summary'):
                data['partial'] = True
                if op == 'summary':
                    data['traffic_partial'] = True
            return data
        if op not in ('quarantine', 'preview', 'logDetail'):
            raise Problem('未知采集请求')
        if not peer.online():
            raise Problem('采集端离线，无法获取详情。', 503)
        if op == 'logDetail':
            if not peer.details:
                raise Problem(tr('请在采集器数据源中开启协议日志详情，并将上报间隔设为 10 秒以内。', 'Enable protocol details under Collector data source and set the interval to at most 10 seconds.'), 409)
        elif not peer.preview:
            raise Problem(tr('请在采集器数据源中允许邮件预览，并核对隔离区和队列挂载。', 'Allow mail previews under Collector data source and check the quarantine and queue mounts.'), 403)
        if len(peer.jobs) >= 2 or sum(len(p.jobs) for p in _peers.values()) >= 4:
            raise Problem('采集端正在处理邮件，请稍后重试。', 429)
        job = Job(op, args)
        peer.jobs[job.id] = job
    done = job.event.wait(23)
    with gate:
        peer.jobs.pop(job.id, None)
        if not done:
            raise Problem('采集端预览超时，请稍后重试。', 504)
        if job.result is None or peer is not _peers.get(site) or not (peer.details if op == 'logDetail' else peer.preview):
            raise Problem('预览已取消或邮件不可用，请检查授权和目录权限。', 503)
        return job.result


def _poll(site, data):
    folders, preview = data.get('folders'), data.get('preview')
    interval = data.get('interval', 10)
    if (type(folders) is not dict or folders.keys() != _folders or type(preview) is not bool
            or any(type(v) is not bool for v in folders.values()) or type(interval) is not int
            or not 1 <= interval <= 86400):
        raise Problem('无效采集状态')
    locked = data.get('locked', ['interval', 'preview', 'details'])
    if type(locked) is not list or len(locked) > 3 or any(k not in ('interval', 'preview', 'details') for k in locked):
        raise Problem('无效采集状态')
    files = data.get('files')
    cursors = collector_cache.cursors(site, files) if files != [] else {}
    peer = _peers.setdefault(site, Peer())
    peer.locked = tuple(locked)
    if not peer.online() or peer.folders != folders or peer.preview != preview:
        logging.info('Collector online site=%s interval=%ss preview=%s readable=%d', site, interval, preview, sum(folders.values()))
    version = data.get('version', '')
    peer.version = version if isinstance(version, str) and re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,5}){2}', version) else ''
    details = data.get('details') is True and interval <= 10
    if (peer.preview and not preview) or (peer.details and not details):
        peer.cancel()
    peer.details = details
    peer.seen = int(time.time())
    peer.deadline = time.monotonic() + max(35, interval * 3)
    peer.preview, peer.folders, peer.interval = preview, folders, interval
    result = dict(enabled=True, cursors=cursors, job=None)
    for token, previous in list(peer.jobs.items()):
        if previous.background and time.monotonic() >= previous.expires:
            peer.jobs.pop(token)
    if details and not peer.jobs and time.monotonic() >= getattr(peer, 'next_archive', 0):
        import detail_store
        try:
            tx = detail_store.pending(site)
            if tx:
                task = Job('logDetail', dict(tx=tx), background=True)
                peer.jobs[task.id] = task
            else:
                peer.next_archive = time.monotonic() + 30
        except Problem:
            logging.warning('Protocol archive unavailable site=%s', site)
    for job in peer.jobs.values():
        if not job.sent and time.monotonic() < job.expires:
            job.sent = True
            result['job'] = dict(id=job.id, op=job.op, args=job.args)
            break
    return result


def _valid_result(job, result):
    if type(result) is not dict:
        return False
    if job.op == 'logDetail':
        lines = result.get('lines')
        return (result.keys() - {'next'} == {'lines', 'truncated'} and type(result['truncated']) is bool and
                isinstance(lines, list) and len(lines) <= 2500 and all(isinstance(v, str) and len(v) <= 4200 for v in lines)
                and sum(map(len, lines)) <= 400000 and ('next' not in result or (lines and type(result['next']) is int
                and result['next'] == job.args.get('offset', 0) + len(lines))))
    if job.op == 'preview':
        return (result.get('file') == job.args['file'] and isinstance(result.get('text'), str)
                and len(result['text']) <= 200000 and isinstance(result.get('headers'), list)
                and isinstance(result.get('attachments'), list) and isinstance(result.get('recipients'), list))
    return (result.get('size') == job.args['size'] and isinstance(result.get('days'), list)
            and isinstance(result.get('items'), list) and len(result['items']) <= job.args['size']
            and all(isinstance(row, dict) and row.get('kind') == 'quarantine' and row.get('day') == result.get('day')
                    and isinstance(row.get('file'), str) and re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}', row['file'])
                    for row in result['items']))


def _reply(site, data):
    peer = _peers.get(site)
    token = data.get('id')
    job = peer.jobs.get(token) if peer and isinstance(token, str) else None
    if not job or not (peer.details if job.op == "logDetail" else peer.preview) or not job.sent or job.event.is_set() or time.monotonic() >= job.expires:
        raise Problem('预览请求已失效', 409)
    if data.keys() == {'id', 'site', 'result'} and _valid_result(job, data['result']):
        job.result = data['result']
    elif data.keys() != {'id', 'site', 'error'} or not isinstance(data['error'], str):
        raise Problem('预览响应无效')
    if job.background:
        import detail_store
        peer.jobs.pop(token)
        if not job.result:
            return dict(ok=True)
        job.segments.append(job.result['lines'])
        if job.result.get('next') and len(job.segments) < 16:
            task = Job('logDetail', dict(tx=job.args['tx'], offset=job.result['next']), background=True, segments=job.segments)
            peer.jobs[task.id] = task
            return dict(ok=True)
        job.result['lines'] = [line for segment in job.segments for line in segment]
        try:
            detail_store.archive(site, job.args['tx'], job.result)
        except Problem:
            logging.warning('Protocol archive write failed site=%s', site)
    job.event.set()
    return dict(ok=True)


def receive(path, data, fingerprint):
    site = data.get('site') if isinstance(data, dict) else None
    if not isinstance(site, str) or not re.fullmatch('default|[a-f0-9]{16}', site):
        raise Problem('拒绝访问', 403)
    with gate:
        with Session() as db:
            pair = db.get(CollectorPair, site)
            if not pair or not secrets.compare_digest(pair.fingerprint, fingerprint) or not getattr(db.get(Site, site), 'server', None):
                raise Problem('拒绝访问', 403)
            if not module_settings(db)[0]['collectorEnabled']:
                if path == '/v1/poll':
                    return dict(enabled=False, cursors={}, job=None)
                raise Problem('采集器已关闭', 403)
            if path == '/v1/poll' and data.get('probe') is True:
                return dict(enabled=True, cursors={}, job=None, policy=policy(db, site))
        if path == '/v1/poll':
            return _poll(site, data)
        if path == '/v1/logs':
            end = collector_cache.ingest(site, data)
            if _peers.get(site, Peer()).details:
                import detail_store
                try:
                    detail_store.schedule(site, data)
                except Problem:
                    logging.warning('Protocol archive queue unavailable site=%s', site)
            logging.info('Collector site=%s kind=%s day=%s rows=%d skipped=%d', site, data['kind'], data['day'], len(data['rows']), data['skipped'])
            return dict(ok=True, end=end)
        if path == '/v1/reply':
            return _reply(site, data)
        raise Problem('无效操作', 404)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.close_connection = True
        try:
            sizes = self.headers.get_all('Content-Length', [])
            if self.path not in _limits or 'Transfer-Encoding' in self.headers or self.headers.get_content_type() != 'application/json':
                raise Problem('请求无效')
            if len(sizes) != 1 or not re.fullmatch('[0-9]{1,8}', sizes[0]) or int(sizes[0]) > _limits[self.path]:
                raise Problem('请求过大', 413)
            body = self.rfile.read(int(sizes[0]))
            if len(body) != int(sizes[0]):
                raise Problem('请求不完整')
            identity = hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()
            result = receive(self.path, json.loads(body.decode('utf-8')), identity)
            status = 200
        except Problem as exc:
            status, result = exc.code, dict(ok=False)
        except (ValueError, TypeError, RecursionError, OverflowError):
            status, result = 400, dict(ok=False)
        except Exception as exc:
            logging.error('Collector request failed: %s', type(exc).__name__)
            status, result = 503, dict(ok=False)
        from system_logs import collector_received
        collector_received('collector_mtls', self.path, status)
        raw = json.dumps(result).encode()
        self.send_response_only(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(raw)


class Receiver(ThreadingHTTPServer):
    def __init__(self, address, context):
        self.address_family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
        self.context = context
        self.slots = threading.BoundedSemaphore(12)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(8)
            with self.context.wrap_socket(request, server_side=True) as conn:
                timer = threading.Timer(20, self.shutdown_request, (conn,))
                timer.start()
                try:
                    self.finish_request(conn, client_address)
                finally:
                    timer.cancel()
        except OSError:
            from system_logs import record
            record('collector', 'collector_mtls', 'connection_error')
        finally:
            request.close()
            self.slots.release()


@contextmanager
def listener():
    global _running
    host = os.getenv('PEM_COLLECTOR_BIND', '').strip()
    if not host or module_overrides['collector'] is False:
        yield
        return
    try:
        ipaddress.ip_address(host)
        port = int(os.getenv('PEM_COLLECTOR_PORT', '8790'))
        ca, cert, key = [os.environ['PEM_COLLECTOR_' + k] for k in ('CA', 'CERT', 'KEY')]
        if (not 1 <= port <= 65535 or port == int(os.getenv('PEM_PORT', '8787'))
                or not all(Path(p).is_absolute() for p in (ca, cert, key))):
            raise ValueError()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=ca)
        context.load_cert_chain(cert, key, password=b'')
        server = Receiver((host, port), context)
    except (KeyError, ValueError, OSError) as exc:
        from system_logs import record
        record('collector', 'collector_mtls', 'listener_error')
        logging.error('Collector listener unavailable. Check PEM_COLLECTOR_BIND/PORT/CA/CERT/KEY (%s)', type(exc).__name__)
        yield
        return
    with server:
        from system_logs import record
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        _running = True
        record('collector', 'collector_mtls', 'listener_started')
        try:
            yield
        finally:
            _running = False
            server.shutdown()
            thread.join()
            pause()
