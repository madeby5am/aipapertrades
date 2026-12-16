import copy
import os
import sys
import tempfile

OPS = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if OPS not in sys.path:
    sys.path.insert(0, OPS)

from s2 import scenario  # noqa: E402

SCN = scenario.load(scenario.fixture('scenario_basic.json'))


def scn():
    return copy.deepcopy(SCN)


def cfg(extra=None):
    o = dict(SCN['config_overrides'])
    o.update(extra or {})
    return scenario.load_config(o)


def tmp():
    d = tempfile.mkdtemp(prefix='s2test-')
    return os.path.join(d, 'audit.jsonl')
