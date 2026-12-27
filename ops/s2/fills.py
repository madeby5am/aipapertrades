"""The fill engine: costs (R1), post-decision quotes (R2), liquidity (R3), refuse-and-count risk checks (R5, division limits).
execute() is a pure function of (book, sealed order, quote, times, rules): replay runs the exact same code on the recorded inputs.
Every refusal says why; refusals for breaking a division's or the AI's own limits are counted on the book."""
import copy
from datetime import timedelta

from .canon import iso, money, qty, sha, utc

OPENING = ('buy', 'short')


PRICE_FIELDS = ('last', 'bid', 'ask')
COUNT_FIELDS = ('adv_usd', 'open_interest', 'volume', 'multiplier')


def quote_problem(q, symbol):
    """Why a feed quote cannot be used (None if it can). A bad quote is a data miss: it never reaches the fill engine,
    the audit record or a mark, so a NaN or a text price from a feed cannot crash a check-in or move a book."""
    import math
    if not isinstance(q, dict) or q.get('symbol') != symbol:
        return 'wrong_symbol'
    if not isinstance(q.get('asset_class'), str) or not isinstance(q.get('source'), str) or not q['source']:
        return 'no_class_or_source'
    for k in PRICE_FIELDS + COUNT_FIELDS:
        v = q.get(k)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            return f'bad_{k}'
    if not any(q.get(k) for k in PRICE_FIELDS):
        return 'no_price'
    for k in ('delayed', 'leveraged', 'halted', 'borrow_available'):   # flags must be real booleans ("false" is truthy)
        if k in q and not isinstance(q[k], bool):
            return f'bad_{k}'
    for k, v in q.items():                                   # any other field must also fit the record's canonical form
        if isinstance(v, float) and not math.isfinite(v):
            return f'bad_{k}'
        if isinstance(v, (dict, list)):
            return f'bad_{k}'
    try:
        utc(q['quote_time']), utc(q['fetched_at'])
    except (KeyError, TypeError, ValueError):
        return 'bad_times'
    return None


OWN_LIMIT_KEYS = ('max_position', 'max_leverage', 'deny_symbols')   # exactly what execute() below enforces


def own_limits_problems(limits, participant_ids):
    """R5 (proposal): each AI's own written risk rules, in the only form the engine can enforce. Anything else is refused,
    never silently ignored: a misspelt key or a symbol list written as text would leave a written rule unenforced."""
    import math
    import re
    out = []
    if not isinstance(limits, dict):
        return ['own risk rules must be an object {participant: {rule: value}}']
    for pid, rules in sorted(limits.items(), key=lambda x: str(x[0])):
        if pid not in participant_ids:
            out.append(f'{pid}: not a participant')
            continue
        if not isinstance(rules, dict):
            out.append(f'{pid}: rules must be an object')
            continue
        for k in sorted(set(rules) - set(OWN_LIMIT_KEYS)):
            out.append(f'{pid}: unknown rule {k!r} (the engine enforces only {", ".join(OWN_LIMIT_KEYS)})')
        for k in ('max_position', 'max_leverage'):
            if k in rules:
                v = rules[k]
                num = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                if not num or v <= 0 or (k == 'max_position' and v > 1):
                    out.append(f'{pid}: {k} must be a number ' + ('in (0, 1]' if k == 'max_position' else 'above 0'))
        if 'deny_symbols' in rules:
            v = rules['deny_symbols']
            if not isinstance(v, list) or not all(isinstance(x, str) and re.fullmatch(r'[A-Z0-9.\-=^]{1,25}', x) for x in v):
                out.append(f'{pid}: deny_symbols must be a list of upper-case symbols')
    return out


def quote_id(q):
    return sha({k: q.get(k) for k in sorted(q) if k != 'quote_id'})


def rules(cfg):
    return {'max_age': cfg.get('fills.max_quote_age_s'), 'min_delay': cfg.get('fills.min_delay_s'),
            'house': cfg.get('fills.house_cost_rate'), 'large_etfs': set(cfg.get('fills.large_us_etfs')),
            'major_crypto': set(cfg.get('fills.major_crypto')), 'commission': cfg.get('fills.commission'),
            'delayed': cfg.get('fills.delayed_feed'), 'adv_frac': cfg.get('liquidity.max_adv_fraction'),
            'on_missing_adv': cfg.get('liquidity.on_missing_adv'), 'closing_over_adv': cfg.get('liquidity.closing_over_adv'), 'opt_oi': cfg.get('liquidity.option_min_open_interest'),
            'opt_spread': cfg.get('liquidity.option_max_spread_of_mid'), 'opt_frac': cfg.get('liquidity.option_max_contracts_fraction'),
            'divisions': cfg.get('divisions')}


def _refuse(book, reason, counted=False, **extra):
    b = copy.deepcopy(book)
    if counted:
        b['refused_attempts'] += 1
        b['refused_by_reason'][reason] = b['refused_by_reason'].get(reason, 0) + 1
    return b, {'status': 'refused', 'reason': reason, 'counted': counted, **extra}


def house_rate(R, q):
    c, s = q['asset_class'], q['symbol']
    if c == 'etf' and s in R['large_etfs']:
        return R['house']['etf_large_us']
    if c == 'crypto' and s in R['major_crypto']:
        return R['house']['crypto_major']
    return R['house'].get(c)


def execute(book, order, quote, sealed_at, fill_at, R, own_limits=None, marks=None):
    sealed_at, fill_at = utc(sealed_at), utc(fill_at)
    marks = dict(marks or {})
    act, sym, div = order['action'], order['symbol'], order['division']
    D = R['divisions'][div]
    if quote is None:
        return _refuse(book, 'no_quote')                        # a data miss: never the AI's fault, never counted against it
    qt = utc(quote['quote_time'])
    if qt <= sealed_at + timedelta(seconds=R['min_delay']):
        return _refuse(book, 'quote_not_after_decision', quote_time=iso(qt))
    if fill_at < qt or (fill_at - qt).total_seconds() > R['max_age']:
        return _refuse(book, 'stale_quote', quote_time=iso(qt))
    cls, mult = quote['asset_class'], quote.get('multiplier', 1)
    if quote.get('delayed') and act in OPENING and not R['delayed']['allow_new']:
        return _refuse(book, 'delayed_feed_no_new_positions', counted=True)
    # ---- division rules (opening orders; closing an existing position is always allowed) ----
    if act in OPENING:
        if cls not in D['allow']:
            return _refuse(book, 'division_asset_class', counted=True)
        if D.get('deny_leveraged_etf') and quote.get('leveraged'):
            return _refuse(book, 'division_leveraged_etf', counted=True)
        if act == 'short' and (not D.get('allow_short') or cls == 'option'):
            return _refuse(book, 'division_no_short', counted=True)
        if sym in set((own_limits or {}).get('deny_symbols', [])):
            return _refuse(book, 'own_limit_symbol', counted=True)
    pos = book['positions'].get(sym)
    # ---- market conditions (T7 in the Nov 1 plan: a proposal, owner approval pending): checked after the division rules, so
    # a rule breach is still counted first. Never counted against the AI: a halted market fills nothing; a short needs stock
    # to borrow. Refusing a short when the feed does not report borrow is a fail-closed build choice, not a decided rule.
    if quote.get('halted'):
        return _refuse(book, 'halted')
    if act == 'short' and quote.get('borrow_available') is not True:
        return _refuse(book, 'borrow_unavailable' if quote.get('borrow_available') is False else 'borrow_unknown')
    if act == 'buy' and pos and pos['qty'] < 0 or act == 'short' and pos and pos['qty'] > 0:
        return _refuse(book, 'opposite_position_open', counted=True)
    if act == 'sell' and not (pos and pos['qty'] > 0) or act == 'cover' and not (pos and pos['qty'] < 0):
        return _refuse(book, 'no_position_to_close', counted=True)
    # ---- price: bid/ask, else the published house estimate (R1); options only at bid/ask ----
    bid, ask, last = quote.get('bid'), quote.get('ask'), quote.get('last')
    has_ba = bool(bid and ask and bid > 0 and ask >= bid)
    buying = act in ('buy', 'cover')
    if has_ba:
        px, basis, mid = (ask if buying else bid), 'bid_ask', (bid + ask) / 2
    else:
        rate = house_rate(R, quote)
        if rate is None or not last:
            return _refuse(book, 'no_price_basis')
        mid, basis = last, 'house_estimate'
        px = last * (1 + rate) if buying else last * (1 - rate)
    if quote.get('delayed'):
        px *= (1 + R['delayed']['extra_cost_rate']) if buying else (1 - R['delayed']['extra_cost_rate'])
    # ---- quantity ----
    if act in OPENING:
        n = order['amount'] / (px * mult)
    else:
        n = abs(pos['qty']) * order['fraction']
    n = float(int(n)) if cls == 'option' else qty(n)
    if n <= 0:
        return _refuse(book, 'too_small')
    notional = n * px * mult
    partial = None
    # ---- liquidity (R3) ----
    if cls == 'option':
        oi, vol = quote.get('open_interest'), quote.get('volume')
        if oi is None or oi < R['opt_oi']:
            return _refuse(book, 'liquidity_open_interest', counted=act in OPENING)
        if not bid or bid <= 0:
            return _refuse(book, 'liquidity_zero_bid', counted=act in OPENING)
        if (ask - bid) > R['opt_spread'] * mid:
            return _refuse(book, 'liquidity_wide_spread', counted=act in OPENING)
        if n > R['opt_frac'] * min(x for x in (oi, vol) if x is not None):
            return _refuse(book, 'liquidity_contracts_cap', counted=act in OPENING)
    else:
        adv = quote.get('adv_usd')
        if adv is None:
            if R['on_missing_adv'] == 'refuse':
                return _refuse(book, 'liquidity_unknown')
        elif notional > R['adv_frac'] * adv:
            if act in OPENING:
                return _refuse(book, 'liquidity_over_adv', counted=True)
            # an exit is never counted against the AI; by default it fills up to the cap (rest at a later check-in)
            if R['closing_over_adv'] != 'partial_fill':
                return _refuse(book, 'liquidity_over_adv', counted=False)
            partial = {'requested_qty': n}
            n = qty(R['adv_frac'] * adv / (px * mult))
            if n <= 0:
                return _refuse(book, 'too_small')
            notional = n * px * mult
    com = R['commission'].get('option_per_contract', 0) * n if cls == 'option' else R['commission'].get(cls, 0) * notional
    # ---- apply on a copy, then the post-trade risk check for opening orders ----
    b = copy.deepcopy(book)
    p = b['positions'].get(sym) or {'qty': 0.0, 'avg': 0.0, 'asset_class': cls, 'multiplier': mult}
    sign = 1 if act in ('buy', 'cover') else -1
    if act in OPENING:
        new = abs(p['qty']) + n
        p['avg'] = (abs(p['qty']) * p['avg'] + n * px) / new
    p['qty'] = qty(p['qty'] + sign * n)
    p['mark'], p['mark_at'] = mid, iso(qt)
    b['cash'] = money(b['cash'] - sign * notional - com)
    if abs(p['qty']) < 1e-9:
        b['positions'].pop(sym, None)
    else:
        b['positions'][sym] = p
    marks[sym] = mid
    if act in OPENING:
        from .book import exposure, position_value, value
        eq = value(b, marks)
        if eq <= 0:
            return _refuse(book, 'division_equity', counted=True)
        share, lev = position_value(b, sym, marks) / eq, exposure(b, marks) / eq
        own = own_limits or {}
        if share > D['max_position'] + 1e-9:
            return _refuse(book, 'division_max_position', counted=True, share=round(share, 4))
        if lev > D['max_leverage'] + 1e-9 or (D['max_leverage'] <= 1.0 and b['cash'] < -0.005):
            return _refuse(book, 'division_max_leverage', counted=True, leverage=round(lev, 4))
        if own.get('max_position') is not None and share > own['max_position'] + 1e-9:
            return _refuse(book, 'own_limit_max_position', counted=True, share=round(share, 4))
        if own.get('max_leverage') is not None and lev > own['max_leverage'] + 1e-9:
            return _refuse(book, 'own_limit_max_leverage', counted=True, leverage=round(lev, 4))
    spread_cost = abs(px - mid) * n * mult
    return b, {'status': 'filled', 'division': div, 'symbol': sym, 'action': act, 'qty': n, 'price': round(px, 8), 'mid': round(mid, 8),
               'price_basis': basis, 'notional': money(notional), 'spread_cost': money(spread_cost), 'commission': money(com),
               'cost': money(spread_cost + com), 'quote_id': quote_id(quote), 'quote_time': iso(qt), 'quote_source': quote.get('source'),
               'sealed_at': iso(sealed_at), 'fill_at': iso(fill_at), 'trigger': order.get('trigger'), 'reason': order.get('reason'),
               **({'partial': True, 'requested_qty': partial['requested_qty'], 'partial_reason': 'liquidity_over_adv'} if partial else {})}
