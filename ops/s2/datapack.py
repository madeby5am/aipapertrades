"""The one shared, timestamped data pack every AI sees at a slot (T3). Same bytes for every AI; its hash goes in each sealed
decision so anyone can check who saw what. A pack may not hold anything stamped after its own as_of (no look-ahead)."""
from .canon import iso, sha, utc


class PackError(Exception):
    pass


def build_pack(as_of, quotes=(), news=(), missing=(), sources=()):
    as_of = utc(as_of)
    q = sorted(({**x, 'quote_time': iso(x['quote_time'])} for x in quotes), key=lambda x: x['symbol'])
    n = sorted(({**x, 'at': iso(x['at'])} for x in news), key=lambda x: (x['at'], x.get('title', '')))
    pack = {'as_of': iso(as_of), 'quotes': q, 'news': n, 'missing': sorted(set(missing)), 'sources': sorted(set(sources))}
    validate(pack)
    return pack


def validate(pack, slot=None, max_age_s=None):
    t = utc(pack['as_of'])
    for x in pack['quotes']:
        if not x.get('source') or utc(x['quote_time']) > t:
            raise PackError(f'quote {x.get("symbol")}: no source or stamped after the pack')
    for x in pack['news']:
        if not x.get('source') or utc(x['at']) > t:
            raise PackError(f'news item {x.get("title", "")[:40]!r}: no source or stamped after the pack')
    if slot is not None:
        age = (utc(slot) - t).total_seconds()
        if age < 0:
            raise PackError('pack is stamped after its slot')
        if max_age_s is not None and age > max_age_s:
            raise PackError(f'pack is {age:.0f}s old at the slot (limit {max_age_s}s)')
    return True


def pack_sha(pack):
    return sha(pack)
