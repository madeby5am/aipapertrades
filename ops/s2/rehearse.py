"""An ACCELERATED, SYNTHETIC rehearsal (offline). It is not the planned public dry run and not observed trading days:
no real model, no real price, no real time passes. It runs every scheduled check-in of N consecutive session dates in
seconds, with fake models and generated quotes, through the same one-slot entrypoint a scheduler would call
(checkin.run_slot: state rebuilt from the record each time), then checks the record (replay, status, watchdog, digests).

The shipped rules cannot run at all while rules are open (a check-in is refused). So this uses TEST stand-ins for the open
rules, taken in memory from the test fixture (tests/fixtures/scenario_basic.json); no config file is changed, and every
output says so. Nothing here decides a rule, and results under TEST values say nothing about results under real rules.
"""
import json
import os
import random
from datetime import date, timedelta

from . import checkin, publish, replay, scenario, schedule, status, watchdog
from .audit import AuditLog
from .canon import iso
from .datapack import build_pack
from .fakes import FakeClock, FakeTransport, FixtureQuotes

LABEL = 'ACCELERATED SYNTHETIC REHEARSAL: fake models, generated quotes, TEST stand-ins for open rules. Not observed trading days.'
SYMBOLS = {'SPY': ('etf', 600.0, 3e10), 'QQQ': ('etf', 520.0, 2e10), 'AGG': ('etf', 98.0, 8e8), 'GLD': ('etf', 260.0, 2e9),
           'NVDA': ('stock', 180.0, 2e10), 'AAPL': ('stock', 230.0, 1e10), 'MSFT': ('stock', 450.0, 1.5e10), 'BTC-USD': ('crypto', 95000.0, 3e10)}


def _answer(rng):
    orders = []
    for _ in range(rng.choice([0, 0, 1, 1, 2])):
        act = rng.choice(['buy', 'buy', 'buy', 'sell', 'short', 'cover'])
        o = {'division': rng.choice(['strict', 'standard', 'unrestricted']), 'action': act, 'symbol': rng.choice(sorted(SYMBOLS)),
             'trigger': 'synthetic', 'reason': 'synthetic rehearsal order'}
        o.update({'amount': rng.choice([2000, 5000, 9000])} if act in ('buy', 'short') else {'fraction': rng.choice([0.5, 1.0])})
        orders.append(o)
    return json.dumps({'orders': orders, 'summary': 'synthetic'})


def run(out_dir, first_day='2027-02-01', sessions=5, seed=20270201):
    scn = scenario.load(scenario.fixture('scenario_basic.json'))
    cfg = scenario.load_config(scn['config_overrides'])               # TEST stand-ins, in memory only
    os.makedirs(out_dir, exist_ok=True)
    audit_path = os.path.join(out_dir, 'audit.jsonl')
    if os.path.exists(audit_path):
        raise FileExistsError(f'{audit_path} exists: use a new output directory')
    days = [date.fromisoformat(first_day) + timedelta(days=i) for i in range(sessions)]
    slots = [t for d in days for t in schedule.slots_for(cfg, d)]
    rng = random.Random(seed)
    n = len(slots)
    script = {p['id']: [{'text': _answer(rng)} for _ in range(n)] for p in cfg.participants()}
    # a few scripted faults, so the rehearsal exercises misses as well as fills (positions are fixed by the seed)
    script['chatgpt'][3] = {'text': 'not json at all'}
    script['gemini'][7] = {'error': 503}
    script['gemini'].insert(8, {'error': 503})
    transport = FakeTransport(cfg.participants(), script)
    index = {t: i for i, t in enumerate(slots)}

    def parts(slot):
        i = index[slot]
        clock = FakeClock(slot)
        r = random.Random(seed * 1000 + i)
        quotes = {}
        for sym, (cls, px, adv) in SYMBOLS.items():
            p = round(px * (1 + 0.0015 * i * r.uniform(-1, 1)), 4)
            q = {'symbol': sym, 'asset_class': cls, 'last': p, 'source': 'synthetic', 'adv_usd': adv, 'halted': r.random() < 0.03,
                 'borrow_available': r.random() < 0.9, 'quote_time': iso(slot + timedelta(seconds=40)), 'fetched_at': iso(slot + timedelta(seconds=42))}
            if cls != 'crypto':
                q['bid'], q['ask'] = round(p * 0.9999, 4), round(p * 1.0001, 4)
            if not (sym == 'GLD' and i % 9 == 4):                       # a missing quote now and then
                quotes[sym] = [q]
        return {'transport': transport, 'quote_source': FixtureQuotes(quotes, clock), 'clock': clock, 'keys': scenario.DRY_KEYS,
                'pack': build_pack(iso(slot - timedelta(seconds=60))), 'own_limits': {}}
    for t in slots:
        checkin.run_slot(audit_path, t, t + timedelta(minutes=5), 'dry_run', parts, cfg)
    records = AuditLog(audit_path).records
    rp = replay.replay(records)
    end = slots[-1] + timedelta(minutes=5)
    wd = watchdog.health(records, end, cfg)
    st = status.report(audit_path, iso(end), cfg, with_readiness=True)
    by_type = {}
    for r in records:
        by_type[r['type']] = by_type.get(r['type'], 0) + 1
    misses = {}
    for r in records:
        if r['type'] == 'miss':
            misses[r['data']['reason']] = misses.get(r['data']['reason'], 0) + 1
    refusals = {}
    for r in records:
        if r['type'] == 'refusal':
            refusals[r['data']['reason']] = refusals.get(r['data']['reason'], 0) + 1
    summary = {'label': LABEL, 'test_values_used_for': sorted(scn['config_overrides']), 'rules_not_final': len(cfg.unresolved()),
               'session_dates': [d.isoformat() for d in days], 'check_ins_scheduled': n, 'check_ins_run': rp['runs'], 'seed': seed,
               'replay': {'deterministic': rp['deterministic'], 'matches': rp['matches'], 'incomplete': len(rp['incomplete'])},
               'watchdog': {'status': wd['status'], 'problems': sorted({p['kind'] for p in wd['problems']}), 'slots': wd.get('slots')},
               'status': {'overall': st['overall'], 'why': st['why'], 'ready_for_live': st['ready_for_live'],
                          'readiness_failing': len(st['readiness_failing'])},
               'records': len(records), 'record_bytes': os.path.getsize(audit_path), 'record_types': dict(sorted(by_type.items())),
               'misses': dict(sorted(misses.items())), 'refusals': dict(sorted(refusals.items())),
               'daily_digests': {d.isoformat(): publish.daily_digest(records, _utc_day(records, d))[1] for d in days},
               'final_standings_overall': rp['final_standings']['overall']}
    with open(os.path.join(out_dir, 'summary.json'), 'w') as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    return summary


def _utc_day(records, d):
    return d.isoformat()
