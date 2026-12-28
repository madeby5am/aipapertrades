"""Code provenance in the record and the one-shot status report (Dec 29). Offline; read-only on records."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from s2.tests.helpers import OPS, cfg, reforge, scn, tmp
from s2 import provenance, replay, runner, scenario, status, watchdog
from s2.audit import AuditLog
from s2.canon import canon
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes
from s2.tests.test_watchdog import wcfg

PKG = os.path.join(OPS, 's2')


def fingerprint_of(copy_root):
    r = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); from s2 import provenance; '
                        'print(provenance.code_fingerprint())', copy_root], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def digest(p):
    with open(p, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def write_records(recs):
    p = tmp()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        f.writelines(canon(r) + '\n' for r in recs)
    return p


class TestFingerprint(unittest.TestCase):
    def test_same_code_gives_the_same_fingerprint_in_any_checkout_path(self):
        here = provenance.code_fingerprint()
        self.assertRegex(here, r'^[0-9a-f]{64}$')
        with tempfile.TemporaryDirectory(prefix='one-') as d1, tempfile.TemporaryDirectory(prefix='another-deeper-') as d2:
            roots = []
            for d in (d1, os.path.join(d2, 'nested', 'checkout')):
                shutil.copytree(PKG, os.path.join(d, 's2'), ignore=shutil.ignore_patterns('__pycache__'))
                roots.append(d)
            self.assertEqual([fingerprint_of(r) for r in roots], [here, here])
            with open(os.path.join(roots[0], 's2', 'tests', 'helpers.py'), 'a') as f:
                f.write('\n# a test file changed\n')
            self.assertEqual(fingerprint_of(roots[0]), here)             # tests are not part of the runner's fingerprint
            with open(os.path.join(roots[0], 's2', 'fills.py'), 'a') as f:
                f.write('\n# one byte of runner code changed\n')
            self.assertNotEqual(fingerprint_of(roots[0]), here)
            with open(os.path.join(roots[1], 's2', 'prompts', 'system_v1.txt'), 'a') as f:
                f.write(' ')
            self.assertNotEqual(fingerprint_of(roots[1]), here)          # the prompt is part of it

    def test_runner_info_has_no_path_or_secret(self):
        info = provenance.runner_info()
        self.assertEqual(sorted(info), ['code_sha', 'implementation', 'platform', 'python'])
        for v in info.values():
            self.assertNotIn(os.sep, str(v))

    def test_the_record_holds_the_fingerprint_but_no_filesystem_path(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        starts = a.of('run_start')
        self.assertEqual({s['data']['runner']['code_sha'] for s in starts}, {provenance.code_fingerprint()})
        with open(a.path) as f:
            raw = f.read()
        for private in (os.path.dirname(a.path), OPS, os.path.expanduser('~'), tempfile.gettempdir() + os.sep):
            self.assertNotIn(private, raw, private)


class TestOlderRecordsStillWork(unittest.TestCase):
    def old_shape(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        for r in recs:
            if r['type'] == 'run_start':
                del r['data']['runner']                                   # as written before Dec 29
        return write_records(reforge(recs))

    def test_replay_state_and_watchdog_accept_a_record_without_code_provenance(self):
        recs = AuditLog(self.old_shape()).records
        rp = replay.replay(recs)
        self.assertEqual((rp['deterministic'], rp['runs'], len(rp['runs_without_code_record']), rp['code_changes']), (True, 2, 2, []))
        self.assertIsNone(rp['replayed_with']['same_code_as_last_run'])   # unknown, said as unknown
        self.assertIsNotNone(runner.state_from_record(recs))
        self.assertNotIn('replay_refused', [p['kind'] for p in watchdog.health(recs, '2027-02-08T16:00:00Z', wcfg())['problems']])

    def test_a_new_run_continues_an_older_record(self):
        a = AuditLog(self.old_shape())
        c = cfg()
        s = dict(scn()['slots'][1], slot='2027-02-08T16:30:00Z')         # a later slot, reusing slot 2's fixtures
        quotes = {k: [dict(v[0], quote_time='2027-02-08T16:30:40Z', fetched_at='2027-02-08T16:30:42Z')] for k, v in s['quotes'].items()}
        clock = FakeClock(s['slot'])
        tr = FakeTransport(c.participants(), {p: [{'text': '{"orders": []}'}] for p in ('claude', 'gemini', 'chatgpt')})
        runner.run_checkin(c, runner.state_from_record(a.records), s['slot'], a, mode='dry_run', transport=tr,
                           quote_source=FixtureQuotes(quotes, clock), pack=build_pack('2027-02-08T16:29:00Z'), clock=clock, keys=scenario.DRY_KEYS)
        rp = replay.replay(a.records)
        self.assertEqual((rp['deterministic'], rp['runs'], len(rp['runs_without_code_record'])), (True, 3, 2))
        self.assertTrue(rp['replayed_with']['same_code_as_last_run'])

    def test_a_code_change_between_runs_is_reported_not_judged(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        [r for r in recs if r['type'] == 'run_start'][1]['data']['runner']['code_sha'] = 'f' * 64
        rp = replay.replay(reforge(recs))
        self.assertTrue(rp['deterministic'])
        self.assertEqual([(c['run_id'], c['to']) for c in rp['code_changes']], [('s2-2027-02-08T15:30:00Z', 'f' * 64)])
        self.assertFalse(rp['replayed_with']['same_code_as_last_run'])
        info = [i['kind'] for i in watchdog.health(recs, '2027-02-08T16:00:00Z', wcfg())['info']]
        self.assertIn('code_changed', info)
        self.assertIn('replayed_with_different_code', info)


class TestStatus(unittest.TestCase):
    NOW = '2027-02-08T16:00:00Z'

    def good(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        return a

    def test_ok_and_attention(self):
        a = self.good()
        rep = status.report(a.path, self.NOW, wcfg())
        self.assertEqual((rep['overall'], rep['why'], rep['runs']['committed'], rep['ready_for_live']), ('ok', [], 2, False))
        rep = status.report(a.path, '2027-02-09T14:36:00Z', wcfg())
        self.assertEqual((rep['overall'], rep['why']), ('attention', ['missed_slot']))

    def test_missing_cut_off_and_broken_records_are_blocked_with_a_reason(self):
        a = self.good()
        missing = status.report(os.path.join(os.path.dirname(a.path), 'nope.jsonl'), self.NOW, wcfg())
        self.assertEqual((missing['overall'], missing['file']['status']), ('blocked', 'missing'))
        with open(a.path, 'ab') as f:
            f.write(b'{"half')
        cut = status.report(a.path, self.NOW, wcfg())
        self.assertEqual((cut['overall'], cut['file']['status']), ('blocked', 'truncated_tail'))
        self.assertIn('audit-recover', cut['why'][0])
        b = self.good()
        with open(b.path) as f:
            lines = f.read().splitlines()
        lines[3] = lines[3].replace('"run_id"', '"run_ID"')
        with open(b.path, 'w') as f:
            f.write('\n'.join(lines) + '\n')
        broken = status.report(b.path, self.NOW, wcfg())
        self.assertEqual((broken['overall'], broken['file']['status']), ('blocked', 'broken'))
        self.assertIn('nothing is repaired automatically', broken['why'][0])
        for rep in (missing, cut, broken):
            self.assertNotIn('runs', rep)                                 # nothing is read from a record that is not intact
            self.assertFalse(rep['ready_for_live'])

    def test_a_cut_run_is_blocked(self):
        a = self.good()
        i = [k for k, r in enumerate(a.records) if r['type'] == 'fill' and r['data']['run_id'] == 's2-2027-02-08T15:30:00Z'][0]
        rep = status.report(write_records(a.records[:i + 1]), self.NOW, wcfg())
        self.assertEqual((rep['overall'], rep['runs']['cut']), ('blocked', 1))
        self.assertIn('cut_run', rep['why'])
        self.assertIn('replay_refused', rep['why'])

    def test_status_writes_nothing_and_shows_no_directory(self):
        a = self.good()
        before = digest(a.path)
        text = json.dumps(status.report(a.path, self.NOW, wcfg()))
        self.assertEqual(digest(a.path), before)
        self.assertEqual(sorted(os.listdir(os.path.dirname(a.path))), ['audit.jsonl'])
        self.assertNotIn(os.path.dirname(a.path), text)
        self.assertIn('"record": "audit.jsonl"', text)

    def test_cli_exit_codes(self):
        cli = os.path.join(PKG, 'cli.py')
        a = self.good()

        def run_cli(path):
            return subprocess.run([sys.executable, cli, 'status', '--audit', path, '--now', self.NOW], capture_output=True, text=True, timeout=120)
        r = run_cli(a.path)                              # the record's own config starts the season on Feb 1: earlier slots unrun
        self.assertEqual((r.returncode, json.loads(r.stdout)['overall']), (1, 'attention'))
        r = run_cli(a.path + '.missing')
        self.assertEqual((r.returncode, json.loads(r.stdout)['overall']), (2, 'blocked'))
        self.assertNotIn(os.path.dirname(a.path), r.stdout)


if __name__ == '__main__':
    unittest.main()
