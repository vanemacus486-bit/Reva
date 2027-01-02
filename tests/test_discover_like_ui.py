"""Local likes, using a muted offline browser and an isolated SQLite database."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect
from reva import discover_likes
from tests import test_discover as fixture

FIRST, SECOND = fixture.ITEMS[:2]
LOCAL = '#tabs [data-tab="localLikes"]'
LIKE = '#tabs [data-tab="like"]'


class DiscoverLikeTests(unittest.TestCase):
    base = fixture.DiscoverTests
    setUpClass = classmethod(base.setUpClass.__func__)
    desktop = base.desktop
    open_feed = base.open_feed
    action = base.action
    wait_call = base.wait_call
    reply = base.reply
    playing = base.playing
    returned = base.returned

    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parents[1])))
        self.enterContext(patch.multiple(discover_likes, ACCOUNT='legacy', HOME=home, DATA=home/'douyin_data'))
        self.base.setUp(self)
        self.likes = []
        self.fail = False
        self.heart = self.page.locator('#discoverLike')
        self.mix = self.page.locator('#localLikesMix')
        self.card = self.page.locator('#grid .card[data-id="' + FIRST['aweme_id'] + '"]')

    def route(self, route):
        req = route.request
        if urlsplit(req.url).path != '/discover/likes':
            return self.base.route(self, route)
        if req.method == 'OPTIONS':
            return route.fulfill(status=204, headers=self.headers, body='')
        body = req.post_data_json
        self.likes.append(body)
        if self.fail:
            return route.abort()
        route.fulfill(headers=self.headers, json=discover_likes.dispatch(body))

    def tearDown(self):
        self.base.tearDown(self)
        for payload in self.likes:
            self.assertEqual(payload['account'], 'legacy')
            self.assertIn(payload['action'], ('list','like','remove','mix'))
            if payload['action'] == 'like':
                self.assertEqual(set(payload['item']), set(discover_likes._FIELDS))
        self.assertNotIn('login', [r[2]['action'] for r in self.calls])

    def start_feed(self, authenticated=False):
        self.desktop()
        self.page.wait_for_function('localLikesReady')
        self.before = self.page.evaluate('JSON.stringify(DATA.like)')
        self.reply(self.open_feed(), fixture.ITEMS, authenticated=authenticated)
        self.playing(FIRST)
        expect(self.page.locator('#discoverTools,#discoverControls,#discoverLikesPending')).to_have_count(0)
        expect(self.heart).to_be_hidden()

    def exit(self):
        self.page.keyboard.press('Escape')
        self.page.wait_for_function('!playId && !document.fullscreenElement')

    def test_guest_add_hide_mix_reload_play_remove(self):
        self.start_feed()
        p = self.page
        p.keyboard.press('l')
        expect(self.heart).to_have_attribute('aria-pressed', 'true')
        expect(self.heart).to_be_hidden()
        p.keyboard.press('Alt')
        expect(p.locator('#playerHud .player-rail > #discoverLike')).to_be_visible()
        expect(self.heart.locator('svg')).to_have_css('fill','rgb(255, 66, 103)')
        p.keyboard.press('Alt')
        expect(self.heart).to_be_hidden()
        self.exit()
        expect(p.locator('#n-like')).to_have_text('25')
        expect(p.locator('#n-localLikes')).to_have_text('1')
        p.click(LIKE)
        expect(self.card).to_have_count(1)
        expect(self.card).to_contain_text('本地点赞')
        # A local-only like often has no cached cover. Its source must still be visible.
        expect(self.card.locator('.thumbfail')).to_be_visible()
        badge = self.card.locator('[data-local]')
        viewport = p.viewport_size
        for width in (viewport['width'], 390, 320):
            p.set_viewport_size({'width': width, 'height': viewport['height']})
            expect(badge).to_be_visible()
            self.assertTrue(badge.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        p.set_viewport_size(viewport)
        p.click(LOCAL)
        expect(self.card).to_be_visible()
        expect(self.mix).to_be_checked()
        self.mix.click()
        expect(p.locator('#n-like')).to_have_text('24')
        self.assertEqual(p.evaluate('JSON.stringify(DATA.like)'), self.before)
        p.click(LIKE)
        expect(self.card).to_have_count(0)
        p.reload()
        p.wait_for_function('localLikesReady')
        p.click(LOCAL)
        expect(self.mix).not_to_be_checked()
        expect(self.card).to_be_visible()
        self.card.locator('.shot-play').click()
        expect(self.video).to_be_visible()
        expect(self.heart).to_be_hidden()
        self.exit()
        self.mix.click()
        expect(p.locator('#n-like')).to_have_text('25')
        self.card.get_by_text('取消点赞',exact=True).click()
        expect(p.locator('#n-localLikes')).to_have_text('0')
        expect(self.card).to_have_count(0)
        self.assertEqual(p.evaluate('JSON.stringify(DATA.like)'), self.before)
        self.assertEqual([b['action'] for b in self.likes], ['list','like','mix','list','mix','remove'])

    def test_synced_duplicate_is_never_removed(self):
        self.start_feed(True)
        p = self.page
        self.video.dblclick()
        expect(self.heart).to_have_attribute('aria-pressed','true')
        self.exit()
        aid = FIRST['aweme_id']
        p.evaluate('''id=>{
          const data=structuredClone(DATA), batches=structuredClone(BATCH_META);
          const first=data.like[0]; delete first.localLike; first.desc='正式同步';
          batches.like[0].ids.unshift(id); batches.like[0].count++;
          applyPayload({build:dataBuild+1, data, batches, cats:structuredClone(CAT_META)});
        }''',aid)
        p.click(LOCAL)
        expect(self.card).to_have_count(1)
        self.card.get_by_text('取消点赞',exact=True).click()
        expect(p.locator('#n-localLikes')).to_have_text('0')
        p.click(LIKE)
        expect(self.card).to_have_count(1)
        expect(self.card).to_contain_text('正式同步')
        expect(p.locator('#n-like')).to_have_text('25')

    def test_heart_toggle_no_polling(self):
        self.start_feed(True)
        p = self.page
        # The two-second fixture can otherwise advance while the two standalone
        # Ctrl taps settle. The like and arrow assertions refer to the first ID.
        self.video.evaluate('v => v.pause()')
        for key in ['Alt','m','m','Control','Control']:
            visible = p.is_visible('#playerHud')
            p.keyboard.press(key)
            if key == 'Control':
                p.wait_for_function('ctrlTapTimer === 0')
            for selector in ('#playerHud','#discoverLike','#plfavorite','#discoverRefresh'):
                expect(p.locator(selector)).to_be_visible(visible=not visible)
        self.assertEqual(p.evaluate('playId'), FIRST['aweme_id'])
        self.heart.click()
        expect(self.heart).to_have_attribute('aria-pressed','true')
        p.keyboard.press('ArrowRight')
        p.wait_for_function('id=>playId===id',arg=SECOND['aweme_id'])
        expect(self.heart).to_have_attribute('aria-pressed','false')
        p.keyboard.press('ArrowLeft')
        expect(self.heart).to_have_attribute('aria-pressed','true')
        p.keyboard.press('l')
        expect(self.heart).to_have_attribute('aria-pressed','false')
        p.wait_for_timeout(1700)
        self.assertEqual([b['action'] for b in self.likes], ['list','like','remove'])

    def test_save_error_no_false_heart(self):
        self.start_feed()
        self.fail=True
        with self.page.expect_event('requestfailed', predicate=lambda req: req.url.endswith('/discover/likes')):
            self.page.keyboard.press('l')
        self.page.wait_for_function('!document.querySelector("#discoverLike").disabled')
        expect(self.heart).to_have_attribute('aria-pressed','false')
        expect(self.page.locator('#n-localLikes')).to_have_text('0')


if __name__ == '__main__':
    unittest.main()
