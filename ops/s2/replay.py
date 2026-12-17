"""Deterministic replay (T4, T6): rebuild every run's fills and standings from the audit record alone, with the same code
the runner used, and compare. Also the correction protocol: a correction is a new record (ticket, target, new values, reason,
reviewer, sign-off); replay applies only signed-off data corrections and reports which standings they change. An AI's sealed
decision is never corrected."""
import json

from . import runner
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


def corrections(records):
    out = {'applied': [], 'pending': []}
    for r in records:
        if r['type'] == 'correction':
            c = r['data']
            (out['applied'] if c.get('signed_off') and c.get('reviewer') else out['pending']).append(c)
    return out


def _apply_quote_corrections(q, corr):
    for c in corr:
        t = c['target']
        if t.get('type') == 'quote' and t.get('quote_id') == q['quote_id']:
            q = {**q, **c['set']}
            q = runner.with_mid({k: v for k, v in q.items() if k != 'mid'})
            q['quote_id'] = runner.fills.quote_id({k: v for k, v in q.items() if k != 'quote_id'})
            q['corrected_by'] = c['ticket']
    return q


def _replay_runs(records, applied):
    runs, state = _runs(records), None
    out = {'runs': 0, 'matches': 0, 'mismatches': [], 'incomplete': [], 'per_run': []}
    for recs in runs:
        rid = recs[0]['data']['run_id']
        start = recs[0]['data']
        stand_rec = next((r for r in recs if r['type'] == 'standings'), None)
        if stand_rec is None:
            # the runner stopped before standings (crash, timeout): it changed no books, so replay skips it and says so.
            # The runner writes fill, financing and run_end records only after a run is complete and right before its
            # standings, so a run that has them but no standings was cut afterwards: that is never accepted.
            done = [r['type'] for r in recs if r['type'] in ('fill', 'financing', 'run_end')
                    or (r['type'] == 'refusal' and 'seal' in r['data'])]
            if done:
                raise ReplayError(f'{rid}: has {sorted(set(done))} records but no standings')
            out['incomplete'].append({'run_id': rid, 'seq': recs[0]['seq']})
            continue
        cfg = Config(next(r for r in recs if r['type'] == 'config')['data']['raw'])
        if state is None:
            state = runner.new_state(cfg, start['own_limits'])
        sealed = [(r['data']['decision'], r['data']['seal']) for r in recs if r['type'] == 'decision_sealed']
        pub = next(r for r in recs if r['type'] == 'seals_published')
        if {d['participant']: h for d, h in sealed} != pub['data']['seals'] or len(sealed) != len(pub['data']['seals']):
            raise ReplayError(f'{rid}: published seals differ from the sealed decisions')
        quotes, used = {}, set()
        for r in recs:
            if r['type'] == 'quote':
                if r['seq'] < pub['seq'] or utc(r['data']['quote']['fetched_at']) < utc(pub['at']):
                    raise ReplayError(f'{rid}: a quote was recorded before the seals were published')
                raw = r['data']['quote']
                # never trust derived fields: recompute the mid from bid/ask/last and check the quote's own hash
                if runner.fills.quote_id({k: v for k, v in raw.items() if k != 'quote_id'}) != raw.get('quote_id') or \
                        runner.with_mid({k: v for k, v in raw.items() if k not in ('mid', 'quote_id')}).get('mid') != raw.get('mid'):
                    raise ReplayError(f'{rid}: quote {raw.get("symbol")} does not match its own quote_id or mid')
                q = _apply_quote_corrections(raw, applied)
                if q.get('corrected_by'):
                    used.add(q['corrected_by'])
                quotes[q['symbol']] = q
        cas = [{k: r['data'][k] for k in ('symbol', 'kind', 'amount')} for r in recs if r['type'] == 'corporate_action' and 'participant' not in r['data']]
        state, events, stand = runner.apply_run(cfg, state, start['slot'], sealed, quotes, cas)
        rec = stand_rec['data']
        out['runs'] += 1
        # every fill, refusal, financing and corporate-action line the runner wrote must be exactly what replay produces
        recorded = [(r['type'], r['data']) for r in recs if r['type'] in RUN_EVENT_TYPES and _from_apply_run(r)]
        replayed = [(e['kind'], json.loads(canon({'run_id': rid, **{k: v for k, v in e.items() if k != 'kind'}}))) for e in events]
        ev_diff = _event_diff(recorded, replayed)
        same = sha(stand) == rec['sha'] and not ev_diff
        out['matches'] += same
        if not same:
            out['mismatches'].append({'run_id': rid, 'recorded_sha': rec['sha'], 'replayed_sha': sha(stand),
                                      'changes': diff(rec['standings'], stand), 'event_changes': ev_diff,
                                      'corrections_in_run': sorted(used)})
        out['final_standings'] = stand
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
           'final_standings': base.get('final_standings')}
    if use_corrections and corr['applied']:
        fixed = _replay_runs(records, corr['applied'])
        out['corrections_applied'] = [c['ticket'] for c in corr['applied']]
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
    return {'ticket': ticket, 'target': target, 'set': new_values, 'reason': reason, 'reviewer': reviewer, 'signed_off': bool(signed_off)}
