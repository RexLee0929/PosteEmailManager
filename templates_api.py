import secrets
from collections import Counter

from flask import g, request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from management import combine_scripts, template_document
from poste import Problem, address, domain, render_script
from store import models, Session, decrypt, encrypt, log


def selected_script(email):
    if 'selection' in g.body:
        return combine_scripts(g.body['selection'], email)
    script = g.body.get('script', '')
    if not isinstance(script, str) or len(script) > 60000:
        raise Problem('字段类型或长度错误')
    return render_script(script, email)


def ordered_templates():
    return select(models().Template).options(selectinload(models().Template.bindings)).order_by(models().Template.position, models().Template.id)


def catalog(items, rows):
    rules = {d['name']: [] for d in items}
    library = []
    for row in rows:
        entry = template_document(row)
        hosts = sorted(b.domain for b in row.bindings)
        library.append(dict(entry, domains=hosts, script=decrypt(row.script)))
        for host in hosts:
            if host in rules:
                rules[host].append(entry)
    return dict(domains=items, templates=rules, library=library)


def save_template(rows, row, items, field, flag):
    name, script = field('name', 80), field('script', 60000, False)
    if not name or not name.isprintable():
        raise Problem('请填写有效的模板名称')
    previous = {b.domain: b for b in row.bindings}
    host = field('domain')
    requested = g.body.get('domains', list(previous) or ([host] if host else []))
    if not isinstance(requested, list) or not all(isinstance(h, str) for h in requested):
        raise Problem('域名列表格式不正确')
    hosts = {domain(h) for h in requested}
    if hosts.difference(previous).difference(d['name'] for d in items):
        raise Problem('请选择已绑定邮局的域名')
    render_script(script, 'user@' + max(hosts, key=len, default='example.com'))
    counts = Counter()
    for other in rows:
        if other is row:
            continue
        common = hosts.intersection(b.domain for b in other.bindings)
        if other.name.casefold() == name.casefold() and (common or not hosts and not other.bindings):
            raise Problem('绑定域名内或未绑定模板中已有同名模板', 409)
        counts.update(common)
    if any(n >= 100 for n in counts.values()):
        raise Problem('每个域名最多保存 100 个模板')
    row.bindings = [previous.get(h) or models().TemplateDomain(domain=h) for h in sorted(hosts)]
    row.name, row.script, row.is_default = name, encrypt(script), int(flag('default'))
    row.revision += 1


def move_template(rows, row, action, host):
    visible = [r for r in rows if not host or any(b.domain == host for b in r.bindings)]
    if row not in visible:
        raise Problem('模板未绑定此域名', 409)
    index = visible.index(row) + (1 if action == 'down' else -1)
    if not 0 <= index < len(visible):
        raise Problem('模板已在边界')
    adjacent = visible[index]
    target = rows.index(adjacent)
    rows.remove(row)
    rows.insert(target, row)
    row.revision += 1
    adjacent.revision += 1
    for i, item in enumerate(rows):
        item.position = i


def register(app, poste, field, flag, lock):
    @app.get('/api/domains')
    def domains():
        import sync_service
        items = sync_service.domains()
        with Session() as db:
            if request.args.get('summary') == '1':
                rules = {d['name']: [] for d in items}
                query = select(models().TemplateDomain.domain, models().Template.is_default).join(models().Template).order_by(models().Template.position, models().Template.id)
                for host, default in db.execute(query):
                    if host in rules:
                        rules[host].append({'default': bool(default)})
                return dict(domains=items, templates=rules)
            return catalog(items, db.scalars(ordered_templates()))

    @app.post('/api/template')
    def template():
        uid, action = field('id', 32), field('action')
        labels = {'save': '保存模板', 'delete': '删除模板', 'up': '上移模板', 'down': '下移模板'}
        if action not in labels or (not uid and action != 'save'):
            raise Problem('请刷新管理后台并选择模板操作')
        items = poste().domains()
        with lock, Session.begin() as db:
            rows = list(db.scalars(ordered_templates().with_for_update()))
            row = next((r for r in rows if r.id == uid), None)
            revision = g.body.get('revision')
            if uid and (not row or type(revision) is not int or row.revision != revision):
                raise Problem('模板已变更，请刷新后重试', 409)
            if action == 'save':
                if not row:
                    row = models().Template(id=secrets.token_hex(16), revision=0, position=rows[-1].position + 1 if rows else 0)
                    db.add(row)
                    rows.append(row)
                save_template(rows, row, items, field, flag)
            elif action == 'delete':
                rows.remove(row)
                db.delete(row)
            else:
                move_template(rows, row, action, field('domain'))
            hosts = ', '.join(sorted(b.domain for b in row.bindings)) or '未绑定'
            log(db, g.ip, labels[action], f'{row.name} · {hosts}')
            return dict(id=row.id, **catalog(items, rows))

    @app.post('/api/sieve/preview')
    def preview():
        return dict(script=selected_script(address(field('email'))))
