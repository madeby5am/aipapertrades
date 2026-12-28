"""Launch-readiness check (fails closed). Every blocking item must pass before live mode; manual items are listed for the
owner and cannot be ticked by code. Run: python3 ops/s2/cli.py readiness"""
import json
import os
import tempfile

from . import book, decision, fills, observe, prompt, replay, scenario, schedule
from .canon import sha
from .config import DEFAULT, Config, Undecided

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
OWN_LIMITS = os.path.join(HERE, 'own_limits.json')
LIVE_FEEDS_BUILT = False      # live quote feed with bid/ask and volume, and the live data/news pack builder: not written yet
SCHEDULER_BUILT = False       # a GitHub Actions workflow for Season 2: deliberately not created (no production schedule changes)
PUBLISHER_BUILT = False       # T2: a real (non-local) seal publisher for the destination the owner chooses: not written
ANCHORING_BUILT = False       # T4: anchoring the daily digest to an outside timestamp and VERIFYING its proof: not written
WATCHDOG_ALERTS_BUILT = False # the watchdog's alert sender and its outside scheduler: not written (the detector is: watchdog.py)


def _runner_has(name):
    from . import runner   # imported here: runner imports this module
    return callable(getattr(runner, name, None))


def _watchdog_detector_ok():
    """Offline self-test of the detector: the golden dry run (two check-ins on Feb 8, 2027), judged against a TEST schedule of
    three slots that day, is healthy right after its runs and shows the third slot missed once the next day's first slot began."""
    from . import watchdog
    scn = scenario.load(scenario.fixture('scenario_basic.json'))
    over = {**scn['config_overrides'],
            'season.dry_run': {'value': ['2027-02-08', '2027-02-08'], 'status': 'provisional', 'source': 'TEST self-test'},
            'schedule.weekday_et': {'value': ['09:35', '10:30', '11:30'], 'status': 'provisional', 'source': 'TEST self-test'}}
    c = scenario.load_config(over)
    with tempfile.TemporaryDirectory() as d:
        _, _, audit, _ = scenario.run(scn, os.path.join(d, 'audit.jsonl'))
        fine = watchdog.health(audit.records, '2027-02-08T16:00:00Z', c)
        late = watchdog.health(audit.records, '2027-02-09T14:36:00Z', c)
    return (fine['status'] == 'ok' and late['status'] == 'problems'
            and [p['slot'] for p in late['problems'] if p['kind'] == 'missed_slot'] == ['2027-02-08T16:30:00Z'])


def own_limits():
    """The AIs' own risk rules (R5) as written in ops/s2/own_limits.json; None while the file does not exist."""
    if not os.path.exists(OWN_LIMITS):
        return None
    with open(OWN_LIMITS) as f:
        return json.load(f)


def _halts_and_borrow_selftest(cfg):
    """Engine self-test on a self-contained test division (no Season 2 rule is used or decided here)."""
    from . import runner   # imported here: runner imports this module
    R = runner.fill_rules(cfg)
    R['divisions'] = {'t': {'allow': ['stock', 'etf'], 'max_position': 1.0, 'max_leverage': 2.0, 'allow_short': True,
                            'deny_leveraged_etf': False}}
    q = {'symbol': 'X', 'asset_class': 'stock', 'last': 10.0, 'bid': 9.99, 'ask': 10.01, 'source': 'selftest', 'adv_usd': 1e12,
         'quote_time': '2027-01-01T15:00:40Z', 'fetched_at': '2027-01-01T15:00:42Z'}
    run = lambda act, **f: fills.execute(book.new_book(100000), {'division': 't', 'action': act, 'symbol': 'X', 'amount': 1000},  # noqa: E731
                                         dict(q, **f), '2027-01-01T15:00:00Z', '2027-01-01T15:00:42Z', R)[1]
    want = [(run('buy', halted=True), 'halted'), (run('short', halted=True, borrow_available=True), 'halted'),
            (run('short', borrow_available=False), 'borrow_unavailable'), (run('short'), 'borrow_unknown')]
    ok = all(r['status'] == 'refused' and r['reason'] == why and r['counted'] is False for r, why in want)
    return ok and run('short', borrow_available=True)['status'] == 'filled' and run('buy', halted=False)['status'] == 'filled'


# Launch requirements from the written plan that the first build did not cover (readiness review, Dec 17). Their sources are
# PROPOSALS: the Nov 1 plan (ops/SEASON2.md) is headed "owner's approval pending" and the Oct 31 items were agreed by the
# three AIs, not approved by the owner. Listing them here only makes live mode wait for them; it decides nothing. Each check
# looks at the code itself (a capability or an offline self-test), so an item cannot pass until the behaviour exists.
# 'choices' lists what must be decided before the behaviour can be built without guessing.
REQUIREMENTS = [
    {'id': 'option_expiry', 'source': "three-AI proposal, Oct 31 (ops/review/SEASON2_DECISIONS.md): corporate actions incl. 'expiries handled'; owner approval pending",
     'check': lambda cfg: callable(getattr(book, 'settle_expired_options', None)),
     'choices': ["settlement price: the underlying's official close on expiry day, or the last trade before expiry",
                 'in-the-money options: settled in cash at intrinsic value, or exercised into shares',
                 'when settlement runs: the first check-in after the close of expiry day, or a dedicated run']},
    {'id': 'limit_stop_orders', 'source': 'R2, three-AI proposal, Oct 31: limit orders fill only when the market trades through the limit '
                                         'with volume after the order, partial fills possible; owner approval pending',
     'check': lambda cfg: {'limit', 'stop'} <= set(decision.ACTIONS) | set(getattr(decision, 'ORDER_TYPES', ())),
     'choices': ['fill price: the limit price, or the trade-through price', 'partial-fill size: what share of the volume traded after the order',
                 'order lifetime: this check-in only, end of day, or good-till-cancelled', 'stop orders: allowed at all, trigger price, fill rule']},
    {'id': 'halts_and_borrow_failures', 'source': 'T7 in the Nov 1 plan (owner approval pending): golden-test simulator incl. halts and borrow '
                                                 'failures; hard-to-borrow names (three-AI proposal, Oct 31)',
     'check': _halts_and_borrow_selftest, 'choices': []},
    {'id': 'market_impact', 'source': "ops/SEASON2.md Realism: 'market impact from live order-book depth where available, labelled "
                                      "size-based estimate elsewhere' (Nov 1 plan, owner approval pending; ChatGPT's model: 'to settle before launch')",
     'check': lambda cfg: callable(getattr(fills, 'market_impact', None)),
     'choices': ['depth source (which feed gives order-book depth)', 'size-based estimate formula and its parameters',
                 'whether halts and queue position are part of it (ChatGPT) or covered by fixed costs (Gemini)']},
    {'id': 'run_time_limit', 'source': "ops/SEASON2.md Nov 19 lessons (three AIs, Nov 19): 'a time limit on every step and on the whole run'",
     'check': lambda cfg: _runner_has('check_run_deadline'),
     'choices': ['whole-run limit (Season 1 used 24 min inside a 30-min job: a precedent, not a Season 2 decision)',
                 'at the limit: AIs not yet sealed recorded as misses and the run completes, or the run stops']},
    {'id': 'watchdog', 'source': "ops/SEASON2.md Nov 19 lessons (three AIs, Nov 19): 'an independent watchdog outside the run'",
     'check': lambda cfg: (_watchdog_detector_ok() and WATCHDOG_ALERTS_BUILT and cfg.status('watchdog.alert_channel') == 'decided'),
     'choices': ['the detector is built and self-tested (ops/s2/watchdog.py); decide where alerts go (watchdog.alert_channel), '
                 'how many AI misses should alert and how often to remind; then build the sender and an outside scheduler']},
    {'id': 'event_checkins', 'source': 'R4, three-AI proposal, Oct 31: event check-ins within 15 minutes of a big event; owner approval pending',
     'check': lambda cfg: callable(getattr(schedule, 'event_slots', None)),
     'choices': ['data source and polling interval for the S&P 500 / Nasdaq / VIX moves',
                 'what counts as a central-bank surprise and which timestamped source defines it']},
]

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
    ids = {p['id'] for p in ps}
    try:
        written = own_limits()
    except ValueError as e:
        written, why = None, [f'not valid JSON: {e}']
    else:
        why = (['ops/s2/own_limits.json does not exist yet'] if written is None else
               fills.own_limits_problems(written, ids) + [f'{p}: no rules written' for p in sorted(ids - set(written or {}))])
    add('own_risk_rules', not why, 'R5 (proposal): every AI has valid own risk rules in ops/s2/own_limits.json' if not why else
        'R5 (proposal): ' + '; '.join(why[:6]))
    add('live_feeds', LIVE_FEEDS_BUILT, 'not built: the feed is an open decision. The contract any adapter must pass exists '
        '(feeds.check_source / cli.py feedcheck); still missing: the chosen feed, its adapter and the shared data/news pack builder')
    add('scheduler', SCHEDULER_BUILT, 'the one-slot entrypoint exists (checkin.run_slot / cli.py checkin: state from the record, '
        'scheduled slots only); the workflow that would call it is deliberately not created, and catch-up of missed slots is open')
    add('seal_publication', PUBLISHER_BUILT and cfg.status('publication.seal_destination') == 'decided',
        'T2 (proposal): the runner already builds each seal manifest and refuses to fill without a publisher receipt; '
        'missing: the destination (publication.seal_destination, open) and a real publisher for it')
    add('outside_timestamp_anchoring', ANCHORING_BUILT and cfg.status('publication.anchor_service') == 'decided',
        'T4 (proposal): daily digests exist (cli.py digest) but are NOT anchored; missing: the service '
        '(publication.anchor_service, open), anchoring, and verifying the proof. No time here is an outside timestamp')
    for req in REQUIREMENTS:
        choices = list(req['choices'])
        try:
            ok = bool(req['check'](cfg))
        except Exception as e:   # a failing self-test is a failed requirement, never a pass
            ok = False
            choices.append(f'self-test error: {type(e).__name__}: {str(e)[:120]}')
        add(req['id'], ok, 'built and self-tested' if ok else
            'not built. Source: ' + req['source'] + ('. Decide first: ' + '; '.join(choices) if choices else ''))
    try:
        text = prompt.system_text()
        approved = (cfg.status('prompts.approved_system_sha') == 'decided' and cfg.get('prompts.approved_system_sha') == sha(text)
                    and 'DRAFT' not in text)
        add('prompt_approved', approved, 'the approved hash matches the prompt text' if approved else
            f'prompt text sha256 {sha(text)[:16]}... is not the approved one (prompts.approved_system_sha) or is still marked DRAFT')
    except Exception as e:
        add('prompt_approved', False, f'cannot verify the prompt: {type(e).__name__}')
    with open(os.path.join(ROOT, 'LICENSE')) as f:
        lic = f.read()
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
