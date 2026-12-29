import json
import os
import re
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path

import activity
from poste import Problem
from site_context import site_env


def day(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(activity.DAY, value, re.ASCII):
            raise ValueError
        result = date.fromisoformat(value)
        if not 1970 <= result.year <= 9998:
            raise ValueError
        return result
    except ValueError:
        raise Problem('日期无效') from None


_DETAIL = re.compile(r'(?P<stamp>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)) +'
                     r'(?P<tags>(?:\[[^\]\r\n]{1,80}\] +){0,4})(?P<payload>.*)', re.ASCII)
_COMMAND = re.compile(r'(?i)^C:\s*(AUTH|EHLO|HELO|MAIL\s+FROM|RCPT\s+TO|DATA|QUIT|RSET|NOOP|STARTTLS)(?=[:\s]|$)')
_RESPONSE = re.compile(r'(?i)^S:\s*([2345]\d\d)(?=[-\s]|$)', re.ASCII)


def _protocol_line(folder, text, state):
    match = _DETAIL.fullmatch(text.strip())
    if not match:
        return
    stamp, tags, payload = match.groups()
    event = ''
    if reply := _RESPONSE.match(payload):
        code = reply[1]
        if code == '334':
            state['auth'] = True
        elif code == '354':
            state['data'] = True
        elif code[0] in '245':
            state.clear()
        event = 'S: ' + code
    elif cmd := _COMMAND.match(payload):
        verb = ' '.join(cmd[1].upper().split())
        if not state:
            if verb == 'AUTH':
                state['auth'] = True
            event = 'C: ' + verb
    elif folder == 'del' and ('[outbound]' in tags or not tags):
        outcome = re.match(r'^(delivered|bounced|deferred)(?=\s|$)', payload)
        if outcome:
            event = outcome[1]
    elif folder == 'conn':
        action = re.match(r'(?i)^(connect(?:ed)?|disconnect(?:ed)?|closed)(?=\s|$)', payload)
        if action:
            event = action[1].lower()
    if event:
        return f'{folder}  {stamp} {event}'


def sanitized(result):
    states = {}
    lines = []
    for line in result['lines']:
        folder, _, text = line.partition('  ')
        if folder in ('conn', 'tx', 'del'):
            if entry := _protocol_line(folder, text, states.setdefault(folder, {})):
                lines.append(entry)
    lines.sort(key=lambda line: line.split()[1])
    return dict(result, lines=lines)


def detail(tx, offset=0):
    if type(offset) is not int or not 0 <= offset <= 40000:
        raise Problem('日志偏移量无效')
    skip = offset
    if not isinstance(tx, str) or not re.fullmatch(activity.TX, tx, re.ASCII):
        raise Problem('日志编号无效')
    root = Path(site_env('PEM_POSTE_DATA', ''))
    lines, budget, truncated = [], 360000, False
    for folder, name in [('conn', tx.partition('.')[0]), ('tx', tx), ('del', tx)]:
        if folder != 'conn' and '.' not in tx:
            continue
        try:
            with activity._open(root, 'log', 'delivery', folder, name[0], name[1], name) as stream:
                if os.fstat(stream.fileno()).st_nlink != 1:
                    continue
                state = {}
                for _ in range(50000):
                    raw = stream.readline(4097)
                    if not raw:
                        break
                    if len(raw) > 4096:
                        truncated = True
                        break
                    line = _protocol_line(folder, raw.decode('utf8', 'replace'), state)
                    if not line:
                        continue
                    if skip:
                        skip -= 1
                        continue
                    if len(lines) >= 2500 or budget < len(raw) + 12:
                        return dict(lines=lines, truncated=True, next=offset+len(lines))
                    budget -= len(raw) + 12
                    lines.append(line)
                else:
                    truncated = True
        except OSError:
            continue
    lines.sort(key=lambda line: line.split()[1])
    return dict(lines=lines, truncated=truncated)


def search(kind, args, db=None):
    if kind not in activity.SOURCES:
        raise Problem('日志类型无效')
    size, page = args.get('size', 20), args.get('page', 1)
    if size not in (20, 50, 100) or type(page) is not int or not 1 <= page <= 100000:
        raise Problem('页码无效')
    keys = ('query', 'email', 'ip', 'status', 'protocol', 'direction', 'event', 'from', 'to')
    filters = {k: args.get(k, '') for k in keys}
    if any(not isinstance(v, str) or len(v) > 254 or not v.isprintable() for v in filters.values()):
        raise Problem('筛选条件无效')
    delivery = kind == 'delivery'
    event = (filters['event'] or 'mail') if delivery else ''
    direction = filters['direction']
    if (delivery and event not in (*activity.SMTP_EVENTS, 'all', 'non_mail', 'null_sender')
            or direction not in ('', 'in', 'out') or not delivery and (direction or filters['event'])):
        raise Problem('筛选条件无效')
    start = day(filters['from']) if filters['from'] else date(1970, 1, 1)
    end = day(filters['to']) if filters['to'] else date(9998, 12, 31)
    if start > end:
        raise Problem('日期范围无效')
    query = filters['query'].casefold()
    exact = {k: filters[k].casefold() for k in ('email', 'status', 'protocol', 'ip') if filters[k]}
    offset = (page - 1) * size
    count, message = 0, ''
    from timezones import bounds, zone
    tz = zone(args.get('zone'))
    first, stop = bounds(start, end, tz)
    first_file = first.date().isoformat()
    last_file = (stop - timedelta(microseconds=1)).date().isoformat()
    if db is not None:
        db.create_function('pem_casefold', 1, str.casefold, deterministic=True)
        db.create_function('pem_smtp_event', 4, activity.smtp_event, deterministic=True)
        stamp = "substr(json_extract(body,'$.time'),1,19)"
        where = ['kind=?', 'day BETWEEN ? AND ?', f'{stamp} >= ?', f'{stamp} < ?']
        params = [kind, first_file, last_file, first.isoformat()[:19], stop.isoformat()[:19]]
        if query:
            where.append('instr(pem_casefold(body), ?) > 0')
            params.append(query)
        for key, value in exact.items():
            where.append(f"pem_casefold(coalesce(json_extract(body,'$.{key}'),'')) = ?")
            params.append(value)
        if delivery:
            category = "pem_smtp_event(json_extract(body,'$.tx'),json_extract(body,'$.sender'),json_array_length(body,'$.recipients'),json_extract(body,'$.code'))"
            if event == 'null_sender':
                where.append("json_extract(body,'$.sender') = '<>'")
            elif event == 'non_mail':
                where.append(f"{category} != 'mail'")
            elif event != 'all':
                where.append(f'{category} = ?')
                params.append(event)
            if direction:
                if event != 'mail':
                    where.append(f"{category} = 'mail'")
                where.append("json_extract(body,'$.user') " + ("!= ''" if direction == 'out' else "= ''"))
        sql = ' FROM events WHERE ' + ' AND '.join(where)
        count = db.execute('SELECT count(*)' + sql, params).fetchone()[0]
        last = max(1, (count + size - 1) // size)
        page = min(page, last)
        rows = [json.loads(r[0]) for r in db.execute('SELECT body' + sql + ' ORDER BY day DESC,seq DESC LIMIT ? OFFSET ?',
                                                    (*params, size, (page - 1) * size))]
        if delivery:
            rows = [activity.annotate_delivery(row) for row in rows]
    else:
        rows, tail = [], deque(maxlen=size)
        root = Path(site_env('PEM_POSTE_DATA', ''))
        try:
            for _, row in activity._records(root, kind, last_file, first_day=first_file, budget=16 * 1024 * 1024):
                if row is None:
                    message = '已达到本次检索上限，请缩短日期范围。'
                    break
                stamp = datetime.fromisoformat(row['time'].replace('Z', '+00:00')).astimezone(tz).date()
                if not start <= stamp <= end:
                    continue
                if any(row.get(k, '').casefold() != v for k, v in exact.items()):
                    continue
                if query and query not in json.dumps(row, ensure_ascii=False, separators=(',', ':')).casefold():
                    continue
                if delivery:
                    row = activity.annotate_delivery(row)
                    if event == 'null_sender':
                        if row['sender'] != '<>':
                            continue
                    elif event == 'non_mail':
                        if row['event'] == 'mail':
                            continue
                    elif event not in ('all', row['event']):
                        continue
                    if direction and row['direction'] != direction:
                        continue
                if offset <= count < offset + size:
                    rows.append(row)
                tail.append(row)
                count += 1
        except OSError:
            message = '日志目录不可读。'
        last = max(1, (count + size - 1) // size)
        if page > last:
            page = last
            rows = list(tail)[-(count - (page - 1) * size):]
        if delivery:
            for row in rows:
                activity._outcome(root, row)
    return dict(rows=rows, next=page < last, detail=message, page=page,
                last_page=None if message else last, results_count=None if message else count)
