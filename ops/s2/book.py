"""Accounts (books): cash, positions, marks; valuation, exposure, financing and corporate actions. Pure functions on dicts."""
import copy

from .canon import iso, money, qty


def new_book(start_cash):
    return {'cash': money(start_cash), 'start': money(start_cash), 'positions': {}, 'refused_attempts': 0, 'refused_by_reason': {},
            'breaches': 0, 'equity_history': []}


def mark_of(pos, marks, sym):
    return marks.get(sym, pos.get('mark'))


def value(book, marks=None):
    marks = marks or {}
    v = book['cash']
    for s, p in book['positions'].items():
        m = mark_of(p, marks, s)
        if m is None:
            raise ValueError(f'no mark for {s}')
        v += p['qty'] * m * p.get('multiplier', 1)
    return money(v)


def exposure(book, marks=None):
    marks = marks or {}
    return sum(abs(p['qty'] * mark_of(p, marks, s) * p.get('multiplier', 1)) for s, p in book['positions'].items())


def position_value(book, sym, marks=None):
    p = book['positions'].get(sym)
    return 0.0 if not p else abs(p['qty'] * mark_of(p, marks or {}, sym) * p.get('multiplier', 1))


def set_marks(book, marks, at):
    b = copy.deepcopy(book)
    for s, p in b['positions'].items():
        if s in marks:
            p['mark'], p['mark_at'] = marks[s], iso(at)
    return b


def accrue_financing(book, days, rates):
    """Margin interest on borrowed cash, borrow fee on shorts, interest on idle cash; one entry per call."""
    b = copy.deepcopy(book)
    shorts = sum(abs(p['qty'] * p['mark'] * p.get('multiplier', 1)) for p in b['positions'].values() if p['qty'] < 0)
    margin = -b['cash'] * rates['margin'] * days / 365 if b['cash'] < 0 else 0.0
    borrow = shorts * rates['borrow'] * days / 365
    cash_int = b['cash'] * rates['cash'] * days / 365 if b['cash'] > 0 else 0.0
    delta = money(cash_int - margin - borrow)
    b['cash'] = money(b['cash'] + delta)
    return b, {'days': days, 'margin_interest': money(margin), 'borrow_fee': money(borrow), 'cash_interest': money(cash_int), 'net': delta}


def corporate_action(book, sym, kind, amount):
    """kind 'split' (amount = new shares per old share) or 'dividend' (cash per share; a short pays it)."""
    b = copy.deepcopy(book)
    p = b['positions'].get(sym)
    if not p:
        return b, None
    if kind == 'split':
        if amount <= 0:
            raise ValueError('split ratio must be positive')
        p['qty'], p['avg'] = qty(p['qty'] * amount), p['avg'] / amount
        if p.get('mark') is not None:
            p['mark'] = p['mark'] / amount
        return b, {'symbol': sym, 'kind': 'split', 'ratio': amount, 'qty_after': p['qty']}
    if kind == 'dividend':
        cash = money(p['qty'] * amount * p.get('multiplier', 1))
        b['cash'] = money(b['cash'] + cash)
        return b, {'symbol': sym, 'kind': 'dividend', 'per_share': amount, 'cash': cash}
    raise ValueError(f'unknown corporate action {kind}')
