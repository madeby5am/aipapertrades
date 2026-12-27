"""Dec 20: launch requirements added to the readiness gate (fail closed), and the first of them built: trading halts and
borrow failures (T7). Offline. Regenerate the halts golden file only on purpose: S2_UPDATE_GOLDEN=1."""
import json
import os
import tempfile
import unittest
from unittest import mock

from s2.tests.helpers import cfg, tmp  # noqa: F401  (sets sys.path)
from s2 import book as B
from s2 import fills, observe, prompt, readiness, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import canon, sha
from s2.config import Config
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes
from s2.tests.test_e2e import golden_view

HALTS = scenario.fixture('scenario_halts_borrow.json')
HALTS_GOLDEN = scenario.fixture('golden_halts_borrow.json')
UNBUILT = ['option_expiry', 'limit_stop_orders', 'market_impact', 'run_time_limit', 'watchdog', 'event_checkins']


def final_cfg(approved_sha=None):
    raw = json.loads(json.dumps(cfg().raw))
    for e in raw['entries'].values():
        e['status'] = 'decided'
        if e['value'] is None:
            e['value'] = e.get('options', ['x'])[0]
    if approved_sha:
        raw['entries']['prompts.approved_system_sha']['value'] = approved_sha
    raw['frozen'], raw['frozen_at'] = True, '2027-01-18T12:00:00Z'   # TEST values
    return Config(raw)


def items(rep):
    return {i['id']: i for i in rep['items']}


class TestNewRequirementsFailClosed(unittest.TestCase):
    def test_each_unbuilt_requirement_blocks_and_names_its_choices(self):
        rep = readiness.check(Config.load(), run_dry=False)
        it = items(rep)
        for rid in UNBUILT:
            self.assertTrue(it[rid]['blocking'], rid)
            self.assertFalse(it[rid]['ok'], rid)
            self.assertIn('not built. Source:', it[rid]['detail'])
            self.assertIn('Decide first:', it[rid]['detail'])
        self.assertFalse(it['prompt_approved']['ok'])
        self.assertFalse(rep['ready_for_live'])

    def test_with_every_older_gate_open_the_new_ones_still_close_live(self):
        text = prompt.system_text()
        c = final_cfg()
        with tempfile.TemporaryDirectory() as d:
            own = os.path.join(d, 'own_limits.json')
            with open(own, 'w') as f:   # TEST rules: one valid entry per AI
                f.write('{"claude": {"max_position": 0.3}, "gemini": {}, "chatgpt": {"deny_symbols": ["TQQQ"]}}')
            with mock.patch.multiple(readiness, LIVE_FEEDS_BUILT=True, SCHEDULER_BUILT=True, ANCHORING_BUILT=True, PUBLISHER_BUILT=True,
                                         OWN_LIMITS=own):
                rep = readiness.check(c, run_dry=False)
                failing = sorted(i['id'] for i in rep['items'] if i['blocking'] and not i['ok'])
                # also failing on TEST values: prices for GPT-5.4 and Gemini are unknown, so the budget cannot be checked
                self.assertEqual(failing, sorted(UNBUILT + ['budget_estimate_within_cap', 'model_prices_known', 'prompt_approved']),
                                 rep['items'])
                audit, tr = AuditLog(tmp()), FakeTransport(c.participants(), {})
                with self.assertRaises(runner.LiveNotReady) as e:
                    runner.run_checkin(c, runner.new_state(c), '2027-02-08T14:35:00Z', audit, mode='live', transport=tr,
                                       quote_source=FixtureQuotes({}), pack=None, clock=FakeClock('2027-02-08T14:35:00Z'))
                for rid in UNBUILT + ['prompt_approved']:
                    self.assertIn(rid, str(e.exception))
                self.assertEqual((tr.calls, audit.records), ([], []))
        self.assertIn('DRAFT', text)

    def test_a_crashing_self_test_is_a_failure_not_a_pass(self):
        broken = [dict(r, check=(lambda c: 1 / 0)) for r in readiness.REQUIREMENTS]
        with mock.patch.object(readiness, 'REQUIREMENTS', broken):
            it = items(readiness.check(Config.load(), run_dry=False))
        for r in broken:
            self.assertFalse(it[r['id']]['ok'])
            self.assertIn('self-test error: ZeroDivisionError', it[r['id']]['detail'])


class TestPromptApproval(unittest.TestCase):
    def test_draft_text_is_never_approved_even_with_its_own_hash(self):
        text = prompt.system_text()
        it = items(readiness.check(final_cfg(approved_sha=sha(text)), run_dry=False))
        self.assertFalse(it['prompt_approved']['ok'])            # matches, but the text still says DRAFT

    def test_only_the_exact_approved_text_passes(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'system.txt')
            with open(p, 'w') as f:
                f.write('An approved prompt text (TEST).\n')
            with mock.patch.object(prompt, 'SYSTEM_FILE', p):
                good = sha('An approved prompt text (TEST).\n')
                self.assertTrue(items(readiness.check(final_cfg(approved_sha=good), run_dry=False))['prompt_approved']['ok'])
                self.assertFalse(items(readiness.check(final_cfg(approved_sha='0' * 64), run_dry=False))['prompt_approved']['ok'])
                with open(p, 'a') as f:
                    f.write(' ')                                # one changed byte: no longer the approved text
                self.assertFalse(items(readiness.check(final_cfg(approved_sha=good), run_dry=False))['prompt_approved']['ok'])

    def test_the_approval_rule_ships_open(self):
        real = Config.load()
        self.assertEqual((real.status('prompts.approved_system_sha'), real.get('prompts.approved_system_sha', need=False)), ('open', None))


class TestHaltsAndBorrowEngine(unittest.TestCase):
    def setUp(self):
        self.R = runner.fill_rules(cfg())
        self.q = {'symbol': 'QQQ', 'asset_class': 'etf', 'last': 500.0, 'bid': 499.9, 'ask': 500.1, 'source': 't', 'adv_usd': 2e10,
                  'quote_time': '2027-02-08T14:35:40Z', 'fetched_at': '2027-02-08T14:35:42Z'}

    def ex(self, order, bk=None, **flags):
        o = {'division': 'unrestricted', 'trigger': 't', 'reason': 'r', 'symbol': 'QQQ', **order}
        return fills.execute(bk or B.new_book(100000), o, dict(self.q, **flags), '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z', self.R)

    def test_halted_market_fills_nothing_and_counts_nothing(self):
        held = B.new_book(100000)
        held['positions']['QQQ'] = {'qty': 10.0, 'avg': 500.0, 'mark': 500.0, 'asset_class': 'etf'}
        for order, bk in (({'action': 'buy', 'amount': 1000}, None), ({'action': 'short', 'amount': 1000}, None),
                          ({'action': 'sell', 'fraction': 1}, held)):
            b, r = self.ex(order, bk, halted=True, borrow_available=True)
            self.assertEqual((r['reason'], r['counted'], b['refused_attempts']), ('halted', False, 0), order)

    def test_shorts_need_reported_borrow(self):
        self.assertEqual(self.ex({'action': 'short', 'amount': 1000}, borrow_available=False)[1]['reason'], 'borrow_unavailable')
        self.assertEqual(self.ex({'action': 'short', 'amount': 1000})[1]['reason'], 'borrow_unknown')
        self.assertEqual(self.ex({'action': 'short', 'amount': 1000}, borrow_available=True)[1]['status'], 'filled')
        self.assertEqual(self.ex({'action': 'buy', 'amount': 1000}, borrow_available=False)[1]['status'], 'filled')   # only shorts

    def test_a_rule_breach_is_still_counted_first(self):
        b, r = fills.execute(B.new_book(100000), {'division': 'strict', 'action': 'short', 'symbol': 'QQQ', 'amount': 1000},
                             dict(self.q, halted=True), '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z', self.R)
        self.assertEqual((r['reason'], r['counted']), ('division_no_short', True))

    def test_flags_must_be_booleans(self):
        self.assertEqual(fills.quote_problem(dict(self.q, halted='no'), 'QQQ'), 'bad_halted')
        self.assertEqual(fills.quote_problem(dict(self.q, borrow_available=1), 'QQQ'), 'bad_borrow_available')

    def test_readiness_self_test_now_passes(self):
        self.assertTrue(items(readiness.check(Config.load(), run_dry=False))['halts_and_borrow_failures']['ok'])


class TestHaltsGoldenScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state, cls.outs, cls.audit, _ = scenario.run(scenario.load(HALTS), tmp())

    def test_matches_golden(self):
        view = json.loads(canon(golden_view(self.outs, self.audit)))
        if os.environ.get('S2_UPDATE_GOLDEN') == '1':
            with open(HALTS_GOLDEN, 'w') as f:
                json.dump(view, f, indent=1, sort_keys=True)
        with open(HALTS_GOLDEN) as f:
            self.assertEqual(view, json.load(f))

    def test_expected_outcomes(self):
        ev = [(r['data']['participant'], r['data'].get('symbol') or r['data']['order']['symbol'], r['type'], r['data'].get('reason'))
              for r in self.audit.records if r['type'] in ('fill', 'refusal') and not r['data']['participant'].startswith('bench')]
        self.assertEqual(ev, [('chatgpt', 'MSFT', 'refusal', 'halted'), ('claude', 'SPY', 'fill', 'r'), ('claude', 'QQQ', 'fill', 'r'),
                              ('gemini', 'NVDA', 'refusal', 'borrow_unavailable'), ('gemini', 'AAPL', 'refusal', 'borrow_unknown'),
                              ('chatgpt', 'MSFT', 'fill', 'r'), ('claude', 'SPY', 'refusal', 'halted'), ('claude', 'QQQ', 'fill', 'r')])
        b = self.state['books']['claude']['standard']
        self.assertEqual(b['equity_history'][-1].get('halted'), ['SPY'])
        self.assertIn('SPY', b['positions'])                 # still held: the sale could not fill during the halt
        self.assertEqual({p: sum(x['refused_attempts'] for x in bk.values()) for p, bk in self.state['books'].items() if not p.startswith('bench')},
                         {'claude': 0, 'gemini': 0, 'chatgpt': 0})
        self.assertEqual(observe.uptime(self.audit.records)['counted_refused_attempts'], {})

    def test_replay_is_exact(self):
        rp = replay.replay(self.audit.records)
        self.assertEqual((rp['runs'], rp['matches'], rp['deterministic']), (2, 2, True))


if __name__ == '__main__':
    unittest.main()
