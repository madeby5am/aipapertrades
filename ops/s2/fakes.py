"""Offline stand-ins for the network: a fake model transport (provider-shaped replies), fixture quotes and a fake clock.
Used by the dry run and the tests. Nothing here can reach the internet or spend money."""
import json
from datetime import timedelta

from .canon import utc
from .participants import TransportError


class FakeClock:
    def __init__(self, t, step_s=0.05):
        self.t, self.step = utc(t), timedelta(seconds=step_s)

    def __call__(self):
        self.t += self.step
        return self.t

    def advance_to(self, t):
        t = utc(t)
        if t > self.t:
            self.t = t


def provider_reply(provider, model, text, tokens_in=1000, tokens_out=200, cost=None):
    if provider == 'anthropic':
        return {'model': model, 'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': text}],
                'usage': {'input_tokens': tokens_in, 'output_tokens': tokens_out}}
    if provider == 'openai':
        return {'model': model, 'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}],
                'usage': {'input_tokens': tokens_in, 'output_tokens': tokens_out}}
    if provider == 'openrouter':
        return {'model': model, 'choices': [{'message': {'content': text}}],
                'usage': {'prompt_tokens': tokens_in, 'completion_tokens': tokens_out, 'cost': cost}}
    if provider == 'gemini':
        return {'modelVersion': model, 'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': text}]}}],
                'usageMetadata': {'promptTokenCount': tokens_in, 'candidatesTokenCount': tokens_out}}
    raise ValueError(provider)


class FakeTransport:
    """script: {participant_id: [step, ...]} consumed in order; a step is
    {'text': ..., 'model': optional reported model, 'error': optional HTTP code or 'timeout', 'tokens_in', 'tokens_out', 'cost'}."""
    def __init__(self, participants, script):
        self.by_model = {p['model_id']: p for p in participants if p.get('model_id')}
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        model = body.get('model') or url.split('/models/')[1].split(':')[0]
        p = self.by_model[model]
        self.calls.append({'participant': p['id'], 'model': model, 'url': url, 'body': json.loads(json.dumps(body))})
        steps = self.script.get(p['id']) or []
        if not steps:
            raise TransportError(503, 'no scripted reply')
        s = steps.pop(0)
        if s.get('error') is not None:
            raise TransportError(s['error'], 'scripted')
        return provider_reply(p['provider'], s.get('model', model), s['text'], s.get('tokens_in', 1000), s.get('tokens_out', 200), s.get('cost'))


class FixtureQuotes:
    """{symbol: [quote, ...]}; get() returns the first quote stamped after not_before (the first live quote after the decision)."""
    fixture = True

    def __init__(self, quotes, clock=None):
        self.q = {s: sorted(v, key=lambda x: utc(x['quote_time'])) for s, v in quotes.items()}
        self.clock = clock

    def get(self, symbol, not_before):
        for q in self.q.get(symbol, []):
            if utc(q['quote_time']) > utc(not_before):
                if self.clock:
                    self.clock.advance_to(q['fetched_at'])
                return dict(q)
        return None
