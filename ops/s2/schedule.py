"""Check-in slots: the same moments for every AI (T3). Times are ET wall-clock; stored and compared in UTC."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import Undecided


def _d(s):
    return s if isinstance(s, date) else date.fromisoformat(s)


def season_days(cfg):
    a, _ = cfg.get('season.dry_run')
    _, b = cfg.get('season.race')
    d, end = _d(a), _d(b)
    while d <= end:
        yield d
        d += timedelta(days=1)


def kind_of_day(cfg, d):
    """weekday | weekend; a US market holiday follows season.holiday_schedule, which must be decided (no silent default)."""
    d = _d(d)
    if d.isoformat() in cfg.get('season.us_market_holidays'):
        rule = cfg.get('season.holiday_schedule')   # raises Undecided while the owner has not chosen
        return 'weekday' if rule == 'weekday_schedule' else 'weekend'
    return 'weekend' if d.weekday() >= 5 else 'weekday'


def slots_for(cfg, d):
    """UTC datetimes of the scheduled check-ins whose ET calendar date is d (an 02:05 slot is early that same ET day)."""
    d = _d(d)
    tz = ZoneInfo(cfg.get('season.timezone'))
    times = cfg.get('schedule.weekday_et' if kind_of_day(cfg, d) == 'weekday' else 'schedule.weekend_et')
    out = []
    for hm in times:
        h, m = map(int, hm.split(':'))
        out.append(datetime.combine(d, time(h, m), tz).astimezone(timezone.utc))
    return sorted(out)


def season_slots(cfg):
    """Every scheduled slot of the dry run + Draft Day + race, or Undecided if a rule it needs is open."""
    out = []
    for d in season_days(cfg):
        out += slots_for(cfg, d)
    return out


def slot_count(cfg):
    try:
        return {'slots': len(season_slots(cfg)), 'complete': True}
    except Undecided as e:
        n, missing = 0, []
        for d in season_days(cfg):
            try:
                n += len(slots_for(cfg, d))
            except Undecided:
                missing.append(d.isoformat())
        return {'slots': n, 'complete': False, 'days_without_rule': missing, 'why': str(e)}
