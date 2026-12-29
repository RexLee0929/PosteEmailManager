import base64
import json
import re
from urllib.parse import quote

from language import tr
from mail_content import line, recipients
from management import split_requirements
from poste import EMPTY_SIEVE, Problem
from store import digest


REQUIRE = 'require ["fileinto", "imap4flags"];\n'
START = '# PEM webmail filters v1 '
END = '# End PEM webmail filters\n'
ACTIONS = {'junk': 'fileinto "Junk";', 'archive': 'fileinto "Archive";', 'trash': 'fileinto "Trash";',
           'read': r'addflag "\\Seen";', 'keep': 'keep;', 'discard': 'discard;'}


def check(rules):
    if not isinstance(rules, list) or len(rules) > 50:
        raise Problem(tr('最多允许 50 条过滤器。', 'Up to 50 filters are allowed.'))
    for row in rules:
        if (not isinstance(row, dict) or set(row) != {'field','name','value','match','action','stop','enabled'} or
                row['field'] not in ('from', 'to', 'subject') or row['match'] not in ('is','contains') or
                row['action'] not in tuple(ACTIONS) or type(row['stop']) is not bool or type(row['enabled']) is not bool or
                not line(row['name'], 300) or not line(row['value'], 300) or '${' in row['value'] or not row['value'].isprintable()):
            raise Problem(tr('请检查过滤器的名称、条件和操作。', 'Check the filter name, condition and action.'))
    return rules


def generate(rules):
    data = base64.urlsafe_b64encode(json.dumps(rules, separators=(',', ':'), ensure_ascii=False).encode()).decode()
    lines = [START + data[:200]] + ['# + ' + data[i:i+200] for i in range(200, len(data), 200)]
    for rule in rules:
        if not rule['enabled']:
            continue
        field = rule['field']
        test = 'header' if field == 'subject' else 'address'
        literal = json.dumps(rule['value'], ensure_ascii=False)
        stop = ' stop;' if rule['stop'] else ''
        lines.append(f'if {test} :{rule["match"]} "{field.title()}" {literal} {{ {ACTIONS[rule["action"]]}{stop} }}')
    return '\n'.join(lines) + '\n' + END


def extract(script):
    if START not in script and END.strip() not in script:
        return [], script
    prefix, _, rest = script.partition(START)
    block, sep, other = rest.partition(END)
    if not sep and rest.endswith(END.rstrip()):
        block, sep, other = rest[:-len(END.rstrip())], END, ''
    try:
        if not sep or START in rest or END in other or not prefix.startswith(REQUIRE) or not prefix.endswith('\n'):
            raise ValueError
        header = prefix[len(REQUIRE):-1]
        if split_requirements(header, preserve=True)[1]:
            raise ValueError
        data = block.splitlines()[0] + ''.join(x[4:] for x in block.splitlines()[1:] if x.startswith('# + '))
        rules = check(json.loads(base64.urlsafe_b64decode(data)))
        if generate(rules) != START + block + END:
            raise ValueError
        return rules, header + other
    except (TypeError, ValueError, IndexError, Problem):
        raise Problem(tr('过滤器区段已被外部修改，请先在管理后台核对 Sieve 原文。', 'The managed filter block was edited externally. Review the Sieve source in the console.'), 409) from None


def update(client, email, body, block, ensure_folders):
    path = 'boxes/' + quote(email) + '/sieve'
    def read():
        return (client.call(path).get('script') or '').replace('\r\n','\n')
    script = read()
    rules, other = extract(script)
    if block:
        sender = line(body.get('sender'), 254)
        if not sender or recipients(sender) != [('',sender)]:
            raise Problem(tr('发件地址无效。','Invalid sender address.'))
        entry = dict(name='Block ' + sender, field='from', match='is', value=sender, action='junk', enabled=True, stop=True)
        rules = [entry] + [x for x in rules if x != entry]
    elif 'rules' in body:
        if body.get('version') != digest(script):
            raise Problem(tr('过滤器已变更，请重新加载。', 'Filters changed. Reload before saving.'), 409)
        rules = body['rules']
    else:
        return dict(rules=rules, version=digest(script))
    check(rules)
    result = other
    if rules:
        header, original = split_requirements(other, preserve=True)
        result = REQUIRE + header + '\n' + generate(rules) + original
    if len(result.encode()) > 60000:
        raise Problem(tr('合并后的规则超过 60 KB。', 'Combined rules exceed 60 KB.'))
    ensure_folders({rule['action'] for rule in rules if rule['enabled']} & {'archive', 'junk', 'trash'})
    if result != script:
        if not result.strip():
            result = EMPTY_SIEVE
        client.call(path, 'PATCH', {'script': result})
        stored = read()
        if stored.rstrip() != result.rstrip():
            raise Problem(tr('邮局返回的过滤器与保存内容不符，请重新加载。', 'Saved filters differ from the request. Reload to check.'), 409)
        script = stored
    return dict(rules=rules, version=digest(script))
