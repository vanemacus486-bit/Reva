"""Account-scoped recovery checks. The resolver reads; only a confirmed frame permits a local restore."""
from datetime import datetime, timezone
import subprocess
import threading
from uuid import uuid4

from reva import ledger, playback
from reva.accounts import atomic_json, managed_build_command, operation_lock
from reva.library import LibraryError, read_source
from reva.paths import ACCOUNT, DATA, HOME, ROOT
from reva.security import aweme_id, media_url

_LOCK = threading.Lock()
_job = None
FRAME_TIMEOUT = 30
HISTORY = 'recycle-check-history.json'


def _at():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _sources(data, ids):
    items = {}
    for name, source in (('favorites.json', 'fav'), ('likes.json', 'like')):
        for raw in read_source(data / name, list):
            if not isinstance(raw, dict):
                raise LibraryError('invalid_source', '作品账本格式异常')
            aid = str(raw.get('aweme_id') or '')
            if aid in ids:
                item = items.setdefault(aid, {'title': '', 'sources': []})
                item['title'] = item['title'] or str(raw.get('desc') or '')[:160]
                if source not in item['sources']:
                    item['sources'].append(source)
    return items


def _scope(data):
    if data.resolve() != data.absolute():
        raise LibraryError('unsafe_scope', '回收站目录超出账号范围')
    return data / 'recycle.json'


def _history(data):
    book = read_source(data / HISTORY, list)
    for run in book:
        if (not isinstance(run, dict) or not isinstance(run.get('records'), list)
                or any(not isinstance(row, dict) for row in run['records'])):
            raise LibraryError('invalid_history', '检查记录格式异常')
    return book


def _snapshot(data):
    path = _scope(data)
    with ledger.lock_for(path):
        _history(data)
        entries = read_source(path, dict)
        return entries, _sources(data, entries)


def _complete(data, run_id, records, entries):
    path = _scope(data)
    history_path = data / HISTORY
    with ledger.lock_for(path):
        current = read_source(path, dict)
        sources = _sources(data, {r['id'] for r in records if r['result'] == 'verified'})
        updated = dict(current)
        for row in records:
            if row['result'] != 'verified':
                continue
            aid = row['id']
            original = sources.get(aid)
            if (aid not in current or current[aid] != entries[aid]
                    or not original or original['sources'] != row['sources']):
                row['result'] = 'changed'
                row['after'] = 'unknown'
                continue
            updated.pop(aid)
            row.update(result='restored', after='original')
        count = len(current) - len(updated)
        book = _history(data)
        # Persist the intent before touching the recycle ledger. A crash between
        # the replacements leaves visible, explicitly unconfirmed audit rows.
        run = {'id': run_id, 'records': records, 'pending': bool(count), 'refresh_required': bool(count)}
        book.insert(0, run)
        atomic_json(history_path, book)
        if not count:
            return 0, False
        try:
            atomic_json(path, updated)
        except OSError:
            for row in records:
                if row['result'] == 'restored':
                    row.update(result='write_failed', after='bin')
            run.update(pending=False, refresh_required=False)
            atomic_json(history_path, book)
            raise
        run['pending'] = False
        try:
            atomic_json(history_path, book)
        except OSError:
            return count, True
        return count, False


def _build():
    with operation_lock(HOME):
        subprocess.run(managed_build_command(), cwd=ROOT, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


class Check:
    def __init__(self, data=DATA):
        self.data = data
        self.id = uuid4().hex
        self.state = 'running'
        self.total = self.checked = self.restored = 0
        self.candidate = None
        self.frame = None
        self.received = threading.Event()
        self.audit_warning = False
        self.error = ''

    def status(self):
        return {key: getattr(self, key) for key in ('id', 'state', 'total', 'checked', 'restored',
                                                   'candidate', 'audit_warning', 'error')}

    def confirm(self, ticket, decoded):
        if not self.candidate or ticket != self.candidate['ticket'] or type(decoded) is not bool:
            return
        self.frame = decoded
        self.candidate = None
        self.received.set()

    def _check(self, aid, entry, original):
        if not isinstance(entry, dict):
            return 'invalid'
        if entry.get('reason') == 'manual' or entry.get('src') in ('manual', 'library'):
            return 'manual'
        if entry.get('src') != 'play' or not original:
            return 'invalid'
        try:
            aweme_id(aid)
        except ValueError:
            return 'invalid'
        try:
            result = playback.resolve(aid, use_cache=False)
        except playback.ResolveError as exc:
            return {'cookie': 'login', 'net': 'network', 'gone': 'still_gone'}.get(exc.kind, 'unconfirmed')
        except (FileNotFoundError, KeyError):
            return 'login'
        except Exception:
            return 'check_failed'
        if not isinstance(result, dict) or result.get('ok') is not True or result.get('id') != aid:
            return 'unconfirmed'
        if result.get('kind') not in ('video', 'live'):
            return 'unsupported'
        if result.get('probe_ok') is not True:
            return 'unconfirmed'
        try:
            url = media_url(result.get('url', ''))
        except (ValueError, TypeError, AttributeError):
            return 'unconfirmed'
        with _LOCK:
            self.frame = None
            self.received.clear()
            self.candidate = {'ticket': uuid4().hex, 'id': aid, 'url': url}
        received = self.received.wait(FRAME_TIMEOUT)
        with _LOCK:
            decoded = self.frame if received else None
            self.candidate = None
        return 'verified' if decoded else 'frame_timeout' if decoded is None else 'frame_failed'

    def run(self):
        try:
            entries, sources = _snapshot(self.data)
            records = []
            with _LOCK:
                self.total = len(entries)
            for aid, entry in entries.items():
                original = sources.get(aid)
                result = self._check(aid, entry, original)
                records.append({'at': _at(), 'id': aid, 'title': original['title'] if original else '',
                                'sources': original['sources'] if original else [], 'before': 'bin',
                                'after': 'bin', 'result': result})
                with _LOCK:
                    self.checked += 1
            restored, warning = 0, False
            if records:
                if any(row['result'] == 'verified' for row in records):
                    # Sync also holds this lock while publishing collection sources.
                    with operation_lock(HOME):
                        restored, warning = _complete(self.data, self.id, records, entries)
                else:
                    _complete(self.data, self.id, records, entries)
        except Exception:
            with _LOCK:
                self.state, self.error = 'failed', 'local_write'
            return
        with _LOCK:
            self.restored, self.audit_warning = restored, warning
            self.state = 'rebuilding' if restored else 'complete'
        if restored:
            self.rebuild()

    def rebuild(self):
        try:
            _build()
            with ledger.lock_for(_scope(self.data)):
                book = _history(self.data)
                for run in book:
                    if run.get('id') == self.id:
                        run['refresh_required'] = False
                        break
                atomic_json(self.data / HISTORY, book)
        except Exception:
            with _LOCK:
                self.state, self.error = 'refresh_failed', 'refresh_failed'
            return
        with _LOCK:
            self.state, self.error = 'complete', ''


def _load_job(data):
    with ledger.lock_for(_scope(data)):
        book = _history(data)
    if not book or not isinstance(book[0].get('id'), str):
        return None
    run = book[0]
    job = Check(data)
    job.id = run['id']
    job.total = job.checked = len(run['records'])
    job.audit_warning = bool(run.get('pending'))
    job.restored = sum(row.get('result') == 'restored' for row in run['records']) if not job.audit_warning else 0
    if run.get('refresh_required', run.get('pending')):
        job.state = job.error = 'refresh_failed'
    else:
        job.state = 'complete'
    return job


def dispatch(payload):
    global _job
    if payload.get('account') != ACCOUNT:
        return {'ok': False, 'error': 'wrong_account'}, 409
    action = payload.get('action')
    if action == 'history':
        offset = payload.get('offset', 0)
        if type(offset) is not int or offset < 0:
            return {'ok': False, 'error': 'invalid_offset'}, 400
        with ledger.lock_for(_scope(DATA)):
            records = [dict(row, result='commit_unknown', after='unknown')
                       if run.get('pending') and row.get('result') == 'restored' else row
                       for run in _history(DATA) for row in reversed(run['records'])]
        return {'ok': True, 'account': ACCOUNT, 'records': records[offset:offset + 40],
                'more': offset + 40 < len(records)}, 200
    if action not in ('start', 'status', 'confirm', 'refresh'):
        return {'ok': False, 'error': 'invalid_action'}, 400
    with _LOCK:
        if _job is None:
            _job = _load_job(DATA)
        if action == 'start':
            if _job is None or _job.state not in ('running', 'rebuilding', 'refresh_failed'):
                _job = Check(DATA)
                worker = threading.Thread(target=_job.run, daemon=True)
                try:
                    worker.start()
                except RuntimeError:
                    _job.state, _job.error = 'failed', 'start_failed'
        elif action != 'status' and (_job is None or payload.get('id') != _job.id):
            return {'ok': False, 'error': 'stale_check'}, 409
        elif action == 'confirm':
            _job.confirm(payload.get('ticket'), payload.get('decoded'))
        elif action == 'refresh' and _job.state == 'refresh_failed':
            _job.state = 'rebuilding'
            try:
                threading.Thread(target=_job.rebuild, daemon=True).start()
            except RuntimeError:
                _job.state = 'refresh_failed'
        return {'ok': True, 'account': ACCOUNT, **(_job.status() if _job else {'state': 'idle'})}, 200
