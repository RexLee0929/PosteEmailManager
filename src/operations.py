import ipaddress
import json
import re
import time
from contextlib import suppress
from http.client import HTTPException
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from flask import g, request
import operations_cache

from collector import binding, collect, configured_path, mode, page_size, source_path
from site_context import using_site
from language import tr, translate
from poste import Problem, address, generate_password
from store import Session, digest, log, models, save, value


class PasswordPageMissing(Problem):
    pass


class Admin:
    def __init__(self, client, controls=False):
        self.client = client
        self.controls = controls
        self.cookies = SimpleCookie()

    def request(self, path, data=None, redirect=False, raw=False):
        if not path.startswith('/admin/') or '..' in path.split('?')[0].split('/') or '#' in path:
            raise Problem('后台路径无效')
        conn = None
        try:
            conn, _, _ = self.client.connect()
            conn.sock.settimeout(10)
            headers = {'Cookie': '; '.join(c.OutputString().split(';')[0] for c in self.cookies.values())}
            if data is not None:
                headers['Content-Type'] = 'application/x-www-form-urlencoded'
                data = urlencode(data, doseq=True)
            conn.request('POST' if data is not None else 'GET', path, data, headers)
            with conn.getresponse() as response:
                for key, item in response.getheaders():
                    if key.lower() == 'set-cookie':
                        self.cookies.load(item)
                login_redirect = response.status in (301, 302, 303, 307, 308) and urlsplit(
                    response.getheader('Location', '')).path.rstrip('/').endswith('/login')
                if self.controls and (response.status in (401, 403) or login_redirect):
                    raise operations_cache.access_denied()
                if response.status in (302, 303) and redirect:
                    if login_redirect:
                        raise Problem('邮局后台会话失效', 502)
                    return None
                if response.status == 404 and re.fullmatch(r'/admin/box/[^/]+/app-passwords(?:/new|/\d+/delete)?', urlsplit(path).path):
                    raise PasswordPageMissing(tr(
                        'Poste.io 应用密码页面返回 HTTP 404。请在原生后台核对运行版本（2.5.29 起支持）、邮箱和应用密码入口，并检查反向代理是否转发 /admin/box/。如已提交操作，请先核对结果。WebMail 可改用邮箱密码。',
                        'Poste.io app passwords returned HTTP 404. Check the running version (2.5.29 or later), mailbox and app password page in the native admin panel. Check proxy forwarding for /admin/box/. Verify any submitted changes before retrying. WebMail can use the mailbox password.'), 409)
                if response.status != 200:
                    if self.controls:
                        raise operations_cache.control_error('http', response.status)
                    raise Problem(f'邮局后台返回 HTTP {response.status}，请检查版本及权限', 502)
                body = response.read(3000001)
                if len(body) > 3000000:
                    if self.controls:
                        raise operations_cache.control_error('limit')
                    raise Problem('邮局响应过大，请缩小查询范围', 502)
                if self.controls and getattr(response, 'length', None):
                    raise operations_cache.control_error('transport')
                if raw and (not self.controls or not body.lstrip().startswith(b'<')):
                    return json.loads(body)
                html = BeautifulSoup(body, 'html.parser', from_encoding='utf-8')
                if self.controls and (path != '/admin/login' or data is not None) and html.select_one('form input[type=password]'):
                    raise operations_cache.access_denied()
                if raw or self.controls and data is None and not redirect and html.select_one('.alert-danger,.invalid-feedback'):
                    if self.controls:
                        raise operations_cache.control_error('format')
                    raise Problem('连接邮局后台失败或响应格式不兼容', 502)
                if redirect or html.select_one('.alert-danger,.invalid-feedback'):
                    raise Problem('邮局未接受操作，请检查权限、参数及邮局版本', 422)
                return html
        except (OSError, HTTPException) as exc:
            if self.controls:
                raise operations_cache.control_error('transport') from exc
            raise Problem('连接邮局后台失败或响应格式不兼容', 502) from exc
        except ValueError as exc:
            if self.controls:
                raise operations_cache.control_error('format') from exc
            raise Problem('连接邮局后台失败或响应格式不兼容', 502) from exc
        finally:
            if conn:
                conn.close()

    @staticmethod
    def token(html, name='_token'):
        element = html.find('input', attrs={'name': name, 'type': 'hidden'})
        if not element or not element.get('value'):
            raise Problem('无法确认邮局表单，当前版本可能不兼容', 502)
        return element['value']

    def __enter__(self):
        path = '/admin/login'
        html = self.request(path)
        try:
            token = self.token(html, '_csrf_token')
        except Problem as exc:
            if self.controls:
                raise operations_cache.control_error('format') from exc
            raise
        self.request(path, dict(email=self.client.auth[0], password=self.client.auth[1], _csrf_token=token), redirect=True)
        return self

    def __exit__(self, *args):
        with suppress(Problem):
            self.request('/admin/logout', redirect=True)
        self.cookies.clear()

    def submit(self, path, data, back):
        self.request(path, data, redirect=True)
        return self.request(back)


def settings(db):
    return dict(refresh=int(value(db, 'refresh') or 60), sync=int(value(db, 'sync') or 300))


def audit(action, target=''):
    with Session.begin() as db:
        log(db, g.ip, action, target)


def integer(key, low, high):
    n = g.body.get(key)
    if type(n) is not int or not low <= n <= high:
        raise Problem(f'数值应为 {low} 至 {high} 的整数')
    return n


def can_receive(item):
    return bool({'read', 'full', 'imap'} & set(re.findall(r'[a-z]+', item['permissions'].lower())))


def password_list(html, path):
    items = []
    for row in html.select('tbody tr'):
        fields = [v.get_text(' ', strip=True) for v in row.select('th,td')]
        link = row.select_one('a[href*="/delete?"]')
        if len(fields) < 5 or not link:
            continue
        match = re.fullmatch(re.escape(path) + r'/(\d+)/delete', urlsplit(link['href']).path)
        if not match or urlsplit(link['href']).netloc or urlsplit(link['href']).scheme:
            raise Problem('无法确认邮局表单，当前版本可能不兼容', 502)
        items.append(dict(id=match[1], name=fields[0], permissions=fields[1], created=fields[2], used=fields[3]))
    if not items:
        Admin.token(html)
    return items


def admin_link(html, path, params=None):
    for a in html.select('a[href]'):
        url = urlsplit(a['href'])
        if url.path != path or url.netloc or url.scheme:
            continue
        query = parse_qs(url.query)
        if all(query.get(k) == [v] for k, v in (params or {}).items()) and query.get('_token'):
            return path + '?' + urlencode(dict(params or {}, _token=query['_token'][0]))
    raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)


def _complete(ok):
    if not ok:
        raise Problem('邮局响应不完整，请刷新重试', 502)


def quarantine_rows():
    def batch(day, offset):
        result = collect('quarantine', day=day, page=offset // 50 + 1, size=50, query='', offset=offset)
        _complete(isinstance(result, dict) and isinstance(result.get('days'), list)
                  and isinstance(result.get('items'), list) and type(result.get('more')) is bool
                  and result.get('errors') == 0 and type(result.get('total')) is int)
        return result

    first = batch('', 0)
    days = first['days']
    _complete(all(isinstance(d, str) and re.fullmatch('[0-9]{8}', d) for d in days)
              and len(days) == len(set(days)) and first.get('day') == max(days, default=''))
    if not days:
        _complete(not first['items'] and not first['more'] and first['total'] == 0)
    rows = []
    for day in days:
        part = first if day == first['day'] else batch(day, 0)
        total, offset = part['total'], 0
        while True:
            items = part['items']
            _complete(part.get('day') == day and part['days'] == days and part['total'] == total
                      and len(items) == min(50, total - offset))
            for row in items:
                _complete(isinstance(row, dict) and row.get('kind') == 'quarantine' and row.get('day') == day
                          and isinstance(row.get('file'), str) and re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', row['file']))
            rows.extend(items)
            offset += len(items)
            _complete(part['more'] == (offset < total) and part.get('next', offset) == offset)
            if not part['more']:
                break
            part = batch(day, offset)
    return rows, days


def queue(admin):
    rows = []
    for kind, port in [('smtp', 11380), ('submission', 11381)]:
        base = f'/admin/haraka/{port}/queue/'
        data = admin.request(base + 'list', raw=True)
        info = admin.request(base + 'inspect', raw=True)
        if not isinstance(data, list) or not isinstance(info, dict):
            raise Problem('邮局队列响应格式不兼容', 502)
        retries = info.get('temp_fail_queue', [])
        _complete(isinstance(retries, list) and all(isinstance(v, dict) and isinstance(v.get('id'), (str, int)) for v in retries))
        times = {v['id']: v.get('fire_time') for v in retries}
        for v in data:
            _complete(isinstance(v, dict))
            file = v.get('file', '')
            if not isinstance(file, str) or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', file):
                raise Problem('队列包含无法识别的项目', 502)
            rows.append(dict(file=file, kind=kind, uid=v.get('uuid'), sender=v.get('from'), recipients=v.get('to'),
                             queued=v.get('queue_time'), retry=times.get(file), attempt=v.get('last_attempt'),
                             domain=v.get('domain')))
    return sorted(rows, key=lambda row: (row['queued'] or 0, row['kind'], row['file']))


LISTS = {'manual': 'blacklist', 'auto': 'blacklist-automatic', 'karma': 'karma'}
_LIST_PAGES = 100
_LIST_SECONDS = 30
_EMPTY_LIST = re.compile(r'(?:no (?:items|records|results|entries|data|bans|blocked IP addresses|matching records)(?: found)?|nothing found)[.!]?', re.I)
_ID_HEADERS = {'ip', 'ip address', 'ip/network', 'ip/síť', 'identifier', 'guard.ip', 'guard.selector'}
_LIST_HEADERS = {
    'manual': ({'priority', 'priorita', 'guard.priority.label'}, {'hits', 'zásahy', 'guard.hits'},
               {'last seen', 'last hit', 'guard.last_seen'}, {'description', 'comment', 'popis', 'guard.comment'}),
    'auto': ({'hits', 'zásahy', 'guard.hits'}, {'last seen', 'last hit', 'guard.last_seen'},
             {'expires', 'expiration', 'expiry', 'expirace', 'guard.expiration'}),
    'karma': ({'connections', 'spojení', 'guard.connections'}, {'good', 'dobré', 'guard.good'},
              {'bad', 'špatné', 'guard.bad'}, {'expires', 'expiration', 'expiry', 'expirace', 'guard.expiration'}),
}
_ACTION_HEADERS = {'', 'action', 'actions'}
_COMMENT_HEADERS = {'description', 'comment', 'popis', 'guard.comment'}


def _list_identity(value, kind):
    if len(value) > 80 or '%' in value:
        raise ValueError()
    if kind == 'manual' and re.fullmatch(r'AS[1-9][0-9]{0,9}', value, re.I) and int(value[2:]) <= 4294967295:
        return value.upper()
    if '/' in value and kind != 'karma':
        if not re.fullmatch(r'.+/[0-9]{1,3}', value):
            raise ValueError()
        return str(ipaddress.ip_network(value, strict=True))
    ip = ipaddress.ip_address(value)
    return str(ip) if kind == 'karma' else f'{ip}/{ip.max_prefixlen}'


def _list_identifier(cell, kind):
    ip = cell.select_one('.ip-info .ip, .ip')
    rich = cell.select_one('.ip-info')
    text = (ip or rich or cell).get_text(' ', strip=True)
    if ip is None and rich is not None:
        text = text.partition(',')[0].strip()
    _list_identity(text, kind)
    return text


def _list_table(table, kind):
    columns = len(_LIST_HEADERS[kind]) + 1
    headers = table.select(':scope > thead > tr > th, :scope > thead > tr > td')
    body = table.select(':scope > tbody > tr, :scope > tr')
    if not headers and body:
        fields = body[0].find_all(['td', 'th'], recursive=False)
        if fields and all(cell.name == 'th' for cell in fields):
            headers, body = fields, body[1:]
    labels = [' '.join(cell.stripped_strings).casefold() for cell in headers]
    matches = bool(labels and labels[0] in _ID_HEADERS and len(labels) >= columns and all(
        title in expected for title, expected in zip(labels[1:columns], _LIST_HEADERS[kind])))
    extra = labels[columns:]
    action = bool(extra and extra[-1] in _ACTION_HEADERS)
    if action:
        extra = extra[:-1]
    valid_headers = not extra or kind == 'auto' and len(extra) == 1 and extra[0] in _COMMENT_HEADERS
    result, empty, has_identity = [], False, False
    for row in body:
        fields = row.find_all(['th', 'td'], recursive=False)
        if len(fields) == 1 and _EMPTY_LIST.fullmatch(fields[0].get_text(' ', strip=True)) and matches:
            if empty or result or fields[0].get('colspan') != str(len(headers)):
                raise operations_cache.control_error('format')
            empty = True
            continue
        identifier = None
        if fields:
            with suppress(ValueError):
                identifier = _list_identifier(fields[0], kind)
        has_identity |= identifier is not None
        if (not identifier or empty or not columns <= len(fields) <= columns + (2 if kind == 'auto' else 1)
                or any(cell.has_attr('colspan') or cell.has_attr('rowspan') for cell in fields)
                or matches and (not valid_headers or len(headers) != len(fields))):
            if matches or has_identity or result:
                raise operations_cache.control_error('format')
            continue
        if headers and not matches:
            return None
        cells = [identifier, *(cell.get_text(' ', strip=True) for cell in fields[1:])]
        counters = 3 if kind == 'karma' else 2 if kind == 'manual' else 1
        if not headers and not all(re.fullmatch(r'[+\-−]?\d+(?:[.,\s]\d+)*', value) for value in cells[1:counters + 1]):
            raise operations_cache.control_error('format')
        if kind == 'auto' and len(fields) == 5 and (action or fields[-1].find('a')):
            cells.pop()
        if len(cells) < 5:
            cells.append('')
        expires = fields[3 if kind == 'auto' else 4].select_one('abbr[title], time[datetime]') if kind != 'manual' else None
        if expires:
            title = expires.get('datetime', expires.get('title', '')).strip()
            if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?: ?(?:Z|UTC|GMT|[+-][0-9]{2}:?[0-9]{2}))?', title):
                cells[3 if kind == 'auto' else 4] = title
        mode = '0' if fields[0].select_one('.fa-ban') else '1' if fields[0].select_one('.fa-flag-o') else '2' if fields[0].select_one('.fa-minus') else ''
        result.append(dict(cells=cells[:5], mode=mode))
    if matches and not valid_headers or result and len(result) != len(body):
        raise operations_cache.control_error('format')
    return result if matches or result else None


def _list_rows(html, kind):
    section = html.select_one('#result')
    tables = (section or html).select('table')
    candidates = [rows for table in tables if (rows := _list_table(table, kind)) is not None]
    if len(candidates) == 1:
        return candidates[0]
    if section and not tables and kind != 'manual':
        active = html.select_one('.nav-tabs .active a[href], .nav-tabs a.active[href]')
        if active and active['href'] == '/admin/' + LISTS[kind]:
            content = [node for node in section.find_all(recursive=False) if node.name != 'nav' or not node.select_one('.pagination')]
            direct = [text.strip() for text in section.find_all(string=True, recursive=False) if text.strip()]
            if not content and _EMPTY_LIST.fullmatch(' '.join(direct)):
                return []
            if not direct and len(content) == 1 and set(content[0].get('class', ())) & {'alert', 'empty', 'no-results'}:
                if _EMPTY_LIST.fullmatch(content[0].get_text(' ', strip=True)) and not content[0].select_one('form, script'):
                    return []
    raise operations_cache.control_error('format')


def _list_url(admin, current, href):
    if not href or href.startswith('///') or '#' in href or '\\' in href or any(ord(c) <= 32 or ord(c) == 127 for c in href):
        return None
    try:
        link = urlsplit(href)
        if '..' in link.path.split('/') or '%' in link.path:
            return None
        if link.netloc or link.scheme:
            origin = getattr(getattr(admin, 'client', None), 'endpoint', None)
            if not origin or (link.scheme or origin.scheme) != origin.scheme or link.username is not None or link.password is not None:
                return None
            link_port = 443 if link.port is None else link.port
            if link.hostname != origin.hostname or link_port != (origin.port or 443):
                return None
        return urlsplit(urljoin(current, href))
    except ValueError:
        return None


def _list_pager(admin, html, base, path, page, query):
    pages = {}
    links = html.select('.pagination a, a[rel~=next], link[rel~=next]')
    if not links:
        for link in html.select('a[href]'):
            if not re.fullmatch(r'[1-9][0-9]{0,4}', link.get_text(' ', strip=True)):
                continue
            target = _list_url(admin, path, link['href'])
            if target and (target.path.startswith(base + '/') or target.path.rstrip('/') == base and target.query):
                links.append(link)
    for link in links:
        if link.select_one('.fa-ellipsis-h') or 'dropdown-toggle' in link.get('class', ()):
            continue
        if link.get('aria-disabled') == 'true' or 'disabled' in link.get('class', ()) or link.find_parent('li', class_='disabled'):
            continue
        forward = ('next' in link.get('rel', ()) or link.get('id') == 'next' or link.select_one('.fa-angle-right')
                   or link.get_text(' ', strip=True).casefold() in {'next', 'next page', 'pager.next', 'další', '下一页'})
        href = link.get('href', '')
        if not forward and href in ('', '#'):
            continue
        url = _list_url(admin, path, href)
        if url is None:
            raise operations_cache.control_error('pagination')
        match = re.fullmatch(re.escape(base) + r'/([1-9][0-9]{0,4})/?', url.path)
        try:
            params = parse_qs(url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
        except ValueError as exc:
            raise operations_cache.control_error('pagination') from exc
        number = params.pop('page', None)
        if params.pop('query', ['']) != [query] or params:
            raise operations_cache.control_error('pagination')
        if match and number is None:
            native, source = int(match[1]), 'path'
        elif url.path.rstrip('/') == base and number is None:
            native, source = 1, 'path'
        elif url.path.rstrip('/') == base and len(number or ()) == 1 and re.fullmatch(r'[1-9][0-9]{0,4}', number[0]):
            native, source = int(number[0]), 'query'
        else:
            raise operations_cache.control_error('pagination')
        if native > 10000 or forward and native != page + 1:
            raise operations_cache.control_error('pagination')
        if native in pages and pages[native] != source and native != 1:
            raise operations_cache.control_error('pagination')
        pages[native] = source
    last = max(page, *pages) if pages else page
    if last > page and page + 1 not in pages:
        raise operations_cache.control_error('pagination')
    return pages, last


def list_page(admin, kind, page, query='', source='path'):
    if kind not in LISTS or not 1 <= page <= 10000 or len(query) > 200 or source not in ('path', 'query'):
        raise Problem('筛选条件无效')
    base = '/admin/' + LISTS[kind]
    params = {'query': query} if query else {}
    if page > 1 and source == 'query':
        params['page'] = page
    path = base + (f'/{page}' if page > 1 and source == 'path' else '')
    html = admin.request(path + ('?' + urlencode(params) if params else ''))
    rows = _list_rows(html, kind)
    pages, last = _list_pager(admin, html, base, path, page, query)
    return dict(items=rows, nextSource=pages.get(page + 1), previous=page - 1 in pages, last=last), html


def control_rows(web, kind):
    if kind == 'queue':
        return queue(web), []
    items, seen, last, source = [], set(), 1, 'path'
    width = None
    stop = time.monotonic() + _LIST_SECONDS
    for native in range(1, _LIST_PAGES + 1):
        if time.monotonic() >= stop:
            break
        batch, _ = list_page(web, kind, native, source=source)
        last = max(last, batch['last'])
        next_source, rows = batch['nextSource'], batch['items']
        if not next_source and native < last or not rows and (next_source or (
                native > 1 and (kind == 'manual' or not batch['previous']))):
            raise operations_cache.control_error('pagination')
        if kind == 'manual':
            width = len(rows) if width is None else width
            if len(rows) > width or next_source and len(rows) != width:
                raise operations_cache.control_error('pagination')
        if len(items) + len(rows) > 10000:
            break
        for row in rows:
            key = _list_identity(row['cells'][0], kind)
            if key in seen:
                raise operations_cache.control_error('pagination')
            seen.add(key)
            items.append(dict(row, sourcePage=native, sourceType=source))
        if not next_source:
            return items, []
        source = next_source
    if kind == 'karma' and items:
        return items, {'partialPages': items[-1]['sourcePage']}
    raise operations_cache.control_error('limit')


def _find_karma(web, identifier):
    identity = _list_identity(identifier, 'karma')
    source, last = 'path', 1
    stop = time.monotonic() + _LIST_SECONDS
    for page in range(1, _LIST_PAGES + 1):
        if time.monotonic() >= stop:
            break
        batch, html = list_page(web, 'karma', page, query=identifier, source=source)
        last = max(last, batch['last'])
        for row in batch['items']:
            native = row['cells'][0]
            if _list_identity(native, 'karma') == identity:
                return native, html
        source = batch['nextSource']
        if not source:
            if page < last:
                raise operations_cache.control_error('pagination')
            return None
        if not batch['items']:
            raise operations_cache.control_error('pagination')
    raise operations_cache.control_error('limit')


def _remove_karma(web, identifier, invalidate):
    record = _find_karma(web, identifier)
    if not record:
        invalidate(removed=identifier)
        return
    native, html = record
    link = admin_link(html.select_one('#result') or html, f'/admin/karma/{native}/delete')
    invalidate()
    web.request(link, redirect=True)
    if _find_karma(web, identifier):
        raise Problem(tr('邮局未确认删除信誉记录，请刷新核对。', 'Poste.io did not confirm removal of the reputation record. Refresh to verify.'), 409)
    invalidate(removed=identifier)
    audit('删除 SMTP 信誉记录', native)


def _manual_entry(web, identifier):
    rows, _ = control_rows(web, 'manual')
    return next((row for row in rows if _list_identity(row['cells'][0], 'manual') == identifier), None)


def _add_karma_to_smtp(web, identifier, mode, comment, priority, invalidate):
    ident = network(identifier)
    form = web.request('/admin/blacklist/edit').select_one('form[action="/admin/blacklist/update"][method=post]')
    if not form:
        raise operations_cache.control_error('format')
    data = dict(identifier=ident, block=mode, comment=comment, priority=priority, _token=web.token(form))
    if _manual_entry(web, ident):
        raise Problem(tr('该 IP 已在 SMTP 名单中。请前往 SMTP 黑白名单查看或编辑现有条目。',
                         'This IP already has an SMTP list entry. Open the SMTP blocklist and allowlist to view or edit it.'), 409)
    invalidate()
    web.request('/admin/blacklist/update', data, redirect=True)
    entry = _manual_entry(web, ident)
    if not entry or entry['mode'] != mode or entry['cells'][1] != str(priority) or entry['cells'][4] != comment:
        raise Problem(tr('邮局未确认保存 SMTP 名单，请刷新核对。', 'Poste.io did not confirm the saved SMTP entry. Refresh to verify.'), 409)
    audit('保存 SMTP 名单', ident + ' · ' + mode)


def _list_remove_link(admin, html, kind, identifier):
    path = '/admin/' + LISTS[kind] + '/delete'
    try:
        identity = _list_identity(identifier, kind)
    except ValueError as exc:
        raise Problem('请填写有效的 IP、CIDR 网段或 AS 编号') from exc
    keys = ('identifier', 'ip') if kind == 'auto' else ('identifier',)
    targets = set()
    for anchor in (html.select_one('#result') or html).select('table a[href]'):
        target = _list_url(admin, path, anchor['href'])
        if not target or target.path != path:
            continue
        try:
            row = anchor.find_parent('tr')
            first = row.find(['th', 'td'], recursive=False) if row else None
            if not first or _list_identifier(first, kind) != identifier:
                continue
            params = parse_qs(target.query, strict_parsing=True, max_num_fields=2, keep_blank_values=True)
            token, = params.pop('_token')
            (key, values), = params.items()
            value, = values
            if key in keys and token and _list_identity(value, kind) == identity:
                targets.add(path + '?' + urlencode({key: value, '_token': token}))
        except (KeyError, ValueError):
            continue
    if len(targets) != 1:
        raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)
    return targets.pop()


def load_controls(poste, kind):
    if kind == 'quarantine':
        return quarantine_rows()
    with Admin(poste(), controls=True) as web:
        return control_rows(web, kind)


def network(text):
    if re.fullmatch('AS[1-9][0-9]{0,9}', text) and int(text[2:]) <= 4294967295:
        return text
    try:
        net = ipaddress.ip_network(text, strict=True)
        if '%' in text or not net.prefixlen:
            raise ValueError()
        return str(net)
    except ValueError as exc:
        raise Problem('请填写有效的 IP、CIDR 网段或 AS 编号') from exc


def invalidate_password(client, email):
    server = client.endpoint.geturl()
    if g.webmail_enabled:
        import webmail
        webmail.invalidate_site(server, email)
    with Session.begin() as db:
        login = db.get(models().MailLogin, digest(server + '\n' + email))
        if login:
            login.secret = ''
            if login.mode == 'password':
                login.automatic = 0


def reset_password(client, email, lock):
    protected = tr('管理员密码请在原邮局管理。', 'Manage administrator passwords in Poste.io.')
    path = 'boxes/' + quote(email)
    with lock:
        if email == g.admin.lower():
            return dict(email=email, error=protected, code=403)
        try:
            row = client.call(path)
        except Problem:
            row = {}
        if row.get('super_admin') or row.get('domain_admin'):
            return dict(email=email, error=protected, code=403)
        if (row.get('address') or '').lower() != email or row.get('super_admin') is not False or row.get('domain_admin') is not False:
            return dict(email=email, error=tr('无法核实邮箱及角色，已跳过。', 'Could not verify the mailbox and role. Skipped.'), code=409)
        password = generate_password()
        try:
            client.call(path, 'PATCH', {'passwordPlaintext': password})
        except (Problem, OSError, HTTPException) as exc:
            if isinstance(exc, Problem) and exc.code == 422:
                return dict(email=email, error=tr('邮局拒绝重置，请检查密码策略。', 'Reset rejected. Check the password policy.'), code=422)
            result = dict(email=email, unknown=True, code=502,
                          error=tr('重置结果未确认，请核查后再操作。', 'Reset unconfirmed. Verify before taking further action.'))
        else:
            result = dict(email=email, password=password)
        try:
            invalidate_password(client, email)
            audit('重置邮箱密码' if 'password' in result else '重置邮箱密码未确认', email)
        except Exception:
            result['warning'] = tr('请核查旧登录凭据、会话和审计记录。', 'Check saved credentials, sessions and the audit log.')
        return result


def register(app, poste, field, flag, fresh, lock):
    import collector_hub

    @app.errorhandler(operations_cache.ControlError)
    def control_failure(error):
        body = dict(error=error.message, errorKind=error.issue)
        if error.status:
            body['upstreamStatus'] = error.status
        return body, error.code

    @app.get('/api/collector')
    def collector_status():
        source = mode()
        status = collector_hub.status(g.site, source)
        status.update(source=source, localAvailable=bool(configured_path('local')), sshAvailable=bool(configured_path('ssh')))
        if source in ('ssh', 'local'):
            try:
                status['folders'] = collect('status')
            except Problem as exc:
                status['error'] = exc.message
        if 'error' in status:
            status['error'] = translate(status['error'])
        return status

    @app.post('/api/collector/source')
    def collector_source():
        from store import CollectorPair, module_settings, site_list
        fresh()
        source = field('source', 8)
        if set(g.body) != {'source', 'confirm'} or not flag('confirm') or source not in ('off', 'local', 'ssh'):
            raise Problem(tr('请确认采集源属于当前邮局。', 'Confirm the source belongs to this mail server.'))
        with lock, collector_hub.gate, Session.begin() as db:
            if db.get(CollectorPair, g.site):
                raise Problem(tr('请先解除采集端绑定。', 'Unpair the collector first.'), 409)
            token = ''
            if source != 'off':
                if not module_settings(db)[0]['collectorEnabled']:
                    raise Problem('采集器已关闭', 403)
                token = binding(db, source)
                if not token:
                    raise Problem(tr('服务器端未配置此来源的绝对路径。', 'Configure an absolute path on the server first.'), 409)
                path = source_path(source)
                for site in site_list(db):
                    if site['id'] != g.site:
                        with using_site(site['id']):
                            saved = value(db, 'collector_source')
                            if saved.startswith(source + ':') and path == source_path(source) and binding(db, source) == saved:
                                raise Problem(tr('此采集源已绑定其他邮局。', 'This source belongs to another server.'), 409)
            save(db, 'collector_source', token)
            log(db, g.ip, '设置采集源', g.site + ' · ' + source)
        return dict(ok=True, source=source)

    @app.post('/api/collector/pair')
    def collector_pair():
        fresh()
        if set(g.body) != {'fingerprint'}:
            raise Problem('请指定采集端证书指纹')
        with lock:
            collector_hub.pair(g.site, field('fingerprint', 192, strip=False), g.ip)
        return dict(ok=True)

    @app.post('/api/preferences')
    def preferences():
        refresh, sync = integer('refresh', 0, 3600), integer('sync', 0, 86400)
        if 0 < refresh < 15 or 0 < sync < 60:
            raise Problem('监控至少间隔 15 秒，邮局同步至少间隔 60 秒；0 表示手动')
        with Session.begin() as db:
            for k, v in dict(refresh=refresh, sync=sync).items():
                save(db, k, str(v))
            log(db, g.ip, '更新运行设置')
            return settings(db)

    @app.post('/api/account')
    def account():
        action = field('action')
        if action in ('reset', 'resetBatch'):
            if not flag('confirm'):
                raise Problem(tr('请确认重置密码。', 'Confirm the password reset.'))
            fresh()
            raw = [field('email')] if action == 'reset' else g.body.get('emails')
            if not isinstance(raw, list) or not 1 <= len(raw) <= 4 or not all(isinstance(s, str) for s in raw):
                raise Problem(tr('每组应包含 1 至 4 个邮箱。', 'Supply 1 to 4 mailboxes per group.'))
            emails = [address(s.strip()) for s in raw]
            if len(set(emails)) != len(emails):
                raise Problem(tr('邮箱地址重复。', 'Duplicate mailbox address.'))
            c = poste()
            results = []
            for email in emails:
                item = reset_password(c, email, lock)
                results.append(item)
                if item.get('unknown') or item.get('warning'):
                    break
            if action == 'reset':
                return item, item.get('code', 200)
            return dict(results=results)
        email = address(field('email'))
        c = poste()
        path = 'boxes/' + quote(email)
        row = c.call(path)
        if action == 'quota':
            limit = integer('limit', 0, 2147483647)
            c.call(path + '/quota', 'PATCH', {'storageLimit': limit})
            if row.get('disabled'):
                audit('提交停用邮箱配额', f'{email} · {limit} MB')
                return dict(ok=True, verified=False, limit=limit)
            for delay in (0, 0.2, 0.6):
                if delay:
                    time.sleep(delay)
                actual = c.call(path + '/quota').get('storage_limit')
                if str(actual) == str(limit):
                    audit('更新存储配额', f'{email} · {limit} MB')
                    return dict(ok=True, verified=True, limit=limit)
            raise Problem(tr(f'已提交 {limit} MB，邮局当前返回 {actual} MB，请检查邮箱状态。',
                             f'Requested {limit} MB, but Poste.io reports {actual} MB. Check the mailbox status.'), 409)
        if email == g.admin or row.get('super_admin'):
            raise Problem('管理员的账号与密码请在原邮局管理', 403)
        if action != 'edit':
            raise Problem('未知账号操作')
        data = {'name': field('name', 100)}
        if not {'discard', 'copyToSent', 'strictFromDisabled'}.issubset(g.body):
            raise Problem('账号设置不完整')
        if flag('discard') or flag('strictFromDisabled'):
            fresh()
        url = '/admin/box/' + email + '/edit'
        with Admin(c) as web:
            form = web.request(url)
            data['_token'] = web.token(form)
            for k in ('disabled', 'domainAdmin', 'discard', 'copyToSent', 'strictFromDisabled'):
                el = form.find('input', attrs={'name': k})
                if not el:
                    raise Problem('邮局账号表单不匹配', 502)
                if not el.has_attr('disabled') and (el.has_attr('checked') if k in ('disabled', 'domainAdmin') else flag(k)):
                    data[k] = '1'
            web.submit(url, data, url)
        updated = c.call(path)
        if any(bool(updated.get(a)) != flag(b) for a, b in [('discard', 'discard'), ('copy_to_sent', 'copyToSent'), ('strict_from_disabled', 'strictFromDisabled')]):
            raise Problem('部分设置未生效，请重新读取账号资料', 409)
        audit('更新邮箱资料与收发策略', email)
        return dict(ok=True)

    @app.post('/api/app-passwords')
    def passwords():
        email, action = address(field('email')), field('action')
        path = '/admin/box/' + email + '/app-passwords'
        import app_metadata
        if action == 'list':
            return app_metadata.read(email)
        if action not in ('refresh', 'new', 'revoke'):
            raise Problem('未知应用密码操作')
        if action == 'refresh':
            app_metadata.reserve_refresh(email)
        else:
            fresh()
        c = poste()
        box = c.call('boxes/' + quote(email))
        if box.get('address', '').lower() != email or (box.get('super_admin') and email != g.admin):
            raise Problem('请使用对应管理员身份操作', 403)
        with lock, Admin(c) as web:
            doc, result = app_metadata.live_list(web, email)
            if action == 'refresh':
                return result
            original = result['items']
            if action == 'new':
                name = field('name', 100)
                scopes = [k for k in ('read', 'write') if flag(k)]
                if not name or not name.isprintable() or not scopes or any(p['name'] == name for p in original):
                    raise Problem('请输入不同的名称并选择读取或发送权限')
                if 'read' in scopes and any(map(can_receive, original)) and not flag('confirmMultiple'):
                    raise Problem(tr('多个收信应用密码可能导致 IMAP 无法认证，请核对现有客户端并确认。',
                                     'Multiple read-enabled app passwords can break IMAP authentication. Review the clients and confirm.'), 409)
                secret = generate_password()
                data = {'_token': web.token(doc), 'name': name, 'password': secret, 'scopes[]': scopes}
                if 'write' in scopes and flag('copy'):
                    data['copyToSent'] = '1'
                app_metadata.store(email, None, error='pending')
                updated = web.submit(path + '/new', data, path)
                items = password_list(updated, path)
                result = app_metadata.observed(email, items)
                if not any(i['name'] == name for i in items):
                    raise Problem('邮局未确认创建应用密码，请检查策略', 422)
                if g.webmail_enabled and name == 'WebMail' and len(scopes) == 2:
                    from mail_access import remember
                    remember(c, email, next(i['id'] for i in items if i['name'] == name), secret)
                audit('创建应用密码', email + ' · ' + name)
                return dict(result, password=secret)
            uid = field('id', 20)
            expected = field('name') if 'name' in g.body else None
            if not any(p['id'] == uid and (expected is None or p['name'] == expected) for p in original):
                raise Problem('应用密码已变更', 409)
            link = admin_link(doc, f'{path}/{uid}/delete')
            app_metadata.store(email, None, error='pending')
            web.request(link, redirect=True)
            items = password_list(web.request(path), path)
            result = app_metadata.observed(email, items)
            if any(p['id'] == uid for p in items):
                raise Problem('邮局未确认撤销', 409)
            if any(p['id'] == uid and p['name'] == 'WebMail' for p in original):
                if g.webmail_enabled:
                    from mail_access import forget
                    forget(c, email, uid)
                else:
                    with Session.begin() as db:
                        key = digest(c.endpoint.geturl() + '\n' + email)
                        row = db.get(models().MailAccess, key)
                        if row and row.app_id == uid:
                            db.delete(row)
                            login = db.get(models().MailLogin, key)
                            if login and login.mode == 'app':
                                login.automatic = 0
            audit('撤销应用密码', email)
            return result

    @app.post('/api/smtp-list')
    def smtp_list():
        kind, action, query = field('kind'), field('action'), field('query', 200)
        page = integer('page', 1, 10000)
        if kind not in LISTS:
            raise Problem('筛选条件无效')
        if action == 'list':
            size = page_size(g.body.get('size', 20))
            return operations_cache.page(kind, lambda: load_controls(poste, kind), page, size, query, refresh=flag('refresh'))
        if kind == 'karma':
            identifier = field('identifier', 80)
            try:
                _list_identity(identifier, kind)
            except ValueError as exc:
                raise Problem(tr('请填写有效的 IP 地址。', 'Enter a valid IP address.')) from exc
            if action == 'remove':
                if not flag('confirm'):
                    raise Problem(tr('请确认删除信誉记录。', 'Confirm deletion of the reputation record.'))
                fresh()
                with operations_cache.changing(kind) as invalidate, Admin(poste(), controls=True) as web:
                    _remove_karma(web, identifier, invalidate)
            elif action == 'add':
                mode, comment, priority = field('mode', 1), field('comment', 200), integer('priority', 0, 99999)
                if mode not in ('0', '1'):
                    raise Problem(tr('请选择 SMTP 黑名单或白名单。', 'Choose the SMTP blocklist or allowlist.'))
                fresh()
                with operations_cache.changing('manual') as invalidate, Admin(poste(), controls=True) as web:
                    _add_karma_to_smtp(web, identifier, mode, comment, priority, invalidate)
            else:
                raise Problem('不支持的名单操作')
            return dict(ok=True)
        fresh()
        with operations_cache.changing(kind) as invalidate, Admin(poste(), controls=True) as web:
            identifier = field('identifier', 80)
            if action == 'save' and kind == 'manual':
                ident = network(identifier)
                mode = field('mode', 1)
                if mode not in ('0', '1', '2'):
                    raise Problem('请选择名单类型')
                edit = web.request('/admin/blacklist/edit')
                body = dict(block=mode, identifier=ident, comment=field('comment', 200),
                            priority=integer('priority', 0, 99999), _token=web.token(edit))
                invalidate()
                web.request('/admin/blacklist/update', body, redirect=True)
                check = web.request('/admin/blacklist/edit?' + urlencode({'identifier': ident}))
                if not check.select_one(f'input[name=block][value="{mode}"][checked]'):
                    raise Problem('邮局未确认保存，请刷新核对', 409)
                audit('保存 SMTP 名单', ident + ' · ' + mode)
            elif action == 'remove' and kind in ('manual', 'auto'):
                source = integer('sourcePage', 1, 10000) if 'sourcePage' in g.body else 1
                batch, html = list_page(web, kind, source, source=field('sourceType', 5) or 'path')
                if not any(row['cells'][0] == identifier for row in batch['items']):
                    raise Problem('项目已变更或邮局未提供可用操作，请刷新列表', 409)
                link = _list_remove_link(web, html, kind, identifier)
                invalidate()
                web.request(link, redirect=True)
                audit('移除 SMTP 名单项', identifier)
            else:
                raise Problem('不支持的名单操作')
            return dict(ok=True)

    @app.post('/api/mail-ops')
    def mail_ops():
        kind, action = field('kind'), field('action')
        if kind not in ('smtp', 'submission', 'quarantine', 'queue'):
            raise Problem('未知邮件来源')
        if action == 'list':
            page = integer('page', 1, 100000) if 'page' in g.body else 1
            size = page_size(g.body.get('size', 20))
            query = field('query', 200)
            start = (page - 1) * size
            if kind == 'quarantine':
                offset = integer('offset', 0, 10000000) if 'offset' in g.body else start
                day = field('day')
                if day and not re.fullmatch('[0-9]{8}', day):
                    raise Problem('隔离日期无效')
                start_day, end_day = field('from'), field('to')
                if start_day or end_day:
                    from log_view import day as parse_day
                    if parse_day(start_day) > parse_day(end_day):
                        raise Problem('日期范围无效')
                return operations_cache.page(kind, quarantine_rows, page, size, query, day, offset,
                                             start_day.replace('-', ''), end_day.replace('-', ''), refresh=flag('refresh'))
            return operations_cache.page('queue', lambda: load_controls(poste, 'queue'), page, size, query, refresh=flag('refresh'))
        file, day = field('file', 255), field('day', 8)
        if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', file) or (kind == 'quarantine' and not re.fullmatch(r'\d{8}', day)):
            raise Problem('邮件标识无效')
        if action == 'preview' and kind != 'queue':
            result = collect('preview', kind=kind, day=day, file=file)
            audit('查看隔离邮件' if kind == 'quarantine' else '查看排队邮件', file)
            return result
        fresh()
        cache_kind = 'quarantine' if kind == 'quarantine' else 'queue'
        with operations_cache.changing(cache_kind) as invalidate, Admin(poste(), controls=True) as web:
            if kind == 'quarantine' and action in ('deliver', 'delete'):
                path = '/admin/quarantine/' + day
                doc = web.request(path)
                target = f'{path}/{file}/{action}'
                link = admin_link(doc, target)
                invalidate()
                web.request(link, redirect=True)
                for delay in (0, 0.25, 0.75, 1):
                    if delay:
                        time.sleep(delay)
                    updated = web.request(path)
                    if not any(urlsplit(a['href']).path == target for a in updated.select('a[href]')):
                        break
                else:
                    audit('隔离操作待确认', file)
                    raise Problem('邮局已收到请求，邮件仍在隔离区。请先核对投递日志，避免重复操作。', 409)
            elif kind in ('smtp', 'submission') and action in ('push', 'discard'):
                if not any(v['file'] == file and v['kind'] == kind for v in queue(web)):
                    raise Problem('队列已变化，请刷新', 409)
                port = 11380 if kind == 'smtp' else 11381
                invalidate()
                result = web.request(f'/admin/haraka/{port}/queue/{file}/{action}')
                if result.get_text(strip=True).upper() != 'OK':
                    raise Problem('邮局未接受队列操作', 409)
            else:
                raise Problem('未知邮件操作')
        audit({'push': '立即重试', 'discard': '丢弃队列邮件', 'deliver': '释放隔离邮件', 'delete': '删除隔离邮件'}[action], file)
        return dict(ok=True)
