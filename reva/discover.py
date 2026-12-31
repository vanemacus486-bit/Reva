"""Authenticated recommendations and a separate, QR-only login for the local player."""
from __future__ import annotations

import base64
import re
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

from reva import discover_session as sessions
from reva.discover_session import LoginError
from reva.paths import ACCOUNT

ORIGIN = 'https://www.douyin.com/'
HOME = ORIGIN + '?recommend=1&from_nav=1'
FEED_URL = ORIGIN + 'aweme/v1/web/tab/feed/'
PENDING = {'loading', 'qr', 'confirming'}


def _number(value):
    return str(value) if re.fullmatch('[1-9][0-9]{0,19}', str(value)) else ''


def parse_items(payload):
    if not isinstance(payload, dict) or payload.get('status_code', 0) != 0:
        return []
    data = payload.get('data')
    rows = payload.get('aweme_list', data.get('aweme_list') if isinstance(data, dict) else None)
    seen, result = set(), []
    for row in rows if isinstance(rows, list) else ():
        if (not isinstance(row, dict) or not isinstance(row.get('video'), dict) or
                row.get('is_ads') not in (None, 0, '0', False) or row.get('raw_ad_data') or row.get('images') or
                any(row.get(k) is not None for k in ('ad_info', 'aweme_raw_ad', 'room', 'live_room', 'image_post_info')) or
                str(row.get('aweme_type', 0)) not in ('0', '4')):
            continue
        aid = _number(row.get('aweme_id'))
        if not aid or aid in seen:
            continue
        seen.add(aid)
        author = row['author'] if isinstance(row.get('author'), dict) else {}
        result.append(dict(aweme_id=aid, desc=str(row.get('desc') or '')[:4096],
                           author=str(author.get('nickname') or '')[:256],
                           author_uid=_number(author.get('uid') or row.get('author_user_id')),
                           duration_ms=int(_number(row['video'].get('duration') or row.get('duration')) or 0),
                           create_time=int(_number(row.get('create_time')) or 0)))
        if len(result) == 24:
            break
    return result


@contextmanager
def _browser(*, storage_state=None, visible=False):
    import net_gate
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=not visible, timeout=12000,
                                     args=['--mute-audio'], proxy=net_gate.playwright_proxy())
        try:
            context = browser.new_context(locale='zh-CN', service_workers='block', accept_downloads=False,
                                          storage_state=storage_state, viewport={'width': 1280, 'height': 900})
            page = context.new_page()
            page.set_default_timeout(3000)
            context.on('page', lambda popup: popup.close() if popup != page else None)
            yield page
        finally:
            browser.close()


def _identity(page, timeout=10000):
    from reva.account_worker import identity, SessionExpired
    try:
        return identity(SimpleNamespace(page=page), timeout=timeout)
    except SessionExpired:
        raise LoginError('expired') from None
    except Exception:
        raise LoginError('unknown') from None


def _batch(auth):
    # Use the same first-party HTTP session as the detail and comment endpoints.
    from utils import http_client
    params = {'device_platform': 'webapp', 'aid': '6383', 'channel': 'channel_pc_web',
              'count': '10', 'refresh_type': '1', 'tab_type': '1'}
    response = http_client.get(FEED_URL, params=params, cookies=auth.cookie,
                               headers={'Referer': HOME, 'Accept': 'application/json'},
                               timeout=10, allow_redirects=False)
    if response.status_code in (401, 403):
        raise LoginError('verification')
    if response.status_code != 200 or len(response.content) > 8 * 1024 * 1024:
        raise LoginError('error')
    if not response.content:
        return []
    payload = response.json()
    if not isinstance(payload, dict) or payload.get('status_code') != 0:
        raise LoginError('unknown')
    return parse_items(payload)


def _feed(job):
    data = sessions.verified_seed()
    job.check()
    _, auth = sessions._as_auth(data or {'cookie': ''})
    # The service may send only one or two rows, including ads or live streams.
    items = {}
    for _ in range(3):
        job.check()
        try:
            batch = _batch(auth)
        except Exception:
            if not items:
                raise
            break
        for row in batch:
            items.setdefault(row['aweme_id'], row)
        if len(items) >= 2 or (not data and not batch):
            break
    if not items:
        return job.publish('empty' if data else 'expired', authenticated=bool(data))
    job.publish('items', credentials=data or {'cookie': ''}, authenticated=bool(data),
                items=list(items.values())[:24])


def _login(page, job):
    # A cancelled or wrong scan must leave the last working session untouched.
    page.goto(ORIGIN, wait_until='domcontentloaded', timeout=20000)
    panel = page.locator('#login-panel-new').first
    image = panel.locator('#douyin_login_comp_scan_code_qrcode img').first
    button = page.get_by_role('button', name='登录', exact=True).first
    started = time.monotonic()
    next_probe = next_click = 0
    shown = confirming = False
    while time.monotonic() - started < 225:
        job.check()
        now = time.monotonic()
        if not page.url.startswith(ORIGIN):
            raise LoginError('error')
        if '验证' in page.title():
            raise LoginError('verification')
        if panel.is_visible():
            if panel.get_by_text(re.compile('二维码已(过期|失效)')).first.is_visible():
                raise LoginError('expired')
            if not shown and image.is_visible() and image.evaluate('i=>i.complete && i.naturalWidth>0'):
                png = image.screenshot(type='png', timeout=3000)
                job.publish('qr', qr='data:image/png;base64,' + base64.b64encode(png).decode('ascii'))
                shown = True
        elif not shown and now >= next_click and button.is_visible():
            next_click = now + 3
            button.click(timeout=2000)
        if shown and not confirming and (not panel.is_visible() or
                panel.get_by_text(re.compile('扫码成功|确认登录|已扫码')).first.is_visible()):
            confirming = True
            next_probe = 0
            job.publish('confirming')
        if shown and now >= next_probe:
            next_probe = now + (2 if confirming else 5)
            try:
                user = _identity(page)
            except LoginError:
                pass  # Network delay or a dismissed QR is not authentication.
            else:
                owner = sessions.check_owner(user)
                job.check()
                data = sessions.verified_http(sessions.page_credentials(page), owner)
                job.publish('authenticated', credentials=data, authenticated=True)
                return
        if not shown and now - started > 35:
            raise LoginError('error')
        page.wait_for_timeout(400)
    raise LoginError('expired')


# A resolver process is pinned to one library account. Jobs have bounded lifetimes
# even when their client disappears without sending a cancellation.
_lock = threading.RLock()
_slots = threading.BoundedSemaphore(2)
_active = None


class Job:
    def __init__(self, key, action, query=''):
        self.key = key
        self.query = query
        self.resume = threading.Event()
        self.next_job = None
        self.action = action
        self.last_poll = time.monotonic()
        self.result = {'state': 'loading'}

    def check(self):
        with _lock:
            if self is not _active or self.result['state'] not in PENDING or time.monotonic() - self.last_poll > 30:
                raise LoginError('cancelled')

    def publish(self, state, *, credentials=None, **public):
        with _lock:
            self.check()
            if credentials is not None:
                sessions.activate(credentials, persist=state == 'authenticated')
            self.result = dict(state=state, **public)

    def run(self, report=None):
        job = self
        try:
            self.check()
            if self.action == 'search':
                from reva.douyin_search import open_search
                with open_search(self) as search:
                    while True:
                        job.check()
                        search.fetch(job)
                        if not job.result.get('cursor'):
                            return
                        # Keep Playwright on its owning thread between pages.
                        job.resume.wait(180)
                        with _lock:
                            if job.next_job is None:
                                job.resume.set()
                                return
                            following = job.next_job
                            job.next_job = None
                            job = following
            elif self.action == 'feed':
                _feed(self)
            else:
                with _browser() as page:
                    self.check()
                    _login(page, self)
        except Exception as exc:
            failure = None
            with _lock:
                if job.result['state'] in PENDING:
                    state = str(exc) if isinstance(exc, LoginError) else 'error'
                    if state not in ('unknown', 'expired', 'mismatch', 'verification', 'restricted',
                                      'rate_limited', 'busy', 'cancelled'):
                        state = 'error'
                    if job is _active and job.action == 'feed' and state in ('expired', 'mismatch'):
                        sessions.forget_active()
                    job.result = {'state': state}
                    if job.action == 'search' and state != 'cancelled':
                        failure = state
            if failure and report:
                # Never log search terms, response bodies, URLs or exception text.
                report('search', getattr(job, 'search_phase', 'account'), failure)
        finally:
            _slots.release()


def dispatch(payload, *, report=None):
    global _active
    key = payload.get('request')
    action = payload.get('action')
    if payload.get('account') != ACCOUNT:
        return {'state': 'mismatch'}
    if (not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key) or
            action not in ('feed', 'login', 'search', 'poll', 'cancel')):
        raise ValueError('invalid discovery request')
    query = cursor = ''
    manual = payload.get('manual', False)
    if type(manual) is not bool or (manual and (action != 'search' or payload.get('cursor'))):
        raise ValueError('invalid manual search')
    if action == 'search':
        query, cursor = payload.get('query'), payload.get('cursor', '')
        if (not isinstance(query, str) or not query.strip() or len(query) > 80 or
                re.search(r'[\ud800-\udfff]', query) or not isinstance(cursor, str) or
                (cursor and not re.fullmatch('[a-f0-9]{32}', cursor))):
            raise ValueError('invalid search request')
        query = query.strip()
    with _lock:
        if _active and _active.key == key:
            if action == 'cancel':
                _active.resume.set()
                _active.result = {'state': 'cancelled'}
            _active.last_poll = time.monotonic()
            return _active.result
        if action in ('poll', 'cancel'):
            return {'state': 'cancelled'}
        if cursor:
            previous = _active
            if (not previous or previous.query != query or previous.resume.is_set() or
                    previous.result.get('cursor') != cursor):
                return {'state': 'error'}
            _active = previous.next_job = Job(key, action, query)
            previous.resume.set()
            return _active.result
        if not _slots.acquire(blocking=False):
            return {'state': 'busy'}
        if _active:
            _active.resume.set()
        _active = Job(key, action, query)
        _active.manual = manual
        threading.Thread(target=_active.run, args=(report,), daemon=True, name='reva-discover').start()
        return _active.result
