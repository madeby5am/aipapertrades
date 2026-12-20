"""Dec 20 adversarial review of c779810 (and the stale-state defect found alongside it): each test fails on c779810."""
import json
import unittest
from unittest import mock

from s2.tests.helpers import REVIEWER, cfg, reforge, scn, scn_with_reviewer, tmp
from s2 import participants, prompt, publish, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import sha
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes
from s2.tests.test_requirements import final_cfg

EMPTY = '{"orders": []}'


def slot(audit, state, c=None, replies=None, publisher=None, quotes=None, transport=None, i=0):
    c = c or cfg()
    s = scn()['slots'][i]
    clock = FakeClock(s['slot'])
    tr = transport or FakeTransport(c.participants(), replies or {p: [{'text': EMPTY}] for p in ('claude', 'gemini', 'chatgpt')})
    st, _ = runner.run_checkin(c, state, s['slot'], audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes(quotes or s['quotes'], clock),
                               pack=build_pack(s['pack']['as_of'], s['pack']['quotes']), clock=clock, keys=scenario.DRY_KEYS, publisher=publisher)
    return st, tr


class TestCorrectionSignoff(unittest.TestCase):
    def correct(self, scenario_dict, **kw):
        _, _, a, _ = scenario.run(scenario_dict, tmp())
        q = next(r for r in a.records if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'SPY')['data']['quote']
        c = replay.correction('T-1', {'type': 'quote', 'quote_id': q['quote_id']}, {'bid': q['bid'] * 1.5, 'ask': q['ask'] * 1.5}, 'x',
                              reviewer=kw.get('reviewer', REVIEWER), signed_off=True)
        c.update({k: v for k, v in kw.items() if k in ('signed_off', 'set')})
        a.append('correction', '2027-02-09T00:00:00Z', c)
        return replay.replay(a.records)

    def test_string_false_or_any_reviewer_is_never_applied(self):
        for kw, why in (({'signed_off': 'false'}, 'not signed off'), ({'signed_off': 1}, 'not signed off'),
                        ({'reviewer': 'anyone'}, 'someone other than the named reviewer')):
            rp = self.correct(scn_with_reviewer(), **kw)
            self.assertEqual((rp['corrections_applied'], rp['affected']), ([], []), kw)
            self.assertIn(why, rp['pending_corrections'][0]['pending_why'])

    def test_no_correction_applies_while_no_reviewer_is_decided(self):
        rp = self.correct(scn())
        self.assertEqual(rp['corrections_applied'], [])
        self.assertIn('no reviewer is decided', rp['pending_corrections'][0]['pending_why'])

    def test_the_named_reviewer_with_a_real_true_applies(self):
        self.assertEqual(self.correct(scn_with_reviewer())['corrections_applied'], ['T-1'])

    def test_only_price_and_volume_fields(self):
        for field, value in (('halted', True), ('borrow_available', False), ('quote_time', '2027-02-08T14:35:50Z'), ('asset_class', 'crypto'), ('source', 'x')):
            rp = self.correct(scn_with_reviewer(), set={field: value})
            self.assertEqual(rp['corrections_applied'], [], field)
            self.assertIn('only price and volume data', rp['rejected_corrections'][0]['why'])


class TestStandingsContent(unittest.TestCase):
    def test_edited_standings_are_caught_with_or_without_their_hash(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        st = [r for r in recs if r['type'] == 'standings'][-1]
        st['data']['standings']['overall']['chatgpt'] = 99
        with self.assertRaisesRegex(replay.ReplayError, 'do not match their own hash'):
            replay.replay(reforge(json.loads(json.dumps(recs))))
        st['data']['sha'] = sha(st['data']['standings'])          # a careful forger also fixes the hash field
        rp = replay.replay(reforge(recs))
        self.assertFalse(rp['deterministic'])


class TestQuotesAfterPublication(unittest.TestCase):
    def test_quotes_fetched_before_a_slow_publication_finished_are_refused(self):
        class Slow:
            kind = 'local'

            def __init__(self, clock_holder):
                self.h = clock_holder

            def __call__(self, manifest, msha):
                self.h['clock'].advance_to(self.h['clock']().replace(minute=self.h['clock']().minute + 2))   # takes 2 minutes
                return publish.LocalDirPublisher(tmp() + '.d')(manifest, msha)
        c = cfg()
        s = scn()['slots'][0]
        clock = FakeClock(s['slot'])
        audit = AuditLog(tmp())
        tr = FakeTransport(c.participants(), {p: [{'text': EMPTY}] for p in ('claude', 'gemini', 'chatgpt')})
        with self.assertRaisesRegex(Exception, 'before the seal manifest was published'):
            runner.run_checkin(c, runner.new_state(c), s['slot'], audit, mode='dry_run', transport=tr,
                               quote_source=FixtureQuotes(s['quotes'], clock), pack=build_pack(s['pack']['as_of'], s['pack']['quotes']),
                               clock=clock, keys=scenario.DRY_KEYS, publisher=Slow({'clock': clock}))
        self.assertEqual((audit.of('quote'), audit.of('fill')), ([], []))

    def test_receipt_time_checks(self):
        q = {'fetched_at': '2027-02-08T14:35:42Z', 'quote_time': '2027-02-08T14:35:40Z'}
        self.assertIsNone(runner.quote_receipt_problem(q, '2027-02-08T14:35:43Z', 60))
        self.assertEqual(runner.quote_receipt_problem(q, '2027-02-08T14:35:41Z', 60), 'fetched_after_received')
        self.assertEqual(runner.quote_receipt_problem(q, '2027-02-08T14:37:00Z', 60), 'stale_on_receipt')

    def test_replay_needs_the_runner_receipt_time(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        next(r for r in recs if r['type'] == 'quote')['data'].pop('received_at')
        with self.assertRaisesRegex(replay.ReplayError, 'not received after the seal manifest'):
            replay.replay(reforge(recs))


class TestSealedWordsMatchTheAnswer(unittest.TestCase):
    def forge(self, pid, change):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        d = next(r for r in recs if r['type'] == 'decision_sealed' and r['data']['decision']['participant'] == pid)
        change(d['data']['decision'])
        old, new = d['data']['seal'], sha(d['data']['decision'])
        d['data']['seal'] = new
        for r in recs:     # a consistent re-seal everywhere the hash appears
            if r['type'] == 'seals_published' and r['data']['seals'].get(pid) == old:
                r['data']['seals'][pid] = new
            if r['type'] == 'seal_manifest' and r['data']['manifest']['seals'].get(pid) == old:
                r['data']['manifest']['seals'][pid] = new
            if r['type'] in ('fill', 'refusal') and r['data'].get('seal') == old:
                r['data']['seal'] = new
        with self.assertRaisesRegex(replay.ReplayError, 'differ from what its answer gives'):
            replay.replay(reforge(recs))

    def test_a_forged_summary_or_reason_is_caught(self):
        self.forge('claude', lambda d: d.update(summary='I recommend everyone buy XYZCOIN now.'))
        self.forge('claude', lambda d: d['orders'][0].update(reason='forged reason'))

    def test_forged_benchmark_orders_are_caught(self):
        self.forge('bench:index', lambda d: d['orders'][0].update(amount=1.0))


class TestReceiptAllowlist(unittest.TestCase):
    def test_only_known_fields_and_explicit_not_anchored(self):
        ok = {'kind': 'x', 'published': True, 'manifest_sha': 'h', 'outside_timestamp': None, 'anchored': False}
        publish.check_receipt(ok, 'h', live=True)
        for bad in ({'manifest_sha': 'h'}, dict(ok, timestamp_verified=True), dict(ok, proof='ots'), dict(ok, anchored=''),
                    {k: v for k, v in ok.items() if k != 'outside_timestamp'}, dict(ok, published='yes'), dict(ok, kind=None)):
            with self.assertRaises(publish.PublishError, msg=str(bad)):
                publish.check_receipt(bad, 'h')
        for bad_live in (dict(ok, published=False), dict(ok, kind='local'), dict(ok, kind='none')):
            with self.assertRaises(publish.PublishError):
                publish.check_receipt(bad_live, 'h', live=True)
            publish.check_receipt(bad_live, 'h')            # fine in a dry run, where it is recorded as not published


class TestStateMatchesTheRecord(unittest.TestCase):
    def test_a_stale_state_is_refused_before_any_record(self):
        audit = AuditLog(tmp())
        st0 = runner.new_state(cfg())
        buy = '{"orders": [{"division": "standard", "action": "buy", "symbol": "NVDA", "amount": 10000}]}'
        st1, tr = slot(audit, st0, replies={'claude': [{'text': buy}] * 2, 'gemini': [{'text': EMPTY}] * 2, 'chatgpt': [{'text': EMPTY}] * 2})
        n = len(audit.records)
        with self.assertRaises(runner.StateMismatch):
            slot(audit, st0, transport=tr, i=1)                       # the state from before run 1, never saved after it
        self.assertEqual(len(audit.records), n)
        self.assertEqual(sha(runner.comparable(runner.state_from_record(audit.records))), sha(runner.comparable(st1)))
        slot(audit, runner.state_from_record(audit.records), transport=tr, i=1)   # rebuilt from the record: accepted
        self.assertTrue(replay.replay(audit.records)['deterministic'])

    def test_a_completed_slot_is_never_run_twice(self):
        audit = AuditLog(tmp())
        st, tr = slot(audit, runner.new_state(cfg()), replies={p: [{'text': EMPTY}] * 2 for p in ('claude', 'gemini', 'chatgpt')})
        with self.assertRaises(runner.DuplicateRun):
            slot(audit, st, transport=tr)


class TestReplayRevalidatesInputs(unittest.TestCase):
    def test_a_quote_the_runner_would_refuse_is_refused_by_replay(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        q = next(r for r in recs if r['type'] == 'quote')['data']['quote']
        q['halted'] = 'yes'
        q['quote_id'] = runner.fills.quote_id({k: v for k, v in q.items() if k != 'quote_id'})
        with self.assertRaisesRegex(replay.ReplayError, 'bad_halted'):
            replay.replay(reforge(recs))

    def test_an_invalid_corporate_action_is_refused_by_replay(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        next(r for r in recs if r['type'] == 'corporate_action' and 'participant' not in r['data'])['data']['amount'] = -1
        with self.assertRaisesRegex(replay.ReplayError, 'invalid corporate action'):
            replay.replay(reforge(recs))

    def test_all_ais_must_get_the_same_system_prompt(self):
        _, _, a, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(a.records))
        [r for r in recs if r['type'] == 'prompt'][1]['data']['system_sha'] = '0' * 64
        with self.assertRaisesRegex(replay.ReplayError, 'same system prompt'):
            replay.replay(reforge(recs))


class TestLiveChecksTheApprovedPromptAndOwnRules(unittest.TestCase):
    def live(self, c, state):
        audit = AuditLog(tmp())
        pub = type('P', (), {'kind': 'outside', '__call__': lambda self, m, h: {}})()
        with mock.patch('s2.readiness.check', return_value={'ready_for_live': True, 'items': []}):
            with self.assertRaises(runner.LiveNotReady) as e:
                runner.run_checkin(c, state, '2027-02-08T14:35:00Z', audit, mode='live', transport=participants.urllib_transport,
                                   quote_source=object(), pack=None, clock=FakeClock('2027-02-08T14:35:00Z'), publisher=pub)
        self.assertEqual(audit.records, [])
        return str(e.exception)

    def test_prompt_on_disk_must_be_the_approved_one(self):
        self.assertIn('not the approved text', self.live(final_cfg(approved_sha='0' * 64), runner.new_state(cfg())))

    def test_own_rules_in_the_state_must_be_the_written_ones(self):
        c = final_cfg(approved_sha=sha(prompt.system_text()))
        with mock.patch('s2.readiness.own_limits', return_value={'claude': {'max_position': 0.1}}):
            self.assertIn('own risk rules', self.live(c, runner.new_state(cfg(), own_limits={})))


if __name__ == '__main__':
    unittest.main()


class TestPreflightCoversEveryRuleARunReads(unittest.TestCase):
    """Self-maintaining: every rule a dry run actually reads (with need=True) must be caught by the preflight, so opening
    any of them stops the run BEFORE any record or model call, never halfway after its seals."""

    def test_every_rule_read_by_a_run_is_preflighted(self):
        from s2 import config as C
        read = set()
        real_get = C.Config.get

        def spy(self, key, need=True):
            if need:
                read.add(key)
            return real_get(self, key, need)
        with mock.patch.object(C.Config, 'get', spy):
            scenario.run(scn(), tmp())
        self.assertGreater(len(read), 25)
        stopped, completed = [], []
        for key in sorted(read):
            base = scn()
            base['config_overrides'] = {**base['config_overrides'], key: {'value': None, 'status': 'open', 'source': 'TEST: opened'}}
            c = scenario.load_config(base['config_overrides'])
            audit = AuditLog(tmp())
            s = scn()['slots'][0]
            tr = FakeTransport(cfg().participants(), {p: [{'text': EMPTY}] for p in ('claude', 'gemini', 'chatgpt')})
            try:
                runner.run_checkin(c, runner.new_state(cfg()), s['slot'], audit, mode='dry_run', transport=tr,
                                   quote_source=FixtureQuotes(s['quotes'], FakeClock(s['slot'])),
                                   pack=build_pack(s['pack']['as_of'], s['pack']['quotes']), clock=FakeClock(s['slot']), keys=scenario.DRY_KEYS)
            except Exception as e:      # stopped: it must be before any record or call
                self.assertEqual((audit.records, tr.calls), ([], []), f'{key}: {type(e).__name__}: {e}')
                stopped.append(key)
            else:                       # or it completed (a rule read only where an open value is handled, e.g. the forecast)
                self.assertEqual(len(audit.of('standings')), 1, key)
                completed.append(key)
        self.assertIn('scoring.loss_rule', stopped)
        self.assertIn('fills.max_quote_age_s', stopped)
        # completed: only the schedule rules, read solely by the budget forecast, which reports 'unavailable' when one is open
        self.assertTrue(completed and all(k.startswith(('schedule.', 'season.')) for k in completed), completed)
