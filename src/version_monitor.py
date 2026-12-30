import json
import logging
import re
import time
from http.client import HTTPException, HTTPSConnection

from bs4 import BeautifulSoup

from release import VERSION
from store import Session, console_save, console_value


INTERVAL = 3600
_KEY = 'posteRelease'
_VERSION = re.compile(r'(\d{1,5})\.(\d{1,5})\.(\d{1,5})')
_HEADING = re.compile(r'(' + _VERSION.pattern + r')\s*[-–]\s*\d{8}')
_log = logging.getLogger('pem.release')


def _numbers(version):
    match = _VERSION.fullmatch(version.split('-', 1)[0]) if isinstance(version, str) else None
    return tuple(map(int, match.groups())) if match else None


def latest():
    conn = HTTPSConnection('poste.io', timeout=8)
    try:
        conn.request('GET', '/changelog', headers={'Accept': 'text/html', 'User-Agent': 'PosteEmailManager/' + VERSION.replace(' ', '-')})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError('changelog response')
            data = response.read(512001)
    finally:
        conn.close()
    if len(data) > 512000:
        raise ValueError('changelog size')
    headings = BeautifulSoup(data.decode('utf-8'), 'html.parser').find_all('h2')
    versions = [match[1] for tag in headings if (match := _HEADING.fullmatch(tag.get_text(' ', strip=True)))]
    return max(versions, key=_numbers)


def _read(db):
    return json.loads(console_value(db, _KEY) or '{}')


def status(db, installed):
    data = _read(db)
    current, available = _numbers(installed), _numbers(data.get('latest'))
    return dict(data, comparable=bool(current and available), update=bool(current and available and available > current),
                next=data['checked'] + INTERVAL if data else 0)


def check():
    with Session() as db:
        data = _read(db)
    now = int(time.time())
    if 0 <= now - data.get('checked', 0) < INTERVAL and data:
        return data['checked'] + INTERVAL
    try:
        data.update(latest=latest(), success=now, failed=False)
    except (OSError, HTTPException, ValueError) as exc:
        data['failed'] = True
        _log.warning('Poste.io changelog unavailable: %s', type(exc).__name__)
    data['checked'] = now
    with Session.begin() as db:
        console_save(db, _KEY, json.dumps(data))
    return now + INTERVAL


def checked_at(db):
    return _read(db).get('checked', 0)
