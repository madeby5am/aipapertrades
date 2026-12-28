"""Invariant and differential tests (Dec 29). The fill engine is compared with an INDEPENDENT model of the rules
(tests/model.py) on seeded random cases, with hand-computed boundary cases, a parser test whose validity is known by
construction, and a short random season that must replay exactly. Fixed seeds, bounded sizes; any failure prints a small
case that reproduces it. Invariants are never loosened to make a case pass."""
import copy
import json
import random
import unittest
from datetime import timedelta

from s2.tests.helpers import cfg, scn, tmp
from s2 import decision, fills, replay, runner, scenario
from s2.audit import AuditLog
from s2.canon import iso, utc
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes
from s2.tests import model as M
from s2.tests.fuzzgen import FILL_AT, SEALED, case

SEED, CASES = 5000, 6000


def compare(R, MR, seed):
    """One seeded case through the engine and the model. Returns (status, reason, problem or None, the case)."""
    book, o, q, own, sealed, fill_at = case(random.Random(seed))
    the_case = {'seed': seed, 'book': book, 'order': o, 'quote': q, 'own_limits': own, 'sealed_at': sealed, 'fill_at': fill_at}
    exp_status, exp = M.predict(book, o, q, sealed, fill_at, MR, own)
    before = copy.deepcopy(book)
    nb, res = fills.execute(book, o, q, sealed, fill_at, R, own)          # an exception here fails the test with the seed
    problem = None
    if book != before:
        problem = 'the engine changed its input book'
    elif res['status'] != exp_status:
        problem = f"engine {res['status']} ({res.get('reason')}) but the rules say {exp_status} {sorted(exp) if exp_status == 'refused' else ''}"
    elif exp_status == 'refused':
        unchanged = copy.deepcopy(nb)
        unchanged['refused_attempts'], unchanged['refused_by_reason'] = before['refused_attempts'], before['refused_by_reason']
        if res['reason'] not in exp:
            problem = f"engine refused for {res['reason']}, which the rules do not give (they give {sorted(exp)})"
        elif unchanged != before:
            problem = 'a refusal changed the book'
        elif nb['refused_attempts'] - before['refused_attempts'] != (1 if res['counted'] else 0):
            problem = 'the refused-attempt counter does not match `counted`'
    else:
        got = {'price': res['price'], 'mid': res['mid'], 'qty': res['qty'], 'notional': res['notional'], 'commission': res['commission'],
               'cost': res['cost'], 'cash': nb['cash'], 'position_qty': nb['positions'].get(o['symbol'], {}).get('qty', 0.0),
               'price_basis': res['price_basis'], 'partial': bool(res.get('partial'))}
        diff = {k: {'engine': got[k], 'rules': exp[k]} for k in exp
                if (abs(got[k] - exp[k]) > 1e-6 if isinstance(exp[k], float) else got[k] != exp[k])}
        if diff:
            problem = 'numbers differ: ' + json.dumps(diff, sort_keys=True)
    return res['status'], res.get('reason'), problem, the_case


class TestEngineAgainstIndependentModel(unittest.TestCase):
    def test_seeded_cases_agree_exactly(self):
        c = cfg()
        R, MR = runner.fill_rules(c), M.rules(c)
        fills_, reasons, problems = 0, set(), []
        for seed in range(SEED, SEED + CASES):
            status, reason, problem, the_case = compare(R, MR, seed)
            fills_ += status == 'filled'
            if reason:
                reasons.add(reason)
            if problem and len(problems) < 3:
                problems.append({'problem': problem, 'reproduce_with': the_case})
        self.assertEqual(problems, [], 'counterexample(s):\n' + json.dumps(problems, indent=1, sort_keys=True, default=str))
        self.assertGreaterEqual(fills_, 600)            # the generator really reaches the fill path ...
        self.assertGreaterEqual(len(reasons), 20)       # ... and most of the refusal reasons

    def test_the_comparison_can_fail(self):
        """Sensitivity: change ONE engine rule value and the same seeds must disagree, so agreement above means something."""
        c = cfg()
        MR = M.rules(c)
        for change in (lambda R: R.update(max_age=R['max_age'] + 3600), lambda R: R.update(min_delay=R['min_delay'] + 10),
                       lambda R: R['delayed'].update(allow_new=True), lambda R: R.update(opt_oi=1), lambda R: R.update(opt_spread=0.5),
                       lambda R: R.update(opt_frac=1.0), lambda R: R.update(on_missing_adv='allow'),
                       lambda R: R.update(closing_over_adv='refuse_uncounted'),
                       lambda R: R['commission'].update(stock=0.01, etf=0.01, crypto=0.01),
                       lambda R: R.update(adv_frac=R['adv_frac'] * 10),
                       lambda R: R['house'].update(stock=0.5, etf=0.5, crypto=0.5, etf_large_us=0.5, crypto_major=0.5)):
            R = runner.fill_rules(c)
            change(R)
            found = sum(1 for seed in range(SEED, SEED + 1500) if compare(R, MR, seed)[2])
            self.assertGreater(found, 0, 'a changed engine rule went unnoticed: the generator does not exercise it')


class TestBoundaries(unittest.TestCase):
    """Hand-computed expectations at each limit (numbers written here, not taken from the engine or the model)."""

    def setUp(self):
        self.R = runner.fill_rules(cfg())

    def ex(self, order, quote, cash=100000.0, positions=None, sealed=SEALED, fill_at=FILL_AT):
        book = {'cash': cash, 'start': 100000.0, 'positions': positions or {}, 'refused_attempts': 0, 'refused_by_reason': {},
                'breaches': 0, 'equity_history': []}
        o = {'trigger': 't', 'reason': 'r', **order}
        return fills.execute(book, o, quote, sealed, fill_at, self.R)

    def q(self, **k):
        return {'symbol': 'AAA', 'asset_class': 'stock', 'last': 100.0, 'bid': 100.0, 'ask': 100.0, 'source': 't', 'adv_usd': 1e9,
                'quote_time': '2027-02-08T14:35:40Z', 'fetched_at': FILL_AT, **k}

    def test_position_limit_is_inclusive(self):
        o = {'division': 'strict', 'action': 'buy', 'symbol': 'AAA'}
        b, r = self.ex({**o, 'amount': 10000.0}, self.q())                 # 100 shares x 100 = 10.0% of 100,000
        self.assertEqual((r['status'], r['qty'], b['cash']), ('filled', 100.0, 90000.0))
        _, r = self.ex({**o, 'amount': 10000.01}, self.q())                # a cent over 10%
        self.assertEqual(r['reason'], 'division_max_position')

    def test_volume_cap_is_inclusive(self):
        o = {'division': 'standard', 'action': 'buy', 'symbol': 'AAA'}
        _, r = self.ex({**o, 'amount': 10000.0}, self.q(adv_usd=1e6))      # exactly 1% of 1,000,000
        self.assertEqual((r['status'], r['notional']), ('filled', 10000.0))
        _, r = self.ex({**o, 'amount': 10000.01}, self.q(adv_usd=1e6))
        self.assertEqual(r['reason'], 'liquidity_over_adv')

    def test_minimum_delay_and_age_limits(self):
        o = {'division': 'standard', 'action': 'buy', 'symbol': 'AAA', 'amount': 1000.0}
        _, r = self.ex(o, self.q(quote_time='2027-02-08T14:35:08Z'), fill_at='2027-02-08T14:35:10Z')        # sealed + 5 s exactly
        self.assertEqual(r['reason'], 'quote_not_after_decision')
        _, r = self.ex(o, self.q(quote_time='2027-02-08T14:35:08.001Z'), fill_at='2027-02-08T14:35:10Z')    # a millisecond later
        self.assertEqual(r['status'], 'filled')
        _, r = self.ex(o, self.q(), fill_at='2027-02-08T14:36:40Z')                                         # 60 s old
        self.assertEqual(r['status'], 'filled')
        _, r = self.ex(o, self.q(), fill_at='2027-02-08T14:36:40.001Z')                                     # 60.001 s old
        self.assertEqual(r['reason'], 'stale_quote')

    def test_exit_over_the_volume_cap_fills_exactly_the_cap(self):
        pos = {'AAA': {'qty': 500.0, 'avg': 100.0, 'mark': 100.0, 'asset_class': 'stock', 'multiplier': 1}}
        b, r = self.ex({'division': 'standard', 'action': 'sell', 'symbol': 'AAA', 'fraction': 1.0}, self.q(adv_usd=1e6), cash=0.0, positions=pos)
        self.assertEqual((r['status'], r['qty'], r['partial'], b['cash'], b['positions']['AAA']['qty']), ('filled', 100.0, True, 10000.0, 400.0))

    def test_option_limits(self):
        o = {'division': 'unrestricted', 'action': 'buy', 'symbol': 'AAA'}

        def oq(**k):
            return self.q(**{'asset_class': 'option', 'multiplier': 100, 'last': 10.0, 'bid': 9.5, 'ask': 10.5, 'open_interest': 500,
                             'volume': 30, **k})
        b, r = self.ex({**o, 'amount': 3150.0}, oq())                      # 3 contracts x 10.5 x 100; cap = 10% of min(500, 30) = 3
        self.assertEqual((r['status'], r['qty'], r['commission'], b['cash']), ('filled', 3.0, 1.95, 96848.05))
        _, r = self.ex({**o, 'amount': 4200.0}, oq())                      # 4 contracts: over the cap
        self.assertEqual(r['reason'], 'liquidity_contracts_cap')
        _, r = self.ex({**o, 'amount': 3150.0}, oq(open_interest=499))
        self.assertEqual(r['reason'], 'liquidity_open_interest')
        _, r = self.ex({**o, 'amount': 3153.0}, oq(ask=10.51))             # spread 1.01 > 10% of the mid 10.005
        self.assertEqual(r['reason'], 'liquidity_wide_spread')
        _, r = self.ex({**o, 'amount': 3150.0}, oq(bid=0.0))               # no two-sided quote: options have no house estimate
        self.assertEqual(r['reason'], 'no_price_basis')


class TestParserWithKnownValidity(unittest.TestCase):
    def test_accepts_exactly_the_valid_orders(self):
        c = cfg()
        rng = random.Random(77)
        bad_makers = [lambda o: o.update(division='platinum'), lambda o: o.update(action='hodl'), lambda o: o.update(symbol='not a symbol!'),
                      lambda o: o.update(amount=-5) if 'amount' in o else o.update(fraction=1.5),
                      lambda o: o.update(amount='100') if 'amount' in o else o.update(fraction=None),
                      lambda o: o.pop('symbol'), lambda o: o.update(amount=True) if 'amount' in o else o.update(fraction=False)]
        for _ in range(300):
            orders, n_valid = [], 0
            for _ in range(rng.randint(0, 10)):
                act = rng.choice(['buy', 'sell', 'short', 'cover'])
                o = {'division': rng.choice(['strict', 'standard', 'unrestricted']), 'action': act, 'symbol': rng.choice(['SPY', 'BTC-USD', 'BRK.B'])}
                o.update({'amount': rng.choice([0.01, 500, 1e12])} if act in ('buy', 'short') else {'fraction': rng.choice([1e-6, 0.5, 1])})
                if rng.random() < 0.4:
                    rng.choice(bad_makers)(o)
                else:
                    n_valid += 1
                orders.append(o)
            got, rejected, _ = decision.parse(json.dumps({'orders': orders, 'summary': 's'}), c)
            self.assertEqual((len(got), len(rejected)), (n_valid, len(orders) - n_valid), orders)

    def test_garbage_never_raises(self):
        c = cfg()
        rng = random.Random(78)
        pieces = ['{', '}', '[', ']', '"orders"', ':', ',', 'null', 'true', 'NaN', 'Infinity', '-1e999', '1' + '0' * 400, '"\\u0000"', '```json', '```',
                  '{"orders": [', '{"orders": {}}', '{"orders": [[[[[]]]]]}', '{"orders": [{"division": {"a": [1]}}]}', '\x00', 'é', ' ', '\n']
        for _ in range(2000):
            text = ''.join(rng.choice(pieces) for _ in range(rng.randint(0, 14)))
            out = decision.parse(text, c)                                   # any exception fails the test
            self.assertTrue(out is None or (isinstance(out, tuple) and len(out) == 3), text)


class TestRandomSeasonReplaysExactly(unittest.TestCase):
    def test_twelve_slots_of_random_orders(self):
        c = cfg()
        base = scn()['slots'][0]
        rng = random.Random(4242)
        syms = ['SPY', 'NVDA', 'AAPL', 'QQQ', 'BTC-USD', 'MSFT']

        def answer():
            orders = []
            for _ in range(rng.randint(0, 3)):
                act = rng.choice(['buy', 'buy', 'sell', 'short', 'cover'])
                o = {'division': rng.choice(['strict', 'standard', 'unrestricted']), 'action': act, 'symbol': rng.choice(syms)}
                o.update({'amount': rng.choice([500, 4000, 15000])} if act in ('buy', 'short') else {'fraction': rng.choice([0.5, 1])})
                orders.append(o)
            return json.dumps({'orders': orders, 'summary': 'random'})
        n = 12
        tr = FakeTransport(c.participants(), {p: [{'text': answer()} for _ in range(n)] for p in ('claude', 'gemini', 'chatgpt')})
        audit, state = AuditLog(tmp()), runner.new_state(c)
        t0 = utc('2027-02-08T14:35:00Z')
        for i in range(n):
            t = t0 + timedelta(minutes=30 * i)
            quotes = {}
            for sym, qs in base['quotes'].items():
                x = dict(qs[0])
                f = 1 + 0.004 * rng.uniform(-1, 1) * (i + 1)
                for k in ('last', 'bid', 'ask'):
                    if x.get(k):
                        x[k] = round(x[k] * f, 4)
                x.update(quote_time=iso(t + timedelta(seconds=40)), fetched_at=iso(t + timedelta(seconds=42)),
                         borrow_available=rng.random() < 0.8, halted=rng.random() < 0.1)
                quotes[sym] = [x]
            clock = FakeClock(t)
            state, _ = runner.run_checkin(c, state, t, audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes(quotes, clock),
                                          pack=build_pack(iso(t - timedelta(seconds=60))), clock=clock, keys=scenario.DRY_KEYS)
        rp = replay.replay(audit.records)
        self.assertEqual((rp['runs'], rp['matches'], rp['deterministic']), (n, n, True))
        kinds = {r['type'] for r in audit.records}
        self.assertTrue({'fill', 'refusal'} <= kinds)
        reasons = {r['data'].get('reason') for r in audit.records if r['type'] == 'refusal'}
        self.assertTrue(reasons & {'halted', 'borrow_unavailable', 'no_position_to_close', 'division_no_short'}, reasons)


if __name__ == '__main__':
    unittest.main()
