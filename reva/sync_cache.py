"""Private, account-scoped handoff of newly synced videos to the downloader."""
from contextlib import contextmanager
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from reva.downloads import _metadata, _read, _safe
from reva.ledger import replace_file


def _path(base, account):
    if not isinstance(account, str) or not account:
        raise ValueError('invalid sync cache account')
    scope = sha256(account.encode('utf-8')).hexdigest()
    return Path(os.path.abspath(base)) / 'douyin_data' / '.private' / f'sync-cache-{scope}.json'


def _present(path):
    try:
        _safe(path)
    except FileNotFoundError:
        return False
    return True


@contextmanager
def _locked(path):
    # Keep a stable inode across replaces, disables, and process restarts.
    lock = path.with_suffix('.lock')
    _safe(path.parent, directory=True)
    _present(lock)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(lock, flags, 0o600), 'r+b') as stream:
        checked = _safe(lock)
        opened = os.fstat(stream.fileno())
        if (checked.st_dev, checked.st_ino) != (opened.st_dev, opened.st_ino):
            raise OSError('sync cache lock changed while opening')
        if os.name == 'nt':
            import msvcrt
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(.01)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield  # Closing the handle releases the lock, including on exceptions.


def _load(path):
    try:
        with _read(path) as stream:
            items = json.load(stream)
    except FileNotFoundError:
        return None  # Only an absent state file means disabled.
    if not isinstance(items, list):
        raise ValueError('invalid sync cache')
    return items


def _sync_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _remove(path):
    if _present(path):
        path.unlink()
        return True
    return False


def _save(path, items):
    temp = path.with_suffix('.tmp')
    _remove(temp)  # Recover a staging file left by a terminated writer.
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(items, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(temp, path)
        _sync_directory(path.parent)
    finally:
        _remove(temp)


def is_enabled(base, account) -> bool:
    path = _path(base, account)
    try:
        if _present(path):
            with _locked(path):
                return _load(path) is not None
    except (OSError, ValueError, RecursionError):
        pass
    return False


def set_enabled(base, account, enabled: bool):
    path = _path(base, account)
    if enabled:
        if path.parent.resolve() != path.parent:
            raise OSError('redirected sync cache directory')
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    elif not _present(path) and not _present(path.with_suffix('.tmp')):
        return
    with _locked(path):
        if enabled:
            if not _present(path):
                _save(path, [])
        else:
            _remove(path.with_suffix('.tmp'))
            if _remove(path):
                _sync_directory(path.parent)


def publish_sync(base, account, items):
    path = _path(base, account)
    if not _present(path):
        return
    with _locked(path):
        pending = _load(path)
        if pending is None:
            return
        seen = {item['aweme_id'] for item in pending}
        size = len(pending)
        for raw in items:
            if not isinstance(raw, dict) or raw.get('media_kind') != 'video':
                continue
            try:
                item = _metadata(raw)
            except ValueError:
                continue
            if item['aweme_id'] not in seen:
                pending.append(item)
                seen.add(item['aweme_id'])
        if len(pending) != size:
            _save(path, pending)


def drain(base, account, downloads) -> int:
    path = _path(base, account)
    if getattr(downloads, 'account', account) != account or not _present(path):
        return 0
    with _locked(path):
        pending = _load(path)
        if not pending:
            return 0
        items = [_metadata(item) for item in pending]
        if any(item['media_kind'] != 'video' for item in items):
            raise ValueError('invalid sync cache media kind')
        # A crash before the acknowledgement is stored replays this prefix.
        # enqueue_sync must acknowledge only durable, idempotent queue entries.
        count = downloads.enqueue_sync(items)
        if type(count) is not int or not 0 <= count <= len(pending):
            raise ValueError('invalid sync cache acknowledgement')
        if count:
            _save(path, pending[count:])
        return count
