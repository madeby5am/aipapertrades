"""Durable audit record: an append-only, hash-chained JSON-lines file (T2, T4, T6).

Every record: {seq, type, at, data, prev, hash}; hash = sha256(canon of the other five fields). Changing, removing or
reordering any line breaks verify(). Corrections never edit a line: they are new 'correction' records (see replay.py).
"""
import json
import os

from .canon import canon, iso, sha

TYPES = {'run_start', 'config', 'datapack', 'prompt', 'model_call', 'miss', 'decision_sealed', 'seals_published', 'quote',
         'seal_manifest', 'fill', 'refusal', 'financing', 'corporate_action', 'standings', 'budget', 'correction', 'run_end', 'note'}
GENESIS = '0' * 64


class AuditError(Exception):
    pass


class AuditLog:
    def __init__(self, path):
        self.path = path
        self.records = []
        if os.path.exists(path):
            with open(path) as f:
                self.records = [json.loads(line) for line in f if line.strip()]
            verify(self.records)

    @property
    def head(self):
        return self.records[-1]['hash'] if self.records else GENESIS

    def append(self, type_, at, data):
        if type_ not in TYPES:
            raise AuditError(f'unknown record type {type_}')
        rec = {'seq': len(self.records), 'type': type_, 'at': iso(at), 'data': data, 'prev': self.head}
        rec['hash'] = sha(rec)
        line = canon(rec)
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.path, 'a') as f:   # append only, flushed and synced at once: a crash loses at most the record being written
            f.write(line + '\n')
            f.flush()
            os.fsync(f.fileno())
        self.records.append(json.loads(line))
        return self.records[-1]

    def of(self, type_, run_id=None):
        return [r for r in self.records if r['type'] == type_ and (run_id is None or r['data'].get('run_id') == run_id)]


def verify(records):
    prev = GENESIS
    for i, r in enumerate(records):
        body = {k: r[k] for k in ('seq', 'type', 'at', 'data', 'prev')}
        if r['seq'] != i or r['prev'] != prev or sha(body) != r['hash']:
            raise AuditError(f'audit chain broken at record {i}')
        prev = r['hash']
    return prev
