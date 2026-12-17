"""One calling path for every AI (T1, T3): explicit pinned model IDs, the same prompt, the same output cap, and NO silent
model fallback. A reply from any model other than the pinned one is a miss, never a trade. Retries use the same model only.

Network use is injected: `transport(url, headers, body, timeout) -> dict` raises TransportError. Tests and dry runs pass a fake;
urllib_transport() is the only real one and the runner gives it out only in live mode. API keys are read from the environment
at call time, never logged, never stored in the audit record.
"""
import http.client
import json
import os
import time
import urllib.error
import urllib.request


class TransportError(Exception):
    def __init__(self, code, msg=''):
        super().__init__(f'{code} {msg}'.strip())
        self.code = code


class ModelMiss(Exception):
    """A failed check-in for one AI, with a reason code that is counted publicly (uptime) and never hidden."""
    def __init__(self, reason, detail='', reported_model=None):
        super().__init__(f'{reason}: {detail}')
        self.reason, self.detail, self.reported_model = reason, detail, reported_model
        self.responded, self.usage = False, {'tokens_in': None, 'tokens_out': None, 'cost_usd': None}


RETRYABLE = {429, 500, 502, 503, 504, 529, 'timeout'}


def _usage(j):
    """Best-effort usage from any provider's reply body, also when the reply is otherwise unusable (it is billed anyway)."""
    if not isinstance(j, dict):
        return {'tokens_in': None, 'tokens_out': None, 'cost_usd': None}
    u = j.get('usage') if isinstance(j.get('usage'), dict) else {}
    g = j.get('usageMetadata') if isinstance(j.get('usageMetadata'), dict) else {}
    pick = lambda *vals: next((_finite(v) for v in vals if _finite(v) is not None), None)  # noqa: E731
    return {'tokens_in': pick(u.get('input_tokens'), u.get('prompt_tokens'), g.get('promptTokenCount')),
            'tokens_out': pick(u.get('output_tokens'), u.get('completion_tokens'), g.get('candidatesTokenCount')),
            'cost_usd': pick(u.get('cost'))}


def _finite(v):
    """A provider-reported count or cost we can record: a finite, non-negative number; anything else becomes None (unknown)."""
    import math
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 else None


def urllib_transport(url, headers, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={**headers, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise TransportError(e.code, e.reason) from None
    except TimeoutError:
        raise TransportError('timeout') from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):   # a connect timeout arrives wrapped in URLError: retry it like any timeout
            raise TransportError('timeout') from None
        raise TransportError('network', str(e.reason)) from None
    except (http.client.HTTPException, ConnectionError, OSError) as e:   # e.g. RemoteDisconnected, ConnectionResetError
        raise TransportError('network', type(e).__name__) from None
    except (ValueError, UnicodeDecodeError) as e:                         # body was not JSON
        raise TransportError('bad_body', type(e).__name__) from None


# ---- request builders and reply readers, one per provider; each returns (url, headers, body) / Reply dict ----

def _anthropic(p, system, user, key, cfg):
    body = {'model': p['model_id'], 'max_tokens': cfg['max_output_tokens'], 'system': system,
            'messages': [{'role': 'user', 'content': user}], **cfg['reasoning'].get('anthropic', {})}
    # Deliberately no server-side `fallbacks`: Season 2 forbids answering with another model (a refusal is a miss instead).
    return 'https://api.anthropic.com/v1/messages', {'x-api-key': key, 'anthropic-version': '2023-06-01'}, body


def _anthropic_read(j):
    if j.get('stop_reason') == 'refusal':
        raise ModelMiss('refusal', str((j.get('stop_details') or {}).get('category')), j.get('model'))
    if j.get('stop_reason') == 'max_tokens':
        raise ModelMiss('truncated', 'max_tokens', j.get('model'))
    text = ''.join(b.get('text', '') for b in j.get('content', []) if b.get('type') == 'text')
    u = j.get('usage') or {}
    return {'text': text, 'reported_model': j.get('model'), 'tokens_in': u.get('input_tokens'), 'tokens_out': u.get('output_tokens'),
            'cost_usd': None}


def _openai(p, system, user, key, cfg):
    body = {'model': p['model_id'], 'instructions': system, 'input': user, 'max_output_tokens': cfg['max_output_tokens'],
            **cfg['reasoning'].get('openai', {})}
    return 'https://api.openai.com/v1/responses', {'Authorization': f'Bearer {key}'}, body


def _openai_read(j):
    if j.get('status') == 'incomplete':
        raise ModelMiss('truncated', str(j.get('incomplete_details')), j.get('model'))
    out = []
    for item in j.get('output', []):
        for c in item.get('content', []) or []:
            if c.get('type') == 'output_text':
                out.append(c['text'])
            elif c.get('type') == 'refusal':
                raise ModelMiss('refusal', c.get('refusal', '')[:200], j.get('model'))
    u = j.get('usage') or {}
    return {'text': '\n'.join(out), 'reported_model': j.get('model'), 'tokens_in': u.get('input_tokens'),
            'tokens_out': u.get('output_tokens'), 'cost_usd': None}


def _openrouter(p, system, user, key, cfg):
    body = {'model': p['model_id'], 'max_tokens': cfg['max_output_tokens'],
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}
    # no 'models' list: OpenRouter's model fallback is never used
    return 'https://openrouter.ai/api/v1/chat/completions', {'Authorization': f'Bearer {key}'}, body


def _openrouter_read(j):
    msg = j['choices'][0]['message']
    if msg.get('refusal'):
        raise ModelMiss('refusal', str(msg['refusal'])[:200], j.get('model'))
    u = j.get('usage') or {}
    return {'text': msg.get('content') or '', 'reported_model': j.get('model'), 'tokens_in': u.get('prompt_tokens'),
            'tokens_out': u.get('completion_tokens'), 'cost_usd': u.get('cost')}


def _gemini(p, system, user, key, cfg):
    body = {'systemInstruction': {'parts': [{'text': system}]}, 'contents': [{'role': 'user', 'parts': [{'text': user}]}],
            'generationConfig': {'maxOutputTokens': cfg['max_output_tokens'], **cfg['reasoning'].get('gemini', {})}}
    return (f'https://generativelanguage.googleapis.com/v1beta/models/{p["model_id"]}:generateContent',
            {'x-goog-api-key': key}, body)


def _gemini_read(j):
    cands = j.get('candidates') or []
    if not cands:
        raise ModelMiss('refusal', str((j.get('promptFeedback') or {}).get('blockReason')), j.get('modelVersion'))
    c = cands[0]
    if c.get('finishReason') not in (None, 'STOP'):
        raise ModelMiss('truncated' if c.get('finishReason') == 'MAX_TOKENS' else 'refusal', str(c.get('finishReason')), j.get('modelVersion'))
    u = j.get('usageMetadata') or {}
    return {'text': ''.join(x.get('text', '') for x in (c.get('content') or {}).get('parts', [])), 'reported_model': j.get('modelVersion'),
            'tokens_in': u.get('promptTokenCount'), 'tokens_out': u.get('candidatesTokenCount'), 'cost_usd': None}


PROVIDERS = {'anthropic': (_anthropic, _anthropic_read), 'openai': (_openai, _openai_read),
             'openrouter': (_openrouter, _openrouter_read), 'gemini': (_gemini, _gemini_read)}


def call_cfg(cfg):
    return {'max_output_tokens': cfg.get('participants.max_output_tokens'), 'reasoning': cfg.get('participants.reasoning', need=False) or {},
            'timeout': cfg.get('participants.model_timeout_s'), 'retries': cfg.get('participants.retries_same_model'),
            'retry_wait': cfg.get('participants.retry_wait_s')}


def check_pinned(p):
    if not p.get('model_id'):
        raise ModelMiss('unpinned', f'{p["id"]} has no pinned model ID')
    if p.get('provider') not in PROVIDERS:
        raise ModelMiss('bad_provider', str(p.get('provider')))


def reported_ok(p, reported):
    return reported is not None and (reported == p['model_id'] or reported in (p.get('accept_reported') or []))


def ask(p, system, user, transport, cc, keys=None, clock=time.monotonic, sleep=time.sleep):
    """One check-in call for participant p. Returns a Reply dict with attempts and latency, or raises ModelMiss.
    The pinned model is the only model ever named in a request."""
    check_pinned(p)
    key = (keys or os.environ).get(p['key_env']) if p.get('key_env') else None
    if not key:
        raise ModelMiss('no_key', p.get('key_env', ''))
    build, read = PROVIDERS[p['provider']]
    url, hdr, body = build(p, system, user, key, cc)
    if body.get('model', p['model_id']) != p['model_id'] or p['model_id'] not in url + json.dumps(body):
        raise ModelMiss('bad_request', 'request does not name the pinned model')
    attempts, t0, last, waited = 0, clock(), None, 0.0
    for _ in range(1 + max(0, int(cc["retries"]))):
        if attempts:   # a retry of the SAME model waits first (a rate-limited provider usually refuses an instant retry)
            sleep(cc.get('retry_wait') or 0)
            waited += cc.get('retry_wait') or 0
        attempts += 1
        try:
            j = transport(url, hdr, body, cc['timeout'])
        except TransportError as e:
            last = e
            if e.code in RETRYABLE:
                continue
            raise ModelMiss('http_error', str(e.code)) from None
        except Exception as e:   # any other failure of the transport is one AI's miss, never the whole check-in
            raise ModelMiss('network', type(e).__name__) from None
        try:   # from here on the provider answered: any miss still carries the usage it billed
            try:
                if not isinstance(j, dict):
                    raise TypeError('reply is not a JSON object')
                r = read(j)
                if not isinstance(r.get('text'), str):
                    raise TypeError('reply text is not a string')
            except ModelMiss:
                raise
            except Exception as e:   # malformed reply (error body with HTTP 200, missing fields): a miss with a reason
                raise ModelMiss('bad_reply', f'{type(e).__name__}: {str(e)[:200]}') from None
            r['tokens_in'], r['tokens_out'], r['cost_usd'] = _finite(r.get('tokens_in')), _finite(r.get('tokens_out')), _finite(r.get('cost_usd'))
            if r['reported_model'] is not None and not isinstance(r['reported_model'], str):
                raise ModelMiss('bad_reply', 'reported model is not a string')
            if not reported_ok(p, r['reported_model']):
                raise ModelMiss('model_mismatch', f'asked {p["model_id"]}, answered by {r["reported_model"]}', r['reported_model'])
        except ModelMiss as m:
            m.responded, m.usage = True, _usage(j)
            m.attempts, m.retry_wait_s = attempts, waited
            raise
        r.update(attempts=attempts, latency_s=round(clock() - t0, 3), retry_wait_s=waited)
        return r
    raise ModelMiss('timeout' if last and last.code == 'timeout' else 'http_error', f'{last} after {attempts} attempt(s)')
