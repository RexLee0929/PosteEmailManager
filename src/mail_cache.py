import json
from collections import OrderedDict
from threading import RLock
from time import monotonic


_MAX_BYTES = 32 * 1024 * 1024
_MAX_ENTRY = 1024 * 1024
_MAX_ITEMS = 512
_entries = OrderedDict()
_used = 0
_guard = RLock()


def _remove(key):
    global _used
    _used -= len(_entries.pop(key)[1])


def _expire(now):
    for key, (deadline, _) in list(_entries.items()):
        if deadline <= now:
            _remove(key)


class MailCache:
    def __init__(self):
        self.lock = RLock()
        self.generation = 0
        self.status = {}
        self.membership = {}

    def invalidate(self, folder=None, lists_only=False, removed=()):
        with _guard:
            self.generation += 1
            for key in list(_entries):
                owner, kind, box, *parts = key
                if owner is not self or (folder and box and folder != box):
                    continue
                if lists_only and kind in ('body', 'row') and (not removed or parts[1] not in removed):
                    continue
                _remove(key)
            if lists_only:
                return
            if not folder:
                self.membership.clear()
                self.status.clear()
            else:
                self.status.pop(folder, None)

    def observe(self, folders, generation):
        with _guard:
            if generation != self.generation:
                return
            for missing in self.status.keys() - {row['id'] for row in folders}:
                self.invalidate(missing)
                self.membership.pop(missing, None)
            for row in folders:
                folder = row['id']
                current = tuple(row[k] for k in ('validity', 'uidNext', 'total', 'unread'))
                previous = self.status.get(folder)
                if previous != current:
                    same_box = previous is not None and previous[0] == current[0]
                    if not same_box or not (current[2] - previous[2] == current[1] - previous[1] >= 0):
                        self.membership[folder] = self.membership.get(folder, 0) + 1
                    self.invalidate(folder, lists_only=same_box)
                self.status[folder] = current

    def get(self, *parts):
        key = (self, *parts)
        with _guard:
            if key not in _entries:
                return None
            if _entries[key][0] <= monotonic():
                _remove(key)
                return None
            _entries.move_to_end(key)
            data = _entries[key][1]
        return json.loads(data)

    def put(self, generation, ttl, data, *parts):
        global _used
        raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
        if len(raw) > _MAX_ENTRY:
            return
        key = (self, *parts)
        with _guard:
            if generation != self.generation:
                return
            now = monotonic()
            _expire(now)
            if key in _entries:
                _remove(key)
            while len(_entries) >= _MAX_ITEMS or _used + len(raw) > _MAX_BYTES:
                _remove(next(iter(_entries)))
            _entries[key] = now + ttl, raw
            _used += len(raw)
