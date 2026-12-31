"""Read public author works through the resolver's account-scoped session."""
import json
import re
import threading
import time
from collections import deque
from concurrent.futures import Future
from queue import Empty, Queue
from urllib.parse import parse_qs, urlsplit

from reva.comments import _text, _url_from
from reva.security import aweme_id


_ORIGIN = "https://www.douyin.com"
_DETAIL = "/aweme/v1/web/aweme/detail/"
_POSTS = "/aweme/v1/web/aweme/post/"
_PAGE_SIZE = 40
_IDLE = 90
_serial = threading.Lock()
_active = None
_MAX_BODY = 4 * 1024 * 1024
_SLOTS = threading.BoundedSemaphore(2)


class ProfileError(Exception):
    """An upstream or account error with a fixed, public code."""


def _uid(value):
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,24}", str(value)):
        raise ValueError("uid")
    number = int(value)
    if not number:
        raise ValueError("uid")
    return str(number)


def _sec_uid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,192}", value):
        raise ValueError("sec_uid")
    return value


def _number(value, maximum=2**63 - 1):
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,19}", str(value)):
        raise ValueError("number")
    number = int(value)
    if number > maximum:
        raise ValueError("number")
    return number


def _counter(value, maximum):
    try:
        return _number(value, maximum)
    except ValueError:
        return 0


def _object(value):
    return value if isinstance(value, dict) else {}


def _get(url, path, headers, auth):
    from reva.account_worker import trusted_url
    from utils import http_client

    if not trusted_url(url, path):
        raise ProfileError("response")
    body = bytearray()
    oversized = False

    def receive(chunk):
        nonlocal oversized
        if len(body) + len(chunk) > _MAX_BODY:
            oversized = True
            return 0
        body.extend(chunk)
        return len(chunk)

    try:
        result = http_client.get(url, headers=headers, cookies=auth.cookie, timeout=8,
                                 verify=True, allow_redirects=False, content_callback=receive)
    except Exception:
        raise ProfileError("response" if oversized else "net") from None
    if oversized or not trusted_url(result.url, path):
        raise ProfileError("response")
    if result.status_code in (401, 403):
        raise ProfileError("verification")
    if result.status_code != 200 or not body:
        raise ProfileError("net")
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise ProfileError("response") from None
    if not isinstance(payload, dict) or type(payload.get("status_code")) is not int:
        raise ProfileError("response")
    if payload["status_code"] != 0:
        raise ProfileError("response")
    return payload


def _account():
    from reva import discover_session as sessions

    try:
        with sessions._lock:
            current = sessions._current
            return sessions.ACCOUNT, sessions._owner(), current[0] if current else None
    except Exception:
        raise ProfileError("cookie") from None


def _verified_auth():
    """Use playback credentials with a live owner check and no browser startup."""
    from reva import discover_session
    from reva.account_worker import SELF_HEADERS, SELF_URL, strict_identity
    from reva.accounts import read_json
    from reva.private import template_path

    try:
        owner = discover_session._owner()
        # playback_auth() on a cold start may open the persistent profile.
        with discover_session._lock:
            current = discover_session._current
            if current and current[1].get("owner") and current[1].get("cookie"):
                _, (_, auth) = discover_session.playback_auth()
                return auth
        data = discover_session._saved()
        if not data and owner:
            template = read_json(template_path())
            if template and template.get("cookie"):
                import douyin_like_http as library
                data = dict(template, webid=library._webid_from_template(template), owner=owner)
        if not data or (owner and tuple(data["owner"]) != owner):
            raise ProfileError("cookie")
        _, auth = discover_session._as_auth(data)
        identity = strict_identity(_get(SELF_URL, "/aweme/v1/web/user/profile/self/", dict(SELF_HEADERS), auth))
        if not identity:
            raise ProfileError("cookie")
        pair = discover_session.check_owner(identity, data["owner"])
        # Bind playback to the same verified, in-memory session before paging starts.
        with discover_session._lock:
            if discover_session._current is not current:
                raise ProfileError('cookie')
            discover_session.activate(dict(account=discover_session.ACCOUNT, owner=pair,
                                           cookie=auth.cookie_str, webid=auth.webid))
        return auth
    except ProfileError as error:
        if str(error) == "verification":
            raise
        raise ProfileError("cookie") from None
    except Exception:
        raise ProfileError("cookie") from None


def _detail(aid, auth):
    from reva.playback import detail_request

    url, headers = detail_request(aid, auth)
    return _object(_get(url, _DETAIL, headers.get(), auth).get("aweme_detail"))


def _photo(row, keys):
    return next((url for key in keys if (url := _url_from(row.get(key)))), "")


def _public(row):
    status = _object(row.get("status"))
    return (status.get("private_status", 0) in (0, "0", None)
            and not any(container.get(key) for container in (row, status)
                        for key in ("is_private", "is_delete", "is_prohibited")))


def _author(row):
    try:
        uid = _uid(row.get("uid"))
        sec_uid = _sec_uid(row.get("sec_uid"))
    except ValueError:
        raise ProfileError("unavailable") from None
    return {"name": _text(row.get("nickname"), 120), "uid": uid, "sec_uid": sec_uid,
            "avatar": _photo(row, ("avatar_thumb", "avatar_medium", "avatar_larger")),
            "bio": _text(row.get("signature"), 1000)}


def _item(row, author):
    if not isinstance(row, dict) or not _public(row):
        return None
    user = _object(row.get("author"))
    try:
        aid = aweme_id(row.get("aweme_id"))
        uid = _uid(user["uid"]) if "uid" in user else ""
        sec_uid = _sec_uid(user["sec_uid"]) if "sec_uid" in user else ""
    except ValueError:
        return None
    if not (uid or sec_uid) or (uid and uid != author["uid"]) or (sec_uid and sec_uid != author["sec_uid"]):
        return None
    video = _object(row.get("video"))
    images = row.get("images")
    images = images if isinstance(images, list) else []
    kind = "video"
    if images or row.get("aweme_type") in (68, "68"):
        kind = "album" if len(images) > 1 else "live" if images and _object(images[0]).get("video") else "image"
    cover = _photo(video, ("cover", "origin_cover", "dynamic_cover"))
    if not cover and images:
        cover = _url_from(images[0])
    out = {"aweme_id": aid, "desc": _text(row.get("desc")),
           "author": _text(user.get("nickname"), 120) or author["name"], "author_uid": author["uid"],
           "author_sec_uid": author["sec_uid"],
           "duration_ms": _counter(video.get("duration", row.get("duration")), 7 * 86400 * 1000),
           "create_time": _counter(row.get("create_time"), 253402300799), "cover": cover, "kind": kind}
    if row.get("is_top") in (1, "1"):
        out["pinned"] = True
    return out


def _read_only(route):
    request = route.request
    if request.method in ("GET", "HEAD") and request.resource_type not in ("media", "font", "image"):
        route.continue_()
    else:
        route.abort()


def _works(tab, pending, sec_uid, cursor):
    from reva.account_worker import trusted_url

    path = "/user/" + sec_uid
    if not cursor:
        result = tab.goto(_ORIGIN + path, wait_until="domcontentloaded", timeout=11000)
        if result and result.status in (401, 403):
            raise ProfileError("verification")
        if not result or result.status != 200:
            raise ProfileError("unavailable")
    deadline = time.monotonic() + 10
    scroll = bool(cursor)
    while time.monotonic() < deadline:
        if "验证" in tab.title():
            raise ProfileError("verification")
        if not trusted_url(tab.url, path):
            raise ProfileError("unavailable")
        for response in list(pending):
            query = parse_qs(urlsplit(response.url).query, keep_blank_values=True)
            if query.get("max_cursor") != [str(cursor)]:
                continue
            pending.remove(response)
            if response.status in (401, 403):
                raise ProfileError("verification")
            if response.status != 200:
                raise ProfileError("net")
            try:
                data = response.json()
            except Exception:
                raise ProfileError("response") from None
            if not isinstance(data, dict) or data.get("status_code") != 0:
                raise ProfileError("response")
            return data
        if scroll:
            tab.locator('[data-e2e=user-post-list] a').last.evaluate(
                'x=>x.scrollIntoView({block:"end"})', timeout=3000)
            tab.mouse.wheel(0, 1400)
            scroll = False
        tab.wait_for_timeout(100)
    raise ProfileError("net")


def _result(payload, author, cursor, seen):
    rows = payload.get("aweme_list")
    more = payload.get("has_more")
    if not isinstance(rows, list) or type(more) not in (bool, int) or more not in (0, 1):
        raise ProfileError("response")
    try:
        following = _number(payload.get("max_cursor"))
    except ValueError:
        raise ProfileError("response") from None
    if more and following in (0, cursor):
        raise ProfileError("response")
    items = []
    for row in rows:
        item = _item(row, author)
        if item and item["aweme_id"] not in seen:
            seen.add(item["aweme_id"])
            items.append(item)
            if len(items) == _PAGE_SIZE:
                break
    return {"ok": True, "author": author, "items": items, "cursor": str(following), "has_more": bool(more)}


class _Worker(threading.Thread):
    """One thread owns the synchronous Playwright context for its entire lifetime."""

    def __init__(self, aid, account, uid, sec_uid, auth):
        super().__init__(daemon=True, name="author-profile")
        self.aid = aid
        self.auth = auth
        self.account = account
        self.uid = uid
        self.sec_uid = sec_uid
        self.jobs = Queue(maxsize=1)
        self.last = None
        self.result = None

    def _next_job(self):
        global _active
        while True:
            try:
                return self.jobs.get(timeout=_IDLE)
            except Empty:
                # A handler may have selected this worker but not yet submitted its job.
                if _serial.acquire(blocking=False):
                    try:
                        if _active is self:
                            _active = None
                        return None
                    finally:
                        _serial.release()

    def request(self, cursor):
        reply = Future()
        self.jobs.put_nowait((cursor, reply))
        return reply.result(timeout=55 if not cursor else 16)

    def mismatch(self, uid, sec_uid):
        return ((self.uid and uid and uid != self.uid) or
                (self.sec_uid and sec_uid and sec_uid != self.sec_uid))

    def run(self):
        cursor, reply = self.jobs.get()
        try:
            from reva import discover
            from reva.account_worker import trusted_url

            auth = self.auth
            detail = _detail(self.aid, auth)
            if str(detail.get("aweme_id")) != self.aid or not _public(detail):
                raise ProfileError("unavailable")
            author = _author(_object(detail.get("author")))
            if self.mismatch(author["uid"], author["sec_uid"]):
                raise ProfileError("mismatch")
            self.uid, self.sec_uid = author["uid"], author["sec_uid"]
            pending = deque(maxlen=8)

            def capture(response):
                if trusted_url(response.url, _POSTS):
                    query = parse_qs(urlsplit(response.url).query, keep_blank_values=True)
                    if query.get("sec_user_id") == [author["sec_uid"]]:
                        pending.append(response)

            with discover._browser() as tab:
                tab.context.add_cookies([dict(name=k, value=v, url=_ORIGIN + "/")
                                         for k, v in auth.cookie.items() if k and v])
                tab.context.route("**/*", _read_only)
                tab.on("response", capture)
                seen = set()
                while True:
                    if cursor != self.last:
                        payload = _works(tab, pending, self.sec_uid, cursor)
                        self.result = _result(payload, author, cursor, seen)
                        self.last = cursor
                    reply.set_result(self.result)
                    job = self._next_job()
                    if job is None:
                        return
                    cursor, reply = job
        except Exception as error:
            if not reply.done():
                reply.set_exception(ProfileError(str(error) if isinstance(error, ProfileError) else "net"))


def _close():
    global _active
    worker, _active = _active, None
    if worker and worker.is_alive():
        worker.jobs.put_nowait(None)
        worker.join(timeout=4)


def _request(aid, uid, sec_uid, cursor, fresh):
    global _active
    account = _account() if _active else None
    if _active and (fresh or _active.account != account):
        _close()
    if cursor:
        if not _active or _active.aid != aid:
            raise ProfileError("stale")
        previous = _active.result
        if cursor != _active.last and (not previous["has_more"] or str(cursor) != previous["cursor"]):
            raise ProfileError("stale")
    elif _active and (_active.aid != aid or _active.last != 0):
        _close()
    if not _active:
        auth = _verified_auth()
        account = _account()
        _active = _Worker(aid, account, uid, sec_uid, auth)
        _active.start()
    elif _active.mismatch(uid, sec_uid):
        raise ProfileError("mismatch")
    result = _active.request(cursor)
    if _account() != account:
        raise ProfileError("cookie")
    return result


def page(aid, uid="", sec_uid="", cursor="0", *, fresh=False):
    """Serialize handler requests and reuse only the current account's live profile."""
    aid = aweme_id(aid)
    uid = _uid(uid) if uid != "" else ""
    sec_uid = _sec_uid(sec_uid) if sec_uid != "" else ""
    cursor = _number(cursor)
    if cursor and fresh:
        raise ValueError("cursor")
    if not _SLOTS.acquire(blocking=False):
        raise ProfileError("busy")
    try:
        with _serial:
            try:
                return _request(aid, uid, sec_uid, cursor, fresh)
            except ProfileError as error:
                if str(error) != "stale" and not (str(error) == "mismatch" and _active and _active.result):
                    _close()
                raise
            except Exception:
                _close()
                raise ProfileError("net") from None
    finally:
        _SLOTS.release()
