"""Replay/idempotency after crashes (Dec 28-29; reproduced on d1c1301 first, evidence kept outside the repo).
One definition of a committed run, a fresh record needs a fresh state, the run result is committed in one write, and a run
cut between its fills and its standings stays refused (how to recover it is an open decision)."""
import hashlib
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from s2.tests.helpers import OPS, cfg, scn, tmp
from s2 import audit as A
from s2 import replay, runner, scenario, watchdog
from s2.audit import AuditLog
from s2.canon import canon
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes

BUY = '{"orders": [{"division": "standard", "action": "buy", "symbol": "NVDA", "amount": 10000}]}'
EMPTY = '{"orders": []}'


def transport():
    return FakeTransport(cfg().participants(), {'claude': [{'text': BUY}] * 6, 'gemini': [{'text': EMPTY}] * 6, 'chatgpt': [{'text': EMPTY}] * 6})


def run(state, audit, i, tr):
    s = scn()['slots'][i]
    clock = FakeClock(s['slot'])
    return runner.run_checkin(cfg(), state, s['slot'], audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes(s['quotes'], clock),
                              pack=build_pack(s['pack']['as_of'], s['pack']['quotes']), clock=clock, keys=scenario.DRY_KEYS)


def write_records(recs):
    p = tmp()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        f.writelines(canon(r) + '\n' for r in recs)
    return p


def two_runs():
    a, tr = AuditLog(tmp()), transport()
    st, _ = run(runner.new_state(cfg()), a, 0, tr)
    st1 = st
    st, _ = run(st, a, 1, tr)
    return a, tr, st1, st


class TestCommittedMeansStandingsRecorded(unittest.TestCase):
    def test_a_run_missing_only_its_run_end_is_committed_and_never_run_again(self):
        a, tr, _, _ = two_runs()
        p = write_records(a.records[:-1])                    # the record as a crash between standings and run_end leaves it
        b = AuditLog(p)
        self.assertEqual([r['state'] for r in replay.run_states(b.records)], ['committed', 'committed_unterminated'])
        rebuilt = runner.state_from_record(b.records)
        self.assertEqual(len(rebuilt['books']['claude']['standard']['equity_history']), 2)   # slot 2 is in the state
        n = len(b.records)
        with self.assertRaises(runner.DuplicateRun):
            run(rebuilt, b, 1, tr)
        self.assertEqual(len(b.records), n)
        rp = replay.replay(b.records)
        self.assertEqual((rp['deterministic'], rp['runs'], [u['run_id'] for u in rp['unterminated']]),
                         (True, 2, ['s2-2027-02-08T15:30:00Z']))


class TestFreshRecordNeedsFreshState(unittest.TestCase):
    def test_an_updated_state_on_an_empty_record_is_refused_before_any_record(self):
        _, _, st1, st2 = two_runs()
        for st in (st1, st2):
            b = AuditLog(tmp())
            tr = transport()
            with self.assertRaises(runner.StateMismatch):
                run(st, b, 1, tr)
            self.assertEqual((b.records, tr.calls), ([], []))


class TestAtomicCommit(unittest.TestCase):
    def test_the_result_is_one_write(self):
        a, tr = AuditLog(tmp()), transport()
        st, _ = run(runner.new_state(cfg()), a, 0, tr)
        sizes = []
        real = a.append_batch

        def spy(items):
            sizes.append(len(items))
            return real(items)
        a.append_batch = spy
        with mock.patch.object(os, 'fsync', wraps=os.fsync) as sync:
            run(st, a, 1, tr)
        commit = max(sizes)
        result = [r for r in a.records if r['data'].get('run_id') == 's2-2027-02-08T15:30:00Z'
                  and r['type'] in ('fill', 'refusal', 'financing', 'corporate_action', 'standings', 'run_end')
                  and (r['type'] != 'refusal' or 'seal' in r['data'])]
        self.assertEqual(commit, len(result))                # every result line was in the single commit batch
        self.assertGreaterEqual(commit, 3)
        self.assertEqual(sync.call_count, len(sizes))        # one sync per write, so one for the whole commit

    def test_a_crash_at_the_commit_leaves_no_result_line_and_the_slot_can_be_retried(self):
        a, tr = AuditLog(tmp()), transport()
        st, _ = run(runner.new_state(cfg()), a, 0, tr)
        real = a.append_batch

        def killed(items):
            if any(t == 'standings' for t, _, _ in items):
                raise RuntimeError('killed at the commit')
            return real(items)
        a.append_batch = killed
        with self.assertRaises(RuntimeError):
            run(st, a, 1, tr)
        a.append_batch = real
        states = replay.run_states(a.records)
        self.assertEqual([(r['state'], r['result_lines']) for r in states], [('committed', states[0]['result_lines']), ('incomplete', 0)])
        run(st, a, 1, tr)
        rp = replay.replay(a.records)
        self.assertEqual((rp['deterministic'], rp['runs'], len(rp['incomplete'])), (True, 2, 1))

    def test_a_batch_with_one_bad_record_writes_nothing(self):
        a = AuditLog(tmp())
        a.append('note', '2027-02-08T14:00:00Z', {'i': 0})
        before = A.inspect(a.path)
        with self.assertRaises(ValueError):          # NaN cannot be written in canonical form
            a.append_batch([('note', '2027-02-08T14:00:01Z', {'ok': 1}), ('note', '2027-02-08T14:00:02Z', {'bad': float('nan')})])
        with self.assertRaises(A.AuditError):
            a.append_batch([('note', '2027-02-08T14:00:01Z', {'ok': 1}), ('not-a-type', '2027-02-08T14:00:02Z', {})])
        self.assertEqual(A.inspect(a.path), before)
        self.assertEqual(len(a.records), 1)


class TestCutRunStaysRefused(unittest.TestCase):
    """A run with result lines but no standings (a torn write, or an older record): never accepted, never repaired here."""

    def cut_record(self):
        a, tr, st1, _ = two_runs()
        run2 = [i for i, r in enumerate(a.records) if r['type'] == 'fill' and r['data']['run_id'] == 's2-2027-02-08T15:30:00Z']
        return write_records(a.records[:run2[0] + 1]), tr, st1

    def test_refused_everywhere_with_the_record_unchanged(self):
        p, tr, st1 = self.cut_record()
        with open(p, 'rb') as f:
            before = hashlib.sha256(f.read()).hexdigest()
        b = AuditLog(p)
        self.assertEqual(A.inspect(p)['status'], 'ok')       # the chain is intact: this is not file damage
        self.assertEqual([r['state'] for r in replay.run_states(b.records)], ['committed', 'cut'])
        for fn in (lambda: replay.replay(b.records), lambda: runner.state_from_record(b.records), lambda: run(st1, b, 1, tr)):
            with self.assertRaisesRegex(replay.ReplayError, 'but no standings.*never committed.*S2_DECISION_PACKET'):
                fn()
        self.assertIn('replay_refused', [x['kind'] for x in watchdog.health(b.records, '2027-02-08T16:00:00Z', cfg())['problems']])
        with open(p, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), before)

    def test_cli_audit_runs(self):
        p, _, _ = self.cut_record()
        cli = os.path.join(OPS, 's2', 'cli.py')
        r = subprocess.run([sys.executable, cli, 'audit-runs', '--audit', p], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, [x['state'] for x in json.loads(r.stdout)]), (7, ['committed', 'cut']))


if __name__ == '__main__':
    unittest.main()
