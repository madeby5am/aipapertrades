"""An INDEPENDENT model of the fill rules, written from the documented rules (ops/s2/README.md, the config entries), not
from fills.py. Used only by tests as the expected-value oracle: it predicts, for one order and one quote, either the set
of reasons for which the order must be refused, or the exact fill (price, quantity, commission, cash, position).
It takes rule VALUES from the config (inputs), and shares no code with the production engine."""
import math
from datetime import datetime, timedelta, timezone


def t(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(timezone.utc)


def rules(cfg):
    return {k: cfg.get(k) for k in ('fills.max_quote_age_s', 'fills.min_delay_s', 'fills.house_cost_rate', 'fills.large_us_etfs',
                                    'fills.major_crypto', 'fills.commission', 'fills.delayed_feed', 'liquidity.max_adv_fraction',
                                    'liquidity.on_missing_adv', 'liquidity.closing_over_adv', 'liquidity.option_min_open_interest',
                                    'liquidity.option_max_spread_of_mid', 'liquidity.option_max_contracts_fraction', 'divisions')}


def predict(book, order, q, sealed_at, fill_at, R, own=None):
    """-> ('refused', {reasons that independently apply}) or ('filled', {expected numbers})."""
    own = own or {}
    act, sym = order['action'], order['symbol']
    D = R['divisions'][order['division']]
    opening = act in ('buy', 'short')
    why = set()
    qt = t(q['quote_time'])
    if qt <= t(sealed_at) + timedelta(seconds=R['fills.min_delay_s']):
        why.add('quote_not_after_decision')
    if t(fill_at) < qt or (t(fill_at) - qt).total_seconds() > R['fills.max_quote_age_s']:
        why.add('stale_quote')
    cls, mult = q['asset_class'], q.get('multiplier', 1)
    if q.get('delayed') and opening and not R['fills.delayed_feed']['allow_new']:
        why.add('delayed_feed_no_new_positions')
    if opening:
        if cls not in D['allow']:
            why.add('division_asset_class')
        if D.get('deny_leveraged_etf') and q.get('leveraged'):
            why.add('division_leveraged_etf')
        if act == 'short' and (not D.get('allow_short') or cls == 'option'):
            why.add('division_no_short')
        if sym in own.get('deny_symbols', []):
            why.add('own_limit_symbol')
    if q.get('halted'):
        why.add('halted')
    if act == 'short' and q.get('borrow_available') is not True:
        why.add('borrow_unavailable' if q.get('borrow_available') is False else 'borrow_unknown')
    held = book['positions'].get(sym, {}).get('qty', 0.0)
    if (act == 'buy' and held < 0) or (act == 'short' and held > 0):
        why.add('opposite_position_open')
    if (act == 'sell' and not held > 0) or (act == 'cover' and not held < 0):
        why.add('no_position_to_close')
    # ---- price ----
    bid, ask, last = q.get('bid'), q.get('ask'), q.get('last')
    two_sided = bool(bid) and bool(ask) and bid > 0 and ask >= bid
    buying = act in ('buy', 'cover')
    if two_sided:
        px, mid, basis = (ask if buying else bid), (bid + ask) / 2, 'bid_ask'
    else:
        if cls == 'etf' and sym in R['fills.large_us_etfs']:
            rate = R['fills.house_cost_rate']['etf_large_us']
        elif cls == 'crypto' and sym in R['fills.major_crypto']:
            rate = R['fills.house_cost_rate']['crypto_major']
        else:
            rate = R['fills.house_cost_rate'].get(cls)
        if rate is None or not last:
            why.add('no_price_basis')
            return 'refused', why
        px, mid, basis = (last * (1 + rate) if buying else last * (1 - rate)), last, 'house_estimate'
    if q.get('delayed'):
        extra = R['fills.delayed_feed']['extra_cost_rate']
        px = px * (1 + extra) if buying else px * (1 - extra)
    # ---- quantity ----
    if why & {'no_position_to_close'} and not opening:
        return 'refused', why
    n = order['amount'] / (px * mult) if opening else abs(held) * order['fraction']
    n = float(math.floor(n)) if cls == 'option' else round(n, 8)
    if n <= 0:
        why.add('too_small')
        return 'refused', why
    notional = n * px * mult
    partial = False
    # ---- liquidity ----
    if cls == 'option':
        oi, vol = q.get('open_interest'), q.get('volume')
        if oi is None or oi < R['liquidity.option_min_open_interest']:
            why.add('liquidity_open_interest')
        if not bid or bid <= 0:
            why.add('liquidity_zero_bid')
        elif two_sided and (ask - bid) > R['liquidity.option_max_spread_of_mid'] * mid:
            why.add('liquidity_wide_spread')
        known = [x for x in (oi, vol) if x is not None]
        if known and n > R['liquidity.option_max_contracts_fraction'] * min(known):
            why.add('liquidity_contracts_cap')
    else:
        adv = q.get('adv_usd')
        if adv is None:
            if R['liquidity.on_missing_adv'] == 'refuse':
                why.add('liquidity_unknown')
        elif notional > R['liquidity.max_adv_fraction'] * adv:
            if opening or R['liquidity.closing_over_adv'] != 'partial_fill':
                why.add('liquidity_over_adv')
            else:
                partial = True
                n = round(R['liquidity.max_adv_fraction'] * adv / (px * mult), 8)
                if n <= 0:
                    why.add('too_small')
                notional = n * px * mult
    if why:
        return 'refused', why
    com = R['fills.commission'].get('option_per_contract', 0) * n if cls == 'option' else R['fills.commission'].get(cls, 0) * notional
    sign = 1 if buying else -1
    cash = round(book['cash'] - sign * notional - com, 2)
    qty = round(held + sign * n, 8)
    # ---- post-trade limits for opening orders, valued independently at this quote's mid and the book's other marks ----
    if opening:
        equity, gross = cash, 0.0
        for s, p in book['positions'].items():
            if s != sym:
                v = p['qty'] * p['mark'] * p.get('multiplier', 1)
                equity += v
                gross += abs(v)
        mine = qty * mid * mult
        equity += mine
        gross += abs(mine)
        equity = round(equity, 2)
        if equity <= 0:
            return 'refused', {'division_equity'}
        share, lev = abs(mine) / equity, gross / equity
        if share > D['max_position'] + 1e-9:
            why.add('division_max_position')
        if lev > D['max_leverage'] + 1e-9 or (D['max_leverage'] <= 1.0 and cash < -0.005):
            why.add('division_max_leverage')
        if own.get('max_position') is not None and share > own['max_position'] + 1e-9:
            why.add('own_limit_max_position')
        if own.get('max_leverage') is not None and lev > own['max_leverage'] + 1e-9:
            why.add('own_limit_max_leverage')
        if why:
            return 'refused', why
    return 'filled', {'price': round(px, 8), 'mid': round(mid, 8), 'qty': n, 'notional': round(notional, 2), 'commission': round(com, 2),
                      'cost': round(abs(px - mid) * n * mult + com, 2), 'cash': cash, 'position_qty': qty, 'price_basis': basis,
                      'partial': partial}
