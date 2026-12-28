"""Seeded generator of fill cases for the invariant tests: mostly valid orders (so fills are well covered), with invalid
and boundary values mixed in. Deterministic for a given random.Random."""
SYMS = ['AAA', 'BBB', 'SPY', 'BTC-USD', 'ZZZ']
GOOD_QT, SEALED, FILL_AT = '2027-02-08T14:35:40Z', '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z'


def case(rng):
    sym = rng.choice(SYMS)
    cls = {'SPY': 'etf', 'BTC-USD': 'crypto'}.get(sym) or rng.choice(['stock', 'stock', 'etf', 'crypto', 'option'])
    last = round(rng.choice([0.5, 12.5, 100.0, 600.0, 95000.0]) * rng.uniform(0.8, 1.25), 4)
    # quote times around the minimum delay (sealed 14:35:03 + 5 s = :08): at it, just after it, well after it, before it
    q = {'symbol': sym, 'asset_class': cls, 'last': last, 'source': 'fuzz', 'fetched_at': FILL_AT,
         'quote_time': rng.choices([GOOD_QT, '2027-02-08T14:35:09Z', '2027-02-08T14:35:14Z', '2027-02-08T14:35:08Z', '2027-02-08T14:35:05Z',
                                    '2027-02-08T14:34:42Z'], [80, 4, 4, 4, 4, 4])[0]}
    if rng.random() < 0.85:
        sp = rng.choice([0.0001, 0.001, 0.02, 0.05, 0.06])
        q['bid'], q['ask'] = round(last * (1 - sp), 6), round(last * (1 + sp), 6)
    if rng.random() < 0.9:
        q['adv_usd'] = rng.choice([2e4, 1e6, 1e9, 3e10])
    if rng.random() < 0.15:
        q['halted'] = rng.random() < 0.4
    if rng.random() < 0.75:
        q['borrow_available'] = rng.random() < 0.8
    if rng.random() < 0.08:
        q['delayed'] = rng.random() < 0.6
    if rng.random() < 0.1:
        q['leveraged'] = rng.random() < 0.6
    if cls == 'option':
        q['multiplier'] = 100
        if rng.random() < 0.95:
            q['open_interest'] = rng.choice([499, 500, 5000])
        if rng.random() < 0.9:
            q['volume'] = rng.choice([5, 400, 3000])
    book = {'cash': round(rng.choice([100000.0, 60000.0, 5000.0, -20000.0, 0.0]), 2), 'start': 100000.0, 'positions': {},
            'refused_attempts': 0, 'refused_by_reason': {}, 'breaches': 0, 'equity_history': []}
    for s in rng.sample(SYMS, rng.randint(0, 3)):
        long = rng.random() < 0.7
        book['positions'][s] = {'qty': round((1 if long else -1) * rng.choice([1.0, 10.0, 37.5, 200.0]), 8), 'avg': 50.0,
                                'mark': round(rng.choice([5.0, 50.0, 400.0]), 4), 'asset_class': 'stock', 'multiplier': 1}
    if sym in book['positions']:
        book['positions'][sym].update(asset_class=cls, multiplier=q.get('multiplier', 1))
    held = book['positions'].get(sym, {}).get('qty', 0.0)
    act = rng.choices(['buy', 'short', 'sell' if held >= 0 else 'cover', rng.choice(['sell', 'cover'])], [45, 20, 25, 10])[0]
    o = {'division': rng.choice(['strict', 'standard', 'unrestricted', 'unrestricted']), 'action': act, 'symbol': sym, 'trigger': 't', 'reason': 'r'}
    if act in ('buy', 'short'):
        o['amount'] = round(rng.choice([0.01, 500.0, 5000.0, 9999.0, 10000.0, 20000.0, 35000.0, 250000.0]), 2)
    else:
        o['fraction'] = rng.choice([0.000001, 0.25, 0.5, 1.0])
    own = rng.choices([None, {'max_position': 0.05}, {'max_leverage': 1.2}, {'deny_symbols': [sym]}], [70, 10, 10, 10])[0]
    # fill times giving quote ages of 2 s, 59 s, 61 s and 110 s for the usual quote time (limit: 60 s)
    fill_at = rng.choices([FILL_AT, '2027-02-08T14:36:39Z', '2027-02-08T14:36:41Z', '2027-02-08T14:37:30Z'], [85, 5, 5, 5])[0]
    return book, o, q, own, SEALED, fill_at
