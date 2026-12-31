"""Read video results from the official search tab in an ephemeral browser."""
from collections import deque
from contextlib import ExitStack, contextmanager
import json
import re
import secrets
import time
from urllib.parse import parse_qs, quote, urlsplit

from reva import discover, discover_session as sessions
from reva.account_worker import SELF_HEADERS, SELF_URL, strict_identity, trusted_url
from reva.author_profile import _read_only
from reva.discover_session import LoginError

_ITEMS = '/aweme/v1/web/search/item/'


def _scope():
    registry = sessions.read_json(sessions.HOME / '.bridge-accounts.json')
    if registry is not None and registry.get('active') != sessions.ACCOUNT:
        raise LoginError('mismatch')
    owner = sessions._owner()
    if owner:
        if registry and (sessions.HOME / '.bridge-profile-transaction.json').exists():
            raise LoginError('busy')
        if not all(owner):
            raise LoginError('mismatch')
        evidence = sessions.read_json(sessions.DATA / 'account-session.json') or {}
        if evidence.get('state') == 'logged_out':
            raise LoginError('expired')
    return owner


def _verify_context(context, owner):
    response = context.request.get(SELF_URL, headers=dict(SELF_HEADERS), timeout=9000, max_redirects=0)
    if not trusted_url(response.url, '/aweme/v1/web/user/profile/self/'):
        raise LoginError('unknown')
    payload = _response_payload(response)
    if not isinstance(payload, dict):
        raise LoginError('unknown')
    if _payload_error({'message': payload.get('description')}) == 'verification':
        raise LoginError('verification')
    error = _payload_error(payload)
    if error:
        raise LoginError(error)
    user = strict_identity(payload)
    if not user:
        if (type(payload.get('status_code')) is int and payload['status_code'] == 0 and
                payload.get('user', payload.get('user_info', False)) is None):
            raise LoginError('expired')
        raise LoginError('unknown')
    sessions.check_owner(user, owner)


def _snapshot(job, owner):
    # Release the operation lock before starting the disposable pagination browser.
    import net_gate
    from playwright.sync_api import Error as BrowserError, sync_playwright
    with ExitStack() as stack:
        try:
            stack.enter_context(sessions.operation_lock(sessions.HOME))
        except RuntimeError:
            raise LoginError('busy') from None
        job.check()
        if _scope() != owner:
            raise LoginError('mismatch')
        profile = sessions.PROFILE
        base = sessions.HOME if sessions.ACCOUNT == 'legacy' else sessions.HOME / 'accounts' / sessions.ACCOUNT
        if profile.resolve() != base / '.browser-profile' or not profile.is_dir():
            raise LoginError('mismatch')
        pw = stack.enter_context(sync_playwright())
        context = pw.chromium.launch_persistent_context(
            str(profile), channel='msedge', headless=True, timeout=12000,
            args=['--mute-audio'], proxy=net_gate.playwright_proxy(), locale='zh-CN',
            service_workers='block', accept_downloads=False)
        stack.callback(context.close)
        context.route('**/*', _read_only)
        job.check()
        _verify_context(context, owner)
        job.check()
        # Playwright snapshots only origins visited since this context opened.
        # Register the official origin locally without fetching the homepage.
        context.set_offline(True)
        tab = context.new_page()
        tab.route('**/*', lambda route: route.fulfill(content_type='text/html', body='<!doctype html>'))
        try:
            tab.goto(discover.ORIGIN, wait_until='domcontentloaded', timeout=3000)
        except BrowserError:
            # A previously registered worker can prevent local route fulfillment.
            # The new search context must still pass both identity checks below.
            cookies = context.cookies(SELF_URL)
            if not cookies:
                raise LoginError('expired') from None
            return {'cookies': cookies, 'origins': []}
        return context.storage_state(indexed_db=True)


def _credentials(current, owner):
    data = current[1] if current and current[1].get('cookie') else sessions._saved()
    if not data and owner:
        template = sessions.read_json(sessions.template_path())
        if not template or not template.get('cookie'):
            raise LoginError('expired')
        import douyin_like_http as library
        data = dict(cookie=template['cookie'], owner=owner, webid=library._webid_from_template(template))
    if not data:
        return current, {'cookie': ''}
    if owner and tuple(data['owner']) != owner:
        raise LoginError('mismatch')
    return current, sessions.verified_http(data, data['owner'])


def _cover(video):
    for field in ('cover', 'origin_cover'):
        image = video.get(field)
        urls = image.get('url_list') if isinstance(image, dict) else None
        for url in urls if isinstance(urls, list) else ():
            if (isinstance(url, str) and len(url) <= 4096 and
                    re.fullmatch(r'https://(?:[a-zA-Z0-9-]+\.)+(?:douyinpic|douyincdn|byteimg|pstatp)\.com/[^\s\\#\x00-\x1f]+', url)):
                return url


_STATUS_ERRORS = {401: 'expired', 403: 'restricted', 429: 'rate_limited'}


def _payload_error(payload):
    # Search terms and result titles can contain the same words as error messages.
    nil = payload.get('search_nil_info')
    reason = nil.get('search_nil_type') if isinstance(nil, dict) else None
    message = ' '.join(value for value in (payload.get('status_msg'), payload.get('message'), reason)
                       if isinstance(value, str))
    if (payload.get('verify_center_decision') or payload.get('verify_info') or
            re.search(r'需要验证|需验证|请完成验证|安全验证|人机验证|验证码|滑块验证|拖动滑块|'
                      r'captcha|verify_check|verify_required|verification required', message, re.I)):
        return 'verification'
    code = payload.get('status_code')
    if type(code) is int and code in _STATUS_ERRORS:
        return _STATUS_ERRORS[code]
    if re.search(r'频繁|限流|too many requests|rate[ _-]?limit', message, re.I):
        return 'rate_limited'
    if re.search(r'风控|风险|访问受限|限制访问|risk|restricted|access denied', message, re.I):
        return 'restricted'
    if re.search(r'登录|login', message, re.I):
        return 'expired'


def _parse(payload, offset, seen):
    if not isinstance(payload, dict):
        raise LoginError('unknown')
    error = _payload_error(payload)
    if error:
        raise LoginError(error)
    nil = payload.get('search_nil_info') or {}
    reason = str(nil.get('search_nil_type') or '') if isinstance(nil, dict) else ''
    rows, more = payload.get('data'), payload.get('has_more')
    if (type(payload.get('status_code')) is not int or payload['status_code'] != 0 or
            not isinstance(rows, list) or type(more) not in (int, bool) or more not in (0, 1)):
        raise LoginError('unknown')
    if not rows:
        if (more or payload.get('status_msg') or payload.get('message') or
                (nil and reason not in ('no_result', 'no_data'))):
            raise LoginError('unknown')
        return [], None
    following = payload.get('cursor') if more else None
    if more and (type(following) is not int or following <= offset):
        raise LoginError('unknown')
    items = []
    for card in rows:
        if not isinstance(card, dict) or card.get('is_ads') or card.get('ad_info'):
            continue
        row = card.get('aweme_info')
        parsed = discover.parse_items({'aweme_list': [row]})
        if not parsed or parsed[0]['aweme_id'] in seen:
            continue
        item = parsed[0]
        cover = _cover(row['video'])
        if cover:
            item['cover'] = cover
        seen.add(item['aweme_id'])
        items.append(item)
    if not items and following is None:
        raise LoginError('unknown')
    return items, following


def _challenge_title(title):
    return re.fullmatch(r'(?:抖音\s*[-_]?\s*)?(?:验证码中间页|安全验证|人机验证|滑块验证|请完成验证)'
                        r'(?:\s*[-_]\s*抖音)?', title.strip())


def _check_status(response, payload=None):
    if not response:
        raise LoginError('error')
    challenge = response.headers.get('x-vc-bdturing-parameters')
    if isinstance(challenge, str) and challenge.strip():
        raise LoginError('verification')
    if response.status != 200 or response.headers.get('bd-ticket-guard-result') == 'fail':
        if isinstance(payload, dict) and _payload_error(payload) == 'verification':
            raise LoginError('verification')
        fallback = 'restricted' if response.status == 200 else 'error'
        raise LoginError(_STATUS_ERRORS.get(response.status, fallback))


def _response_payload(response):
    try:
        body = response.body()
    except Exception:
        _check_status(response)
        raise
    payload = None
    if body and len(body) <= 8 * 1024 * 1024:
        if body.lstrip().startswith(b'<'):
            title = re.search(r'<title\b[^>]*>([^<]*)</title>', body[:8192].decode('utf-8', 'ignore'), re.I)
            if title and _challenge_title(title.group(1)):
                raise LoginError('verification')
        else:
            try:
                payload = json.loads(body)
            except (ValueError, UnicodeError):
                pass
    _check_status(response, payload)
    return payload


def _visible_results(page, path):
    # Some successful pages render the first batch without a separate item response.
    # Read only displayed links in the search list, never the rest of the document.
    return page.evaluate(r'''path => {
        if (location.origin !== 'https://www.douyin.com' || location.pathname !== path ||
            document.querySelector('#captcha_container, #verify-bar-box')?.getClientRects().length) return [];
        const rows = new Map();
        const roots = document.querySelectorAll('[data-e2e="search-result"], [data-e2e="search-video-list"], #search-result-container');
        for (const root of roots) for (const a of root.querySelectorAll('a[href*="/video/"]')) {
            const u = new URL(a.href), match = /^\/video\/([1-9]\d{5,19})\/?$/.exec(u.pathname);
            if (!match || u.origin !== location.origin || u.username || u.password || rows.has(match[1]) ||
                a.closest('[hidden],[aria-hidden="true"],[data-e2e="ad"],[data-e2e="recommend-list"]') ||
                !a.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
            const card = a.closest('li, [data-e2e="search-result-item"]') || a;
            const image = a.querySelector('img');
            const desc = (card.querySelector('[data-e2e="video-desc"]')?.innerText || a.title ||
                          image?.alt || a.innerText || '').trim().slice(0, 1500);
            if (!desc) continue;
            const author = card.querySelector('a[href*="/user/"]')?.innerText.trim().replace(/^@/, '') || '';
            rows.set(match[1], {aweme_id:match[1], desc, author:author.slice(0,100), cover:image?.src || ''});
            if (rows.size === 24) return [...rows.values()];
        }
        return [...rows.values()];
    }''', path)


class Search:
    def __init__(self, page, query, current, data, owner=None):
        self.page, self.query = page, query
        self.owner = owner
        self.current, self.data = current, data
        self.pending = deque(maxlen=8)
        self.offset = 0
        self.seen = set()
        self.document = None
        page.on('response', self.capture)

    def capture(self, response):
        if response.request.resource_type == 'document' and response.frame == self.page.main_frame:
            self.document = response
            self.pending.clear()
        if trusted_url(response.url, _ITEMS):
            params = parse_qs(urlsplit(response.url).query, keep_blank_values=True)
            if params.get('keyword') == [self.query]:
                self.pending.append((params.get('offset', ['0']), response))

    def _page(self, job):
        from playwright.sync_api import Error as BrowserError
        try:
            return self._read_page(job)
        except BrowserError:
            if self.page.is_closed():
                raise LoginError('cancelled') from None
            raise

    def _read_page(self, job):
        job.search_phase = 'navigation'
        page = self.page
        path = '/search/' + quote(self.query, safe='')
        if not self.offset:
            navigation = page.goto(discover.ORIGIN.rstrip('/') + path + '?type=video',
                                   wait_until='domcontentloaded', timeout=15000)
        started = time.monotonic()
        deadline = started + 12
        read_cards_at = started + 1.5
        scroll = bool(self.offset)
        manual = getattr(job, 'manual', False) is True
        waiting = False
        while time.monotonic() < deadline:
            job.check()
            if manual and page.is_closed():
                raise LoginError('cancelled')
            title = page.title().strip()
            echoed_query = re.sub(r'\s*[-_]\s*抖音$', '', title) == self.query
            if ((_challenge_title(title) and not echoed_query) or
                    page.locator('#captcha_container:visible, #verify-bar-box:visible').first.is_visible()):
                if not manual:
                    raise LoginError('verification')
                if not waiting:
                    waiting = True
                    self.pending.clear()
                    deadline = time.monotonic() + 180
                    job.publish('loading', waiting=True)
                # Wait for the user on this very page. Never resubmit or interact with a challenge.
                page.wait_for_timeout(350)
                continue
            if waiting:
                if not trusted_url(page.url, path):
                    page.wait_for_timeout(350)
                    continue
                waiting = False
                deadline = time.monotonic() + 12
                job.publish('loading', waiting=False)
            if not self.offset:
                _check_status(self.document or navigation)
            if not trusted_url(page.url, path):
                raise LoginError('unknown')
            job.search_phase = 'results'
            for offset, response in list(self.pending):
                if offset != [str(self.offset)]:
                    continue
                self.pending.remove((offset, response))
                return _parse(_response_payload(response), self.offset, self.seen)
            if not self.offset and time.monotonic() >= read_cards_at:
                read_cards_at = time.monotonic() + .5
                cards = _visible_results(page, path)
                # A response (including an access error) can arrive while reading the DOM.
                if any(offset == ['0'] for offset, _ in self.pending):
                    continue
                if isinstance(cards, list) and cards:
                    job.check()
                    for card in cards:
                        url = _cover({'cover': {'url_list': [card.pop('cover', '')]}})
                        if url:
                            card['cover'] = url
                    return cards, None
            if scroll:
                page.evaluate('''() => {
                    const cards = document.querySelectorAll('[data-e2e="search-result"] li, a[href*="/video/"]');
                    cards[cards.length - 1]?.scrollIntoView({block: 'end'});
                }''')
                page.mouse.wheel(0, 1400)
                scroll = False
            page.wait_for_timeout(120)
        raise LoginError('error')

    def _check_session(self):
        if sessions._current is not self.current:
            raise LoginError('error')
        owner = _scope()
        if owner != self.owner or (owner and owner != tuple(self.data.get('owner') or ())):
            raise LoginError('mismatch')

    def fetch(self, job):
        for _ in range(3):
            job.check()
            self._check_session()
            items, self.offset = self._page(job)
            if getattr(job, 'manual', False) is True:
                # Don't leave an interactive, signed-in window open for pagination.
                self.offset = None
                if self.owner:
                    _verify_context(self.page.context, self.owner)
                    self.data = sessions.verified_http(sessions.page_credentials(self.page), self.owner)
            if items or self.offset is None:
                break
        else:
            raise LoginError('unknown')
        with discover._lock, sessions._lock:
            self._check_session()
            job.publish('items' if items else 'empty', authenticated=bool(self.data.get('owner')),
                        credentials=self.data if items else None, items=items,
                        cursor=secrets.token_hex(16) if self.offset else '')
            self.current = sessions._current


@contextmanager
def open_search(job):
    job.check()
    with sessions._lock:
        current, owner = sessions._current, _scope()
    job.search_phase = 'profile'
    state = _snapshot(job, owner) if owner and sessions.PROFILE.is_dir() else None
    if state is None:
        current, data = _credentials(current, owner)
    job.check()
    if sessions._current is not current or _scope() != owner:
        raise LoginError('mismatch')
    job.search_phase = 'browser'
    manual = getattr(job, 'manual', False) is True
    options = {'visible': True} if manual else {}
    with discover._browser(storage_state=state, **options) as page:
        job.search_phase = 'identity'
        if not manual:
            page.context.route('**/*', _read_only)
        else:
            # The interactive site needs its own images, fonts and form submissions.
            # Only allow the official site for top-level navigation in this window.
            def official(route):
                request = route.request
                if (request.is_navigation_request() and request.frame == page.main_frame and
                        not trusted_url(request.url, urlsplit(request.url).path)):
                    route.abort()
                elif request.resource_type == 'media':
                    route.abort()
                else:
                    route.continue_()
            page.context.route('**/*', official)
        if state is not None:
            job.check()
            _verify_context(page.context, owner)
            data = sessions.verified_http(sessions.page_credentials(page), owner)
        elif data['cookie']:
            _, auth = sessions._as_auth(data)
            page.context.add_cookies([dict(name=k, value=v, url=discover.ORIGIN)
                                      for k, v in auth.cookie.items() if k and v])
        search = Search(page, job.query, current, data, owner)
        search._check_session()
        yield search
