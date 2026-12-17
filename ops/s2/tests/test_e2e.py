"""End-to-end dry runs on the golden scenario (offline): golden standings, seal-before-quote ordering, one quote for everyone,
no model fallback, deterministic replay, corrections, missing data, the budget cap, live refusal and the CLI.
Regenerate the golden file only on purpose: S2_UPDATE_GOLDEN=1 python3 -m unittest discover -s ops/s2/tests -t ops"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from s2.tests.helpers import OPS, cfg, scn, tmp
from s2 import observe, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import canon, sha
from s2.config import Config, ConfigNotFinal
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes

GOLDEN = scenario.fixture('golden_basic.json')


def golden_view(standings_list, audit):
    """What the golden file pins: every run's standings, and every fill/refusal/miss in order (no times of the fake clock)."""
    ev = [{k: r['data'].get(k) for k in ('participant', 'reason', 'symbol', 'action', 'qty', 'price', 'cost', 'price_basis', 'quote_id')
           if r['data'].get(k) is not None} | {'type': r['type']}
          for r in audit.records if r['type'] in ('fill', 'refusal', 'miss')]
    return {'standings': standings_list, 'events': ev}


class TestGoldenDryRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state, cls.outs, cls.audit, cls.transport = scenario.run(scn(), tmp())

    def test_matches_golden(self):
        view = json.loads(canon(golden_view(self.outs, self.audit)))
        if os.environ.get('S2_UPDATE_GOLDEN') == '1':
            with open(GOLDEN, 'w') as f:
                json.dump(view, f, indent=1, sort_keys=True)
        with open(GOLDEN) as f:
            gold = json.load(f)
        self.assertEqual(view, gold, 'golden standings or events changed; if the change is intended, regenerate with S2_UPDATE_GOLDEN=1')

    def test_every_seal_comes_before_every_quote(self):
        for run in {r['data']['run_id'] for r in self.audit.records if r['type'] == 'run_start'}:
            seals = [r['seq'] for r in self.audit.of('decision_sealed', run)]
            pub = self.audit.of('seals_published', run)[0]['seq']
            quotes = [r['seq'] for r in self.audit.of('quote', run)]
            calls = [r['seq'] for r in self.audit.of('model_call', run)]
            self.assertTrue(quotes and max(seals) < pub < min(quotes))
            self.assertLess(max(calls), pub)

    def test_everyone_fills_at_the_same_quote(self):
        by = {}
        for r in self.audit.of('fill'):
            by.setdefault((r['data']['run_id'], r['data']['symbol'], r['data']['action']), set()).add(r['data']['quote_id'])
        self.assertTrue(by)
        for k, ids in by.items():
            self.assertEqual(len(ids), 1, k)
        btc = [r['data'] for r in self.audit.of('fill') if r['data']['symbol'] == 'BTC-USD']
        self.assertEqual({d['participant'] for d in btc}, {'claude', 'gemini'})
        self.assertEqual(len({d['price'] for d in btc}), 1)

    def test_no_silent_fallback(self):
        models = {(c['participant'], c['model']) for c in self.transport.calls}
        self.assertEqual(models, {('claude', 'claude-opus-5-5'), ('gemini', 'gemini-test-pinned'), ('chatgpt', 'gpt-5.4')})
        miss = [r['data'] for r in self.audit.of('model_call') if not r['data']['ok']]
        self.assertEqual([(m['participant'], m['reason'], m['model_reported']) for m in miss], [('chatgpt', 'model_mismatch', 'gpt-5.4-mini')])
        sealed = [r['data'] for r in self.audit.of('decision_sealed') if r['data']['decision']['participant'] == 'chatgpt']
        self.assertEqual((sealed[0]['status'], sealed[0]['decision']['orders']), ('model_mismatch', []))

    def test_audit_records_prompts_models_and_provisional_label(self):
        p = self.audit.of('prompt')
        self.assertEqual(len(p), 6)
        self.assertEqual(len({r['data']['system_sha'] for r in p}), 1)
        self.assertEqual(len({r['data']['template_sha'] for r in p if r['data']['run_id'] == p[0]['data']['run_id']}), 1)
        start = self.audit.of('run_start')[0]['data']
        self.assertTrue(start['provisional_output'])
        self.assertIn('scoring.loss_rule', start['label']['not_final'])
        ok = [r['data'] for r in self.audit.of('model_call') if r['data']['ok']]
        self.assertTrue(all(c['model_reported'] == c['model_requested'] for c in ok))

    def test_replay_is_exact(self):
        rp = replay.replay(self.audit.records)
        self.assertEqual((rp['runs'], rp['matches'], rp['mismatches']), (2, 2, []))
        self.assertEqual(sha(rp['final_standings']), sha(self.outs[-1]))

    def test_uptime_and_budget(self):
        up = observe.uptime(self.audit.records)['participants']
        self.assertEqual(up['claude']['success_rate'], 1.0)
        self.assertEqual(up['chatgpt']['misses'], {'model_mismatch': 1})
        self.assertEqual(up['gemini']['misses'], {'unparseable': 1})
        b = observe.budget_status(cfg(), self.audit.records)
        self.assertAlmostEqual(b['by_participant']['claude'], (18500 * 4 + 5500 * 20) / 1e6)
        # unknown is never counted as zero; ChatGPT's mismatched reply was billed too, so both its calls count (Dec 17 review)
        self.assertEqual(b['unknown_cost_calls'], {'gemini': 2, 'chatgpt': 2})


class TestReplayDetectsChanges(unittest.TestCase):
    def setUp(self):
        _, _, self.audit, _ = scenario.run(scn(), tmp())

    def rechain(self, recs):
        prev = '0' * 64
        for r in recs:
            r['prev'] = prev
            r['hash'] = sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
            prev = r['hash']
        return recs

    def test_a_changed_quote_changes_the_replay(self):
        recs = json.loads(json.dumps(self.audit.records))
        q = next(r for r in recs if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'BTC-USD')
        q['data']['quote']['last'] = 50000.0
        with self.assertRaises(replay.ReplayError):          # the quote no longer matches its own hash and mid
            replay.replay(self.rechain(json.loads(json.dumps(recs))))
        # a forger who also recomputes mid and quote_id is still caught: the standings no longer match
        qq = q['data']['quote']
        qq['mid'] = runner.with_mid({k: v for k, v in qq.items() if k not in ('mid', 'quote_id')})['mid']
        qq['quote_id'] = runner.fills.quote_id({k: v for k, v in qq.items() if k != 'quote_id'})
        rp = replay.replay(self.rechain(recs))
        self.assertFalse(rp['deterministic'])
        first = rp['mismatches'][0]                 # run 1: the BTC fill lines differ (price), its standings do not
        self.assertEqual({(e['participant'], e['symbol']) for e in first['event_changes']}, {('claude', 'BTC-USD'), ('gemini', 'BTC-USD')})
        self.assertTrue(any(m['changes'] for m in rp['mismatches']))   # run 2: the standings differ too

    def test_a_changed_order_breaks_the_seal(self):
        recs = json.loads(json.dumps(self.audit.records))
        d = next(r for r in recs if r['type'] == 'decision_sealed' and r['data']['decision']['participant'] == 'claude')
        d['data']['decision']['orders'][0]['amount'] = 9999
        from s2.decision import SealError
        with self.assertRaises(SealError):
            replay.replay(self.rechain(recs))

    def test_corrections_need_signoff_and_report_affected_scores(self):
        q = next(r for r in self.audit.records if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'BTC-USD')['data']['quote']
        tgt = {'type': 'quote', 'quote_id': q['quote_id']}
        self.audit.append('correction', '2027-02-09T00:00:00Z', replay.correction('C-1', tgt, {'last': 90000.0}, 'bad tick'))
        rp = replay.replay(self.audit.records)
        self.assertEqual((len(rp['pending_corrections']), rp['corrections_applied'], rp['affected']), (1, [], []))
        self.audit.append('correction', '2027-02-09T00:01:00Z',
                          replay.correction('C-2', tgt, {'last': 90000.0}, 'bad tick', reviewer='TEST REVIEWER', signed_off=True))
        rp = replay.replay(self.audit.records)
        self.assertEqual(rp['corrections_applied'], ['C-2'])
        self.assertTrue(rp['affected'])
        changed = {(c['participant'], c['field']) for a in rp['affected'] for c in a['changes']}
        self.assertIn(('claude', 'equity'), changed)
        with self.assertRaises(replay.ReplayError):
            replay.correction('C-3', {'type': 'decision'}, {}, 'no')


class TestFailureCases(unittest.TestCase):
    def one_slot(self, replies, quotes=None, audit=None, c=None, state=None, mode='dry_run', keys=scenario.DRY_KEYS, pack_age=60):
        c = c or cfg()
        s = scn()['slots'][0]
        slot = s['slot']
        clock = FakeClock(slot)
        p = s['pack']
        pack = build_pack(p['as_of'], p['quotes'], p['news'])
        tr = FakeTransport(c.participants(), replies)
        audit = audit or AuditLog(tmp())
        st = state or runner.new_state(c)
        new, stand = runner.run_checkin(c, st, slot, audit, mode=mode, transport=tr, quote_source=FixtureQuotes(quotes if quotes is not None else s['quotes'], clock),
                                        pack=pack, clock=clock, keys=keys)
        return new, stand, audit, tr

    def test_missing_quote_is_a_data_miss_not_counted(self):
        order = json.dumps({'orders': [{'division': 'standard', 'action': 'buy', 'symbol': 'NVDA', 'amount': 1000}]})
        quotes = {k: v for k, v in scn()['slots'][0]['quotes'].items() if k != 'NVDA'}
        new, _, audit, _ = self.one_slot({'claude': [{'text': order}], 'gemini': [{'text': '{"orders": []}'}], 'chatgpt': [{'text': '{"orders": []}'}]}, quotes)
        ref = [r['data'] for r in audit.of('refusal') if r['data']['participant'] == 'claude']
        self.assertEqual((ref[0]['reason'], ref[0]['counted']), ('no_quote', False))
        self.assertEqual(new['books']['claude']['standard']['refused_attempts'], 0)
        self.assertIn('NVDA', observe.uptime(audit.records)['data_misses_by_symbol'])

    def test_all_models_down_still_seals_and_scores(self):
        down = {pid: [{'error': 503}, {'error': 503}] for pid in ('claude', 'gemini', 'chatgpt')}
        new, stand, audit, tr = self.one_slot(down)
        self.assertEqual(len(tr.calls), 6)                     # one retry each, same model
        self.assertEqual({r['data']['status'] for r in audit.of('decision_sealed') if r['data']['status'] != 'benchmark'}, {'http_error'})
        self.assertEqual(stand['divisions']['strict'][0]['equity'], 100000.0)
        self.assertTrue(replay.replay(audit.records)['deterministic'])

    def test_stale_marks_are_flagged(self):
        order = json.dumps({'orders': [{'division': 'standard', 'action': 'buy', 'symbol': 'NVDA', 'amount': 1000}]})
        hold = {'claude': [{'text': order}, {'text': '{"orders": []}'}], 'gemini': [{'text': '{"orders": []}'}] * 2, 'chatgpt': [{'text': '{"orders": []}'}] * 2}
        new, _, audit, _ = self.one_slot(hold)
        s2 = scn()['slots'][1]
        quotes = {k: v for k, v in s2['quotes'].items() if k != 'NVDA'}
        c = cfg()
        clock = FakeClock(s2['slot'])
        tr = FakeTransport(c.participants(), {k: v[1:] for k, v in hold.items()})
        new2, _ = runner.run_checkin(c, new, s2['slot'], audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes(quotes, clock),
                                     pack=build_pack(s2['pack']['as_of'], s2['pack']['quotes']), clock=clock, keys=scenario.DRY_KEYS)
        self.assertEqual(new2['books']['claude']['standard']['equity_history'][-1].get('stale_marks'), ['NVDA'])

    def test_stale_pack_is_refused_before_any_call(self):
        c = cfg()
        s = scn()['slots'][0]
        tr = FakeTransport(c.participants(), {})
        from s2.datapack import PackError
        with self.assertRaises(PackError):
            runner.run_checkin(c, runner.new_state(c), s['slot'], AuditLog(tmp()), mode='dry_run', transport=tr,
                               quote_source=FixtureQuotes({}), pack=build_pack('2027-02-08T14:00:00Z'), clock=FakeClock(s['slot']), keys=scenario.DRY_KEYS)
        self.assertEqual(tr.calls, [])

    def test_live_mode_refuses_unfinal_rules_before_any_call(self):
        for c in (Config.load(), cfg()):
            tr = FakeTransport(cfg().participants(), {})
            with self.assertRaises(ConfigNotFinal):
                runner.run_checkin(c, None, '2027-02-08T14:35:00Z', AuditLog(tmp()), mode='live', transport=tr, quote_source=None,
                                   pack=None, clock=FakeClock('2027-02-08T14:35:00Z'))
            self.assertEqual(tr.calls, [])

    def test_budget_cap_skips_every_ai_equally(self):
        audit = AuditLog(tmp())
        audit.append('model_call', '2027-02-07T00:00:00Z', {'run_id': 'old', 'participant': 'chatgpt', 'ok': True, 'cost_usd': 600.0})
        _, _, audit, tr = self.one_slot({}, audit=audit)
        self.assertEqual(tr.calls, [])
        st = {r['data']['decision']['participant']: r['data']['status'] for r in audit.of('decision_sealed')}
        self.assertEqual({st[p] for p in ('claude', 'gemini', 'chatgpt')}, {'skipped_budget'})

    def test_projection_over_cap_cuts_slots_for_all(self):
        c = cfg()
        recs = [{'type': 'run_start', 'data': {}}, {'type': 'run_end', 'data': {}}] * 10 + \
            [{'type': 'model_call', 'data': {'participant': 'claude', 'ok': True, 'cost_usd': 5.0}}] * 10
        b = observe.budget_status(c, recs, '2027-02-08T14:35:00Z')
        self.assertLess(b['keep_ratio'], 1)
        self.assertGreater(b['projected_usd'], 600)
        acts = []
        for n in range(1, 30):
            acts.append(observe.budget_status(c, [{'type': 'run_start', 'data': {}}, {'type': 'run_end', 'data': {}}] * n + recs[20:],
                                              '2027-02-08T14:35:00Z')['action'])
        self.assertIn('cut_this_slot', acts)


class TestCLI(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), *args], capture_output=True, text=True, timeout=120)

    def test_dry_run_then_replay_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'run')
            r = self.run_cli('dry-run', '--out', out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('provisional', r.stdout)
            with open(os.path.join(out, 'standings.json')) as f:
                self.assertIn('PROVISIONAL', json.load(f)['label'])
            r = self.run_cli('replay', '--audit', os.path.join(out, 'audit.jsonl'))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = self.run_cli('report', '--audit', os.path.join(out, 'audit.jsonl'), '--scenario', scenario.fixture('scenario_basic.json'))
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_cli('dry-run', '--out', out)
            self.assertNotEqual(r.returncode, 0)             # append-only: never overwrites an audit record

    def test_readiness_and_live_fail_closed(self):
        r = self.run_cli('readiness')
        self.assertEqual(r.returncode, 1)
        self.assertIn('READY FOR LIVE: NO', r.stdout)
        r = self.run_cli('live')
        self.assertEqual(r.returncode, 2)
        self.assertIn('LIVE REFUSED', r.stdout)


if __name__ == '__main__':
    unittest.main()
