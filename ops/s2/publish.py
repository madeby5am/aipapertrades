"""T2 'hash published before the fill' and the T4 daily fingerprint: what would be published, built offline.

Both items are proposals in the Nov 1 plan (owner approval pending). WHERE seals are published and WHICH outside
timestamp service anchors the daily fingerprint are open decisions (config: publication.seal_destination,
publication.anchor_service); no real publisher or anchoring exists in this build, so live mode stays closed.

What is here:
- seal_manifest(): a deterministic manifest of one run's seals, bound to the audit chain at the moment of sealing.
- LocalDirPublisher: writes the manifest to a local directory. LOCAL ONLY: not a publication, and its receipt says so.
- daily_digest(): a deterministic fingerprint of one UTC day of the audit record (the file a T4 anchor would cover).
Nothing here is an independently verified timestamp: every time in a manifest, receipt or digest is self-reported by the
runner, and `outside_timestamp` stays None until a real anchoring proof exists and can be verified.
"""
import json
import os

from .canon import canon, sha, utc

NOT_ANCHORED = {'outside_timestamp': None, 'anchored': False,
                'note': 'self-reported times only; not an independently verified timestamp'}


class PublishError(Exception):
    pass


def seal_manifest(run_id, slot_iso, seals, config_sha, pack_sha, audit_head):
    """The exact bytes T2 would publish before any fill. audit_head = hash of the seals_published record, so the manifest
    also fixes every earlier record (prompts, answers, data pack) without revealing them."""
    m = {'kind': 'papertrades-s2-seal-manifest', 'version': 1, 'run_id': run_id, 'slot': slot_iso,
         'seals': dict(sorted(seals.items())), 'config_sha': config_sha, 'pack_sha': pack_sha,
         'audit_head_after_seals': audit_head, **NOT_ANCHORED}
    return m, sha(m)


class LocalDirPublisher:
    """Dry runs and tests only. Writes <dir>/<manifest_sha>.json; never counts as publication for live mode."""
    kind = 'local'

    def __init__(self, directory):
        self.directory = directory

    def __call__(self, manifest, manifest_sha):
        os.makedirs(self.directory, exist_ok=True)
        path = os.path.join(self.directory, manifest_sha + '.json')
        data = canon(manifest)
        if sha(json.loads(data)) != manifest_sha:
            raise PublishError('manifest bytes do not match their hash')
        with open(path, 'w') as f:
            f.write(data)
        return {'kind': self.kind, 'published': False, 'where': 'local directory (not a publication)',
                'ref': os.path.basename(path), 'manifest_sha': manifest_sha, **NOT_ANCHORED}


RECEIPT_KEYS = {'kind', 'published', 'where', 'ref', 'manifest_sha', 'outside_timestamp', 'anchored', 'note'}


def check_receipt(receipt, manifest_sha, live=False):
    """An allowlist, not a denylist: only known keys; it must say explicitly that it is not anchored and carries no outside
    timestamp (no build can verify a proof yet); in live mode it must be a real publication."""
    if not isinstance(receipt, dict) or receipt.get('manifest_sha') != manifest_sha:
        raise PublishError('the publisher returned no receipt for this manifest')
    extra = set(receipt) - RECEIPT_KEYS
    if extra:
        raise PublishError('unknown receipt fields (no unverified claims are recorded): ' + ', '.join(sorted(extra)))
    if 'outside_timestamp' not in receipt or receipt['outside_timestamp'] is not None or receipt.get('anchored', None) is not False:
        raise PublishError('a receipt must say outside_timestamp null and anchored false: no proof can be verified in this build')
    if not isinstance(receipt.get('published'), bool) or not isinstance(receipt.get('kind'), str):
        raise PublishError('a receipt needs kind (text) and published (true/false)')
    if live and (receipt['published'] is not True or receipt['kind'] in ('none', 'local')):
        raise PublishError('live mode needs a real publication receipt')
    return receipt


def daily_digest(records, day):
    """Deterministic fingerprint of one UTC day: every run that started that day, its seal manifest, its standings hash,
    and the audit chain head after the day's last record. Same record, same bytes."""
    day = str(day)
    from . import replay   # imported here: replay imports the runner, which imports this module
    rp = replay.replay(records, use_corrections=False)   # raises on a broken chain, a bad seal, manifest or quote
    if not rp['deterministic']:
        raise PublishError('the record does not replay exactly; no digest is made for it')
    runs, last = [], None
    for r in records:
        if utc(r['at']).date().isoformat() != day:
            continue
        last = r
        d = r['data'] if isinstance(r['data'], dict) else {}
        if r['type'] == 'run_start':
            runs.append({'run_id': d['run_id'], 'slot': d['slot'], 'manifest_sha': None, 'standings_sha': None})
        elif runs and d.get('run_id') == runs[-1]['run_id']:
            if r['type'] == 'seal_manifest':
                runs[-1]['manifest_sha'] = d['manifest_sha']
            elif r['type'] == 'standings':
                runs[-1]['standings_sha'] = d['sha']
    if last is None:
        raise PublishError(f'no records on {day}')
    dg = {'kind': 'papertrades-s2-daily-digest', 'version': 1, 'day': day, 'runs': runs, 'records_through_seq': last['seq'],
          'audit_head': last['hash'], **NOT_ANCHORED}
    return dg, sha(dg)
