"""One read-only operator report on a record: file health, run states, replay, watchdog, budget, readiness.

report(audit_path, now) never writes, sends or repairs anything. `overall` is:
  ok         the file verifies, every run is committed or cleanly incomplete, replay is exact, the watchdog found nothing
  attention  usable, but something needs a look (missed slots, an interrupted run, a day that cannot be verified, ...)
  blocked    the record cannot be used as it is (missing, cut-off or broken file, a cut run, replay refused or inexact)
It never says the season is ready: `ready_for_live` is the separate readiness gate. No filesystem path beyond the record's
file name, and no secret, is put in the report. `now` is self-reported by the caller, not an outside timestamp.
"""
import os

from . import audit, readiness, replay, watchdog
from .config import Config

EXIT = {'ok': 0, 'attention': 1, 'blocked': 2}


def report(audit_path, now, cfg=None, with_readiness=True):
    out = {'record': os.path.basename(audit_path), 'now': str(now), 'now_is': 'self-reported by the caller'}
    st = audit.inspect(audit_path)
    out['file'] = {k: v for k, v in st.items() if k != 'path'}
    if st['status'] != 'ok':
        out['overall'] = 'blocked'
        out['why'] = [{'missing': 'the record file does not exist',
                       'truncated_tail': 'the last write was cut off: see `cli.py audit-recover` (writes a new copy; the original is kept)',
                       'broken': 'the hash chain or a line is damaged: investigate from a backup; nothing is repaired automatically'}[st['status']]]
    else:
        records = audit.AuditLog(audit_path).records
        runs = replay.run_states(records)
        out['runs'] = {s: sum(r['state'] == s for r in runs) for s in ('committed', 'committed_unterminated', 'incomplete', 'cut')}
        wd = watchdog.health(records, now, cfg)
        out['watchdog'] = {'status': wd['status'], 'problems': sorted({p['kind'] for p in wd['problems']}),
                           'info': sorted({i['kind'] for i in wd['info']}), 'slots': wd.get('slots'),
                           'cannot_verify_days': len(wd.get('cannot_verify_days', []))}
        out['replay'] = wd.get('replay')
        blocked = [k for k in ('chain_broken', 'replay_refused', 'replay_mismatch') if k in out['watchdog']['problems']]
        if out['runs']['cut']:
            blocked.append('cut_run')
        out['why'] = blocked or out['watchdog']['problems'] or (['cannot_verify_days'] if wd['status'] == 'cannot_verify' else [])
        out['overall'] = 'blocked' if blocked else ('ok' if wd['status'] == 'ok' else 'attention')
    if with_readiness:
        rd = readiness.check(cfg or Config.load(), run_dry=False)
        out['ready_for_live'] = rd['ready_for_live']
        out['readiness_failing'] = [i['id'] for i in rd['items'] if i['blocking'] and not i['ok']]
    return out
