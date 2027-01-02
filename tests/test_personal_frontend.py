"""Edge frontend regression against the personal API dispatcher in temporary account roots."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from reva.accounts import Registry
from reva import personal
from diagnostics.ui_interactions_offline import ORIGIN, fixture_html

A, B, C = 'a' * 32, 'b' * 32, 'c' * 32
PORT = 39022
TOKEN = 'fixture-personal'
FIRST = '100000000'
SECOND = '100000001'
NOW = datetime.fromisoformat('2027-01-01T12:00:00+08:00')
OLD = int(datetime.fromisoformat('2026-12-31T12:00:00+08:00').timestamp())
EARLIER = OLD - 86400
EXPIRED = int(datetime.fromisoformat('2026-12-25T12:00:00+08:00').timestamp())
MEDIA = ORIGIN + 'personal-test.webm'
PIXEL = ORIGIN + 'personal-test.png'
PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082')


def main():
    with (TemporaryDirectory(prefix='localbox-personal-ui-') as tmp, sync_playwright() as pw,
          patch.object(personal, 'datetime', wraps=datetime) as clock):
        clock.now.return_value = datetime.fromtimestamp(NOW.timestamp())
        registry = Registry(Path(tmp))
        registry.path.write_text(json.dumps({'version': 1, 'active': B, 'accounts': [
            {'id': 'legacy'}, {'id': A}, {'id': B}, {'id': C}]}), encoding='utf-8')
        manager = SimpleNamespace(registry=registry)
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run', '--mute-audio'])
        context = browser.new_context(viewport={'width': 1200, 'height': 850}, timezone_id='Asia/Shanghai',
                                      service_workers='block')
        context.set_default_timeout(6000)
        media = (Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'playback_keyboard.webm').read_bytes()
        # Stretch the two-second fixture to eight seconds by scaling its WebM timestamps.
        timecode_scale = bytes.fromhex('2ad7b1830f4240')
        assert media.count(timecode_scale) == 1
        media = media.replace(timecode_scale, bytes.fromhex('2ad7b1833d0900'))
        html = fixture_html(4).replace('<script src="bridge-account.js"></script>', '''<script>
          const aid = new URL(location.href).searchParams.get('id');
          window.BRIDGE_ACCOUNT = {id:aid, managed:true, managerPort:39022, managerToken:'fixture-personal'};
          if (aid !== 'legacy') {
            const prefix = 'bridge.account.' + aid + '.';
            const shared = new Set(['bridge.theme','bridge.cols','bridge.setwide']);
            for (const name of ['getItem','setItem','removeItem']) {
              const original = Storage.prototype[name];
              Storage.prototype[name] = function(key, ...args){
                return original.call(this, String(key).startsWith('bridge.') && !shared.has(key) ? prefix + key : key, ...args);
              };
            }
          }
        </script>''')
        request_log, errors = [], []
        failures, held_requests, switch_requests = {}, [], []

        def service(action, account, **body):
            return personal.dispatch(manager, 'POST', '/personal/' + action, {'account': account, **body})

        def route(request):
            url = urlsplit(request.request.url)
            if request.request.url == MEDIA:
                range_header = request.request.headers.get('range')
                if range_header:
                    start, end = range_header.removeprefix('bytes=').split('-', 1)
                    first, last = int(start), int(end) if end else len(media) - 1
                    request.fulfill(status=206, content_type='video/webm', body=media[first:last + 1],
                                    headers={'content-range': f'bytes {first}-{last}/{len(media)}',
                                             'accept-ranges': 'bytes'})
                else:
                    request.fulfill(content_type='video/webm', body=media, headers={'accept-ranges': 'bytes'})
            elif request.request.url == PIXEL:
                request.fulfill(content_type='image/png', body=PNG)
            elif url.hostname == urlsplit(ORIGIN).hostname and url.path == '/':
                request.fulfill(content_type='text/html; charset=utf-8', body=html)
            elif url.port == PORT and url.path == '/accounts':
                request.fulfill(json={'ok': True, 'accounts': [
                    {'id': a, 'verified': True, 'name': a[:8]} for a in (A, B, C, 'legacy')],
                    'active': B, 'task': {'state': 'idle'}})
            elif url.port == PORT and url.path == '/accounts/switch':
                switch_requests.append(request.request.post_data_json)
                request.fulfill(status=503, json={'ok': False, 'message': 'unexpected account switch'})
            elif url.port == PORT and url.path.startswith('/personal/'):
                assert request.request.method == 'POST'
                assert request.request.headers['x-bridge-token'] == TOKEN
                body = request.request.post_data_json
                action = url.path.rsplit('/', 1)[-1]
                request_log.append((action, body))
                if failures.get((action, body['account'])) == 'hold':
                    held_requests.append(request)
                    return
                if failures.get((action, body['account'])):
                    request.fulfill(status=503, json={'ok': False, 'message': 'fixture unavailable'})
                else:
                    result, status = service(action, **body)
                    request.fulfill(status=status, json=result)
            else:
                request.abort()

        context.route('**/*', route)
        page = context.new_page()
        page.clock.set_fixed_time(NOW)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.add_init_script('''(fixture => {
          const {a,b,c,old,earlier,expired,first,second} = fixture;
          if (sessionStorage.fixtureSeeded) return;
          sessionStorage.fixtureSeeded = '1';
          const put = (key, value) => localStorage[key] = JSON.stringify(value);
          const prefix = id => 'bridge.account.' + id + '.';
          put('bridge.recent', [{id:'legacy-entry',t:old}]);
          localStorage['bridge.theme'] = 'light';
          put(prefix(a) + prefix(a) + 'bridge.recent', [{id:first,t:old},{id:'missing',t:old-1}]);
          put(prefix(a) + 'bridge.recent', [{id:second,t:earlier},{id:first,t:earlier-1},{id:'expired',t:expired}]);
          put(prefix(a) + prefix(a) + 'bridge.clips', {version:1,folders:[],items:[
            {vid:first,folderId:'old',addedAt:old},{vid:first,folderId:'other',addedAt:earlier}]});
          put(prefix(a) + 'bridge.vol', {v:0.4,m:false});
          put(prefix(b) + 'bridge.recent', [{id:'stale-b',t:old}]);
          localStorage[prefix(c) + 'bridge.recent'] = '{invalid';
        })(''' + json.dumps({
            'a': A, 'b': B, 'c': C, 'old': OLD, 'earlier': EARLIER, 'expired': EXPIRED,
            'first': FIRST, 'second': SECOND}) + ')')

        def goto(account):
            page.goto(ORIGIN + '?id=' + account)
            page.wait_for_selector('#grid .card')

        def settled():
            page.wait_for_function('personalReady && !personalLoading && !personalDirty() && !personalSaving')

        def data(account=A):
            return service('load', account)[0]['data']

        def maintenance():
            page.locator('#setopen').click()
            page.locator('#set .snav [data-pane=misc]').click()

        def close_player():
            page.keyboard.press('Escape')
            page.wait_for_function('!playBox.classList.contains("on") && !document.fullscreenElement')

        assert service('save', B, revision=0, data={'history': [{'id': 'server-b', 't': OLD}]})[1] == 200
        failures['load', A] = True
        goto(A)
        expect(page.locator('#toast')).to_contain_text('个人数据未载入')
        assert data() is None and not any(action == 'save' for action, _ in request_log)
        maintenance()
        failures.pop(('load', A))
        page.locator('#personalRetry').click()
        settled()
        migrated = data()
        assert [e['id'] for e in migrated['history']] == [FIRST, 'missing', SECOND, FIRST]
        first_save = next(body for action, body in request_log if action == 'save')
        assert first_save['data']['history'] == migrated['history']
        assert [e['vid'] for e in migrated['clips']['items']] == [FIRST]
        assert migrated['settings'] == {'volume': {'v': .4, 'm': False}}
        assert page.evaluate('localStorage[acctPref()+acctPref()+"bridge.recent"]')
        assert page.evaluate('volLevel') == .4
        assert not errors, errors

        page.locator('#setclose').click()
        page.locator('#librarySidebar .tab[data-tab=recent]').click()
        expect(page.locator('#recentDate option')).to_have_count(2)
        expect(page.locator('#grid .card')).to_have_count(2)
        page.locator('#grid .card.dead [data-action=recent-del]').click()
        settled()
        assert all(e['id'] != 'missing' for e in data()['history'])
        dates = page.locator('#recentDate option').evaluate_all('options => options.map(o => o.value)')
        page.locator('#recentDate').select_option(dates[1])
        page.locator(f'.card[data-id="{FIRST}"] [data-action=recent-del]').click()
        settled()
        assert [e['t'] for e in data()['history'] if e['id'] == FIRST] == [OLD]

        # Resolve through the ordinary player. A delayed resolver result after close cannot be a view.
        page.evaluate('''media => {
          resolverUp = true; _plog = () => {}; ensurePreload = () => {};
          window.finishResolve = null;
          resolveUrl = () => new Promise(resolve => {window.finishResolve = () => resolve({ok:true,kind:'video',url:media});});
        }''', MEDIA)
        page.locator(f'.card[data-id="{SECOND}"] .shot-play').click()
        page.wait_for_function('!!window.finishResolve')
        close_player()
        page.evaluate('finishResolve()')
        expect(page.locator('#play video')).to_have_count(0)
        assert [e['id'] for e in data()['history']] == [FIRST, SECOND]

        page.evaluate('media => {resolveUrl = () => Promise.resolve({ok:true,kind:"video",url:media});}', MEDIA)
        page.locator(f'.card[data-id="{SECOND}"] .shot-play').click()
        page.wait_for_function('curVideo()?.currentTime > 0 && !curVideo().paused')
        settled()
        assert [e['id'] for e in data()['history']] == [SECOND, FIRST, SECOND]
        duration = page.evaluate('curVideo().duration')
        assert duration > 4, duration
        page.evaluate('curVideo().playbackRate=0.25;curVideo().currentTime=3')
        page.wait_for_function('curVideo() && !curVideo().seeking && curVideo().currentTime >= 3')
        close_player()
        settled()
        saved = data()['progress'][SECOND]
        assert saved['position'] >= 3
        track = page.locator(f'.card[data-id="{SECOND}"] .watch-track')
        expect(track).to_be_visible()
        ratio = track.evaluate('el => parseFloat(getComputedStyle(el, "::before").width) / el.getBoundingClientRect().width')
        assert abs(ratio - saved['position'] / saved['duration']) < .01, (ratio, saved)
        page.locator(f'.card[data-id="{SECOND}"] .shot-play').click()
        page.wait_for_function('curVideo()?.currentTime >= 3 && !curVideo().paused', timeout=2400)
        close_player()
        settled()
        assert [e['id'] for e in data()['history']] == [SECOND, FIRST, SECOND]

        page.evaluate('image => {resolveUrl = () => Promise.resolve({ok:true,kind:"album",url:image,images:[{url:image}]});}', PIXEL)
        page.locator('#recentDate').select_option(dates[0])
        page.locator(f'.card[data-id="{FIRST}"] .shot-play').click()
        page.wait_for_function('watchSession?.started && !!screenBox().querySelector("img.vp")?.naturalWidth')
        close_player()
        settled()
        assert sum(e['id'] == FIRST for e in data()['history']) == 2

        maintenance()
        page.evaluate('setCols(5, true)')
        page.locator('#personalBackup').click()
        expect(page.locator('#personalStatus')).to_contain_text('备份已保存：')
        backup = page.locator('#personalStatus').inner_text().split('：', 1)[1]
        assert Path(backup).is_file()
        backed_up = data()
        assert backed_up['settings']['columns'] == 5
        page.locator('#setclose').click()
        page.locator('#recentClear').click()
        page.locator('#m3cancel').click()
        assert data() == backed_up
        page.locator('#recentClear').click()
        page.locator('#m3go').click()
        settled()
        assert data()['history'] == [] and data()['clips'] == backed_up['clips']
        maintenance()
        backup_file = Path(backup)
        page.locator('#personalPath').fill(str(backup_file.with_name('missing-' + backup_file.name)))
        page.locator('#personalRestore').click()
        page.locator('#m3go').click()
        expect(page.locator('#personalStatus')).to_contain_text('找不到该备份文件')
        assert data()['history'] == []
        snapshot = json.loads(backup_file.read_bytes())['snapshot']
        snapshot['data']['history'].append({'id': 'expired-import', 't': EXPIRED})
        backup_file.write_bytes(personal._encode(personal._archive(snapshot)))
        page.locator('#personalPath').fill(backup)
        page.locator('#personalRestore').click()
        page.locator('#m3go').click()
        expect(page.locator('#personalStatus')).to_contain_text('已恢复。')
        assert data() == backed_up
        page.locator('#setclose').click()
        expect(page.locator('#recentDate option')).to_have_count(3)

        # A different window commits first. Retry replays only this page's edit over that state.
        old_state = service('load', A)[0]
        assert service('save', A, revision=old_state['revision'],
                       data={**old_state['data'], 'following': ['from-other-window']})[1] == 200
        page.evaluate('clipToggle("100000001")')
        expect(page.locator('#toast')).to_contain_text('个人数据未保存')
        assert [e['vid'] for e in data()['clips']['items']] == [FIRST]
        maintenance()
        page.locator('#personalRetry').click()
        settled()
        assert data()['following'] == ['from-other-window']
        assert [e['vid'] for e in data()['clips']['items']] == [SECOND, FIRST]

        # A save in flight can acknowledge only the changes included in its payload.
        failures['save', A] = 'hold'
        page.evaluate('applyTheme("light", true)')
        page.wait_for_function('!!personalSaving')
        expect(page.locator('#personalStatus')).to_have_text('尚有更改待保存。')
        page.evaluate('setCols(6, true)')
        failures.pop(('save', A))
        assert held_requests
        pending_save = held_requests.pop()
        result, status = service('save', **pending_save.request.post_data_json)
        pending_save.fulfill(status=status, json=result)
        settled()
        assert data()['settings']['theme'] == 'light' and data()['settings']['columns'] == 6

        # A failed write keeps the account switch from dropping pending data.
        failures['save', A] = True
        page.evaluate('setCols(8, true)')
        expect(page.locator('#personalStatus')).to_contain_text('个人数据未保存')
        page.locator('#set .snav [data-pane=accounts]').click()
        page.locator('#account-list .account-row').filter(has_text=B[:8]).get_by_text('切换', exact=True).click()
        expect(page.locator('#account-status')).to_contain_text('还有更改待保存')
        assert not switch_requests and data()['settings']['columns'] == 6
        failures.pop(('save', A))
        page.locator('#set .snav [data-pane=misc]').click()
        page.locator('#personalRetry').click()
        settled()
        assert data()['settings']['columns'] == 8

        writes = sum(action == 'save' for action, _ in request_log)
        goto(A)
        settled()
        assert sum(action == 'save' for action, _ in request_log) == writes
        goto(B)
        settled()
        assert sum(action == 'save' for action, _ in request_log) == writes
        assert page.evaluate('recent.map(e => e.id)') == ['server-b']
        assert page.locator('html').get_attribute('data-theme') == 'dark'
        expect(track).to_have_count(0)

        # Re-enter the first account, remount a feed card, then change items before closing.
        goto(A)
        settled()
        page.evaluate("setTab('fav')")
        expect(track).to_be_visible()
        page.evaluate("setTab('like'); setTab('fav')")
        expect(track).to_be_visible()
        page.evaluate('''media => {
          resolverUp = true; _plog = () => {}; ensurePreload = () => {};
          resolveUrl = () => Promise.resolve({ok:true, kind:'video', url:media});
          window.savedCover = document.querySelector('#grid .card[data-id="100000001"] .shot-play');
        }''', MEDIA)
        page.locator(f'.card[data-id="{SECOND}"] .shot-play').click()
        page.wait_for_function('curVideo()?.currentTime >= 3 && !curVideo().paused && !curVideo().seeking')
        page.evaluate('curVideo().playbackRate=0.25; curVideo().currentTime=5')
        page.wait_for_function('curVideo().currentTime >= 5 && !curVideo().seeking')
        page.evaluate('stepPlay(-1)')
        page.wait_for_function('id => playId === id && curVideo()?.readyState >= 2', arg=FIRST)
        settled()
        saved = data()['progress'][SECOND]
        assert saved['position'] == 5
        ratio = track.evaluate('el => parseFloat(getComputedStyle(el, "::before").width) / el.getBoundingClientRect().width')
        assert abs(ratio - saved['position'] / saved['duration']) < .01, (ratio, saved)
        close_player()
        page.evaluate('render()')
        assert page.evaluate('window.savedCover.isConnected')
        page.locator(f'.card[data-id="{SECOND}"] .shot-play').click()
        page.wait_for_function('curVideo()?.currentTime >= 5 && !curVideo().paused && !curVideo().seeking')
        page.evaluate('''() => {
          const v = curVideo(); v.addEventListener('ended', () => window.finishedClip = true, {once:true});
          v.playbackRate = 2; v.currentTime = v.duration - .5;
        }''')
        page.wait_for_function('window.finishedClip')
        close_player()
        settled()
        assert SECOND not in data().get('progress', {})
        expect(track).to_have_count(0)
        goto(A)
        settled()
        expect(track).to_have_count(0)
        goto(C)
        expect(page.locator('#toast')).to_contain_text('个人数据未载入')
        assert data(C) is None
        assert page.evaluate('localStorage[acctPref()+"bridge.recent"]') == '{invalid'

        failures['load', A] = 'hold'
        goto(A)
        page.wait_for_function('personalLoading')
        assert held_requests
        page.evaluate('BRIDGE_ACCOUNT.id = "' + B + '"')
        held_requests.pop().fulfill(json=service('load', A)[0])
        expect(page.locator('#toast')).to_contain_text('页面账号已变化')
        assert page.evaluate('recent.length') == 0
        goto('legacy')
        settled()
        assert data('legacy')['history'] == [{'id': 'legacy-entry', 't': OLD}]
        assert page.locator('html').get_attribute('data-theme') == 'light'

        # Simulate a long suspension and refocus without a page reload or a new play.
        page.locator('#librarySidebar .tab[data-tab=recent]').click()
        expect(page.locator('#recentDate option')).to_have_count(1)
        other_state = registry.base(A) / personal.STATE
        other_bytes = other_state.read_bytes()
        resumed = datetime.fromisoformat('2027-01-07T12:00:00+08:00')
        clock.now.return_value = datetime.fromtimestamp(resumed.timestamp())
        page.clock.set_fixed_time(resumed)
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        expect(page.locator('#recentDate option')).to_have_count(0)
        settled()
        stored = json.loads((registry.base('legacy') / personal.STATE).read_bytes())
        assert stored['data']['history'] == []
        assert other_state.read_bytes() == other_bytes
        assert not errors, errors
        browser.close()
    print('PASS personal migration, playback history and progress, backup/restore, conflict retry, account isolation')


if __name__ == '__main__':
    main()
