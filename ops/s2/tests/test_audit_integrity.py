"""Audit-record integrity (Dec 28): one writer at a time, stale locks, interrupted writes and explicit recovery that keeps
the original byte for byte, the platform assumption, and no key value in the record. Each test fails on a2a279b."""
import builtins
import hashlib
import json
import os
import signal
import subprocess
import sys
import unittest
from unittest import mock

from s2.tests.helpers import OPS, scn, tmp
from s2 import audit as A
from s2 import checkin, replay, scenario
from s2.audit import AuditBusy, AuditError, AuditLog

NOW = '2027-02-08T23:00:00Z'


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestOneWriter(unittest.TestCase):
    def test_a_stale_second_writer_cannot_append(self):
        p = tmp()
        a = AuditLog(p)
        a.append('note', '2027-02-08T14:00:00Z', {'i': 0})
        b = AuditLog(p)
        a.append('note', '2027-02-08T14:00:01Z', {'by': 'a'})
        before = digest(p)
        with self.assertRaisesRegex(AuditError, 'changed under this writer'):
            b.append('note', '2027-02-08T14:00:02Z', {'by': 'b'})
        self.assertEqual(digest(p), before)                 # nothing written
        self.assertEqual(A.inspect(p)['status'], 'ok')

    def test_a_check_in_is_refused_while_another_holds_the_lock(self):
        s = scn()
        cfg, parts = scenario.parts_for(s)
        p = tmp()
        with A.exclusive(p):
            with self.assertRaises(AuditBusy):
                checkin.run_slot(p, s['slots'][0]['slot'], NOW, 'dry_run', parts, cfg)
        self.assertFalse(os.path.exists(p))                 # the refused run wrote nothing
        checkin.run_slot(p, s['slots'][0]['slot'], NOW, 'dry_run', parts, cfg)   # lock released: runs
        self.assertEqual(A.inspect(p)['status'], 'ok')

    def test_a_lock_held_by_a_killed_process_does_not_block(self):
        p = tmp()
        code = f"import sys,time; sys.path.insert(0, {OPS!r}); from s2.audit import exclusive\nwith exclusive({p!r}):\n    print('locked', flush=True); time.sleep(60)"
        holder = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'locked')
            with self.assertRaises(AuditBusy):              # held by a live process (another OS process)
                with A.exclusive(p):
                    pass
        finally:
            holder.send_signal(signal.SIGKILL)
            holder.wait(timeout=30)
            holder.stdout.close()
        self.assertTrue(os.path.exists(p + '.lock'))        # the lock FILE stays behind ...
        with A.exclusive(p):                                # ... but the OS dropped the lock with the process
            pass

    def test_no_os_lock_means_no_write(self):
        real = builtins.__import__

        def no_fcntl(name, *a, **k):
            if name == 'fcntl':
                raise ImportError('no fcntl here')
            return real(name, *a, **k)
        with mock.patch.object(builtins, '__import__', no_fcntl):
            with self.assertRaisesRegex(AuditBusy, 'no file lock'):
                with A.exclusive(tmp()):
                    pass


class TestInterruptedWrites(unittest.TestCase):
    def cut(self, extra):
        _, _, a, _ = scenario.run(scn(), tmp())
        with open(a.path, 'ab') as f:
            f.write(extra)
        return a.path

    def test_a_cut_off_record_is_never_read_or_written_as_complete(self):
        for extra in (b'{"seq": 76, "type": "no', json.dumps({'seq': 76}).encode()):   # half a line; a complete-looking line
            p = self.cut(extra)
            self.assertEqual(A.inspect(p)['status'], 'truncated_tail')
            with self.assertRaisesRegex(AuditError, 'truncated_tail.*audit-inspect'):
                AuditLog(p)

    def test_recovery_writes_a_new_copy_and_keeps_the_original_byte_for_byte(self):
        p = self.cut(b'{"seq": 76, "type": "no')
        before = digest(p)
        out = p + '.recovered'
        res = A.recover_copy(p, out)
        self.assertEqual(digest(p), before)
        self.assertTrue(res['original']['unchanged'])
        self.assertEqual((res['original']['status'], res['recovered']['status']), ('truncated_tail', 'ok'))
        self.assertTrue(replay.replay(AuditLog(out).records)['deterministic'])
        with self.assertRaisesRegex(AuditError, 'exists'):
            A.recover_copy(p, out)                          # never overwrites
        with self.assertRaisesRegex(AuditError, 'is the original'):
            A.recover_copy(p, p)

    def test_any_other_damage_is_refused(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        with self.assertRaisesRegex(AuditError, 'status is ok'):
            A.recover_copy(a.path, a.path + '.x')
        with open(a.path) as f:
            lines = f.read().splitlines()
        lines[3] = lines[3].replace('"run_id"', '"run_ID"')
        with open(a.path, 'w') as f:
            f.write('\n'.join(lines) + '\n')
        self.assertEqual(A.inspect(a.path)['status'], 'broken')
        with self.assertRaisesRegex(AuditError, 'status is broken'):
            A.recover_copy(a.path, a.path + '.x')
        self.assertFalse(os.path.exists(a.path + '.x'))

    def test_cli(self):
        cli = os.path.join(OPS, 's2', 'cli.py')
        p = self.cut(b'{"half')
        r = subprocess.run([sys.executable, cli, 'audit-inspect', '--audit', p], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, json.loads(r.stdout)['status']), (5, 'truncated_tail'))
        r = subprocess.run([sys.executable, cli, 'audit-recover', '--audit', p, '--out', p + '.rec'], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout)
        r = subprocess.run([sys.executable, cli, 'audit-inspect', '--audit', p + '.rec'], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)


class TestNoKeyInTheRecord(unittest.TestCase):
    def test_key_values_never_reach_the_record(self):
        secret = {k: f'sk-TEST-SECRET-{k}-0123456789' for k in scenario.DRY_KEYS}
        with mock.patch.object(scenario, 'DRY_KEYS', secret):
            _, _, a, _ = scenario.run(scn(), tmp())
        with open(a.path) as f:
            raw = f.read()
        self.assertEqual([v for v in secret.values() if v in raw], [])
        self.assertNotIn('sk-TEST-SECRET', raw)


if __name__ == '__main__':
    unittest.main()
