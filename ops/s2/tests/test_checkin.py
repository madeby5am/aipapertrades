"""checkin.run_slot: one scheduled slot per call, state from the record alone (Dec 28). Offline."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from s2.tests.helpers import OPS, scn, tmp
from s2 import checkin, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import sha
from s2.config import ConfigNotFinal, Undecided

NOW = '2027-02-08T23:00:00Z'


class TestOneSlotPerProcess(unittest.TestCase):
    def test_separate_calls_equal_one_continuous_run(self):
        s = scn()
        cfg, parts = scenario.parts_for(s)
        p = tmp()
        for sl in s['slots']:                       # each call stands for a fresh process: only the record carries state
            checkin.run_slot(p, sl['slot'], NOW, 'dry_run', parts, cfg)
        _, outs, cont, _ = scenario.run(scn(), tmp())
        recs = AuditLog(p).records
        self.assertEqual(sha(replay.replay(recs)['final_standings']), sha(outs[-1]))
        self.assertTrue(replay.replay(recs)['deterministic'])
        self.assertEqual(sha(runner.comparable(runner.state_from_record(recs))), sha(runner.comparable(runner.state_from_record(cont.records))))

    def test_refusals_come_before_any_record(self):
        s = scn()
        cfg, parts = scenario.parts_for(s)
        first = s['slots'][0]['slot']
        cases = [(first, '2027-02-08T14:00:00Z', 'after now'),                 # future slot
                 ('2027-02-08T14:36:00Z', NOW, 'not a scheduled check-in'),    # not in the schedule
                 ('2026-12-01T14:35:00Z', NOW, 'outside the season')]
        for slot, now, why in cases:
            p = tmp()
            with self.assertRaisesRegex(checkin.SlotRefused, why):
                checkin.run_slot(p, slot, now, 'dry_run', parts, cfg)
            self.assertEqual(AuditLog(p).records, [])

    def test_a_day_whose_schedule_rule_is_open_is_refused(self):
        s = scn()
        s['config_overrides'] = {k: v for k, v in s['config_overrides'].items() if k != 'season.holiday_schedule'}
        cfg, parts = scenario.parts_for(s)
        p = tmp()
        with self.assertRaises(Undecided):
            checkin.run_slot(p, '2027-02-15T14:35:00Z', '2027-02-16T00:00:00Z', 'dry_run', parts, cfg)   # Presidents' Day
        self.assertEqual(AuditLog(p).records, [])

    def test_a_completed_slot_is_refused(self):
        s = scn()
        cfg, parts = scenario.parts_for(s)
        p = tmp()
        checkin.run_slot(p, s['slots'][0]['slot'], NOW, 'dry_run', parts, cfg)
        n = len(AuditLog(p).records)
        with self.assertRaises(runner.DuplicateRun):
            checkin.run_slot(p, s['slots'][0]['slot'], NOW, 'dry_run', parts, cfg)
        self.assertEqual(len(AuditLog(p).records), n)

    def test_live_still_refuses_before_any_record(self):
        s = scn()
        cfg, parts = scenario.parts_for(s)
        p = tmp()
        with self.assertRaises(ConfigNotFinal):
            checkin.run_slot(p, s['slots'][0]['slot'], NOW, 'live', parts, cfg)
        self.assertEqual(AuditLog(p).records, [])


class TestCli(unittest.TestCase):
    def test_checkin_command(self):
        cli = os.path.join(OPS, 's2', 'cli.py')
        fx = scenario.fixture('scenario_basic.json')
        with tempfile.TemporaryDirectory() as d:
            audit = os.path.join(d, 'audit.jsonl')
            for slot in ('2027-02-08T14:35:00Z', '2027-02-08T15:30:00Z'):
                r = subprocess.run([sys.executable, cli, 'checkin', '--audit', audit, '--slot', slot, '--now', NOW, '--scenario', fx],
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(json.loads(r.stdout)['slot'], slot)
            r = subprocess.run([sys.executable, cli, 'checkin', '--audit', audit, '--slot', '2027-02-08T15:30:00Z', '--now', NOW, '--scenario', fx],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 1)
            self.assertIn('REFUSED: DuplicateRun', r.stdout)
            r = subprocess.run([sys.executable, cli, 'replay', '--audit', audit], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == '__main__':
    unittest.main()
