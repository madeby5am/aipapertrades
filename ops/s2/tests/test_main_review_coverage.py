"""Coverage for issues a separate review found on main (Season 1 / site code), checked against Season 2 (Dec 27).
Season 2 had none of them; these tests keep it that way. Offline."""
import ast
import os
import unittest
from datetime import datetime, timedelta, timezone

from s2.tests.helpers import OPS, cfg, scn, tmp
from s2 import book as B
from s2 import fills, runner, scenario
from s2.audit import AuditLog
from s2.datapack import PackError, build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes

QT = datetime(2027, 2, 8, 14, 35, 40, tzinfo=timezone.utc)
BAD_TIMES = ['2027-02-08T14:35:40', '2027-02-08', 'yesterday', '', None, 1707402940, '2027-02-30T10:00:00Z',
             '2027-02-08T25:00:00Z', 'NaN', '2027-02-08T14:35:40+99:00']


def quote(**k):
    return {'symbol': 'SPY', 'asset_class': 'etf', 'last': 600.0, 'bid': 599.9, 'ask': 600.1, 'source': 't', 'adv_usd': 3e10,
            'quote_time': QT.isoformat(), 'fetched_at': (QT + timedelta(seconds=2)).isoformat(), **k}


class TestSixtySecondLimit(unittest.TestCase):
    def test_boundary_at_the_fill_and_on_receipt(self):
        R = runner.fill_rules(cfg())
        o = {'division': 'standard', 'action': 'buy', 'symbol': 'SPY', 'amount': 1000}
        self.assertEqual(cfg().get('fills.max_quote_age_s'), 60)
        for age, filled in ((59, True), (60, True), (61, False), (3600, False)):
            at = (QT + timedelta(seconds=age)).isoformat()
            r = fills.execute(B.new_book(1e5), o, quote(), '2027-02-08T14:35:03Z', at, R)[1]
            self.assertEqual(r['status'] == 'filled', filled, age)
            if not filled:
                self.assertEqual(r['reason'], 'stale_quote')
            self.assertEqual(runner.quote_receipt_problem(quote(), at, 60) is None, filled, age)


class TestMalformedTimesFailClosed(unittest.TestCase):
    def test_every_entry_point(self):
        c = cfg()
        s = scn()['slots'][0]
        for bad in BAD_TIMES:
            self.assertEqual(fills.quote_problem(quote(quote_time=bad), 'SPY'), 'bad_times', bad)
            self.assertEqual(fills.quote_problem(quote(fetched_at=bad), 'SPY'), 'bad_times', bad)
            with self.assertRaises((ValueError, TypeError, PackError), msg=bad):
                build_pack(bad)
            with self.assertRaises((ValueError, TypeError, PackError), msg=bad):
                build_pack('2027-02-08T14:34:00Z', news=[{'at': bad, 'title': 't', 'source': 'n'}])
            audit = AuditLog(tmp())
            with self.assertRaises((ValueError, TypeError), msg=bad):
                runner.run_checkin(c, runner.new_state(c), bad, audit, mode='dry_run', transport=FakeTransport(c.participants(), {}),
                                   quote_source=FixtureQuotes({}), pack=build_pack(s['pack']['as_of']), clock=FakeClock(s['slot']),
                                   keys=scenario.DRY_KEYS)
            self.assertEqual(audit.records, [], bad)


class TestNoSeasonOneEndDate(unittest.TestCase):
    def test_orders_after_nov_28_2026_fill_in_season_2(self):
        _, _, audit, _ = scenario.run(scn(), tmp())              # check-ins on Feb 8, 2027
        fills_ = [r['data'] for r in audit.of('fill') if not r['data']['participant'].startswith('bench')]
        self.assertTrue(fills_)
        self.assertTrue(all(d['fill_at'].startswith('2027-02-08') for d in fills_))


class TestSeasonTwoUsesNoSeasonOneCode(unittest.TestCase):
    def test_no_season_1_modules_and_no_fx_constants(self):
        s1 = {'rivals', 'build_site', 'costs', 'update', 'saleresult', 'check', 'claude_fill', 'orders'}
        pkg = os.path.join(OPS, 's2')
        for name in sorted(os.listdir(pkg)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(pkg, name)) as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ''] if isinstance(node, ast.ImportFrom) else []
                for m in mods:
                    self.assertNotIn(m.split('.')[-1], s1, f'{name} imports {m}')
                if isinstance(node, ast.Name):
                    self.assertNotIn(node.id.lower(), {'usdcad', 'usdcny', 'fx'}, f'{name} uses an FX name')


if __name__ == '__main__':
    unittest.main()
