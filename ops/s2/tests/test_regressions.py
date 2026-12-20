"""Regression tests for the Dec 17 review findings (each test first failed, or crashed, on commit c19b613). Offline."""
import http.client
import json
import unittest
import urllib.request
from unittest import mock

from s2.tests.helpers import cfg, scn, tmp
from s2 import book as B
from s2 import decision, fills, participants, replay, runner, scenario
from s2.audit import AuditLog
from s2.config import Config, ConfigNotFinal
from s2.datapack import build_pack
from s2.fakes import FakeClock, FakeTransport, FixtureQuotes

EMPTY = '{"orders": []}'


def final_cfg():
    raw = json.loads(json.dumps(cfg().raw))
    for e in raw['entries'].values():
        e['status'] = 'decided'
        if e['value'] is None:
            e['value'] = e.get('options', ['x'])[0]
    raw['frozen'] = True
    raw['frozen_at'] = '2027-01-18T12:00:00Z'   # TEST value
    return Config(raw)


def slot_run(c, state, audit, replies, slot_index=0, quotes=None, transport=None, run_id=None, quote_source=None):
    s = scn()['slots'][slot_index]
    clock = FakeClock(s['slot'])
    tr = transport or FakeTransport(c.participants(), replies)
    qs = quote_source or FixtureQuotes(quotes if quotes is not None else s['quotes'], clock)
    new, stand = runner.run_checkin(c, state, s['slot'], audit, mode='dry_run', transport=tr, quote_source=qs,
                                    pack=build_pack(s['pack']['as_of'], s['pack']['quotes'], s['pack']['news']), clock=clock,
                                    keys=scenario.DRY_KEYS, run_id=run_id)
    return new, stand, tr


class TestMalformedNumbers(unittest.TestCase):
    """Finding 1: Infinity, NaN and booleans in an AI's answer."""
    BAD = ['Infinity', '-Infinity', 'NaN', 'true', 'false', '1e13', '"100"', 'null', '0', '-5']

    def test_amount_and_fraction_must_be_real_finite_numbers(self):
        for v in self.BAD:
            for act, key in (('buy', 'amount'), ('short', 'amount'), ('sell', 'fraction'), ('cover', 'fraction')):
                txt = '{"orders": [{"division": "standard", "action": "%s", "symbol": "SPY", "%s": %s}]}' % (act, key, v)
                orders, rej, _ = decision.parse(txt, cfg())
                self.assertEqual((orders, len(rej)), ([], 1), f'{act} {key}={v}')
        orders, rej, _ = decision.parse('{"orders": [{"division": "standard", "action": "buy", "symbol": "SPY", "amount": 1000}]}', cfg())
        self.assertEqual((len(orders), rej), (1, []))

    def test_an_infinite_amount_no_longer_crashes_the_check_in(self):
        bad = '{"orders": [{"division": "strict", "action": "buy", "symbol": "SPY", "amount": Infinity},' \
              '{"division": "strict", "action": "buy", "symbol": "SPY", "amount": true},' \
              '{"division": "strict", "action": "buy", "symbol": "SPY", "amount": 5000}]}'
        c = cfg()
        audit = AuditLog(tmp())
        new, _, _ = slot_run(c, runner.new_state(c), audit, {'claude': [{'text': bad}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]})
        rej = [r['data'] for r in audit.of('refusal') if r['data']['reason'] == 'invalid_order']
        self.assertEqual(len(rej), 2)
        fills_ = [r['data'] for r in audit.of('fill') if r['data']['participant'] == 'claude']
        self.assertEqual([(f['symbol'], f['notional'] <= 5000.0) for f in fills_], [('SPY', True)])
        self.assertTrue(replay.replay(audit.records)['deterministic'])


class TestMalformedReplies(unittest.TestCase):
    """Finding 2: a malformed provider reply or a network failure is one AI's miss, not a crashed check-in."""
    KEYS = {'ANTHROPIC_API_KEY': 'k', 'GEMINI_API_KEY': 'k', 'OPENAI_API_KEY': 'k', 'OPENROUTER_API_KEY': 'k'}

    def setUp(self):
        self.c = cfg()
        self.cc = participants.call_cfg(self.c)
        self.ps = {p['id']: p for p in self.c.participants()}

    def miss(self, p, body=None, exc=None):
        def tr(url, h, b, t):
            if exc:
                raise exc
            return body
        with self.assertRaises(participants.ModelMiss) as e:
            participants.ask(p, 's', 'u', tr, self.cc, keys=self.KEYS, sleep=lambda s: None)
        return e.exception.reason

    def test_malformed_bodies(self):
        router = dict(self.ps['chatgpt'], provider='openrouter', model_id='openai/gpt-5.4', accept_reported=['openai/gpt-5.4'], key_env='OPENROUTER_API_KEY')
        self.assertEqual(self.miss(router, {'error': {'message': 'out of credit'}}), 'bad_reply')
        self.assertEqual(self.miss(self.ps['gemini'], {'error': {'code': 400}}), 'refusal')          # no candidates
        self.assertEqual(self.miss(self.ps['gemini'], {'candidates': 'x'}), 'bad_reply')
        self.assertEqual(self.miss(self.ps['claude'], [1, 2]), 'bad_reply')
        self.assertEqual(self.miss(self.ps['claude'], {'model': 'claude-opus-5-5', 'content': 5}), 'bad_reply')
        self.assertEqual(self.miss(self.ps['chatgpt'], {'model': 'gpt-5.4', 'output': [{'content': [{'type': 'output_text', 'text': None}]}]}),
                         'bad_reply')

    def test_unexpected_transport_exceptions(self):
        self.assertEqual(self.miss(self.ps['claude'], exc=ConnectionResetError()), 'network')
        self.assertEqual(self.miss(self.ps['claude'], exc=http.client.RemoteDisconnected('x')), 'network')

    def test_urllib_transport_maps_errors(self):
        class Body:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'<html>not json</html>'
        with mock.patch.object(urllib.request, 'urlopen', return_value=Body()):
            with self.assertRaises(participants.TransportError) as e:
                participants.urllib_transport('https://example.invalid', {}, {}, 1)
            self.assertEqual(e.exception.code, 'bad_body')
        with mock.patch.object(urllib.request, 'urlopen', side_effect=http.client.RemoteDisconnected('gone')):
            with self.assertRaises(participants.TransportError) as e:
                participants.urllib_transport('https://example.invalid', {}, {}, 1)
            self.assertEqual(e.exception.code, 'network')

    def test_one_bad_reply_does_not_stop_the_others(self):
        good = '{"orders": [{"division": "standard", "action": "buy", "symbol": "NVDA", "amount": 1000}]}'

        class Tr(FakeTransport):
            def __call__(self, url, headers, body, timeout):
                if 'gemini' in url:
                    self.calls.append({'participant': 'gemini', 'model': 'gemini-test-pinned'})
                    return {'error': 'boom'} if False else {'candidates': [{'content': 7}]}
                return super().__call__(url, headers, body, timeout)
        c = cfg()
        audit = AuditLog(tmp())
        tr = Tr(c.participants(), {'claude': [{'text': good}], 'chatgpt': [{'text': good}]})
        slot_run(c, runner.new_state(c), audit, None, transport=tr)
        st = {r['data']['decision']['participant']: r['data']['status'] for r in audit.of('decision_sealed')}
        self.assertEqual((st['claude'], st['chatgpt'], st['gemini']), ('answered', 'answered', 'bad_reply'))
        self.assertEqual(len(audit.of('standings')), 1)
        self.assertEqual({r['data']['participant'] for r in audit.of('fill') if not r['data']['participant'].startswith('bench')}, {'claude', 'chatgpt'})


class TestReplayWithCorrections(unittest.TestCase):
    """Finding 3: a signed correction must not hide a real mismatch elsewhere."""

    def test_tamper_is_still_caught_when_a_correction_exists(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        q1 = next(r for r in recs if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'BTC-USD')['data']['quote']
        run2 = recs[[r['type'] for r in recs].index('run_start', 1)]['data']['run_id']
        q2 = next(r for r in recs if r['type'] == 'quote' and r['data']['run_id'] == run2 and r['data']['quote']['symbol'] == 'QQQ')
        q2['data']['quote']['bid'] = 400.0          # tamper with run 2 ...
        q2['data']['quote']['ask'] = 400.1
        prev = '0' * 64
        for r in recs:
            r['prev'] = prev
            r['hash'] = replay.sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
            prev = r['hash']
        path = tmp()
        with open(path, 'w') as f:
            f.writelines(json.dumps(r) + '\n' for r in recs)
        log = AuditLog(path)                        # ... and add a signed correction on run 1
        log.append('correction', '2027-02-09T00:00:00Z', replay.correction('C-9', {'type': 'quote', 'quote_id': q1['quote_id']},
                                                                           {'last': 94000.0}, 'tick', reviewer='TEST REVIEWER', signed_off=True))
        with self.assertRaisesRegex(replay.ReplayError, 'QQQ does not match its own quote_id'):
            replay.replay(log.records)     # the edited quote no longer matches its own hash, correction or not

    def test_a_correction_alone_keeps_the_record_deterministic(self):
        from s2.tests.helpers import scn_with_reviewer
        _, _, audit, _ = scenario.run(scn_with_reviewer(), tmp())
        q = next(r for r in audit.records if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'BTC-USD')['data']['quote']
        audit.append('correction', '2027-02-09T00:00:00Z', replay.correction('C-1', {'type': 'quote', 'quote_id': q['quote_id']},
                                                                             {'last': 90000.0}, 'tick', reviewer='TEST REVIEWER', signed_off=True))
        rp = replay.replay(audit.records)
        self.assertTrue(rp['deterministic'])
        # run 1: the BTC fill lines change (corrected price) but not its equity; run 2 marks the larger position
        self.assertEqual([a['run_id'] for a in rp['affected']], ['s2-2027-02-08T14:35:00Z', 's2-2027-02-08T15:30:00Z'])
        self.assertEqual((rp['affected'][0]['changes'], rp['affected'][0]['corrections_in_run']), ([], ['C-1']))
        self.assertTrue(rp['affected'][0]['event_changes'])
        self.assertIn(('claude', 'equity'), {(c['participant'], c['field']) for c in rp['affected'][1]['changes']})


class TestBenchmarkLegs(unittest.TestCase):
    """Finding 4: a 60/40 leg that misses on the first run is bought later; the benchmark is not stuck half in cash."""

    def test_missing_leg_is_bought_at_the_next_run(self):
        c = cfg()
        audit = AuditLog(tmp())
        hold = {pid: [{'text': EMPTY}] * 2 for pid in ('claude', 'gemini', 'chatgpt')}
        q0 = {k: v for k, v in scn()['slots'][0]['quotes'].items() if k != 'AGG'}
        st, _, tr = slot_run(c, runner.new_state(c), audit, hold, 0, quotes=q0)
        b = st['books'][runner.BENCH_6040]['benchmark']
        self.assertEqual((sorted(b['positions']), b.get('initialized')), (['SPY'], None))
        st, _, _ = slot_run(c, st, audit, None, 1, transport=tr)
        b = st['books'][runner.BENCH_6040]['benchmark']
        self.assertEqual((sorted(b['positions']), b.get('initialized')), (['AGG', 'SPY'], True))
        agg = b['positions']['AGG']['qty'] * b['positions']['AGG']['mark'] / B.value(b)
        self.assertGreater(agg, 0.38)
        self.assertTrue(replay.replay(audit.records)['deterministic'])


class TestClosingOverADV(unittest.TestCase):
    """Finding 5: an exit above 1% of ADV is never counted against the AI, and by default fills up to the cap."""

    def setUp(self):
        self.R = runner.fill_rules(cfg())
        self.b = B.new_book(100000)
        self.b['positions']['MID'] = {'qty': 1000.0, 'avg': 20.0, 'mark': 20.0, 'asset_class': 'stock'}
        self.b['cash'] = 80000.0

    def q(self, adv):
        return {'symbol': 'MID', 'asset_class': 'stock', 'last': 20.0, 'bid': 19.99, 'ask': 20.01, 'quote_time': '2027-02-08T14:35:40Z',
                'fetched_at': '2027-02-08T14:35:42Z', 'source': 't', 'adv_usd': adv}

    def test_partial_exit_not_counted(self):
        o = {'division': 'standard', 'action': 'sell', 'symbol': 'MID', 'fraction': 1.0}
        b, r = fills.execute(self.b, o, self.q(1_000_000), '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z', self.R)
        self.assertEqual((r['status'], r['partial'], r['requested_qty']), ('filled', True, 1000.0))
        self.assertLessEqual(r['notional'], 10000.0)
        self.assertEqual(b['refused_attempts'], 0)
        self.assertGreater(b['positions']['MID']['qty'], 0)          # the rest can be sold at a later check-in

    def test_refuse_uncounted_option_and_opening_still_counted(self):
        R = dict(self.R, closing_over_adv='refuse_uncounted')
        o = {'division': 'standard', 'action': 'sell', 'symbol': 'MID', 'fraction': 1.0}
        b, r = fills.execute(self.b, o, self.q(1_000_000), '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z', R)
        self.assertEqual((r['reason'], r['counted'], b['refused_attempts']), ('liquidity_over_adv', False, 0))
        b, r = fills.execute(self.b, {**o, 'action': 'buy', 'amount': 15000}, self.q(1_000_000), '2027-02-08T14:35:03Z', '2027-02-08T14:35:42Z', self.R)
        self.assertEqual((r['reason'], r['counted']), ('liquidity_over_adv', True))

    def test_the_rule_is_labelled_provisional(self):
        self.assertEqual(Config.load().status('liquidity.closing_over_adv'), 'provisional')


class TestLiveGates(unittest.TestCase):
    """Finding 6: live mode checks the readiness gates itself, even with final rules, before any record or call."""

    def test_final_rules_alone_do_not_open_live_mode(self):
        c = final_cfg()
        c.assert_final()
        tr = FakeTransport(c.participants(), {})
        audit = AuditLog(tmp())
        s = scn()['slots'][0]
        with self.assertRaises(runner.LiveNotReady) as e:
            runner.run_checkin(c, runner.new_state(c), s['slot'], audit, mode='live', transport=tr, quote_source=FixtureQuotes({}),
                               pack=build_pack(s['pack']['as_of']), clock=FakeClock(s['slot']))
        self.assertIn('live_feeds', str(e.exception))
        self.assertEqual((tr.calls, audit.records), ([], []))

    def test_even_with_every_gate_open_fakes_are_refused(self):
        c = final_cfg()
        ok = {'ready_for_live': True, 'items': []}
        tr = FakeTransport(c.participants(), {})
        with mock.patch('s2.readiness.check', return_value=ok):
            with self.assertRaises(runner.LiveNotReady):
                runner.run_checkin(c, runner.new_state(c), '2027-02-08T14:35:00Z', AuditLog(tmp()), mode='live', transport=tr,
                                   quote_source=FixtureQuotes({}), pack=None, clock=FakeClock('2027-02-08T14:35:00Z'))
        self.assertEqual(tr.calls, [])


class TestRunIds(unittest.TestCase):
    """Finding 7: a retry of the same slot gets its own run_id; replay skips the interrupted attempt and still matches."""

    def test_retry_after_a_crash(self):
        c = cfg()
        audit = AuditLog(tmp())
        hold = {pid: [{'text': EMPTY}] * 2 for pid in ('claude', 'gemini', 'chatgpt')}

        class Broken:   # an integrity failure (a quote fetched before the seals) still stops the run, on purpose
            fixture = True

            def get(self, symbol, not_before):
                return dict(scn()['slots'][0]['quotes'][symbol][0], fetched_at='2027-02-08T14:00:00Z')
        st0 = runner.new_state(c)
        with self.assertRaises(decision.SealError):
            slot_run(c, st0, audit, hold, quote_source=Broken())
        tr = FakeTransport(c.participants(), {k: v[1:] for k, v in hold.items()})
        st, _, _ = slot_run(c, st0, audit, None, transport=tr)
        ids = [r['data']['run_id'] for r in audit.of('run_start')]
        self.assertEqual(ids, ['s2-2027-02-08T14:35:00Z', 's2-2027-02-08T14:35:00Z-r2'])
        rp = replay.replay(audit.records)
        self.assertEqual((rp['runs'], rp['matches'], rp['deterministic'], [i['run_id'] for i in rp['incomplete']]),
                         (1, 1, True, ['s2-2027-02-08T14:35:00Z']))

    def test_explicit_duplicate_run_id_is_refused(self):
        c = cfg()
        audit = AuditLog(tmp())
        hold = {pid: [{'text': EMPTY}] * 2 for pid in ('claude', 'gemini', 'chatgpt')}
        st, _, tr = slot_run(c, runner.new_state(c), audit, hold, run_id='R1')
        n = len(audit.records)
        with self.assertRaises(runner.DuplicateRun):
            slot_run(c, st, audit, None, transport=tr, run_id='R1')
        self.assertEqual(len(audit.records), n)


if __name__ == '__main__':
    unittest.main()


# ---- found in the fresh review of the fixed branch (Dec 17); each crashed or passed silently on commit cee85c5 ----

ALL_HOLD = {pid: [{'text': EMPTY}] for pid in ('claude', 'gemini', 'chatgpt')}


class TestNonFiniteProviderNumbers(unittest.TestCase):
    def test_nan_usage_or_cost_becomes_unknown(self):
        class T(FakeTransport):
            def __call__(self, u, h, b, t):
                j = super().__call__(u, h, b, t)
                if 'anthropic' in u:
                    j['usage'] = {'input_tokens': float('nan'), 'output_tokens': True}
                if 'openai' in u:
                    j['usage'] = {'input_tokens': float('inf'), 'output_tokens': -3}
                return j
        c = cfg()
        audit = AuditLog(tmp())
        slot_run(c, runner.new_state(c), audit, None, transport=T(c.participants(), ALL_HOLD))
        calls = {r['data']['participant']: r['data'] for r in audit.of('model_call')}
        self.assertEqual((calls['claude']['tokens_in'], calls['claude']['tokens_out']), (None, None))
        self.assertEqual((calls['chatgpt']['tokens_in'], calls['chatgpt']['tokens_out']), (None, None))
        self.assertTrue(all(c_['ok'] for c_ in calls.values()))

    def test_non_string_reported_model_is_a_miss(self):
        c = cfg()
        p = {x['id']: x for x in c.participants()}['claude']
        with self.assertRaises(participants.ModelMiss) as e:
            participants.ask(p, 's', 'u', lambda *a: {'model': ['claude-opus-5-5'], 'content': [{'type': 'text', 'text': 'x'}]},
                             participants.call_cfg(c), keys={'ANTHROPIC_API_KEY': 'k'})
        self.assertEqual(e.exception.reason, 'bad_reply')


class TestBadFeedQuotes(unittest.TestCase):
    def run_with(self, **bad):
        c = cfg()
        audit = AuditLog(tmp())
        buy = '{"orders": [{"division": "standard", "action": "buy", "symbol": "SPY", "amount": 1000}]}'
        q = dict(scn()['slots'][0]['quotes'])
        q['SPY'] = [dict(q['SPY'][0], **bad)]
        st, _, _ = slot_run(c, runner.new_state(c), audit, {'claude': [{'text': buy}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]},
                            quotes=q)
        return st, audit

    def test_nan_text_negative_or_missing_fields_are_data_misses(self):
        for bad, why in (({'bid': float('nan'), 'ask': float('nan'), 'last': float('nan')}, 'bad_last'),
                         ({'bid': '599.9'}, 'bad_bid'), ({'ask': -1.0}, 'bad_ask'), ({'adv_usd': float('inf')}, 'bad_adv_usd'),
                         ({'last': None, 'bid': None, 'ask': None}, 'no_price'),
                         ({'symbol': 'QQQ'}, 'wrong_symbol'), ({'source': ''}, 'no_class_or_source')):
            st, audit = self.run_with(**bad)
            miss = [r['data'] for r in audit.of('miss') if r['data'].get('reason') == 'bad_quote']
            self.assertEqual([(m['symbol'], m['detail']) for m in miss], [('SPY', why)], bad)
            ref = [r['data'] for r in audit.of('refusal') if r['data']['participant'] == 'claude']
            self.assertEqual((ref[0]['reason'], ref[0]['counted']), ('no_quote', False))
            self.assertEqual(st['books']['claude']['standard']['positions'], {})
            self.assertTrue(replay.replay(audit.records)['deterministic'])


    def test_unreadable_times_and_types(self):
        good = scn()['slots'][0]['quotes']['SPY'][0]
        self.assertIsNone(fills.quote_problem(good, 'SPY'))
        self.assertEqual(fills.quote_problem(dict(good, quote_time='yesterday'), 'SPY'), 'bad_times')
        self.assertEqual(fills.quote_problem({k: v for k, v in good.items() if k != 'fetched_at'}, 'SPY'), 'bad_times')
        self.assertEqual(fills.quote_problem(dict(good, quote_time='2027-02-08T14:35:40'), 'SPY'), 'bad_times')   # no zone
        self.assertEqual(fills.quote_problem(dict(good, volume=True), 'SPY'), 'bad_volume')
        self.assertEqual(fills.quote_problem(['SPY'], 'SPY'), 'wrong_symbol')


class TestCutRunsAreNotAccepted(unittest.TestCase):
    def test_removing_the_standings_of_a_finished_run_is_caught(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        del recs[max(i for i, r in enumerate(recs) if r['type'] == 'standings')]
        prev = '0' * 64
        for i, r in enumerate(recs):
            r['seq'], r['prev'] = i, prev
            r['hash'] = replay.sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
            prev = r['hash']
        with self.assertRaisesRegex(replay.ReplayError, 'but no standings'):
            replay.replay(recs)


# ---- Dec 17, second follow-up: the provisional partial-exit rule cannot go live without the owner; the freeze gate ----

def all_decided_except(key, frozen=True):
    """Every entry decided (TEST values) and frozen, except `key`, which keeps its status from the real config."""
    real = Config.load()
    raw = json.loads(json.dumps(cfg().raw))
    for k, e in raw['entries'].items():
        if k == key:
            raw['entries'][k] = json.loads(json.dumps(real.entries[k]))
            continue
        e['status'] = 'decided'
        if e['value'] is None:
            e['value'] = e.get('options', ['x'])[0]
    raw['frozen'], raw['frozen_at'] = frozen, '2027-01-18T12:00:00Z'
    return Config(raw)


class TestPartialExitNeedsTheOwner(unittest.TestCase):
    KEY = 'liquidity.closing_over_adv'

    def test_shipped_status_is_provisional_and_blocks_live(self):
        real = Config.load()
        self.assertEqual(real.status(self.KEY), 'provisional')
        self.assertIn(self.KEY, real.unresolved())
        rep = readiness_check(real)
        decided = next(i for i in rep['items'] if i['id'] == 'rules_decided')
        self.assertFalse(decided['ok'])
        self.assertIn(self.KEY, decided['detail']['provisional'])

    def test_it_alone_keeps_live_mode_closed(self):
        c = all_decided_except(self.KEY)
        self.assertEqual(c.unresolved(), {self.KEY: 'provisional'})
        self.assertFalse(c.is_final())
        with self.assertRaisesRegex(ConfigNotFinal, self.KEY):
            c.assert_final()
        tr = FakeTransport(c.participants(), {})
        audit = AuditLog(tmp())
        with self.assertRaises(ConfigNotFinal):
            runner.run_checkin(c, runner.new_state(c), '2027-02-08T14:35:00Z', audit, mode='live', transport=tr,
                               quote_source=FixtureQuotes({}), pack=None, clock=FakeClock('2027-02-08T14:35:00Z'))
        self.assertEqual((tr.calls, audit.records), ([], []))

    def test_changing_only_the_value_is_not_a_decision(self):
        c = all_decided_except(self.KEY)
        raw = json.loads(json.dumps(c.raw))
        raw['entries'][self.KEY]['value'] = 'refuse_uncounted'      # value changed, status still provisional
        with self.assertRaises(ConfigNotFinal):
            Config(raw).assert_final()

    def test_a_decision_must_be_one_of_the_listed_options(self):
        c = all_decided_except(self.KEY)
        raw = json.loads(json.dumps(c.raw))
        raw['entries'][self.KEY].update(status='decided', value='sell_everything')
        from s2.config import ConfigError
        with self.assertRaises(ConfigError):
            Config(raw)

    def test_both_options_still_run_in_dry_runs_and_are_recorded(self):
        for v in ('partial_fill', 'refuse_uncounted'):
            c = scenario.load_config({**scn()['config_overrides'], self.KEY: {'value': v, 'status': 'provisional'}})
            self.assertEqual(c.label()['not_final'][self.KEY], 'provisional')
            self.assertEqual(runner.fill_rules(c)['closing_over_adv'], v)


class TestFreezeGate(unittest.TestCase):
    def test_frozen_must_be_a_json_boolean(self):
        from s2.config import ConfigError
        for bad in ('false', 'true', 1, 0, None, 'yes'):
            raw = json.loads(json.dumps(Config.load().raw))
            raw['frozen'] = bad
            with self.assertRaises(ConfigError, msg=repr(bad)):
                Config(raw)

    def test_string_false_can_no_longer_pass_as_frozen(self):
        raw = json.loads(json.dumps(final_cfg().raw))   # every rule decided: before the fix this was is_final() == True
        raw['frozen'] = 'false'
        from s2.config import ConfigError
        with self.assertRaises(ConfigError):
            Config(raw)

    def test_frozen_needs_a_freeze_time(self):
        from s2.config import ConfigError
        raw = json.loads(json.dumps(final_cfg().raw))
        for bad in (None, '', 'Jan 18', '2027-01-18T12:00:00'):   # missing, empty, unreadable, no zone
            raw['frozen_at'] = bad
            with self.assertRaises(ConfigError, msg=repr(bad)):
                Config(raw)
        raw['frozen_at'] = '2027-01-18T12:00:00Z'
        Config(raw).assert_final()

    def test_unfrozen_with_every_rule_decided_is_still_not_final(self):
        raw = json.loads(json.dumps(final_cfg().raw))
        raw['frozen'] = False
        with self.assertRaisesRegex(ConfigNotFinal, 'not frozen'):
            Config(raw).assert_final()


def readiness_check(c):
    from s2 import readiness
    return readiness.check(c, run_dry=False)


# ---- Dec 17, triage of the nine minor findings: technical fixes, and gates for the rules that stay open ----

class TestBudgetForecastIsNeverSilent(unittest.TestCase):
    RECS = [{'type': 'run_start', 'data': {}}, {'type': 'run_end', 'data': {}}] * 3 + \
        [{'type': 'model_call', 'data': {'participant': 'claude', 'ok': True, 'cost_usd': 100.0}}]

    def test_unavailable_forecast_is_reported(self):
        b = observe_budget(Config.load(), self.RECS)          # holiday and Shanghai rules open: no complete schedule
        self.assertEqual(b['projection'], 'unavailable')
        self.assertIn('no decision yet', b['projection_why'])
        self.assertNotIn('keep_ratio', b)

    def test_forecast_uses_completed_runs_only(self):
        recs = self.RECS + [{'type': 'run_start', 'data': {}}]  # the current run has started but has not spent anything yet
        b = observe_budget(cfg(), recs)
        self.assertEqual(b['projection'], 'ok')
        n = b['remaining_slots']
        self.assertAlmostEqual(b['projected_usd'], 100.0 + 100.0 / 3 * n, places=1)


class TestFeedErrorsAndPreflight(unittest.TestCase):
    def test_a_failing_feed_is_a_data_miss_and_the_run_completes(self):
        class Flaky:
            fixture = True

            def __init__(self, inner):
                self.inner = inner

            def get(self, symbol, not_before):
                if symbol == 'SPY':
                    raise RuntimeError('feed down')
                return self.inner.get(symbol, not_before)
        c = cfg()
        audit = AuditLog(tmp())
        s = scn()['slots'][0]
        clock = FakeClock(s['slot'])
        buy = '{"orders": [{"division": "standard", "action": "buy", "symbol": "SPY", "amount": 1000}]}'
        slot_run(c, runner.new_state(c), audit, {'claude': [{'text': buy}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]},
                 quote_source=Flaky(FixtureQuotes(s['quotes'], clock)))
        miss = [r['data'] for r in audit.of('miss') if r['data']['reason'] == 'quote_source_error']
        self.assertEqual([m['symbol'] for m in miss], ['SPY'])
        self.assertEqual(len(audit.of('standings')), 1)
        self.assertTrue(replay.replay(audit.records)['deterministic'])

    def test_open_loss_rule_stops_before_any_record_or_call(self):
        from s2.config import Undecided
        c = scenario.load_config({k: v for k, v in scn()['config_overrides'].items() if k != 'scoring.loss_rule'})
        tr = FakeTransport(c.participants(), ALL_HOLD)
        audit = AuditLog(tmp())
        with self.assertRaises(Undecided):
            slot_run(c, runner.new_state(c), audit, None, transport=tr)
        self.assertEqual((tr.calls, audit.records), ([], []))


class TestReplayComparesEveryLine(unittest.TestCase):
    def test_an_edited_fill_line_is_caught_even_when_standings_match(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        f = next(r for r in recs if r['type'] == 'fill' and r['data']['participant'] == 'claude')
        f['data']['price'] = 1.0
        from s2.tests.helpers import reforge
        rp = replay.replay(reforge(recs))
        self.assertFalse(rp['deterministic'])
        m = rp['mismatches'][0]
        self.assertEqual(m['changes'], [])                     # the standings alone would not have shown it
        self.assertEqual([(e['participant'], e['fields']) for e in m['event_changes']], [('claude', ['price'])])

    def test_corporate_actions_are_recorded_as_such(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        ca = [r['data'] for r in audit.of('corporate_action') if 'participant' in r['data']]
        self.assertTrue(ca)
        self.assertEqual({d['ca_kind'] for d in ca}, {'dividend'})
        self.assertFalse(audit.of('note'))


class TestExactRanks(unittest.TestCase):
    def test_close_scores_are_not_tied(self):
        from s2 import scoring
        rows = [{'id': 'a', 'score': round(4e-7, 6), 'score_exact': 4e-7}, {'id': 'b', 'score': round(1e-7, 6), 'score_exact': 1e-7}]
        self.assertEqual(scoring.rank(rows), {'a': 1, 'b': 2})
        rows[1]['score_exact'] = 4e-7
        self.assertEqual(scoring.rank(rows), {'a': 1, 'b': 1})


class TestOneRefusalCount(unittest.TestCase):
    def test_counted_refusals_equal_the_books_and_invalid_orders_are_listed_apart(self):
        st, _, audit, _ = scenario.run(scn(), tmp())
        from s2 import observe
        up = observe.uptime(audit.records)
        books = {f'{p}:{d}': b['refused_attempts'] for p, bks in st['books'].items() for d, b in bks.items() if b['refused_attempts']}
        self.assertEqual(up['counted_refused_attempts'], books)
        self.assertEqual(up['invalid_orders'], {'claude': 1})
        inv = [r['data'] for r in audit.of('refusal') if r['data']['reason'] == 'invalid_order']
        self.assertEqual([d['counted'] for d in inv], [False])


class TestNoSubstitutionInsideTheSharedPack(unittest.TestCase):
    def test_markers_in_news_stay_as_written(self):
        from s2 import prompt
        title = 'Fund says <<BOOKS>> and <<NAME>> moved'
        pk = build_pack('2027-02-08T14:34:00Z', news=[{'at': '2027-02-08T14:20:00Z', 'title': title, 'source': 'n'}])
        outs = [prompt.render(cfg(), pk, '2027-02-08T14:35:00Z', n, {'strict': {'cash': i}}) for i, n in enumerate(('Claude', 'Gemini'))]
        for _, user, _ in outs:
            self.assertIn(title, user)
        self.assertEqual(outs[0][2]['template_sha'], outs[1][2]['template_sha'])
        self.assertTrue(outs[0][1].startswith('You are Claude.'))
        self.assertEqual(outs[0][1].split('Slot: ', 1)[1], outs[1][1].split('Slot: ', 1)[1])   # shared part byte-identical


class TestShanghaiOpenRuleStaysOpen(unittest.TestCase):
    KEY = 'schedule.shanghai_open_days'

    def at(self, c, day):
        from s2 import schedule
        return [t.strftime('%a %H:%M') for t in schedule.slots_for(c, day) if (t.hour, t.minute) == (1, 35)]

    def test_shipped_rule_is_open_and_needed_only_where_readings_differ(self):
        from s2.config import Undecided
        real = Config.load()
        self.assertEqual((real.status(self.KEY), real.get(self.KEY, need=False)), ('open', None))
        self.assertEqual(self.at(real, '2027-02-09'), ['Wed 01:35'])            # Tue evening: both readings agree
        for day in ('2027-02-12', '2027-02-14'):                               # Friday, Sunday: they differ
            with self.assertRaises(Undecided):
                self.at(real, day)
        self.assertEqual(self.at(real, '2027-02-13'), [])                       # Saturday: neither

    def test_each_option_once_decided(self):
        def with_(v):
            return scenario.load_config({**scn()['config_overrides'], self.KEY: {'value': v, 'status': 'provisional'}})
        a, b = with_('et_weekday_evenings'), with_('sun_to_thu_evenings')
        self.assertEqual((self.at(a, '2027-02-12'), self.at(a, '2027-02-14')), (['Sat 01:35'], []))
        self.assertEqual((self.at(b, '2027-02-12'), self.at(b, '2027-02-14')), ([], ['Mon 01:35']))
        self.assertEqual(self.at(b, '2027-02-15'), ['Tue 01:35'])              # holiday Monday evening: Shanghai opens Tuesday

    def test_it_alone_keeps_live_closed(self):
        c = all_decided_except(self.KEY)
        with self.assertRaisesRegex(ConfigNotFinal, self.KEY):
            c.assert_final()


class TestRetryWaitIsProvisional(unittest.TestCase):
    KEY = 'participants.retry_wait_s'

    def test_shipped_as_provisional_season1_precedent_not_a_decision(self):
        real = Config.load()
        self.assertEqual(real.status(self.KEY), 'provisional')
        self.assertIn('not a Season 2 decision', real.entries[self.KEY]['source'])
        self.assertIn(self.KEY, real.unresolved())

    def test_it_alone_keeps_live_closed_before_any_record_or_call(self):
        c = all_decided_except(self.KEY)
        self.assertEqual(c.unresolved(), {self.KEY: 'provisional'})
        with self.assertRaisesRegex(ConfigNotFinal, self.KEY):
            c.assert_final()
        tr = FakeTransport(c.participants(), {})
        audit = AuditLog(tmp())
        with self.assertRaises(ConfigNotFinal):
            runner.run_checkin(c, runner.new_state(c), '2027-02-08T14:35:00Z', audit, mode='live', transport=participants.urllib_transport,
                               quote_source=FixtureQuotes({}), pack=None, clock=FakeClock('2027-02-08T14:35:00Z'))
        self.assertEqual((tr.calls, audit.records), ([], []))

    def test_wait_comes_before_a_retry_only(self):
        c = cfg()
        p = {x['id']: x for x in c.participants()}['claude']
        slept, calls = [], []

        def tr(u, h, b, t):
            calls.append(len(slept))
            if len(calls) == 1:
                raise participants.TransportError(429)
            return {'model': 'claude-opus-5-5', 'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'ok'}]}
        r = participants.ask(p, 's', 'u', tr, participants.call_cfg(c), keys={'ANTHROPIC_API_KEY': 'k'}, sleep=slept.append)
        self.assertEqual((slept, calls, r['retry_wait_s']), ([15], [0, 1], 15))

    def test_dry_runs_never_sleep(self):
        c = cfg()
        audit = AuditLog(tmp())
        slot_run(c, runner.new_state(c), audit, {'claude': [{'error': 503}, {'text': EMPTY}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]})
        call = next(r['data'] for r in audit.of('model_call') if r['data']['participant'] == 'claude')
        self.assertEqual((call['attempts'], call['retry_wait_s']), (2, 15))


def observe_budget(c, recs):
    from s2 import observe
    return observe.budget_status(c, recs, '2027-02-08T14:35:00Z')


# ---- Dec 17, independent review of origin/main...8d5bad2: each test fails on 8d5bad2 ----

def rechained(recs):
    prev = '0' * 64
    for i, r in enumerate(recs):
        r['seq'], r['prev'] = i, prev
        r['hash'] = replay.sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
        prev = r['hash']
    return recs


class TestOddJsonShapesInOrders(unittest.TestCase):
    def test_parse_never_raises(self):
        odd = ['{"division": ["strict"], "action": "buy", "symbol": "SPY", "amount": 10}',
               '{"division": {"a": 1}, "action": "buy", "symbol": "SPY", "amount": 10}',
               '{"division": "strict", "action": ["buy"], "symbol": "SPY", "amount": 10}',
               '{"division": "strict", "action": "buy", "symbol": "SPY", "amount": 1' + '0' * 400 + '}',
               '{"division": "strict", "action": "sell", "symbol": "SPY", "fraction": 1' + '0' * 400 + '}',
               '{"division": "strict", "action": "buy", "symbol": ["SPY"], "amount": 10}']
        for o in odd:
            orders, rej, _ = decision.parse('{"orders": [' + o + ']}', cfg())
            self.assertEqual((orders, len(rej)), ([], 1), o[:60])

    def test_the_check_in_completes_for_everyone(self):
        bad = '{"orders": [{"division": ["strict"], "action": "buy", "symbol": "SPY", "amount": 10},' \
              '{"division": "strict", "action": "buy", "symbol": "SPY", "amount": 1' + '0' * 400 + '}]}'
        c = cfg()
        audit = AuditLog(tmp())
        slot_run(c, runner.new_state(c), audit, {'claude': [{'text': bad}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]})
        self.assertEqual(len(audit.of('standings')), 1)
        self.assertEqual(len([r for r in audit.of('refusal') if r['data']['reason'] == 'invalid_order']), 2)


class TestBilledMissesAreBudgeted(unittest.TestCase):
    def test_truncated_and_mismatched_replies_count(self):
        class T(FakeTransport):
            def __call__(self, u, h, b, t):
                j = super().__call__(u, h, b, t)
                if 'anthropic' in u:
                    j['stop_reason'], j['usage'] = 'max_tokens', {'input_tokens': 9000, 'output_tokens': 16000}
                return j
        c = cfg()
        audit = AuditLog(tmp())
        slot_run(c, runner.new_state(c), audit, None, transport=T(c.participants(), ALL_HOLD))
        call = next(r['data'] for r in audit.of('model_call') if r['data']['participant'] == 'claude')
        self.assertEqual((call['ok'], call['reason'], call['responded'], call['tokens_in'], call['tokens_out']),
                         (False, 'truncated', True, 9000, 16000))
        from s2 import observe
        by, unknown = observe.spend(c, audit.records)
        self.assertAlmostEqual(by['claude'], (9000 * 4 + 16000 * 20) / 1e6)
        self.assertEqual(unknown, {'gemini': 1, 'chatgpt': 1})

    def test_no_reply_is_not_billed(self):
        c = cfg()
        audit = AuditLog(tmp())
        slot_run(c, runner.new_state(c), audit, {'claude': [{'error': 503}, {'error': 503}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]})
        call = next(r['data'] for r in audit.of('model_call') if r['data']['participant'] == 'claude')
        self.assertEqual((call['responded'], call['tokens_in']), (False, None))
        from s2 import observe
        self.assertNotIn('claude', observe.spend(c, audit.records)[1])


class TestCorrectionsAreChecked(unittest.TestCase):
    def setUp(self):
        from s2.tests.helpers import scn_with_reviewer
        _, _, self.audit, _ = scenario.run(scn_with_reviewer(), tmp())
        self.q = next(r for r in self.audit.records if r['type'] == 'quote' and r['data']['quote']['symbol'] == 'BTC-USD')['data']['quote']

    def signed(self, ticket, new):
        c = replay.correction(ticket, {'type': 'quote', 'quote_id': self.q['quote_id']}, {'last': 1.0}, 't', reviewer='TEST REVIEWER', signed_off=True)
        c['set'] = new          # written past the helper, as a forged or careless record would be
        self.audit.append('correction', '2027-02-09T00:00:00Z', c)

    def test_bad_corrections_are_rejected_not_applied(self):
        for t, new, _why in (('C-1', {'ask': True, 'bid': True}, 'bad_bid'), ('C-2', {'bid': 'n/a'}, 'bad_bid'),
                            ('C-3', {'symbol': 'NVDA'}, 'changes symbol'), ('C-4', {'fetched_at': '2020-01-01T00:00:00Z'}, 'fetched before the seals')):
            self.signed(t, new)
        rp = replay.replay(self.audit.records)
        self.assertTrue(rp['deterministic'])
        self.assertEqual(rp['corrections_applied'], [])
        self.assertEqual(rp['affected'], [])
        self.assertEqual({r['ticket']: r['why'] for r in rp['rejected_corrections']},
                         {'C-1': 'bad_bid', 'C-2': 'bad_bid', 'C-3': 'changes symbol',
                          'C-4': 'only price and volume data can be corrected, not fetched_at'})

    def test_unmatched_corrections_are_not_listed_as_applied(self):
        self.audit.append('correction', '2027-02-09T00:00:00Z',
                          replay.correction('C-9', {'type': 'quote', 'quote_id': 'f' * 64}, {'last': 1.0}, 't', reviewer='TEST REVIEWER', signed_off=True))
        rp = replay.replay(self.audit.records)
        self.assertEqual((rp['corrections_applied'], rp['unmatched_corrections']), ([], ['C-9']))

    def test_the_helper_refuses_identity_changes(self):
        with self.assertRaises(replay.ReplayError):
            replay.correction('C-0', {'type': 'quote', 'quote_id': 'x'}, {'symbol': 'NVDA'}, 't')


class TestSealLinks(unittest.TestCase):
    def tamper(self, fn):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        fn(recs)
        with self.assertRaises(replay.ReplayError) as e:
            replay.replay(rechained(recs))
        return str(e.exception)

    def test_edited_answer_prompt_or_pack_is_caught(self):
        def reply(recs):
            next(r for r in recs if r['type'] == 'model_call' and r['data'].get('ok'))['data']['reply'] = 'forged words'

        def user(recs):
            next(r for r in recs if r['type'] == 'prompt')['data']['user'] += ' (edited)'

        def pack(recs):
            next(r for r in recs if r['type'] == 'datapack')['data']['pack']['news'][0]['title'] = 'forged'
        self.assertIn('answer does not match', self.tamper(reply))
        self.assertIn('prompt does not match', self.tamper(user))
        self.assertIn('data pack does not match', self.tamper(pack))


class TestEveryQuoteFieldChecked(unittest.TestCase):
    def test_non_finite_extra_field_and_string_flags(self):
        good = scn()['slots'][0]['quotes']['SPY'][0]
        self.assertEqual(fills.quote_problem(dict(good, change_pct=float('nan')), 'SPY'), 'bad_change_pct')
        self.assertEqual(fills.quote_problem(dict(good, delayed='false'), 'SPY'), 'bad_delayed')
        self.assertEqual(fills.quote_problem(dict(good, leveraged='no'), 'SPY'), 'bad_leveraged')
        self.assertEqual(fills.quote_problem(dict(good, extra={'a': 1}), 'SPY'), 'bad_extra')
        self.assertIsNone(fills.quote_problem(dict(good, delayed=False, note='ok'), 'SPY'))

    def test_bad_flag_is_a_data_miss_not_counted_against_the_ai(self):
        c = cfg()
        audit = AuditLog(tmp())
        q = dict(scn()['slots'][0]['quotes'])
        q['SPY'] = [dict(q['SPY'][0], delayed='false', change_pct=float('nan'))]
        buy = '{"orders": [{"division": "standard", "action": "buy", "symbol": "SPY", "amount": 1000}]}'
        st, _, _ = slot_run(c, runner.new_state(c), audit, {'claude': [{'text': buy}], 'gemini': [{'text': EMPTY}], 'chatgpt': [{'text': EMPTY}]}, quotes=q)
        self.assertEqual(st['books']['claude']['standard']['refused_attempts'], 0)
        self.assertEqual(len(audit.of('standings')), 1)
        from s2 import observe
        self.assertEqual(observe.uptime(audit.records)['data_misses_by_symbol'], {'SPY': 1})


class TestCorporateActionsChecked(unittest.TestCase):
    def test_bad_actions_stop_before_any_record(self):
        for ca in ({'symbol': 'SPY', 'kind': 'split', 'amount': 0}, {'symbol': 'SPY', 'kind': 'dividend', 'amount': float('inf')},
                   {'symbol': 'SPY', 'kind': 'dividend', 'amount': True}, {'symbol': 'SPY', 'kind': 'merger', 'amount': 1},
                   {'symbol': 'SPY', 'kind': 'dividend', 'amount': -1}, 'SPY'):
            c = cfg()
            audit = AuditLog(tmp())
            tr = FakeTransport(c.participants(), ALL_HOLD)
            s = scn()['slots'][0]
            with self.assertRaises(ValueError, msg=str(ca)):
                runner.run_checkin(c, runner.new_state(c), s['slot'], audit, mode='dry_run', transport=tr, quote_source=FixtureQuotes({}),
                                   pack=build_pack(s['pack']['as_of']), clock=FakeClock(s['slot']), keys=scenario.DRY_KEYS, corporate_actions=[ca])
            self.assertEqual((tr.calls, audit.records), ([], []))


class TestTimeOnlyMovesForward(unittest.TestCase):
    def test_an_older_slot_is_refused_and_the_same_slot_allowed(self):
        c = cfg()
        audit = AuditLog(tmp())
        hold = {pid: [{'text': EMPTY}] * 3 for pid in ('claude', 'gemini', 'chatgpt')}
        st, _, tr = slot_run(c, runner.new_state(c), audit, hold, 1)
        n = len(audit.records)
        with self.assertRaisesRegex(ValueError, 'older than the last completed run'):
            slot_run(c, st, audit, None, 0, transport=tr)
        self.assertEqual(len(audit.records), n)
        with self.assertRaisesRegex(runner.DuplicateRun, 'already has a completed run'):
            slot_run(c, st, audit, None, 1, transport=tr)       # a COMPLETED slot is never run again (Dec 20 review)
        self.assertEqual(len(audit.records), n)

    def test_financing_never_charges_a_day_twice(self):
        c = cfg()
        st = runner.new_state(c)
        st['books']['claude']['standard']['cash'] = -36500.0
        st, _, _ = runner.apply_run(c, st, '2027-02-09T15:00:00Z', [], {})
        st, _, _ = runner.apply_run(c, st, '2027-02-08T15:00:00Z', [], {})   # out of order (apply_run alone does not refuse)
        st, ev, _ = runner.apply_run(c, st, '2027-02-09T16:00:00Z', [], {})
        self.assertEqual([e for e in ev if e['kind'] == 'financing'], [])
        self.assertEqual(st['last_financing_day'], '2027-02-09')


class TestConnectTimeoutIsATimeout(unittest.TestCase):
    def test_wrapped_timeout(self):
        import urllib.error
        with mock.patch.object(urllib.request, 'urlopen', side_effect=urllib.error.URLError(TimeoutError('connect'))):
            with self.assertRaises(participants.TransportError) as e:
                participants.urllib_transport('https://example.invalid', {}, {}, 1)
        self.assertEqual(e.exception.code, 'timeout')


class TestCutAfterCorporateAction(unittest.TestCase):
    def test_a_run_cut_after_its_corporate_action_lines_is_refused(self):
        _, _, audit, _ = scenario.run(scn(), tmp())
        recs = json.loads(json.dumps(audit.records))
        run2 = [r['data']['run_id'] for r in recs if r['type'] == 'run_start'][1]
        first_ca = next(i for i, r in enumerate(recs) if r['type'] == 'corporate_action' and 'participant' in r['data'] and r['data']['run_id'] == run2)
        cut = recs[:first_ca + 1]                               # everything after the first book-level dividend line removed
        with self.assertRaisesRegex(replay.ReplayError, 'but no standings'):
            replay.replay(rechained(cut))
