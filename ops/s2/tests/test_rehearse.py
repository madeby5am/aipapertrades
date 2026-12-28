"""The accelerated synthetic rehearsal command (Dec 29): labelled, deterministic, never live. One session keeps it fast."""
import hashlib
import os
import tempfile
import unittest

from s2.tests.helpers import cfg  # noqa: F401  (sets sys.path)
from s2 import rehearse
from s2.audit import AuditLog
from s2.config import Config, Undecided


def digest(p):
    with open(p, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestRehearse(unittest.TestCase):
    def test_one_session_runs_every_slot_replays_and_is_labelled(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, 'a'), os.path.join(d, 'b')
            r = rehearse.run(a, sessions=1)
            self.assertEqual((r['check_ins_scheduled'], r['check_ins_run'], r['replay']['deterministic']), (14, 14, True))
            self.assertIn('SYNTHETIC', r['label'])
            self.assertIn('Not observed trading days', r['label'])
            self.assertFalse(r['status']['ready_for_live'])
            self.assertIn('scoring.loss_rule', r['test_values_used_for'])
            self.assertEqual({s['data']['mode'] for s in AuditLog(os.path.join(a, 'audit.jsonl')).of('run_start')}, {'dry_run'})
            self.assertTrue(all(s['data']['provisional_output'] for s in AuditLog(os.path.join(a, 'audit.jsonl')).of('run_start')))
            rehearse.run(b, sessions=1)
            self.assertEqual(digest(os.path.join(a, 'audit.jsonl')), digest(os.path.join(b, 'audit.jsonl')))   # reproducible
            with self.assertRaises(FileExistsError):
                rehearse.run(a, sessions=1)                                                               # never overwrites

    def test_the_shipped_rules_still_refuse(self):
        from s2 import checkin, scenario
        from s2.tests.helpers import scn, tmp
        _, parts = scenario.parts_for(scn())
        p = tmp()
        with self.assertRaises(Undecided):                    # the rehearsal's TEST values change nothing in the real config
            checkin.run_slot(p, '2027-02-01T14:35:00Z', '2027-02-01T23:00:00Z', 'dry_run', lambda s: parts('2027-02-08T14:35:00Z'), Config.load())
        self.assertFalse(os.path.exists(p))


if __name__ == '__main__':
    unittest.main()
