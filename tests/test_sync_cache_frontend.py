"""Headless generated-page coverage for sync cache settings, sources and offline playback."""
import json
from pathlib import Path
import re
import socket
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from diagnostics.ui_interactions_offline import fixture_html
from tests.support import launch

ACCOUNT = 'a' * 32
TOKEN = 'synthetic-offline'
MANUAL = '100000000'
RECYCLED = '400000000'
UPSTREAM = 'https://video.fixture.invalid/' + RECYCLED
CLIP = Path(__file__).with_name('fixtures') / 'playback_keyboard.webm'


class SyncCacheFrontendTests(unittest.TestCase):
    def setUp(self):
        # Reserve a unique origin without starting a service. Every request is intercepted.
        reserved = self.enterContext(socket.socket())
        reserved.bind(('127.0.0.1', 0))
        port = reserved.getsockname()[1]
        self.origin = f'http://127.0.0.1:{port}'
        self.url = self.origin + '/fixture'
        self.downloads_url = self.origin + '/downloads'
        self.media_url = self.origin + '/downloads/media/' + 's' * 43
        self.clip = CLIP.read_bytes()
        self.cache_enabled = True
        self.blocked = []
        self.errors = []

        html = fixture_html(1).replace('<script src="bridge-account.js"></script>',
            f'<script>window.BRIDGE_ACCOUNT = {json.dumps({"id": ACCOUNT, "port": port})};</script>', 1)
        before, declaration, tail = html.partition('const DATA = ')
        data, end = json.JSONDecoder().raw_decode(tail)
        # Match generated bin rows: works removed from the online lists carry a recycle tag.
        data['bin'][0].update(url=UPSTREAM, tag='已删除', window='2027-01-01 · 已删除（原收藏）')
        self.html = before + declaration + json.dumps(data, ensure_ascii=False) + tail[end:]
        self.items = [
            self.download_row(MANUAL, '合成测试视频', 'manual', 'm'),
            self.download_row(RECYCLED, '已回收测试视频', 'sync', 's'),
        ]

        pw = self.enterContext(sync_playwright())
        browser = launch(pw, args=['--no-first-run', '--mute-audio', '--disable-background-networking',
                                   '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND'])
        self.addCleanup(browser.close)
        self.context = browser.new_context(service_workers='block', viewport={'width': 1280, 'height': 800})
        self.addCleanup(self.context.close)
        self.context.route('**/*', self.route)
        self.context.on('request', self.record_blocked)
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.addCleanup(self.assertEqual, self.errors, [])

    def download_row(self, aid, title, source, media_token):
        return {'aweme_id': aid, 'desc': title, 'source': source, 'state': 'ready',
                'media_kind': 'video', 'duration_ms': 2000, 'bytes': len(self.clip),
                'media': {'ok': True, 'kind': 'video', 'id': aid,
                          'url': self.downloads_url + '/media/' + media_token * 43}}

    def record_blocked(self, request):
        url = urlsplit(request.url)
        if f'{url.scheme}://{url.netloc}' != self.origin or url.path == '/resolve':
            self.blocked.append(request.url)

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        if f'{url.scheme}://{url.netloc}' != self.origin:
            return route.abort()
        if url.path == '/fixture':
            return route.fulfill(content_type='text/html; charset=utf-8', body=self.html)
        if url.path == '/ping':
            return route.fulfill(json={'ok': True, 'account': ACCOUNT})
        if url.path == '/excluded':
            return route.fulfill(json={'ok': True, 'ids': []})
        if url.path == '/log':
            return route.fulfill(status=204)
        if request.url == self.media_url and request.method in ('GET', 'HEAD'):
            return self.serve_clip(route)
        if request.url != self.downloads_url or request.method != 'POST':
            return route.abort()
        body = request.post_data_json
        action = body.get('action')
        if body.get('account') != ACCOUNT or request.headers.get('x-bridge-token') != TOKEN:
            return route.fulfill(status=403, json={'ok': False})
        if action == 'list':
            return route.fulfill(json={'ok': True, 'account': ACCOUNT, 'items': self.items})
        if action == 'cache_set' and type(body.get('enabled')) is bool:
            self.cache_enabled = body['enabled']
        elif action != 'cache_get':
            return route.fulfill(status=400, json={'ok': False})
        return route.fulfill(json={'ok': True, 'account': ACCOUNT, 'enabled': self.cache_enabled})

    def serve_clip(self, route):
        request = route.request
        size = len(self.clip)
        headers = {'accept-ranges': 'bytes', 'content-length': str(size)}
        if request.method == 'HEAD':
            return route.fulfill(status=200, content_type='video/webm', headers=headers)
        requested = request.headers.get('range')
        if requested is None:
            return route.fulfill(content_type='video/webm', headers=headers, body=self.clip)
        match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
        if match:
            start = int(match[1])
            end = min(int(match[2]) if match[2] else size - 1, size - 1)
            if start <= end:
                headers.update({'content-range': f'bytes {start}-{end}/{size}',
                                'content-length': str(end - start + 1)})
                return route.fulfill(status=206, content_type='video/webm', headers=headers,
                                     body=self.clip[start:end + 1])
        return route.fulfill(status=416, headers={'content-range': f'bytes */{size}'})

    def load(self, reload=False):
        if reload:
            self.page.reload()
        else:
            self.page.goto(self.url)
        later = self.page.locator('#account-guide').get_by_role('button', name='稍后')
        if later.is_visible():
            later.click()
        expect(self.page.locator('#grid .card').first).to_be_visible()

    def open_cache_settings(self):
        self.page.locator('#setopen').click()
        checkbox = self.page.locator('#syncCacheEnabled')
        expect(checkbox).to_be_attached()
        pane = checkbox.evaluate('el => el.closest(".pane")?.dataset.pane')
        if pane and not checkbox.is_visible():
            self.page.locator(f'#set .snav [data-pane="{pane}"]').click()
        expect(checkbox).to_be_visible()
        expect(checkbox).to_be_enabled()
        return checkbox

    def download_response(self, action):
        def matches(response):
            request = response.request
            return (response.url == self.downloads_url and request.method == 'POST' and
                    request.post_data_json.get('action') == action)

        return self.page.expect_response(matches)

    def assert_cache_exchange(self, response, action, enabled):
        expected = {'account': ACCOUNT, 'action': action}
        if action == 'cache_set':
            expected['enabled'] = enabled
        self.assertEqual(response.request.post_data_json, expected)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json(), {'ok': True, 'account': ACCOUNT, 'enabled': enabled})

    def test_settings_read_toggle_and_reload(self):
        for reload, stored, change in ((False, True, False), (True, False, True), (True, True, None)):
            with self.subTest(reload=reload, stored=stored):
                with self.download_response('cache_get') as read:
                    self.load(reload=reload)
                    checkbox = self.open_cache_settings()
                self.assert_cache_exchange(read.value, 'cache_get', stored)
                expect(checkbox).to_be_checked(checked=stored)
                if change is not None:
                    with self.download_response('cache_set') as write:
                        checkbox.click()
                    self.assert_cache_exchange(write.value, 'cache_set', change)
                    expect(checkbox).to_be_checked(checked=change)

    def test_local_tab_shows_source_per_download(self):
        self.load()
        tab = self.page.locator('.tab[data-tab="downloads"]')
        expect(tab.get_by_text('本地', exact=True)).to_be_visible()
        tab.click()
        cards = self.page.locator('#grid .card')
        for aid, label in ((MANUAL, '主动下载'), (RECYCLED, '同步缓存')):
            card = self.page.locator(f'#grid .card[data-id="{aid}"]')
            expect(card).to_be_visible()
            expect(card).to_contain_text(label)
        expect(cards).to_have_count(2)

    def test_bin_updates_when_a_pending_video_becomes_ready(self):
        ready = self.items[1]
        self.items[1] = dict(ready, state='downloading', media=None)
        self.load()
        self.page.locator('.tab[data-tab="bin"]').click()
        expect(self.page.locator('#n-downloads')).to_have_text('2')
        button = self.page.locator(f'#grid .card[data-id="{RECYCLED}"] .shot-play')
        expect(button).to_have_accessible_name(re.compile('去原页'))
        self.items[1] = ready
        expect(button).to_have_accessible_name(re.compile('本地播放'))

    def test_recycled_video_plays_local_media_without_upstream(self):
        self.load()
        self.page.locator('.tab[data-tab="bin"]').click()
        expect(self.page.locator('#n-downloads')).to_have_text('2')
        card = self.page.locator(f'#grid .card[data-id="{RECYCLED}"]')
        expect(card).to_contain_text('已删除')
        self.addCleanup(self.assertEqual, self.blocked, [], 'Playback attempted to reach upstream')
        with self.page.expect_response(lambda response: response.url == self.media_url and
                                       response.request.method == 'GET') as media:
            card.locator('.shot-play').click()
        self.assertIn(media.value.status, (200, 206))
        video = self.page.locator('#play video')
        expect(video).to_be_visible()
        self.page.wait_for_function('''url => Array.from(document.querySelectorAll('#play video')).some(
            video => video.currentSrc === url && video.readyState >= 2 && video.currentTime > 0 && !video.paused
        )''', arg=self.media_url)
        self.assertEqual(self.context.pages, [self.page], 'Playback opened another page')
