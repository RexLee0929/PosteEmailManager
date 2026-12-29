import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from threading import Timer

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from site_context import site_env
from poste import Problem


LIMIT = 4 * 1024 * 1024
OFFLINE = '无法连接邮局只读采集端，请检查 SSH 主机指纹、专用密钥和受限命令。'


def enabled():
    from flask import g, has_request_context
    return has_request_context() and g.get('collector_enabled', False)


def configured_path(source):
    raw = site_env({'local': 'PEM_POSTE_DATA', 'ssh': 'PEM_POSTE_SSH'}[source])
    return raw if raw and Path(raw).is_absolute() else ''


def source_path(source):
    raw = configured_path(source)
    return os.path.normcase(os.path.realpath(raw)) if raw else ''


def binding(db, source):
    from store import digest, value
    from site_context import current_site
    path = source_path(source)
    server = value(db, 'server')
    if not server or not path:
        return ''
    return source + ':' + digest(json.dumps([current_site.get(), server, source, path]))


def mode():
    if not enabled():
        return 'off'
    from flask import g
    from store import CollectorPair, Session, value
    with Session() as db:
        if db.get(CollectorPair, g.site):
            return 'push'
        saved = value(db, 'collector_source')
        source = saved.partition(':')[0]
        if source in ('local', 'ssh') and saved == binding(db, source):
            return source
    return 'off'


def page_size(size):
    if type(size) is not int or size not in (20, 50, 100):
        raise Problem('筛选条件无效')
    return size


def local(op, args):
    from activity import DAY, SOURCES, _logs, _email, _open, _aggregate
    from mail_preview import message, quarantine_files

    if op == 'status':
        root = Path(site_env('PEM_POSTE_DATA', ''))
        result = {}
        for folder in ['log/auth', 'log/delivery', 'queue/smtp', 'queue/submission', 'quarantine']:
            try:
                with _open(root, *folder.split('/'), directory=True) as fd, os.scandir(fd) as entries:
                    next(entries, None)
                    result[folder] = True
            except OSError:
                result[folder] = False
        return result
    if op == 'logDetail':
        from log_view import detail
        return detail(args.get('tx'), args.get('offset', 0))
    if op == 'logs' and 'page' in args:
        from log_view import search
        return search(args.get('kind'), args)
    if op == 'logs':
        kind, query, email, cursor = (args.get(k, '') for k in ('kind', 'query', 'email', 'cursor'))
        if kind not in SOURCES or (email and (kind != 'login' or not _email(email))):
            raise Problem('请检查日志类型和邮箱地址')
        if cursor and not re.fullmatch(DAY + r'(?::[0-9]{1,18})?', cursor, re.ASCII):
            raise Problem('日志分页参数有误')
        if len(query) > 254 or not query.isprintable():
            raise Problem('请检查搜索词')
        return _logs(kind, query, email.lower(), cursor, page_size(args.get('size', 20)))
    if op == 'today':
        from activity import _today
        return _today(zone_name=args.get('zone'))
    if op == 'summary':
        days = args.get('days')
        if type(days) is not int or not 1 <= days <= 31:
            raise Problem('活动区间无效')
        return _aggregate(days, end=args.get('end', ''), zone_name=args.get('zone'))
    if op == 'daily':
        email = args.get('email')
        if not isinstance(email, str) or not _email(email):
            raise Problem('邮箱地址无效')
        return _aggregate(31, email.lower(), zone_name=args.get('zone'))
    day = args.get('day', '')
    if day and not re.fullmatch('[0-9]{8}', day):
        raise Problem('隔离日期无效')
    if op == 'quarantine':
        page = args.get('page', 1)
        if type(page) is not int or not 1 <= page <= 100000:
            raise Problem('页码无效')
        offset = args.get('offset')
        if offset is not None and (type(offset) is not int or not 0 <= offset <= 10000000):
            raise Problem('页码无效')
        query = args.get('query', '')
        if not isinstance(query, str) or len(query) > 200 or not query.isprintable():
            raise Problem('请检查搜索词')
        return quarantine_files(day, page, page_size(args.get('size', 50)), query.casefold(), offset)
    if op == 'preview':
        kind, file = args.get('kind'), args.get('file')
        if kind not in ('quarantine', 'smtp', 'submission') or (kind == 'quarantine' and not day):
            raise Problem('邮件来源无效')
        if not re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', file) or file.endswith('.meta'):
            raise Problem('邮件标识无效')
        return message(kind, day, file)
    raise Problem('未知只读操作')


def collect(op, **args):
    if not enabled():
        from language import tr
        raise Problem(tr('请先在 PEM 设置中启用采集器。', 'Enable the collector in PEM settings first.'), 403)
    if op in ('logs', 'summary', 'today', 'daily'):
        from timezones import zone
        args['zone'] = zone().key
    source = mode()
    if source == 'push':
        from flask import g
        import collector_hub
        return collector_hub.query(g.site, op, args)
    if source == 'local':
        return local(op, args)
    if source != 'ssh':
        from language import tr
        raise Problem(tr('当前邮局未绑定采集源。请在设置中配对远程采集器，或确认本机目录或 SSH 属于此邮局。',
                         'No source is linked to this server. Pair a remote collector or confirm a local directory or SSH source in Settings.'), 409)
    config = site_env('PEM_POSTE_SSH')
    if not Path(config).is_absolute():
        raise Problem('请配置 SSH 客户端配置文件的绝对路径', 503)
    cmd = ['ssh', '-T', '-F', config, '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
           '-oUpdateHostKeys=no', '-oForwardAgent=no', '-oClearAllForwardings=yes',
           '-oIdentitiesOnly=yes', '-oConnectTimeout=4', '-oConnectionAttempts=1', 'pem-poste']
    data = base64.b64encode(json.dumps(dict(version=1, op=op, args=args)).encode()) + b'\n'
    try:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            timer = Timer(12, proc.kill)
            timer.start()
            try:
                proc.stdin.write(data)
                proc.stdin.close()
                raw = proc.stdout.read(LIMIT + 1)
                if len(raw) > LIMIT or proc.wait(timeout=1):
                    raise Problem(OFFLINE, 503)
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
        reply = json.loads(raw)
        if reply.get('version') != 1:
            raise ValueError()
        if reply.get('error'):
            raise Problem(str(reply['error'])[:200], 503)
        if not isinstance(reply.get('result'), dict):
            raise ValueError()
        if op == 'logs' and args.get('kind') == 'delivery' and 'page' in args and 'last_page' not in reply['result']:
            from language import tr
            raise Problem(tr('请更新 SSH 只读采集端以使用 SMTP 事件筛选。',
                             'Update the read-only SSH collector to filter SMTP events.'), 409)
        return reply['result']
    except (OSError, ValueError, AttributeError, RecursionError, subprocess.SubprocessError) as exc:
        raise Problem(OFFLINE, 503) from exc


def serve():
    try:
        line = sys.stdin.buffer.readline(16385)
        if len(line) > 16384 or not line.endswith(b'\n'):
            raise Problem('请求过长或不完整')
        data = json.loads(base64.b64decode(line[:-1], validate=True))
        if data['version'] != 1 or not isinstance(data['args'], dict):
            raise Problem('请求版本不兼容')
        result = local(data['op'], data['args'])
        raw = json.dumps(dict(version=1, result=result), ensure_ascii=False).encode()
        if len(raw) > LIMIT:
            raise Problem('采集响应过大')
    except Problem as exc:
        raw = json.dumps(dict(version=1, error=exc.message)).encode()
    except Exception:
        raw = b'{"version":1,"error":"Invalid request or unavailable data"}'
    sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    import resource
    import signal
    signal.alarm(15)
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024, 384 * 1024 * 1024))
    serve()
