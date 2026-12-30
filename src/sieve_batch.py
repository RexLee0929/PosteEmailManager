import json
import re
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from flask import g, request

from language import tr, translate
from management import combine_scripts, combine_source
from poste import EMPTY_SIEVE, Problem, address, domain, render_script
from store import Session, cipher, digest, log


_token = re.compile(r'\s+|#[^\n]*|/\*.*?\*/|"(?:[^"\\\r\n]|\\["\\])*"|:?[a-zA-Z][a-zA-Z0-9_]*|[0-9]+[KkMmGg]?|[][(),;{}]', re.S)


class Summary:
    def __init__(self, script, english):
        self.english = english
        self.tokens = []
        pos = 0
        while pos < len(script):
            match = _token.match(script, pos)
            if not match or len(self.tokens) >= 4096:
                raise ValueError
            token = match.group()
            pos = match.end()
            if not token.isspace() and not token.startswith(('#', '/*')):
                self.tokens.append(token if token.startswith('"') else token.lower())
        self.tokens.reverse()

    def text(self, zh, en):
        return en if self.english else zh

    def take(self, value):
        if self.tokens and self.tokens[-1] == value:
            self.tokens.pop()
            return True
        return False

    def expect(self, value):
        if not self.take(value):
            raise ValueError

    def string(self):
        value = self.tokens.pop()
        if not value.startswith('"') or '${' in value:
            raise ValueError
        return json.loads(value)

    def values(self, join=', '):
        array = self.take('[')
        values = [self.string()]
        if array:
            while self.take(','):
                values.append(self.string())
            self.expect(']')
        text = join.join(json.dumps(v, ensure_ascii=False) for v in values)
        return '(' + text + ')' if len(values) > 1 and join != ', ' else text

    def test(self, depth):
        if depth > 16:
            raise ValueError
        name = self.tokens.pop()
        if name in ('allof', 'anyof'):
            self.expect('(')
            tests = [self.test(depth + 1)]
            while self.take(','):
                tests.append(self.test(depth + 1))
            self.expect(')')
            join = self.text(' 且 ', ' AND ') if name == 'allof' else self.text(' 或 ', ' OR ')
            return '(' + join.join(tests) + ')'
        if name == 'not':
            return self.text('非', 'NOT') + '(' + self.test(depth + 1) + ')'
        if name in ('true', 'false'):
            return self.text('恒真' if name == 'true' else '恒假', name)
        if name == 'exists':
            return self.text('存在邮件头 ', 'Headers present: ') + self.values(self.text(' 且 ', ' AND '))
        if name == 'size':
            op = {':over': '>', ':under': '<'}[self.tokens.pop()]
            size = self.tokens.pop()
            if not re.fullmatch('[0-9]+[kmg]?', size):
                raise ValueError
            return self.text('大小 ', 'Size ') + op + ' ' + size.upper() + 'B'
        kind = {'header': ('邮件头', 'Header'), 'address': ('地址', 'Address'), 'envelope': ('信封', 'Envelope'),
                'body': ('正文', 'Body'), 'hasflag': ('标记', 'Flag')}[name]
        labels = {':is': ('等于', 'is'), ':contains': ('包含', 'contains'), ':matches': ('通配匹配', 'glob'),
                  ':regex': ('正则匹配', 'regex')}
        parts = {':domain': ('域名', 'domain'), ':localpart': ('用户名', 'local part'), ':all': ('完整地址', 'full address')}
        mode = part = None
        while self.tokens[-1].startswith(':'):
            tag = self.tokens.pop()
            if tag in labels and not mode:
                mode = tag
            elif name in ('address', 'envelope') and tag in parts and not part:
                part = tag
            elif name == 'body' and tag in (':text', ':raw') and not part:
                part = tag
            else:
                raise ValueError
        fields = [self.text(*kind)]
        join = self.text(' 或 ', ' OR ')
        if name not in ('body', 'hasflag'):
            field = self.values(join)
            headers = {'"subject"': ('主题', 'Subject'), '"from"': ('发件人', 'From'), '"to"': ('收件人', 'To'),
                       '"cc"': ('抄送', 'Cc'), '"reply-to"': ('回复地址', 'Reply-To')}
            if name == 'header' and field.lower() in headers:
                fields = [self.text(*headers[field.lower()])]
            else:
                fields.append(field)
        if part:
            fields.append(self.text(*parts[part]) if part in parts else part)
        return self.text('', ' ').join([*fields, self.text(*labels[mode or ':is'])]) + ' ' + self.values(join)

    def action(self, name):
        simple = {'keep': ('保留邮件', 'Keep'), 'discard': ('丢弃邮件', 'Discard'), 'stop': ('停止后续规则', 'Stop processing')}
        flags = {'addflag': ('添加标记', 'Add flags'), 'setflag': ('设置标记', 'Set flags'), 'removeflag': ('移除标记', 'Remove flags')}
        if name in simple:
            return self.text(*simple[name])
        if name in flags:
            value = self.values()
            if value.lower() == r'"\\seen"' and name != 'setflag':
                return self.text('标为已读', 'Mark read') if name == 'addflag' else self.text('标为未读', 'Mark unread')
            return self.text(*flags[name]) + ' ' + value
        if name in ('fileinto', 'redirect'):
            copy = self.take(':copy')
            if name == 'fileinto':
                label = self.text('复制到', 'Copy to') if copy else self.text('归档到', 'File into')
            else:
                label = self.text('转发副本至', 'Forward copy to') if copy else self.text('转发至', 'Forward to')
        else:
            label = self.text(*{'reject': ('拒收', 'Reject'), 'ereject': ('拒收', 'Reject'), 'vacation': ('自动回复', 'Auto-reply')}[name])
        return label + ' ' + json.dumps(self.string(), ensure_ascii=False)

    def block(self, depth=0):
        if depth > 12:
            raise ValueError
        steps = []
        while self.tokens and self.tokens[-1] != '}':
            if self.take('if'):
                condition = self.text('如果 ', 'If ') + self.test(0)
                while True:
                    self.expect('{')
                    body = self.block(depth + 1)
                    self.expect('}')
                    grouped = depth or self.tokens or not body or ' → ' in body
                    steps.append(condition + ' → ' + ('{' + body + '}' if grouped else body))
                    if self.take('elsif'):
                        condition = self.text('否则如果 ', 'Else if ') + self.test(0)
                    elif self.take('else'):
                        self.expect('{')
                        steps.append(self.text('否则', 'Else') + ' → {' + self.block(depth + 1) + '}')
                        self.expect('}')
                        break
                    else:
                        break
            else:
                steps.append(self.action(self.tokens.pop()))
                self.expect(';')
        return self.text('，' if depth else '；', '; ').join(steps)

    def describe(self):
        while self.take('require'):
            self.values()
            self.expect(';')
        text = self.block()
        if self.tokens:
            raise ValueError
        return text or self.text('无规则动作', 'No rule actions')


def effect(script, english=False):
    if not isinstance(script, str):
        return dict(state='unknown')
    if not script.strip() or script.strip() == EMPTY_SIEVE:
        return dict(state='empty')
    if len(script) <= 60000:
        try:
            text = Summary(script, english).describe()
            return dict(state='summary', text=text[:600], truncated=len(text) > 600)
        except (ValueError, IndexError, KeyError):
            pass
    return dict(state='unsupported')


def targets(limit):
    emails = g.body.get('emails')
    if not isinstance(emails, list) or not 1 <= len(emails) <= limit or not all(isinstance(s, str) for s in emails):
        raise Problem(tr(f'请选择 1 至 {limit} 个邮箱', f'Select 1 to {limit} mailboxes.'))
    result = [address(s) for s in emails]
    if len(set(result)) != len(result):
        raise Problem(tr('邮箱地址重复', 'Duplicate mailbox addresses.'))
    return result


def fingerprint(email, selection, script):
    return digest(json.dumps(['sieve-batch', g.site, g.sid, email, selection, script], sort_keys=True)).encode()


def register(app, poste, field, flag, lock):
    @app.get('/api/sieve/effect')
    def sieve_effect():
        email = address(request.args.get('email', ''))
        import sync_service
        data = sync_service.box(email)
        return effect(data['script'], request.args.get('lang') == 'en')

    @app.post('/api/sieve/batch')
    def sieve_batch():
        action = field('action')
        if action == 'template':
            hosts = g.body.get('domains')
            if (set(g.body) != {'action', 'selection', 'domains'} or not isinstance(hosts, list)
                    or not 1 <= len(hosts) <= 100 or not all(isinstance(host, str) for host in hosts)):
                raise Problem(tr('请选择模板和目标域名。', 'Choose templates and target domains.'))
            with lock:
                return dict(script=combine_source(g.body['selection'], [domain(host) for host in hosts]))
        if action not in ('preview', 'apply'):
            raise Problem(tr('未知操作', 'Unknown action.'))
        apply = action == 'apply'
        emails = targets(5 if apply else 10)
        manual = 'script' in g.body
        if manual == ('selection' in g.body):
            raise Problem(tr('请选择模板或填写手动脚本。', 'Choose templates or enter a manual script.'))
        selection = g.body.get('selection')
        if manual:
            source = g.body['script']
            if not isinstance(source, str) or len(source) > 60000 or not source.strip() or '\0' in source:
                raise Problem(tr('脚本为空、包含无效字符或超过 60 KB。', 'The script is blank, contains invalid characters or exceeds 60 KB.'))
        tickets = g.body.get('tickets')
        tickets_only = not apply and flag('ticketsOnly')
        if apply and (not flag('confirm') or not isinstance(tickets, dict)):
            raise Problem(tr('请先预览并确认覆盖现有规则', 'Preview and confirm the replacement first.'))
        client = poste() if apply else None
        results = []
        for email in emails:
            item = dict(email=email, ok=False)
            attempted = False
            try:
                if manual:
                    script = render_script(source, email)
                else:
                    with lock:
                        script = combine_scripts(selection, email)
                stamp = fingerprint(email, {'script': source} if manual else selection, script)
                if apply:
                    ticket = tickets.get(email)
                    if not isinstance(ticket, str) or len(ticket) > 512 or cipher.decrypt(ticket.encode(), ttl=900) != stamp:
                        raise InvalidToken
                    attempted = True
                    client.call('boxes/' + quote(email) + '/sieve', 'PATCH', {'script': script})
                else:
                    item['ticket'] = cipher.encrypt(stamp).decode()
                    if not tickets_only:
                        item['script'] = script
                item['ok'] = True
            except InvalidToken:
                item['error'] = tr('预览无效或已过期，请重新预览', 'Invalid or expired preview. Preview again.')
            except Problem as error:
                item['error'] = translate(error.message)
                if attempted and error.code >= 500:
                    item['unknown'] = True
            if apply:
                with Session.begin() as db:
                    label = '批量覆盖 Sieve 成功' if item['ok'] else '批量覆盖 Sieve 未确认' if item.get('unknown') else '批量覆盖 Sieve 失败'
                    log(db, g.ip, label, email)
            results.append(item)
        return dict(results=results)
