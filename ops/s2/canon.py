"""Canonical JSON and hashing: one byte form for everything that is sealed, chained or replayed."""
import hashlib
import json
from datetime import datetime, timezone


def canon(obj):
    """Sorted keys, no spaces, UTF-8; floats as Python repr (deterministic on every platform we run)."""
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def sha(obj):
    data = obj if isinstance(obj, (bytes, bytearray)) else (obj.encode() if isinstance(obj, str) else canon(obj).encode())
    return hashlib.sha256(data).hexdigest()


def utc(s):
    """ISO string (or datetime) -> aware UTC datetime. Naive input is refused: every time we store says its zone."""
    if isinstance(s, datetime):
        t = s
    else:
        t = datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError(f'time without a zone: {s!r}')
    return t.astimezone(timezone.utc)


def iso(t):
    return utc(t).strftime('%Y-%m-%dT%H:%M:%S.%fZ').replace('.000000Z', 'Z')


def money(x):
    return round(float(x) + 0.0, 2)


def qty(x):
    return round(float(x) + 0.0, 8)
