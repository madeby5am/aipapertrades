"""Durable audit record: an append-only, hash-chained JSON-lines file (T2, T4, T6).

Every record: {seq, type, at, data, prev, hash}; hash = sha256(canon of the other five fields). Changing, removing or
reordering any line breaks verify(). Corrections never edit a line: they are new 'correction' records (see replay.py).
"""
import contextlib
import json
import os

from .canon import canon, iso, sha

TYPES = {'run_start', 'config', 'datapack', 'prompt', 'model_call', 'miss', 'decision_sealed', 'seals_published', 'quote',
         'seal_manifest', 'fill', 'refusal', 'financing', 'corporate_action', 'standings', 'budget', 'correction', 'run_end', 'note'}
GENESIS = '0' * 64


class AuditError(Exception):
    pass


class AuditBusy(AuditError):
    """Another writer holds the record's lock: this one does not read or write it."""


def _last_line(path):
    """The last non-empty line of the file, read from the end (cheap for a large record), or None."""
    with open(path, 'rb') as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        pos, buf = end, b''
        while pos > 0:
            step = min(8192, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            if buf.rstrip(b'\n').count(b'\n') >= 1:
                break
        lines = [x for x in buf.split(b'\n') if x.strip()]
        return lines[-1].decode() if lines else None


@contextlib.contextmanager
def exclusive(path):
    """One writer at a time for a whole check-in: an OS lock on <path>.lock, released when the block ends (also on errors
    or a crash, since the OS drops the lock with the process). A second writer is refused at once, never queued."""
    try:
        import fcntl
    except ImportError:   # no OS lock on this platform: refuse rather than write unprotected
        raise AuditBusy('no file lock available on this platform; refusing to write the record') from None
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path + '.lock', 'a') as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AuditBusy(f'{path} is being written by another check-in') from None
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def inspect(path):
    """Read-only diagnosis of a record file: {'status': ok | missing | truncated_tail | broken, ...}. Changes nothing."""
    if not os.path.exists(path):
        return {'status': 'missing', 'path': path}
    with open(path, 'rb') as f:
        raw = f.read()
    lines = raw.split(b'\n')
    tail = lines[-1]                       # bytes after the final newline: empty unless the last write was cut off
    recs = []
    for i, line in enumerate(lines[:-1]):
        if not line.strip():
            continue
        try:
            recs.append(json.loads(line))
        except ValueError:
            return {'status': 'broken', 'path': path, 'detail': f'line {i + 1} is not JSON', 'records': len(recs)}
    try:
        verify(recs)
    except AuditError as e:
        return {'status': 'broken', 'path': path, 'detail': str(e), 'records': len(recs)}
    out = {'path': path, 'records': len(recs), 'head': recs[-1]['hash'] if recs else GENESIS, 'bytes': len(raw)}
    if tail.strip():   # an unfinished last write (cut off before its newline): never trusted, even if it parses
        return {**out, 'status': 'truncated_tail', 'tail_bytes': len(tail)}
    return {**out, 'status': 'ok'}


def recover_copy(path, out_path):
    """Explicit operator command, never run automatically. The ORIGINAL is never changed: it stays byte for byte as
    evidence. Only when inspect() finds exactly one unfinished last write ('truncated_tail') does this write a NEW file,
    out_path, holding the complete, verified records before it. Refused in every other case, or if out_path exists.
    Returns both files' states and sizes so the operator can record what was done."""
    before = inspect(path)
    if before['status'] != 'truncated_tail':
        raise AuditError(f'refused: recovery only handles an unfinished last write; status is {before["status"]}')
    if os.path.exists(out_path) or os.path.abspath(out_path) == os.path.abspath(path):
        raise AuditError(f'refused: {out_path} exists or is the original; choose a new path')
    with exclusive(path):                  # no writer may append while the copy is taken
        with open(path, 'rb') as f:
            raw = f.read()
        keep = raw[:raw.rfind(b'\n') + 1]
        with open(out_path, 'xb') as f:   # 'x': never overwrite
            f.write(keep)
            f.flush()
            os.fsync(f.fileno())
    after = inspect(out_path)
    if after['status'] != 'ok' or after['head'] != before['head']:
        raise AuditError(f'refused: the recovered copy does not verify: {after}')
    with open(path, 'rb') as f:
        unchanged = f.read() == raw
    return {'original': {**inspect(path), 'unchanged': unchanged, 'sha256': sha(raw)}, 'recovered': after,
            'dropped_tail_bytes': before['tail_bytes']}


class AuditLog:
    def __init__(self, path):
        self.path = path
        self.records = []
        if os.path.exists(path):
            st = inspect(path)
            if st['status'] != 'ok':   # a cut-off or broken record is never written to or read as complete
                raise AuditError(f'{path}: record is {st["status"]} ({st.get("detail", "")}); run `cli.py audit-inspect` '
                                 'and, for an unfinished last write only, `cli.py audit-recover` into a new file')
            with open(path) as f:
                self.records = [json.loads(line) for line in f if line.strip()]
            verify(self.records)

    @property
    def head(self):
        return self.records[-1]['hash'] if self.records else GENESIS

    def append(self, type_, at, data):
        return self.append_batch([(type_, at, data)])[-1]

    def append_batch(self, items):
        """Append several records as ONE write (then one sync). A run's result (its fills, standings and run_end) is
        committed this way: if the process is killed, the file holds all of those lines or none of them. Only a torn
        write (power loss, a full disk) can leave part of a batch; that state is diagnosed, never repaired silently."""
        for type_, _, _ in items:
            if type_ not in TYPES:
                raise AuditError(f'unknown record type {type_}')
        if os.path.exists(self.path):   # the file must still end where this writer left it (catches a second writer)
            last = _last_line(self.path)
            disk_head = json.loads(last)['hash'] if last else GENESIS
            if disk_head != self.head:
                raise AuditError('the record changed under this writer (another writer?); nothing was appended')
        lines, head, seq = [], self.head, len(self.records)
        for type_, at, data in items:
            rec = {'seq': seq, 'type': type_, 'at': iso(at), 'data': data, 'prev': head}
            rec['hash'] = sha(rec)
            lines.append(canon(rec))        # every line is built (and so validated) before anything is written
            head, seq = rec['hash'], seq + 1
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        blob = ('\n'.join(lines) + '\n').encode()
        with open(self.path, 'ab', buffering=0) as f:   # unbuffered: one write call for the whole batch, then synced
            view = memoryview(blob)
            while view:
                view = view[f.write(view):]
            os.fsync(f.fileno())
        new = [json.loads(x) for x in lines]
        self.records.extend(new)
        return new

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
