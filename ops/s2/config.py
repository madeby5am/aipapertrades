"""Season 2 rules as code, with an explicit status on every entry, and fail-closed checks.

Statuses: decided (owner) > agreed (three AIs, owner/freeze pending) > provisional (build default) > open (no decision).
Live mode needs every entry decided and the file frozen. Dry runs and tests may use anything, but every output they make
carries the list of entries that are not final (see unresolved()).
"""
import copy
import json
import os

from .canon import sha

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(HERE, 'config', 'season2.json')
STATUSES = ('decided', 'agreed', 'provisional', 'open')


class ConfigError(Exception):
    pass


class ConfigNotFinal(ConfigError):
    """Raised when live use is attempted with rules that are not all decided and frozen."""


class Undecided(ConfigError):
    """Raised when code needs a value that has none yet (status open, value null)."""


class Config:
    def __init__(self, raw, path=None):
        self.raw = raw
        self.path = path
        ents = raw.get('entries')
        if not isinstance(ents, dict) or not ents:
            raise ConfigError('config has no entries')
        for k, e in ents.items():
            if not isinstance(e, dict) or 'value' not in e or e.get('status') not in STATUSES:
                raise ConfigError(f'entry {k}: needs value and a status in {STATUSES}')
            if e['status'] in ('decided', 'agreed') and e['value'] is None:
                raise ConfigError(f'entry {k}: {e["status"]} but has no value')
            if 'options' in e and e['value'] is not None and e['value'] not in e['options']:
                raise ConfigError(f'entry {k}: value {e["value"]!r} is not one of {e["options"]}')
        self.entries = ents
        self.sha = sha(raw)

    @classmethod
    def load(cls, path=DEFAULT):
        with open(path) as f:
            return cls(json.load(f), path)

    def status(self, key):
        return self.entries[key]['status']

    def get(self, key, need=True):
        """The value; with need=True a missing value (open) raises Undecided instead of silently defaulting."""
        if key not in self.entries:
            raise ConfigError(f'unknown rule {key}')
        v = self.entries[key]['value']
        if v is None and need:
            raise Undecided(f'{key} has no decision yet ({self.entries[key].get("source", "")})')
        return copy.deepcopy(v)

    def unresolved(self):
        """Every entry that is not decided by the owner, with its status: what a dry run's output must be labelled with."""
        return {k: e['status'] for k, e in sorted(self.entries.items()) if e['status'] != 'decided'}

    def is_final(self):
        return bool(self.raw.get('frozen')) and not self.unresolved()

    def assert_final(self):
        if not self.raw.get('frozen'):
            raise ConfigNotFinal('rules are not frozen (frozen=false)')
        bad = self.unresolved()
        if bad:
            raise ConfigNotFinal(f'{len(bad)} rule(s) not decided: ' + ', '.join(f'{k}={v}' for k, v in bad.items()))

    def participants(self):
        ps = self.get('participants')
        ids = [p['id'] for p in ps]
        if len(set(ids)) != len(ids):
            raise ConfigError('duplicate participant id')
        return ps

    def label(self):
        return {'rules_version': self.raw.get('rules_version'), 'config_sha': self.sha, 'frozen': bool(self.raw.get('frozen')),
                'final': self.is_final(), 'not_final': self.unresolved()}
