"""Reading an AI's answer, and sealing it before anything is filled (T2).

A sealed decision is a canonical record (orders, model, prompt hash, pack hash, reply hash, time); its SHA-256 is written
to the audit record and published before any post-decision quote is fetched. Fill code takes only a sealed decision and
checks the hash again, so an order cannot be changed, added or back-dated after the seal.
"""
import json
import math
import re

from .canon import iso, sha, utc

ACTIONS = ('buy', 'sell', 'short', 'cover')


class SealError(Exception):
    pass


MAX_AMOUNT = 1e12   # far above any book; anything larger is a malformed answer, not an order


def _num(v):
    """A real, finite JSON number: not a bool (True is an int in Python), not NaN or Infinity (json.loads accepts both),
    and not a huge integer (a 400-digit JSON integer is a Python int that overflows float)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, int):
        return abs(v) <= 10 ** 15
    return math.isfinite(v)


def _json_object(text):
    m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.S)
    cand = [m.group(1)] if m else []
    a, b = text.find('{'), text.rfind('}')
    if a != -1 and b > a:
        cand.append(text[a:b + 1])
    for c in cand:
        try:
            j = json.loads(c)
            if isinstance(j, dict):
                return j
        except ValueError:
            pass
    return None


def parse(text, cfg):
    """-> (orders, rejected, summary) or None if there is no usable JSON answer (a miss)."""
    j = _json_object(text or '')
    if j is None or not isinstance(j.get('orders', None), list):
        return None
    divs = set(cfg.get('divisions'))
    max_orders, max_reason = cfg.get('decisions.max_orders'), cfg.get('decisions.reason_max_chars')
    orders, rejected = [], []
    for i, o in enumerate(j['orders']):   # every order is checked on its own; a bad one never stops the others
        why = None
        if not isinstance(o, dict):
            why = 'not an object'
        elif i >= max_orders:
            why = f'more than {max_orders} orders'
        elif not isinstance(o.get('division'), str) or o['division'] not in divs:
            why = 'unknown division'
        elif not isinstance(o.get('action'), str) or o['action'] not in ACTIONS:
            why = 'unknown action'
        elif not isinstance(o.get('symbol'), str) or not re.fullmatch(r'[A-Z0-9.\-=^]{1,25}', o['symbol'].strip().upper()):
            why = 'bad symbol'
        elif o['action'] in ('buy', 'short') and not (_num(o.get('amount')) and 0 < o['amount'] <= MAX_AMOUNT):
            why = 'buy/short needs a positive, finite amount'
        elif o['action'] in ('sell', 'cover') and not (_num(o.get('fraction')) and 0 < o['fraction'] <= 1):
            why = 'sell/cover needs a fraction in (0, 1]'
        if why:
            # stored as text: a rejected order can hold values (Infinity, NaN) that the canonical record format refuses
            rejected.append({'index': i, 'order_text': json.dumps(o, default=str, sort_keys=True)[:300], 'why': why})
            continue
        n = {'division': o['division'], 'action': o['action'], 'symbol': o['symbol'].strip().upper(),
             'trigger': str(o.get('trigger') or 'none')[:40], 'reason': str(o.get('reason') or '')[:max_reason]}
        if o['action'] in ('buy', 'short'):
            n['amount'] = round(float(o['amount']), 2)
        else:
            n['fraction'] = round(float(o['fraction']), 6)
        orders.append(n)
    return orders, rejected, str(j.get('summary') or '')[:1200]


def seal(run_id, participant, model_id, prompt_meta, pack_hash, reply_text, orders, summary, sealed_at):
    d = {'run_id': run_id, 'participant': participant, 'model_id': model_id, 'prompt_sha': prompt_meta.get('prompt_sha'),
         'pack_sha': pack_hash, 'reply_sha': sha(reply_text or ''), 'orders': orders, 'summary': summary, 'sealed_at': iso(sealed_at)}
    return d, sha(d)


def verify(decision, seal_hash):
    if sha(decision) != seal_hash:
        raise SealError(f'decision of {decision.get("participant")} does not match its seal')
    return utc(decision['sealed_at'])
