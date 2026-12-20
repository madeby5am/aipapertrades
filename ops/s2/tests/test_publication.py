"""T2 'hash published before the fill' and the T4 daily digest (both proposals in the Nov 1 plan, owner approval pending).
Offline. Nothing here is, or may claim to be, an outside timestamp."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from s2.tests.helpers import OPS, cfg, scn, tmp
from s2 import participants, publish, readiness, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import canon, sha
from s2.config import Config
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes
from s2.tests.test_requirements import final_cfg

EMPTY = '{"orders": []}'
HOLD = {p: [{'text': EMPTY}] * 2 for p in ('claude', 'gemini', 'chatgpt')}


def one_slot(publisher=None, audit=None):
    c = cfg()
    s = scn()['slots'][0]
    clock = FakeClock(s['slot'])
    audit = audit or AuditLog(tmp())
    runner.run_checkin(c, runner.new_state(c), s['slot'], audit, mode='dry_run', transport=FakeTransport(c.participants(), HOLD),
                       quote_source=FixtureQuotes(s['quotes'], clock), pack=build_pack(s['pack']['as_of'], s['pack']['quotes']),
                       clock=clock, keys=scenario.DRY_KEYS, publisher=publisher)
    return audit


class TestManifestBeforeFill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, _, cls.audit, _ = scenario.run(scn(), tmp())

    def test_one_manifest_per_run_after_the_seals_and_before_any_quote(self):
        for run in [r['data']['run_id'] for r in self.audit.of('run_start')]:
            pub = self.audit.of('seals_published', run)[0]
            ms = self.audit.of('seal_manifest', run)
            quotes = [r['seq'] for r in self.audit.of('quote', run)]
            self.assertEqual(len(ms), 1)
            self.assertTrue(pub['seq'] < ms[0]['seq'] < min(quotes))
            m = ms[0]['data']['manifest']
            self.assertEqual(m['seals'], pub['data']['seals'])
            self.assertEqual(m['audit_head_after_seals'], pub['hash'])
            self.assertEqual(ms[0]['data']['manifest_sha'], sha(m))

    def test_nothing_claims_an_outside_timestamp(self):
        for r in self.audit.of('seal_manifest'):
            for part in (r['data']['manifest'], r['data']['receipt']):
                self.assertEqual((part['outside_timestamp'], part['anchored']), (None, False))
            self.assertEqual((r['data']['receipt']['kind'], r['data']['receipt']['published']), ('none', False))

    def test_the_manifest_is_deterministic(self):
        _, _, again, _ = scenario.run(scn(), tmp())
        self.assertEqual([r['data']['manifest_sha'] for r in again.of('seal_manifest')],
                         [r['data']['manifest_sha'] for r in self.audit.of('seal_manifest')])


class TestPublisher(unittest.TestCase):
    def test_local_publisher_writes_the_exact_manifest_and_says_it_is_not_a_publication(self):
        with tempfile.TemporaryDirectory() as d:
            audit = one_slot(publish.LocalDirPublisher(d))
            rec = audit.of('seal_manifest')[0]['data']
            with open(os.path.join(d, rec['manifest_sha'] + '.json')) as f:
                self.assertEqual(f.read(), canon(rec['manifest']))
            self.assertEqual((rec['receipt']['kind'], rec['receipt']['published']), ('local', False))
            self.assertTrue(replay.replay(audit.records)['deterministic'])

    def test_a_failed_publication_fills_nothing(self):
        def broken(manifest, msha):
            raise OSError('destination unreachable')
        audit = AuditLog(tmp())
        with self.assertRaises(publish.PublishError):
            one_slot(broken, audit)
        self.assertEqual([r['data']['reason'] for r in audit.of('miss')], ['publish_failed'])
        self.assertEqual((audit.of('quote'), audit.of('fill'), audit.of('standings')), ([], [], []))
        rp = replay.replay(audit.records)
        self.assertEqual((rp['runs'], len(rp['incomplete'])), (0, 1))

    def test_receipts_may_not_claim_an_outside_timestamp_or_another_manifest(self):
        for bad in (lambda m, h: {'manifest_sha': h, 'outside_timestamp': '2027-02-08T14:35:10Z'},
                    lambda m, h: {'manifest_sha': h, 'anchored': True}, lambda m, h: {'manifest_sha': '0' * 64}, lambda m, h: None):
            audit = AuditLog(tmp())
            with self.assertRaises(publish.PublishError):
                one_slot(bad, audit)
            self.assertEqual(audit.of('quote'), [])


class TestLiveNeedsARealPublisher(unittest.TestCase):
    def test_none_or_local_publisher_keeps_live_closed(self):
        c = final_cfg()
        for pub in (None, publish.LocalDirPublisher(tempfile.gettempdir())):
            audit = AuditLog(tmp())
            with mock.patch('s2.readiness.check', return_value={'ready_for_live': True, 'items': []}):
                with self.assertRaisesRegex(runner.LiveNotReady, 'seal publisher'):
                    runner.run_checkin(c, runner.new_state(c), '2027-02-08T14:35:00Z', audit, mode='live',
                                       transport=participants.urllib_transport, quote_source=object(), pack=None,
                                       clock=FakeClock('2027-02-08T14:35:00Z'), publisher=pub)
            self.assertEqual(audit.records, [])

    def test_readiness_items_need_the_rule_and_the_code(self):
        it = {i['id']: i for i in readiness.check(Config.load(), run_dry=False)['items']}
        self.assertFalse(it['seal_publication']['ok'])
        self.assertFalse(it['outside_timestamp_anchoring']['ok'])
        self.assertIn('NOT anchored', it['outside_timestamp_anchoring']['detail'])
        with mock.patch.multiple(readiness, PUBLISHER_BUILT=True, ANCHORING_BUILT=True):
            it = {i['id']: i for i in readiness.check(Config.load(), run_dry=False)['items']}   # code alone: rules still open
        self.assertFalse(it['seal_publication']['ok'])
        self.assertFalse(it['outside_timestamp_anchoring']['ok'])
        real = Config.load()
        for k in ('publication.seal_destination', 'publication.anchor_service'):
            self.assertEqual((real.status(k), real.get(k, need=False)), ('open', None))


class TestManifestCatchesRewrites(unittest.TestCase):
    def test_a_plain_rehash_after_an_edit_breaks_a_later_manifest(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        # a field no other check covers (a call's recorded latency), written before the seals: only the manifest notices
        next(r for r in recs if r['type'] == 'model_call')['data']['latency_s'] = 99.0
        prev = '0' * 64
        for r in recs:
            r['prev'] = prev
            r['hash'] = sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
            prev = r['hash']
        with self.assertRaisesRegex(replay.ReplayError, 'seal manifest does not match'):
            replay.replay(recs)

    def test_a_missing_or_late_manifest_is_refused(self):
        from s2.tests.helpers import reforge
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        i = next(k for k, r in enumerate(recs) if r['type'] == 'seal_manifest')
        late = recs[:i] + recs[i + 1:]
        j = next(k for k, r in enumerate(late) if r['type'] == 'fill')
        late = late[:j] + [recs[i]] + late[j:]                       # moved after the first quotes
        for bad in (recs[:i] + recs[i + 1:], late):
            with self.assertRaisesRegex(replay.ReplayError, 'no single seal manifest'):
                replay.replay(reforge(json.loads(json.dumps(bad))))


class TestDailyDigest(unittest.TestCase):
    def test_deterministic_complete_and_not_anchored(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        _, _, b, _ = scenario.run(scn(), tmp())
        da, ha = publish.daily_digest(a.records, '2027-02-08')
        db, hb = publish.daily_digest(b.records, '2027-02-08')
        self.assertEqual((da, ha), (db, hb))
        self.assertEqual(ha, sha(da))
        self.assertEqual(len(da['runs']), 2)
        self.assertTrue(all(r['manifest_sha'] and r['standings_sha'] for r in da['runs']))
        self.assertEqual(da['audit_head'], a.records[-1]['hash'])
        self.assertEqual((da['outside_timestamp'], da['anchored']), (None, False))
        with self.assertRaises(publish.PublishError):
            publish.daily_digest(a.records, '2027-02-09')

    def test_any_later_record_that_day_changes_the_digest(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        _, before = publish.daily_digest(a.records, '2027-02-08')
        a.append('note', '2027-02-08T20:00:00Z', {'x': 1})
        _, after = publish.daily_digest(a.records, '2027-02-08')
        self.assertNotEqual(before, after)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'run')
            r = subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), 'dry-run', '--out', out], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), 'digest', '--audit', os.path.join(out, 'audit.jsonl'),
                                '--day', '2027-02-08'], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            j = json.loads(r.stdout)
            self.assertEqual(j['sha256'], sha(j['digest']))
            self.assertFalse(j['digest']['anchored'])


if __name__ == '__main__':
    unittest.main()
