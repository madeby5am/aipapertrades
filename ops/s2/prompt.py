"""Prompt building (T3): a frozen system text plus a user message whose ONLY per-AI parts are the AI's name and its own
books (D2: each AI is sent only its own books and told its name). Everything else is byte-identical across AIs."""
import os

from .canon import canon, sha

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM_FILE = os.path.join(HERE, 'prompts', 'system_v1.txt')
NAME_MARK, BOOKS_MARK = '<<NAME>>', '<<BOOKS>>'


def system_text(path=SYSTEM_FILE):
    with open(path) as f:
        return f.read()


def shared_part(cfg, pack, slot_iso):
    divs = cfg.get('divisions')
    rules = {k: {x: v[x] for x in sorted(v)} for k, v in sorted(divs.items())}
    return ('Slot: ' + slot_iso + '\nRules version: ' + str(cfg.raw.get('rules_version')) + ' (config ' + cfg.sha[:12] + ')\n'
            'Division rules: ' + canon(rules) + '\nData pack (as of ' + pack['as_of'] + '): ' + canon(pack) + '\n')


def template(cfg, pack, slot_iso):
    return ('You are ' + NAME_MARK + '. Only your own books are shown.\nYour books: ' + BOOKS_MARK + '\n' + shared_part(cfg, pack, slot_iso))


def render(cfg, pack, slot_iso, label, books, own_limits=None):
    """-> (system, user, meta). meta holds the hashes recorded in the audit and the sealed decision."""
    system = system_text()
    tpl = template(cfg, pack, slot_iso)
    mine = {'books': books, 'own_risk_rules': own_limits or {}}
    user = tpl.replace(NAME_MARK, label).replace(BOOKS_MARK, canon(mine))
    return system, user, {'system_sha': sha(system), 'template_sha': sha(tpl), 'user_sha': sha(user), 'prompt_sha': sha(system + '\n' + user)}
