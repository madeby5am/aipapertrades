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


REVIEWER = 'TEST REVIEWER'


def scn_with_reviewer():
    """The golden scenario with a reviewer named in its rules: a TEST value, so that signed corrections can be applied."""
    s = scn()
    s['config_overrides']['corrections.reviewer'] = {'value': REVIEWER, 'status': 'decided', 'source': 'TEST fixture'}
    return s


def cfg(extra=None):
    o = dict(SCN['config_overrides'])
    o.update(extra or {})
    return scenario.load_config(o)


def tmp():
    d = tempfile.mkdtemp(prefix='s2test-')
    return os.path.join(d, 'audit.jsonl')


def reforge(recs):
    """Re-hash an edited record the way a careful forger would: the chain AND every seal manifest (which binds the chain at
    the seals). Used by tamper tests so that the deeper replay checks are reached; tests of the manifest check itself use a
    plain re-hash."""
    from s2 import publish
    from s2.canon import sha
    prev, pub = '0' * 64, {}
    for i, r in enumerate(recs):
        r['seq'], r['prev'] = i, prev
        if r['type'] == 'seal_manifest':
            m = r['data']['manifest']
            nm, ns = publish.seal_manifest(m['run_id'], m['slot'], m['seals'], m['config_sha'], m['pack_sha'], pub[r['data']['run_id']])
            r['data']['manifest'], r['data']['manifest_sha'] = nm, ns
            r['data']['receipt']['manifest_sha'] = ns
        r['hash'] = sha({k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')})
        prev = r['hash']
        if r['type'] == 'seals_published':
            pub[r['data']['run_id']] = r['hash']
    return recs
