# -*- coding: utf-8 -*-
"""Synthetic UI regressions for update/rebuild status residue.

Uses only temporary pages and intercepted account-manager HTTP responses.
No real library, account service, resolver, or network target is touched.
"""
import json
import tempfile
from pathlib import Path

from reva.progress import _png
from reva.frontend import load_template
from reva.security import html_json, render_page
from tests.test_hot_reload import SHELL, batch_of, batches, payload, rows
from tests.support import launch
from playwright.sync_api import sync_playwright


def build_page(work, *, distant=False, unrelated=False, unchanged=False, deep_single=False, large=False):
    fav = rows(29000 if large else 360 if distant else 120 if deep_single else 60)
    liked = rows(30, start=50000)
    if large:
        sizes = [858] + [414] * 67 + [404]
        fav_batches = []
        start = 1
        for i, size in enumerate(sizes):
            fav_batches.append(batch_of('第 %d 批' % i, range(start, start + size)))
            start += size
    elif deep_single:
        fav_batches = [batch_of('2026-12-01', range(1, 91)), batch_of('2026-11-01', range(91, 121))]
    else:
        fav_batches = batches(fav)
    p0 = payload(7, fav, liked, fav_batches=fav_batches)
    if distant or large:
        start = 40000 if large else 900
        recent = rows(30, start=start)
        p1 = payload(8, recent + fav, liked,
                     fav_batches=[batch_of('2026-12-13', range(start, start + 30)), *fav_batches])
    elif unchanged:
        p1 = payload(8, fav, liked, fav_batches=fav_batches)
    else:
        p1 = payload(8, fav if unrelated else rows(61), rows(31, start=50000) if unrelated else liked)
    html = render_page(load_template(), data=p0["data"], batches=p0["batches"],
                       cats=p0["cats"], protocol="tiktokbridge:update",
                       build=p0["build"], snapshot=p0["snapshot"],
                       favicon="", mark="", shell=SHELL)
    page = work / "Bridge.html"
    page.write_text(html, encoding="utf-8")
    (work / "Bridge-data.js").write_text(
        "window.__BRIDGE_DATA=" + html_json(p1) + ";\n", encoding="utf-8")
    (work / "stamp.png").write_bytes(_png(108, 100))  # build 8
    return page


def main():
    target = Path(__file__).resolve().parents[1] / '_runs'
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='update-state-', dir=target) as directory:
        run_checks(Path(directory))


def check_refresh_scroll(browser, work, check, mode):
    work = work / mode
    work.mkdir()
    distant = mode == 'distant'
    terminal = {'failed': 'failed', 'cancelled': 'cancelled'}.get(mode, 'complete')
    kind = 'rebuild' if mode == 'rebuild' else 'sync'
    deep_single = mode in ('unchanged', 'same-stamp')
    large = mode == 'large'
    path = build_page(work, distant=distant, unrelated=mode == 'unrelated',
                      unchanged=kind == 'rebuild' or deep_single, deep_single=deep_single, large=large)
    stamp = work / 'stamp.png'
    stamp.write_bytes(_png(107, 100))
    state = 'idle'
    context = browser.new_context(viewport={'width': 1280, 'height': 800},
                                  reduced_motion='reduce' if mode == 'reduced' else 'no-preference')
    context.add_init_script("window.BRIDGE_ACCOUNT={id:'legacy',port:9021,managerPort:9022,"
                            "managerToken:'synthetic',managed:true};")
    context.route('http**/*', lambda route: route.abort())

    def account_api(route):
        nonlocal state
        headers = {'Access-Control-Allow-Origin': 'null',
                   'Access-Control-Allow-Headers': 'X-Bridge-Token, Content-Type',
                   'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
                   'Access-Control-Allow-Private-Network': 'true'}
        if route.request.method == 'OPTIONS':
            route.fulfill(status=200, headers=headers, body='')
            return
        if route.request.method == 'POST':
            state = 'running'
        task = {'id': 'a'*32, 'account': 'legacy', 'kind': kind, 'state': state}
        if state == 'idle':
            task = {'state': state}
        response = {'ok': True, 'account': 'legacy', 'active': 'legacy', 'task': task,
                    'accounts': [{'id': 'legacy', 'name': '测试', 'verified': True,
                                  'session': {'state': 'logged_in'}}], 'notifications': []}
        if '/progress?' in route.request.url:
            # The real progress projection must preserve the ID that /accounts/sync gave us.
            from threading import RLock
            from unittest.mock import Mock, patch
            from reva import maintenance
            manager = Mock(task=task, lock=RLock())
            manager.registry.base.return_value = work
            with patch.object(maintenance, 'service') as service:
                service.return_value.status.return_value = {}
                response = maintenance.progress(manager, 'legacy')
        route.fulfill(status=200, headers=headers, json=response)

    context.route('http://127.0.0.1:9022/**', account_api)
    try:
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(path.as_uri())
        page.wait_for_selector('#grid .card')
        origin = page.evaluate("""async ({distant, deepSingle, large}) => {
            for (let i = 0; i < 10; i++) await new Promise(requestAnimationFrame);
            if (large || distant) setBatch(large ? 65 : 10);
            else window.scrollTo({top: deepSingle ? 1850 : 360, behavior: 'instant'});
            for (let i = 0; i < 12; i++) await new Promise(requestAnimationFrame);
            return {y: scrollY, batch: ST.fav.batch, anchor: captureAnchor(),
                    mounted: [...feedSecs.keys()]};
        }""", {'distant': distant, 'deepSingle': deep_single, 'large': large})
        assert origin['y'] > 250 and origin['anchor'], origin
        if distant or large:
            assert origin['batch'] >= (64 if large else 9) and 0 not in origin['mounted'], origin
        if deep_single:
            assert origin['y'] == 1850 and origin['batch'] == 0, origin
        page.evaluate("""({mode, id}) => {
            window.refreshFrames = null;
            const record = () => {
                let start;
                const frames = window.refreshFrames = [];
                let previous, still = 0;
                const sample = now => {
                    start ??= now;
                    const elapsed = Math.round(now - start);
                    const sections = new Map([...feedSecs].map(([k, sec]) => [k, sec.getBoundingClientRect().top]));
                    const shared = previous && [...sections.keys()].find(k => previous.has(k));
                    const dy = shared === undefined ? null : sections.get(shared) - previous.get(shared);
                    previous = sections;
                    const card = document.querySelector('#grid .card[data-id="' + id + '"]');
                    frames.push({t: elapsed, y: scrollY, dy, mounted: sections.size,
                                 first: Math.min(...sections.keys()), top: card?.getBoundingClientRect().top});
                    if (mode === 'interrupt' && elapsed >= 135 && !window.interrupted) {
                        window.interrupted = scrollY;
                        window.dispatchEvent(new WheelEvent('wheel'));
                    }
                    still = refreshScroll ? 0 : still + 1;
                    if (still >= 4 || elapsed > 5000) window.refreshMeasured = true;
                    else requestAnimationFrame(sample);
                };
                requestAnimationFrame(sample);
            };
            if (mode === 'same-stamp') {
                const watch = () => refreshScroll ? record() : requestAnimationFrame(watch);
                requestAnimationFrame(watch);
            } else document.addEventListener('bridge:library-updated', record, {once: true});
        }""", {'mode': mode, 'id': origin['anchor']['id']})
        if kind == 'rebuild':
            page.evaluate("() => bridgeAccountCommand('rebuild')")
        elif mode != 'unrelated':
            page.wait_for_function("document.querySelector('#account-status').dataset.state === 'idle'")
            page.locator('#upd').evaluate('(button) => button.click()')
            page.wait_for_function("updRunning && requestedLibraryUpdate")
        if mode not in ('pill', 'manual', 'early-click'):
            page.evaluate("() => { lastAct = 0; }")
        if mode == 'busy':
            page.evaluate("() => playBox.classList.add('on')")
        elif mode == 'author':
            page.evaluate("() => document.querySelector('#libraryAuthor').show()")
        elif mode in ('pill', 'manual'):
            page.evaluate("() => { window.wheels = setInterval(() => window.dispatchEvent(new WheelEvent('wheel')), 80); }")
        elif mode == 'early-click':
            page.evaluate("() => window.dispatchEvent(new WheelEvent('wheel'))")
        if terminal == 'complete' and mode != 'same-stamp':
            stamp.write_bytes(_png(108, 100))
        if mode in ('unrelated', 'early-click'):
            page.evaluate('() => checkFresh()')
        if mode == 'early-click':
            page.locator('.fresh-pill.on').evaluate('(button) => button.click()')
            page.wait_for_timeout(250)
            check('early capsule click waits for successful sync', page.evaluate('dataBuild') == 7)
        state = terminal
        if terminal == 'failed':
            page.wait_for_function("updLbl.classList.contains('bad') && !updRunning", timeout=12000)
        elif terminal == 'cancelled':
            page.wait_for_function("!updRunning && !updBox.classList.contains('on')", timeout=12000)
        elif mode in ('busy', 'author'):
            page.wait_for_function("pendingBuild === 8 && !!document.querySelector('.fresh-pill.on')", timeout=12000)
            if mode == 'busy':
                page.locator('.fresh-pill.on').evaluate('(button) => button.click()')
                page.wait_for_timeout(300)
                check('manual load defers while playback stays open', page.evaluate("playBox.classList.contains('on')")
                      and page.evaluate('dataBuild') == 7)
        else:
            if mode in ('pill', 'manual'):
                page.wait_for_selector('.fresh-pill.on', timeout=12000)
                page.evaluate('() => clearInterval(window.wheels)')
                check(mode + ' shows the capsule at the old position',
                      page.evaluate('dataBuild') == 7 and page.evaluate('scrollY') == origin['y'])
                if mode == 'manual':
                    page.locator('.fresh-pill.on').evaluate('(button) => button.click()')
            page.wait_for_function('window.refreshMeasured === true', timeout=12000)
        result = page.evaluate("""() => ({build: dataBuild, y: scrollY, batch: ST.fav.batch,
            first: document.querySelector('.bsec[data-b="0"] .card')?.dataset.id,
            focus: ST.fav.focus, running: updRunning, pending: pendingBuild, moving: !!refreshScroll,
            frames: window.refreshFrames, interrupted: window.interrupted, anchor: captureAnchor()})""")
        frames = result.pop('frames') or []
        if mode in ('short', 'distant', 'pill', 'manual', 'early-click', 'rebuild', 'unchanged', 'same-stamp', 'large'):
            first = frames[0] if frames else {}
            middle = [f for f in frames if f['y'] > 0 and (f['dy'] or 0) > 1]
            zero = next((f['t'] for f in frames if f['y'] == 0 and f['first'] == 0), 0)
            steps = [f['dy'] for f in frames[1:] if f['dy'] is not None]
            visited = {f['first'] for f in frames}
            result.update(origin=origin, first_frame=first, middle_count=len(middle), top_ms=zero,
                          travel=round(sum(steps)), max_step=round(max(steps, default=0)),
                          min_step=round(min(steps, default=0)), visited=sorted(visited),
                          max_mounted=max((f['mounted'] for f in frames), default=0))
            to_first = next((i for i, f in enumerate(frames) if f['first'] == 0), len(frames))
            final_id = '40000' if large else '900' if distant else '1'
            check(mode + ' scrolls through real intermediate frames to the newest batch',
                  first.get('top') is not None and abs(first['top'] - origin['anchor']['top']) <= 2
                  and len(middle) >= 8 and 250 <= zero <= 4500
                  and result['min_step'] >= -2 and result['max_step'] <= 562
                  and result['y'] == 0 and result['batch'] == 0 and not result['moving']
                  and not result['running'] and not result['pending']
                  and result['build'] == (7 if mode == 'same-stamp' else 8)
                  and result['first'] == result['focus'] == final_id
                  and (not deep_single or result['travel'] >= 1830)
                  and (not distant or len(visited) >= 9 and result['travel'] > 6000
                       and result['max_mounted'] <= 4)
                  and (not large or 1200 <= zero <= 2400 and result['max_mounted'] <= 4
                       and sum((f['dy'] or 0) > 1 for f in frames[:to_first]) >= 8
                       and sum(f['y'] > 0 and (f['dy'] or 0) > 1 for f in frames[to_first:]) >= 8), result)
        elif mode == 'reduced':
            check('reduced motion goes directly to the first batch',
                  result['batch'] == 0 and all(f['y'] == 0 for f in frames), result)
        elif mode == 'interrupt':
            check('wheel input cancels the remaining scroll', result['interrupted'] > 0
                  and result['y'] == result['interrupted'], result)
        else:
            check(mode + ' leaves the reading anchor in place',
                  result['build'] == (8 if mode == 'unrelated' else 7)
                  and abs(result['y'] - origin['y']) <= 2 and result['anchor'] == origin['anchor'], result)
        check(mode + ' has no page errors', not errors, errors)
    finally:
        context.close()


def check_sync_sidebar(browser, page_path, check):
    """Account status and phase details can arrive independently or out of order."""
    context = browser.new_context(viewport={'width': 927, 'height': 540}, reduced_motion='reduce')
    context.route('http**/*', lambda route: route.abort())
    context.add_init_script('''
      window.BRIDGE_ACCOUNT={id:'legacy',managerPort:9022,managed:true};
      window.accountTask={id:'a'.repeat(32),kind:'sync',account:'legacy',state:'running'};
      window.phaseTask={...accountTask}; window.phaseReads=0; window.posts=0;
      window.fetch=async (url, opts={})=>{
        const path=new URL(url,location.href).pathname;
        if (path==='/accounts') {
          if (window.disconnected) throw new TypeError('offline');
          return Response.json({ok:true,active:'legacy',accounts:[{id:'legacy',name:'测试',verified:true,
            session:{state:'logged_in'}}],task:accountTask});
        }
        if (path==='/progress') {
          phaseReads++;
          if (window.disconnected) throw new TypeError('offline');
          return Response.json({ok:true,account:'legacy',task:phaseTask,
            progress:{stage:'session',message:'验证登录状态',state:'running',elapsed_seconds:222}});
        }
        if (path.startsWith('/accounts/') && opts.method==='POST') posts++;
        throw new TypeError('blocked');
      };
    ''')
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.set_default_timeout(6000)
    try:
        page.goto(page_path.as_uri())
        page.wait_for_function("updRunning && updLbl.textContent.includes('验证登录状态')")
        read = '''() => ({busy:updRunning, disabled:updBtn.disabled || updFullBtn.disabled,
            dot:syncStatus.dataset.state, visible:updBox.classList.contains('on'),
            phase:updLbl.innerText, time:updT.innerText, posts, reads:phaseReads})'''
        active = page.evaluate(read)
        check('running verification is visible before the failure', active['visible'] and active['disabled'], active)
        page.evaluate("accountTask.state='failed'")
        page.wait_for_function("document.getElementById('syncStatus').dataset.state==='error'")
        page.wait_for_timeout(1600)
        failed = page.evaluate(read)
        check('failed account ends verification even with stale running progress',
              not failed['busy'] and not failed['disabled'] and not failed['time']
              and '验证' not in failed['phase'] and failed['posts'] == 0 and failed['reads'] >= 2, failed)
        page.wait_for_function("!updBox.classList.contains('on')")
        check('brief failure clears, status remains accessible',
              page.get_attribute('#sidebarOpen', 'data-sync') == 'error' and not page.evaluate('updRunning'),
              page.evaluate(read))
        page.evaluate('''() => {
          window.accountTask={...accountTask,id:'b'.repeat(32),state:'running'};
          window.phaseTask={...accountTask};
        }''')
        page.wait_for_function("updRunning && syncStatus.dataset.state==='warning'")
        for width, height in [(1280, 720), (927, 540), (800, 480), (390, 550)]:
            page.set_viewport_size({'width': width, 'height': height})
            if width <= 760:
                check('collapsed sidebar exposes running status',
                      page.get_attribute('#sidebarOpen', 'data-sync') == 'running', page.evaluate(read))
                page.evaluate("toast('本地库提示', {ms: 8000})")
                page.click('#sidebarOpen')
            page.wait_for_selector('#syncToggle')
            for opened in (False, True):
                if opened:
                    page.click('#syncToggle')
                rects = page.evaluate('''() => {
                  const frame=librarySidebar.getBoundingClientRect();
                  const ids=['syncToggle','updbox','setopen',...(syncMenu.open?['upd','updfull']:[])];
                  return ids.flatMap(id=>{
                    const el=document.getElementById(id), r=el.getBoundingClientRect();
                    const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                    return r.top<frame.top || r.bottom>frame.bottom || r.right>frame.right || !r.width ||
                      (id!=='updbox' && !el.contains(hit)) ?
                      [{id,top:r.top,bottom:r.bottom,limit:frame.bottom,hit:hit?.id || hit?.className}] : [];
                  });
                }''')
                check(f'{width}x{height} sync menu open={opened} and settings fit', not rects, rects)
                if opened:
                    page.click('#syncToggle')
        page.evaluate('window.disconnected=true')
        page.wait_for_function("syncStatus.dataset.state==='error'")
        lost = page.evaluate(read)
        check('service outage drops stale phase and clock without posting a cancel',
              not lost['busy'] and not lost['visible'] and not lost['time'] and not lost['posts'], lost)
        page.evaluate('window.disconnected=false')
        page.wait_for_function("updRunning && syncStatus.dataset.state==='warning'", timeout=10000)
        page.evaluate("accountTask.state='cancelled'")
        page.wait_for_function("!updRunning && !updBox.classList.contains('on') && !updBtn.disabled")
        check('cancellation releases controls and no page errors', not errors and not page.evaluate('posts'), errors)
    finally:
        context.close()


def run_checks(work):
    page_path = build_page(work)
    results = []

    def check(name, ok, evidence=None):
        results.append(bool(ok))
        print(("PASS " if ok else "FAIL ") + name + " " + json.dumps(evidence, ensure_ascii=False), flush=True)
        assert ok, evidence

    with sync_playwright() as pw:
        browser = launch(pw, headless=True, args=['--no-first-run', '--mute-audio', '--disable-background-networking'])
        try:
            check_sync_sidebar(browser, page_path, check)
            for mode in ('short', 'distant', 'large', 'unchanged', 'same-stamp', 'pill', 'early-click',
                         'unrelated', 'failed', 'cancelled', 'busy', 'reduced', 'interrupt',
                         'manual', 'rebuild', 'author'):
                check_refresh_scroll(browser, work, check, mode)

            # 1) Structured progress active -> complete must settle the overlay, clear busy state,
            #    apply the newer hot payload and not keep suppressing/reviving the legacy PNG path.
            phase = {"mode": "active"}
            tried = []
            manager = {"url": "http://127.0.0.1:9022"}
            def route_manager(route):
                request = route.request
                headers = {
                    "Access-Control-Allow-Origin": "null",
                    "Access-Control-Allow-Headers": "X-Bridge-Token",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Private-Network": "true",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=200, headers=headers, body="")
                    return
                tried.append(request.url)
                if "/progress?" in request.url:
                    if phase["mode"] == "active":
                        body = {"ok": True, "account": "legacy",
                                "task": {"id": "t1", "kind": "sync", "account": "legacy", "state": "running"},
                                "progress": {"state": "running", "stage": "likes", "message": "同步喜欢",
                                             "count": 5, "elapsed_seconds": 3}}
                    else:
                        body = {"ok": True, "account": "legacy",
                                "task": {"id": "t1", "kind": "sync", "account": "legacy", "state": "complete"},
                                # The last file update can lag behind the worker exit.
                                "progress": {"state": "running", "stage": "build", "message": "正在重建",
                                             "count": 0, "elapsed_seconds": 5}}
                else:
                    body = {"ok": True, "notifications": []}
                route.fulfill(status=200, headers={**headers, "Content-Type": "application/json"},
                              body=json.dumps(body, ensure_ascii=False))
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            context.add_init_script(
                "window.BRIDGE_ACCOUNT={id:'legacy',port:9021,managerPort:9022,"
                "managerToken:'synthetic',managed:true};")
            context.route('http**/*', lambda route: route.abort())
            context.route(manager["url"] + "/**", route_manager)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_function(
                "document.getElementById('updbox').classList.contains('on') && "
                "document.getElementById('updlbl').textContent.includes('同步喜欢')", timeout=9000)
            active = page.evaluate("""() => ({
                running: updRunning, box: updBox.classList.contains('on'),
                label: updLbl.textContent, updDisabled: updBtn.disabled,
                fullDisabled: updFullBtn.disabled})""")
            check("structured sync progress shows overlay and busy state",
                  active["running"] and active["box"] and active["updDisabled"] and active["fullDisabled"]
                  and "5" in active["label"], active)
            phase["mode"] = "complete"
            page.evaluate("() => { lastAct = 0; }")
            page.wait_for_function("dataBuild === 8 && DATA.fav.length === 61", timeout=15000)
            settled = page.evaluate("""() => ({
                running: updRunning, box: updBox.classList.contains('on'),
                pending: pendingBuild, dataBuild: dataBuild,
                pill: !!document.querySelector('.fresh-pill.on'),
                updDisabled: updBtn.disabled})""")
            check("completion clears busy/pending/overlay and hot-swaps once",
                  not settled["running"] and not settled["box"] and settled["pending"] == 0
                  and settled["dataBuild"] == 8 and not settled["pill"] and not settled["updDisabled"], settled)
            page.wait_for_timeout(7000)
            later = page.evaluate("""() => ({running: updRunning, box: updBox.classList.contains('on'),
                dataBuild: dataBuild})""")
            check("terminal structured status is not re-shown on later polls",
                  not later["running"] and not later["box"] and later["dataBuild"] == 8, later)
            check("no page errors in managed status scenario", errors == [], errors)
            context.close()

            # 2) Manual rebuild also shows progress (task-only, empty structured progress) and settles.
            rebuild = {"mode": "active"}
            def route_rebuild(route):
                request = route.request
                headers = {
                    "Access-Control-Allow-Origin": "null",
                    "Access-Control-Allow-Headers": "X-Bridge-Token",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Private-Network": "true",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=200, headers=headers, body="")
                    return
                if "/progress?" in request.url:
                    state = "running" if rebuild["mode"] == "active" else "complete"
                    body = {"ok": True, "account": "legacy",
                            "task": {"id": "r1", "kind": "rebuild", "account": "legacy", "state": state},
                            "progress": {}}
                else:
                    body = {"ok": True, "notifications": []}
                route.fulfill(status=200, headers={**headers, "Content-Type": "application/json"},
                              body=json.dumps(body, ensure_ascii=False))
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            context.add_init_script(
                "window.BRIDGE_ACCOUNT={id:'legacy',port:9021,managerPort:9022,"
                "managerToken:'synthetic',managed:true};")
            context.route('http**/*', lambda route: route.abort())
            context.route(manager["url"] + "/**", route_rebuild)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_function(
                "document.getElementById('updbox').classList.contains('on') && "
                "document.getElementById('updlbl').textContent.includes('正在生成本地库')", timeout=9000)
            showing = page.evaluate("() => ({running: updRunning, label: updLbl.textContent})")
            check("manual rebuild running state uses task-only progress", showing["running"] and "正在生成本地库" in showing["label"], showing)
            rebuild["mode"] = "complete"
            page.evaluate("() => { lastAct = 0; }")
            page.wait_for_function("dataBuild === 8 && !updRunning && !updBox.classList.contains('on')", timeout=15000)
            done = page.evaluate("() => ({running: updRunning, box: updBox.classList.contains('on'), dataBuild: dataBuild})")
            check("manual rebuild completion clears overlay and hot-swaps", not done["running"] and not done["box"] and done["dataBuild"] == 8, done)
            check("no page errors in manual rebuild scenario", errors == [], errors)
            context.close()

            # 3) Legacy PNG error stage is terminal: settle once, do not keep updRunning stuck.
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            context.route('http**/*', lambda route: route.abort())
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_timeout(150)
            result = page.evaluate("""async () => {
                const NativeImage = Image;
                let width = 100, height = 350, loads = 0; // stage 5 (error)
                window.Image = class {
                    constructor(){ this.naturalWidth = width; this.naturalHeight = height; }
                    set src(v){ loads++; setTimeout(() => this.onload && this.onload(), 0); }
                };
                updRunning = false; updStage = 0; started = 0; updErrorShown = false;
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const first = {running: updRunning, shown: updErrorShown,
                    box: updBox.classList.contains('on'), label: updLbl.textContent,
                    bad: updLbl.classList.contains('bad')};
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const second = {running: updRunning, shown: updErrorShown,
                    box: updBox.classList.contains('on'), label: updLbl.textContent};
                width = 100; height = 100; // stage 0 clears the terminal marker
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const cleared = {shown: updErrorShown, running: updRunning};
                window.Image = NativeImage;
                return {first, second, cleared, loads};
            }""")
            check("legacy error stage settles once without leaving running stuck",
                  (not result["first"]["running"]) and result["first"]["shown"]
                  and result["first"]["box"] and result["first"]["bad"]
                  and "同步失败" in result["first"]["label"]
                  and (not result["second"]["running"]) and result["second"]["label"] == result["first"]["label"]
                  and (not result["cleared"]["shown"]), result)
            check("no page errors in legacy stage scenario", errors == [], errors)
            context.close()
        finally:
            browser.close()
    print("OK update state regressions (%d checks)" % len(results))


if __name__ == "__main__":
    main()
