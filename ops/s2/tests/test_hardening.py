"""Dec 27 hardening (each test fails on 83593ab): own risk rules validated before any record; invalid-order refusals
re-derived by replay; the daily digest refuses a record that does not replay; rule changes are reported."""
import json
import os
import tempfile
import unittest
from unittest import mock

from s2.tests.helpers import cfg, reforge, scn, tmp
from s2 import fills, publish, readiness, replay, runner, scenario, watchdog
from s2.audit import AuditLog
from s2.config import Config
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes

IDS = {'claude', 'gemini', 'chatgpt'}


class TestOwnRules(unittest.TestCase):
    def test_malformed_or_unenforceable_rules_are_refused(self):
        for bad in ({'claude': {'max_position': '0.1'}}, {'claude': 'strict please'}, {'claude': {'deny_symbols': 'SPY'}},
                    {'claude': {'max_positon': 0.1}}, {'claude': {'max_position': 2}}, {'claude': {'max_leverage': True}},
                    {'claude': {'max_leverage': None}}, {'nobody': {}}, ['claude']):
            self.assertTrue(fills.own_limits_problems(bad, IDS), bad)
        self.assertEqual(fills.own_limits_problems({'claude': {'max_position': 0.3, 'max_leverage': 1.5, 'deny_symbols': ['TQQQ']},
                                                    'gemini': {}}, IDS), [])

    def test_refused_before_any_record_or_call(self):
        c = cfg()
        s = scn()['slots'][0]
        for bad in ({'claude': {'max_position': '0.1'}}, {'claude': {'deny_symbols': 'SPY'}}):
            audit = AuditLog(tmp())
            tr = FakeTransport(c.participants(), {})
            with self.assertRaisesRegex(ValueError, 'invalid own risk rules'):
                runner.run_checkin(c, runner.new_state(c, bad), s['slot'], audit, mode='dry_run', transport=tr,
                                   quote_source=FixtureQuotes(s['quotes'], FakeClock(s['slot'])),
                                   pack=build_pack(s['pack']['as_of'], s['pack']['quotes']), clock=FakeClock(s['slot']), keys=scenario.DRY_KEYS)
            self.assertEqual((audit.records, tr.calls), ([], []))

    def test_readiness_needs_valid_rules_for_every_ai(self):
        def item(content):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, 'own_limits.json')
                if content is not None:
                    with open(p, 'w') as f:
                        f.write(content)
                with mock.patch.object(readiness, 'OWN_LIMITS', p):
                    return next(i for i in readiness.check(Config.load(), run_dry=False)['items'] if i['id'] == 'own_risk_rules')
        self.assertIn('does not exist', item(None)['detail'])
        self.assertIn('not valid JSON', item('{oops')['detail'])
        self.assertIn('no rules written', item('{"claude": {}}')['detail'])
        self.assertIn('unknown rule', item('{"claude": {"max_positon": 0.1}, "gemini": {}, "chatgpt": {}}')['detail'])
        self.assertTrue(item('{"claude": {"max_position": 0.3}, "gemini": {}, "chatgpt": {}}')['ok'])


class TestReplayDerivesInvalidOrderRefusals(unittest.TestCase):
    def test_a_forged_or_removed_invalid_order_line_is_caught(self):
        _, _, a, _ = scenario.run(scn(), tmp())     # the golden run has one invalid order from claude
        for change in ('forge', 'remove'):
            recs = json.loads(json.dumps(a.records))
            i = next(k for k, r in enumerate(recs) if r['type'] == 'refusal' and r['data'].get('reason') == 'invalid_order')
            if change == 'forge':
                recs[i]['data']['why'] = 'forged'
            else:
                del recs[i]
            with self.assertRaisesRegex(replay.ReplayError, 'invalid-order refusals differ'):
                replay.replay(reforge(recs))


class TestDigestNeedsAReplayingRecord(unittest.TestCase):
    def test_no_digest_for_a_record_that_does_not_replay(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        next(r for r in recs if r['type'] == 'fill')['data']['price'] = 1.0
        with self.assertRaisesRegex(publish.PublishError, 'does not replay exactly'):
            publish.daily_digest(reforge(recs), '2027-02-08')
        publish.daily_digest(a.records, '2027-02-08')                       # the untouched record still gets one


class TestRuleChangesReported(unittest.TestCase):
    def test_a_change_between_runs_is_listed_and_a_frozen_change_is_a_problem(self):
        c1 = cfg()
        raw = json.loads(json.dumps(c1.raw))
        raw['entries']['fills.min_delay_s']['value'] = 6
        c2 = Config(raw)
        audit = AuditLog(tmp())
        hold = {p: [{'text': '{"orders": []}'}] * 2 for p in IDS}
        tr = FakeTransport(c1.participants(), hold)
        st = runner.new_state(c1)
        for c, s in ((c1, scn()['slots'][0]), (c2, scn()['slots'][1])):
            clock = FakeClock(s['slot'])
            st, _ = runner.run_checkin(c, st, s['slot'], audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes(s['quotes'], clock),
                                       pack=build_pack(s['pack']['as_of'], s['pack']['quotes']), clock=clock, keys=scenario.DRY_KEYS)
        rp = replay.replay(audit.records)
        self.assertEqual([(x['from'], x['to'], x['was_frozen']) for x in rp['rule_changes']], [(c1.sha, c2.sha, False)])
        rep = watchdog.health(audit.records, '2027-02-08T16:00:00Z', c2)
        self.assertIn('rules_changed', [i['kind'] for i in rep['info']])                # not frozen: reported only
        frozen = dict(rp['rule_changes'][0], was_frozen=True)
        with mock.patch.object(replay, 'replay', return_value={**rp, 'rule_changes': [frozen]}):
            rep = watchdog.health(audit.records, '2027-02-08T16:00:00Z', c2)
        self.assertIn('rules_changed', [p['kind'] for p in rep['problems']])            # frozen rules changed: a problem


if __name__ == '__main__':
    unittest.main()
