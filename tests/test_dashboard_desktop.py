"""Opt-in invisible WebView2 dashboard test. Run with -B -m tests.test_dashboard_desktop --desktop."""
import argparse
from contextlib import contextmanager
import ctypes as c
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import struct
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

from tests import test_discover_desktop as fixture
from tests.test_dashboard import (
    DOM_CHECKS, LOCAL_ID, LOCAL_LIKES, dashboard_html, legacy_publish_snapshot, snapshots,
)


NATIVE_STEPS = r'''
const sizes = [];
async function waitFor(test, reason) {
  for (let i = 0; i < 120; i++) {
    if (await test()) return;
    await pause(50);
  }
  throw Error(reason);
}
function click(el, label) {
  hit(el, label);
  el.click();
}
async function openDashboard() {
  await stable(() => [find('#librarySidebar'), find('#dashboardBtn')]);
  click(find('#dashboardBtn'), 'dashboard entry');
  require(dashboard()?.open && dashboard().contains(document.activeElement), 'dashboard entry/focus');
}
async function closed() {
  await waitFor(() => !dashboard().open && document.activeElement === find('#dashboardBtn'), 'close/focus restoration');
}
function key(value, code) {
  for (const type of ['keydown', 'keyup']) {
    document.activeElement.dispatchEvent(new KeyboardEvent(type, {key:value, code, bubbles:true, cancelable:true}));
  }
}
async function exercise(step) {
  if (step === 0) {
    await waitFor(async () => (await (await fetch(RESOLVER + '/dashboard-ready')).json()).ok,
      'parent did not verify native smoke');
    require(window.__bridgeReadOnlySmoke && !BRIDGE_ACCOUNT.managed &&
      location.protocol === 'file:' && SHELL_VER === inputs.initial.shell && RESOLVER === inputs.origin,
      'wrong isolated fixture');
    await waitFor(() => IDX.like[inputs.localId]?.localLike, 'missing synthetic local-like projection');
    require(find('#sidebarClose').getAttribute('aria-expanded') === 'false', 'expected collapsed rail');
    await openDashboard();
    totals({all:4,fav:2,both:1,like:1}); counts(2,1); unknown(1);
  } else if (step === 1) {
    for (const [name, jan, feb] of [['fav',1,0],['both',1,0],['like',0,1],['all',2,1]]) {
      click(source(name), name); counts(jan,feb);
    }
    const before = JSON.stringify(libraryState());
    for (const [k, code] of [['3','Digit3'],['/','Slash'],['ArrowDown','ArrowDown']]) {
      key(k, code);
      require(dashboard().open && JSON.stringify(libraryState()) === before, 'shortcut reached library: ' + k);
    }
    click(closeControl(), 'close'); await closed();
    key('3', 'Digit3');
    await waitFor(() => find(`body[data-tab=like] #grid .card[data-id="${inputs.localId}"]`),
      'outside-dialog shortcut/local-like card');
    key('1', 'Digit1');
    await waitFor(() => find('body[data-tab=fav] #grid .card[data-id]'), 'return to favorites');
    await openDashboard();
    // Page-created key events have no browser default action. Exercise the native
    // dialog close request used by Escape; trusted Escape is covered by headless Chromium.
    dashboard().requestClose(); await closed();
    await openDashboard(); counts(2,1);
  } else if (step === 2) {
    counts(2,1); unknown(1);
  } else if (step === 3) {
    applyPayload(inputs.crossYear);
    const select = year();
    require([...select.options].some(option => option.value === '2025'), 'hot year missing');
    select.value = '2025';
    select.dispatchEvent(new Event('change', {bubbles:true}));
    counts(0,0,0,1);
    select.value = '2026';
    select.dispatchEvent(new Event('change', {bubbles:true}));
    counts(2,1);
    applyPayload(inputs.replacement);
    totals({all:2,fav:1,both:1,like:0}); counts(0,0,1);
  } else if (step === 4) {
    click(closeControl(), 'close'); await closed();
    const id = inputs.replacement.data.fav[0].aweme_id;
    await waitFor(() => find(`#grid .card[data-id="${id}"] .shot`), 'native hot swap card');
    applyPayload(inputs.legacyPublish);
    await openDashboard();
    totals({all:2,fav:1,both:1,like:0}); onlyYear2026(); counts(0,1); unknown(1);
    click(source('fav'), 'only favorites');
    require(year().disabled && !year().value, 'placeholder exposed a year');
    counts(); unknown(1);
    click(source('both'), 'both'); onlyYear2026(); counts(0,1); unknown(0);
    click(source('all'), 'all');
    applyPayload(inputs.empty);
    totals({all:0,fav:0,both:0,like:0}); counts();
    click(closeControl(), 'close'); await closed();
    cleanPage();
    return;
  }
  const width = step < 2 ? 1200 : 920;
  await waitFor(() => Math.abs(innerWidth - width) < 40, `native width: ${innerWidth}, expected ~${width}`);
  await layout();
  cleanPage();
  sizes.push([innerWidth, innerHeight]);
  window.fixtureReady = step;
}
chrome.webview.addEventListener('message', async event => {
  const step = event.data?.fixtureStep;
  if (!Number.isInteger(step)) return;
  let result;
  try {
    await exercise(step);
    if (step === 4) result = {ok:true, sizes};
  } catch (error) {
    result = {ok:false, step, error:String(error)};
  }
  if (result) await fetch(RESOLVER + '/result', {method:'POST', body:JSON.stringify(result)});
});
'''


def native_html(origin):
    initial, cross_year, replacement, empty = snapshots()
    inputs = dict(origin=origin, localId=LOCAL_ID, initial=initial, crossYear=cross_year,
                  replacement=replacement, legacyPublish=legacy_publish_snapshot(), empty=empty)
    return dashboard_html(origin, '(() => {\nconst inputs = ' + json.dumps(inputs, ensure_ascii=True) + ';\n'
                          + DOM_CHECKS + NATIVE_STEPS + '\n})();')


class DashboardService(fixture.Service):
    def __init__(self, origin):
        super().__init__(origin)
        self.verified = False
        self.reads = 0

    def likes(self, data):
        fixture.check(data == {'account': 'legacy', 'action': 'list'}, 'unexpected local-like operation')
        self.reads += 1
        return LOCAL_LIKES


class DashboardPing(fixture.Ping):
    def do_GET(self):
        service = self.server.service
        if self.path == '/dashboard-ready':
            return self.reply(dict(ok=service.verified))
        path = urlsplit(self.path).path
        if path == '/ping':
            return self.reply(dict(ok=True, pid=os.getpid()))
        if path == '/excluded':
            return self.reply(dict(ok=True, ids=[]))
        service.errors.append(f'unexpected fixture GET {path}')
        self.reply({}, 404)

    def do_POST(self):
        if self.path in ('/discover/likes', '/result'):
            return super().do_POST()
        self.server.service.errors.append('unexpected fixture POST')
        self.reply({}, 404)


base_environment = fixture.environment


def offline_environment(home):
    settings = base_environment(home)[:].rstrip('\0').split('\0')
    key = 'WEBVIEW2_' + 'ADDITIONAL_BROWSER_ARGUMENTS='
    index = next(i for i, value in enumerate(settings) if value.startswith(key))
    settings[index] += ' --disable-component-update --host-resolver-rules="EXCLUDE 127.0.0.1, MAP * ~NOTFOUND"'
    return c.create_unicode_buffer('\0'.join(settings) + '\0')


@contextmanager
def private_home(runs):
    temp = tempfile.TemporaryDirectory(prefix='dashboard-host-', dir=runs)
    try:
        yield Path(temp.name)
    finally:
        # The host has exited, but its WebView2 descendants can still have pending file closes.
        deadline = time.monotonic() + 5
        while True:
            try:
                temp.cleanup()
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.1)


def verify_endpoint(port):
    fixture.check(1024 <= port <= 65535 and port not in (9021, 9022), 'unsafe fixture port')
    connection = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        connection.request('GET', '/ping')
        response = connection.getresponse()
        fixture.check(response.status == 200 and json.load(response) == {'ok': True, 'pid': os.getpid()},
                      'wrong loopback service')
    finally:
        connection.close()


def wait_for_result(home, page, service, alive):
    smoke_path = home / 'desktop/smoke-result.json'
    deadline = time.monotonic() + 65
    while time.monotonic() < deadline:
        fixture.check(alive() and not service.errors, service.errors or 'isolated host exited')
        if not service.verified:
            try:
                smoke = json.loads(smoke_path.read_text(encoding='utf-8-sig'))
            except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                time.sleep(.08)
                continue
            fixture.check(smoke['ok'] and smoke['pid'] == os.getpid() and not smoke['resolverOwned']
                          and smoke['url'] == page.as_uri() and smoke['cards'] > 0
                          and smoke['nativePing']['pid'] == smoke['ping']['pid'] == os.getpid(),
                          f"native smoke failed: {smoke.get('errors') or smoke.get('ready')}")
            service.verified = True
        if service.result is not None:
            fixture.check(service.result.get('ok') and service.reads and not service.media, service.result)
            return service.result['sizes']
        time.sleep(.08)
    raise TimeoutError('isolated dashboard did not finish its WebView2 capture sequence')


def capture(home, step, viewport):
    image = (home / 'desktop' / f'capture-{step}.png').read_bytes()
    fixture.check(image.startswith(b'\x89PNG\r\n\x1a\n') and image[12:16] == b'IHDR'
                  and image.endswith(b'IEND\xaeB`\x82') and len(image) > 4096, 'missing/empty WebView2 capture')
    width, height = struct.unpack('>II', image[16:24])
    fixture.check(width > 0 and height > 0 and abs(width / height - viewport[0] / viewport[1]) < .05,
                  f'capture {step} disagrees with viewport {viewport}')
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', required=True, action='store_true')
    parser.parse_args()
    fixture.check(os.name == 'nt' and c.sizeof(c.c_void_p) == 8, '64-bit Windows required')
    runs = fixture.ROOT / '_runs'
    fixture.check(runs.resolve() == runs and runs.drive.endswith(':'), 'redirected runs directory')
    runs.mkdir(exist_ok=True)
    with (private_home(runs) as private,
          patch.object(fixture, 'Ping', DashboardPing), patch.object(fixture, 'Service', DashboardService),
          patch.object(fixture, 'environment', offline_environment), fixture.heartbeat() as service):
        home = private.resolve() / 'copy'
        home.mkdir()
        port = urlsplit(service.origin).port
        verify_endpoint(port)
        html = native_html(service.origin)
        with patch.object(fixture, 'synthetic_html', return_value=html):
            page = fixture.prepare(home, service.origin)
        fixture.check(page.resolve(strict=True) == page and page.parent.parent == home and
                      page.read_text(encoding='utf-8') == html, 'unexpected fixture page')
        fixture.check((home / 'Reva.exe').read_bytes() == (fixture.ROOT / 'Reva.exe').read_bytes(),
                      'unexpected release executable')
        with fixture.hidden_host(home, port) as alive:
            sizes = wait_for_result(home, page, service, alive)
            fixture.check(len(sizes) == 4 and sizes[0][0] > sizes[2][0], 'expected wide and narrow native layouts')
            images = (capture(home, 0, sizes[0]), capture(home, 2, sizes[2]))
    output = Path(tempfile.mkdtemp(prefix='dashboard-desktop-', dir=runs))
    for label, image in zip(('wide', 'narrow'), images):
        (output / f'{label}.png').write_bytes(image)
    print(f'PASS isolated Reva dashboard at {sizes[0]} / {sizes[2]}. Synthetic screenshots: {output}')


if __name__ == '__main__':
    main()
