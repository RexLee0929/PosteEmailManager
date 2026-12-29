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
                    raise Problem(f'邮局后台返回 HTTP {response.status}，请检查版本及权限', 502)
                body = response.read(3000001)
                if len(body) > 3000000:
                    raise Problem('邮局响应过大，请缩小查询范围', 502)
                if raw and (not self.controls or not body.lstrip().startswith(b'<')):
                    return json.loads(body)
                html = BeautifulSoup(body, 'html.parser', from_encoding='utf-8')
                if self.controls and (path != '/admin/login' or data is not None) and html.select_one('form input[type=password]'):
                    raise operations_cache.access_denied()
                if raw:
                    raise Problem('连接邮局后台失败或响应格式不兼容', 502)
                if redirect or html.select_one('.alert-danger,.invalid-feedback'):
                    raise Problem('邮局未接受操作，请检查权限、参数及邮局版本', 422)
                return html
        except (OSError, HTTPException, ValueError) as exc:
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
        token = self.token(self.request(path), '_csrf_token')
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


def _list_rows(html, kind):
    minimum = 4 if kind == 'auto' else 5
    candidates = []
    for table in html.select('table'):
        rows, empty = [], False
        headers = table.select(':scope > thead > tr > th, :scope > thead > tr > td')
        for row in table.select(':scope > tbody > tr, :scope > tr'):
            fields = row.find_all(['td', 'th'], recursive=False)
            if fields and all(cell.name == 'th' for cell in fields):
                headers.extend(fields)
                continue
            cells = [cell.get_text(' ', strip=True) for cell in fields]
            if len(cells) == 1 and fields[0].has_attr('colspan') and re.search(
                    r'\bno (?:items|records|results|entries|data|bans|matching records)\b|\bnothing found\b', cells[0], re.I):
                if rows or empty or (len(headers) < minimum and fields[0]['colspan'] not in {str(n) for n in range(minimum, 11)}):
                    break
                empty = True
                continue
            if empty or len(cells) < minimum or not cells[0]:
                break
            mode = '0' if row.select_one('.fa-ban') else '1' if row.select_one('.fa-flag-o') else '2' if row.select_one('.fa-minus') else ''
            rows.append(dict(cells=(cells + [''])[:5], mode=mode))
        else:
            if rows or empty or len(headers) >= minimum and table.find('tbody', recursive=False):
                candidates.append(rows)
    if len(candidates) != 1:
        raise Problem(tr('无法识别邮局名单表格，请检查原生后台中的名单页面。',
                         'Unable to identify the list table. Check the list page in the Poste.io admin panel.'), 502)
    return candidates[0]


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
    pages = {}
    expected_next = False
    for link in html.select('a[href], link[rel=next][href]'):
        href = link['href']
        if not href or href.startswith('#'):
            continue
        url = urlsplit(urljoin(path, href))
        if url.netloc or url.scheme:
            continue
        rel_next = 'next' in link.get('rel', ())
        match = re.fullmatch(base + r'/(\d{1,5})/?', url.path)
        number = parse_qs(url.query).get('page', [''])
        if match:
            pages[int(match[1])] = 'path'
        elif url.path.rstrip('/') == base and len(number) == 1 and re.fullmatch(r'\d{1,5}', number[0]):
            pages[int(number[0])] = 'query'
        elif rel_next:
            expected_next = True
    next_source = pages.get(page + 1)
    _complete(not expected_next and (next_source or max(pages, default=page) <= page))
    return dict(items=rows, nextSource=next_source, last=max(pages, default=page)), html


def control_rows(web, kind):
    if kind == 'queue':
        return queue(web), []
    items, seen, last, source = [], set(), 1, 'path'
    for native in range(1, 10001):
        batch, _ = list_page(web, kind, native, source=source)
        last = max(last, batch['last'])
        next_source = batch['nextSource']
        _complete(next_source or native >= last)
        rows = batch['items']
        if native == 1:
            width = len(rows)
        _complete((rows or (native == 1 and not next_source)) and len(rows) <= width
                  and (not next_source or len(rows) == width))
        for row in rows:
            key = row['cells'][0].casefold()
            _complete(key not in seen)
            seen.add(key)
            items.append(dict(row, sourcePage=native, sourceType=source))
        if not next_source:
            return items, []
        source = next_source
    raise Problem('邮局响应过大，请缩小查询范围', 502)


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
        fresh()
        with operations_cache.changing(kind) as invalidate, Admin(poste(), controls=True) as web:
            identifier = field('identifier', 80)
            ident = network(identifier)
            if action == 'save' and kind == 'manual':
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
                if kind == 'auto':
                    try:
                        ipaddress.ip_address(identifier)
                    except ValueError as exc:
                        raise Problem('自动名单仅支持单个 IP 地址') from exc
                source = integer('sourcePage', 1, 10000) if 'sourcePage' in g.body else 1
                _, html = list_page(web, kind, source, source=field('sourceType', 5) or 'path')
                path = '/admin/' + LISTS[kind] + '/delete'
                key = 'identifier' if kind == 'manual' else 'ip'
                try:
                    link = admin_link(html, path, {key: identifier})
                except Problem:
                    if kind == 'auto':
                        ident = str(ipaddress.ip_address(identifier))
                    link = admin_link(html, path, {key: ident})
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
