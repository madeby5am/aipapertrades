"""The feed contract and capability report (Dec 28, offline). No feed is chosen or called."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from s2.tests.helpers import OPS, cfg, scn
from s2 import book as B
from s2 import feeds, runner
from s2.config import Config
from s2.fakes import FixtureQuotes

NB, NOW = '2027-02-08T14:35:08Z', '2027-02-08T14:36:00Z'


def full_quotes():
    q = scn()['slots'][0]['quotes']
    for v in q.values():
        v[0].update(halted=False, borrow_available=True)
    return q


def chart_like():
    """What a free chart feed gives: a last price and times, nothing else."""
    out = {}
    for s, v in scn()['slots'][0]['quotes'].items():
        x = v[0]
        out[s] = [{k: x[k] for k in ('symbol', 'asset_class', 'last', 'quote_time', 'fetched_at', 'source')}]
    return out


class TestContract(unittest.TestCase):
    def test_a_full_feed_is_usable_with_no_consequences(self):
        rep = feeds.check_source(FixtureQuotes(full_quotes()), ['SPY', 'NVDA', 'QQQ'], NB, NOW, cfg())
        self.assertTrue(rep['usable'])
        self.assertEqual(rep['capabilities'], {c: 1.0 for c in feeds.CAPABILITIES})
        self.assertEqual(rep['consequences'], [])

    def test_a_chart_feed_passes_the_contract_but_the_report_says_what_it_costs(self):
        rep = feeds.check_source(FixtureQuotes(chart_like()), ['SPY', 'NVDA'], NB, NOW, Config.load())
        self.assertTrue(rep['usable'])
        text = ' '.join(rep['consequences'])
        for words in ('house cost estimate', 'liquidity_unknown', 'every short is refused', 'treated as trading'):
            self.assertIn(words, text)

    def test_consequences_match_what_the_engine_does(self):
        R = runner.fill_rules(cfg())
        q = chart_like()['SPY'][0]
        buy = fills_exec(R, {'division': 'standard', 'action': 'buy', 'symbol': 'SPY', 'amount': 1000}, q)
        short = fills_exec(R, {'division': 'unrestricted', 'action': 'short', 'symbol': 'SPY', 'amount': 1000}, q)
        self.assertEqual((buy['reason'], short['reason']), ('liquidity_unknown', 'borrow_unknown'))
        q2 = dict(q, adv_usd=3e10)
        self.assertEqual(fills_exec(R, {'division': 'standard', 'action': 'buy', 'symbol': 'SPY', 'amount': 1000}, q2)['price_basis'],
                         'house_estimate')

    def test_contract_problems(self):
        base = full_quotes()['SPY'][0]

        class One:
            def __init__(self, q):
                self.q = q

            def get(self, s, nb):
                if self.q == 'raise':
                    raise ConnectionError('down')
                return dict(self.q)
        cases = [(dict(base, quote_time='2027-02-08T14:35:40'), 'bad_times'), (dict(base, symbol='QQQ'), 'wrong_symbol'),
                 (dict(base, quote_time='2027-02-08T14:35:05Z'), 'stamped before not_before'),
                 (dict(base, fetched_at='2027-02-08T14:35:30Z'), 'fetched before its quote time'),
                 (dict(base, fetched_at='2027-02-08T14:40:00Z'), 'fetched in the future'),
                 (dict(base, halted='no'), 'bad_halted'), ('raise', 'get() raised ConnectionError')]
        for q, why in cases:
            rep = feeds.check_source(One(q), ['SPY'], NB, NOW, cfg())
            self.assertFalse(rep['usable'], why)
            self.assertIn(why, rep['contract_problems'][0]['problem'])


def fills_exec(R, order, q):
    from s2 import fills
    return fills.execute(B.new_book(1e5), order, dict(q), '2027-02-08T14:35:03Z', q['fetched_at'], R)[1]


class TestRecordedSource(unittest.TestCase):
    def write(self, d, lines):
        p = os.path.join(d, 'capture.jsonl')
        with open(p, 'w') as f:
            f.write('\n'.join(lines) + '\n')
        return p

    def test_replays_the_first_quote_after_not_before_and_is_never_live(self):
        q1 = dict(full_quotes()['SPY'][0], quote_time='2027-02-08T14:35:20Z', fetched_at='2027-02-08T14:35:21Z')
        q2 = full_quotes()['SPY'][0]
        with tempfile.TemporaryDirectory() as d:
            src = feeds.RecordedQuoteSource(self.write(d, [json.dumps(q2), json.dumps(q1)]))
            self.assertEqual(src.get('SPY', '2027-02-08T14:35:10Z')['quote_time'], q1['quote_time'])
            self.assertEqual(src.get('SPY', '2027-02-08T14:35:30Z')['quote_time'], q2['quote_time'])
            self.assertIsNone(src.get('SPY', '2027-02-08T15:00:00Z'))
        self.assertTrue(feeds.RecordedQuoteSource.fixture)      # run_checkin's live mode refuses fixture sources

    def test_one_bad_line_refuses_the_file(self):
        good = json.dumps(full_quotes()['SPY'][0])
        for bad, why in (('{oops', 'not JSON'), (json.dumps(dict(full_quotes()['SPY'][0], bid='x')), 'bad_bid'), ('[1]', 'wrong_symbol')):
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaisesRegex(ValueError, ':2: ' + why):
                    feeds.RecordedQuoteSource(self.write(d, [good, bad]))


class TestCli(unittest.TestCase):
    def run_cli(self, path, symbols):
        return subprocess.run([sys.executable, os.path.join(OPS, 's2', 'cli.py'), 'feedcheck', '--capture', path, '--not-before', NB,
                               '--now', NOW, '--symbols', symbols], capture_output=True, text=True, timeout=120)

    def test_feedcheck(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'c.jsonl')
            with open(p, 'w') as f:
                f.write('\n'.join(json.dumps(v[0]) for v in chart_like().values()) + '\n')
            r = self.run_cli(p, 'SPY,NVDA')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('every short is refused', r.stdout)
            with open(p, 'a') as f:
                f.write('{oops\n')
            r = self.run_cli(p, 'SPY')
            self.assertEqual(r.returncode, 1)
            self.assertIn('REFUSED', r.stdout)


if __name__ == '__main__':
    unittest.main()
