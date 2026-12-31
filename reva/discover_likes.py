"""Local discovery likes and mix preference for the resolver's pinned account."""
from contextlib import contextmanager
import json
import sqlite3
import time

from reva.paths import ACCOUNT, DATA, HOME

_FIELDS = ('aweme_id', 'author', 'author_uid', 'desc', 'create_time', 'duration_ms')


def _legacy_owner():
    # Registry.load() can recover a browser profile. Only read the local index.
    try:
        state = json.loads((HOME / '.bridge-accounts.json').read_text('utf-8'))
    except (OSError, ValueError, RecursionError):
        return None
    accounts = state.get('accounts') if isinstance(state, dict) else None
    if not isinstance(accounts, list):
        return None
    matches = [a for a in accounts if isinstance(a, dict) and a.get('id') == ACCOUNT]
    if len(matches) != 1:
        return None
    uid, sec = matches[0].get('identity'), matches[0].get('sec_uid')
    if not uid or not sec:
        return None
    return json.dumps([ACCOUNT, str(uid), str(sec)], separators=(',', ':'))


def _path():
    return DATA / '.private' / 'discover-likes.sqlite3'


@contextmanager
def _transaction():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            # Keep the original schema. Old queue columns are inert, regardless of state.
            db.execute('''CREATE TABLE IF NOT EXISTS likes (
                owner TEXT NOT NULL, aid TEXT NOT NULL, item TEXT NOT NULL,
                state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', updated REAL NOT NULL,
                claim TEXT, attempted INTEGER NOT NULL DEFAULT 0, checks INTEGER NOT NULL DEFAULT 0,
                ready REAL NOT NULL DEFAULT 0, PRIMARY KEY(owner,aid))''')
            db.execute('''CREATE TABLE IF NOT EXISTS preferences (
                account TEXT PRIMARY KEY, mix INTEGER NOT NULL)''')
            yield db
    finally:
        db.close()


def _valid_item(item, aid):
    if not isinstance(item, dict) or item.get('aweme_id') != aid:
        return False
    for field, limit in (('author', 256), ('author_uid', 20), ('desc', 4096)):
        value = item.get(field)
        if not isinstance(value, str) or len(value) > limit:
            return False
        try:
            value.encode('utf-8')
        except UnicodeError:
            return False
    return all(type(item.get(k)) is int and 0 <= item[k] < 10**20 for k in ('create_time', 'duration_ms'))


def _snapshot(db, owners):
    # Read in place so removed legacy likes cannot be imported again.
    items, seen = [], set()
    for row in db.execute('''SELECT aid,item,updated FROM likes WHERE owner IN (?,?)
                             ORDER BY updated DESC, rowid DESC''', owners):
        if row['aid'] in seen:
            continue
        item = json.loads(row['item'])
        items.append(dict({k: item[k] for k in _FIELDS}, updated=row['updated']))
        seen.add(row['aid'])
    pref = db.execute('SELECT mix FROM preferences WHERE account=?', (ACCOUNT,)).fetchone()
    return {'state': 'ok', 'items': items, 'mix': pref is None or bool(pref['mix'])}


def dispatch(payload):
    if not isinstance(payload, dict) or payload.get('account') != ACCOUNT:
        return {'state': 'mismatch'}
    action = payload.get('action')
    aid = payload.get('aweme_id')
    if action in ('like', 'remove'):
        if not (isinstance(aid, str) and 1 <= len(aid) <= 20 and aid.isascii() and aid.isdigit() and aid[0] != '0'):
            return {'state': 'invalid'}
        if action == 'like' and not _valid_item(payload.get('item'), aid):
            return {'state': 'invalid'}
    elif action == 'mix':
        if not isinstance(payload.get('mix'), bool):
            return {'state': 'invalid'}
    elif action != 'list':
        return {'state': 'invalid'}
    if action == 'list' and not _path().exists():
        return {'state': 'ok', 'items': [], 'mix': True}

    with _transaction() as db:
        owners = (ACCOUNT, _legacy_owner())
        if action == 'like':
            if not db.execute('SELECT 1 FROM likes WHERE owner IN (?,?) AND aid=?', (*owners, aid)).fetchone():
                item = {k: payload['item'][k] for k in _FIELDS}
                db.execute('''INSERT INTO likes(owner,aid,item,state,updated) VALUES (?,?,?,'local',?)''',
                           (ACCOUNT, aid, json.dumps(item, ensure_ascii=False), time.time()))
        elif action == 'remove':
            db.execute('DELETE FROM likes WHERE owner IN (?,?) AND aid=?', (*owners, aid))
        elif action == 'mix':
            db.execute('INSERT OR REPLACE INTO preferences(account,mix) VALUES (?,?)', (ACCOUNT, payload['mix']))
        return _snapshot(db, owners)
