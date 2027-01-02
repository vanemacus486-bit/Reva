"""Opt-in private WebView2 test. Run with -B -m tests.test_downloads_desktop --desktop."""
import argparse
import json
import os
import time
from unittest.mock import patch

from reva import sync_cache
from tests import test_discover_desktop as fixture
from tests.test_dashboard import item, snapshot, dashboard_html
from tests.test_dashboard_desktop import offline_environment, private_home, verify_endpoint
from tests.test_downloads import ROOT, VIDEO, ALBUM, RETRY, CLIP, Response, service, resolve, wait, downloads

CACHED = item(4, '2026-04-05')['aweme_id']

PROBE = r'''
(() => {
 const $ = s => document.querySelector(s);
 const visible = el => el?.getClientRects().length && getComputedStyle(el).visibility === 'visible';
 const click = s => {
   const el = $(s);
   if (!visible(el) || el.disabled) throw Error('missing control ' + s);
   el.click();
 };
 const until = async (fn, msg) => {
   const deadline = performance.now() + 9000;
   while (!fn()) {
     if (fixtureErrors.length) throw Error(fixtureErrors.join(', '));
     if (performance.now() > deadline) {
       const status = ['#downloadsStatus', '#organizeDialog output', '#syncCacheStatus'];
       throw Error(msg + ' ' + status.map(s => $(s)?.textContent || '').join(' '));
     }
     await new Promise(resolve => setTimeout(resolve, 60));
   }
 };
 const local = el => el?.currentSrc.startsWith(RESOLVER + '/downloads/media/');
 const card = id => `#grid .card[data-id="${id}"] `;
 const play = id => click(card(id) + '.shot-play');
 const video = () => $('#play.on .player-media video.vp');
 const picture = i => $('#play.on img.vp[data-index="'+i+'"]');
 const idle = () => $('#downloadsRefresh')?.getAttribute('aria-disabled') === 'false';
 const source = id => $(card(id) + '.download-state')?.textContent || '';
 const toggle = '#set.on #syncCacheEnabled';
 const setting = enabled => visible($(toggle)) && !$(toggle).disabled && $(toggle).checked === enabled;
 async function openSetting(enabled) {
   click('#setopen');
   click('#setnav [data-pane="accounts"]');
   await until(() => setting(enabled), `sync cache did not load as ${enabled}`);
 }
 async function saveSetting(before, after) {
   await openSetting(before);
   click(toggle);
   await until(() => setting(after), `sync cache did not save as ${after}`);
   click('#setclose');
   await until(() => !$('#set.on'), 'close settings');
   await openSetting(after);
   click('#setclose');
 }
 async function closePlayer() {
   closePlay();
   await until(() => !$('#play.on'), 'close player');
 }
 async function advancingVideo(id) {
   await until(() => playId === id && local(video()) && video().videoWidth > 0 &&
     !video().paused && video().currentTime > .08, `local video decode ${id}`);
   const el = video(), src = el.currentSrc, start = el.currentTime;
   await until(() => playId === id && video() === el && el.currentSrc === src &&
     !el.paused && el.currentTime > start + .12, `local video clock stalled ${id}`);
   return [start, el.currentTime];
 }
 let clock, binClock, pages = 0;
 window.addEventListener('error', e => fixtureErrors.push(e.message));
 window.addEventListener('unhandledrejection', e => fixtureErrors.push(String(e.reason)));
 chrome.webview.addEventListener('message', async event => {
   const step = event.data?.fixtureStep;
   if (!Number.isInteger(step)) return;
   try {
     if (step === 0 && !offline) {
       click(card(ids[0]) + '[data-action="download"]');
       await until(() => DATA.downloads.length === 1 && idle(), 'single');
       click('#libraryOrganize'); click('#orgAll'); click('#orgDownload');
       await until(() => $('#organizeDialog output').textContent.includes('已提交 3'), 'batch');
       click('#orgClose');
     }
     if (step === 0) {
       click('[data-tab="downloads"]');
       await until(() => ids.slice(0, 2).every(id => $(card(id) + '[data-state=ready]')), 'download cards');
       if (!offline) {
         await until(() => idle() && $(card(ids[2]) + '[data-state=failed]'), 'failed card');
         click(card(ids[2]) + '[data-action=download]');
       }
       await until(() => idle() && ids.every(id => $(card(id) + '[data-state=ready]')), 'retry');
       if (!$('#downloadsFolder')?.textContent.includes('downloads')) throw Error('missing folder');
     }
     if (step === 0) {
       if (!$('[data-tab="downloads"]').textContent.includes('本地')) throw Error('missing local tab');
       if (!source(ids[0]).includes('主动下载')) throw Error('missing manual source');
       if (offline && !source(cached).includes('同步缓存')) throw Error('missing sync source');
     }
     if (!offline && step === 1) await saveSetting(false, true);
     if (offline && step === 1) {
       await saveSetting(true, false);
       play(ids[0]);
       clock = await advancingVideo(ids[0]);
     }
     if (offline && step === 2) {
       await closePlayer();
       play(ids[1]);
       await until(() => local(picture(0)) && picture(0).naturalWidth, 'first image'); pages++;
     }
     if (offline && step === 3) {
       setPlayerHud(true);
       await until(() => $('#imgnext')?.getClientRects().length, 'gallery controls');
       click('#imgnext');
       await until(() => local(picture(1)) && picture(1).naturalWidth, 'second image'); pages++;
     }
     if (offline && step === 4) {
       await closePlayer();
       click('[data-tab="bin"]');
       await until(() => {
         const button = $(card(cached) + '.shot-play');
         return tab === 'bin' && visible(button) && !button.querySelector('.play-hint.external');
       }, 'bin card did not offer local playback');
       play(cached);
       binClock = await advancingVideo(cached);
       await closePlayer();
     }
     if (fixtureErrors.length) throw Error(fixtureErrors.join(', '));
     if (step < 4) window.fixtureReady = step;
     else await fetch(RESOLVER+'/result',{method:'POST',body:JSON.stringify({ok:true,pages,clock,binClock})});
   } catch (e) {
     await fetch(RESOLVER+'/result',{method:'POST',body:JSON.stringify({ok:false,step,error:String(e),errors:fixtureErrors,tab,cards:document.querySelectorAll('#grid .card').length})});
   }
 });
})();
'''


def document(origin, offline):
    rows = [dict(item(i, '2026-04-05'), author_uid='123') for i in ([5] if offline else [1, 2, 3])]
    archived = [dict(item(4, '2026-04-05'), author_uid='123', sources='收藏', dead=True,
                     url='https://offline.invalid/synthetic-bin')] if offline else []
    initial = snapshot(100, rows, [], [], archived)
    inputs = dict(offline=offline, ids=[VIDEO, ALBUM, RETRY], cached=CACHED)
    probe = 'const {offline, ids, cached} = ' + json.dumps(inputs) + ';\n' + PROBE
    with patch('tests.test_dashboard.snapshots', return_value=[initial]):
        html = dashboard_html(origin, probe)
    return html.replace("media-src 'none';", f'media-src {origin} blob:;').replace("img-src 'self'", f"img-src {origin} 'self'")


def exercise(home, srv, offline):
    port = srv.server_port
    origin = f'http://127.0.0.1:{port}'
    verify_endpoint(port)
    home.mkdir()
    with patch.object(fixture, 'synthetic_html', return_value=document(origin, offline)):
        page = fixture.prepare(home, origin)
    with patch.object(fixture, 'environment', offline_environment), fixture.hidden_host(home, port) as alive:
        smoke_path = home / 'desktop/smoke-result.json'
        deadline = time.monotonic() + 65
        verified = False
        while time.monotonic() < deadline:
            assert not srv.errors, srv.errors
            if not verified and smoke_path.is_file():
                try:
                    smoke = json.loads(smoke_path.read_text('utf-8-sig'))
                except (PermissionError, json.JSONDecodeError):
                    pass
                else:
                    assert smoke['ok'] and not smoke['resolverOwned'] and smoke['url'] == page.as_uri(), smoke
                    assert smoke['pid'] == smoke['ping']['pid'] == smoke['nativePing']['pid'] == os.getpid(), smoke
                    verified = True
            if verified and srv.result is not None:
                break
            assert alive(), 'isolated WebView2 host exited before reporting'
            time.sleep(.08)
        else:
            raise TimeoutError(f'WebView2 result timed out (native smoke verified: {verified})')
        assert srv.result['ok'], srv.result
        if offline:
            assert srv.result['pages'] == 2, srv.result
            for sample in ('clock', 'binClock'):
                start, end = srv.result[sample]
                assert start > .08 and end > start + .12, srv.result
        print('PASS', 'offline restart' if offline else 'single/batch/retry and settings', srv.result, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', required=True, action='store_true')
    parser.parse_args()
    runs = ROOT / '_runs'
    fixture.check(os.name == 'nt' and __debug__, 'Windows with Python assertions enabled required')
    fixture.check(runs.resolve() == runs and runs.drive.endswith(':'), 'redirected runs directory')
    runs.mkdir(exist_ok=True)
    calls = []

    def upstream(aid):
        calls.append(aid)
        if aid == RETRY and calls.count(aid) == 1:
            raise OSError('synthetic outage')
        return resolve(aid)

    with private_home(runs) as private:
        base = private.resolve() / 'synthetic-account'
        with service(base) as srv, patch.object(downloads, '_resolve', side_effect=upstream), patch.object(downloads, '_open_remote', Response):
            exercise(private / 'first', srv, False)
            assert len(wait(srv)) == 3 and calls == [VIDEO, ALBUM, RETRY, RETRY], calls
            assert sync_cache.is_enabled(base, 'legacy'), 'enabled setting did not persist on disk'
            sync_cache.publish_sync(base, 'legacy', [dict(aweme_id=CACHED, media_kind='video')])
            deadline = time.monotonic() + 8
            while CACHED not in calls and time.monotonic() < deadline:
                time.sleep(.05)
            result = wait(srv)[CACHED]
            assert (result['state'], result['source']) == ('ready', 'sync')
            for aid in (VIDEO, RETRY, CACHED):
                assert (base / 'downloads' / '视频' / aid / 'video.webm').read_bytes() == CLIP
        with service(base) as srv, patch.object(downloads, '_resolve', side_effect=AssertionError) as res, \
                patch.object(downloads, '_open_remote', side_effect=AssertionError) as net:
            exercise(private / 'offline', srv, True)
            res.assert_not_called()
            net.assert_not_called()
            assert not sync_cache.is_enabled(base, 'legacy'), 'disabled setting did not persist on disk'


if __name__ == '__main__':
    main()
