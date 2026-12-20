"""Prompt building (T3): a frozen system text plus a user message whose ONLY per-AI parts are the AI's name and its own
books (D2: each AI is sent only its own books and told its name). Everything else is byte-identical across AIs."""
import os

from .canon import canon, sha

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM_FILE = os.path.join(HERE, 'prompts', 'system_v1.txt')
NAME_MARK, BOOKS_MARK = '<<NAME>>', '<<BOOKS>>'


def system_text(path=None):
    with open(path or SYSTEM_FILE) as f:   # read at call time, so the file checked is always the current SYSTEM_FILE
        return f.read()


def shared_part(cfg, pack, slot_iso):
    divs = cfg.get('divisions')
    rules = {k: {x: v[x] for x in sorted(v)} for k, v in sorted(divs.items())}
    return ('Slot: ' + slot_iso + '\nRules version: ' + str(cfg.raw.get('rules_version')) + ' (config ' + cfg.sha[:12] + ')\n'
            'Division rules: ' + canon(rules) + '\nData pack (as of ' + pack['as_of'] + '): ' + canon(pack) + '\n')


def _join(name, books_json, shared):
    return 'You are ' + name + '. Only your own books are shown.\nYour books: ' + books_json + '\n' + shared


def template(cfg, pack, slot_iso):
    """The AI-independent form of the message (markers in place of name and books): its hash is the same for every AI."""
    return _join(NAME_MARK, BOOKS_MARK, shared_part(cfg, pack, slot_iso))


def render(cfg, pack, slot_iso, label, books, own_limits=None):
    """-> (system, user, meta). meta holds the hashes recorded in the audit and the sealed decision.
    The user message is built by joining parts, never by text substitution, so nothing inside the shared pack (a news
    title that happens to contain a marker) can be rewritten per AI."""
    system = system_text()
    tpl = template(cfg, pack, slot_iso)
    mine = {'books': books, 'own_risk_rules': own_limits or {}}
    user = _join(label, canon(mine), shared_part(cfg, pack, slot_iso))
    return system, user, {'system_sha': sha(system), 'template_sha': sha(tpl), 'user_sha': sha(user), 'prompt_sha': sha(system + '\n' + user)}
