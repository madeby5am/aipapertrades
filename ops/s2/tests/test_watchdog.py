"""Season 2 watchdog detector (read only, offline). Thresholds and the alert channel are open rules: nothing is sent."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from s2.tests.helpers import OPS, reforge, scn, tmp
from s2 import readiness, scenario, watchdog
from s2.audit import AuditLog
from s2.canon import canon, sha
from s2.config import Config


def wcfg(**extra):
    """TEST config: the golden scenario's overrides, a season of one day (Feb 8, 2027) and three slots that day."""
    over = {**scn()['config_overrides'],
            'season.dry_run': {'value': ['2027-02-08', '2027-02-08'], 'status': 'provisional', 'source': 'TEST'},
            'schedule.weekday_et': {'value': ['09:35', '10:30', '11:30'], 'status': 'provisional', 'source': 'TEST'}}
    over.update(extra)
    return scenario.load_config(over)


def kinds(rep):
    return sorted(p['kind'] for p in rep['problems'])


class TestDetector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, _, cls.audit, _ = scenario.run(scn(), tmp())

    def test_healthy_right_after_the_runs(self):
        rep = watchdog.health(self.audit.records, '2027-02-08T16:00:00Z', wcfg())
        self.assertEqual((rep['status'], rep['problems'], rep['slots']), ('ok', [], {'due': 1, 'missed': 0, 'ran': 1}))
        self.assertEqual(rep['chain'], 'ok')
        self.assertTrue(rep['replay']['deterministic'])

    def test_a_slot_is_missed_only_once_the_next_one_began(self):
        before = watchdog.health(self.audit.records, '2027-02-08T16:31:00Z', wcfg())    # 11:30 ET began, no later slot yet
        self.assertEqual(before['status'], 'ok')
        after = watchdog.health(self.audit.records, '2027-02-09T14:36:00Z', wcfg())     # next day's 9:35 ET has begun
        self.assertEqual([p['slot'] for p in after['problems'] if p['kind'] == 'missed_slot'], ['2027-02-08T16:30:00Z'])
        self.assertEqual(after['status'], 'problems')

    def test_nothing_is_written_or_sent(self):
        before = sha(canon(self.audit.records))
        with open(self.audit.path, 'rb') as f:
            raw = f.read()
        watchdog.health(self.audit.records, '2027-02-09T14:36:00Z', wcfg())
        self.assertEqual(sha(canon(self.audit.records)), before)
        with open(self.audit.path, 'rb') as f:
            self.assertEqual(f.read(), raw)

    def test_now_is_labelled_self_reported(self):
        rep = watchdog.health(self.audit.records, '2027-02-08T16:00:00Z', wcfg())
        self.assertIn('not an outside timestamp', rep['now_is'])
        self.assertNotIn('outside_timestamp', json.dumps(rep).replace('not an outside timestamp', ''))


class TestProblemsFound(unittest.TestCase):
    def test_broken_chain(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        recs[5]['data']['x'] = 1
        rep = watchdog.health(recs, '2027-02-08T16:00:00Z', wcfg())
        self.assertEqual((rep['status'], kinds(rep)), ('problems', ['chain_broken']))

    def test_replay_mismatch_and_refusal(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        next(r for r in recs if r['type'] == 'fill' and r['data']['participant'] == 'claude')['data']['price'] = 1.0
        self.assertIn('replay_mismatch', kinds(watchdog.health(reforge(recs), '2027-02-08T16:00:00Z', wcfg())))
        recs = json.loads(json.dumps(a.records))
        next(r for r in recs if r['type'] == 'model_call')['data']['latency_s'] = 99.0
        prev = '0' * 64
        for r in recs:                       # a plain re-hash: the seal manifest no longer matches
            r['prev'] = prev
            r['hash'] = sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
            prev = r['hash']
        self.assertIn('replay_refused', kinds(watchdog.health(recs, '2027-02-08T16:00:00Z', wcfg())))

    def test_interrupted_run(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = a.records[:next(i for i, r in enumerate(a.records) if r['type'] == 'seals_published') + 1]
        rep = watchdog.health(recs, '2027-02-08T14:50:00Z', wcfg())
        self.assertEqual(kinds(rep), ['interrupted_run'])

    def test_budget_hard_stop(self):
        a = AuditLog(tmp())
        a.append('model_call', '2027-02-08T14:00:00Z', {'run_id': 'x', 'participant': 'claude', 'ok': True, 'cost_usd': 600.0})
        self.assertIn('budget_cap_reached', kinds(watchdog.health(a.records, '2027-02-08T14:10:00Z', wcfg())))

    def test_a_record_stamped_after_now(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        self.assertIn('record_after_now', kinds(watchdog.health(a.records, '2027-02-08T14:00:00Z', wcfg())))


class TestOpenRulesAreNeverHealthy(unittest.TestCase):
    def test_a_past_day_with_an_open_schedule_rule_cannot_be_verified(self):
        over = {k: v for k, v in scn()['config_overrides'].items() if k != 'season.holiday_schedule'}
        over['season.dry_run'] = {'value': ['2027-02-15', '2027-02-15'], 'status': 'provisional', 'source': 'TEST'}
        c = scenario.load_config(over)
        self.assertIsNone(c.get('season.holiday_schedule', need=False))
        rep = watchdog.health([], '2027-02-15T23:00:00Z', c)
        self.assertEqual((rep['status'], rep['cannot_verify_days']), ('cannot_verify', ['2027-02-15']))

    def test_shipped_config_is_never_reported_ok(self):
        rep = watchdog.health([], '2027-02-16T12:00:00Z', Config.load())
        self.assertNotEqual(rep['status'], 'ok')


class TestReadinessStillClosed(unittest.TestCase):
    def test_detector_alone_does_not_open_the_gate(self):
        def item(c):
            return next(i for i in readiness.check(c, run_dry=False)['items'] if i['id'] == 'watchdog')
        self.assertTrue(readiness._watchdog_detector_ok())
        self.assertFalse(item(Config.load())['ok'])
        self.assertIn('detector is built', item(Config.load())['detail'])
        with mock.patch.object(readiness, 'WATCHDOG_ALERTS_BUILT', True):
            self.assertFalse(item(Config.load())['ok'])                 # the alert channel rule is still open
        self.assertEqual((Config.load().status('watchdog.alert_channel'), Config.load().get('watchdog.alert_channel', need=False)), ('open', None))


class TestCli(unittest.TestCase):
    def test_exit_code_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'run')
            r = subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), 'dry-run', '--out', out], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), 'watchdog', '--audit', os.path.join(out, 'audit.jsonl'),
                                '--now', '2027-02-08T16:00:00Z'], capture_output=True, text=True, timeout=120)
            rep = json.loads(r.stdout)
            # the record's own (shipped-schedule) config starts the season on Feb 1: earlier slots were never run
            self.assertEqual((r.returncode, rep['status']), (1, 'problems'))
            self.assertIn('missed_slot', kinds(rep))


if __name__ == '__main__':
    unittest.main()
