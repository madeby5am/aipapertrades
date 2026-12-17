"""Season 2 scoring (agreed Oct 30): per division, Return / max(worst drop, floor); equal rank points across the three
divisions; benchmarks shown after the same costs, never ranked. The loss rule is an open decision and must be chosen."""
from .config import Undecided


def max_drawdown(values):
    peak, dd = None, 0.0
    for v in values:
        peak = v if peak is None or v > peak else peak
        if peak > 0:
            dd = max(dd, (peak - v) / peak)
    return dd


def score(ret, dd, floor, loss_rule):
    d = max(dd, floor)
    if ret >= 0:
        return ret / d
    if loss_rule == 'plain_ratio':
        return ret / d
    if loss_rule == 'season1_loss_rule':   # a bigger drop always scores worse (Season 1's award, Oct 30)
        return ret * d / (floor * floor)
    raise Undecided(f'scoring.loss_rule {loss_rule!r}')


def series_stats(start, history, floor, loss_rule):
    vals = [start] + [h['equity'] for h in history]
    ret = vals[-1] / start - 1
    dd = max_drawdown(vals)
    sc = score(ret, dd, floor, loss_rule)
    return {'equity': round(vals[-1], 2), 'return': round(ret, 6), 'max_drawdown': round(dd, 6),
            'score': round(sc, 6), 'score_exact': sc, 'profit': round(vals[-1] - start, 2)}


def rank(rows):
    """Competition ranking (ties share a rank: 1, 1, 3) on the UNROUNDED score: the rules name no rounding, and the
    6-decimal display value would tie different results. Only exactly equal scores tie."""
    key = lambda r: r.get('score_exact', r['score'])  # noqa: E731
    order = sorted(rows, key=lambda r: -key(r))
    out, prev, prev_rank = {}, None, 0
    for i, r in enumerate(order, 1):
        rk = prev_rank if prev is not None and key(r) == prev else i
        out[r['id']], prev, prev_rank = rk, key(r), rk
    return out


def standings(cfg, books, benchmark_books=None):
    """books: {participant: {division: book}}. Pure: the same books give the same standings, byte for byte."""
    floors = cfg.get('scoring.floors')
    loss_rule = cfg.get('scoring.loss_rule', need=False)
    inel_divs = set(cfg.get('scoring.breach_makes_ineligible'))
    out = {'divisions': {}, 'overall': {}, 'benchmarks': {}}
    for div in sorted(cfg.get('divisions')):
        rows = []
        for pid in sorted(books):
            b = books[pid][div]
            st = series_stats(b['start'], b['equity_history'], floors[div], loss_rule)
            st.update(id=pid, refused_attempts=b['refused_attempts'], breaches=b['breaches'],
                      eligible=not (div in inel_divs and b['breaches'] > 0))
            rows.append(st)
        elig = [r for r in rows if r['eligible']]
        ranks = rank(elig)
        for r in rows:
            r['rank'] = ranks.get(r['id'])
            r['points'] = (len(elig) - r['rank'] + 1) if r['rank'] else 0
            out['overall'][r['id']] = out['overall'].get(r['id'], 0) + r['points']
        out['divisions'][div] = rows
        if div == 'unrestricted' and cfg.get('scoring.show_biggest_profit'):
            best = max(rows, key=lambda r: r['profit']) if rows else None
            out['biggest_profit_unrestricted'] = best and {'id': best['id'], 'profit': best['profit']}
        for name, bb in sorted((benchmark_books or {}).items()):   # {name: {division or 'benchmark': book}}
            b = bb.get(div) or bb['benchmark']
            out['benchmarks'].setdefault(div, {})[name] = series_stats(b['start'], b['equity_history'], floors[div], loss_rule)
    return out
