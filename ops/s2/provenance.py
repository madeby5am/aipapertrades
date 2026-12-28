"""Which code and runtime produced a run: recorded in every run_start, so a replay that disagrees can be traced.

code_fingerprint() is a SHA-256 over the runner's own source files (ops/s2/*.py, not the tests) and its prompt files,
by relative path and content. The rules (config) and the data pack are recorded separately in each run.
Reported, never used to pass or fail a run: whether live code must equal an approved fingerprint is an open decision.
"""
import hashlib
import os
import platform
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def code_files():
    out = sorted(os.path.join(HERE, n) for n in os.listdir(HERE) if n.endswith('.py'))
    pdir = os.path.join(HERE, 'prompts')
    out += sorted(os.path.join(pdir, n) for n in os.listdir(pdir))
    return out


def code_fingerprint():
    h = hashlib.sha256()
    for p in code_files():
        with open(p, 'rb') as f:
            body = f.read()
        h.update(os.path.relpath(p, HERE).replace(os.sep, '/').encode() + b'\0' + hashlib.sha256(body).hexdigest().encode() + b'\n')
    return h.hexdigest()


def runner_info():
    return {'code_sha': code_fingerprint(), 'python': platform.python_version(), 'implementation': platform.python_implementation(),
            'platform': sys.platform}
