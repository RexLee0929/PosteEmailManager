import json
import re
from datetime import datetime, timezone

from flask import g
from sqlalchemy import delete, select

from language import tr
from poste import Problem, address, domain, render_script
from store import Session, Snapshot, decrypt, digest, encrypt, models, save, sync_scope


_trivia = re.compile(r'(?:\s+|#[^\n]*|/\*.*?\*/)*', re.S)
_requirement = re.compile(r'require\b', re.I)
_extension = re.compile(r'"([A-Za-z0-9_.:+-]+)"')


def split_requirements(text, *, preserve=False):
    pos, kept, extensions = 0, [], []

    def skip(index):
        match = _trivia.match(text, index)
        if match.group().strip():
            kept.append(match.group().strip())
        return match.end()

    pos = skip(pos)
    while match := _requirement.match(text, pos):
        pos = skip(match.end())
        array = text.startswith('[', pos)
        if array:
            pos = skip(pos + 1)
        while True:
            ext = _extension.match(text, pos)
            if not ext:
                raise Problem('无法合并 require 声明，请检查扩展名称或改用自定义脚本')
            extensions.append(ext[1])
            pos = skip(ext.end())
            if not array or not text.startswith(',', pos):
                break
            pos = skip(pos + 1)
        if array:
            if not text.startswith(']', pos):
                raise Problem('require 声明缺少右方括号')
            pos = skip(pos + 1)
        if not text.startswith(';', pos):
            raise Problem('require 声明缺少分号')
        pos = skip(pos + 1)
    if preserve:
        return text[:pos], text[pos:]
    return extensions, '\n'.join([*kept, text[pos:]])


def template_document(item):
    return dict(id=item.id, name=item.name, revision=item.revision, default=bool(item.is_default))


def combine_source(selection, hosts):
    if not isinstance(selection, list) or not 1 <= len(selection) <= 100:
        raise Problem('请选择 1 至 100 条模板规则')
    hosts = set(hosts)
    revisions = {}
    for entry in selection:
        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or len(entry['id']) != 32:
            raise Problem('无效的模板编号')
        if entry['id'] in revisions or type(entry.get('revision')) is not int:
            raise Problem('模板已变更或重复，请重新选择', 409)
        revisions[entry['id']] = entry['revision']
    template, binding = models().Template, models().TemplateDomain
    query = (select(template, binding.domain).join(binding).where(binding.domain.in_(hosts), template.id.in_(revisions))
             .order_by(template.position, template.id))
    with Session() as db:
        rows, bound = {}, {}
        for row, host in db.execute(query):
            rows[row.id] = row
            bound.setdefault(row.id, set()).add(host)
    if {uid: r.revision for uid, r in rows.items()} != revisions or any(domains != hosts for domains in bound.values()):
        raise Problem('模板已变更或不属于此域名，请重新选择', 409)
    parts, extensions = [], {}
    for row in rows.values():
        text = decrypt(row.script)
        if len(selection) == 1:
            return text
        required, part = split_requirements(text)
        for name in required:
            extensions.setdefault(name.lower(), name)
        parts.append(part)
    if extensions:
        parts.insert(0, 'require [' + ', '.join(f'"{name}"' for name in extensions.values()) + '];')
    return '\n\n'.join(parts)


def combine_scripts(selection, email):
    return render_script(combine_source(selection, [email.split('@')[1]]), email)


def box_fields(row):
    return {key: row.get(key) for key in ('address', 'name', 'disabled', 'super_admin', 'domain_admin',
            'created', 'updated', 'redirect_only', 'internal_only', 'password_blocked', 'discard')}


def register_pins(app, field, flag, lock):
    @app.post('/api/boxes/pin')
    def pin_mailbox():
        email = address(field('email'))
        if 'pinned' not in g.body:
            raise Problem(tr('请指定置顶状态。', 'Specify the pin state.'))
        pinned = flag('pinned')
        key = 'pin:' + digest(email)[:40]
        with lock, Session.begin() as db:
            if pinned:
                row = db.get(Snapshot, (sync_scope(db), 'mailbox', email))
                if not row:
                    raise Problem(tr('邮箱已移除，请刷新邮箱列表。', 'Mailbox removed. Refresh the mailbox list.'), 409)
                created = json.loads(decrypt(row.data)).get('created')
                save(db, key, encrypt(json.dumps([email, created])))
            else:
                db.execute(delete(models().Setting).where(models().Setting.name == key))
        return dict(pinned=pinned)

    @app.post('/api/boxes/hidden')
    def hide_mailboxes():
        if 'hidden' not in g.body:
            raise Problem(tr('请指定隐藏状态。', 'Specify the visibility.'))
        hidden = flag('hidden')
        emails = g.body.get('emails')
        if not isinstance(emails, list) or not 1 <= len(emails) <= 100 or not all(isinstance(s, str) for s in emails):
            raise Problem(tr('请选择 1 至 100 个邮箱。', 'Select 1 to 100 mailboxes.'))
        emails = list(dict.fromkeys(address(s) for s in emails))
        with lock, Session.begin() as db:
            scope = sync_scope(db)
            for email in emails:
                row = db.get(Snapshot, (scope, 'mailbox', email))
                if not row:
                    raise Problem(tr('邮箱已移除，请刷新邮箱列表。', 'Mailbox removed. Refresh the mailbox list.'), 409)
                key = 'hide:' + digest(scope + ':' + email)[:40]
                if hidden:
                    created = json.loads(decrypt(row.data)).get('created')
                    save(db, key, encrypt(json.dumps([scope, email, created])))
                else:
                    db.execute(delete(models().Setting).where(models().Setting.name == key))
        return dict(hidden=hidden)


def mailbox_pins(mailboxes):
    pins = set()
    setting = models().Setting
    with Session.begin() as db:
        entries = db.execute(select(setting.name, setting.value).where(setting.name.like('pin:%'))).all()
        for key, raw in entries:
            email, created = json.loads(decrypt(raw))
            if email in mailboxes and mailboxes[email].get('created') == created:
                pins.add(email)
                continue
            row = db.get(Snapshot, (sync_scope(db), 'mailbox', email))
            if not row or json.loads(decrypt(row.data)).get('created') != created:
                db.execute(delete(setting).where(setting.name == key, setting.value == raw))
    return pins


def mailbox_hidden(mailboxes):
    setting = models().Setting
    with Session() as db:
        scope = sync_scope(db)
        entries = db.scalars(select(setting.value).where(setting.name.like('hide:%')))
        hidden = set()
        for raw in entries:
            saved_scope, email, created = json.loads(decrypt(raw))
            if saved_scope == scope and email in mailboxes and mailboxes[email].get('created') == created:
                hidden.add(email)
        return hidden


def box_sort_time(value):
    if isinstance(value, (int, float)):
        return value / 1000
    try:
        stamp = datetime.fromisoformat(value)
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return float('-inf')


def box_sort_key(row, order):
    if order == 'role':
        return 2 if row.get('super_admin') else 1 if row.get('domain_admin') else 0
    if order == 'type':
        return 2 if row.get('redirect_only') else 1 if row.get('internal_only') else 0
    if order == 'status':
        if row.get('disabled'):
            return 2
        if row.get('password_blocked'):
            return 1
        return 0 if row.get('disabled') is False else 3
    if order in ('created', 'updated'):
        return box_sort_time(row.get(order))
    return (row.get(order) or '').casefold()


def list_boxes(mailboxes, args, pins=()):
    page = args.get('page', type=int) if 'page' in args else 1
    limit = args.get('limit', type=int) if 'limit' in args else 15
    if limit not in (15, 20, 50, 100):
        raise Problem(tr('请检查每页邮箱数量。', 'Check the mailbox page size.'))
    query = args.get('query', '').strip().casefold()
    hosts = {domain(h) for h in args.getlist('domain')}
    status, role, order = args.get('status', ''), args.get('role', ''), args.get('sort', 'address')
    direction = args.get('direction', 'desc' if order in ('created', 'updated') else 'asc')
    if (page is None or not 1 <= page <= 100000 or len(query) > 254 or direction not in ('asc', 'desc') or
            order not in ('address', 'name', 'role', 'type', 'status', 'created', 'updated')):
        raise Problem('请检查页码、排序和搜索词')
    if status not in ('', 'disabled', 'active', 'blocked', 'hidden') or role not in ('', 'admin', 'user', 'redirect', 'internal'):
        raise Problem('未知的筛选条件')
    hidden = mailbox_hidden(mailboxes)
    show_hidden = args.get('showHidden', '').lower() in ('1', 'true')
    rows, counts = [], {}
    for email, row in mailboxes.items():
        if query and query not in email.casefold() and query not in (row.get('name') or '').casefold():
            continue
        is_hidden = email in hidden
        if status == 'hidden':
            if not is_hidden:
                continue
        elif is_hidden and not show_hidden:
            continue
        host = email.rpartition('@')[2]
        admin = row.get('super_admin') or row.get('domain_admin')
        if status not in ('', 'hidden') and not {'disabled': row.get('disabled'), 'active': not row.get('disabled'),
                                               'blocked': row.get('password_blocked')}[status]:
            continue
        if role and not {'admin': admin, 'user': not admin, 'redirect': row.get('redirect_only'),
                         'internal': row.get('internal_only')}[role]:
            continue
        counts[host] = counts.get(host, 0) + 1
        if not hosts or host in hosts:
            rows.append(row)
    if order != 'address':
        rows.sort(key=lambda b: b['address'].casefold())
    rows.sort(key=lambda b: box_sort_key(b, order), reverse=direction == 'desc')
    if pins:
        rows.sort(key=lambda b: b['address'].lower() not in pins)
    locate = args.get('locate', '').lower()
    if locate in pins:
        page = next((i // limit + 1 for i, row in enumerate(rows) if row['address'].lower() == locate), page)
    last = max(1, (len(rows) + limit - 1) // limit)
    page = min(page, last)
    results = [dict(row, pinned=row['address'].lower() in pins, hidden=row['address'].lower() in hidden)
               for row in rows[(page - 1) * limit:page * limit]]
    return dict(results=results, limit=limit, last_page=last, results_count=len(rows),
                page=page, counts=counts, disabled=sum(bool(r['disabled']) for r in rows),
                admins=sum(bool(r['super_admin'] or r['domain_admin']) for r in rows))
