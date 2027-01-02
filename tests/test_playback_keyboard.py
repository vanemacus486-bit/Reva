"""Real Edge/WebView2 keyboard regression, synthetic data and decoded video only.
Run: venv/Scripts/python.exe test_playback_keyboard.py [--repro]
Run: venv/Scripts/python.exe test_playback_keyboard.py --suite interaction  (focused headless checks)
Run --desktop --suite native-short to stage ONE short-lived native window probe.
Run --desktop to stage a built host in a self-cleaning synthetic directory.
An already isolated host can also be supplied with --desktop-exe <path>.
No real library, profile, network media, or playback log is used.
"""
import argparse
import base64
from io import BytesIO
import json
from pathlib import Path
import shutil
import socket
import tempfile
import subprocess
import time
from urllib.request import build_opener, ProxyHandler
import wave

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright
from diagnostics.ui_interactions_offline import fixture_html, ORIGIN
from tests.test_player_seek import route_fixture


FALLBACK_CLOCK_JS = r"""
(() => {
  if (window.__kbFakeClock) return;
  const state = { now: Date.now(), perf: performance.now(), timers: new Map(), nextId: 1 };
  const toMs = value => { const n = Number(value); return Number.isFinite(n) && n > 0 ? n : 0; };
  const invoke = timer => {
    try { typeof timer.fn === 'function' ? timer.fn(...timer.args) : (0, eval)(String(timer.fn)); }
    catch (error) { console.error(error); }
  };
  window.setTimeout = (fn, delay = 0, ...args) => {
    const id = state.nextId++;
    state.timers.set(id, { at: state.now + toMs(delay), fn, args, interval: null });
    return id;
  };
  window.clearTimeout = id => { state.timers.delete(Number(id)); };
  window.setInterval = (fn, delay = 0, ...args) => {
    const id = state.nextId++;
    const interval = Math.max(1, toMs(delay));
    state.timers.set(id, { at: state.now + interval, fn, args, interval });
    return id;
  };
  window.clearInterval = window.clearTimeout;
  Date.now = () => state.now;
  try { Object.defineProperty(performance, 'now', { value: () => state.perf, configurable: true }); } catch (_) {}
  window.__kbFakeClock = {
    advance(ms) {
      const target = state.now + toMs(ms);
      let guard = 0;
      while (guard++ < 100000) {
        let bestId = null, best = null;
        for (const [id, timer] of state.timers) {
          if (timer.at > target) continue;
          if (!best || timer.at < best.at || (timer.at === best.at && id < bestId)) { best = timer; bestId = id; }
        }
        if (!best) break;
        const delta = Math.max(0, best.at - state.now);
        state.now += delta; state.perf += delta;
        if (best.interval != null) best.at = state.now + best.interval;
        else state.timers.delete(bestId);
        invoke(best);
      }
      const rest = Math.max(0, target - state.now);
      state.now += rest; state.perf += rest;
    }
  };
})();
"""


class VirtualClock:
    """Deterministic timer advance for HUD waits; never silently skipped.

    Preferred: Playwright's page.clock (install + run_for). If the installed
    Playwright lacks that API (or --clock-mode fallback is requested), an
    equivalent fake timer shim is installed and self-tested. If neither passes
    the self-test the focused suite fails loudly instead of skipping checks.
    """

    def __init__(self, page, mode='auto'):
        self.page = page
        api = getattr(page, 'clock', None)
        have_api = api is not None and all(callable(getattr(api, name, None)) for name in ('install', 'run_for'))
        if mode in ('auto', 'playwright') and have_api:
            try:
                api.install()
                self.mode = 'playwright'
                self._selftest()
                return
            except Exception:
                if mode == 'playwright':
                    raise
                raise RuntimeError('Playwright clock self-test failed; refusing to skip focused checks')
        if mode == 'playwright':
            raise RuntimeError('Playwright page.clock install/run_for is unavailable in this Playwright version')
        self.page.evaluate(FALLBACK_CLOCK_JS)
        self.mode = 'fallback'
        self._selftest()

    def advance(self, milliseconds):
        value = int(milliseconds)
        if self.mode == 'playwright':
            self.page.clock.run_for(value)
        else:
            self.page.evaluate('ms => window.__kbFakeClock.advance(ms)', value)

    def wait_for(self, expression, timeout, arg=None, step=100):
        elapsed = 0
        while True:
            if self.page.evaluate(expression, arg):
                return
            if elapsed >= timeout:
                break
            chunk = min(step, timeout - elapsed)
            self.advance(chunk)
            elapsed += chunk
        if self.page.evaluate(expression, arg):
            return
        raise PlaywrightTimeoutError('Virtual clock wait timed out after %dms: %s' % (timeout, expression))

    def _selftest(self):
        self.page.evaluate('''() => {
            window.__kbClockProbe = {fired: 0, cleared: 0};
            setTimeout(() => { window.__kbClockProbe.fired = 1; }, 1000);
            const cancelled = setTimeout(() => { window.__kbClockProbe.cleared = 1; }, 400);
            clearTimeout(cancelled);
            window.__kbClockStart = Date.now();
        }''')
        early = self.page.evaluate('window.__kbClockProbe.fired')
        self.advance(1000)
        result = self.page.evaluate('({fired: __kbClockProbe.fired, cleared: __kbClockProbe.cleared, elapsed: Date.now() - __kbClockStart})')
        self.page.evaluate('delete window.__kbClockProbe; delete window.__kbClockStart')
        if early or result['fired'] != 1 or result['cleared'] != 0 or result['elapsed'] < 1000:
            raise RuntimeError('Virtual clock self-test failed: %r' % (result,))


def check_hud_idle(page, context, check, reset, clock):
    page.evaluate("setTab('like')")
    reset()
    url = ORIGIN + 'hud-seek.webm'
    context.route(url, lambda route: route_fixture(route, ''))
    page.evaluate("""url => {
        window.hudKeyboardMedia=keyboardMedia; keyboardMedia=url;
        openPlay('300000001');
    }""", url)
    page.wait_for_function('curVideo()?.readyState >= 2 && curVideo().duration === 10')
    page.evaluate('curVideo().pause()')
    page.evaluate('curVideo().loop=true; focusPlayer(); setPlayerHud(false)')
    page.mouse.move(12, 12)
    check('clean mode ignores pointer movement', page.locator('#playerHud').is_hidden())
    page.keyboard.down('m')
    page.keyboard.down('m')
    page.keyboard.up('m')
    check('M ignores repeat', page.evaluate('playerOperationMode && playerHudVisible()'))
    for _ in range(4):
        page.keyboard.press('m')
    check('rapid M presses settle in the expected mode', page.evaluate('playerOperationMode && playerHudVisible()'))
    clock.advance(3200)
    check('paused player keeps its HUD visible', page.evaluate('playerHudVisible()'))
    page.evaluate('keyTransitions=[]')
    page.keyboard.press('Space')
    page.wait_for_function('!curVideo().paused && keyTransitions.includes("play")')
    clock.advance(2700)
    check('playing HUD stays visible before three seconds', page.evaluate('playerHudVisible()'))
    clock.wait_for('!playerHudVisible()', timeout=1800)
    clock.wait_for('playerHud.hidden', timeout=1800)
    page.keyboard.press('m')
    page.mouse.move(11, 11)
    check('M after fade wakes operation controls immediately', page.evaluate(
        'playerOperationMode && playerHudVisible() && !playerHud.hidden'))
    page.keyboard.press('ControlRight')
    clock.advance(400)
    page.mouse.move(12, 12)
    check('Ctrl on visible HUD returns to clean mode and prevents pointer wake', page.evaluate(
        '!playerOperationMode && playerHud.hidden && document.activeElement === playerViewport'))
    page.keyboard.press('ControlLeft')
    clock.advance(400)
    check('Ctrl tap from clean mode opens controls like M', page.evaluate(
        'playerOperationMode && playerHudVisible() && !playerHud.hidden'))
    page.keyboard.down('ControlLeft')
    page.keyboard.press('a')
    page.keyboard.up('ControlLeft')
    page.evaluate("window.getSelection()?.removeAllRanges()")
    check('Ctrl combos do not toggle controls', page.evaluate('playerOperationMode && playerHudVisible()'))
    clock.wait_for('playerHud.hidden', timeout=4500)
    page.mouse.move(11, 11)
    check('pointer wakes a faded HUD', page.evaluate('playerOperationMode && playerHudVisible()'))
    clock.wait_for('playerHud.hidden', timeout=4500)
    page.keyboard.press('Tab')
    focus_state = """() => ({focus:document.activeElement.id || document.activeElement.className,
        shown:playerHudVisible(), dialogs:['modal3','modal2','modal','catrule','set','play']
            .filter(id=>document.getElementById(id).classList.contains('on'))})"""
    check('Tab wakes a faded HUD and focuses a control', page.evaluate(
        'playerHudVisible() && playerHud.contains(document.activeElement)'), page.evaluate(focus_state))
    page.locator('#plmute').focus()
    check('keyboard volume focus exposes the slider', page.locator('#vtrack').is_visible())
    page.keyboard.press('Tab')
    check('Tab enters the volume slider', page.locator('#vtrack').evaluate('e => document.activeElement === e'),
          page.evaluate(focus_state))
    clock.advance(3200)
    check('keyboard focus holds the playing HUD', page.evaluate('playerHudVisible()'))
    page.keyboard.press('m')
    page.keyboard.press('m')
    page.locator('#plmute').hover()
    position = page.locator('#ctrack').bounding_box()
    clock.advance(3200)
    check('hover holds the playing HUD', page.evaluate('playerHudVisible()'))
    check('volume popup leaves the progress box fixed', position == page.locator('#ctrack').bounding_box())
    for selector in ('#vtrack', '#ctrack'):
        if selector == '#vtrack':
            page.locator('#plmute').hover()
        slider = page.locator(selector)
        slider.hover(position={'x': 10, 'y': 14})
        box = slider.bounding_box()
        page.mouse.down()
        page.mouse.move(box['x'] + box['width'] * .85, box['y'] - 45, steps=4)
        clock.advance(3200)
        check(f'{selector} drag holds HUD outside its bounds', page.evaluate('playerHudVisible() && hudDrag !== null'))
        if selector == '#ctrack':
            page.evaluate('curVideo().pause()')
        page.mouse.up()
        if selector == '#ctrack':
            page.wait_for_function('!curVideo().seeking')
            seek = page.evaluate("""() => ({time:curVideo().currentTime, duration:curVideo().duration,
                fraction:Number(document.getElementById('ctrack').value)/1000})""")
            check('progress drag seeks to the external pointer', seek['time'] / seek['duration'] >= .75, seek)
            page.evaluate('curVideo().play()')
        else:
            check('volume drag adjusts to the external pointer', float(slider.input_value()) >= 65)
    for toggle, panel in (('#plmore', '#playerMore'), ('#commentsToggle', '#plcomments')):
        page.locator(toggle).click()
        page.mouse.move(12, 12)
        clock.advance(3200)
        check(f'{panel} holds the HUD after pointer leaves', page.locator(panel).is_visible())
        box = page.locator(panel).bounding_box()
        check(f'{panel} receives pointer input', page.evaluate("""([id, x, y]) =>
            document.elementFromPoint(x, y)?.closest(id) !== null""", (panel, box['x'] + 8, box['y'] + 8)))
        page.locator(toggle).click()
    page.locator('#plnext').click()
    page.wait_for_function("playId==='300000002' && curVideo()?.readyState>=2")
    check('switching items keeps operation mode', page.evaluate('playerOperationMode && playerHudVisible()'))
    page.locator('#plhide').click()
    page.mouse.move(11, 11)
    check('manual collapse focuses the stage and prevents pointer wake', page.evaluate(
        '!playerOperationMode && playerHud.hidden && document.activeElement === playerViewport'))
    page.evaluate("closePlay(); openPlay('300000001')")
    check('reopening starts in clean mode', page.evaluate('!playerOperationMode && playerHud.hidden'))
    page.wait_for_function('curVideo()?.readyState >= 2')
    page.evaluate("""async () => {
        focusPlayer(); window.hudVideo=curVideo(); hudVideo.loop=true; await hudVideo.play(); keyTransitions=[];
    }""")
    for _ in range(10):
        page.keyboard.press('m')
    check('ten HUD toggles keep the same moving media node and emit no pause', page.evaluate("""
        curVideo() === hudVideo && !hudVideo.paused && !keyTransitions.includes('pause') && playerHud.hidden
    """))
    page.evaluate('closePlay(); keyboardMedia=hudKeyboardMedia')


def capture_hud_evidence(page, context, output, check):
    output.mkdir(parents=True, exist_ok=True)
    report = {'pairs': {}, 'narrow': {}}
    measure = '''() => {
        const rect = el => {const {x,y,width,height}=el.getBoundingClientRect(); return [x,y,width,height]};
        return ['.player-media','.player-media .vp','.player-modes','#plctl'].map(sel => rect(document.querySelector(sel)));
    }'''
    capture_frames = '''async () => {
        const sample = () => [screenBox(),screenBox().querySelector('.vp')].map(el => {
            const {x,y,width,height}=el.getBoundingClientRect(); return [x,y,width,height];
        }).flat();
        const base = sample();
        let max = 0;
        for (let i=0;i<13;i++) {
            await new Promise(requestAnimationFrame);
            max = Math.max(max, ...sample().map((value,index) => Math.abs(value-base[index])));
        }
        return max;
    }'''
    recorder = '''async ([width, height]) => {
        const canvas=document.createElement('canvas'); canvas.width=width; canvas.height=height;
        const ctx=canvas.getContext('2d'), stream=canvas.captureStream(24);
        const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
        const recorded=new Promise(resolve=>recorder.ondataavailable=e=>resolve(e.data));
        const draw=()=>{
            ctx.fillStyle='#f7e8be'; ctx.fillRect(0,0,width,height);
            ctx.fillStyle='#406484'; ctx.fillRect(width*.12,height*.14,width*.76,height*.72);
            ctx.fillStyle='#e89959'; ctx.fillRect(width*.24,height*.28,width*.52,height*.44);
        };
        recorder.start();
        for(let i=0;i<12;i++){ draw(); await new Promise(resolve=>setTimeout(resolve,45)); }
        recorder.stop(); stream.getTracks().forEach(track=>track.stop());
        const blob=await recorded;
        return await new Promise(resolve=>{
            const reader=new FileReader(); reader.onload=()=>resolve(reader.result.split(',')[1]); reader.readAsDataURL(blob);
        });
    }'''
    pixels = '''async ({png, width}) => {
        const img=new Image(); img.src='data:image/png;base64,'+png; await img.decode();
        const canvas=document.createElement('canvas'); canvas.width=img.width; canvas.height=img.height;
        const ctx=canvas.getContext('2d'); ctx.drawImage(img,0,0);
        const row=ctx.getImageData(0,2,img.width,1).data;
        const bright=x=>row[x*4]>150 && row[x*4+1]>140 && row[x*4+2]>100;
        const first=Array.from({length:img.width},(_,x)=>x).filter(bright);
        return {size:[img.width,img.height], boundary:first.length?[first[0],first.at(-1)]:[],
          sample:[...ctx.getImageData(width/2,12,1,1).data]};
    }'''
    page.evaluate('closePlay(); window.evidenceResolver = resolveUrl')
    for name, size, source, expected in (
            ('portrait', (1024, 640), (360, 640), [332, 691]),
            ('landscape', (1920, 1080), (1920, 1080), [0, 1919])):
        width, height = size
        page.set_viewport_size({'width': width, 'height': height})
        video = base64.b64decode(page.evaluate(recorder, source))
        url = 'https://hud-fixture.test/' + name + '.webm'
        context.route(url, lambda route, *, data=video: route.fulfill(
            content_type='video/webm', headers={'Access-Control-Allow-Origin': '*'}, body=data))
        page.evaluate('''url => {
            closePlay(); resolveUrl=()=>Promise.resolve({ok:true,kind:'video',url});
            openPlay('300000001'); document.getElementById('playerTitle').textContent='Synthetic long title '.repeat(20);
        }''', url)
        page.wait_for_function('''size => curVideo()?.readyState >= 2 &&
            curVideo().videoWidth === size[0] && curVideo().videoHeight === size[1]''', arg=source)
        page.evaluate('curVideo().pause(); focusPlayer()')
        clean_bounds = page.evaluate(measure)
        screenshots = {}
        for state in ('clean', 'hud'):
            if state == 'hud':
                page.keyboard.press('m')
            page.wait_for_function("playerHud.hidden || Number(getComputedStyle(playerHud).opacity) === 1")
            path = output / f'{name}-{state}.png'
            png = base64.b64encode(page.screenshot(path=path, scale='css')).decode('ascii')
            screenshots[state] = page.evaluate(pixels, {'png': png, 'width': width})
        visible_bounds = page.evaluate(measure)
        # Sample through the opening animation, then through the automatic fade.
        page.keyboard.press('m')
        max_open = page.evaluate(f'''async () => {{ setPlayerHud(true); return ({capture_frames})(); }}''')
        max_fade = page.evaluate(f'''async () => {{
            const frames=({capture_frames})(); hidePlayerHud(true); return frames;
        }}''')
        delta = max(max_open, max_fade, *(abs(a-b) for old, new in zip(clean_bounds[:2], visible_bounds[:2])
                                         for a, b in zip(old, new)))
        report['pairs'][name] = {'delta': delta, 'boxes': visible_bounds, 'pixels': screenshots}
        check(f'{name} HUD preserves media box and visible pixels', delta <= .5 and
              all(record['size'] == list(size) and record['boundary'] == expected
                  for record in screenshots.values()) and screenshots['clean']['sample'] == screenshots['hud']['sample'],
              report['pairs'][name])
        mode, controls = visible_bounds[2:]
        dock_x = (width - 880) / 2
        check(f'{name} dock matches specified geometry', mode == [dock_x, height - 64, 164, 44] and
              controls == [dock_x + 174, height - 64, 706, 44], [mode, controls])
    page.keyboard.press('r')
    rotation_delta = page.evaluate(f'''async () => {{ setPlayerHud(true); return ({capture_frames})(); }}''')
    check('rotation preserves the fitted frame during a HUD toggle', rotation_delta <= .5, rotation_delta)
    report['rotation_delta'] = rotation_delta
    page.keyboard.press('r')
    page.keyboard.press('r')
    page.keyboard.press('r')
    page.evaluate('setPlayerHud(true)')
    for width in (640, 480):
        page.set_viewport_size({'width': width, 'height': 640})
        fragment = page.evaluate('''() => {
            const box = el => { const r = el.getBoundingClientRect(); return [r.left,r.top,r.right,r.bottom]; };
            const controls = [...document.querySelectorAll('#plctl :is(button,input,select)')]
                .filter(el=>getComputedStyle(el).visibility==='visible' && el.getClientRects().length);
            return {mode:box(document.querySelector('.player-modes')), bar:box(document.querySelector('#plctl')),
                scroll:document.querySelector('.screen').scrollWidth, controls:controls.map(box),
                overlap:controls.some((a,i)=>controls.slice(i+1).some(b=>{
                    const [x,y,r,d]=box(a), [u,v,s,t]=box(b); return Math.max(x,u)<Math.min(r,s) && Math.max(y,v)<Math.min(d,t);
                }))};
        }''')
        report['narrow'][str(width)] = fragment
        check(f'{width}px narrow HUD fits without overlapping controls', fragment['mode'] == [16, 500, 180, 544] and
              fragment['bar'] == [16, 552, width-16, 628] and fragment['scroll'] == width and
              not fragment['overlap'] and all(16 <= x < r <= width-16 and 552 <= y < d <= 628
                                              for x,y,r,d in fragment['controls']), fragment)
        page.screenshot(path=output / f'narrow-{width}.png', scale='css')
    # Trusted cross-frame input should use the host viewport, not screenshot emulation.
    cdp = context.new_cdp_session(page)
    cdp.send('Emulation.clearDeviceMetricsOverride')
    cdp.detach()
    page.evaluate('''() => {
        resolveUrl=evidenceResolver;
        window.fixtureFrameURL=playerURL(playId);
    }''')
    frame_url = page.evaluate('fixtureFrameURL')
    context.route(frame_url, lambda route: route.fulfill(content_type='text/html',
        body='<body style="background:#f8e8bf"><button>Synthetic iframe</button>'))
    page.evaluate('showFrame(playId)')
    frame_button = page.frame_locator('iframe.vp').locator('button')
    frame_button.wait_for()
    frame_button.evaluate("e => e.addEventListener('click', event => e.dataset.clicked = String(event.isTrusted))")
    before = page.evaluate(measure)[1]
    page.evaluate('setPlayerHud(false); setPlayerHud(true)')
    frame_box = frame_button.bounding_box()
    point = [frame_box['x'] + frame_box['width']/2, frame_box['y'] + frame_box['height']/2]
    hits_frame = page.evaluate('([x,y]) => document.elementFromPoint(x,y)?.matches("iframe.vp")', point)
    frame_button.click(timeout=5000)
    try:
        page.frame_locator('iframe.vp').locator('button[data-clicked]').wait_for(timeout=1200)
    except PlaywrightTimeoutError:
        pass
    report['iframe_delta'] = max(abs(a-b) for a,b in zip(page.evaluate(measure)[1], before))
    report['iframe_click'] = frame_button.get_attribute('data-clicked')
    check('iframe geometry and pointer hit target survive HUD toggles',
          report['iframe_delta'] <= .5 and hits_frame,
          {'delta': report['iframe_delta'], 'trustedClick': report['iframe_click'], 'hit': hits_frame})
    page.screenshot(path=output / 'iframe.png', scale='css')
    (output / 'geometry.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    page.evaluate('closePlay()')



def check_mode_keys(page, check, press):
    video = page.locator('#play video.vp').element_handle()
    for key, mode in [('k', 'loop'), ('l', 'roam'), ('j', 'seq')]:
        press(key)
        page.wait_for_function('mode => playMode === mode', arg=mode, timeout=1500)
        check(f'{key.upper()} selects {mode} in clean fullscreen without changing the video',
              page.evaluate('document.fullscreenElement === playBox && playerHud.hidden') and
              video.evaluate('video => video === curVideo()') and
              page.locator(f'#iMode [data-mode="{mode}"]').get_attribute('aria-pressed') == 'true')


def check_ctrl_comments(page, check, tap):
    def comments_response(route):
        route.fulfill(headers={'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*'},
                      json={'ok': True, 'cursor': '0', 'has_more': False, 'comments': [
                          {'id': str(i), 'text': 'Keyboard fixture comment' if i == 1 else f'Comment {i}',
                           'author': 'Test'} for i in range(1, 51)]})

    page.route('**/comments?*', comments_response)
    panel = page.locator('#plcomments')
    comments = page.locator('#commentsToggle')
    video = page.locator('#play video.vp').element_handle()
    original = page.evaluate('({id: playId, time: curVideo().currentTime})')
    fullscreen = 'document.fullscreenElement === playBox && fullscreenPlayerElement === playBox'
    try:
        check('clean fullscreen starts with controls and comments hidden',
              page.locator('#playerHud').is_hidden() and panel.is_hidden())
        tap('ControlLeft')
        check('first Ctrl tap does not flash the controls', page.locator('#playerHud').is_hidden())
        tap('ControlLeft')
        panel.get_by_text('Keyboard fixture comment', exact=True).wait_for(timeout=2500)
        check('double Ctrl opens controls and loads comments in fullscreen',
              page.evaluate(fullscreen + ' && playerHudVisible()') and comments.get_attribute('aria-expanded') == 'true')
        initial = page.evaluate('volLevel')
        page.evaluate('setVolume(.5)')
        tap('ArrowDown')
        offset = panel.evaluate('p => p.scrollTop')
        check('Down scrolls comments without changing volume', offset > 0 and page.evaluate('volLevel === .5'))
        page.locator('#commentsPanel').focus()
        tap('ArrowUp')
        check('Up scrolls focused comments back', panel.evaluate('p => p.scrollTop') < offset)
        tap('ArrowUp')
        panel.evaluate('p => p.scrollTop = p.scrollHeight')
        tap('ArrowDown')
        check('comment boundaries never change volume', page.evaluate('volLevel === .5'))
        tap('ControlRight')
        tap('ControlRight')
        panel.wait_for(state='hidden', timeout=2500)
        check('second double Ctrl restores clean fullscreen and keeps the same video and position',
              page.evaluate(fullscreen + ' && playerHud.hidden && document.activeElement === playerViewport') and
              video.evaluate('(video, start) => video === curVideo() && playId === start.id && video.paused && '
                             'video.currentTime === start.time', original) and comments.get_attribute('aria-expanded') == 'false')

        tap('ArrowDown')
        check('second double Ctrl restores volume down', page.evaluate('volLevel < .5'))
        tap('ArrowUp')
        check('volume up works again', page.evaluate('volLevel === .5'))
        page.evaluate('v => setVolume(v)', initial)
        page.evaluate('setPlayerHud(true); setPlayerMore(true)')
        tap('ControlLeft')
        tap('ControlLeft')
        panel.wait_for(state='visible', timeout=2500)
        check('double Ctrl switches from More to comments', page.locator('#playerMore').is_hidden())
        tap('ControlLeft')
        tap('ControlLeft')
        panel.wait_for(state='hidden', timeout=2500)
        check('second double Ctrl restores the previously open controls and More panel',
              page.evaluate(fullscreen + ' && playerHudVisible()') and page.locator('#playerMore').is_visible())
    finally:
        page.evaluate('setPlayerHud(false)')
        page.unroute('**/comments?*', comments_response)


def check_escape_focus(page, check, reset, ready):
    reset()
    page.evaluate('closePlay()')
    page.wait_for_function('!document.fullscreenElement && !curVideo()')
    page.evaluate("setTab('like')")
    card = page.locator('#grid .card .shot-play').first
    card.focus()
    origin_focus = page.evaluate('ST[tab].focus')
    for key in ('j', 'k', 'l'):
        page.keyboard.press(key)
    check('J K L leave library focus and playback unchanged',
          card.evaluate('e => document.activeElement === e') and
          page.evaluate('id => ST[tab].focus === id && !playId && playMode === "seq"', origin_focus))
    card.press('Enter')
    page.wait_for_function(
        'document.fullscreenElement===playBox && fullscreenPlayerElement===playBox && curVideo()?.readyState>=2',
        timeout=7000)
    page.evaluate('curVideo().pause()')
    check_mode_keys(page, check, page.keyboard.press)
    check_ctrl_comments(page, check, page.keyboard.press)
    page.keyboard.press('Escape')
    page.wait_for_function('!document.fullscreenElement && !curVideo()')
    page.wait_for_function('button => document.activeElement === button.closest(".card")',
                           arg=card.element_handle(), timeout=3000)
    check('single Escape closes playback and restores originating card focus',
          page.evaluate("!playBox.classList.contains('on') && !curVideo()") and
          card.evaluate('e => document.activeElement === e.closest(".card")'))
    page.keyboard.press('Tab')
    check('Tab reaches the original cover without reopening it',
          card.evaluate('e => document.activeElement === e && !playId'))
    card.press('Enter')
    page.wait_for_function('document.fullscreenElement === playBox && fullscreenPlayerElement === playBox')
    page.keyboard.press('ControlLeft')
    page.locator('#plmore').click()
    page.locator('#plclose').click()
    page.wait_for_function('!document.fullscreenElement && !curVideo()')
    check('close button exits fullscreen and closes playback',
          page.evaluate("!playBox.classList.contains('on')"))


def check_shortcut_contract(page, context, check, reset, ready, clock):
    page.evaluate("setTab('like')")
    reset()
    hud_url = ORIGIN + 'hud-seek.webm'
    context.route(hud_url, lambda route: route_fixture(route, ''))
    page.evaluate("""url => {
        window.contractSavedMedia = keyboardMedia; keyboardMedia = url;
        setPlayerHud(false); openPlay('300000001');
    }""", hud_url)
    page.wait_for_function('curVideo()?.readyState >= 2 && curVideo().duration === 10')
    page.evaluate("setMode('seq'); curVideo().pause(); focusPlayer()")
    original = page.evaluate('playId')

    def seek_and_check(start, keys, target, name):
        page.evaluate('time => { curVideo().currentTime = time; }', start)
        page.wait_for_function('time => !curVideo().seeking && Math.abs(curVideo().currentTime - time) < .05', arg=start)
        for key in keys:
            page.keyboard.press(key)
        page.wait_for_function('time => !curVideo()?.seeking && Math.abs(curVideo()?.currentTime - time) < .05',
                               arg=target, timeout=2500)
        check(name, page.evaluate('id => playId === id && curVideo().paused', original),
              page.evaluate('({id: playId, time: curVideo().currentTime})'))

    seek_and_check(5, 'aa', 0, 'video A seeks back to zero and stays on the same item at the boundary')
    seek_and_check(2, 'd', 7, 'video D seeks forward five seconds')
    seek_and_check(5, 'd', 10, 'video D goes from five seconds to ten on the same item')
    seek_and_check(10, 'dd', 10, 'repeated video D stays on the same item at the end boundary')

    # A seek from active playback into the end must not run the natural ended action.
    page.evaluate('async () => { curVideo().currentTime = 8; await curVideo().play(); }')
    page.keyboard.press('d')
    page.wait_for_function('!curVideo()?.seeking && curVideo()?.currentTime === 10', timeout=2500)
    check('playing D stops at the end without advancing',
          page.evaluate('id => playId === id && curVideo().paused', original))
    seek_and_check(2, 'a', 0, 'video A clamps below zero and stays on the same item')
    page.evaluate('async () => { curVideo().currentTime = 9.85; await curVideo().play(); }')
    page.wait_for_function('id => playId !== id', arg=original, timeout=2500)
    check('natural playback can advance after seeking away from the boundary', page.evaluate('playId') != original)
    page.evaluate("openPlay('300000001')")
    page.wait_for_function('curVideo()?.readyState >= 2 && curVideo().duration === 10')
    page.evaluate('curVideo().pause(); focusPlayer()')

    page.evaluate('setPlayerHud(true); setVolume(.6); focusPlayer()')
    check('bottom controls contain no fullscreen button', page.locator('#plbig').count() == 0)
    page.keyboard.press('Shift+M')
    check('Shift+M mutes without hiding controls', page.evaluate(
        'volMuted && curVideo().muted && playerHudVisible() && !playerHud.hidden'))
    page.keyboard.press('Shift+M')
    check('Shift+M restores sound', page.evaluate('!volMuted && !curVideo().muted'))

    page.evaluate('setPlayerHud(false); focusPlayer()')
    page.keyboard.press('ControlLeft')
    clock.advance(400)
    check('left Control tap opens controls like M', page.evaluate(
        'playerOperationMode && playerHudVisible() && !playerHud.hidden'))
    page.keyboard.down('ControlLeft')
    page.keyboard.press('a')
    page.keyboard.up('ControlLeft')
    page.evaluate("window.getSelection()?.removeAllRanges()")
    check('Control+A combo does not toggle controls', page.evaluate(
        'playerOperationMode && playerHudVisible()'))
    page.keyboard.press('ControlRight')
    clock.advance(400)
    check('right Control tap hides controls like M', page.evaluate(
        '!playerOperationMode && playerHud.hidden'))
    page.keyboard.press('m')
    check('M from clean mode opens controls like Control', page.evaluate(
        'playerOperationMode && playerHudVisible() && !playerHud.hidden'))

    # Video S keeps the PNG snapshot preview.
    page.evaluate('curVideo().pause(); focusPlayer()')
    page.wait_for_function('!curVideo().seeking && curVideo().readyState >= 2')
    page.keyboard.press('s')
    page.wait_for_function("document.getElementById('playerFramePreview')?.open", timeout=3000)
    check('video S still opens the PNG snapshot preview', page.evaluate(
        "document.getElementById('playerFramePreview').open && "
        "document.querySelector('#playerFramePreview img').src.startsWith('blob:')"))
    page.keyboard.press('Escape')
    page.wait_for_function("!document.getElementById('playerFramePreview').open")
    check('Escape closes snapshot preview without closing playback', page.evaluate(
        "playBox.classList.contains('on')"))

    # Gallery: A/D keep A=previous, D=next; S centers photos 2+3 on the second
    # photo with left/right previews behind at about a quarter of their width,
    # and A/D moves the spread one photo at a time.
    page.evaluate("""() => {
        closePlay();
        const colors = ['#d94b4b', '#4b9c63', '#4b72c9', '#d69a3c', '#8a5bbf'];
        const urls = colors.map(fill => 'data:image/svg+xml,' + encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"><rect width="90" height="160" fill="' + fill + '"/></svg>'));
        window.contractGalleryUrls = urls;
        window.contractSavedResolver = resolveUrl;
        resolveUrl = () => Promise.resolve({ok:true, kind:'album', url:urls[0], images:urls.map(url => ({url}))});
        openPlay('300000001');
        setPlayerHud(false);
    }""")
    page.wait_for_function(
        "imgState?.i === 0 && screenBox().querySelector('img.vp')?.naturalWidth === 90", timeout=7000)
    page.evaluate('resolveUrl = contractSavedResolver')
    page.keyboard.press('a')
    check('gallery A stays on the first photo', page.evaluate('imgState.i === 0'))
    page.keyboard.press('d')
    page.wait_for_function(
        "imgState?.i === 1 && screenBox().querySelector('img.vp')?.naturalWidth === 90", timeout=3000)
    check('gallery D advances to the second photo', page.evaluate('imgState.i === 1'))
    page.keyboard.press('s')
    page.wait_for_function("""imgState?.spread && imgState.spreadStart === 1 && imgState.i === 1 &&
        document.querySelectorAll('.spread-main .spread-image[data-loaded="1"]').length === 2 &&
        document.querySelector('.spread-left img[data-loaded="1"]') !== null &&
        document.querySelector('.spread-right img[data-loaded="1"]') !== null""", timeout=7000)
    layout = page.evaluate("""() => {
        const scr = screenBox(), W = scr.clientWidth, H = scr.clientHeight;
        const box = el => { const r = el.getBoundingClientRect();
            return {x:r.x, y:r.y, w:r.width, h:r.height, cx:r.x + r.width / 2, cy:r.y + r.height / 2}; };
        const wrap = scr.querySelector('.gallery-spread');
        const main = wrap.querySelector('.spread-main');
        const side = el => { const host = box(el), img = el.querySelector('img'), ib = box(img);
            const visible = Math.max(0, Math.min(host.x + host.w, ib.x + ib.w) - Math.max(host.x, ib.x));
            return {host, img: ib, hidden: el.hidden, z: getComputedStyle(el).zIndex,
                    fraction: ib.w ? visible / ib.w : 0}; };
        const images = [...wrap.querySelectorAll('img')].map(img => ({
            index: Number(img.dataset.index), slot: img.dataset.slot, ...box(img)}));
        return {W, H, main: box(main), mainZ: getComputedStyle(main).zIndex,
                left: side(wrap.querySelector('.spread-left')),
                right: side(wrap.querySelector('.spread-right')), images,
                spreadStart: imgState.spreadStart};
    }""")
    mains = sorted([im for im in layout['images'] if im['slot'] in ('main-left', 'main-right')],
                   key=lambda item: item['index'])
    sides = {im['slot']: im for im in layout['images'] if im['slot'] in ('left', 'right')}
    check('gallery S centers photos 2+3 on the second photo',
          [im['index'] for im in mains] == [1, 2] and
          abs(layout['main']['cx'] - layout['W'] / 2) <= 1 and
          abs(layout['main']['cy'] - layout['H'] / 2) <= 1,
          {'mains': [im['index'] for im in mains], 'mainBox': layout['main']})
    check('gallery S side previews sit behind at about a quarter of their width',
          not layout['left']['hidden'] and not layout['right']['hidden'] and
          sides.get('left', {}).get('index') == 0 and sides.get('right', {}).get('index') == 3 and
          float(layout['left']['z']) < float(layout['mainZ']) and
          float(layout['right']['z']) < float(layout['mainZ']) and
          0.2 <= layout['left']['fraction'] <= 0.3 and
          0.2 <= layout['right']['fraction'] <= 0.3 and
          layout['left']['host']['w'] <= layout['W'] / 4 + 1 and
          layout['right']['host']['w'] <= layout['W'] / 4 + 1,
          {'left': layout['left'], 'right': layout['right'], 'mainZ': layout['mainZ']})
    page.keyboard.press('d')
    page.wait_for_function('imgState?.spread && imgState.spreadStart === 2', timeout=3000)
    check('gallery spread D advances one photo', page.evaluate(
        'imgState.spreadStart === 2 && document.querySelector("#imgbar .n").textContent === "3–4 / 5"'))
    page.keyboard.press('a')
    page.wait_for_function('imgState?.spread && imgState.spreadStart === 1', timeout=3000)
    check('gallery spread A returns one photo', page.evaluate(
        'imgState.spreadStart === 1 && document.querySelector("#imgbar .n").textContent === "2–3 / 5"'))
    page.keyboard.press('s')
    page.wait_for_function(
        "imgState && !imgState.spread && imgState.i === 1 && screenBox().querySelector('img.vp')?.naturalWidth === 90",
        timeout=3000)
    page.keyboard.press('d')
    page.wait_for_function('imgState?.i === 2', timeout=3000)
    check('gallery D still advances after leaving spread', page.evaluate('imgState.i === 2'))
    page.keyboard.press('a')
    page.wait_for_function('imgState?.i === 1', timeout=3000)
    check('gallery A still returns after leaving spread', page.evaluate('imgState.i === 1'))
    page.evaluate("""() => {
        closePlay();
        keyboardMedia = contractSavedMedia;
        delete window.contractSavedMedia;
        delete window.contractSavedResolver;
        delete window.contractGalleryUrls;
    }""")


def check_gallery_playback(page, context, check):
    music_url = ORIGIN + 'gallery-silence.wav'
    wave_buffer = BytesIO()
    with wave.open(wave_buffer, 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        audio.writeframes(bytes(8000 * 2 * 10))
    context.route(music_url, lambda route: route.fulfill(
        content_type='audio/wav', body=wave_buffer.getvalue()))

    page.evaluate('''musicUrl => {
        const photo = 'data:image/svg+xml,' + encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"><rect width="90" height="160" fill="red"/></svg>');
        window.gallerySavedResolver = resolveUrl;
        resolveUrl = id => Promise.resolve({ok:true, kind:id === '300000002' ? 'image' : 'album',
            url:photo, images:id === '300000002' ? [{url:photo}] : [{url:photo}, {
                url:photo, live:id === '300000001' ? {url:keyboardMedia} : null}],
            music:id === '300000003' ? null : {url:musicUrl}});
        setTab('like'); setMode('seq'); openPlay('300000001');
    }''', music_url)
    photo = page.locator('.player-media img.vp')
    play = page.locator('#cplay')

    def wait_for_photo(index=0):
        page.wait_for_function('index => imgState?.i === index && '
                               'screenBox().querySelector("img.vp")?.naturalWidth === 90', arg=index, timeout=5000)

    def wait_for_music():
        page.wait_for_function('imgMusicEl()?.readyState >= 2 && !imgMusicEl().paused', timeout=5000)

    def check_paused(name, paused):
        state = page.evaluate('''() => ({paused: imgMusicEl()?.paused, id: playId, index: imgState?.i})''')
        check(name, state['paused'] is paused, state)

    try:
        wait_for_photo()
        wait_for_music()
        original_audio = page.locator('audio.imgmusic').element_handle()
        photo.click()
        check_paused('gallery image click pauses background audio', True)
        photo.click()
        check_paused('second gallery image click resumes background audio', False)
        photo.click()
        page.keyboard.press('d')
        wait_for_photo(1)
        check('turning a photo preserves the paused audio element', original_audio.evaluate(
            'audio => audio === imgMusicEl() && audio.paused'))

        live = page.locator('.player-media video.vplive')
        page.wait_for_function('screenBox().querySelector("video.vplive")?.readyState >= 2', timeout=5000)
        check('live photo stays paused when entered with audio paused', live.evaluate('video => video.paused'))
        page.keyboard.press('Space')
        check_paused('Space resumes the same gallery audio', False)
        live.click()
        check('live photo click pauses both motion and audio', live.evaluate('video => video.paused && imgMusicEl().paused'))
        live.click()
        check('second live photo click resumes both motion and audio', live.evaluate(
            'video => !video.paused && !imgMusicEl().paused'))
        page.keyboard.press('s')
        page.locator('.spread-main img[data-loaded="1"]').first.wait_for()
        page.locator('.player-media').click()
        check_paused('clicking a gallery spread pauses its background audio', True)
        page.keyboard.press('m')
        page.wait_for_function('!playerHud.hidden && !document.getElementById("cplay").disabled && '
                               'document.getElementById("cplay").dataset.state === "paused"', timeout=1500)
        play.click()
        check_paused('HUD play button resumes gallery audio', False)
        page.wait_for_function('document.getElementById("cplay").dataset.state === "playing"')
        page.locator('#plmute').click()
        check('HUD mute keeps gallery audio playing', page.evaluate('imgMusicEl().muted && !imgMusicEl().paused'))
        page.locator('#plmute').click()
        page.locator('#imgnext').click()
        page.wait_for_function("playId === '300000002'")
        wait_for_photo()
        wait_for_music()
        check('advancing past the gallery releases its old audio', original_audio.evaluate(
            'audio => !audio.isConnected && audio.paused && !audio.hasAttribute("src")'))
        photo.click()
        check_paused('single picture click also pauses background audio', True)
        photo.click()
        check_paused('second single picture click also resumes background audio', False)

        page.keyboard.press('ArrowRight')
        page.wait_for_function("playId === '300000003'")
        wait_for_photo()
        photo.click()
        page.keyboard.press('Space')
        check('silent gallery clicks and Space leave the gallery in place with play disabled', page.evaluate(
            'playId === "300000003" && imgState.i === 0 && !imgMusicEl() && document.getElementById("cplay").disabled'))
        page.keyboard.press('d')
        wait_for_photo(1)
        check('silent gallery still advances photos', page.evaluate('imgState.i === 1'))
    finally:
        page.evaluate('closePlay(); resolveUrl = gallerySavedResolver; delete window.gallerySavedResolver')
        context.unroute(music_url)


def make_native_helpers(process, page):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def activate(hwnd, _):
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == process.pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return True

    def target_state():
        owner = ctypes.c_ulong()
        fg = user32.GetForegroundWindow()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(owner))
        return {'pid': owner.value, 'foreground': owner.value == process.pid,
                'pageFocused': bool(page.evaluate('document.hasFocus() && !document.hidden'))}

    def verify_target():
        state = target_state()
        if not state['foreground']:
            raise RuntimeError('Cannot deliver OS input safely: isolated Reva is not foreground')
        if not state['pageFocused']:
            raise RuntimeError('Cannot deliver OS input safely: page does not have keyboard focus')
        return state

    def focus_native_webview():
        handles = []

        def collect(hwnd, _):
            owner = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == process.pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                handles.append(hwnd)
            return True

        page.bring_to_front()
        user32.EnumWindows(callback(activate), 0)
        user32.EnumWindows(callback(collect), 0)
        if not handles:
            raise RuntimeError('No visible isolated Reva window for the keyboard probe')
        hwnd = ctypes.c_void_p(handles[0])
        rect, cursor = wintypes.RECT(), wintypes.POINT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.GetCursorPos(ctypes.byref(cursor))
        point = wintypes.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        flags = 0x0013  # Keep position and size, and leave activation to the click.
        user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
        try:
            hit = user32.WindowFromPoint(point)
            owner = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(user32.GetAncestor(hit, 2), ctypes.byref(owner))
            if owner.value != process.pid:
                raise RuntimeError('Isolated Reva is not at the keyboard probe position')
            user32.SetCursorPos(point.x, point.y)
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if target_state()['foreground'] and page.evaluate('document.hasFocus()'):
                    break
                time.sleep(.05)
            else:
                raise RuntimeError('Isolated Reva did not receive foreground page focus')
        finally:
            user32.SetCursorPos(cursor.x, cursor.y)
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)

    def key_event(vk, down, scan=None, extended=False):
        scan_code = user32.MapVirtualKeyW(vk, 0) if scan is None else scan
        flags = (0x0001 if extended else 0) | (0 if down else 0x0002)
        user32.keybd_event(vk, scan_code, flags, 0)

    def press_native_key(vk, hold_ms=40, scan=None, extended=False):
        verify_target()
        key_event(vk, True, scan, extended)
        try:
            time.sleep(hold_ms / 1000)
        finally:
            key_event(vk, False, scan, extended)

    return {'focus_native_webview': focus_native_webview, 'press_native_key': press_native_key,
            'key_event': key_event, 'verify_target': verify_target, 'target_state': target_state}


def run_native_short(page, context, check, reset, ready, native, errors, results):
    focus = native['focus_native_webview']
    press = native['press_native_key']
    key_event = native['key_event']
    verify = native['verify_target']

    def tap(vk, scan=None, extended=False, hold_ms=45):
        verify()
        key_event(vk, True, scan, extended)
        try:
            time.sleep(hold_ms / 1000)
        finally:
            key_event(vk, False, scan, extended)

    def combo(mod_vk, key_vk, mod_scan=None, mod_extended=False):
        verify()
        key_event(mod_vk, True, mod_scan, mod_extended)
        try:
            time.sleep(.04)
            key_event(key_vk, True)
            time.sleep(.04)
            key_event(key_vk, False)
            time.sleep(.04)
        finally:
            key_event(mod_vk, False, mod_scan, mod_extended)

    try:
        reset()
        focus()
        ready()
        hud_url = ORIGIN + 'hud-seek.webm'
        context.route(hud_url, lambda route: route_fixture(route, ''))
        page.evaluate("""url => {
            window.shortSavedMedia = keyboardMedia; keyboardMedia = url;
            closePlay(); openPlay('300000001'); setPlayerHud(false); focusPlayer();
        }""", hud_url)
        page.wait_for_function('curVideo()?.readyState >= 2 && curVideo().duration === 10')
        page.evaluate('curVideo().pause(); curVideo().currentTime = 2; focusPlayer()')
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 2) < .25')
        # The only real-time fade-out in this short native probe.
        page.evaluate('keyTransitions=[]; setPlayerHud(true); curVideo().loop = true; curVideo().play().catch(() => {})')
        page.wait_for_function('!curVideo().paused && keyTransitions.includes("play")')
        page.wait_for_function('!playerHudVisible() && playerHud.hidden', timeout=5500)
        check('native host auto-fades the playing HUD once', page.evaluate(
            'playerOperationMode && !playerHudVisible() && playerHud.hidden && !curVideo().paused'))
        page.evaluate('osKeys=[]')
        tap(0xA2, 0x1D, False)
        page.wait_for_function(
            'playerOperationMode && playerHudVisible() && !playerHud.hidden && '
            'osKeys.some(e => e.code === "ControlLeft" && e.trusted)', timeout=1500)
        check('left physical Ctrl wakes the faded HUD in one press', page.evaluate(
            'osKeys.some(e => e.code === "ControlLeft" && e.trusted) && playerHudVisible()'),
            page.evaluate('osKeys'))
        page.evaluate('osKeys=[]')
        tap(0xA3, 0x1D, True)
        page.wait_for_function(
            '!playerOperationMode && playerHud.hidden && document.activeElement === playerViewport && '
            'osKeys.some(e => e.code === "ControlRight" && e.trusted)', timeout=1500)
        check('right physical Ctrl hides to clean mode like M', page.evaluate(
            'osKeys.some(e => e.code === "ControlRight" && e.trusted) && !playerOperationMode && playerHud.hidden'),
            page.evaluate('osKeys'))
        tap(0xA3, 0x1D, True)
        page.wait_for_function('playerOperationMode && playerHudVisible() && !playerHud.hidden', timeout=1500)
        check('right physical Ctrl opens controls like M', page.evaluate('playerOperationMode && playerHudVisible()'))
        page.evaluate('osKeys=[]')
        combo(0xA2, 0x41, 0x1D, False)
        page.evaluate("window.getSelection()?.removeAllRanges()")
        check('physical Ctrl+A combo leaves HUD state unchanged', page.evaluate(
            'playerOperationMode && playerHudVisible()'), page.evaluate('osKeys'))
        combo(0xA2, 0x5A, 0x1D, False)
        check('physical Ctrl+Z combo leaves HUD state unchanged', page.evaluate(
            'playerOperationMode && playerHudVisible()'))
        tap(0xA2, 0x1D, False)
        page.wait_for_function('!playerOperationMode && playerHud.hidden', timeout=1500)
        page.evaluate('curVideo().pause(); curVideo().currentTime = 2; focusPlayer()')
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 2) < .25')
        tap(0x44)
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 7) < .6', timeout=2000)
        check('physical D seeks the video forward five seconds', page.evaluate(
            'curVideo().paused && Math.abs(curVideo().currentTime - 7) < .6'), page.evaluate('curVideo().currentTime'))
        tap(0x41)
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 2) < .6', timeout=2000)
        check('physical A seeks the video back five seconds', page.evaluate(
            'curVideo().paused && Math.abs(curVideo().currentTime - 2) < .6'), page.evaluate('curVideo().currentTime'))
        page.evaluate("""() => {
            closePlay(); keyboardMedia = shortSavedMedia; delete window.shortSavedMedia;
            const colors = ['#d94b4b', '#4b9c63', '#4b72c9', '#d69a3c', '#8a5bbf'];
            const urls = colors.map(fill => 'data:image/svg+xml,' + encodeURIComponent(
                '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"><rect width="90" height="160" fill="' + fill + '"/></svg>'));
            window.shortGalleryUrls = urls;
            window.shortSavedResolver = resolveUrl;
            resolveUrl = () => Promise.resolve({ok:true, kind:'album', url:urls[0], images:urls.map(url => ({url}))});
            openPlay('300000001'); setPlayerHud(false);
        }""")
        page.wait_for_function(
            "imgState?.i === 0 && screenBox().querySelector('img.vp')?.naturalWidth === 90", timeout=7000)
        page.evaluate('resolveUrl = shortSavedResolver')
        tap(0x44)
        page.wait_for_function(
            "imgState?.i === 1 && screenBox().querySelector('img.vp')?.naturalWidth === 90", timeout=2000)
        check('physical D advances the gallery to the second photo', page.evaluate('imgState.i === 1'))
        tap(0x53)
        page.wait_for_function("""imgState?.spread && imgState.spreadStart === 1 &&
            document.querySelectorAll('.spread-main .spread-image[data-loaded="1"]').length === 2 &&
            document.querySelector('.spread-left img[data-loaded="1"]') !== null &&
            document.querySelector('.spread-right img[data-loaded="1"]') !== null""", timeout=4000)
        layout = page.evaluate("""() => {
            const scr = screenBox(), W = scr.clientWidth, H = scr.clientHeight;
            const rect = el => el.getBoundingClientRect();
            const main = scr.querySelector('.spread-main'), mr = rect(main);
            const side = sel => { const host = rect(scr.querySelector(sel)), img = rect(scr.querySelector(sel + ' img'));
                const visible = Math.max(0, Math.min(host.right, img.right) - Math.max(host.left, img.left));
                return {z: getComputedStyle(scr.querySelector(sel)).zIndex, fraction: img.width ? visible / img.width : 0,
                        width: host.width}; };
            return {W, H, mainCenter: [mr.left + mr.width / 2, mr.top + mr.height / 2],
                mainZ: getComputedStyle(main).zIndex,
                mainIndexes: [...main.querySelectorAll('.spread-image')].map(i => Number(i.dataset.index)).sort(),
                left: side('.spread-left'), right: side('.spread-right'),
                leftIndex: Number(scr.querySelector('.spread-left img').dataset.index),
                rightIndex: Number(scr.querySelector('.spread-right img').dataset.index)};
        }""")
        check('physical S centers photos 2+3 with behind-quarter side previews',
              layout['mainIndexes'] == [1, 2] and
              abs(layout['mainCenter'][0] - layout['W'] / 2) <= 1 and
              abs(layout['mainCenter'][1] - layout['H'] / 2) <= 1 and
              layout['leftIndex'] == 0 and layout['rightIndex'] == 3 and
              float(layout['left']['z']) < float(layout['mainZ']) and
              float(layout['right']['z']) < float(layout['mainZ']) and
              0.2 <= layout['left']['fraction'] <= 0.3 and
              0.2 <= layout['right']['fraction'] <= 0.3 and
              layout['left']['width'] <= layout['W'] / 4 + 1 and
              layout['right']['width'] <= layout['W'] / 4 + 1, layout)
        tap(0x44)
        page.wait_for_function('imgState?.spread && imgState.spreadStart === 2', timeout=2000)
        check('physical D moves the gallery spread one photo', page.evaluate('imgState.spreadStart === 2'))
        tap(0x41)
        page.wait_for_function('imgState?.spread && imgState.spreadStart === 1', timeout=2000)
        check('physical A moves the gallery spread back one photo', page.evaluate('imgState.spreadStart === 1'))
        tap(0x53)
        page.wait_for_function('imgState && !imgState.spread', timeout=2000)
        page.evaluate("""() => {
            closePlay(); resolveUrl = shortSavedResolver;
            delete window.shortSavedResolver; delete window.shortGalleryUrls;
        }""")
        page.wait_for_function('!document.fullscreenElement && !curVideo()')
        page.evaluate("setTab('like')")
        page.wait_for_function("document.querySelector('#grid .card .shot-play') !== null")
        card = page.locator('#grid .card .shot-play').first
        page.evaluate("document.querySelector('#grid .card .shot-play').focus()")
        size_before = page.evaluate('({w:innerWidth,h:innerHeight})')
        card.press('Enter')
        page.wait_for_function(
            'document.fullscreenElement===playBox && fullscreenPlayerElement===playBox', timeout=5000)
        page.wait_for_function('curVideo()?.readyState >= 2', timeout=7000)
        page.evaluate('curVideo().pause()')
        state = native['target_state']()
        if not (state['foreground'] and state['pageFocused']):
            focus()
        check_mode_keys(page, check, lambda key: press(ord(key.upper())))
        ctrl_keys = {'ControlLeft': (0xA2, 0x1D, False), 'ControlRight': (0xA3, 0x1D, True)}
        ctrl_keys.update({'ArrowUp': (0x26, 0x48, True), 'ArrowDown': (0x28, 0x50, True)})
        check_ctrl_comments(page, check, lambda key: tap(*ctrl_keys[key]))
        verify()
        press(0x1B)
        page.wait_for_function(
            '!document.fullscreenElement && !fullscreenPlayerElement && !curVideo() && !playBox.classList.contains("on")',
            timeout=5000)
        page.wait_for_function('card => document.activeElement === card', arg=card.element_handle(), timeout=6000)
        size_after = page.evaluate('({w:innerWidth,h:innerHeight})')
        check('physical Escape returns focus to the card and restores window size',
              card.evaluate('e => document.activeElement === e') and
              abs(size_after['w'] - size_before['w']) <= 1 and
              abs(size_after['h'] - size_before['h']) <= 1,
              {'before': size_before, 'after': size_after, 'focused': card.evaluate('e => document.activeElement === e')})
        check('no runtime errors in native short host', not errors, errors)
        print(f'RESULT {sum(results)}/{len(results)} passed; host=WebView2 native-short', flush=True)
        return int(not all(results))
    finally:
        for vk, scan, ext in ((0xA2, 0x1D, False), (0xA3, 0x1D, True)):
            try:
                key_event(vk, False, scan, ext)
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repro', action='store_true')
    parser.add_argument('--built-host', type=Path, help='Source executable to copy for --desktop')
    parser.add_argument('--hud-evidence', type=Path, help='Capture isolated player HUD screenshots and measurements')
    parser.add_argument('--suite', choices=('full', 'interaction', 'native-short'), default='full',
                        help='full regression, focused headless interaction checks, or one-window native short probe')
    parser.add_argument('--clock-mode', choices=('auto', 'playwright', 'fallback'), default='auto',
                        help='Virtual clock driver for HUD waits (fallback self-tests an equivalent timer shim)')
    hosts = parser.add_mutually_exclusive_group()
    hosts.add_argument('--desktop-exe', type=Path)
    hosts.add_argument('--desktop', action='store_true')
    args = parser.parse_args()
    if args.suite == 'interaction' and (args.desktop or args.desktop_exe):
        parser.error('--suite interaction is headless-only; use --suite native-short --desktop for isolated native checks')
    if args.suite == 'native-short' and not (args.desktop or args.desktop_exe):
        parser.error('--suite native-short requires --desktop or --desktop-exe; default runs stay windowless')
    results, errors = [], []
    process = None
    staging = None
    with sync_playwright() as pw:
        try:
            if args.desktop:
                root = Path(__file__).resolve().parents[1]
                staging = tempfile.TemporaryDirectory(prefix='Bridge-keyboard-')
                target = Path(staging.name)
                for folder in ['desktop/runtime', 'venv/Scripts', 'douyin_data', 'assets', 'reva']:
                    (target / folder).mkdir(parents=True)
                built = (args.built_host or root / 'Reva.exe').resolve()
                for src, dest in [(built, 'Reva.exe'), (Path(str(built)+'.config'), 'Reva.exe.config'),
                                  (root/'reva/__init__.py', 'reva/__init__.py'),
                                  (root/'reva/private.py', 'reva/private.py'),
                                  (root/'reva/paths.py', 'reva/paths.py'),
                                  (root/'play_resolve.py', 'play_resolve.py'),
                                  (root/'reva/local_http.py', 'reva/local_http.py'),
                                  (root/'reva/downloads.py', 'reva/downloads.py'),
                                  (root/'reva/sync_cache.py', 'reva/sync_cache.py'),
                                  (root/'reva/security.py', 'reva/security.py'),
                                  (root/'reva/ledger.py', 'reva/ledger.py'),
                                  (root/'venv/pyvenv.cfg', 'venv/pyvenv.cfg'),
                                  (root/'venv/Scripts/pythonw.exe', 'venv/Scripts/pythonw.exe'),
                                  (root/'assets/Reva.ico', 'assets/Reva.ico')]:
                    shutil.copy2(src, target / dest)
                for dll in (root/'desktop/runtime').glob('*.dll'):
                    shutil.copy2(dll, target/'desktop/runtime'/dll.name)
                (target/'douyin_data/Bridge.html').write_text(fixture_html(4), encoding='utf-8')
                args.desktop_exe = target/'Reva.exe'
            if args.desktop_exe:
                exe = args.desktop_exe.resolve()
                if exe.parent == Path(__file__).resolve().parents[1]:
                    raise ValueError('Use an isolated host directory, never the live project root')
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                started_at = time.time_ns()
                process = subprocess.Popen([str(exe), '--smoke-test', '--smoke-hold',
                                            '--debug-port=' + str(port)], cwd=exe.parent)
                http = build_opener(ProxyHandler({}))
                deadline = time.monotonic() + 45
                while True:
                    try:
                        with http.open(f'http://127.0.0.1:{port}/json/version', timeout=1):
                            break
                    except Exception:
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(.2)
                browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
                context = browser.contexts[0]
                page = context.pages[0]
                page.wait_for_function('window.__bridgeSmokeResult != null')
                # The host still verifies ping/captures preview after publishing
                # the JS result. Finish that startup before routing fixture traffic.
                smoke = exe.parent / 'desktop' / 'smoke-result.json'
                deadline = time.monotonic() + 15
                while not smoke.exists() or smoke.stat().st_mtime_ns < started_at:
                    assert process.poll() is None and time.monotonic() < deadline
                    page.wait_for_timeout(100)
                assert json.loads(smoke.read_text(encoding='utf-8-sig'))['ok']
                origin = page.url
            else:
                browser = pw.chromium.launch(channel='msedge', headless=True,
                                             args=['--no-first-run', '--mute-audio'])
                context = browser.new_context(viewport={'width':1536, 'height':864})
                page = context.new_page()
                origin = ORIGIN
            context.add_init_script("window.osKeys=[];window.addEventListener('keydown',e=>osKeys.push({key:e.key,trusted:e.isTrusted}),true)")
            html = fixture_html(4)
            context.route('**/*', lambda r: r.fulfill(status=200,
                          content_type='text/html; charset=utf-8', body=html)
                          if r.request.url == origin else r.abort())
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(origin, wait_until='load')
            page.wait_for_selector('#grid .card')
            # The generated VP8 clip avoids headless canvas capture dropping frames.
            media_url = origin.rstrip('/') + '/keyboard-fixture.webm'
            fixture = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'playback_keyboard.webm'
            media_bytes = fixture.read_bytes()
            def serve_keyboard_media(route):
                headers = {'Accept-Ranges': 'bytes'}
                requested = route.request.headers.get('range')
                if requested and requested.startswith('bytes='):
                    first, last = requested.removeprefix('bytes=').split('-', 1)
                    start = int(first)
                    end = min(int(last) if last else len(media_bytes) - 1, len(media_bytes) - 1)
                    headers['Content-Range'] = f'bytes {start}-{end}/{len(media_bytes)}'
                    route.fulfill(status=206, content_type='video/webm', headers=headers,
                                  body=media_bytes[start:end + 1])
                else:
                    route.fulfill(content_type='video/webm', headers=headers, body=media_bytes)

            context.route(media_url, serve_keyboard_media)
            page.evaluate('''media => {
              window.keyboardMedia=media;
              // Keep production openPlay/playMedia/showVideo/onEnded and token gates.
              // Only the resolver transport, prefetch and logging are offline seams.
              ensurePreload=()=>{};clearPreload();_plog=()=>{};
              window.mediaEvents=[];
              for (const type of ['error','loadedmetadata','loadeddata']) document.addEventListener(type,e=>{
                const v=e.target; if(v.tagName==='VIDEO') mediaEvents.push([type,v.readyState,v.videoWidth,v.error?.message]);
              },true);
              window.delayedResolves=[];
              pingResolver=()=>Promise.resolve(true);resolverUp=true;
              resolveUrl=(id)=>window.deferKeys ? new Promise(resolve=>delayedResolves.push({id,resolve}))
                : Promise.resolve({ok:true,kind:'video',url:keyboardMedia});
              window.keyTransitions=[];
              for(const type of ['play','pause']) document.addEventListener(type,e=>{
                if(e.target.matches('#play video'))keyTransitions.push(type);
              },true);
              setTab('like');setMode('seq');
            }''', media_url)

            def check(name, ok, evidence=None):
                results.append(bool(ok))
                print(('PASS ' if ok else 'FAIL ') + name + ' ' + json.dumps(evidence), flush=True)

            def snap():
                return page.evaluate('''({open:playBox.classList.contains('on'),id:playId,
                  active:document.activeElement.id,paused:curVideo() && curVideo().paused,
                  transitions:keyTransitions.slice()})''')

            def ready():
                try:
                    page.wait_for_function('curVideo() && curVideo().readyState>=2 && curVideo().videoWidth===160', timeout=7000)
                except Exception:
                    print(page.evaluate('mediaEvents'), flush=True)
                    print('Media ready failed', snap(), page.locator('#plstat').text_content(), errors, flush=True)
                    raise
                page.evaluate('curVideo().pause()')
                page.wait_for_timeout(30)
                page.evaluate('keyTransitions=[]')

            def reset():
                page.evaluate("window.deferKeys=false;closePlay();setMode('seq');openPlay('300000001');setPlayerHud(true)")
                ready()

            def space(name, selector=None):
                if selector:
                    if selector in ('#plclose', '#plrot', '#pllink'):
                        page.evaluate('setPlayerMore(true)')
                    page.locator(selector).focus()
                page.wait_for_timeout(30)
                page.evaluate('keyTransitions=[]')
                before = snap()
                page.keyboard.press('Space')
                page.wait_for_timeout(50)
                after = snap()
                check(name, after['open'] and after['id'] == before['id'] and
                      after['paused'] is False and after['transitions'] == ['play'], after)
                if after['open']:
                    page.evaluate('curVideo().pause()')

            if args.suite == 'interaction':
                check_gallery_playback(page, context, check)
                check_escape_focus(page, check, reset, ready)
                clock = VirtualClock(page, args.clock_mode)
                check_shortcut_contract(page, context, check, reset, ready, clock)
                check_hud_idle(page, context, check, reset, clock)
                check('no runtime errors', not errors, errors)
                print(f'RESULT {sum(results)}/{len(results)} passed; host=Edge interaction', flush=True)
                return int(not all(results))
            if args.suite == 'native-short':
                native = make_native_helpers(process, page)
                return run_native_short(page, context, check, reset, ready, native, errors, results)
            if process:
                native = make_native_helpers(process, page)
                focus_native_webview = native['focus_native_webview']
                press_native_key = native['press_native_key']
                reset()
                focus_native_webview()
                ready()
                page.evaluate('setPlayerHud(false); focusPlayer()')
                for paused in [False, True]:
                    page.evaluate('osKeys=[]')
                    press_native_key(0x20)
                    try:
                        page.wait_for_function('expected => curVideo()?.paused === expected && '
                                               'osKeys.some(e=>e.key===\' \' && e.trusted)', arg=paused, timeout=2500)
                    except PlaywrightTimeoutError:
                        pass
                    state = snap()
                    keys = page.evaluate('osKeys')
                    check('OS Space '+('pauses' if paused else 'resumes')+' in native host',
                          state['open'] and state['paused'] is paused and
                          any(e['key'] == ' ' and e['trusted'] for e in keys), {'player':state, 'keys':keys})
            reset()
            page.click('#plnext')
            ready()
            check('next follows production path to third video', snap()['id'] == '300000002', snap())
            space('Space after next keeps dialog open and resumes exactly once')
            reset()
            space('Space on next toolbar button toggles media without navigation', '#plnext')
            if args.repro:
                print(f'RESULT {sum(results)}/{len(results)} passed', flush=True)
                return int(not all(results))

            for selector in ['#plprev', '#plclose', '#cplay', '#plmute', '#plrot', '#pllink']:
                reset()
                space('toolbar Space ' + selector, selector)
            reset()
            page.click('#plprev')
            ready()
            space('Space after previous')
            reset()
            page.evaluate('curVideo().currentTime=curVideo().duration-.15;curVideo().play()')
            page.wait_for_function("playId==='300000002'")
            ready()
            space('Space after real ended auto advance')
            reset()
            page.evaluate("curVideo().tabIndex=0;curVideo().focus()")
            space('Space with video focused')
            reset()
            page.evaluate("curVideo().controls=true;curVideo().focus()")
            space('Space with native controls enabled and video focused')
            # Tab reaches the UA shadow play button; trusted keyboard events are
            # retargeted to video, so cancellation must precede the UA default.
            page.evaluate('setPlayerMore(true)')
            page.locator('#plclose').focus()
            page.locator('#play video').focus()
            page.keyboard.press('Tab')
            space('Space inside native video control tab sequence')
            reset()
            page.keyboard.down('Space')
            for _ in range(6):
                page.keyboard.down('Space')
            page.keyboard.up('Space')
            page.wait_for_timeout(50)
            s = snap()
            check('held Space performs one transition', s['open'] and s['paused'] is False and s['transitions'] == ['play'], s)
            page.keyboard.press('Space')
            check('release rearms the next press', snap()['paused'] is True, snap())
            reset()
            page.evaluate('setPlayerMore(true)')
            page.locator('#plclose').focus()
            page.evaluate("window.releaseReached=false;document.getElementById('plclose').addEventListener('keyup',()=>releaseReached=true,{once:true})")
            page.keyboard.up('Space')
            check('standalone keyup neither clicks close nor toggles', snap()['open'] and snap()['paused'] is True and
                  page.evaluate('!releaseReached'), snap())
            page.keyboard.down('Space')
            page.locator('#plnext').focus()
            page.keyboard.up('Space')
            check('keyup after focus transfer cannot click next', snap()['id'] == '300000001' and snap()['open'], snap())
            reset()
            page.evaluate("window.deferKeys=true;stepPlay(1)")
            page.keyboard.press('Space')
            check('Space during pending next cannot close player', snap()['open'] and snap()['id']=='300000002', snap())
            page.evaluate('''() => {deferKeys=false;for(const p of delayedResolves.splice(0))
              p.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            ready()
            space('Space works after asynchronous next completes')
            for tag in ['input', 'textarea', 'div', 'select', 'range', 'checkbox']:
                reset()
                page.evaluate('''tag => {
                  document.getElementById('keyboardEdit')?.remove();
                  const e=document.createElement(tag==='range'||tag==='checkbox'?'input':tag);
                  e.id='keyboardEdit';
                  if(tag==='div')e.contentEditable='true';
                  if(tag==='select')e.innerHTML='<option>one</option><option>two</option>';
                  if(tag==='range'||tag==='checkbox')e.type=tag;
                  document.querySelector('#playerHud').append(e);e.focus();
                  window.keyDefault=null;e.addEventListener('keydown',ev=>keyDefault=ev.defaultPrevented);
                }''', tag)
                page.keyboard.press('Space')
                s = snap()
                check('preserve editing/control Space '+tag, s['open'] and s['paused'] is True and
                      page.evaluate('keyDefault===false'), s)
                page.locator('#keyboardEdit').evaluate('e=>e.remove()')
            reset()
            for combo in ['Control+Space', 'Alt+Space', 'Meta+Space', 'Shift+Space']:
                reset()
                page.evaluate('''() => {window.modifiedDefault=[];
                  window.observeModified=e=>{if(e.code==='Space')modifiedDefault.push(e.defaultPrevented);};
                  document.addEventListener('keydown',observeModified);
                  document.addEventListener('keyup',observeModified);}''')
                page.keyboard.press(combo)
                check('preserve browser defaults for '+combo, page.evaluate(
                    'modifiedDefault.length===2 && modifiedDefault.every(v=>!v)'), snap())
                page.evaluate("document.removeEventListener('keydown',observeModified);document.removeEventListener('keyup',observeModified)")
            reset()
            page.evaluate('''() => {window.imeDefault=[];for(const type of ['keydown','keyup']){
              const e=new KeyboardEvent(type,{key:' ',code:'Space',bubbles:true,cancelable:true,isComposing:true});
              document.getElementById('plclose').dispatchEvent(e);imeDefault.push(e.defaultPrevented);}}''')
            check('composition Space left to IME', page.evaluate('imeDefault.every(v=>!v)') and snap()['paused'] is True, snap())
            reset()
            page.bring_to_front()
            page.keyboard.press('f')
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox')
            space('Space in player fullscreen', '#play video')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && fullscreenPlayerElement === null')
            check('Escape exits fullscreen and closes playback', not snap()['open'] and page.evaluate('!curVideo()'), snap())
            reset()
            page.keyboard.press('f')
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox')
            if process:
                focus_native_webview()
                page.evaluate('osKeys=[]')
                press_native_key(0x1B)
                try:
                    page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()', timeout=2500)
                except PlaywrightTimeoutError:
                    pass
                check('one physical Escape leaves fullscreen and closes playback',
                      not snap()['open'] and page.evaluate('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()'),
                      {'player':snap(), 'keys':page.evaluate('osKeys'), 'pageFocused':page.evaluate('document.hasFocus()')})
                if not page.evaluate('document.fullscreenElement'):
                    reset()
                    page.keyboard.press('f')
                    page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox')
            page.evaluate('document.exitFullscreen()')
            page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()')
            check('native fullscreen exit closes playback even without a page key event', not snap()['open'], snap())
            reset()
            page.evaluate('curVideo().controls=true')
            # Native video fullscreen needs a real user gesture; drive it from a probe button.
            page.evaluate('''() => {const b=document.createElement('button');b.id='fsProbe';
              b.style.cssText='position:fixed;left:0;top:0;width:40px;height:40px;z-index:2147483000';
              b.onclick=()=>curVideo().requestFullscreen();document.body.append(b);}''')
            page.mouse.click(20, 20)   # raw click: actionability retries stall on the playing video
            page.evaluate("document.getElementById('fsProbe').remove()")
            page.wait_for_function("document.fullscreenElement?.tagName==='VIDEO'")
            page.evaluate('curVideo().pause()')
            page.wait_for_timeout(30)
            page.evaluate('keyTransitions=[];curVideo().focus()')
            space('Space in native video fullscreen')
            page.evaluate("stepPlay(1)")
            ready()
            check('native fullscreen video survives next', page.evaluate("document.fullscreenElement===curVideo()"))
            space('Space after native fullscreen next')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement')
            check('Escape closes native fullscreen playback', not snap()['open'] and page.evaluate('!curVideo()'), snap())
            reset()
            page.click('#plmore')
            page.locator('#plclose').focus()
            page.keyboard.press('Enter')
            check('Enter still activates close', not snap()['open'], snap())
            reset()
            page.click('#plmore')
            page.click('#plclose')
            check('mouse still closes', not snap()['open'])
            reset()
            page.keyboard.press('Escape')
            check('Escape still closes', not snap()['open'])
            page.evaluate('''() => {const b=document.createElement('button');b.id='outsideKeys';
              b.textContent='outside';window.outsideClicks=0;b.onclick=()=>outsideClicks++;
              document.body.append(b);b.focus();}''')
            page.keyboard.press('Space')
            check('closed player leaves normal button Space intact', page.evaluate('outsideClicks===1'))
            reset()
            space('close/reopen resets Space state')
            reset()
            page.keyboard.down('Space')
            page.evaluate('closePlay()')
            page.locator('#outsideKeys').focus()
            page.keyboard.up('Space')
            page.locator('#outsideKeys').focus()
            page.keyboard.press('Space')
            check('closing mid-key leaves no global interception', page.evaluate('outsideClicks>=2'))
            reset()
            space('reopen after interrupted key')
            page.evaluate('closePlay()')
            page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()')
            card = page.locator('#grid .card .shot-play').first
            card.focus()
            page.evaluate('window.deferKeys=true')
            card.press('Enter')
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox && delayedResolves.length===1')
            check('library Enter requests player fullscreen before resolve', page.evaluate(
                'playerHud.hidden && document.activeElement===playerViewport && !curVideo()'))
            page.evaluate('''() => {deferKeys=false;for(const request of delayedResolves.splice(0))
              request.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            ready()
            check('initial controls and secondary panels are hidden', page.locator('#playerHud').is_hidden() and
                  page.locator('#playerMore').is_hidden() and page.locator('#commentsPanel').is_hidden())
            page.evaluate('setVolume(.6)')
            page.keyboard.press('m')
            check('M reveals the full HUD without muting', page.locator('#plctl').is_visible() and
                  page.locator('#playerTitle').is_visible() and page.locator('#plmore').is_visible() and
                  page.evaluate('!volMuted'))
            page.locator('#plmore').click()
            check('More shows panel within fullscreen root', page.locator('#playerMore').is_visible() and
                  page.evaluate('document.fullscreenElement.contains(playerMore)'))
            page.keyboard.press('Shift+M')
            check('Shift+M mutes without hiding controls', page.evaluate('volMuted && curVideo().muted && !playerHud.hidden && !playerMore.hidden'))
            page.keyboard.press('Shift+M')
            page.keyboard.press('m')
            check('M hides the whole HUD and returns focus to the stage', page.evaluate(
                'playerHud.hidden && !volMuted && document.activeElement===playerViewport'))
            page.keyboard.press('ArrowRight')
            ready()
            check('arrow switch keeps fullscreen and hidden HUD', page.evaluate(
                'document.fullscreenElement===playBox && playerHud.hidden') and
                page.evaluate('curVideo().dataset.aid===playId'))
            page.evaluate('showPill(123456)')
            check('library refresh notice stays hidden in clean fullscreen', page.locator('#play .fresh-pill.on').is_hidden())
            page.keyboard.press('m')
            check('revealed controls show the pending update', page.locator('#play .fresh-pill.on').is_visible())
            page.locator('#plfavorite').click()
            # 2026-12-13：收藏夹只剩一个「一条收藏夹」，按钮直接收入/移出，不再弹选择器
            check('favorite toggles the single collection without a picker',
                  page.evaluate("inOneClip(playId)") and page.locator('#play .clip-pick').count() == 0 and
                  page.locator('#plfavorite').get_attribute('aria-pressed') == 'true')
            check('favorite on shows filled icon and pop animation', page.evaluate('''() => {
              const b=document.getElementById('plfavorite'), on=b.querySelector('.fav-on'), off=b.querySelector('.fav-off');
              const s=getComputedStyle(b), br=b.getBoundingClientRect(), ir=on.querySelector('path').getBoundingClientRect();
              const cx=Math.abs((ir.left+ir.width/2)-(br.left+br.width/2));
              const cy=Math.abs((ir.top+ir.height/2)-(br.top+br.height/2));
              return b.classList.contains('fav-pop') && getComputedStyle(on).display!=='none' && getComputedStyle(off).display==='none' &&
                s.animationName==='favPop' && (on.querySelector('path')!==null) && cx<1 && cy<1;
            }'''))
            page.locator('#plfavorite').click()
            check('favorite toggles back out and releases focus',
                  page.evaluate('!inOneClip(playId) && document.activeElement===playerViewport'))
            page.keyboard.press('Space')
            check('Space after favorite does not add it back', page.evaluate('!inOneClip(playId)'))
            page.keyboard.press('Space')
            check('favorite off restores outline icon', page.evaluate('''() => {
              const b=document.getElementById('plfavorite'), on=b.querySelector('.fav-on'), off=b.querySelector('.fav-off');
              return getComputedStyle(on).display==='none' && getComputedStyle(off).display!=='none';
            }'''))
            page.evaluate('hidePill()')
            page.keyboard.press('m')
            page.keyboard.press('f')
            page.wait_for_function('!document.fullscreenElement')
            check('F exits without closing or showing the HUD', snap()['open'] and page.locator('#playerHud').is_hidden())
            page.keyboard.press('f')
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox')
            page.keyboard.press('Shift+Tab')
            check('Tab from clean view reveals and stays inside controls', page.evaluate(
                '!playerHud.hidden && playerHud.contains(document.activeElement)'),
                page.evaluate("({hud:playerHud.hidden, act:document.activeElement&&(document.activeElement.id||document.activeElement.className||document.activeElement.tagName)})"))
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && !curVideo()')
            page.wait_for_function('card => document.activeElement === card.closest(".card")', arg=card.element_handle(), timeout=3000)
            page.keyboard.press('Space')
            page.keyboard.press('Enter')
            check('Escape releases the keyboard-activated play button',
                  not snap()['open'] and card.evaluate('e=>document.activeElement===e.closest(".card")'))
            page.evaluate('window.deferKeys=true')
            card.click()
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox && playerHud.hidden && delayedResolves.length===1')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement')
            page.evaluate('''() => {deferKeys=false;for(const request of delayedResolves.splice(0))
              request.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            page.wait_for_function('card => document.activeElement === card.closest(".card")', arg=card.element_handle(), timeout=3000)
            page.keyboard.press('Space')
            check('Escape while resolving does not rearm the clicked play button', not snap()['open'] and
                  page.evaluate('!curVideo()') and card.evaluate('e=>document.activeElement===e.closest(".card")'))

            page.evaluate('''() => {
                setTab('fav');
                const row = document.querySelector('#grid .card[data-id="100000080"]');
                row.scrollIntoView({block:'center'});
                feedSync();
            }''')
            origin_card = page.locator('#grid .card[data-id="100000080"]')
            origin_play = origin_card.locator('.shot-play')
            origin_y = origin_card.evaluate('e => e.getBoundingClientRect().top')
            origin_view = page.evaluate('({y:scrollY,w:innerWidth,h:innerHeight})')
            origin_play.click()
            page.wait_for_function('document.fullscreenElement===playBox && fullscreenPlayerElement===playBox')
            ready()
            page.keyboard.press('ArrowRight')
            ready()
            during_view = page.evaluate("scrollBy({top:500,behavior:'instant'}); ({saved:playReturnView,y:scrollY,w:innerWidth,h:innerHeight})")
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && !curVideo()')
            origin_card.evaluate('e => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve))))')
            returned_y = origin_card.evaluate('e => e.getBoundingClientRect().top')
            check('Escape restores the originating card row and highlight after advancing playback',
                  abs(returned_y - origin_y) <= 1 and origin_card.evaluate('e => document.activeElement === e') and
                  origin_card.evaluate("e => e.classList.contains('focus')"),
                  {'before': origin_y, 'after': returned_y, 'origin': origin_view, 'during': during_view,
                   'restored': page.evaluate('({y:scrollY,w:innerWidth,h:innerHeight,focus:ST[tab].focus,active:document.activeElement.outerHTML.slice(0,80)})')})
            page.evaluate("setTab('like')")
            reset()
            page.locator('#plmute').hover()
            page.locator('#vtrack').hover()
            page.locator('#vtrack').click(position={'x':10,'y':2})
            before_volume=page.evaluate('volLevel')
            page.keyboard.press('Space')
            check('focused volume slider Space still toggles playback without changing volume',
                  not snap()['paused'] and page.evaluate('volLevel')==before_volume)
            page.keyboard.press('ArrowRight')
            check('volume slider arrow adjusts volume without navigating', page.evaluate('volLevel')>before_volume and
                  snap()['id']=='300000001')
            page.evaluate('curVideo().pause()')
            page.wait_for_timeout(30)
            space('Space resumes playback after leaving volume slider', '#play .screen')
            page.locator('#ctrack').focus()
            page.keyboard.press('ArrowRight')
            check('progress slider arrow seeks without switching items',
                  page.evaluate("playId==='300000001' && Number(document.getElementById('ctrack').value)>0"))
            reset()
            page.evaluate('setPlaybackRate(1)')
            page.locator('#plspeed').focus()
            page.evaluate('setVolume(.5)')
            page.keyboard.press('ArrowUp')
            check('speed selector arrows adjust speed without changing volume', page.evaluate(
                "document.activeElement.id==='plspeed' && playbackRate===.75 && volLevel===.5"))
            for selector in ['.screen', '#plnext']:
                reset()
                page.evaluate('setVolume(.5)')
                page.locator('#play ' + selector).focus()
                page.keyboard.press('ArrowDown')
                check('down controls volume '+selector, page.evaluate('Math.abs(volLevel-.45)<1e-9') and snap()['id']=='300000001')
                page.keyboard.press('ArrowRight')
                ready()
                check('right switches video '+selector, snap()['id']=='300000002', snap())
                page.keyboard.press('ArrowLeft')
                ready()
                check('left switches video '+selector, snap()['id']=='300000001', snap())
            reset()
            page.evaluate("() => {window.imgArrowCalled=false;imgState={n:3,i:0};window.savedImgStep=imgStep;imgStep=()=>{imgArrowCalled=true;return true;};}")
            page.keyboard.press('ArrowRight')
            ready()
            check('gallery arrows switch items instead of images', snap()['id']=='300000002' and page.evaluate('!imgArrowCalled'), snap())
            page.evaluate('() => {imgStep=savedImgStep;}')
            page.evaluate('''() => {
                closePlay();
                window.savedGalleryResolver = resolveUrl;
                const colors = ['red', 'green', 'blue'];
                const urls = colors.map(color => 'data:image/svg+xml,' + encodeURIComponent(
                    `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="${color}"/></svg>`));
                window.galleryUrls = urls;
                resolveUrl = () => Promise.resolve({ok:true, kind:'album', url:urls[0], images:urls.map(url => ({url}))});
                openPlay('300000001');
                setPlayerHud(false);
            }''')
            page.wait_for_function("imgState?.i === 0 && screenBox().querySelector('img.vp')?.naturalWidth === 16", timeout=7000)
            page.evaluate('resolveUrl=savedGalleryResolver')

            def gallery_at(index):
                return page.evaluate('''index => playId === '300000001' && imgState?.i === index &&
                    screenBox().querySelector('img.vp')?.src === galleryUrls[index]''', index)

            check('gallery preloads only nearby photos in its current window',
                  page.evaluate('JSON.stringify(preSelf.els.map(img=>Number(img.dataset.index))) === "[1,2]"'))
            page.keyboard.press('a')
            check('gallery A stays on the first photo at the boundary', gallery_at(0))
            page.keyboard.press('d')
            check('gallery D shows the next photo with the HUD hidden', gallery_at(1) and page.evaluate('playerHud.hidden'))
            check('gallery replaces stale preload elements while turning', page.evaluate('''
                preSelf.els.length === 2 && preSelf.els.every(img => img.dataset.index !== '1') &&
                document.querySelectorAll('#prebox img').length === 2'''))
            page.keyboard.press('d')
            check('gallery D shows the last photo', gallery_at(2))
            page.keyboard.press('d')
            check('gallery D stays on the last photo at the boundary', gallery_at(2))
            page.keyboard.press('a')
            check('gallery A shows the previous photo', gallery_at(1))
            page.evaluate("const edit=document.createElement('textarea');edit.id='galleryEdit';screenBox().append(edit);edit.focus()")
            page.keyboard.type('ad')
            check('gallery shortcuts respect text editing', gallery_at(1) and page.locator('#galleryEdit').input_value() == 'ad')
            page.locator('#galleryEdit').evaluate('e => e.remove()')
            reset()
            page.evaluate("const e=document.createElement('textarea');e.id='arrowEdit';e.value='abc';document.querySelector('#playerHud').append(e);e.focus();e.setSelectionRange(1,1)")
            page.keyboard.press('ArrowLeft')
            check('text editing retains arrow cursor', page.evaluate("document.getElementById('arrowEdit').selectionStart===0") and snap()['id']=='300000001')
            page.locator('#arrowEdit').evaluate('e=>e.remove()')
            page.evaluate('closePlay()')
            before_grid=page.evaluate('JSON.stringify({focus:ST[tab].focus,batch:ST[tab].batch})')
            for key in ['ArrowLeft','ArrowRight','ArrowUp','ArrowDown']:
                page.keyboard.press(key)
            check('closed player arrows do not navigate features', before_grid==page.evaluate('JSON.stringify({focus:ST[tab].focus,batch:ST[tab].batch})'))
            page.keyboard.press('Escape')
            reset()
            page.keyboard.down('Space')
            page.evaluate("window.dispatchEvent(new Event('blur'));curVideo().pause()")
            page.wait_for_timeout(30)
            page.keyboard.up('Space')
            page.evaluate('keyTransitions=[]')
            space('window blur clears held key without stale activation')
            reset()
            page.evaluate('setPlayerHud(false)')
            check('retains preceding selector rate across switches', page.evaluate('curVideo().playbackRate === 0.75'))
            page.keyboard.press('x')
            check('step from 0.75 to normal speed', page.evaluate('curVideo().playbackRate === 1 && playerHud.hidden'))
            page.keyboard.press('x')
            check('clean playback speed shortcut', page.evaluate('curVideo().playbackRate === 1.25 && playerHud.hidden'))
            page.keyboard.press('q')
            page.keyboard.press('e')
            page.evaluate('setPlayerHud(true); setPlayerMore(true)')
            check('bookmark and loop controls', page.locator('#playerMarks .mark-jump').count() == 1 and page.locator('#playerMarks [data-mark=b]').is_enabled())
            check('frame controls and seek preview loaded once', all(page.locator(selector).count() == 1 for selector in ('#plpip', '#plsnapshot', '#player-seek-preview', '#playerKeys')))
            page.keyboard.press('c')
            check('clear loop shortcut', page.locator('#playerMarks [data-mark=b]').is_disabled())
            page.evaluate("closePlay();setTab('fav');clearSearch();render()")
            page.locator('#durationMenu summary').click(timeout=5000)
            check('advanced search panel', page.locator('#librarySearchPanel [data-field=year]').is_visible())
            page.locator('#durationMenu summary').click(timeout=5000)
            page.locator('#libraryOrganize').click(timeout=5000)
            page.select_option('#orgScope', 'like', timeout=5000)
            check('organizer selects one source', page.locator('.org-row').count() == 4)
            page.locator('#orgClose').click(timeout=5000)
            page.locator('#grid .au').first.click(timeout=5000)
            check('author page shows local works', page.locator('#libraryAuthor .la-work').count() > 0)
            page.keyboard.press('Escape')
            page.locator('#sidebarCatsAdd').click(timeout=5000)
            check('category suggestions and preview available', all(page.locator('#library-classify [data-lc='+key+']').is_visible() for key in ['suggest','preview']))
            page.keyboard.press('Escape')
            clock = VirtualClock(page, args.clock_mode)
            check_shortcut_contract(page, context, check, reset, ready, clock)
            check_hud_idle(page, context, check, reset, clock)
            if args.hud_evidence:
                capture_hud_evidence(page, context, args.hud_evidence, check)
            check('no runtime errors', not errors, errors)
            print(f'RESULT {sum(results)}/{len(results)} passed; host=' + ('WebView2' if args.desktop_exe else 'Edge'), flush=True)
            return int(not all(results))
        finally:
            if process:
                # Only close our isolated smoke process, never a user's instance.
                if process.poll() is None:
                    try:
                        page.evaluate("bridgeWindow('close')")
                        process.wait(timeout=12)
                    except Exception:
                        process.terminate()
                        process.wait(timeout=5)
            else:
                if 'browser' in locals():
                    browser.close()
            if staging:
                # WebView2 can briefly hold cache files after the host exits.
                for attempt in range(20):
                    try:
                        staging.cleanup()
                        break
                    except PermissionError:
                        if attempt == 19:
                            raise
                        time.sleep(.15)


if __name__ == '__main__':
    raise SystemExit(main())
