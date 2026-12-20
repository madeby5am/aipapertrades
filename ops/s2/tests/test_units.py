"""Unit tests: config, schedule, participants (pinned models, no fallback), prompts, data pack, decisions and seals,
fills, books, scoring, audit chain. Offline. Run: python3 -m unittest discover -s ops/s2/tests -t ops"""
import json
import unittest
from datetime import datetime, timezone

from s2.tests.helpers import cfg, tmp  # noqa: F401  (sets sys.path)
from s2 import book as B
from s2 import datapack, decision, fills, participants, prompt, schedule, scoring
from s2.audit import AuditError, AuditLog, verify
from s2.config import Config, ConfigError, ConfigNotFinal, Undecided
from s2.fakes import FakeTransport

Z = timezone.utc
T = datetime(2027, 2, 8, 14, 35, tzinfo=Z)


def q(sym='SPY', cls='etf', last=600.0, bid=599.94, ask=600.06, qt='2027-02-08T14:35:40Z', fe='2027-02-08T14:35:42Z', **kw):
    d = {'symbol': sym, 'asset_class': cls, 'last': last, 'bid': bid, 'ask': ask, 'quote_time': qt, 'fetched_at': fe, 'source': 't', 'adv_usd': 3e10}
    d.update(kw)
    return d


SEALED = '2027-02-08T14:35:03Z'
FILL_AT = '2027-02-08T14:35:42Z'


class TestConfig(unittest.TestCase):
    def test_real_config_is_not_final_and_live_refuses(self):
        c = Config.load()
        self.assertFalse(c.is_final())
        with self.assertRaises(ConfigNotFinal):
            c.assert_final()
        self.assertIn('participants', c.unresolved())

    def test_open_value_raises_instead_of_defaulting(self):
        c = Config.load()
        with self.assertRaises(Undecided):
            c.get('scoring.loss_rule')
        self.assertIsNone(c.get('scoring.loss_rule', need=False))

    def test_bad_entries_are_rejected(self):
        raw = json.loads(json.dumps(Config.load().raw))
        raw['entries']['fills.max_quote_age_s']['status'] = 'final-ish'
        with self.assertRaises(ConfigError):
            Config(raw)
        raw = json.loads(json.dumps(Config.load().raw))
        raw['entries']['scoring.floors']['value'] = None
        with self.assertRaises(ConfigError):
            Config(raw)
        raw = json.loads(json.dumps(Config.load().raw))
        raw['entries']['scoring.loss_rule']['value'] = 'whatever'
        with self.assertRaises(ConfigError):
            Config(raw)

    def test_all_decided_and_frozen_is_final(self):
        raw = json.loads(json.dumps(cfg().raw))
        for e in raw['entries'].values():
            e['status'] = 'decided'
            if e['value'] is None:
                e['value'] = e.get('options', ['x'])[0]
        raw['frozen'] = True
        raw['frozen_at'] = '2027-01-18T12:00:00Z'   # TEST value
        Config(raw).assert_final()

    def test_documented_decisions_are_in_the_config(self):
        c = Config.load()
        self.assertEqual(c.get('season.race'), ['2027-02-08', '2027-04-02'])
        self.assertEqual(c.get('budget.cap_usd'), 600)
        self.assertEqual([p['id'] for p in c.get('participants')], ['claude', 'gemini', 'chatgpt'])
        self.assertEqual(c.get('scoring.floors'), {'strict': 0.05, 'standard': 0.10, 'unrestricted': 0.20})
        self.assertEqual(c.get('fills.max_quote_age_s'), 60)
        self.assertEqual(c.get('liquidity.max_adv_fraction'), 0.01)


class TestSchedule(unittest.TestCase):
    def test_weekday_slots_in_utc(self):
        s = schedule.slots_for(cfg(), '2027-02-08')
        self.assertEqual(len(s), 14)
        self.assertIn(datetime(2027, 2, 8, 14, 35, tzinfo=Z), s)     # 9:35 a.m. EST
        self.assertEqual(len(schedule.slots_for(cfg(), '2027-02-13')), 8)

    def test_daylight_saving_shift(self):
        s = schedule.slots_for(cfg(), '2027-03-15')                    # after the Mar 14 change: 9:35 EDT = 13:35 UTC
        self.assertIn(datetime(2027, 3, 15, 13, 35, tzinfo=Z), s)

    def test_holiday_rule_must_be_decided(self):
        with self.assertRaises(Undecided):
            schedule.slots_for(Config.load(), '2027-02-15')
        self.assertEqual(len(schedule.slots_for(cfg(), '2027-02-15')), 8)   # the test fixture's provisional choice
        self.assertFalse(schedule.slot_count(Config.load())['complete'])


class TestParticipants(unittest.TestCase):
    KEYS = {'ANTHROPIC_API_KEY': 'k', 'GEMINI_API_KEY': 'k', 'OPENAI_API_KEY': 'k'}

    def setUp(self):
        self.c = cfg()
        self.ps = {p['id']: p for p in self.c.participants()}
        self.cc = participants.call_cfg(self.c)

    def ask(self, pid, script):
        tr = FakeTransport(list(self.ps.values()), {pid: script})
        try:
            return participants.ask(self.ps[pid], 'sys', 'user', tr, self.cc, keys=self.KEYS, sleep=lambda s: None), tr
        except participants.ModelMiss as m:
            return m, tr

    def test_reply_from_another_model_is_a_miss_with_no_fallback(self):
        m, tr = self.ask('chatgpt', [{'text': '{}', 'model': 'gpt-5.4-mini'}, {'text': '{}'}])
        self.assertIsInstance(m, participants.ModelMiss)
        self.assertEqual(m.reason, 'model_mismatch')
        self.assertEqual([c['model'] for c in tr.calls], ['gpt-5.4'])

    def test_retry_uses_the_same_pinned_model_only(self):
        r, tr = self.ask('claude', [{'error': 503}, {'text': 'ok'}])
        self.assertEqual(r['text'], 'ok')
        self.assertEqual(r['attempts'], 2)
        self.assertEqual({c['model'] for c in tr.calls}, {'claude-opus-5-5'})

    def test_non_retryable_and_exhausted_errors_are_misses(self):
        m, tr = self.ask('claude', [{'error': 401}])
        self.assertEqual((m.reason, len(tr.calls)), ('http_error', 1))
        m, tr = self.ask('gemini', [{'error': 'timeout'}, {'error': 'timeout'}, {'text': 'late'}])
        self.assertEqual((m.reason, len(tr.calls)), ('timeout', 2))

    def test_unpinned_and_keyless_never_call(self):
        p = dict(self.ps['gemini'], model_id=None)
        tr = FakeTransport(list(self.ps.values()), {})
        with self.assertRaises(participants.ModelMiss) as e:
            participants.ask(p, 's', 'u', tr, self.cc, keys=self.KEYS)
        self.assertEqual(e.exception.reason, 'unpinned')
        with self.assertRaises(participants.ModelMiss) as e:
            participants.ask(self.ps['claude'], 's', 'u', tr, self.cc, keys={})
        self.assertEqual(e.exception.reason, 'no_key')
        self.assertEqual(tr.calls, [])

    def test_requests_are_equivalent_across_providers(self):
        bodies = {}
        for pid in self.ps:
            r, tr = self.ask(pid, [{'text': 'ok'}])
            bodies[pid] = tr.calls[0]
        self.assertNotIn('fallbacks', bodies['claude']['body'])
        self.assertEqual(bodies['claude']['body']['max_tokens'], self.cc['max_output_tokens'])
        self.assertEqual(bodies['chatgpt']['body']['max_output_tokens'], self.cc['max_output_tokens'])
        self.assertEqual(bodies['gemini']['body']['generationConfig']['maxOutputTokens'], self.cc['max_output_tokens'])
        self.assertIn('/models/gemini-test-pinned:generateContent', bodies['gemini']['url'])
        self.assertNotIn('tools', bodies['claude']['body'])       # shared pack only: no provider web search for anyone
        self.assertNotIn('tools', bodies['chatgpt']['body'])
        self.assertNotIn('tools', bodies['gemini']['body'])


class TestRefusalReaders(unittest.TestCase):
    def test_each_provider_refusal_raises(self):
        with self.assertRaises(participants.ModelMiss):
            participants._anthropic_read({'model': 'm', 'stop_reason': 'refusal', 'content': []})
        with self.assertRaises(participants.ModelMiss):
            participants._anthropic_read({'model': 'm', 'stop_reason': 'max_tokens', 'content': []})
        with self.assertRaises(participants.ModelMiss):
            participants._gemini_read({'modelVersion': 'm', 'candidates': [], 'promptFeedback': {'blockReason': 'SAFETY'}})
        with self.assertRaises(participants.ModelMiss):
            participants._openai_read({'model': 'm', 'output': [{'content': [{'type': 'refusal', 'refusal': 'no'}]}]})


class TestPromptAndPack(unittest.TestCase):
    def pack(self):
        return datapack.build_pack('2027-02-08T14:34:00Z', [{'symbol': 'SPY', 'last': 600, 'quote_time': '2027-02-08T14:33:30Z', 'source': 'f'}],
                                   [{'at': '2027-02-08T14:20:00Z', 'title': 'h', 'source': 'n'}])

    def test_only_name_and_own_books_differ(self):
        c, pk = cfg(), self.pack()
        outs = {}
        for name, bks in (('Claude', {'strict': {'cash': 1}}), ('Gemini', {'strict': {'cash': 2}})):
            outs[name] = prompt.render(c, pk, '2027-02-08T14:35:00Z', name, bks)
        (s1, u1, m1), (s2, u2, m2) = outs['Claude'], outs['Gemini']
        self.assertEqual(s1, s2)
        self.assertEqual(m1['template_sha'], m2['template_sha'])
        self.assertNotIn('Gemini', u1)
        self.assertNotIn('Claude', u2)
        self.assertNotEqual(m1['user_sha'], m2['user_sha'])

    def test_pack_refuses_look_ahead_and_stale_packs(self):
        with self.assertRaises(datapack.PackError):
            datapack.build_pack('2027-02-08T14:34:00Z', [{'symbol': 'SPY', 'last': 1, 'quote_time': '2027-02-08T14:34:01Z', 'source': 'f'}])
        with self.assertRaises(datapack.PackError):
            datapack.build_pack('2027-02-08T14:34:00Z', [{'symbol': 'SPY', 'last': 1, 'quote_time': '2027-02-08T14:30:00Z', 'source': ''}])
        pk = self.pack()
        with self.assertRaises(datapack.PackError):
            datapack.validate(pk, '2027-02-08T15:00:00Z', 300)
        with self.assertRaises(datapack.PackError):
            datapack.validate(pk, '2027-02-08T14:00:00Z', 300)
        self.assertEqual(datapack.pack_sha(pk), datapack.pack_sha(self.pack()))

    def test_naive_times_are_refused(self):
        with self.assertRaises(ValueError):
            datapack.build_pack('2027-02-08T14:34:00', [])


class TestDecisions(unittest.TestCase):
    def test_parse_fenced_json_and_reject_bad_orders(self):
        txt = 'x\n```json\n{"orders": [{"division": "strict", "action": "buy", "symbol": "spy", "amount": 100, "trigger": "t", "reason": "r"},' \
              '{"division": "strict", "action": "sell", "symbol": "SPY", "fraction": 2},' \
              '{"division": "nope", "action": "buy", "symbol": "SPY", "amount": 1}], "summary": "s"}\n```'
        orders, rej, summ = decision.parse(txt, cfg())
        self.assertEqual(orders[0]['symbol'], 'SPY')
        self.assertEqual([r['why'] for r in rej], ['sell/cover needs a fraction in (0, 1]', 'unknown division'])
        self.assertIsNone(decision.parse('no json here', cfg()))
        self.assertIsNone(decision.parse('{"summary": "no orders key"}', cfg()))

    def test_too_many_orders(self):
        o = [{'division': 'strict', 'action': 'buy', 'symbol': 'SPY', 'amount': 1}] * 12
        orders, rej, _ = decision.parse(json.dumps({'orders': o}), cfg())
        self.assertEqual((len(orders), len(rej)), (10, 2))

    def test_seal_detects_any_change(self):
        d, h = decision.seal('r', 'claude', 'm', {'prompt_sha': 'p'}, 'k', 'reply', [{'symbol': 'SPY', 'amount': 1}], 's', T)
        decision.verify(d, h)
        d2 = json.loads(json.dumps(d))
        d2['orders'][0]['amount'] = 2
        with self.assertRaises(decision.SealError):
            decision.verify(d2, h)
        d3 = dict(d, sealed_at='2027-02-08T14:30:00Z')
        with self.assertRaises(decision.SealError):
            decision.verify(d3, h)


class TestFills(unittest.TestCase):
    def setUp(self):
        from s2 import runner
        self.R = runner.fill_rules(cfg())
        self.b = B.new_book(100000)

    def ex(self, order, quote, book=None, own=None, sealed=SEALED, fill_at=FILL_AT):
        o = {'division': 'standard', 'trigger': 't', 'reason': 'r', **order}
        return fills.execute(book or self.b, o, quote, sealed, fill_at, self.R, own)

    def test_buy_at_ask_sell_at_bid(self):
        b, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 6000.6}, q())
        self.assertEqual((r['status'], r['price'], r['qty'], r['price_basis']), ('filled', 600.06, 10.0, 'bid_ask'))
        self.assertAlmostEqual(r['spread_cost'], 0.6)
        b, r2 = self.ex({'action': 'sell', 'symbol': 'SPY', 'fraction': 1.0}, q(qt='2027-02-08T14:36:00Z', fe='2027-02-08T14:36:01Z'), b,
                        fill_at='2027-02-08T14:36:01Z')
        self.assertEqual(r2['price'], 599.94)
        self.assertEqual(b['positions'], {})
        self.assertAlmostEqual(b['cash'], 100000 - 1.2, places=2)

    def test_house_estimate_when_no_bid_ask(self):
        _, r = self.ex({'action': 'buy', 'symbol': 'BTC-USD', 'amount': 10000}, q('BTC-USD', 'crypto', 95000, None, None))
        self.assertEqual((r['price_basis'], r['price']), ('house_estimate', 95095.0))   # R1: 0.10% for major crypto
        _, r = self.ex({'action': 'buy', 'symbol': 'XYZ-USD', 'amount': 10000}, q('XYZ-USD', 'crypto', 10.0, None, None))
        self.assertAlmostEqual(r['price'], 10.02)

    def test_quote_must_come_after_the_seal_and_be_fresh(self):
        _, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 1000}, q(qt='2027-02-08T14:35:05Z'))
        self.assertEqual(r['reason'], 'quote_not_after_decision')
        _, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 1000}, q(), fill_at='2027-02-08T14:37:00Z')
        self.assertEqual(r['reason'], 'stale_quote')
        b, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 1000}, None)
        self.assertEqual((r['reason'], r['counted'], b['refused_attempts']), ('no_quote', False, 0))

    def test_division_limits_refuse_and_count(self):
        o = {'action': 'buy', 'symbol': 'SPY', 'amount': 15000}
        b, r = fills.execute(self.b, {**o, 'division': 'strict'}, q(), SEALED, FILL_AT, self.R)
        self.assertEqual((r['reason'], b['refused_attempts']), ('division_max_position', 1))
        b, r = fills.execute(self.b, {'division': 'strict', 'action': 'buy', 'symbol': 'BTC-USD', 'amount': 100}, q('BTC-USD', 'crypto', 9e4, None, None), SEALED, FILL_AT, self.R)
        self.assertEqual(r['reason'], 'division_asset_class')
        b, r = fills.execute(self.b, {'division': 'strict', 'action': 'short', 'symbol': 'SPY', 'amount': 100}, q(), SEALED, FILL_AT, self.R)
        self.assertEqual(r['reason'], 'division_no_short')
        b, r = self.ex({'action': 'buy', 'symbol': 'TQQQ', 'amount': 100}, q('TQQQ', leveraged=True))
        self.assertEqual(r['reason'], 'division_leveraged_etf')

    def test_leverage_limit(self):
        b = self.b
        for s in ('A', 'B', 'C', 'D', 'E', 'F', 'G'):
            b, r = self.ex({'action': 'buy', 'symbol': s, 'amount': 19000}, q(s, 'stock', 100, 99.99, 100.01), b)
            self.assertEqual(r['status'], 'filled', r)
        b, r = self.ex({'action': 'buy', 'symbol': 'H', 'amount': 19000}, q('H', 'stock', 100, 99.99, 100.01), b)
        self.assertEqual(r['reason'], 'division_max_leverage')       # 1.52x > 1.5x in Standard

    def test_own_written_limits(self):
        _, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 15000}, q(), own={'max_position': 0.10})
        self.assertEqual(r['reason'], 'own_limit_max_position')
        _, r = self.ex({'action': 'buy', 'symbol': 'SPY', 'amount': 100}, q(), own={'deny_symbols': ['SPY']})
        self.assertEqual(r['reason'], 'own_limit_symbol')

    def test_liquidity(self):
        _, r = self.ex({'action': 'buy', 'symbol': 'ILLQ', 'amount': 5000}, q('ILLQ', 'stock', 12, 11.99, 12.01, adv_usd=100000))
        self.assertEqual(r['reason'], 'liquidity_over_adv')
        qq = q('NOADV', 'stock', 12, 11.99, 12.01)
        qq.pop('adv_usd')
        _, r = self.ex({'action': 'buy', 'symbol': 'NOADV', 'amount': 500}, qq)
        self.assertEqual(r['reason'], 'liquidity_unknown')

    def test_options(self):
        o = {'division': 'unrestricted', 'action': 'buy', 'symbol': 'SPY270319C00600000', 'amount': 2000}
        base = dict(cls='option', last=10.0, bid=9.8, ask=10.2, multiplier=100, open_interest=5000, volume=1000)
        _, r = fills.execute(self.b, o, q(o['symbol'], **base), SEALED, FILL_AT, self.R)
        self.assertEqual((r['status'], r['qty'], r['commission']), ('filled', 1.0, 0.65))
        for k, v, why in (('open_interest', 100, 'liquidity_open_interest'), ('ask', 12.0, 'liquidity_wide_spread'), ('volume', 5, 'liquidity_contracts_cap')):
            _, r = fills.execute(self.b, o, q(o['symbol'], **{**base, k: v}), SEALED, FILL_AT, self.R)
            self.assertEqual(r['reason'], why)
        _, r = fills.execute(self.b, o, q(o['symbol'], **{**base, 'bid': None, 'ask': None}), SEALED, FILL_AT, self.R)
        self.assertEqual(r['reason'], 'no_price_basis')
        _, r = fills.execute(self.b, {**o, 'division': 'standard'}, q(o['symbol'], **base), SEALED, FILL_AT, self.R)
        self.assertEqual(r['reason'], 'division_asset_class')

    def test_delayed_feed_and_closing_orders(self):
        _, r = self.ex({'action': 'buy', 'symbol': 'GC=F', 'amount': 100}, q('GC=F', 'etf', delayed=True))
        self.assertEqual(r['reason'], 'delayed_feed_no_new_positions')
        _, r = self.ex({'action': 'sell', 'symbol': 'SPY', 'fraction': 1}, q())
        self.assertEqual(r['reason'], 'no_position_to_close')

    def test_short_and_cover(self):
        b, r = fills.execute(self.b, {'division': 'unrestricted', 'action': 'short', 'symbol': 'QQQ', 'amount': 10000},
                             q('QQQ', 'etf', 500, 499.9, 500.1, borrow_available=True), SEALED, FILL_AT, self.R)
        self.assertEqual(r['price'], 499.9)
        self.assertLess(b['positions']['QQQ']['qty'], 0)
        b, r = fills.execute(b, {'division': 'unrestricted', 'action': 'cover', 'symbol': 'QQQ', 'fraction': 1},
                             q('QQQ', 'etf', 500, 499.9, 500.1, qt='2027-02-08T14:35:50Z', fe='2027-02-08T14:35:51Z'), SEALED,
                             '2027-02-08T14:35:51Z', self.R)
        self.assertEqual(b['positions'], {})
        self.assertAlmostEqual(b['cash'], 100000 - 20000 * 0.2 / 500 * 0.5, places=1)


class TestBook(unittest.TestCase):
    def test_financing_and_corporate_actions(self):
        b = B.new_book(1000)
        b['cash'] = -1000.0
        b['positions'] = {'X': {'qty': -10.0, 'avg': 100, 'mark': 100, 'asset_class': 'stock'}}
        b2, f = B.accrue_financing(b, 365, {'margin': 0.07, 'borrow': 0.01, 'cash': 0.0})
        self.assertEqual((f['margin_interest'], f['borrow_fee'], f['net']), (70.0, 10.0, -80.0))
        b3, r = B.corporate_action(b, 'X', 'dividend', 1.0)
        self.assertEqual(r['cash'], -10.0)                            # a short pays the dividend
        b4, r = B.corporate_action(b, 'X', 'split', 2)
        self.assertEqual((b4['positions']['X']['qty'], b4['positions']['X']['mark']), (-20.0, 50.0))
        self.assertEqual(B.value(b4), B.value(b))


class TestScoring(unittest.TestCase):
    def test_drawdown_and_score(self):
        self.assertAlmostEqual(scoring.max_drawdown([100, 120, 90, 130]), 0.25)
        self.assertAlmostEqual(scoring.score(0.10, 0.02, 0.05, None), 2.0)     # floor applies
        self.assertAlmostEqual(scoring.score(-0.01, 0.10, 0.05, 'plain_ratio'), -0.1)
        self.assertAlmostEqual(scoring.score(-0.01, 0.10, 0.05, 'season1_loss_rule'), -0.4)
        with self.assertRaises(Undecided):
            scoring.score(-0.01, 0.1, 0.05, None)

    def test_loss_rule_matters(self):
        # with the plain ratio a loser with a BIGGER drop scores better; Season 1's rule fixes that
        small, big = (-0.01, 0.06), (-0.01, 0.20)
        self.assertGreater(scoring.score(*big, 0.05, 'plain_ratio'), scoring.score(*small, 0.05, 'plain_ratio'))
        self.assertLess(scoring.score(*big, 0.05, 'season1_loss_rule'), scoring.score(*small, 0.05, 'season1_loss_rule'))

    def test_ranks_ties_points_and_ineligibility(self):
        self.assertEqual(scoring.rank([{'id': 'a', 'score': 1}, {'id': 'b', 'score': 1}, {'id': 'c', 'score': 0}]), {'a': 1, 'b': 1, 'c': 3})
        c = cfg()
        bk = lambda eq, br=0: {**B.new_book(100), 'equity_history': [{'at': 'x', 'equity': eq}], 'breaches': br}
        books = {'a': {d: bk(110) for d in ('strict', 'standard', 'unrestricted')},
                 'b': {d: bk(120, br=1 if d == 'strict' else 0) for d in ('strict', 'standard', 'unrestricted')}}
        s = scoring.standings(c, books)
        strict = {r['id']: r for r in s['divisions']['strict']}
        self.assertEqual((strict['b']['eligible'], strict['b']['points'], strict['a']['rank'], strict['a']['points']), (False, 0, 1, 1))
        self.assertEqual(s['overall'], {'a': 1 + 1 + 1, 'b': 0 + 2 + 2})


class TestAudit(unittest.TestCase):
    def test_chain_and_tamper(self):
        p = tmp()
        a = AuditLog(p)
        for i in range(3):
            a.append('note', T, {'i': i})
        self.assertEqual(len(AuditLog(p).records), 3)
        with open(p) as f:
            lines = f.read().splitlines()
        lines[1] = lines[1].replace('"i":1', '"i":9')
        with open(p, 'w') as f:
            f.write('\n'.join(lines) + '\n')
        with self.assertRaises(AuditError):
            AuditLog(p)
        with open(p) as f:
            recs = [json.loads(x) for x in f.read().splitlines()]
        with self.assertRaises(AuditError):
            verify(recs[:1] + recs[2:])            # a removed line
        with self.assertRaises(AuditError):
            a.append('not-a-type', T, {})


if __name__ == '__main__':
    unittest.main()
