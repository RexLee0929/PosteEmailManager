import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import has_request_context, request

from poste import Problem


def zone(name=None):
    if name is None:
        name = request.headers.get('X-PEM-Timezone', 'UTC') if has_request_context() else 'UTC'
    if isinstance(name, str) and len(name) <= 96 and re.fullmatch(r'[a-zA-Z0-9_+-]+(?:/[a-zA-Z0-9_+-]+)*', name):
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    raise Problem('时区无效，请在页面设置中重新选择时区。')


def bounds(first, last, tz):
    start = datetime.combine(first, time.min, tz)
    end = datetime.combine(last + timedelta(days=1), time.min, tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def file_days(start, now):
    first = datetime.combine(start, time.min, now.tzinfo).astimezone(timezone.utc).date()
    current = now.astimezone(timezone.utc).date()
    while current >= first:
        affected = {datetime.combine(current, edge, timezone.utc).astimezone(now.tzinfo).date()
                    for edge in (time.min, time.max)}
        yield current, {d for d in affected if start <= d <= now.date()}
        current -= timedelta(days=1)
