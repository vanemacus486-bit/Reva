"""Offline discovery regression tests. Synthetic data and intercepted service requests."""
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright
from tests.test_timeline import ORIGIN, timeline_html


VIDEO = '#play.on .player-media video.vp'
RAIL = '#play .player-rail '
CLIP = Path(__file__).with_name('fixtures') / 'playback_keyboard.webm'
ITEMS = [dict(aweme_id=str(7100000000000000000 + n), author=f'推荐作者{n}',
              author_uid='123', desc=f'合成推荐{n}', duration_ms=10000,
              media=f'https://v3.douyinvod.com/discover-{n}.mp4', create_time=1700000000 + n)
         for n in range(1, 7)]


class DiscoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel='msedge', headless=True,
                                         args=['--mute-audio', '--disable-background-networking'])
        cls.addClassCleanup(cls.browser.close)
        cls.html = timeline_html()
        cls.clip = CLIP.read_bytes()

    def setUp(self):
        context = self.browser.new_context(viewport={'width': 1100, 'height': 720}, offline=True,
                                           device_scale_factor=2, service_workers='block')
        self.addCleanup(context.close)
        self.requests = []
        self.calls = []
        self.account = 'legacy'
        self.fail_resolve = False
        self.navigations = []
        self.pending = {}
        self.queries = []
        self.headers = {'Access-Control-Allow-Origin': '*',
                        'Access-Control-Allow-Headers': 'X-Bridge-Token, Content-Type',
                        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS'}
        self.errors = []
        context.route('**/*', self.route)
        page = self.page = context.new_page()
        page.set_default_timeout(5000)
        page.on('pageerror', lambda e: self.errors.append(e.stack or str(e)))
        self.video = page.locator(VIDEO)

    def route(self, route):
        request = route.request
        if request.url == ORIGIN:
            return route.fulfill(content_type='text/html; charset=utf-8', body=self.html)
        if request.is_navigation_request():
            self.navigations.append(request.url)
            return route.abort()
        if request.url in {item['media'] for item in ITEMS}:
            self.requests.append(request.url)
            headers = {'Accept-Ranges': 'bytes', 'Access-Control-Allow-Origin': '*'}
            span = request.headers.get('range')
            if span:
                first, last = span.removeprefix('bytes=').split('-', 1)
                start = int(first)
                end = min(int(last or len(self.clip)), len(self.clip) - 1)
                headers['Content-Range'] = f'bytes {start}-{end}/{len(self.clip)}'
                return route.fulfill(status=206, content_type='video/webm', headers=headers,
                                     body=self.clip[start:end + 1])
            return route.fulfill(content_type='video/webm', headers=headers, body=self.clip)
        url = urlsplit(request.url)
        if url.path in ('/discover', '/comments', '/comments/replies', '/resolve', '/ping', '/personal/load'):
            headers = self.headers
            if request.method == 'OPTIONS':
                return route.fulfill(status=204, headers=headers, body='')
            if url.path == '/personal/load':
                return route.fulfill(headers=headers, json=dict(ok=True, revision=1, data={}))
            if url.path == '/discover':
                body = request.post_data_json
                self.calls.append((request.method, request.headers.get('x-bridge-token'), body))
                if body['action'] == 'cancel':
                    return route.fulfill(headers=headers, json=dict(state='cancelled'))
                self.pending[body['request']] = route
                return
            self.queries.append((url.path, parse_qs(url.query)))
            aid = parse_qs(url.query).get('aweme_id', [''])[0]
            if url.path == '/ping':
                return route.fulfill(headers=headers, json=dict(ok=True))
            if url.path == '/resolve':
                if self.fail_resolve:
                    return route.abort()
                item = next((i for i in ITEMS if i['aweme_id'] == aid), None)
                if not item or parse_qs(url.query).get('source') != ['discover']:
                    return route.fulfill(headers=headers, json=dict(ok=False, err='unavailable'))
                return route.fulfill(headers=headers, json=dict(ok=True, kind='video', url=item['media'],
                                                              cache_expires_at=4102444800))
            return route.fulfill(headers=headers, json=dict(ok=True, cursor='0', has_more=False,
                                 comments=[dict(id='51', author='合成用户', reply_count=1, text='评论 ' + aid)]))
        route.abort()

    def tearDown(self):
        if self.page.is_visible('#play.on'):
            self.page.evaluate('closePlay()')
            self.page.wait_for_function('!document.fullscreenElement')
        for route in list(self.pending.values()):
            route.fulfill(headers=self.headers, json=dict(state='cancelled'))
        self.assertEqual(self.errors, [])
        ids = set()
        for method, token, body in self.calls:
            self.assertEqual((method, token), ('POST', 'synthetic-offline'))
            self.assertEqual(set(body), {'account', 'request', 'action'})
            self.assertEqual(body['account'], self.account)
            key = body['request']
            self.assertRegex(key, r'^[0-9a-f]{32}$')
            if body['action'] in ('feed', 'login'):
                self.assertNotIn(key, ids)
                ids.add(key)
            else:
                self.assertIn(body['action'], ('poll', 'cancel'))
                self.assertIn(key, ids)
        self.assertEqual(self.navigations, [])
        self.assertEqual(len(self.page.context.pages), 1)
        self.assertEqual(self.page.url, ORIGIN)
        self.assertEqual(self.page.locator('#play iframe').count(), 0)

    def desktop(self, host=True):
        p = self.page
        if host:
            p.add_init_script('window.chrome.webview = new EventTarget(); window.bridgeWindow = () => {};')
        p.add_init_script('''
          window.endedCount = 0;
          document.addEventListener('ended', e => {
            if (e.target.matches('#play video.vp')) endedCount++;
          }, true);
        ''')
        p.goto(ORIGIN)
        p.wait_for_selector('#grid .card')
        # The original player records watch history. Compare all other library collections.
        self.snapshot = 'JSON.stringify({...DATA, recent: undefined})'
        self.library = p.evaluate(self.snapshot)

    def wait_call(self, action, start=0, key=None):
        for _ in range(200):
            for _, _, body in self.calls[start:]:
                if body['action'] == action and (key is None or body['request'] == key):
                    return body['request']
            self.page.wait_for_timeout(15)
        self.fail((action, key, self.calls[start:]))

    def action(self, selector, action):
        start = len(self.calls)
        if selector == '#discoverLogin' and self.page.is_hidden(selector):
            if self.page.is_hidden('#playerHud'):
                self.page.keyboard.press('m')
            self.page.click('#plmore')
        if selector == 'Escape':
            self.page.keyboard.press('Escape')
        else:
            self.page.click(selector)
        if action:
            return self.wait_call(action, start)

    def open_feed(self):
        p = self.page
        session = self.action('#discoverFeed', 'feed')
        # The player must already be open before the first service response.
        self.assertTrue(p.is_visible('#play.on'))
        p.wait_for_function('document.fullscreenElement === document.querySelector("#play.on") && !!document.fullscreenElement')
        self.assertTrue(p.is_hidden('#playerHud'))
        self.assertTrue(p.evaluate('userBusy()'))
        self.assertEqual(p.locator('#play iframe, #discoverView[open]').count(), 0)
        return session

    def reply(self, session, items=None, state='items', **extra):
        route = self.pending.pop(session)
        route.fulfill(headers=self.headers, json=dict(state=state, items=items or [], **extra))

    def playing(self, item):
        p = self.page
        p.wait_for_function('''([selector, item]) => {
            const v = document.querySelector(selector);
            return playId === item.aweme_id && v && v.currentSrc === item.media &&
              v.videoWidth > 0 && !v.paused && !v.ended && v.currentTime > 0.05;
        }''', arg=[VIDEO, item])
        expect(self.video).to_be_visible()
        self.assertIn(item['media'], self.requests)
        # A short clip reaching its natural end must never pass a manual navigation check.
        self.assertEqual(p.evaluate('endedCount'), 0)
        self.assertEqual(p.evaluate(self.snapshot), self.library)

    def returned(self):
        p = self.page
        p.wait_for_function('!document.fullscreenElement && playId === null')
        expect(p.locator('#play')).to_be_hidden()
        expect(p.locator('#discoverFeed').locator('..')).to_be_focused()
        p.keyboard.press('Space')
        expect(p.locator('#play')).to_be_hidden()
        if p.evaluate('!!window.bridgeWindow'):
            expect(p.locator('#bar #windowControls')).to_be_visible()
        else:
            expect(p.locator('#bar #windowControls')).to_be_hidden()
        self.assertEqual(p.evaluate(self.snapshot), self.library)
        # Watch history may retain display metadata independently of library membership.
        self.assertEqual(p.evaluate('ids => ids.filter(id => ANYIDX[id] || IDX.bin?.[id])',
                                    [item['aweme_id'] for item in ITEMS]), [])

    def test_escape_restores_list_and_ignores_late_results(self):
        self.desktop()
        p = self.page
        p.click('#librarySidebar [data-tab="like"]')
        p.fill('#search', 'needle')
        p.wait_for_function('''ST[tab].q === 'needle' && searchRenderTimer === null &&
                            !document.querySelector('#grid[aria-busy=true]')''')
        p.evaluate('''async () => {
            await Promise.allSettled(document.querySelector('#grid').getAnimations({subtree:true})
              .filter(a => Number.isFinite(a.effect.getComputedTiming().endTime)).map(a => a.finished));
            scrollTo(0,200);
        }''')
        p.wait_for_function('scrollY === 200')
        snapshot = '[tab, ST[tab].q, document.querySelector("#search").value, ST[tab].focus, scrollY, playId]'
        before = p.evaluate(snapshot)
        old = self.open_feed()
        self.reply(old, ITEMS[:2])
        self.playing(ITEMS[0])
        self.action('Escape', None)
        self.returned()
        p.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        self.returned()
        self.assertEqual(p.evaluate(snapshot), before)
        current = self.open_feed()
        self.assertNotEqual(current, old)
        self.reply(current, ITEMS[2:4])
        self.playing(ITEMS[2])
        p.keyboard.press('ArrowRight')
        self.playing(ITEMS[3])
        self.assertNotIn(ITEMS[4]['media'], self.requests)
        self.action('Escape', None)
        self.returned()

    def test_player_controls_and_close(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:3])
        self.playing(ITEMS[0])
        p.keyboard.press('Control')
        expect(p.locator('#playerHud')).to_be_visible()
        expect(p.locator(RAIL + '#discoverRefresh')).to_be_visible()
        p.click('#play #plnext')
        self.playing(ITEMS[1])
        p.click('#play #plprev')
        self.playing(ITEMS[0])
        p.select_option('#play #plspeed', '1.5')
        expect(self.video).to_have_js_property('playbackRate', 1.5)
        p.click(RAIL + '#commentsToggle')
        expect(p.locator('#play #commentsPanel .comment')).to_contain_text('评论 ' + ITEMS[0]['aweme_id'])
        p.click(RAIL + '#commentsToggle')
        p.click(RAIL + '#plmore')
        self.action('#play #plclose', None)
        self.returned()

    def test_keyboard_and_wheel(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:3])
        self.playing(ITEMS[0])
        p.keyboard.press('Space')
        expect(self.video).to_have_js_property('paused', True)
        p.keyboard.press('Space')
        self.playing(ITEMS[0])
        volume = self.video.evaluate('v => v.volume')
        p.keyboard.press('ArrowDown')
        self.assertLess(self.video.evaluate('v => v.volume'), volume)
        p.keyboard.press('ArrowUp')
        self.assertAlmostEqual(self.video.evaluate('v => v.volume'), volume)
        self.playing(ITEMS[0])
        p.keyboard.press('ArrowRight')
        self.playing(ITEMS[1])
        p.keyboard.press('ArrowLeft')
        self.playing(ITEMS[0])
        self.video.hover()
        p.mouse.wheel(0, 240)
        self.playing(ITEMS[1])

    def test_refresh_replaces_batch_and_preserves_playback_on_failure(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:2])
        self.playing(ITEMS[0])
        p.keyboard.press('m')
        refresh = RAIL + '#discoverRefresh'
        session = self.action(refresh, 'feed')
        expect(p.locator(refresh)).to_have_attribute('aria-busy', 'true')
        self.reply(session, ITEMS[2:4])
        self.playing(ITEMS[2])
        for state in ('items', 'error'):
            video = self.video.element_handle()
            time = video.evaluate('v => v.currentTime')
            session = self.action(refresh, 'feed')
            expect(p.locator(refresh)).to_have_attribute('aria-busy', 'true')
            self.reply(session, [], state)
            expect(p.locator(refresh)).not_to_have_attribute('aria-busy', 'true')
            p.wait_for_function('([v,t]) => v.isConnected && !v.paused && v.currentTime > t + .1',
                                arg=[video, time])
            self.playing(ITEMS[2])
        p.keyboard.press('ArrowRight')
        self.playing(ITEMS[3])

    def test_empty_start_login_retry_and_close_while_loading(self):
        self.desktop()
        old = self.open_feed()
        self.assertEqual(self.action('Escape', 'cancel'), old)
        self.returned()
        session = self.open_feed()
        self.reply(old, ITEMS[4:])
        self.reply(session, [])
        expect(self.page.locator('#discoverRetry')).to_be_enabled()
        login = self.action('#discoverLogin', 'login')
        self.reply(login, state='expired')
        expect(self.page.locator('#discoverScan')).to_contain_text('过期')
        again = self.action('#discoverRescan', 'login')
        start = len(self.calls)
        reopened = self.action('#discoverCancel', 'feed')
        self.wait_call('cancel', start, again)
        self.reply(again, state='authenticated')
        self.reply(reopened, [], 'error')
        retry = self.action('#discoverRetry', 'feed')
        self.reply(retry, ITEMS[:3])
        self.playing(ITEMS[0])
        self.assertNotIn(ITEMS[4]['media'], self.requests)
        expect(self.page.locator('#discoverRetry')).to_be_hidden()
        expect(self.page.locator('#discoverLogin')).to_be_hidden()

    def test_end_of_batch_and_back(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:2])
        self.playing(ITEMS[0])
        p.keyboard.press('ArrowRight')
        self.playing(ITEMS[1])
        session = self.wait_call('feed', 1)
        p.keyboard.press('ArrowRight')
        self.reply(session, [ITEMS[1], ITEMS[2], ITEMS[2], ITEMS[3]])
        self.playing(ITEMS[2])
        p.keyboard.press('ArrowLeft')
        self.playing(ITEMS[1])
        self.action('Escape', None)
        self.returned()

    def test_discover_favorite_keeps_metadata_without_media_urls(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:3])
        self.playing(ITEMS[0])
        p.keyboard.press('m')
        p.click(RAIL + '#plfavorite')
        expect(p.locator('#plfavorite')).to_have_attribute('aria-pressed', 'true')
        self.action('Escape', None)
        p.wait_for_function('!playId && !document.fullscreenElement')
        p.reload()
        p.wait_for_selector('#grid .card')
        self.assertTrue(p.evaluate('id => inOneClip(id) && !ANYIDX[id]', ITEMS[0]['aweme_id']))
        self.assertEqual(p.evaluate('id => resolveRow(id).desc', ITEMS[0]['aweme_id']), ITEMS[0]['desc'])
        self.assertNotIn('douyinvod.com', p.evaluate('localStorage.getItem(discoverKey)'))
        p.click('#librarySidebar [data-tab="clips"]')
        p.click('#grid .card[data-id="' + ITEMS[0]['aweme_id'] + '"] .shot-play')
        p.wait_for_function('id => playId === id && curVideo()?.videoWidth > 0 && curVideo().currentTime > 0',
                            arg=ITEMS[0]['aweme_id'])
        expect(p.locator('#play.on')).to_be_visible()
        p.keyboard.press('m')
        expect(p.locator('#playerHud')).to_be_visible()
        expect(p.locator('#discoverRefresh')).to_be_hidden()
        expect(p.locator('#discoverLogin')).to_be_hidden()
        p.click(RAIL + '#commentsToggle')
        expect(p.locator('#commentsPanel .comment')).to_be_visible()
        self.assertEqual([q.get('source') for u, q in self.queries if u == '/comments'], [None])

    def test_managed_account_switch_rejects_late_login(self):
        self.account = 'synthetic-a'
        p = self.page
        p.add_init_script('''window.BRIDGE_ACCOUNT = {managed:true, id:'synthetic-a',
                           managerToken:'synthetic-manager', port:9021};''')
        self.desktop()
        p.wait_for_function('personalReady')
        old = self.open_feed()
        login = self.action('#discoverLogin', 'login')
        self.wait_call('cancel', key=old)
        self.reply(old, ITEMS[:3])
        p.evaluate("window.BRIDGE_ACCOUNT.id = 'synthetic-b'")
        self.reply(login, state='authenticated')
        self.wait_call('cancel', key=login)
        self.returned()
        self.assertEqual(self.requests, [])
        self.assertEqual(sum(body['action'] == 'feed' for _, _, body in self.calls), 1)

    def test_failed_resolve_never_opens_web_player(self):
        self.desktop(host=False)
        p = self.page
        self.fail_resolve = True
        self.reply(self.open_feed(), ITEMS[:3])
        expect(p.locator('#plstat')).to_contain_text('播放服务不可用')
        expect(p.locator('#play iframe')).to_have_count(0)
        self.assertEqual(self.requests, [])
        self.fail_resolve = False
        p.click('#play #plmore')
        p.click('#plretry button:first-child')
        self.playing(ITEMS[0])
        self.assertTrue(any(q.get('fresh') == ['1'] and q.get('source') == ['discover']
                            for path, q in self.queries if path == '/resolve'))

    def test_scan_success_replaces_guest_queue_cache_and_comments(self):
        self.desktop()
        p = self.page
        first = self.open_feed()
        self.reply(first, state='loading')
        self.wait_call('poll', key=first)
        self.reply(first, ITEMS[:2], authenticated=False)
        self.playing(ITEMS[0])
        append = self.wait_call('feed', 2)
        p.wait_for_function('preFwd && discoverFeed.media.size >= 2')
        if p.is_hidden('#playerHud'):
            p.keyboard.press('Alt')
        p.click(RAIL + '#commentsToggle')
        p.click('#commentsPanel .comment-reply-toggle')
        expect(p.locator('#commentsPanel .comment-replies .comment')).to_be_visible()
        for path in ('/comments', '/comments/replies'):
            self.assertIn((path, ['discover']), [(u, q.get('source')) for u, q in self.queries])
        p.click('#plmore')
        p.focus('#discoverLogin')
        p.keyboard.press('Space')
        expect(self.video).to_have_js_property('paused', True)
        expect(p.locator('#discoverScan')).to_be_hidden()
        self.assertFalse(any(body['action']=='login' for _, _, body in self.calls))
        p.keyboard.press('Space')
        self.playing(ITEMS[0])
        p.locator('#discoverLogin').press('Enter')
        login = self.wait_call('login')
        self.wait_call('cancel', key=append)
        expect(self.video).to_have_js_property('paused', True)
        qr = p.evaluate('document.createElement("canvas").toDataURL("image/png")')
        self.reply(login, state='qr', qr=qr)
        expect(p.locator('#discoverScan img')).to_be_visible()
        p.wait_for_function('document.querySelector("#discoverScan img").naturalWidth > 0')
        self.wait_call('poll', key=login)
        start = len(self.calls)
        self.reply(login, state='confirming')
        expect(p.locator('#discoverScan')).to_contain_text('确认')
        self.wait_call('poll', start, login)
        start = len(self.calls)
        self.reply(login, state='authenticated')
        fresh = self.wait_call('feed', start)
        self.reply(append, ITEMS[4:])
        self.assertTrue(p.evaluate('''!playId && !curVideo() && !preFwd && !preBwd && !preSelf &&
            !discoverFeed.media.size && !discoverFeed.byId.size && !playList().length && !roamHist.length'''))
        expect(p.locator('#commentsPanel .comment')).to_have_count(0)
        expect(p.locator('#discoverScan')).to_be_hidden()
        self.assertIsNone(p.locator('#discoverScan img').get_attribute('src'))
        before = len(self.queries)
        self.reply(fresh, ITEMS[1:4], authenticated=True)
        self.playing(ITEMS[1])
        self.assertTrue(p.evaluate('discoverFeed.authenticated'))
        self.assertIn([ITEMS[1]['aweme_id']], [q['aweme_id'] for u, q in self.queries[before:] if u == '/resolve'])
        self.assertEqual(p.evaluate('playList().map(d=>d.aweme_id)'), [i['aweme_id'] for i in ITEMS[1:4]])
        p.keyboard.press('ArrowRight')
        self.playing(ITEMS[2])
        p.keyboard.press('Escape')
        self.returned()

    def test_cancel_resumes_only_previously_playing_video(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:3])
        self.playing(ITEMS[0])
        for paused in (False, True):
            if paused:
                p.keyboard.press('Space')
            login = self.action('#discoverLogin', 'login')
            expect(self.video).to_have_js_property('paused', True)
            p.keyboard.press('ArrowRight')
            self.assertEqual(self.action('#discoverCancel', 'cancel'), login)
            self.reply(login, state='authenticated')
            expect(self.video).to_have_js_property('paused', paused)
            self.assertEqual(p.evaluate('playId'), ITEMS[0]['aweme_id'])
        self.assertEqual(sum(body['action'] == 'feed' for _, _, body in self.calls), 1)

    def test_verification_opens_local_account_settings_without_starting_task(self):
        self.account = 'synthetic-a'
        p = self.page
        p.add_init_script('''window.BRIDGE_ACCOUNT = {managed:true, id:'synthetic-a',
                           managerToken:'synthetic-manager', port:9021};''')
        tasks = []
        p.on('request', lambda r: tasks.append(r.url) if urlsplit(r.url).path.startswith('/accounts/') else None)
        self.desktop()
        p.wait_for_function('personalReady')
        self.reply(self.open_feed(), ITEMS[:3], authenticated=True)
        self.playing(ITEMS[0])
        login = self.action('#discoverLogin', 'login')
        self.reply(login, state='confirming')
        self.wait_call('poll', key=login)
        self.reply(login, state='verification')
        expect(p.locator('#discoverScan p')).to_have_text('抖音需要安全验证，请到设置的账号页重新验证')
        expect(p.locator('#discoverScan img')).to_be_hidden()
        self.assertTrue(p.evaluate('discoverFeed.authenticated'))
        p.get_by_role('button', name='去账号设置').click()
        p.wait_for_function('!document.fullscreenElement && playId === null && !discoverFeed')
        expect(p.locator('#play')).to_be_hidden()
        expect(p.locator('#discoverScan')).to_be_hidden()
        expect(p.locator('#set.on #account-panel')).to_be_visible()
        expect(p.locator('#setclose')).to_be_focused()
        self.assertEqual(tasks, [])
        self.assertEqual([body['action'] for _, _, body in self.calls], ['feed', 'login', 'poll'])

    def test_relogin_expiry_preserves_session_until_feed_expires(self):
        self.desktop()
        p = self.page
        self.reply(self.open_feed(), ITEMS[:3], authenticated=True)
        self.playing(ITEMS[0])
        self.reply(self.action('#discoverLogin', 'login'), state='expired')
        expect(p.locator('#discoverScan p')).to_contain_text('过期')
        self.assertTrue(p.evaluate('discoverFeed.authenticated'))
        self.reply(self.action('#discoverRescan', 'login'), state='verification')
        settings = p.get_by_role('button', name='去账号设置')
        expect(settings).to_be_visible()
        retry = self.action('#discoverRescan', 'login')
        expect(settings).to_be_hidden()
        self.reply(retry, state='mismatch')
        expect(p.locator('#discoverScan p')).to_contain_text('不匹配')
        p.click('#discoverCancel')
        self.playing(ITEMS[0])
        self.assertTrue(p.evaluate('discoverFeed.authenticated'))
        if p.is_hidden('#playerHud'):
            p.keyboard.press('Alt')
        self.reply(self.action('#discoverRefresh', 'feed'), state='expired')
        p.wait_for_function('discoverFeed.authenticated === false')

    def test_authenticated_empty_feed(self):
        self.desktop(host=False)
        self.reply(self.open_feed(), state='empty', authenticated=True)
        expect(self.page.locator('#discoverPending')).to_contain_text('暂时没有新推荐')
        self.assertTrue(self.page.evaluate('discoverFeed.authenticated'))

    def test_service_missing_and_scan_errors_stay_in_player(self):
        self.desktop(host=False)
        p = self.page
        self.pending.pop(self.open_feed()).abort()
        expect(p.locator('#discoverPending')).to_contain_text('播放服务不可用')
        selector = '#discoverLogin'
        for state, label in [('mismatch', '不匹配'), ('unknown', '无法核验'), ('busy', '繁忙'),
                             ('cancelled', '取消'), ('error', '失败'), ('qr', '二维码不可用')]:
            login = self.action(selector, 'login')
            self.reply(login, state=state, qr='https://invalid.example/qr')
            expect(p.locator('#discoverScan p')).to_contain_text(label)
            expect(p.locator('#discoverScan img')).to_be_hidden()
            selector = '#discoverRescan'
        login = self.action(selector, 'login')
        p.evaluate('document.exitFullscreen()')
        self.wait_call('cancel', key=login)
        self.reply(login, state='authenticated')
        self.returned()
        expect(p.locator('#discoverScan')).to_be_hidden()

    def test_deadlines_cancel_hung_requests(self):
        p = self.page
        p.clock.install()
        self.desktop()
        feed = self.open_feed()
        p.clock.fast_forward(55001)
        self.wait_call('cancel', key=feed)
        expect(p.locator('#discoverPending')).to_contain_text('超时')
        login = self.action('#discoverLogin', 'login')
        p.clock.fast_forward(260001)
        self.wait_call('cancel', key=login)
        expect(p.locator('#discoverScan')).to_contain_text('超时')
        expect(p.locator('#discoverRescan')).to_be_enabled()

    def test_browser_button(self):
        self.desktop(host=False)
        p = self.page
        entry = p.locator('button#discoverFeed')
        expect(entry).to_be_visible()
        self.assertIsNone(entry.get_attribute('href'))
        session = self.open_feed()
        expect(p.locator('#discoverLogin')).to_be_visible()
        self.reply(session, ITEMS[:3])
        self.playing(ITEMS[0])
        if p.is_hidden('#playerHud'):
            p.keyboard.press('Alt')
        expect(p.locator('#playerHud')).to_be_visible()
        expect(p.locator('#plopen')).to_be_hidden()
        p.keyboard.press('Shift+o')
        p.keyboard.press('Escape')
        self.returned()


if __name__ == '__main__':
    unittest.main()
