"""One Season 2 check-in, end to end, for every participant through the same path:

  shared data pack -> the same prompt (own name and books only) -> each AI's pinned model -> parse -> SEAL every decision
  (AIs and benchmarks) and publish the seal hashes -> only then fetch ONE set of post-decision quotes -> fill every sealed
  order at those same quotes -> mark to market -> standings -> audit.

Modes: 'dry_run' (fake transport and fixture feeds; output labelled with every rule that is not final) and 'live', which
refuses unless the rules are frozen and decided, keys exist, and live feeds are wired (they are not yet: see README).
apply_run() is the deterministic part; replay.py calls the very same function on recorded inputs.
"""
import copy
import math
import random
import time
from datetime import date, timedelta

from . import book as B
from . import datapack, decision, fills, participants, prompt, provenance, publish, readiness, scoring
from . import observe
from .canon import iso, sha, utc

BENCH_INDEX, BENCH_6040, BENCH_RANDOM = 'bench:index', 'bench:sixty_forty', 'bench:random'
BENCH_DIVISION = {'label': 'Benchmark', 'max_position': 1.0, 'max_leverage': 1.0, 'allow': ['stock', 'etf', 'crypto'],
                  'deny_leveraged_etf': False, 'allow_short': False}


class LiveNotReady(Exception):
    pass


class DuplicateRun(Exception):
    pass


class StateMismatch(Exception):
    pass


def state_from_record(records):
    """The state the audit record implies (replay of every completed run). The record is the single source of truth."""
    from . import replay
    return replay.replay(records, use_corrections=False)['state']


def comparable(state):
    """The parts of a state that the record determines (the runner's own run list is bookkeeping, checked separately)."""
    return {k: v for k, v in state.items() if k != 'runs'}


def new_state(cfg, own_limits=None):
    start = cfg.get('book.start_cash')
    divs = sorted(cfg.get('divisions'))
    st = {'books': {}, 'own_limits': own_limits or {}, 'runs': [], 'last_financing_day': None}
    for p in cfg.participants():
        st['books'][p['id']] = {d: B.new_book(start) for d in divs}
    st['books'][BENCH_INDEX] = {'benchmark': B.new_book(start)}
    st['books'][BENCH_6040] = {'benchmark': B.new_book(start)}
    st['books'][BENCH_RANDOM] = {d: B.new_book(start) for d in divs}
    return st


def fill_rules(cfg):
    R = fills.rules(cfg)
    R['divisions'] = {**R['divisions'], 'benchmark': BENCH_DIVISION}
    return R


def books_view(books):
    out = {}
    for d, b in sorted(books.items()):
        out[d] = {'cash': b['cash'], 'start': b['start'], 'equity': b['equity_history'][-1]['equity'] if b['equity_history'] else b['start'],
                  'positions': {s: {'qty': p['qty'], 'avg': round(p['avg'], 6), 'mark': p.get('mark')} for s, p in sorted(b['positions'].items())}}
    return out


# ---------------- benchmark decisions (deterministic, sealed like the AIs') ----------------

def benchmark_orders(cfg, state, run_id):
    bm = cfg.get('benchmarks')
    out = {}
    for pid, key in ((BENCH_INDEX, 'index'), (BENCH_6040, 'sixty_forty')):
        b = state['books'][pid]['benchmark']
        # buy-and-hold: until EVERY leg is held, keep ordering the legs still missing (a leg can miss on a data gap)
        out[pid] = [] if b.get('initialized') else [
            {'division': 'benchmark', 'action': 'buy', 'symbol': s, 'amount': round(w * b['start'] * 0.995, 2),
             'trigger': 'benchmark', 'reason': f'{key} buy and hold'}
            for s, w in sorted(bm[key]['weights'].items()) if s not in b['positions']]
    r = bm['random']
    orders = []
    for div in sorted(cfg.get('divisions')):
        rng = random.Random(int(sha(f'{r["seed"]}|{run_id}|{div}')[:16], 16))
        b = state['books'][BENCH_RANDOM][div]
        if rng.random() < r['trade_probability']:
            s = rng.choice(sorted(r['universe']))
            eq = b['equity_history'][-1]['equity'] if b['equity_history'] else b['start']
            if s in b['positions'] and b['positions'][s]['qty'] > 0:
                orders.append({'division': div, 'action': 'sell', 'symbol': s, 'fraction': 1.0, 'trigger': 'random', 'reason': 'random trader'})
            else:
                orders.append({'division': div, 'action': 'buy', 'symbol': s, 'amount': round(eq * r['max_position'] * 0.9, 2),
                               'trigger': 'random', 'reason': 'random trader'})
    out[BENCH_RANDOM] = orders
    return out


# ---------------- the deterministic part: shared by the runner and by replay ----------------

def apply_run(cfg, state, slot, sealed, quotes, corporate_actions=()):
    """sealed: [(decision, seal_hash)]; quotes: {symbol: quote}. Returns (state, events, standings)."""
    st = copy.deepcopy(state)
    R = fill_rules(cfg)
    slot = utc(slot)
    events = []
    # financing once per UTC day, for the days since the last accrual
    day = slot.date()
    if st['last_financing_day'] and day.isoformat() < st['last_financing_day']:
        day = date.fromisoformat(st['last_financing_day'])     # never move the financing day backwards
    if st['last_financing_day'] and day.isoformat() > st['last_financing_day']:
        days = (day - date.fromisoformat(st['last_financing_day'])).days
        rates = {'margin': cfg.get('financing.margin_rate_apr'), 'borrow': cfg.get('financing.borrow_fee_apr'), 'cash': cfg.get('financing.cash_rate_apr')}
        for pid in sorted(st['books']):
            for div in sorted(st['books'][pid]):
                st['books'][pid][div], f = B.accrue_financing(st['books'][pid][div], days, rates)
                if f['net']:
                    events.append({'kind': 'financing', 'participant': pid, 'division': div, **f})
    st['last_financing_day'] = day.isoformat()
    for ca in corporate_actions:
        for pid in sorted(st['books']):
            for div in sorted(st['books'][pid]):
                st['books'][pid][div], r = B.corporate_action(st['books'][pid][div], ca['symbol'], ca['kind'], ca['amount'])
                if r:   # the action's own kind (dividend, split) is kept as ca_kind: it must not overwrite the event kind
                    events.append({'kind': 'corporate_action', 'participant': pid, 'division': div,
                                   **{('ca_kind' if k == 'kind' else k): v for k, v in r.items()}})
    for dec, seal_hash in sorted(sealed, key=lambda x: x[0]['participant']):
        sealed_at = decision.verify(dec, seal_hash)      # raises SealError on any change after sealing
        pid = dec['participant']
        own = st['own_limits'].get(pid)
        for i, o in enumerate(dec['orders']):
            bk = st['books'][pid][o['division']]
            q = quotes.get(o['symbol'])
            fill_at = q['fetched_at'] if q else slot
            marks = {s: quotes[s]['mid'] for s in quotes if quotes[s].get('mid') is not None}
            nb, res = fills.execute(bk, o, q, sealed_at, fill_at, R, own, marks)
            st['books'][pid][o['division']] = nb
            events.append({'kind': 'fill' if res['status'] == 'filled' else 'refusal', 'participant': pid, 'order_index': i,
                           'seal': seal_hash, 'order': o, **res})
    bm = cfg.get('benchmarks')
    for pid, key in ((BENCH_INDEX, 'index'), (BENCH_6040, 'sixty_forty')):
        b = st['books'][pid]['benchmark']
        if not b.get('initialized') and all(s in b['positions'] for s in bm[key]['weights']):
            b['initialized'] = True
    marks = {s: q['mid'] for s, q in quotes.items() if q.get('mid') is not None}
    for pid in sorted(st['books']):
        for div in sorted(st['books'][pid]):
            b = B.set_marks(st['books'][pid][div], marks, slot)
            stale = sorted(s for s in b['positions'] if s not in marks)
            halted = sorted(s for s in b['positions'] if (quotes.get(s) or {}).get('halted'))   # marked at the feed's last price
            b['equity_history'].append({'at': iso(slot), 'equity': B.value(b), **({'stale_marks': stale} if stale else {}),
                                        **({'halted': halted} if halted else {})})
            st['books'][pid][div] = b
    ids = [p['id'] for p in cfg.participants()]
    stand = scoring.standings(cfg, {i: st['books'][i] for i in ids},
                              {'index': st['books'][BENCH_INDEX], 'sixty_forty': st['books'][BENCH_6040], 'random': st['books'][BENCH_RANDOM]})
    return st, events, stand


PREFLIGHT_RULES = ('scoring.loss_rule', 'scoring.floors', 'scoring.breach_makes_ineligible', 'scoring.show_biggest_profit',
                   'financing.margin_rate_apr', 'financing.borrow_fee_apr', 'financing.cash_rate_apr', 'benchmarks', 'divisions',
                   'decisions.max_orders', 'decisions.reason_max_chars', 'inputs.max_pack_age_s', 'inputs.search_mode',
                   'budget.cap_usd', 'budget.alert_fraction', 'budget.over_cap_action', 'book.start_cash')


def preflight(cfg):
    """Every rule a run reads is read here first, BEFORE any record or model call, so an open rule (Undecided) can never
    stop a run halfway, after its seals are published. Reading is all it does: nothing is defaulted."""
    for k in PREFLIGHT_RULES:
        cfg.get(k)
    fills.rules(cfg)                 # fills.*, liquidity.*, divisions
    participants.call_cfg(cfg)       # participants.* (max tokens, timeout, retries, retry wait)
    cfg.participants()


def quote_receipt_problem(q, received_at, max_age_s):
    """Checked against the runner's own receipt time: a feed may not claim a fetch time after it was received, and a quote
    older than the fill age limit when received is not used."""
    if utc(q['fetched_at']) > utc(received_at):
        return 'fetched_after_received'
    if (utc(received_at) - utc(q['quote_time'])).total_seconds() > max_age_s:
        return 'stale_on_receipt'
    return None


def check_corporate_actions(cas):
    """Corporate actions are inputs: each must be a split with a finite ratio > 0 or a dividend with a finite amount >= 0."""
    for ca in cas:
        amt = ca.get('amount') if isinstance(ca, dict) else None
        ok = (isinstance(ca, dict) and isinstance(ca.get('symbol'), str) and ca.get('kind') in ('split', 'dividend')
              and isinstance(amt, (int, float)) and not isinstance(amt, bool) and math.isfinite(amt)
              and (amt > 0 if ca['kind'] == 'split' else amt >= 0))
        if not ok:
            raise ValueError(f'invalid corporate action {str(ca)[:120]}')


def with_mid(q):
    q = dict(q)
    if q.get('bid') and q.get('ask') and q['bid'] > 0 and q['ask'] >= q['bid']:
        q['mid'] = (q['bid'] + q['ask']) / 2
    else:
        q['mid'] = q.get('last')
    return q


# ---------------- one check-in ----------------

def run_checkin(cfg, state, slot, audit, *, mode, transport, quote_source, pack, clock, keys=None, run_id=None, corporate_actions=(),
                publisher=None):
    if mode not in ('dry_run', 'live'):
        raise ValueError('mode must be dry_run or live')
    if mode == 'live':
        cfg.assert_final()                                    # fail closed: no live run on proposals
        rep = readiness.check(cfg, run_dry=False)             # the same gates as `cli.py live`: feeds, scheduler, anchoring, ...
        if not rep['ready_for_live']:
            raise LiveNotReady('not ready: ' + ', '.join(i['id'] for i in rep['items'] if i['blocking'] and not i['ok']))
        if getattr(quote_source, 'fixture', False) or not callable(transport) or transport is not participants.urllib_transport:
            raise LiveNotReady('live mode needs the real model transport and a live quote source')
        if publisher is None or getattr(publisher, 'kind', 'local') == 'local':
            raise LiveNotReady('live mode needs a real seal publisher (T2); a local directory is not a publication')
        if sha(prompt.system_text()) != cfg.get('prompts.approved_system_sha'):
            raise LiveNotReady('the system prompt on disk is not the approved text')
        if state['own_limits'] != readiness.own_limits():
            raise LiveNotReady("the AIs' own risk rules in the state differ from ops/s2/own_limits.json")
    preflight(cfg)
    bad = fills.own_limits_problems(state['own_limits'], {p['id'] for p in cfg.participants()})
    if bad:   # checked before any record: a malformed rule would crash the run after its seals, or go unenforced
        raise ValueError('invalid own risk rules: ' + '; '.join(bad))
    slot = utc(slot)
    check_corporate_actions(corporate_actions)                # bad input stops here, before any record or model call
    # the caller's state must be exactly what the record implies: a state that was never saved after a completed run (a
    # crash at the wrong moment) would apply that slot twice and make the record impossible to replay
    expected = state_from_record(audit.records) if audit.records else None
    if expected is None:   # no committed run in this record: the only valid start is the fresh state the rules give
        expected = new_state(cfg, state['own_limits'])
    if sha(comparable(expected)) != sha(comparable(state)):
        raise StateMismatch('the state given does not match the audit record (a record with no committed run needs a fresh '
                            'state); rebuild it with state_from_record()')
    # committed = its standings are recorded: the SAME definition replay uses. (A run cut between its standings and its
    # run_end is committed: its slot is never run again.)
    finished = {r['data']['run_id'] for r in audit.records if r['type'] == 'standings'}
    done_slots = {r['data']['slot'] for r in audit.records if r['type'] == 'run_start' and r['data']['run_id'] in finished}
    if iso(slot) in done_slots:
        raise DuplicateRun(f'slot {iso(slot)} already has a completed run; a crashed run may be retried, a completed one not')
    if state['runs'] and slot < utc(state['runs'][-1]['slot']):
        # a run never goes back in time (equity history, financing); a retry of the SAME slot is allowed
        raise ValueError(f'slot {iso(slot)} is older than the last completed run ({state["runs"][-1]["slot"]})')
    used = {r['data'].get('run_id') for r in audit.records if r['type'] == 'run_start'}
    if run_id is not None:
        if run_id in used:
            raise DuplicateRun(f'run_id {run_id} is already in the audit record')
    else:   # a retry of the same slot (e.g. after a crash) gets its own id: -r2, -r3, ...
        base, n = f's2-{iso(slot)}', 1
        run_id = base
        while run_id in used:
            n += 1
            run_id = f'{base}-r{n}'
    label = cfg.label()
    audit.append('run_start', clock(), {'run_id': run_id, 'slot': iso(slot), 'mode': mode, 'label': label,
                                       'own_limits': state['own_limits'], 'provisional_output': not label['final'],
                                       'runner': provenance.runner_info()})
    audit.append('config', clock(), {'run_id': run_id, 'sha': cfg.sha, 'raw': cfg.raw})
    datapack.validate(pack, slot, cfg.get('inputs.max_pack_age_s'))
    psha = datapack.pack_sha(pack)
    audit.append('datapack', clock(), {'run_id': run_id, 'sha': psha, 'pack': pack})

    budget = observe.budget_status(cfg, audit.records, slot)
    audit.append('budget', clock(), {'run_id': run_id, **budget})
    skip_all = budget['action'] in ('stop', 'cut_this_slot')   # equal for every AI, never one AI alone
    cc = participants.call_cfg(cfg)
    sealed = []
    for p in cfg.participants():
        pid = p['id']
        system, user, meta = prompt.render(cfg, pack, iso(slot), p['label'], books_view(state['books'][pid]), state['own_limits'].get(pid))
        audit.append('prompt', clock(), {'run_id': run_id, 'participant': pid, 'model_id': p.get('model_id'), 'system': system,
                                         'user': user, **meta, 'pack_sha': psha,
                                         'tools_offered': [], 'search_mode': cfg.get('inputs.search_mode')})
        orders, summary, reply_text, status = [], '', '', 'answered'
        if skip_all:
            status = 'skipped_budget'
            audit.append('miss', clock(), {'run_id': run_id, 'participant': pid, 'reason': 'budget_' + budget['action']})
        else:
            try:
                r = participants.ask(p, system, user, transport, cc, keys=keys,
                                     sleep=(lambda s: None) if mode == 'dry_run' else time.sleep)
                reply_text = r['text']
                audit.append('model_call', clock(), {'run_id': run_id, 'participant': pid, 'ok': True, 'model_requested': p['model_id'],
                                                     'model_reported': r['reported_model'], 'tokens_in': r['tokens_in'], 'tokens_out': r['tokens_out'],
                                                     'cost_usd': r['cost_usd'], 'attempts': r['attempts'], 'latency_s': r['latency_s'],
                                                     'retry_wait_s': r['retry_wait_s'],
                                                     'reply': reply_text})
                try:
                    parsed = decision.parse(reply_text, cfg)
                except Exception:   # belt and braces: no answer, however odd, may stop the check-in for the other AIs
                    parsed = None
                if parsed is None:
                    status = 'unparseable'
                    audit.append('miss', clock(), {'run_id': run_id, 'participant': pid, 'reason': 'unparseable'})
                else:
                    orders, rejected, summary = parsed
                    for rj in rejected:   # a malformed order is not an attempt to break a limit (R5): listed, never counted
                        audit.append('refusal', clock(), {'run_id': run_id, 'participant': pid, 'reason': 'invalid_order', 'counted': False, **rj})
            except participants.ModelMiss as m:
                status = m.reason
                audit.append('model_call', clock(), {'run_id': run_id, 'participant': pid, 'ok': False, 'model_requested': p.get('model_id'),
                                                     'model_reported': m.reported_model if isinstance(m.reported_model, str) else None,
                                                     'reason': m.reason, 'detail': m.detail[:300],
                                                     'responded': m.responded, **m.usage})   # a reply that came back is billed
                audit.append('miss', clock(), {'run_id': run_id, 'participant': pid, 'reason': m.reason, 'detail': m.detail[:300]})
        dec, h = decision.seal(run_id, pid, p.get('model_id'), meta, psha, reply_text, orders, summary, clock())
        dec_status = {'status': status}
        audit.append('decision_sealed', clock(), {'run_id': run_id, 'decision': dec, 'seal': h, **dec_status})
        sealed.append((dec, h))
    for pid, orders in sorted(benchmark_orders(cfg, state, run_id).items()):
        dec, h = decision.seal(run_id, pid, None, {}, psha, '', orders, 'benchmark', clock())
        audit.append('decision_sealed', clock(), {'run_id': run_id, 'decision': dec, 'seal': h, 'status': 'benchmark'})
        sealed.append((dec, h))
    seals_at = clock()
    audit.append('seals_published', seals_at, {'run_id': run_id, 'seals': {d['participant']: h for d, h in sealed}})
    # T2: the manifest of these seals goes out BEFORE any post-decision quote is fetched. If publishing fails, nothing fills.
    manifest, msha = publish.seal_manifest(run_id, iso(slot), {d['participant']: h for d, h in sealed}, cfg.sha, psha, audit.head)
    if publisher is None:   # dry runs only (live refuses above)
        receipt = {'kind': 'none', 'published': False, 'where': 'not published (dry run)', 'manifest_sha': msha, **publish.NOT_ANCHORED}
    else:
        try:
            receipt = publish.check_receipt(publisher(manifest, msha), msha, live=mode == 'live')
        except Exception as e:
            audit.append('miss', clock(), {'run_id': run_id, 'participant': None, 'reason': 'publish_failed',
                                           'detail': f'{type(e).__name__}: {str(e)[:200]}'})
            raise publish.PublishError(f'seal manifest not published: {e}') from None
    published_at = clock()   # the runner's own clock, after the receipt: no quote may be from before this moment
    audit.append('seal_manifest', published_at, {'run_id': run_id, 'manifest': manifest, 'manifest_sha': msha, 'receipt': receipt})

    # ---- only now: one post-decision quote per symbol, the same for everyone ----
    not_before = max(utc(d['sealed_at']) for d, _ in sealed) + timedelta(seconds=cfg.get('fills.min_delay_s'))
    syms = sorted({o['symbol'] for d, _ in sealed for o in d['orders']} |
                  {s for bks in state['books'].values() for b in bks.values() for s in b['positions']})
    quotes = {}
    for s in syms:
        try:
            q = quote_source.get(s, not_before)
        except Exception as e:   # a failing feed is a data miss for that symbol, never a run stopped after its seals
            audit.append('miss', clock(), {'run_id': run_id, 'participant': None, 'reason': 'quote_source_error', 'symbol': s,
                                           'detail': f'{type(e).__name__}: {str(e)[:200]}'})
            continue
        if q is None:
            audit.append('miss', clock(), {'run_id': run_id, 'participant': None, 'reason': 'no_quote', 'symbol': s})
            continue
        bad = fills.quote_problem(q, s)
        if bad:   # unusable feed data is a data miss for this symbol (orders in it are refused as no_quote, never counted)
            audit.append('miss', clock(), {'run_id': run_id, 'participant': None, 'reason': 'bad_quote', 'symbol': s, 'detail': bad})
            continue
        received_at = clock()   # the runner's own clock; the feed's fetched_at is only the feed's claim
        q = with_mid(q)
        if utc(q['fetched_at']) < utc(published_at):
            raise decision.SealError(f'quote for {s} fetched before the seal manifest was published')
        why = quote_receipt_problem(q, received_at, cfg.get('fills.max_quote_age_s'))
        if why:
            audit.append('miss', clock(), {'run_id': run_id, 'participant': None, 'reason': 'bad_quote', 'symbol': s, 'detail': why})
            continue
        q['quote_id'] = fills.quote_id(q)
        quotes[s] = q
        audit.append('quote', clock(), {'run_id': run_id, 'quote': q, 'received_at': iso(received_at)})
    for ca in corporate_actions:
        audit.append('corporate_action', clock(), {'run_id': run_id, **ca})
    new, events, stand = apply_run(cfg, state, slot, sealed, quotes, corporate_actions)
    # COMMIT: the run's whole result goes to the record in one write (all of it or none of it if the process is killed).
    # A run counts as committed once its standings are in the record; that one definition is used everywhere.
    batch = [(e['kind'] if e['kind'] in ('fill', 'refusal', 'financing', 'corporate_action') else 'note', clock(),
              {'run_id': run_id, **{k: v for k, v in e.items() if k != 'kind'}}) for e in events]
    batch.append(('standings', clock(), {'run_id': run_id, 'standings': stand, 'sha': sha(stand), 'label': label}))
    new['runs'].append({'run_id': run_id, 'slot': iso(slot), 'standings_sha': sha(stand)})
    batch.append(('run_end', clock(), {'run_id': run_id, 'state_sha': sha(new)}))
    audit.append_batch(batch)
    return new, stand
