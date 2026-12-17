"""Budget and uptime, read only from the audit record (no API call, no spending). Unknown costs are reported as unknown,
never as zero; the launch check (readiness.py) requires a price for every pinned model so that nothing is unknown in live mode."""
from collections import Counter

from . import schedule
from .canon import utc
from .config import Undecided


def call_cost(cfg, rec):
    d = rec['data']
    if d.get('cost_usd') is not None:
        return float(d['cost_usd'])
    prices = cfg.get('budget.price_per_mtok_usd', need=False) or {}
    pr = prices.get(d.get('model_requested'))
    if pr and d.get('tokens_in') is not None and d.get('tokens_out') is not None:
        return (d['tokens_in'] * pr['in'] + d['tokens_out'] * pr['out']) / 1e6
    return None


def spend(cfg, records):
    by, unknown = {}, Counter()
    for r in records:
        # a call is billed when the provider answered, even if the answer was unusable (truncated, refused, wrong model)
        if r['type'] != 'model_call' or not (r['data'].get('ok') or r['data'].get('responded')):
            continue
        c = call_cost(cfg, r)
        pid = r['data']['participant']
        if c is None:
            unknown[pid] += 1
        else:
            by[pid] = by.get(pid, 0.0) + c
    return {k: round(v, 4) for k, v in sorted(by.items())}, dict(unknown)


def budget_status(cfg, records, slot=None):
    cap, alert = cfg.get('budget.cap_usd'), cfg.get('budget.alert_fraction')
    by, unknown = spend(cfg, records)
    spent = sum(by.values())
    runs = len([r for r in records if r['type'] == 'run_start'])
    done = len([r for r in records if r['type'] == 'run_end'])      # completed runs: the ones the spend so far paid for
    out = {'cap_usd': cap, 'spent_known_usd': round(spent, 4), 'by_participant': by, 'unknown_cost_calls': unknown,
           'fraction': round(spent / cap, 4) if cap else None, 'runs_so_far': runs, 'action': 'ok'}
    if spent >= cap:
        out['action'] = 'stop'
        return out
    if spent >= alert * cap:
        out['action'] = 'alert'
    out['projection'] = 'not_needed'
    if slot is not None and done and spent > 0 and cfg.get('budget.over_cap_action') == 'cut_checkins_equally':
        cnt = schedule.slot_count(cfg)
        try:
            remaining = len([t for t in schedule.season_slots(cfg) if t > utc(slot)])
            out['projection'] = 'ok'
        except Undecided as e:   # said out loud: without a complete schedule there is no forecast and no equal cut
            remaining = None
            out['projection'] = 'unavailable'
            out['projection_why'] = str(e)
        if remaining is not None:
            per_run = spent / done
            projected = spent + per_run * remaining
            out.update(projected_usd=round(projected, 2), remaining_slots=remaining, slot_count_complete=cnt['complete'])
            if projected > cap:
                keep = max(0.0, (cap - spent) / (per_run * remaining))
                out['keep_ratio'] = round(keep, 4)
                # skip slots evenly, for all AIs at once: deterministic in the number of runs so far
                if int((done + 1) * keep) == int(done * keep):
                    out['action'] = 'cut_this_slot'
    return out


def estimate(cfg):
    """Pre-season estimate from the schedule and the configured token assumptions. No API call."""
    cnt = schedule.slot_count(cfg)
    toks = cfg.get('budget.est_tokens_per_checkin')
    prices = cfg.get('budget.price_per_mtok_usd', need=False) or {}
    out = {'slots': cnt, 'per_participant': {}, 'cap_usd': cfg.get('budget.cap_usd')}
    total, known = 0.0, True
    for p in cfg.participants():
        pr = prices.get(p.get('model_id'))
        if pr:
            usd = cnt['slots'] * (toks['in'] * pr['in'] + toks['out'] * pr['out']) / 1e6
            out['per_participant'][p['id']] = round(usd, 2)
            total += usd
        else:
            out['per_participant'][p['id']] = None
            known = False
    out['total_known_usd'] = round(total, 2)
    out['complete'] = known and cnt['complete']
    return out


def uptime(records):
    per = {}
    for r in records:
        d = r['data']
        if r['type'] == 'decision_sealed' and d.get('status') != 'benchmark':
            u = per.setdefault(d['decision']['participant'], {'slots': 0, 'answered': 0, 'misses': Counter(), 'streak': 0, 'max_streak': 0})
            u['slots'] += 1
            if d['status'] == 'answered':
                u['answered'] += 1
                u['streak'] = 0
            else:
                u['misses'][d['status']] += 1
                u['streak'] += 1
                u['max_streak'] = max(u['max_streak'], u['streak'])
    data_misses = Counter(r['data'].get('symbol') for r in records
                          if r['type'] == 'miss' and r['data'].get('reason') in ('no_quote', 'bad_quote', 'quote_source_error'))
    refused = Counter((r['data'].get('participant'), r['data'].get('reason')) for r in records if r['type'] == 'refusal')
    # the public count of refused attempts (R5): only counted refusals, per book; equals the books' refused_attempts
    counted = Counter((r['data'].get('participant'), r['data'].get('division') or (r['data'].get('order') or {}).get('division'))
                      for r in records if r['type'] == 'refusal' and r['data'].get('counted'))
    invalid = Counter(r['data'].get('participant') for r in records if r['type'] == 'refusal' and r['data'].get('reason') == 'invalid_order')
    return {'participants': {k: {'slots': v['slots'], 'answered': v['answered'], 'success_rate': round(v['answered'] / v['slots'], 4) if v['slots'] else None,
                                 'misses': dict(v['misses']), 'max_consecutive_misses': v['max_streak'], 'current_streak': v['streak']}
                             for k, v in sorted(per.items())},
            'data_misses_by_symbol': dict(data_misses),
            'refusals': {f'{p}:{why}': n for (p, why), n in sorted(refused.items(), key=lambda x: (str(x[0][0]), x[0][1]))},
            'counted_refused_attempts': {f'{p}:{d}': n for (p, d), n in sorted(counted.items(), key=lambda x: (str(x[0][0]), str(x[0][1])))},
            'invalid_orders': dict(sorted(invalid.items()))}
