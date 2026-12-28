"""The quote-feed CONTRACT any live feed adapter must meet, and what the current rules do with a given feed (offline).

Which feed Season 2 uses is an open owner decision (ops/S2_DECISION_PACKET.md, item 1); nothing here picks one or calls
one. check_source() runs a quote source (an object with get(symbol, not_before)) on given symbols and reports:
- contract problems (any of them means the feed cannot be used): the same checks the runner applies (fills.quote_problem),
  plus timing: a quote must be stamped after not_before, fetched no earlier than its quote time, and not fetched in the
  future (by the caller's clock: a self-reported time, not an outside timestamp);
- capabilities: bid/ask, average daily volume, halt status, borrow availability, option open interest and volume;
- consequences under the CURRENT rules, so a feed decision is made with facts. Example: without borrow data every short
  is refused; without volume every stock/ETF/crypto order is refused while liquidity.on_missing_adv is 'refuse'.
RecordedQuoteSource replays quotes captured to a JSON-lines file, so a real feed's output can be dry-run offline later.
"""
import json

from . import fills
from .canon import utc

CAPABILITIES = ('bid_ask', 'adv_usd', 'halted', 'borrow_available', 'option_liquidity')


def capabilities(q):
    return {'bid_ask': bool(q.get('bid') and q.get('ask') and q['bid'] > 0 and q['ask'] >= q['bid']),
            'adv_usd': q.get('adv_usd') is not None,
            'halted': isinstance(q.get('halted'), bool),
            'borrow_available': isinstance(q.get('borrow_available'), bool),
            'option_liquidity': q.get('asset_class') != 'option' or (q.get('open_interest') is not None and q.get('volume') is not None)}


def consequences(cfg, caps):
    """What the engine does today when a capability is missing on every quote of the feed (from the code and the rules)."""
    out = []
    if not caps['bid_ask']:
        out.append('no bid/ask: stocks, ETFs and crypto fill at the house cost estimate; options are refused (no_price_basis)')
    if not caps['adv_usd'] and cfg.get('liquidity.on_missing_adv') == 'refuse':
        out.append("no volume: every stock/ETF/crypto order is refused (liquidity_unknown) while liquidity.on_missing_adv is 'refuse'")
    if not caps['borrow_available']:
        out.append('no borrow data: every short is refused (borrow_unknown)')
    if not caps['halted']:
        out.append('no halt status: quotes are treated as trading (whether a missing flag must refuse is open: review Q17)')
    if not caps['option_liquidity']:
        out.append('no option open interest/volume: every option order is refused (liquidity_open_interest)')
    return out


def check_source(source, symbols, not_before, now, cfg):
    not_before, now = utc(not_before), utc(now)
    rep = {'symbols': {}, 'contract_problems': [], 'capabilities': {}, 'now_is': 'self-reported by the caller'}
    seen = []
    for s in symbols:
        try:
            q = source.get(s, not_before)
        except Exception as e:
            rep['contract_problems'].append({'symbol': s, 'problem': f'get() raised {type(e).__name__}: {str(e)[:120]}'})
            continue
        if q is None:
            rep['symbols'][s] = 'no quote'
            continue
        why = fills.quote_problem(q, s)
        if not why:
            qt, ft = utc(q['quote_time']), utc(q['fetched_at'])
            why = ('stamped before not_before' if qt <= not_before else 'fetched before its quote time' if ft < qt
                   else 'fetched in the future' if ft > now else None)
        if why:
            rep['contract_problems'].append({'symbol': s, 'problem': why})
            continue
        rep['symbols'][s] = 'ok'
        seen.append(capabilities(q))
    if seen:
        rep['capabilities'] = {c: sum(x[c] for x in seen) / len(seen) for c in CAPABILITIES}
        rep['consequences'] = consequences(cfg, {c: all(x[c] for x in seen) for c in CAPABILITIES})
    rep['usable'] = bool(seen) and not rep['contract_problems']
    return rep


class RecordedQuoteSource:
    """Quotes captured to JSON lines ({"symbol": ..., ...} per line). Every line is checked on load: one bad line refuses
    the whole file (a capture with errors is not replayed). get() returns the first quote stamped after not_before."""
    fixture = True   # never a live source: run_checkin's live mode refuses it

    def __init__(self, path):
        self.q = {}
        with open(path) as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    q = json.loads(line)
                except ValueError:
                    raise ValueError(f'{path}:{n}: not JSON') from None
                why = fills.quote_problem(q, q.get('symbol') if isinstance(q, dict) else None)
                if why:
                    raise ValueError(f'{path}:{n}: {why}')
                self.q.setdefault(q['symbol'], []).append(q)
        for v in self.q.values():
            v.sort(key=lambda x: utc(x['quote_time']))

    def get(self, symbol, not_before):
        for q in self.q.get(symbol, []):
            if utc(q['quote_time']) > utc(not_before):
                return dict(q)
        return None
