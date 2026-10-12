"""Process-wide, bounded CacheManager memory storage, without disk writes."""

import json
import threading
from collections import OrderedDict

MAX_BYTES = 50 * 1024 * 1024
_LOCK = threading.RLock()
_VALUES: OrderedDict[str, tuple[object, int]] = OrderedDict()
_size = 0


def put(key: str, value) -> None:
    global _size
    # JS objects cross the host boundary as serializable values.
    size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    key = str(key)
    with _LOCK:
        previous = _VALUES.pop(key, None)
        if previous:
            _size -= previous[1]
        if size <= MAX_BYTES:
            _VALUES[key] = (value, size)
            _size += size
        while _size > MAX_BYTES:
            _, (_, removed_size) = _VALUES.popitem(last=False)
            _size -= removed_size


def get(key: str):
    key = str(key)
    with _LOCK:
        value = _VALUES.get(key)
        if value is None:
            return None
        _VALUES.move_to_end(key)
        return value[0]


def delete(key: str) -> None:
    global _size
    with _LOCK:
        previous = _VALUES.pop(str(key), None)
        if previous:
            _size -= previous[1]
