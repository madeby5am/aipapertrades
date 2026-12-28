"""Scenario files for dry runs and golden tests: config overrides on top of config/season2.json, the slots, each slot's
data pack, each AI's scripted replies, the quotes and corporate actions. Everything offline."""
import copy
import json
import os

from . import runner
from .audit import AuditLog
from .canon import utc
from .config import DEFAULT, Config
from .datapack import build_pack
from .fakes import FakeClock, FakeTransport, FixtureQuotes

DRY_KEYS = {'ANTHROPIC_API_KEY': 'dry-run', 'GEMINI_API_KEY': 'dry-run', 'OPENAI_API_KEY': 'dry-run', 'OPENROUTER_API_KEY': 'dry-run'}


def load_config(overrides=None, base=DEFAULT):
    with open(base) as f:
        raw = json.load(f)
    raw = copy.deepcopy(raw)
    for k, e in (overrides or {}).items():
        raw['entries'][k] = {**raw['entries'].get(k, {}), **e}
    return Config(raw, base)


def run(scn, audit_path, state=None):
    """Run every slot of a scenario dict in dry-run mode. Returns (state, [standings], audit, transport)."""
    cfg = load_config(scn.get('config_overrides'))
    state = state or runner.new_state(cfg, scn.get('own_limits'))
    audit = AuditLog(audit_path)
    transport = FakeTransport(cfg.participants(), scn['replies'])
    out = []
    for slot in scn['slots']:
        t = slot['slot']
        clock = FakeClock(utc(t))
        p = slot['pack']
        pack = build_pack(p['as_of'], p.get('quotes', []), p.get('news', []), p.get('missing', []), p.get('sources', []))
        quotes = FixtureQuotes(slot.get('quotes', {}), clock)
        state, stand = runner.run_checkin(cfg, state, t, audit, mode='dry_run', transport=transport, quote_source=quotes, pack=pack,
                                          clock=clock, keys=DRY_KEYS, corporate_actions=slot.get('corporate_actions', ()))
        out.append(stand)
    return state, out, audit, transport


def parts_for(scn, transport=None):
    """Dry-run parts for checkin.run_slot: the scenario's pack, quotes and corporate actions for a slot, fake models."""
    cfg = load_config(scn.get('config_overrides'))
    transport = transport or FakeTransport(cfg.participants(), scn['replies'])
    by_slot = {utc(s['slot']): s for s in scn['slots']}

    def parts(slot):
        s = by_slot[utc(slot)]
        clock = FakeClock(utc(s['slot']))
        p = s['pack']
        return {'transport': transport, 'quote_source': FixtureQuotes(s.get('quotes', {}), clock), 'clock': clock, 'keys': DRY_KEYS,
                'pack': build_pack(p['as_of'], p.get('quotes', []), p.get('news', []), p.get('missing', []), p.get('sources', [])),
                'corporate_actions': s.get('corporate_actions', ()), 'own_limits': scn.get('own_limits')}
    return cfg, parts


def load(path):
    with open(path) as f:
        return json.load(f)


def fixture(name):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tests', 'fixtures', name)
