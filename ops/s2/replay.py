"""Deterministic replay (T4, T6): rebuild every run's fills and standings from the audit record alone, with the same code
the runner used, and compare. Also the correction protocol: a correction is a new record (ticket, target, new values, reason,
reviewer, sign-off); replay applies only signed-off data corrections and reports which standings they change. An AI's sealed
decision is never corrected."""
from . import runner
from .audit import verify
from .canon import sha, utc
from .config import Config


class ReplayError(Exception):
    pass


def _runs(records):
    order, by = [], {}
    for r in records:
        rid = r['data'].get('run_id') if isinstance(r['data'], dict) else None
        if r['type'] == 'run_start':
            order.append(rid)
        if rid is not None:
            by.setdefault(rid, []).append(r)
    return order, by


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


def replay(records, use_corrections=True):
    verify(records)
    corr = corrections(records)
    applied = corr['applied'] if use_corrections else []
    order, by = _runs(records)
    state, out = None, {'runs': 0, 'matches': 0, 'mismatches': [], 'affected': [], 'pending_corrections': corr['pending'],
                        'corrections_applied': [c['ticket'] for c in applied]}
    for rid in order:
        recs = by[rid]
        start = next(r for r in recs if r['type'] == 'run_start')['data']
        cfg = Config(next(r for r in recs if r['type'] == 'config')['data']['raw'])
        if state is None:
            state = runner.new_state(cfg, start['own_limits'])
        sealed = [(r['data']['decision'], r['data']['seal']) for r in recs if r['type'] == 'decision_sealed']
        pub = next(r for r in recs if r['type'] == 'seals_published')
        if {d['participant']: h for d, h in sealed} != pub['data']['seals']:
            raise ReplayError(f'{rid}: published seals differ from the sealed decisions')
        quotes = {}
        for r in recs:
            if r['type'] == 'quote':
                if r['seq'] < pub['seq'] or utc(r['data']['quote']['fetched_at']) < utc(pub['at']):
                    raise ReplayError(f'{rid}: a quote was recorded before the seals were published')
                q = r['data']['quote']
                quotes[q['symbol']] = _apply_quote_corrections(q, applied)
        cas = [{k: r['data'][k] for k in ('symbol', 'kind', 'amount')} for r in recs if r['type'] == 'corporate_action' and 'participant' not in r['data']]
        state, events, stand = runner.apply_run(cfg, state, start['slot'], sealed, quotes, cas)
        rec = next(r for r in recs if r['type'] == 'standings')['data']
        out['runs'] += 1
        if sha(stand) == rec['sha']:
            out['matches'] += 1
        else:
            entry = {'run_id': rid, 'recorded_sha': rec['sha'], 'replayed_sha': sha(stand), 'changes': diff(rec['standings'], stand)}
            (out['affected'] if applied else out['mismatches']).append(entry)
        out['final_standings'] = stand
    out['deterministic'] = not out['mismatches']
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
