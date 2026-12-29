import ipaddress
import os
import re
import stat
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from flask import request

from site_context import site_env
from poste import Problem
from timezones import file_days, zone


DAY = r'\d{4}-\d{2}-\d{2}'
TX = r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?:\.\d{1,10})?'
SOURCES = {'login': ('auth', '.log'), 'delivery': ('delivery', '-total')}
PROTOCOLS = {'imap': 'IMAP', 'pop3': 'POP3', 'submission': 'SMTP', 'smtp': 'SMTP',
             'sieve': 'Sieve', 'managesieve': 'Sieve', 'webmail': 'Webmail'}
LOGIN = re.compile(r'(\S+) \(([^()]+)\) \[([a-zA-Z0-9_-]+)\]')
DELIVERY = re.compile(rf'\[({TX})\] (\S+) \(([^()]*)\)[ \t]+(?:<([^<>]*)>[ \t]+)?->\s*(.*?)\s+- '
                      r'\[[^\]]*\]\[.*?\] ([245][0-9]{2})(?: |$)')
SMTP_EVENTS = ('mail', 'auth_failed', 'connection', 'incomplete')
SMTP_STATUSES = {'2': 'accepted', '4': 'temporary', '5': 'rejected'}
OUTCOME = re.compile(rb'^\S+ \[\d+\] \[NOTICE\] \[outbound\] +(delivered|bounced|deferred)\b', re.M)


def _page_size():
    size = request.args.get('size', '20')
    if size not in ('20', '50', '100'):
        raise Problem('筛选条件无效')
    return int(size)


@contextmanager
def _open(root, *parts, directory=False):
    if not root.is_absolute():
        raise OSError()
    if os.name == 'nt':
        path = root
        for part in ('', *parts):
            path /= part
            if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError()
        if directory:
            yield path
            return
        fd = os.open(path, os.O_RDONLY | os.O_BINARY)
    else:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(root, flags | os.O_DIRECTORY)
        try:
            for i, part in enumerate(parts):
                mode = os.O_DIRECTORY if directory or i < len(parts) - 1 else 0
                child = os.open(part, flags | mode, dir_fd=fd)
                os.close(fd)
                fd = child
        except BaseException:
            os.close(fd)
            raise
    try:
        if directory:
            yield fd
        elif stat.S_ISREG(os.fstat(fd).st_mode):
            with open(fd, 'rb', closefd=False) as stream:
                yield stream
        else:
            raise OSError()
    finally:
        os.close(fd)


def _email(text):
    if len(text) <= 254 and re.fullmatch(r'[^\s<>@()]+@[^\s<>@()]+', text) and text.isprintable():
        return text.lower()
    return ''


def _ip(text):
    ip = ipaddress.ip_address(text.strip('[]'))
    return str(getattr(ip, 'ipv4_mapped', None) or ip)


def _parse(kind, raw):
    when, _, text = raw.decode('utf-8', 'replace').strip().partition(' ')
    if not when.endswith('Z'):
        return
    datetime.fromisoformat(when[:-1] + '+00:00')
    if kind == 'login':
        match = LOGIN.fullmatch(text)
        if match and (protocol := PROTOCOLS.get(match[3].lower())) and (email := _email(match[2])):
            return dict(time=when, ip=_ip(match[1]), email=email, protocol=protocol)
    elif match := DELIVERY.match(text):
        tx, remote, user, sender, targets, code = match.groups()
        ip = _ip(remote.partition('%')[0].rpartition(':')[0])
        recipients = [_email(item) for item in re.findall(r'<([^<>]+)>', targets)]
        return dict(time=when, ip=ip, tx=tx, user=_email(user), sender=_email(sender) if sender else ('<>' if sender is not None else ''),
                    recipients=list(filter(bool, recipients)), code=code, status=SMTP_STATUSES[code[0]])


def smtp_event(tx, sender, count, code):
    if code == '535':
        return 'auth_failed'
    numbered = '.' in tx
    if numbered and count:
        return 'mail'
    return 'incomplete' if numbered or sender or count else 'connection'


def delivery_event(row):
    return smtp_event(row['tx'], row['sender'], len(row['recipients']), row['code'])


def annotate_delivery(row):
    event = delivery_event(row)
    return dict(row, event=event, direction=('out' if row['user'] else 'in') if event == 'mail' else '')


def _outcome(root, row):
    tx = row['tx']
    if delivery_event(row) != 'mail' or row['status'] != 'accepted' or len(row['recipients']) != 1:
        return
    try:
        with _open(root, 'log', 'delivery', 'del', tx[0], tx[1], tx) as stream:
            stream.seek(max(0, stream.seek(0, 2) - 65536))
            results = OUTCOME.findall(stream.read(65536))
            if results:
                row['status'] = results[-1].decode('ascii')
    except OSError:
        pass


def _records(root, kind, cursor, *, cache=None, first_day='', budget=2 * 1024 * 1024):
    if cache is not None:
        yield from cache.records(kind, cursor)
        return
    folder, suffix = SOURCES[kind]
    day, _, offset = cursor.partition(':')
    files = []
    with _open(root, 'log', folder, directory=True) as directory, os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= 16384:
                raise Problem('日志目录条目过多，请按日期整理只读导出目录', 503)
            name = entry.name
            if re.fullmatch(DAY + re.escape(suffix), name, re.ASCII) and first_day <= name[:10] <= (day or '9999-12-31'):
                files.append(name)
    for index, name in enumerate(sorted(files, reverse=True)):
        date = name[:10]
        if index >= 128 or not budget:
            yield date, None
            return
        with _open(root, 'log', folder, name) as stream:
            end = stream.seek(0, 2)
            if date == day and offset:
                end = min(end, int(offset))
            while end:
                if not budget:
                    yield f'{date}:{end}', None
                    return
                size = min(end, budget, 65536)
                budget -= size
                start = end - size
                base = max(0, start - 8192)
                stream.seek(base)
                chunk = stream.read(end - base)
                if len(chunk) != end - base:
                    raise OSError()
                while end > start:
                    stop = end - base
                    pos = chunk.rfind(b'\n', 0, stop - 1) + 1
                    if not pos and base:
                        if stop <= 8192:
                            break
                        end = base
                        continue
                    end = base + pos
                    if stop - pos > 8192:
                        continue
                    try:
                        row = _parse(kind, chunk[pos:stop])
                    except ValueError:
                        continue
                    if row:
                        yield f'{date}:{base + stop}', row


def _logs(kind, query='', email='', cursor='', size=20, *, cache=None):
    result = dict(rows=[], next='', detail='', size=size)
    root = None
    if cache is None:
        if not site_env('PEM_POSTE_DATA'):
            result['detail'] = '尚未配置 PEM_POSTE_DATA，只读邮局日志暂不可用。'
            return result
        root = Path(site_env('PEM_POSTE_DATA'))
    try:
        for token, row in _records(root, kind, cursor, cache=cache):
            if not row:
                result.update(next=token, detail='已达到本次检索上限，可继续查询更早记录。')
                break
            if email and row.get('email') != email:
                continue
            if query and not any(query in str(value).casefold() for value in row.values()):
                continue
            if len(result['rows']) == size:
                result['next'] = token
                break
            if kind == 'delivery':
                if cache is None:
                    _outcome(root, row)
                row = annotate_delivery(row)
            result['rows'].append(row)
    except OSError:
        result['detail'] = '日志不可用或读取不完整，请检查只读目录及访问权限。'
    return result


ONE_DAY = timedelta(days=1)


def _window(root, kind, start, now, missing, deadline, *, cache=None):
    if cache is not None:
        yield from cache.window(kind, start, now, missing, deadline)
        return
    folder, suffix = SOURCES[kind]
    budget = 64 * 1024 * 1024
    for utc_day, affected in file_days(start, now):
        if not budget or time.monotonic() >= deadline:
            missing.update(affected)
            continue
        try:
            with _open(root, 'log', folder, utc_day.isoformat() + suffix) as stream:
                remaining = os.fstat(stream.fileno()).st_size
                if not remaining:
                    missing.update(affected)
                while remaining:
                    if not budget or time.monotonic() >= deadline:
                        missing.update(affected)
                        break
                    raw = stream.readline(min(remaining, budget, 65537))
                    if not raw or len(raw) > 65536:
                        missing.update(affected)
                        break
                    remaining -= len(raw)
                    budget -= len(raw)
                    try:
                        row = _parse(kind, raw)
                        if not row:
                            missing.update(affected)
                            continue
                        when = datetime.fromisoformat(row['time'][:-1] + '+00:00').astimezone(now.tzinfo)
                    except (ValueError, OverflowError):
                        missing.update(affected)
                        continue
                    if start <= when.date() and when.timestamp() <= now.timestamp():
                        yield when, row
        except OSError:
            missing.update(affected)


def _remember(box, field, ip, when):
    recent = box[field]
    stamp = when.timestamp()
    if ip not in recent or stamp > recent[ip]:
        recent[ip] = stamp
        if len(recent) > 3:
            del recent[min(recent, key=recent.get)]


def _today(*, cache=None, zone_name=None):
    now = datetime.now(zone(zone_name))
    root = Path(site_env('PEM_POSTE_DATA', '')) if cache is None else None
    seen, gaps = set(), set()
    counts = dict(accepted=0, temporary=0, rejected=0, submitted=0, inbound=0, recipients=0)
    for _, row in _window(root, 'delivery', now.date(), now, gaps, time.monotonic() + 3, cache=cache):
        if delivery_event(row) != 'mail':
            continue
        tx = row['tx'].lower()
        if tx in seen:
            continue
        if len(seen) >= 250000:
            gaps.add(now.date())
            break
        seen.add(tx)
        counts[row['status']] += 1
        if row['status'] == 'accepted':
            counts['submitted' if row['user'] else 'inbound'] += 1
            counts['recipients'] += len(set(row['recipients']))
    if gaps:
        counts = {k: v or None for k, v in counts.items()}
    return dict(counts=counts, partial=bool(gaps))


def _aggregate(days, email='', *, cache=None, end='', zone_name=None):
    root = None
    if cache is None:
        if not site_env('PEM_POSTE_DATA'):
            raise Problem('尚未配置只读日志目录', 503)
        root = Path(site_env('PEM_POSTE_DATA'))
    now = datetime.now(zone(zone_name))
    if end:
        from log_view import day as parse_day
        selected = parse_day(end)
        if selected > now.date():
            raise Problem('请选择今天或更早日期')
        now = min(now, datetime.combine(selected, datetime.max.time(), tzinfo=now.tzinfo))
    start = now.date() - (days - 1) * ONE_DAY
    calendar = {start + i * ONE_DAY: dict(incoming=0, outgoing=0) for i in range(days)}
    boxes, seen = {}, set()
    gaps, auth_gaps = set(), set()
    deadline = time.monotonic() + 8

    def mailbox(addr):
        if addr not in boxes:
            if len(boxes) >= 3500:
                raise Problem('活动地址过多，请缩短统计区间', 503)
            boxes[addr] = dict(email=addr, ips={}, receiveIps={}, sendIps={}, latest=None,
                               traffic=dict(incoming=0, outgoing=0))
        return boxes[addr]

    for when, row in _window(root, 'delivery', start, now, gaps, deadline, cache=cache):
        if delivery_event(row) != 'mail' or row['status'] != 'accepted':
            continue
        recipients = set(row['recipients'])
        user = row['user']
        if email and email != user and email not in recipients:
            continue
        tx = row['tx'].lower()
        if tx in seen:
            continue
        if len(seen) >= 250000:
            gaps.update(calendar)
            break
        seen.add(tx)
        if email:
            counts = calendar[when.date()]
            counts['incoming'] += email in recipients
            counts['outgoing'] += email == user
            continue
        if user:
            box = mailbox(user)
            box['traffic']['outgoing'] += 1
            _remember(box, 'sendIps', row['ip'], when)
        for recipient in recipients:
            box = mailbox(recipient)
            box['traffic']['incoming'] += 1
            _remember(box, 'receiveIps', row['ip'], when)

    if email:
        rows = []
        for day, counts in calendar.items():
            if day in gaps:
                counts = {key: value or None for key, value in counts.items()}
            rows.append(dict(day=day.isoformat(), **counts))
        if all(r['incoming'] is None and r['outgoing'] is None for r in rows):
            raise Problem('未采集到可用的投递日志', 503)
        return dict(rows=rows)

    for when, row in _window(root, 'login', start, now, auth_gaps, deadline, cache=cache):
        box = mailbox(row['email'])
        _remember(box, 'ips', row['ip'], when)
        if not box['latest'] or box['latest'].timestamp() < when.timestamp():
            box['latest'] = when
    for box in boxes.values():
        for field in ('ips', 'receiveIps', 'sendIps'):
            box[field] = sorted(box[field], key=box[field].get, reverse=True)
        if box['latest']:
            box['latest'] = box['latest'].isoformat()
        if gaps:
            box['traffic'] = {key: value or None for key, value in box['traffic'].items()}
    return dict(boxes=boxes, start=start.isoformat(), end=now.date().isoformat(),
                partial=bool(gaps or auth_gaps), traffic_partial=bool(gaps))


def daily(email):
    from collector import collect

    return collect('daily', email=email)['rows']


def _active(boxes, query):
    import sync_service
    return sorted(email for email, item in sync_service.mailboxes().items()
                  if email in boxes and (query in email.casefold() or query in (item.get('name') or '').casefold()))


def _query():
    query = request.args.get('query', '').strip().casefold()
    if len(query) > 254 or not query.isprintable():
        raise Problem('请检查搜索词')
    return query


def register(app, poste):
    from collector import collect
    from language import tr, translate

    @app.get('/api/activity/detail')
    def activity_detail():
        tx = request.args.get('tx', '')
        if not re.fullmatch(TX, tx, re.ASCII):
            raise Problem('日志编号无效')
        from detail_store import protocol
        return protocol(tx)

    @app.get('/api/activity/<kind>')
    def activity_logs(kind):
        cursor = request.args.get('cursor', '')
        email = request.args.get('email', '')
        size, query = _page_size(), _query()
        if 'page' in request.args:
            filters = {k: request.args.get(k, '').strip() for k in ('from', 'to', 'ip', 'status', 'direction', 'protocol', 'event')}
            result = collect('logs', kind=kind, size=size, query=query, email=email,
                             page=request.args.get('page', type=int), **filters)
            note = result['detail']
            result['detail'] = (tr(note, 'Search limit reached. Narrow the date range for complete results.')
                                if note == '已达到本次检索上限，请缩短日期范围。' else
                                tr(note, 'Cannot read the log directory.') if note == '日志目录不可读。' else translate(note))
            return result
        # A 50-row page can end halfway through a legacy collector's 20-row batch.
        skip = 10 if cursor.startswith('10@') else 0
        if skip:
            cursor = cursor[3:]
            if size != 50 or not cursor:
                raise Problem('日志分页参数有误')
        rows = []
        batch_size = 20 if skip else size
        while True:
            data = collect('logs', kind=kind, query=query, email=email, cursor=cursor, size=batch_size)
            batch = data['rows'][skip:]
            remaining = size - len(rows)
            rows.extend(batch[:remaining])
            if len(batch) > remaining:
                data['next'] = '10@' + cursor
                break
            if len(rows) == size or not data['next'] or data['detail'] or len(data['rows']) != 20:
                break
            cursor, skip = data['next'], 0
        return dict(rows=rows, next=data['next'], detail=translate(data['detail']))

    @app.get('/api/activity/summary')
    def activity_summary():
        size = _page_size()
        page = request.args.get('page', 1, type=int)
        if not 1 <= page <= 100000:
            raise Problem('请检查页码')
        days = request.args.get('days', type=int) if 'days' in request.args else 7
        end = request.args.get('to') or request.args.get('end', '')
        if request.args.get('from'):
            from log_view import day
            through = day(end) if end else datetime.now(zone()).date()
            end = through.isoformat()
            days = (through - day(request.args['from'])).days + 1
        if days is None or not 1 <= days <= 31:
            raise Problem('活动区间无效')
        query = _query()
        try:
            result = collect('summary', days=days, end=end)
            boxes = result.pop('boxes')
            matches = _active(boxes, query) if boxes else []
            ip = request.args.get('ip', '').strip()
            if ip:
                matches = [k for k in matches if any(ip in boxes[k][field] for field in ('ips', 'receiveIps', 'sendIps'))]
        except Problem as exc:
            return dict(page=1, last_page=1, rows=[], detail=translate(exc.message), unavailable=True)
        last = max(1, (len(matches) + size - 1) // size)
        page = min(page, last)
        rows = [boxes[key] for key in matches[(page - 1) * size:page * size]]
        return dict(result, page=page, last_page=last, rows=rows, results_count=len(matches), detail='')
