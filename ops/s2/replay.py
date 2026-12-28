"""Deterministic replay (T4, T6): rebuild every run's fills and standings from the audit record alone, with the same code
the runner used, and compare. Also the correction protocol: a correction is a new record (ticket, target, new values, reason,
reviewer, sign-off); replay applies only signed-off data corrections and reports which standings they change. An AI's sealed
decision is never corrected."""
import json

from . import decision, runner
from .audit import verify
from .canon import canon, sha, utc
from .config import Config


class ReplayError(Exception):
    pass


def _runs(records):
    """Split the record into runs by position: each run is the records from one run_start to the next. Grouping by run_id
    would merge two attempts at the same slot (a retry after a crash) into one run."""
    runs = []
    for r in records:
        if r['type'] == 'run_start':
            runs.append([r])
        elif runs and isinstance(r['data'], dict) and r['data'].get('run_id') == runs[-1][0]['data']['run_id']:
            runs[-1].append(r)
    return runs


RUN_EVENT_TYPES = ('fill', 'refusal', 'financing', 'corporate_action')


def _from_apply_run(r):
    """Records the runner copies from apply_run(): fills and refusals carry the seal; book-level corporate actions carry a
    participant. Invalid-order refusals (written while reading answers) and the input corporate actions are not."""
    t, d = r['type'], r['data']
    return t in ('fill', 'financing') or (t == 'refusal' and 'seal' in d) or (t == 'corporate_action' and 'participant' in d)


def _event_diff(recorded, replayed, limit=20):
    out = []
    for i in range(max(len(recorded), len(replayed))):
        a = recorded[i] if i < len(recorded) else None
        b = replayed[i] if i < len(replayed) else None
        if a is None or b is None or a[0] != b[0] or canon(a[1]) != canon(b[1]):
            keys = sorted(k for k in set((a or (0, {}))[1]) | set((b or (0, {}))[1]) if (a or (0, {}))[1].get(k) != (b or (0, {}))[1].get(k))
            out.append({'index': i, 'recorded_type': a and a[0], 'replayed_type': b and b[0], 'fields': keys[:12],
                        'participant': ((a or b)[1]).get('participant'), 'symbol': ((a or b)[1]).get('symbol')})
            if len(out) >= limit:
                break
    return out


def _check_manifest(rid, recs, pub, cfg):
    """T2: each completed run has one seal manifest, written after its seals and before its first quote, that matches the
    seals, the config, the data pack and the audit chain at the moment of sealing. A receipt may not claim an outside
    timestamp (none can be verified in this build)."""
    from . import publish
    ms = [r for r in recs if r['type'] == 'seal_manifest']
    quotes = [r['seq'] for r in recs if r['type'] == 'quote']
    if len(ms) != 1 or ms[0]['seq'] < pub['seq'] or (quotes and ms[0]['seq'] > min(quotes)):
        raise ReplayError(f'{rid}: no single seal manifest between the seals and the first quote')
    d = ms[0]['data']
    pack = next(r for r in recs if r['type'] == 'datapack')['data']['sha']
    want, want_sha = publish.seal_manifest(rid, recs[0]['data']['slot'], pub['data']['seals'], cfg.sha, pack, pub['hash'])
    if d['manifest'] != want or d['manifest_sha'] != want_sha:
        raise ReplayError(f'{rid}: the seal manifest does not match the sealed run')
    try:
        publish.check_receipt(d['receipt'], want_sha, live=recs[0]['data'].get('mode') == 'live')
    except publish.PublishError as e:
        raise ReplayError(f'{rid}: {e}') from None
    return ms[0]


CORRECTABLE = ('last', 'bid', 'ask', 'adv_usd', 'open_interest', 'volume')   # data only (build choice, fail closed)


def _check_decisions(rid, recs, sealed, cfg, state_before):
    """Every sealed decision must be exactly what its recorded answer (or the benchmark rules) gives: an AI's orders, reasons
    and summary can never differ from its own words, and a benchmark's orders are re-derived."""
    from . import decision as D
    calls = {r['data']['participant']: r['data'] for r in recs if r['type'] == 'model_call'}
    status = {r['data']['decision']['participant']: r['data'].get('status') for r in recs if r['type'] == 'decision_sealed'}
    bench = runner.benchmark_orders(cfg, state_before or runner.new_state(cfg, recs[0]['data']['own_limits']), rid)
    for d, _ in sealed:
        pid = d['participant']
        if pid.startswith('bench:'):
            want, summary = bench.get(pid, []), 'benchmark'
        else:
            call = calls.get(pid)
            parsed = None
            if status.get(pid) == 'answered' and call and call.get('ok'):
                try:
                    parsed = D.parse(call.get('reply') or '', cfg)
                except Exception:
                    parsed = None
            want, summary = (parsed[0], parsed[2]) if parsed else ([], '')
            # the invalid-order refusals the runner recorded must be exactly the ones the answer gives (they count publicly)
            got = [{k: r['data'][k] for k in ('index', 'order_text', 'why')} for r in recs
                   if r['type'] == 'refusal' and r['data'].get('participant') == pid and r['data'].get('reason') == 'invalid_order']
            if canon(got) != canon(parsed[1] if parsed else []):
                raise ReplayError(f'{rid}: {pid}: the recorded invalid-order refusals differ from what its answer gives')
        if canon(d['orders']) != canon(want) or d['summary'] != summary:
            raise ReplayError(f'{rid}: {pid}: the sealed orders or summary differ from what its answer gives')
    prompts = [r['data'] for r in recs if r['type'] == 'prompt']
    if len({p['system_sha'] for p in prompts}) > 1 or len({p['template_sha'] for p in prompts}) > 1:
        raise ReplayError(f'{rid}: the AIs did not get the same system prompt and template')


def _replayed_with(last_runner):
    """The code doing this replay, and whether it is the code that wrote the last recorded run (None if not recorded).
    A mismatch explains a failed replay; it never excuses one."""
    from . import provenance
    me = provenance.runner_info()
    same = None if not last_runner else last_runner.get('code_sha') == me['code_sha']
    return {**me, 'same_code_as_last_run': same}


def run_states(records):
    """Read-only, structural (no replay): each run's state in the record, for an operator after a crash.
    committed = its standings are recorded (committed_unterminated if its run_end is missing); incomplete = stopped before
    any result line (nothing was applied; the slot may be run again); cut = result lines without standings (refused by
    replay; needs an operator decision)."""
    out = []
    for recs in _runs(records):
        types = [r['type'] for r in recs]
        applied = [r for r in recs if r['type'] in RUN_EVENT_TYPES and _from_apply_run(r)]
        if 'standings' in types:
            state = 'committed' if 'run_end' in types else 'committed_unterminated'
        else:
            state = 'cut' if applied or 'run_end' in types else 'incomplete'
        out.append({'run_id': recs[0]['data']['run_id'], 'slot': recs[0]['data']['slot'], 'state': state, 'first_seq': recs[0]['seq'],
                    'last_seq': recs[-1]['seq'], 'seals_published': 'seals_published' in types, 'quotes': types.count('quote'),
                    'result_lines': len(applied)})
    return out


def corrections(records):
    """T6: a correction is applied only when signed off with a real true by the reviewer the rules name
    (corrections.reviewer, decided). While no reviewer is decided, every correction stays pending, with the reason."""
    cfgs = [r['data']['raw'] for r in records if r['type'] == 'config']
    reviewer = None
    if cfgs:
        c0 = Config(cfgs[-1])
        if c0.status('corrections.reviewer') == 'decided':
            reviewer = c0.get('corrections.reviewer')
    out = {'applied': [], 'pending': []}
    for r in records:
        if r['type'] != 'correction':
            continue
        c = r['data']
        if c.get('signed_off') is not True:
            why = 'not signed off (signed_off must be true)'
        elif reviewer is None:
            why = 'no reviewer is decided in the rules (corrections.reviewer)'
        elif c.get('reviewer') != reviewer:
            why = 'signed by someone other than the named reviewer'
        else:
            out['applied'].append(c)
            continue
        out['pending'].append({**c, 'pending_why': why})
    return out


FIXED_FIELDS = ('symbol', 'quote_id', 'mid', 'corrected_by')


def _apply_quote_corrections(q, corr, seals_at, rejected):
    """Apply the signed corrections that target this quote. A correction may fix data, never identity or timing: the
    corrected quote must keep its symbol, pass the same checks as a feed quote, and still come after the seals. A signed
    correction that breaks this is rejected (listed, never applied); it cannot crash replay or move a fill."""
    for c in corr:
        t = c.get('target') or {}
        if t.get('type') != 'quote' or t.get('quote_id') != q['quote_id']:
            continue
        new = c.get('set') if isinstance(c.get('set'), dict) else None
        why = None
        if not new:
            why = 'nothing to set'
        elif set(new) & set(FIXED_FIELDS):
            why = 'changes ' + ', '.join(sorted(set(new) & set(FIXED_FIELDS)))
        elif set(new) - set(CORRECTABLE):
            why = 'only price and volume data can be corrected, not ' + ', '.join(sorted(set(new) - set(CORRECTABLE)))
        else:
            cand = {k: v for k, v in {**q, **new}.items() if k not in ('mid', 'quote_id')}
            why = runner.fills.quote_problem(cand, q['symbol'])
            if not why and utc(cand['fetched_at']) < seals_at:
                why = 'fetched before the seals'
        if why:
            rejected.append({'ticket': c.get('ticket'), 'quote_id': q['quote_id'], 'why': why})
            continue
        q = runner.with_mid(cand)
        q['quote_id'] = runner.fills.quote_id(q)
        q['corrected_by'] = c['ticket']
    return q


def _check_seal_links(rid, recs, sealed, pack_rec):
    """Tie each sealed decision to the records it hashes: the data pack, the prompt the AI got and the words it answered.
    Editing any of those (even with the chain re-hashed) no longer goes unnoticed."""
    if pack_rec is None or sha(pack_rec['data']['pack']) != pack_rec['data']['sha']:
        raise ReplayError(f'{rid}: the data pack does not match its hash')
    prompts = {r['data']['participant']: r['data'] for r in recs if r['type'] == 'prompt'}
    calls = {r['data']['participant']: r['data'] for r in recs if r['type'] == 'model_call'}
    for d, _ in sealed:
        pid = d['participant']
        if d['pack_sha'] != pack_rec['data']['sha']:
            raise ReplayError(f'{rid}: {pid} sealed a different data pack')
        if pid.startswith('bench:'):
            continue
        pr = prompts.get(pid)
        if pr is None or sha(pr['system'] + '\n' + pr['user']) != d['prompt_sha'] or pr['prompt_sha'] != d['prompt_sha']:
            raise ReplayError(f'{rid}: {pid}: the recorded prompt does not match the seal')
        call = calls.get(pid)
        reply = call.get('reply', '') if call and call.get('ok') else ''
        if sha(reply or '') != d['reply_sha']:
            raise ReplayError(f'{rid}: {pid}: the recorded answer does not match the seal')


def _replay_runs(records, applied):
    runs, state = _runs(records), None
    out = {'runs': 0, 'matches': 0, 'mismatches': [], 'incomplete': [], 'rejected_corrections': [], 'used_corrections': set(),
           'rule_changes': [], 'unterminated': [], 'code_changes': [], 'runs_without_code_record': []}
    last_cfg = last_code = None
    for recs in runs:
        rid = recs[0]['data']['run_id']
        start = recs[0]['data']
        stand_rec = next((r for r in recs if r['type'] == 'standings'), None)
        if stand_rec is None:
            # the runner stopped before standings (crash, timeout): it changed no books, so replay skips it and says so.
            # The runner writes fill, financing and run_end records only after a run is complete and right before its
            # standings, so a run that has them but no standings was cut afterwards: that is never accepted.
            done = [r['type'] for r in recs if r['type'] in ('fill', 'financing', 'run_end', 'standings')
                    or (r['type'] == 'refusal' and 'seal' in r['data'])
                    or (r['type'] == 'corporate_action' and 'participant' in r['data'])]
            if done:   # kept wording 'but no standings' (tests, tools); the record is never changed by this refusal
                raise ReplayError(f'{rid}: has {sorted(set(done))} records but no standings: the run was cut while its result '
                                  'was being written, or records were removed. Its result was never committed. The record is '
                                  'kept as it is; see `cli.py audit-runs` and the crash-recovery proposal in ops/S2_DECISION_PACKET.md')
            out['incomplete'].append({'run_id': rid, 'seq': recs[0]['seq']})
            continue
        cfg = Config(next(r for r in recs if r['type'] == 'config')['data']['raw'])
        if last_cfg is not None and cfg.sha != last_cfg.sha:   # reported, never hidden: frozen rules must not change in-season
            out['rule_changes'].append({'run_id': rid, 'from': last_cfg.sha, 'to': cfg.sha, 'was_frozen': last_cfg.raw['frozen'] is True})
        last_cfg = cfg
        info = start.get('runner') or {}
        if not info.get('code_sha'):   # a record from before code provenance was kept: said, not guessed
            out['runs_without_code_record'].append(rid)
        elif last_code is not None and info['code_sha'] != last_code['code_sha']:
            out['code_changes'].append({'run_id': rid, 'from': last_code['code_sha'], 'to': info['code_sha'],
                                        'python_from': last_code.get('python'), 'python_to': info.get('python')})
        if info.get('code_sha'):
            last_code = info
        out['last_runner'] = last_code
        bad = runner.fills.own_limits_problems(start['own_limits'], {p['id'] for p in cfg.participants()})
        if bad:
            raise ReplayError(f'{rid}: invalid own risk rules in the record: ' + '; '.join(bad))
        if state is None:
            state = runner.new_state(cfg, start['own_limits'])
        sealed = [(r['data']['decision'], r['data']['seal']) for r in recs if r['type'] == 'decision_sealed']
        pub = next(r for r in recs if r['type'] == 'seals_published')
        if {d['participant']: h for d, h in sealed} != pub['data']['seals'] or len(sealed) != len(pub['data']['seals']):
            raise ReplayError(f'{rid}: published seals differ from the sealed decisions')
        _check_seal_links(rid, recs, sealed, next((r for r in recs if r['type'] == 'datapack'), None))
        for d, h in sealed:   # the seals first: an order changed after sealing is a broken seal, whatever else differs
            decision.verify(d, h)
        man = _check_manifest(rid, recs, pub, cfg)
        _check_decisions(rid, recs, sealed, cfg, state)
        quotes, used = {}, set()
        for r in recs:
            if r['type'] == 'quote':
                if r['seq'] < pub['seq'] or utc(r['data']['quote']['fetched_at']) < utc(pub['at']):
                    raise ReplayError(f'{rid}: a quote was recorded before the seals were published')
                raw = r['data']['quote']
                why = runner.fills.quote_problem({k: v for k, v in raw.items() if k not in ('mid', 'quote_id')}, raw.get('symbol'))
                rec_at = r['data'].get('received_at')
                if not why and (rec_at is None or utc(raw['fetched_at']) < utc(man['at'])):
                    why = 'not received after the seal manifest was published'
                if not why:
                    why = runner.quote_receipt_problem(raw, rec_at, cfg.get('fills.max_quote_age_s'))
                if why:
                    raise ReplayError(f'{rid}: quote {raw.get("symbol")}: {why}')
                # never trust derived fields: recompute the mid from bid/ask/last and check the quote's own hash
                if runner.fills.quote_id({k: v for k, v in raw.items() if k != 'quote_id'}) != raw.get('quote_id') or \
                        runner.with_mid({k: v for k, v in raw.items() if k not in ('mid', 'quote_id')}).get('mid') != raw.get('mid'):
                    raise ReplayError(f'{rid}: quote {raw.get("symbol")} does not match its own quote_id or mid')
                q = _apply_quote_corrections(raw, applied, utc(pub['at']), out['rejected_corrections'])
                if q.get('corrected_by'):
                    used.add(q['corrected_by'])
                    out['used_corrections'].add(q['corrected_by'])
                quotes[q['symbol']] = q
        cas = [{k: r['data'][k] for k in ('symbol', 'kind', 'amount')} for r in recs if r['type'] == 'corporate_action' and 'participant' not in r['data']]
        try:
            runner.check_corporate_actions(cas)
        except ValueError as e:
            raise ReplayError(f'{rid}: {e}') from None
        state, events, stand = runner.apply_run(cfg, state, start['slot'], sealed, quotes, cas)
        rec = stand_rec['data']
        if not any(r['type'] == 'run_end' for r in recs):   # committed (standings recorded) but its end marker is missing
            out['unterminated'].append({'run_id': rid, 'seq': recs[0]['seq']})
        out['runs'] += 1
        # every fill, refusal, financing and corporate-action line the runner wrote must be exactly what replay produces
        recorded = [(r['type'], r['data']) for r in recs if r['type'] in RUN_EVENT_TYPES and _from_apply_run(r)]
        replayed = [(e['kind'], json.loads(canon({'run_id': rid, **{k: v for k, v in e.items() if k != 'kind'}}))) for e in events]
        ev_diff = _event_diff(recorded, replayed)
        if sha(rec['standings']) != rec['sha']:
            raise ReplayError(f'{rid}: the recorded standings do not match their own hash')
        same = sha(stand) == rec['sha'] and canon(stand) == canon(rec['standings']) and not ev_diff
        out['matches'] += same
        if not same:
            out['mismatches'].append({'run_id': rid, 'recorded_sha': rec['sha'], 'replayed_sha': sha(stand),
                                      'changes': diff(rec['standings'], stand), 'event_changes': ev_diff,
                                      'corrections_in_run': sorted(used)})
        out['final_standings'] = stand
    out['state'] = state
    return out


def replay(records, use_corrections=True):
    """Two passes. The first ignores corrections and must reproduce every recorded run exactly: that is the determinism
    check, and a signed correction can never hide a mismatch. The second, only when signed corrections exist, applies them
    and lists the runs whose standings they change."""
    verify(records)
    corr = corrections(records)
    base = _replay_runs(records, [])
    out = {'runs': base['runs'], 'matches': base['matches'], 'mismatches': base['mismatches'], 'incomplete': base['incomplete'],
           'deterministic': not base['mismatches'], 'pending_corrections': corr['pending'], 'corrections_applied': [], 'affected': [],
           'rejected_corrections': [], 'unmatched_corrections': [], 'rule_changes': base['rule_changes'],
           'unterminated': base['unterminated'], 'code_changes': base['code_changes'],
           'runs_without_code_record': base['runs_without_code_record'], 'replayed_with': _replayed_with(base.get('last_runner')),
           'final_standings': base.get('final_standings'), 'state': base.get('state')}
    if use_corrections and corr['applied']:
        fixed = _replay_runs(records, corr['applied'])
        # only the corrections that really changed a quote count as applied; the rest are listed with the reason
        out['corrections_applied'] = [c['ticket'] for c in corr['applied'] if c['ticket'] in fixed['used_corrections']]
        out['rejected_corrections'] = fixed['rejected_corrections']
        out['unmatched_corrections'] = [c['ticket'] for c in corr['applied'] if c['ticket'] not in fixed['used_corrections']
                                        and c['ticket'] not in {x['ticket'] for x in fixed['rejected_corrections']}]
        out['affected'] = fixed['mismatches']
        out['final_standings'] = fixed.get('final_standings')
    return out


def diff(a, b):
    ch = []
    for div in sorted(set(a.get('divisions', {})) | set(b.get('divisions', {}))):
        ra = {r['id']: r for r in a['divisions'].get(div, [])}
        rb = {r['id']: r for r in b['divisions'].get(div, [])}
        for pid in sorted(set(ra) | set(rb)):
            for k in ('equity', 'return', 'max_drawdown', 'score', 'rank', 'points'):
                va, vb = ra.get(pid, {}).get(k), rb.get(pid, {}).get(k)
                if va != vb:
                    ch.append({'division': div, 'participant': pid, 'field': k, 'recorded': va, 'replayed': vb})
    return ch


def correction(ticket, target, new_values, reason, reviewer=None, signed_off=False):
    """The data of a 'correction' record (append it with AuditLog.append('correction', at, ...))."""
    if target.get('type') != 'quote':
        raise ReplayError('only data (quotes) can be corrected; a sealed decision never changes')
    if not isinstance(new_values, dict) or not new_values or set(new_values) & set(FIXED_FIELDS):
        raise ReplayError(f'a correction may not change {", ".join(FIXED_FIELDS)}')
    return {'ticket': ticket, 'target': target, 'set': new_values, 'reason': reason, 'reviewer': reviewer, 'signed_off': bool(signed_off)}
