"""One scheduled check-in, from the durable record alone: the entrypoint a scheduler (one fresh process per slot) calls.

  run_slot(audit_path, slot, now, mode, parts, cfg=None)

- The state is rebuilt from the audit record (state_from_record), never carried between processes.
- The slot must be one the configured schedule contains, at or before `now`, and not already completed. If the schedule
  for that day depends on an open rule (holidays, the Shanghai-open slot), it refuses: no default schedule is assumed.
- Which slot to run is the caller's choice; whether missed slots are caught up later is an open decision, not made here.
- `parts` supplies the outside pieces (model transport, quote source, data pack, clock, keys, publisher, corporate actions).
  Live mode keeps every gate of run_checkin, so with today's rules and code it refuses. Nothing here sends or publishes.
"""
from zoneinfo import ZoneInfo

from . import readiness, runner, schedule
from .audit import AuditLog, exclusive
from .canon import iso, utc
from .config import Config


class SlotRefused(Exception):
    pass


def check_slot(cfg, slot, now):
    slot, now = utc(slot), utc(now)
    if slot > now:
        raise SlotRefused(f'slot {iso(slot)} is after now ({iso(now)})')
    day = slot.astimezone(ZoneInfo(cfg.get('season.timezone'))).date()
    if day.isoformat() < cfg.get('season.dry_run')[0] or day.isoformat() > cfg.get('season.race')[1]:
        raise SlotRefused(f'{iso(slot)} is outside the season')
    if slot not in schedule.slots_for(cfg, day):          # raises Undecided when the day's schedule rule is open
        raise SlotRefused(f'{iso(slot)} is not a scheduled check-in on {day.isoformat()} (event check-ins are not built)')
    return slot


def run_slot(audit_path, slot, now, mode, parts, cfg=None):
    """parts(slot) -> {'transport', 'quote_source', 'pack', 'clock', 'keys', 'publisher', 'corporate_actions', 'own_limits'}."""
    cfg = cfg or Config.load()
    slot = check_slot(cfg, slot, now)                      # before any record
    with exclusive(audit_path):                            # one writer per record; a second check-in is refused at once
        audit = AuditLog(audit_path)                       # read only after the lock is held
        state = runner.state_from_record(audit.records) if any(r['type'] == 'run_end' for r in audit.records) else None
        p = parts(slot)
        if state is None:   # no completed run yet: start from the rules (own risk rules: the written file in live mode)
            state = runner.new_state(cfg, (readiness.own_limits() if mode == 'live' else p.get('own_limits')) or {})
        new, stand = runner.run_checkin(cfg, state, slot, audit, mode=mode, transport=p['transport'], quote_source=p['quote_source'],
                                        pack=p['pack'], clock=p['clock'], keys=p.get('keys'), publisher=p.get('publisher'),
                                        corporate_actions=p.get('corporate_actions', ()))
    return {'run_id': new['runs'][-1]['run_id'], 'slot': iso(slot), 'standings': stand, 'records': len(audit.records)}
