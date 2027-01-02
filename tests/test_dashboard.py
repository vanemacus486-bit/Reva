"""Synthetic dashboard regression in headless Chromium. Run with -B -m tests.test_dashboard."""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

from reva.frontend import load_template
from reva.security import render_page
from tests import test_discover_desktop as fixture
from tests.support import launch
from tests.test_hot_reload import payload, rows
from tests.test_timeline import row

OPEN = '#dashboardBtn'
DIALOG = 'dialog#libraryDashboard'
SOURCE = DIALOG + ' button[data-source={}]'
YEAR = DIALOG + ' select[data-year]'
ORIGIN = 'http://127.0.0.1:19186'
PAGE = ORIGIN + '/Bridge.html'
LOCAL_ID = '7100000000000000007'


def item(number, date):
    quarter = f'{date[:4]}Q{(int(date[5:7]) - 1) // 3 + 1}' if date else '2026Q1'
    result = row(str(7100000000000000000 + number), quarter, date)
    result.pop('create_time')  # Unknown means no publication timestamp, even with a batch quarter.
    if date:
        result['create_time'] = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())
    else:
        result.pop('publish')
    return result


def snapshot(build, fav, like, hot, bin_rows):
    result = payload(build, fav, like)
    result['data'].update(hot=hot, bin=bin_rows)
    for name, items in result['data'].items():
        groups = {}
        for entry in items:
            groups.setdefault(entry['q'], []).append(entry['aweme_id'])
        result['batches'][name] = [dict(name=q, q=q, part=1, parts=1, count=len(ids), ids=ids)
                                   for q, ids in sorted(groups.items(), reverse=True)]
    return result


def legacy_publish_snapshot():
    # rows_for formats a missing create_time as Unix zero in the UTC+8 local snapshot.
    placeholder = '1970-01-01 08:00'
    missing = dict(item(18, ''), create_time=None, publish=placeholder)
    overlap = dict(item(19, ''), create_time=None, publish=placeholder)
    return snapshot(10, [missing, overlap], [item(19, '2026-02-20')], [], [])


def snapshots():
    a, b, c, d, e, category, old, replacement = (
        item(n, date) for n, date in enumerate((
            '2026-01-12', '2026-01-20', '2026-02-16', '', '2026-03-12', '2026-04-15',
            '2025-12-18', '2026-03-19'), 10)
    )
    return (
        snapshot(7, [a, b, dict(a), d], [b, c], [category], [e]),
        snapshot(8, [a, b, dict(a), d, old], [b, c], [category], [e]),
        snapshot(9, [replacement, old], [replacement], [category], [e]),
        snapshot(11, [], [], [], []),
    )


LOCAL_LIKES = dict(state='ok', mix=True, items=[dict(
    aweme_id=LOCAL_ID, author='synthetic', author_uid='123', desc='synthetic local like',
    duration_ms=10000, create_time=item(7, '2026-05-18')['create_time'],
    updated=item(7, '2026-05-19')['create_time'])])


def dashboard_html(origin, probe=''):
    parsed = urlsplit(origin)
    assert origin == f'http://127.0.0.1:{parsed.port}' and 1024 <= parsed.port <= 65535
    assert parsed.port not in (9021, 9022)
    initial = snapshots()[0]
    template = load_template().replace('<script src="bridge-auth.js"></script>',
                                       '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    html = render_page(template, data=initial['data'], batches=initial['batches'], cats=initial['cats'],
                       protocol='fixture:no-op', build=initial['build'], snapshot=initial['snapshot'],
                       favicon='', mark='', shell=initial['shell'])
    # Keep the existing desktop CSP and popup/frame guards while supplying this fixture's data.
    with patch.object(fixture, 'timeline_html', return_value=html), patch.object(fixture, 'PROBE', probe):
        html = fixture.synthetic_html(origin)
    html = html.replace(f'media-src {origin} blob:;', "media-src 'none';")
    assert f'connect-src {origin};' in html and "media-src 'none';" in html
    assert '<script src=' not in html and '"managed": false' in html
    return html


# Shared DOM checks are also evaluated inside the private WebView2 page.
DOM_CHECKS = r'''
const find = s => document.querySelector(s);
const dashboard = () => find('dialog#libraryDashboard');
const sources = ['all', 'fav', 'both', 'like'];
const source = key => dashboard().querySelector(`button[data-source=${key}]`);
const year = () => dashboard().querySelector('select[data-year]');
const require = (ok, reason) => { if (!ok) throw Error(reason); };
const rect = el => el.getBoundingClientRect();
const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
function closeControl() {
  const buttons = [...dashboard().querySelectorAll('button')];
  const close = buttons.filter(el => /关闭|\bclose\b/i.test(
    [el.getAttribute('aria-label'), el.title, el.innerText].filter(Boolean).join(' ')));
  require(close.length === 1, 'expected one named close button');
  return close[0];
}
function hit(el, label) {
  require(visible(el) && !el.disabled && !el.closest('[inert]'), 'unavailable ' + label);
  const r = rect(el);
  require(r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1,
    `${label} outside ${innerWidth}×${innerHeight}: ${JSON.stringify(r)}`);
  const point = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  require(el.contains(point), `${label} covered by ${point?.id || point?.className || point?.tagName}`);
}
async function stable(elements) {
  let previous = '', frames = 0;
  for (let i = 0; i < 120; i++) {
    await new Promise(requestAnimationFrame);
    const nodes = elements().filter(Boolean);
    const sample = JSON.stringify([innerWidth, innerHeight, ...nodes.map(el => rect(el).toJSON())]);
    const moving = nodes.some(el => el.getAnimations().some(a => a.playState === 'running' &&
      Number.isFinite(a.effect.getComputedTiming().endTime)));
    frames = !moving && sample === previous ? frames + 1 : 0;
    if (frames >= 6) return;
    previous = sample;
  }
  throw Error('dashboard/viewport geometry did not stabilize');
}
async function layout() {
  await stable(() => [dashboard(), ...sources.map(source), year(), closeControl()]);
  const d = dashboard();
  require(d.matches(':modal'), 'dashboard must be modal');
  require(document.documentElement.scrollWidth <= innerWidth + 1, 'document overflows horizontally');
  require(d.scrollWidth <= d.clientWidth + 1, 'dashboard overflows horizontally');
  const dr = rect(d);
  require(dr.left >= -1 && dr.right <= innerWidth + 1 && dr.top >= -1 && dr.bottom <= innerHeight + 1,
    'dashboard outside viewport: ' + JSON.stringify(dr));
  for (const [label, control] of [...sources.map(key => [key, source(key)]), ['year', year()], ['close', closeControl()]]) {
    control.scrollIntoView({block:'nearest', inline:'nearest', behavior:'instant'});
    hit(control, label);
  }
  for (const el of d.querySelectorAll('[data-month]')) {
    const r = rect(el);
    require(visible(el) && r.width > 0 && r.left >= dr.left - 1 && r.right <= dr.right + 1 &&
      r.left >= -1 && r.right <= innerWidth + 1, 'month clipped horizontally: ' + el.dataset.month);
  }
  const last = d.querySelector('[data-month="12"]');
  last.scrollIntoView({block:'nearest', behavior:'instant'});
  hit(last, 'December bucket after scrolling');
  closeControl().scrollIntoView({block:'start', behavior:'instant'});
  d.scrollTop = 0;
}
async function shortViewportFirstPaint() {
  const d = dashboard();
  const december = d.querySelector('[data-month="12"]');
  const unknownDate = d.querySelector('[data-unknown]')?.parentElement;
  require(december && unknownDate, 'missing December or unknown-date row');
  await stable(() => [d, december, unknownDate]);
  const bounds = rect(d);
  const contentBottom = Math.min(bounds.top + d.clientTop + d.clientHeight, innerHeight);
  const metrics = {width:innerWidth, height:innerHeight, scrollTop:d.scrollTop,
    scrollHeight:d.scrollHeight, clientHeight:d.clientHeight,
    decemberBottom:rect(december).bottom, unknownBottom:rect(unknownDate).bottom, contentBottom};
  const evidence = JSON.stringify(metrics);
  require(metrics.scrollTop === 0 && metrics.scrollHeight === metrics.clientHeight,
    'short dashboard requires vertical scrolling: ' + evidence);
  for (const [label, row] of [['December', december], ['unknown date', unknownDate]]) {
    require(rect(row).top >= bounds.top + d.clientTop && rect(row).bottom <= contentBottom,
      `${label} clipped on first paint: ${evidence}`);
    hit(row, label + ' on first paint');
  }
  counts(2,1);
  unknown(1);
  return metrics;
}
function counts(jan=0, feb=0, mar=0, dec=0) {
  const entries = [...dashboard().querySelectorAll('[data-month][data-count]')];
  const expected = [jan, feb, mar, 0, 0, 0, 0, 0, 0, 0, 0, dec];
  require(entries.length === 12, 'expected exactly 12 month buckets');
  for (let i = 1; i <= 12; i++) {
    const matches = entries.filter(el => el.dataset.month === String(i));
    require(matches.length === 1 && matches[0].dataset.count === String(expected[i-1]),
      `month ${i}: expected ${expected[i-1]}, got ${matches.map(el => el.dataset.count)}`);
  }
}
function totals(expected) {
  for (const [key, count] of Object.entries(expected)) {
    const button = source(key);
    require(visible(button), 'missing source ' + key);
    const numbers = (button.innerText + ' ' + (button.getAttribute('aria-label') || '')).match(/\d+/g) || [];
    require(numbers.includes(String(count)), `source ${key}: expected ${count}, got ${button.innerText}`);
  }
}
function unknown(count) {
  const label = /未知|未标注|无(?:发布日期|日期)|缺(?:少|失)?(?:发布日期|日期)|unknown/i;
  const value = new RegExp(`(?:^|[^0-9])${count}(?:[^0-9]|$)`);
  // Find the smallest visible unit that describes the unknown-date bucket and its count.
  const units = [...dashboard().querySelectorAll('*')].filter(el => visible(el) &&
    !el.matches('script,style,svg,select,option') && label.test(el.innerText || '') &&
    !el.querySelector('[data-source],[data-month],select'));
  require(units.some(el => value.test(el.innerText)), `missing visible unknown-date count ${count}`);
}
function onlyYear2026() {
  const years = Array.from(year().options, option => option.value);
  require(years.length === 1 && years[0] === '2026', 'unexpected years: ' + JSON.stringify(years));
}
function selected(key) {
  require(sources.every(name => source(name).getAttribute('aria-pressed') === String(name === key)),
    'source selection mismatch: ' + key);
}
function libraryState() {
  return {tab:document.body.dataset.tab, batch:ST[tab].batch, search:find('#bar').classList.contains('searching'),
    playing:find('#play').classList.contains('on'), settings:find('#set').classList.contains('on')};
}
function cleanPage() {
  require(window === top && !frames.length && !find('iframe,webview,object,embed'), 'unexpected frame');
  require(!fixtureErrors.length && !window.__bridgeErrors?.length,
    JSON.stringify([fixtureErrors, window.__bridgeErrors]));
}
'''


def js(page, statements):
    return page.evaluate('(async () => {' + DOM_CHECKS + '\n' + statements + '\n})()')


def open_dashboard(page):
    js(page, 'await stable(() => [find("#librarySidebar"), find("#dashboardBtn")]); hit(find("#dashboardBtn"), "entry");')
    entry = page.get_by_role('button', name='概览', exact=True)
    assert entry.get_attribute('id') == 'dashboardBtn'
    assert entry.get_attribute('title') == '概览'
    assert entry.locator('.sidebar-label').text_content() == '概览'
    entry.click()
    dialog = page.get_by_role('dialog', name='概览', exact=True)
    assert dialog.get_attribute('id') == 'libraryDashboard'
    assert dialog.get_by_role('heading', name='概览', exact=True).is_visible()
    assert dialog.evaluate('(el) => el.contains(document.activeElement)')


def wait_closed(page, focus=OPEN):
    page.locator(DIALOG + '[open]').wait_for(state='detached')
    page.wait_for_function('selector => document.activeElement === document.querySelector(selector)', arg=focus)


def click_close(page, focus=OPEN):
    # Resolve the control semantically, then let Playwright perform its hit-tested click.
    close = page.locator(DIALOG).get_by_role('button', name=re.compile(r'关闭|\bclose\b', re.I))
    close.click()
    wait_closed(page, focus)


def check_backdrop_wheel(page):
    long_list = snapshot(12, rows(90, start=100), [], [], [])
    page.evaluate('p => applyPayload(p)', long_list)
    page.wait_for_function('document.documentElement.scrollHeight - innerHeight > 900')
    page.mouse.move(700, 500)
    page.mouse.wheel(0, 240)
    page.wait_for_function('() => scrollY > 0')
    open_dashboard(page)
    before = js(page, '''await stable(() => [dashboard()]);
      const d = dashboard(), box = rect(d);
      const x = Math.floor(box.left / 2), y = Math.floor((box.top + box.bottom) / 2);
      require(x >= 0 && x < box.left && document.elementFromPoint(x, y) === d,
        'wheel point does not hit the modal backdrop');
      const start = scrollY;
      require(document.documentElement.scrollHeight - innerHeight - start > 650,
        'background has insufficient remaining scroll range');
      window.fixtureBackdropWheel = false;
      window.addEventListener('wheel', e => { window.fixtureBackdropWheel = e.isTrusted && e.target === d; },
        {capture:true, once:true});
      return {x,y,start};''')
    page.mouse.move(before['x'], before['y'])
    page.mouse.wheel(0, 600)
    page.wait_for_function('window.fixtureBackdropWheel === true')
    after = js(page, '''const positions = [];
      for (let i = 0; i < 12; i++) { await new Promise(requestAnimationFrame); positions.push(scrollY); }
      return positions;''')
    assert all(y == before['start'] for y in after), (before, after)
    click_close(page)
    page.mouse.wheel(0, 600)
    page.wait_for_function('start => scrollY > start', arg=before['start'])
    reopened_scroll = page.evaluate('scrollY')
    print(f"PASS trusted backdrop wheel: scrollY {before['start']} → {after[-1]}, after close {reopened_scroll}", flush=True)


def exercise(page, screenshot=None):
    page.wait_for_function(f'Boolean(IDX.like[{json.dumps(LOCAL_ID)}]?.localLike)')
    page.locator('#grid .card[data-id]').first.wait_for()
    open_dashboard(page)
    js(page, "await layout(); totals({all:4,fav:2,both:1,like:1}); selected('all'); counts(2,1); unknown(1);")
    for key, jan, feb, missing in [('fav', 1, 0, 1), ('like', 0, 1, 0), ('both', 1, 0, 0), ('all', 2, 1, 1)]:
        page.locator(SOURCE.format(key)).click()
        js(page, f'selected({key!r}); counts({jan},{feb}); unknown({missing});')

    initial_state = js(page, 'return libraryState();')
    for key in ('3', '/', 'ArrowDown', ','):
        page.keyboard.press(key)
        assert js(page, 'return libraryState();') == initial_state, f'{key} reached the library'
        assert page.locator(DIALOG + '[open]').is_visible(), key
    page.keyboard.press('Escape')
    wait_closed(page)
    # Positive control: the same shortcut really changes views outside the dialog.
    page.keyboard.press('3')
    page.wait_for_selector(f'body[data-tab=like] #grid .card[data-id="{LOCAL_ID}"]')
    page.keyboard.press('1')
    page.wait_for_selector('body[data-tab=fav] #grid .card[data-id]')
    open_dashboard(page)
    click_close(page)

    # Open and collapse the rail through its actual controls. Check the card subtree,
    # since continuous view nests cards in batch sections under #grid.
    for expanded in (True, False):
        page.locator('#sidebarClose').click()
        js(page, 'await stable(() => [find("#librarySidebar"), find("#dashboardBtn"), find("#grid .card")]);')
        assert page.locator('#sidebarClose').get_attribute('aria-expanded') == str(expanded).lower()
        js(page, '''const cards = [...document.querySelectorAll('#grid .card[data-id]')].filter(el => {
          const r = rect(el); return r.height > 0 && r.top >= rect(find('#bar')).bottom && r.bottom <= innerHeight;
        });
        require(cards.length && cards.every(el => el.querySelector('.shot')), 'blank/missing visible cards after sidebar toggle');''')
        open_dashboard(page)
        js(page, 'counts(2,1);')
        click_close(page)

    # Exact CSS viewports. The entry is inside the drawer, which auto-collapses on open.
    for width in (320, 390):
        page.set_viewport_size({'width': width, 'height': 550})
        page.wait_for_function(f'innerWidth === {width} && innerHeight === 550')
        assert page.locator('#librarySidebar').get_attribute('aria-hidden') == 'true'
        page.locator('#sidebarOpen').click()
        open_dashboard(page)
        assert page.locator('#librarySidebar').get_attribute('aria-hidden') == 'true'
        metrics = js(page, 'return await shortViewportFirstPaint();')
        print('PASS short dashboard first paint', json.dumps(metrics), flush=True)
        if screenshot is not None and width == 390:
            page.screenshot(path=screenshot, animations='disabled')
        js(page, 'await layout(); counts(2,1);')
        page.locator(SOURCE.format('like')).click()
        js(page, 'counts(0,1);')
        page.locator(SOURCE.format('all')).click()
        click_close(page, '#sidebarOpen')
        page.locator('#sidebarOpen').click()
        open_dashboard(page)
        page.keyboard.press('Escape')
        wait_closed(page, '#sidebarOpen')

    page.set_viewport_size({'width': 1440, 'height': 900})
    open_dashboard(page)
    year = page.locator(YEAR)
    _, cross_year, replacement, empty = snapshots()
    page.evaluate('p => { window.dashboardNavigationMarker = {}; applyPayload(p); }', cross_year)
    page.wait_for_function('document.querySelector("#libraryDashboard select[data-year] option[value=\'2025\']")')
    assert page.locator(DIALOG + '[open]').is_visible()
    assert year.input_value() == '2026'
    js(page, 'totals({all:5,fav:3,both:1,like:1}); counts(2,1);')
    year.select_option('2025')
    js(page, 'counts(0,0,0,1);')
    year.select_option('2026')
    js(page, 'counts(2,1); unknown(1);')

    page.evaluate('p => applyPayload(p)', replacement)
    js(page, 'totals({all:2,fav:1,both:1,like:0}); counts(0,0,1);')
    assert page.evaluate('Boolean(window.dashboardNavigationMarker)')
    click_close(page)
    new_id = replacement['data']['fav'][0]['aweme_id']
    page.locator(f'#grid .card[data-id="{new_id}"] .shot').wait_for()
    old_id = cross_year['data']['fav'][0]['aweme_id']
    assert page.locator(f'#grid .card[data-id="{old_id}"]').count() == 0

    page.evaluate('p => applyPayload(p)', legacy_publish_snapshot())
    open_dashboard(page)
    js(page, 'totals({all:2,fav:1,both:1,like:0}); onlyYear2026(); counts(0,1); unknown(1);')
    page.locator(SOURCE.format('fav')).click()
    js(page, "selected('fav'); require(year().disabled && !year().value, 'placeholder exposed a year'); counts(); unknown(1);")
    page.locator(SOURCE.format('both')).click()
    js(page, "selected('both'); onlyYear2026(); counts(0,1); unknown(0);")
    page.locator(SOURCE.format('all')).click()
    click_close(page)
    print('PASS legacy missing create_time: unknown 1, only 2026 selectable, overlap in February', flush=True)

    page.evaluate('p => applyPayload(p)', empty)
    page.wait_for_selector('#grid .card[data-id]', state='detached')
    open_dashboard(page)
    js(page, 'totals({all:0,fav:0,both:0,like:0}); counts(); unknown(0); cleanPage();')
    assert year.is_disabled()
    click_close(page)
    check_backdrop_wheel(page)


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--screenshot', type=Path, help='save the synthetic 390×550 dashboard')
    screenshot = parser.parse_args().screenshot
    html = dashboard_html(ORIGIN)
    errors = []
    local_calls = []

    def route_request(route):
        request = route.request
        if request.url == PAGE and request.method == 'GET':
            return route.fulfill(content_type='text/html; charset=utf-8', body=html)
        if (request.url == ORIGIN + '/discover/likes' and request.method == 'POST'
                and request.headers.get('x-bridge-token') == 'synthetic-offline'
                and request.post_data_json == {'account': 'legacy', 'action': 'list'}):
            local_calls.append('list')
            return route.fulfill(json=LOCAL_LIKES)
        if request.method == 'GET' and request.url.startswith(ORIGIN + '/excluded?'):
            return route.fulfill(json={'ok': True, 'ids': []})
        if request.method == 'GET' and request.url.partition('?')[0] == ORIGIN + '/ping':
            return route.fulfill(json={'ok': True})
        return route.abort()

    with sync_playwright() as pw:
        browser = launch(pw, headless=True, args=['--no-first-run', '--mute-audio',
                         '--disable-background-networking', '--no-proxy-server',
                         '--host-resolver-rules=MAP * ~NOTFOUND'])
        try:
            context = browser.new_context(viewport={'width': 1440, 'height': 900}, service_workers='block',
                                          timezone_id='UTC', accept_downloads=False)
            context.route('**/*', route_request)
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(PAGE)
            exercise(page, screenshot)
            assert local_calls and not errors, (local_calls, errors)
        finally:
            browser.close()
    print('PASS dashboard snapshots, hot swap, keyboard/focus, sidebar and 1440/320/390 layouts')


if __name__ == '__main__':
    main()
