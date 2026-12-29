import base64
import binascii
import mimetypes
from html import escape

import mistune
import re
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, formatdate, getaddresses, make_msgid, parsedate_to_datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Comment

from language import tr
from poste import Problem


MIB = 1024 * 1024
MAX_MESSAGE = 20 * MIB
SAFE_TAGS = set('a abbr address article b blockquote br caption center code col colgroup dd del div dl dt em figcaption figure font footer h1 h2 h3 h4 h5 h6 header hr i img ins li main ol p pre s section small span strike strong sub sup table tbody td tfoot th thead tr u ul wbr'.split())
SAFE_CSS = set('color background-color font-family font-weight font-size font-style line-height text-align text-decoration letter-spacing word-break white-space vertical-align max-width width height border border-color border-width border-radius border-collapse border-spacing padding margin'.split())
for prefix in ('padding', 'margin', 'border'):
    SAFE_CSS.update(prefix + '-' + side for side in ('left', 'right', 'bottom', 'top'))


def invalid():
    raise Problem(tr('请检查邮件内容、收件人或附件格式。', 'Check the message, recipients and attachments.'))


def decode(raw, limit):
    if not isinstance(raw, str) or len(raw) > (limit + 2) // 3 * 4:
        invalid()
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        invalid()
    if len(data) > limit:
        invalid()
    return data


def line(value, limit=998):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        invalid()
    return value.strip()


def filename(value):
    return re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|\u202a-\u202e\u2066-\u2069]', '_', value or '')[:180].strip(' .') or 'attachment.bin'


def safe_url(value, image=False):
    if not isinstance(value, str) or len(value) > 4096 or not value.isprintable() or '\\' in value:
        return False
    try:
        url = urlsplit(value)
        if not image and url.scheme == 'mailto':
            return bool(re.fullmatch(r'mailto:[a-z0-9._+\-]+@[a-z0-9.\-]+', value, re.I))
        return bool((url.scheme == 'https' or (not image and url.scheme == 'http')) and url.hostname and not url.username)
    except ValueError:
        return False


def clean_html(source, inline=None):
    if not source or len(source) > 1500000:
        return ''
    soup = BeautifulSoup(source, 'html.parser')
    if len(soup.find_all(limit=24001)) > 24000:
        return ''
    for item in soup.find_all(string=lambda s: isinstance(s, Comment)):
        item.extract()
    for tag in soup.find_all(True):
        if tag.parent is None or tag.decomposed:
            continue
        if tag.name in ('head', 'script', 'style', 'iframe', 'object', 'svg', 'math', 'template', 'noscript', 'audio', 'video'):
            tag.decompose()
            continue
        if tag.name not in SAFE_TAGS:
            tag.unwrap()
            continue
        original = tag.attrs
        tag.attrs = {k: v[:512] for k, v in original.items() if k in ('alt','title','dir','align','bgcolor','width','height','colspan','rowspan','cellpadding','cellspacing','valign','color','face') and isinstance(v, str)}
        styles = []
        for rule in original.get('style', '')[:4096].split(';'):
            key, _, v = rule.partition(':')
            key, v = key.strip().lower(), v.strip()
            if key in SAFE_CSS and re.fullmatch(r'''[\w .,%#'"-]{1,160}|rgba?\([0-9,. %]+\)''', v):
                styles.append(key + ':' + v)
        if styles:
            tag['style'] = ';'.join(styles)
        if tag.name == 'a' and safe_url(original.get('href')):
            tag.attrs.update(href=original['href'], target='_blank', rel='noopener noreferrer')
        if tag.name == 'img':
            src = original.get('src', '')
            if inline and src.lower().startswith('cid:') and src[4:] in inline:
                tag['src'] = inline.pop(src[4:])
            elif safe_url(src, True):
                tag['src'] = src
                tag['referrerpolicy'] = 'no-referrer'
            else:
                tag.replace_with(tag.get('alt', ''))
    return str(soup)


def parse(raw):
    if not raw or len(raw) > MAX_MESSAGE or len(re.split(br'\r?\n\r?\n', raw, maxsplit=1)[0]) > 256 * 1024:
        invalid()
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        if not msg.keys() or sum(1 for _ in msg.walk()) > 512:
            invalid()
        return msg
    except (RecursionError, ValueError, IndexError):
        invalid()


def parts(msg):
    plain, rich = msg.get_body(('plain', 'markdown')), msg.get_body(('html',))
    files = []
    def visit(part):
        if part is plain or part is rich:
            return
        if part.get_content_maintype() == 'multipart':
            for child in part.iter_parts():
                visit(child)
        else:
            data = part.get_payload(decode=True)
            if data is None:
                data = part.get_payload(0).as_bytes() if part.is_multipart() else b''
            kind = part.get_content_type()
            name = part.get_filename() or ('message.eml' if kind == 'message/rfc822' else 'part-' + str(len(files)+1) + (mimetypes.guess_extension(kind) or '.bin'))
            files.append((dict(index=len(files), name=filename(name), size=len(data), type=kind), data, str(part.get('Content-ID', '')).strip('<>')))
    visit(msg)
    return plain, rich, files


def body_text(part):
    if not part:
        return ''
    raw = part.get_payload(decode=True) or b''
    try:
        return raw.decode(part.get_content_charset() or 'utf-8', 'replace')
    except (LookupError, UnicodeError):
        return raw.decode('utf-8', 'replace')


def render(body):
    fmt, source = body.get('format'), body.get('source')
    if fmt not in ('plain', 'html', 'markdown') or not isinstance(source, str) or len(source) > 1000000 or '\x00' in source:
        invalid()
    if fmt == 'plain':
        return dict(text=source, html='<pre style="white-space:pre-wrap">' + escape(source) + '</pre>')
    if fmt == 'markdown':
        md = mistune.create_markdown(escape=True, plugins=['strikethrough', 'table'])
        source = md(source)
    html = clean_html(source)
    if source.strip() and not html.strip():
        invalid()
    doc = BeautifulSoup(html, 'html.parser')
    for tag in doc.find_all('br'):
        tag.replace_with('\n')
    for tag in doc.find_all(['div', 'p', 'li', 'tr', 'blockquote', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
        tag.insert_after('\n')
    return dict(text=doc.get_text().strip(), html=html)


def preview(raw, draft=False):
    msg = parse(raw)
    plain, rich, files = parts(msg)
    inline, budget = {}, 3 * MIB
    for entry, data, cid in files:
        if cid and len(data) <= budget and entry['type'] in ('image/png','image/jpeg','image/gif','image/webp'):
            inline[cid] = 'data:' + entry['type'] + ';base64,' + base64.b64encode(data).decode()
            budget -= len(data)
    def header(key):
        return str(msg.get(key, ''))[:8192]
    try:
        date = parsedate_to_datetime(header('Date')).isoformat()
    except (TypeError, ValueError, OverflowError):
        date = ''
    raw_html = body_text(rich)
    try:
        html = clean_html(raw_html, inline)
    except (ValueError, RecursionError, TypeError, AttributeError):
        html = ''
    text = body_text(plain) or (BeautifulSoup(html, 'html.parser').get_text('\n', strip=True) if html else raw_html)
    edit = {}
    if draft:
        markdown = plain is not None and plain.get_content_type() == 'text/markdown'
        fmt = 'markdown' if markdown else 'html' if html else 'plain'
        edit = dict(format=fmt, source=html if fmt == 'html' else text.replace('\r\n', '\n').removesuffix('\n'))
    return dict(**edit, subject=header('Subject'), sender=header('From'), to=header('To'), cc=header('Cc'), bcc=header('Bcc'),
                replyTo=header('Reply-To'), messageId=header('Message-ID'), date=date, html=html, text=text[:2000000],
                headers=re.split(br'\r?\n\r?\n',raw, maxsplit=1)[0].decode('utf-8','replace'),
                attachments=[entry for entry, _, _ in files], encrypted=msg.get_content_type() in ('multipart/encrypted','application/pkcs7-mime') or '-----BEGIN PGP MESSAGE-----' in text)


def recipients(value):
    value = line(value, 4096)
    addresses = getaddresses([value]) if value else []
    for _, email in addresses:
        if not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-zA-Z0-9.-]{1,253}", email) or len(email) > 254:
            invalid()
    return addresses


def compose(body, identities, draft=False):
    idx = body.get('identity', 0)
    if type(idx) is not int or not 0 <= idx < len(identities):
        invalid()
    identity = identities[idx]
    msg = EmailMessage(policy=policy.SMTP)
    msg['From'] = formataddr((identity['name'], identity['email']))
    if identity['replyTo']:
        msg['Reply-To'] = identity['replyTo']
    targets = []
    for key in ('To','Cc','Bcc'):
        people = recipients(body.get(key.lower(), ''))
        if people and (draft or key != 'Bcc'):
            msg[key] = ', '.join(formataddr(pair) for pair in people)
        targets.extend(email for _, email in people)
    if not draft and not 1 <= len(targets) <= 50:
        raise Problem(tr('请填写 1 至 50 个收件人。','Enter 1 to 50 recipients.'))
    msg['Subject'] = line(body.get('subject', ''))
    msg['Message-ID'] = make_msgid(domain=identity['email'].split('@')[1])
    msg['Date'] = formatdate(localtime=False, usegmt=True)
    ref = line(body.get('inReplyTo') or '')
    if re.fullmatch(r'<[^<>\s]+@[^<>\s]+>', ref):
        msg['In-Reply-To'] = msg['References'] = ref
    fmt = body.get('format', 'plain')
    if 'format' in body:
        rendered = render(body)
        text = rendered['text']
        rich = rendered['html'] if fmt != 'plain' else ''
    else:
        text, rich = body.get('text', ''), body.get('html', '')
        if not isinstance(text, str) or len(text) > 1000000 or not isinstance(rich, str) or len(rich) > 1000000:
            invalid()
        rich = clean_html(rich)
    if draft and fmt == 'markdown':
        msg.set_content(body['source'], subtype='markdown')
    else:
        msg.set_content(text)
    if rich:
        msg.add_alternative(rich, subtype='html')
    files = body.get('attachments', [])
    if not isinstance(files, list) or len(files) > 32:
        invalid()
    limit = 12 * MIB
    for file in files:
        if not isinstance(file, dict):
            invalid()
        name = filename(line(file.get('name'), 255))
        data = decode(file.get('raw'), limit)
        limit -= len(data)
        kind, subtype = (mimetypes.guess_type(name)[0] or 'application/octet-stream').split('/', 1)
        msg.add_attachment(data, maintype=kind, subtype=subtype, filename=name)
    raw = msg.as_bytes()
    if len(raw) > MAX_MESSAGE:
        invalid()
    return raw, list(dict.fromkeys(targets))
