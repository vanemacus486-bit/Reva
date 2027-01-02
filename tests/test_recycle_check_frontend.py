"""Headless Edge recycle UI against synthetic media, API responses and an in-memory page."""
import io
import json
from pathlib import Path
import socket
import struct
import unittest
from urllib.parse import urlsplit
import wave
import zlib

from playwright.sync_api import expect, sync_playwright

from diagnostics.ui_interactions_offline import fixture_html

ACCOUNT = 'a' * 32
TOKEN = 'synthetic-offline'
CLIP = Path(__file__).with_name('fixtures') / 'playback_keyboard.webm'
RECOVERED = '400000000'
MANUAL = '400000001'


def stamp():
    def chunk(tag, data):
        return struct.pack('!I', len(data)) + tag + data + struct.pack('!I', zlib.crc32(tag + data))

    header = struct.pack('!2I5B', 101, 100, 8, 0, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(bytes(102 * 100))) + chunk(b'IEND', b'')


def silent_audio():
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        audio.writeframes(bytes(8000))
    return buffer.getvalue()


class RecycleCheckFrontendTests(unittest.TestCase):
    def setUp(self):
        reserved = self.enterContext(socket.socket())
        reserved.bind(('127.0.0.1', 0))
        port = reserved.getsockname()[1]
        self.origin = f'http://127.0.0.1:{port}'
        self.html = fixture_html(3).replace('<head>', '<head><script>'
            f'window.BRIDGE_ACCOUNT = {{id:{json.dumps(ACCOUNT)}, port:{port}}};'
            '</script>', 1)
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(channel='msedge', headless=True, args=[
            '--mute-audio', '--disable-background-networking', '--no-proxy-server',
            '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost'])
        self.addCleanup(browser.close)
        context = browser.new_context(service_workers='block', viewport={'width': 1280, 'height': 800})
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.page.set_default_timeout(7000)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.calls = []
        self.confirmations = []
        self.requests = []
        self.online = True
        self.state = 'idle'
        self.candidates = []
        self.payload = None
        self.rows = []
        self.clip = CLIP.read_bytes()
        self.audio = silent_audio()
        context.route('**/*', self.route)
        self.progress = self.page.locator('#recycleCheckProgress')
        self.check = self.page.locator('#recycleCheck')
        self.history = self.page.locator('#recycleCheckHistory')
        self.dialog = self.page.locator('#recycleCheckLog')

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        if f'{url.scheme}://{url.netloc}' != self.origin:
            return route.abort()
        self.requests.append(url.path)
        if url.path == '/fixture':
            return route.fulfill(content_type='text/html; charset=utf-8', body=self.html)
        if url.path == '/ping':
            return route.fulfill(json={'ok': True}) if self.online else route.abort()
        if url.path == '/media/video.webm':
            return route.fulfill(content_type='video/webm', body=self.clip)
        if url.path == '/media/audio.wav':
            return route.fulfill(content_type='audio/wav', body=self.audio)
        if url.path == '/stamp.png' and self.state == 'complete' and self.payload:
            return route.fulfill(content_type='image/png', body=stamp())
        if url.path == '/Bridge-data.js' and self.payload:
            return route.fulfill(content_type='application/javascript', body='window.__BRIDGE_DATA = ' + self.payload)
        if url.path in ('/excluded', '/downloads'):
            return route.fulfill(json={'ok': True, 'ids': [], 'items': []})
        if url.path != '/recycle/check' or not self.online:
            return route.abort()

        payload = request.post_data_json
        self.assertEqual(payload['account'], ACCOUNT)
        self.assertEqual(request.headers.get('x-bridge-token'), TOKEN)
        self.calls.append(payload['action'])
        action = payload['action']
        response = {'ok': True, 'account': ACCOUNT}
        if action == 'history':
            offset = payload['offset']
            return route.fulfill(json={**response, 'records': self.rows[offset:offset + 40],
                                       'more': offset + 40 < len(self.rows)})
        if action == 'start':
            self.state = 'running'
        elif action == 'confirm':
            ticket, _ = self.candidates.pop(0)
            self.assertEqual(payload['id'], 'check-1')
            self.assertEqual(payload['ticket'], ticket)
            self.confirmations.append((ticket, payload['decoded']))
            if not self.candidates:
                self.state = 'refresh_failed'
        elif action == 'refresh':
            self.assertEqual(payload['id'], 'check-1')
            self.state = 'complete'
        candidate = None
        if self.state == 'running' and self.candidates:
            ticket, path = self.candidates[0]
            candidate = {'ticket': ticket, 'id': RECOVERED, 'url': self.origin + path}
        return route.fulfill(json={**response, 'state': self.state, 'id': 'check-1', 'candidate': candidate,
                                   'total': 2, 'checked': len(self.confirmations),
                                   'restored': int(self.state in ('refresh_failed', 'complete'))})

    def load(self):
        self.page.goto(self.origin + '/fixture')
        guide = self.page.locator('#account-guide')
        later = guide.get_by_role('button', name='稍后')
        if guide.is_visible():
            later.click()

    def open_bin(self):
        self.page.locator('.tab[data-tab="bin"]').click()
        expect(self.check).to_be_visible()
        expect(self.check).to_be_enabled()

    def test_frames_and_refresh_retry_survive_reload_and_hot_swap_cards(self):
        self.load()
        expect(self.check).to_be_hidden()
        self.open_bin()
        expect(self.page.locator(f'#grid .card[data-id="{RECOVERED}"]')).to_be_visible()
        self.payload = self.page.evaluate('''([restored, manual]) => {
            const work = DATA.bin.find(d => d.aweme_id === restored);
            const data = {fav:[work], like:[work], bin:DATA.bin.filter(d => d.aweme_id === manual), hot:[]};
            const batches = Object.fromEntries(Object.entries(data).map(([key, rows]) => [key,
              [{name:'synthetic', q:'2026Q4', count:rows.length, ids:rows.map(d => d.aweme_id)}]]));
            return JSON.stringify({build:1, shell:SHELL_VER, data, batches, cats:CAT_META});
        }''', [RECOVERED, MANUAL])
        self.candidates = [('video', '/media/video.webm'), ('audio', '/media/audio.wav')]
        self.page.evaluate('''() => {
            const play = HTMLMediaElement.prototype.play;
            window.mediaProbes = [];
            HTMLMediaElement.prototype.play = function() {
              mediaProbes.push([this.muted, this.defaultMuted, this.volume, this.playsInline]);
              return play.call(this);
            };
        }''')
        self.check.press('Space')
        expect(self.check).to_have_text('重试刷新')
        expect(self.progress).to_have_text('已恢复 1 条，刷新失败')
        self.assertEqual(self.confirmations, [('video', True), ('audio', False)])
        self.assertEqual(self.page.evaluate('mediaProbes'), [[True, True, 0, True]] * 2)
        self.load()
        self.open_bin()
        expect(self.check).to_have_text('重试刷新')
        self.check.click()
        expect(self.progress).to_have_text('检查 2 条，恢复 1 条 · 可回原列表继续观看，已恢复作品见「检查记录」')
        expect(self.page.locator(f'#grid .card[data-id="{RECOVERED}"]')).to_have_count(0)
        expect(self.page.locator(f'#grid .card[data-id="{MANUAL}"]')).to_be_visible()
        for source in ('fav', 'like'):
            self.page.locator(f'.tab[data-tab="{source}"]').click()
            expect(self.page.locator(f'#grid .card[data-id="{RECOVERED}"]')).to_be_visible()
            expect(self.check).to_be_hidden()
        self.assertEqual(self.calls.count('start'), 1)
        self.assertEqual(self.calls.count('refresh'), 1)
        self.assertIn('/Bridge-data.js', self.requests)
        self.assertEqual(self.errors, [])

    def test_opening_bin_resumes_running_check_and_history_uses_native_focus(self):
        self.state = 'running'
        self.candidates = [('resume', '/media/audio.wav')]
        self.rows = [{'id': RECOVERED, 'title': '<b>作品</b>', 'at': '2026-12-31T01:02:03+00:00',
                      'sources': ['fav', 'like'], 'result': 'restored', 'after': 'original'}] + [
            {'id': str(i), 'result': 'login' if i == 1 else 'network' if i == 2 else 'manual',
             'after': 'bin', 'sources': []} for i in range(1, 41)]
        self.load()
        self.open_bin()
        self.assertNotIn('start', self.calls)
        self.assertEqual(self.confirmations, [('resume', False)])
        self.history.press('Enter')
        expect(self.dialog).to_be_visible()
        expect(self.page.locator('#recycleCheckLogClose')).to_be_focused()
        items = self.dialog.locator('li')
        expect(items.first).to_contain_text(f'<b>作品</b>（{RECOVERED}）')
        expect(items.first).to_contain_text('回收站 → 收藏、喜欢 · 已恢复，检查时确认可播放')
        expect(items.nth(1)).to_contain_text('登录无法确认')
        expect(items.nth(2)).to_contain_text('网络请求失败')
        expect(items).to_have_count(40)
        self.page.locator('#recycleCheckLogMore').click()
        expect(items).to_have_count(41)
        expect(items.last).to_contain_text('手动移入，保留')
        self.page.keyboard.press('Escape')
        expect(self.dialog).to_be_hidden()
        expect(self.history).to_be_focused()
        self.assertEqual(self.errors, [])

    def test_unavailable_service_has_retry_and_no_capability_disables_controls(self):
        self.load()
        self.open_bin()
        self.page.evaluate('ensureCats = async () => false')
        self.check.click()
        expect(self.progress).to_contain_text('连接中断')
        self.history.click()
        expect(self.dialog.get_by_role('status')).to_have_text('读取失败')
        more = self.page.locator('#recycleCheckLogMore')
        expect(more).to_have_text('重试读取')
        self.page.evaluate('ensureCats = async () => true')
        more.click()
        expect(self.dialog.get_by_role('status')).to_have_text('还没有检查记录')
        self.page.evaluate('window.BRIDGE_AUTH = null; window.bridgeRecycleView(true)')
        expect(self.dialog).to_be_hidden()
        expect(self.check).to_be_disabled()
        expect(self.history).to_be_disabled()
        self.assertNotIn('start', self.calls)
        self.assertEqual(self.errors, [])
