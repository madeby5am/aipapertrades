"""Season 2 watchdog DETECTOR (ops/SEASON2.md, Nov 19 lessons: 'an independent watchdog outside the run'). Read only.

It reads the audit record (never the runner's memory) and answers: is the record intact, does it replay, which scheduled
check-ins were missed, which runs were interrupted, and is the budget stopped? It sends nothing and changes nothing.

Owner-independent by construction:
- a scheduled slot counts as MISSED only once the NEXT scheduled slot has begun with no run for it, so no time threshold is
  invented (Season 1's 2-hour/3-hour limits are a precedent, not a Season 2 decision);
- a day whose schedule depends on an open rule (holidays, the Shanghai-open slot) is reported 'cannot_verify', never healthy;
- 'now' is given by the caller and is a self-reported time, not an outside timestamp.
Still open, so live mode stays closed: where alerts go (watchdog.alert_channel), the alert sender, and an outside scheduler.
"""
from . import observe, replay, schedule
from .audit import AuditError, verify
from .canon import iso, utc
from .config import Config, Undecided

OK, PROBLEMS, CANNOT_VERIFY = 'ok', 'problems', 'cannot_verify'


def _due_slots(cfg, now):
    """Scheduled slots that are due for judging at `now`: those whose NEXT slot has begun. Days with open rules are listed."""
    slots, unverifiable = [], []
    for d in schedule.season_days(cfg):
        try:
            slots += schedule.slots_for(cfg, d)
        except Undecided:
            unverifiable.append(d.isoformat())
    slots.sort()
    due = [s for s, nxt in zip(slots, slots[1:], strict=False) if nxt <= now]   # each slot with the one after it
    return due, slots, unverifiable


def health(records, now, cfg=None):
    now = utc(now)
    out = {'now': iso(now), 'now_is': 'self-reported by the caller, not an outside timestamp', 'problems': [], 'info': []}
    try:
        verify(records)
        out['chain'] = 'ok'
    except AuditError as e:
        out['chain'] = f'broken: {e}'
        out['problems'].append({'kind': 'chain_broken', 'detail': str(e)})
        out['status'] = PROBLEMS
        return out                      # nothing else in a broken record can be trusted
    if records and utc(records[-1]['at']) > now:
        out['problems'].append({'kind': 'record_after_now', 'detail': f'last record at {records[-1]["at"]} is after now'})
    cfgs = [r['data']['raw'] for r in records if r['type'] == 'config']
    cfg = cfg or (Config(cfgs[-1]) if cfgs else Config.load())
    try:
        rp = replay.replay(records, use_corrections=False)
        out['replay'] = {'runs': rp['runs'], 'matches': rp['matches'], 'deterministic': rp['deterministic']}
        for m in rp['mismatches']:
            out['problems'].append({'kind': 'replay_mismatch', 'run_id': m['run_id']})
        for i in rp['incomplete']:
            out['problems'].append({'kind': 'interrupted_run', 'run_id': i['run_id']})
        for ch in rp['code_changes']:
            out['info'].append({'kind': 'code_changed', **ch})
        if rp['replayed_with']['same_code_as_last_run'] is False:
            out['info'].append({'kind': 'replayed_with_different_code', 'code_sha': rp['replayed_with']['code_sha']})
        for ch in rp['rule_changes']:
            (out['problems'] if ch['was_frozen'] else out['info']).append({'kind': 'rules_changed', **ch})
    except Exception as e:              # a record replay refuses is a problem, never a pass
        out['replay'] = {'error': f'{type(e).__name__}: {e}'}
        out['problems'].append({'kind': 'replay_refused', 'detail': f'{type(e).__name__}: {str(e)[:200]}'})
    ran = {r['data']['slot'] for r in records if r['type'] == 'run_start'}
    due, slots, unverifiable = _due_slots(cfg, now)
    missed = [iso(s) for s in due if iso(s) not in ran]
    for s in missed:
        out['problems'].append({'kind': 'missed_slot', 'slot': s})
    scheduled = {iso(s) for s in slots}
    extra = sorted(ran - scheduled)
    if extra:
        out['info'].append({'kind': 'unscheduled_runs', 'slots': extra})
    budget = observe.budget_status(cfg, records)
    if budget['action'] == 'stop':
        out['problems'].append({'kind': 'budget_cap_reached', 'detail': budget['spent_known_usd']})
    up = observe.uptime(records)['participants']
    out['info'].append({'kind': 'ai_miss_streaks', 'streaks': {p: u['current_streak'] for p, u in up.items()},
                        'note': 'reported only: how many misses should alert is not decided'})
    out['slots'] = {'due': len(due), 'missed': len(missed), 'ran': len(ran & {iso(s) for s in due})}
    past_open = [d for d in unverifiable if d <= now.date().isoformat()]
    if past_open:
        out['cannot_verify_days'] = past_open
    out['status'] = PROBLEMS if out['problems'] else (CANNOT_VERIFY if past_open else OK)
    return out
