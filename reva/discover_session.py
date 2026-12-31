"""Account-local authentication for discovery. Never replace the collection template."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import threading
import uuid

from reva.accounts import atomic_json, operation_lock, read_json
from reva.paths import ACCOUNT, HOME, DATA, PROFILE
from reva.private import template_path

STORE = DATA / '.private' / 'discover-session.json'
_lock = threading.RLock()
_current = None


class LoginError(Exception):
    """Only a fixed state code crosses the local API boundary."""


def _protect(data: bytes, *, decrypt=False) -> bytes:
    """Windows DPAPI, current user scope, no interactive prompts."""
    if os.name != 'nt':
        raise LoginError('error')

    class Blob(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    api = ctypes.windll.crypt32
    function = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not function(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise LoginError('error')
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def _owner():
    # Read only. Registry.load() may recover an unrelated profile transaction.
    state = read_json(HOME / '.bridge-accounts.json', {})
    row = next((r for r in state.get('accounts', []) if r.get('id') == ACCOUNT), None)
    if row is None and ACCOUNT != 'legacy':
        raise LoginError('mismatch')
    if not row or not row.get('identity'):
        return None
    return str(row['identity']), str(row.get('sec_uid') or '')


def check_owner(user, expected=None):
    pair = (user['uid'], user['sec_uid'])
    owner = _owner()
    if (owner and pair != owner) or (expected and pair != tuple(expected)):
        raise LoginError('mismatch')
    return pair


def _saved():
    try:
        envelope = read_json(STORE)
        if envelope is None:
            return None
        data = json.loads(_protect(base64.b64decode(envelope['data'], validate=True), decrypt=True))
        if not data['cookie'] or not data['owner']:
            raise ValueError
    except (ValueError, TypeError, KeyError, LoginError):
        raise LoginError('expired') from None
    if data.get('account') != ACCOUNT:
        raise LoginError('mismatch')
    return data


def page_credentials(page):
    from reva.account_worker import SELF_URL
    cookies = page.context.cookies(SELF_URL)
    return dict(cookie='; '.join(c['name'] + '=' + c['value'] for c in cookies))


def _profile_seed(owner):
    # Settings discards stale HTTP templates after a verified login. A sync may
    # currently own the profile, so never launch a second browser on a busy one.
    from douyin_session import DouyinSession
    from reva.account_worker import identity, SessionExpired
    try:
        with operation_lock(HOME):
            if not PROFILE.is_dir() or (HOME / '.bridge-profile-transaction.json').exists():
                raise LoginError('busy')
            try:
                with DouyinSession(headless=True, profile=PROFILE) as session:
                    check_owner(identity(session, timeout=9000), owner)
                    data = page_credentials(session.page)
            except SessionExpired:
                raise LoginError('expired') from None
            except LoginError:
                raise
            except Exception:
                raise LoginError('unknown') from None
    except RuntimeError:
        raise LoginError('busy') from None
    return verified_http(data, owner)


def verified_seed():
    """Prefer a successful scan, then the library login for this account only."""
    expired = False
    try:
        saved = _saved()
        if saved:
            return verified_http(saved, saved['owner'])
    except LoginError as exc:
        if str(exc) != 'expired':
            raise
        expired = True
    owner = _owner()
    template = read_json(template_path()) if owner else None
    if template and template.get('cookie'):
        import douyin_like_http as library
        data = dict(cookie=template['cookie'], webid=library._webid_from_template(template))
        try:
            return verified_http(data, owner)
        except LoginError as exc:
            if str(exc) != 'expired':
                raise
            expired = True
    if owner and PROFILE.is_dir():
        return _profile_seed(owner)
    if expired:
        raise LoginError('expired')
    return None


def _as_auth(data):
    import douyin_like_http as library
    return library, library.Auth(data['cookie'], webid=data.get('webid', ''))


def verified_http(data, expected):
    """Check the exact cookie representation used by /resolve and /comments."""
    from reva.account_worker import SELF_HEADERS, SELF_URL, strict_identity, trusted_url
    _, auth = _as_auth(data)
    from utils import http_client
    try:
        response = http_client.get(SELF_URL, headers=dict(SELF_HEADERS), cookies=auth.cookie,
                                   timeout=10, allow_redirects=False)
        if response.status_code != 200 or not trusted_url(response.url, '/aweme/v1/web/user/profile/self/'):
            raise LoginError('unknown')
        payload = response.json()
    except Exception:
        raise LoginError('unknown') from None
    owner = strict_identity(payload)
    if not owner:
        if (isinstance(payload, dict) and type(payload.get('status_code')) is int and
                payload['status_code'] == 0 and payload.get('user', payload.get('user_info', False)) is None):
            raise LoginError('expired')
        raise LoginError('unknown')
    pair = check_owner(owner, expected)
    return dict(account=ACCOUNT, cookie=auth.cookie_str, webid=auth.webid, owner=pair)


def activate(data, *, persist=False):
    """Called under the job lock only while the initiating login is still active."""
    global _current
    with _lock:
        owner = _owner()
        if owner and tuple(data.get('owner') or ()) != owner:
            raise LoginError('mismatch')
        if persist:
            if not data.get('owner'):
                raise LoginError('unknown')
            raw = json.dumps(data, separators=(',', ':')).encode('utf-8')
            encrypted = _protect(raw)
            if _protect(encrypted, decrypt=True) != raw:
                raise LoginError('error')
            atomic_json(STORE, {'data': base64.b64encode(encrypted).decode('ascii')})
        if not _current or _current[1] != data:
            _current = (uuid.uuid4().hex, data)


def forget_active():
    """Require live revalidation after the feed proves expiry or a different owner."""
    global _current
    with _lock:
        _current = None


def playback_auth():
    """Take an immutable session snapshot so concurrent refreshes cannot mix cache keys."""
    if _current is None:
        restored = verified_seed()
        if restored is None:
            raise LoginError('expired')
        with _lock:
            if _current is None:
                activate(restored)
    with _lock:
        generation, data = _current
        owner = _owner()
        if owner and tuple(data.get('owner') or ()) != owner:
            raise LoginError('mismatch')
        return generation, _as_auth(data)
