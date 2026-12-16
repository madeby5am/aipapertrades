"""Launch-readiness check (fails closed). Every blocking item must pass before live mode; manual items are listed for the
owner and cannot be ticked by code. Run: python3 ops/s2/cli.py readiness"""
import json
import os
import tempfile

from . import observe, replay, scenario, schedule
from .config import DEFAULT, Config, Undecided

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
OWN_LIMITS = os.path.join(HERE, 'own_limits.json')
LIVE_FEEDS_BUILT = False      # live quote feed with bid/ask and volume, and the live data/news pack builder: not written yet
SCHEDULER_BUILT = False       # a GitHub Actions workflow for Season 2: deliberately not created (no production schedule changes)
ANCHORING_BUILT = False       # publishing seals/audit and anchoring to an outside timestamp (OpenTimestamps, T4)

MANUAL = [
    'Owner: add ANTHROPIC_API_KEY (and confirm GEMINI/OPENAI keys) as GitHub Actions secrets himself; no chat handles a key (T1).',
    'Owner: prepay or turn on auto top-up for each provider before Feb 1; spending alerts at 80% in each console (budget draft).',
    'Owner: name the outside reviewer (T5) and record it in corrections.reviewer.',
    'Three AIs + owner: rules review and freeze (planned Jan 18): every config entry decided, frozen=true.',
    'Each AI writes its own risk rules (R5) before the dry run: ops/s2/own_limits.json.',
    'Public dry run Feb 1-5 under the frozen rules; replay must match every run.',
    'Owner: confirm the Season 2 runner (ops/s2/) is listed under MIT in LICENSE part 1 (added in this branch, per ops/SEASON2.md T4).',
]


def check(cfg=None, run_dry=True):
    cfg = cfg or Config.load(DEFAULT)
    items = []

    def add(id_, ok, detail, blocking=True):
        items.append({'id': id_, 'ok': bool(ok), 'blocking': blocking, 'detail': detail})

    un = cfg.unresolved()
    by = {}
    for k, s in un.items():
        by.setdefault(s, []).append(k)
    add('rules_frozen', cfg.raw.get('frozen'), 'frozen=true at the rules freeze' if not cfg.raw.get('frozen') else 'frozen')
    add('rules_decided', not un, {s: sorted(v) for s, v in sorted(by.items())} or 'all decided')
    try:
        ps = cfg.participants()
    except Undecided as e:
        ps = []
        add('participants', False, str(e))
    bad = [p['id'] for p in ps if not p.get('model_id') or not p.get('accept_reported')]
    add('models_pinned', ps and not bad, 'unpinned: ' + ', '.join(bad) if bad else 'every AI has an explicit model ID')
    prices = cfg.get('budget.price_per_mtok_usd', need=False) or {}
    nop = [p['id'] for p in ps if p.get('model_id') not in prices]
    add('model_prices_known', ps and not nop, 'no price for: ' + ', '.join(nop) if nop else 'all priced')
    cnt = schedule.slot_count(cfg)
    add('schedule_complete', cnt['complete'], cnt)
    est = observe.estimate(cfg)
    add('budget_estimate_within_cap', est['complete'] and est['total_known_usd'] <= est['cap_usd'], est)
    add('loss_rule_decided', cfg.entries['scoring.loss_rule']['value'] is not None, cfg.entries['scoring.loss_rule'].get('source'))
    add('outside_reviewer', cfg.entries['corrections.reviewer']['value'] is not None, 'T5')
    add('own_risk_rules', os.path.exists(OWN_LIMITS), 'R5: each AI writes its own risk rules (ops/s2/own_limits.json)')
    add('live_feeds', LIVE_FEEDS_BUILT, 'live quotes with bid/ask, volume (ADV) and option OI, plus the shared data/news pack builder')
    add('scheduler', SCHEDULER_BUILT, 'Season 2 workflow (deliberately not created in this build)')
    add('seal_publication_and_anchoring', ANCHORING_BUILT, 'publish seal hashes before fills and anchor daily audit files (OpenTimestamps)')
    lic = open(os.path.join(ROOT, 'LICENSE')).read()
    add('license_lists_s2', 'ops/s2/' in lic, 'LICENSE part 1 lists the Season 2 runner files', blocking=False)
    if run_dry:
        scn = scenario.load(scenario.fixture('scenario_basic.json'))
        with tempfile.TemporaryDirectory() as d:
            _, _, audit, _ = scenario.run(scn, os.path.join(d, 'audit.jsonl'))
            rp = replay.replay(audit.records)
        add('dry_run_replays_exactly', rp['deterministic'] and rp['matches'] == rp['runs'], {k: rp[k] for k in ('runs', 'matches')})
    ready = all(i['ok'] for i in items if i['blocking'])
    return {'ready_for_live': ready, 'items': items, 'manual': MANUAL, 'label': cfg.label()}


def text(rep):
    lines = [f'READY FOR LIVE: {"YES" if rep["ready_for_live"] else "NO (fails closed)"}', '']
    for i in rep['items']:
        d = i['detail'] if isinstance(i['detail'], str) else json.dumps(i['detail'], sort_keys=True)
        lines.append(f'[{"x" if i["ok"] else " "}] {i["id"]}{"" if i["blocking"] else " (non-blocking)"}: {d[:400]}')
    lines += ['', 'Manual (owner / three AIs):'] + [f'[ ] {m}' for m in rep['manual']]
    return '\n'.join(lines)
