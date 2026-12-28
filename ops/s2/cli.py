"""Season 2 command line (offline unless noted). From the repo root:
  python3 ops/s2/cli.py dry-run  --out DIR [--scenario FILE]     fake models + fixture feeds; writes audit.jsonl, state.json, standings.json
  python3 ops/s2/cli.py replay   --audit FILE                    rebuild standings from the record and compare
  python3 ops/s2/cli.py report   --audit FILE                    budget and uptime from the record (no API call)
  python3 ops/s2/cli.py estimate                                 pre-season cost estimate from the config (no API call)
  python3 ops/s2/cli.py readiness [--json]                       launch checklist; exit 1 while not ready
  python3 ops/s2/cli.py live                                     refuses (fails closed) until readiness passes and feeds exist
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from s2 import observe, readiness, replay, scenario  # noqa: E402
from s2.audit import AuditLog  # noqa: E402
from s2.config import Config  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog='s2')
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('dry-run')
    d.add_argument('--scenario', default=scenario.fixture('scenario_basic.json'))
    d.add_argument('--out', required=True, help='a new directory outside the repo (e.g. under /tmp)')
    r = sub.add_parser('replay')
    r.add_argument('--audit', required=True)
    r.add_argument('--no-corrections', action='store_true')
    rp = sub.add_parser('report')
    rp.add_argument('--audit', required=True)
    rp.add_argument('--scenario', help='config overrides used for the run (dry runs)')
    sub.add_parser('estimate')
    rd = sub.add_parser('readiness')
    rd.add_argument('--json', action='store_true')
    dg = sub.add_parser('digest')
    dg.add_argument('--audit', required=True)
    dg.add_argument('--day', required=True, help='UTC day, YYYY-MM-DD')
    wd = sub.add_parser('watchdog')
    wd.add_argument('--audit', required=True)
    wd.add_argument('--now', required=True, help='ISO time with a zone (self-reported; not an outside timestamp)')
    ck = sub.add_parser('checkin', help='run ONE scheduled slot from the record alone (dry run with a scenario file)')
    ck.add_argument('--audit', required=True)
    ck.add_argument('--slot', required=True)
    ck.add_argument('--now', required=True, help='ISO time with a zone (self-reported)')
    ck.add_argument('--scenario', required=True, help='dry-run parts: fake models and fixture feeds for the slot')
    fc = sub.add_parser('feedcheck', help='check captured quotes against the feed contract and show what the rules do with them')
    fc.add_argument('--capture', required=True, help='JSON lines, one quote per line')
    fc.add_argument('--not-before', required=True)
    fc.add_argument('--now', required=True, help='self-reported time with a zone')
    fc.add_argument('--symbols', required=True, help='comma-separated')
    ai = sub.add_parser('audit-inspect', help='read-only diagnosis of a record file')
    ai.add_argument('--audit', required=True)
    ar = sub.add_parser('audit-recover', help='write a NEW verified copy without an unfinished last write; the original is kept')
    ar.add_argument('--audit', required=True)
    ar.add_argument('--out', required=True, help='a new file; refused if it exists')
    aru = sub.add_parser('audit-runs', help='read-only: every run in the record and its state (committed, incomplete, cut)')
    aru.add_argument('--audit', required=True)
    stt = sub.add_parser('status', help='one read-only report: file, runs, replay, watchdog, readiness (exit 0 ok, 1 attention, 2 blocked)')
    stt.add_argument('--audit', required=True)
    stt.add_argument('--now', required=True, help='ISO time with a zone (self-reported)')
    rh = sub.add_parser('rehearse', help='ACCELERATED SYNTHETIC rehearsal (fake models, generated quotes, TEST stand-ins); not the public dry run')
    rh.add_argument('--out', required=True, help='a new directory outside the repo')
    rh.add_argument('--first-day', default='2027-02-01')
    rh.add_argument('--sessions', type=int, default=5)
    rh.add_argument('--seed', type=int, default=20270201)
    sub.add_parser('live')
    a = ap.parse_args(argv)

    if a.cmd == 'dry-run':
        scn = scenario.load(a.scenario)
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, 'audit.jsonl')
        if os.path.exists(path):
            sys.exit(f'{path} exists: the audit record is append-only; use a new --out')
        st, outs, audit, _ = scenario.run(scn, path)
        json.dump(st, open(os.path.join(a.out, 'state.json'), 'w'), indent=1, sort_keys=True)
        json.dump({'label': 'DRY RUN, PROVISIONAL RULES (not results)', 'standings': outs[-1]},
                  open(os.path.join(a.out, 'standings.json'), 'w'), indent=1, sort_keys=True)
        print(f'dry run: {len(outs)} check-in(s), {len(audit.records)} audit records -> {a.out}')
        print('not final:', len(scenario.load_config(scn.get('config_overrides')).unresolved()), 'rule(s); output is provisional')
    elif a.cmd == 'replay':
        rep = replay.replay(AuditLog(a.audit).records, use_corrections=not a.no_corrections)
        rep.pop('final_standings', None)
        print(json.dumps(rep, indent=1, sort_keys=True))
        return 0 if rep['deterministic'] else 1
    elif a.cmd == 'report':
        recs = AuditLog(a.audit).records
        cfg = scenario.load_config(scenario.load(a.scenario).get('config_overrides')) if a.scenario else Config.load()
        print(json.dumps({'budget': observe.budget_status(cfg, recs), 'uptime': observe.uptime(recs)}, indent=1, sort_keys=True))
    elif a.cmd == 'estimate':
        print(json.dumps(observe.estimate(Config.load()), indent=1, sort_keys=True))
    elif a.cmd == 'readiness':
        rep = readiness.check()
        print(json.dumps(rep, indent=1, sort_keys=True, default=str) if a.json else readiness.text(rep))
        return 0 if rep['ready_for_live'] else 1
    elif a.cmd == 'digest':
        from s2 import publish
        dgst, h = publish.daily_digest(AuditLog(a.audit).records, a.day)
        print(json.dumps({'digest': dgst, 'sha256': h}, indent=1, sort_keys=True))
    elif a.cmd == 'watchdog':
        from s2 import watchdog
        rep = watchdog.health(AuditLog(a.audit).records, a.now)
        print(json.dumps(rep, indent=1, sort_keys=True))
        return {'ok': 0, 'problems': 1, 'cannot_verify': 3}[rep['status']]   # sends nothing; exit code only
    elif a.cmd == 'checkin':
        from s2 import checkin
        cfg, parts = scenario.parts_for(scenario.load(a.scenario))
        try:
            res = checkin.run_slot(a.audit, a.slot, a.now, 'dry_run', parts, cfg)
        except Exception as e:   # every refusal says why; exit 1
            print(f'REFUSED: {type(e).__name__}: {e}')
            return 1
        print(json.dumps({k: v for k, v in res.items() if k != 'standings'}, sort_keys=True))
    elif a.cmd == 'feedcheck':
        from s2 import feeds
        try:
            src = feeds.RecordedQuoteSource(a.capture)
        except ValueError as e:
            print(f'REFUSED: {e}')
            return 1
        rep = feeds.check_source(src, a.symbols.split(','), a.not_before, a.now, Config.load())
        print(json.dumps(rep, indent=1, sort_keys=True))
        return 0 if rep['usable'] else 1
    elif a.cmd == 'audit-inspect':
        from s2 import audit as A
        st = A.inspect(a.audit)
        print(json.dumps(st, indent=1, sort_keys=True))
        return {'ok': 0, 'missing': 4, 'truncated_tail': 5, 'broken': 6}[st['status']]
    elif a.cmd == 'audit-recover':
        from s2 import audit as A
        try:
            print(json.dumps(A.recover_copy(a.audit, a.out), indent=1, sort_keys=True))
        except A.AuditError as e:
            print(f'REFUSED: {e}')
            return 1
    elif a.cmd == 'audit-runs':
        from s2 import audit as A
        st = A.inspect(a.audit)
        if st['status'] != 'ok':
            print(json.dumps(st, indent=1, sort_keys=True))
            return {'missing': 4, 'truncated_tail': 5, 'broken': 6}[st['status']]
        runs = replay.run_states(AuditLog(a.audit).records)
        print(json.dumps(runs, indent=1, sort_keys=True))
        return 7 if any(r['state'] == 'cut' for r in runs) else 0
    elif a.cmd == 'status':
        from s2 import status
        rep = status.report(a.audit, a.now)
        print(json.dumps(rep, indent=1, sort_keys=True))
        return status.EXIT[rep['overall']]
    elif a.cmd == 'rehearse':
        from s2 import rehearse
        res = rehearse.run(a.out, a.first_day, a.sessions, a.seed)
        print(json.dumps(res, indent=1, sort_keys=True))
        return 0 if res['replay']['deterministic'] and res['check_ins_run'] == res['check_ins_scheduled'] else 1
    elif a.cmd == 'live':
        rep = readiness.check(run_dry=False)
        print(readiness.text(rep))
        print('\nLIVE REFUSED: Season 2 live mode is not available in this build (fails closed).')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
