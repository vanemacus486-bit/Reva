"""Opt-in only: venv/Scripts/python.exe -B -m tests.test_discover_desktop --desktop"""
import argparse
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager, ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

from tests.test_timeline import timeline_html

ROOT = Path(__file__).resolve().parents[1]
CLIP = Path(__file__).with_name('fixtures') / 'playback_keyboard.webm'
QR = ('data:image/png;base64,'
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class Startup(c.Structure):
    _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('lpDesktop', w.LPWSTR),
                ('title', w.LPWSTR), ('geometry_and_flags', w.DWORD * 8),
                ('show', w.WORD), ('size', w.WORD), ('data', c.c_void_p),
                ('stdio', w.HANDLE * 3)]


class Process(c.Structure):
    _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]


class JobLimits(c.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION for the x64 desktop build.
    _fields_ = [('time_limits', c.c_longlong * 2), ('flags', w.DWORD),
                ('remaining_limits', c.c_byte * 124)]


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn


def required(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value


def environment(home):
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'ProgramFiles', 'ProgramFiles(x86)',
                                     'ProgramData', 'SystemDrive') if k in os.environ}
    env['PATH'] = str(Path(env['SystemRoot']) / 'System32')
    env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = (
        '--mute-audio --autoplay-policy=no-user-gesture-required --disable-background-networking --no-proxy-server '
        '--disable-renderer-backgrounding --disable-background-timer-throttling '
        '--disable-backgrounding-occluded-windows')
    for key in ('TEMP', 'TMP', 'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA'):
        path = home / ('temp' if key == 'TMP' else key.lower())
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    return c.create_unicode_buffer(''.join(f'{k}={v}\0' for k, v in sorted(env.items(), key=lambda p: p[0].upper())) + '\0')


@contextmanager
def hidden_host(home, port):
    # Never switch the caller's desktop. Assign the suspended process to a private
    # kill-on-close job before any of its code (including WebView2) can run.
    check(os.name == 'nt' and c.sizeof(c.c_void_p) == 8, '64-bit Windows required')
    user = c.WinDLL('user32', use_last_error=True)
    kernel = c.WinDLL('kernel32', use_last_error=True)
    handle, ptr, string, dword = w.HANDLE, c.c_void_p, w.LPCWSTR, w.DWORD
    desktop = api(user, 'CreateDesktopW', handle, string, ptr, ptr, dword, dword, ptr)
    close_desktop = api(user, 'CloseDesktop', w.BOOL, handle)
    input_desktop = api(user, 'OpenInputDesktop', handle, dword, w.BOOL, dword)
    info = api(user, 'GetUserObjectInformationW', w.BOOL, handle, c.c_int, ptr, dword, ptr)
    create_job = api(kernel, 'CreateJobObjectW', handle, ptr, string)
    limits = api(kernel, 'SetInformationJobObject', w.BOOL, handle, c.c_int, ptr, dword)
    assign = api(kernel, 'AssignProcessToJobObject', w.BOOL, handle, handle)
    close = api(kernel, 'CloseHandle', w.BOOL, handle)
    create = api(kernel, 'CreateProcessW', w.BOOL, string, w.LPWSTR, ptr, ptr, w.BOOL,
                 dword, ptr, string, ptr, ptr)
    resume = api(kernel, 'ResumeThread', dword, handle)
    terminate = api(kernel, 'TerminateProcess', w.BOOL, handle, dword)
    wait = api(kernel, 'WaitForSingleObject', dword, handle, dword)

    def name_of(obj):
        text = c.create_unicode_buffer(256)
        required(info(obj, 2, text, c.sizeof(text), None))  # UOI_NAME
        return text.value

    name = 'RevaTest_' + secrets.token_hex(16)
    with ExitStack() as stack:
        desk = required(desktop(name, None, None, 0, 0x01FF, None))
        stack.callback(close_desktop, desk)
        current = required(input_desktop(0, False, 1))
        try:
            check(name_of(desk) == name and name_of(current).lower() != name.lower(), 'unsafe desktop')
            receiving_input = w.BOOL(True)
            required(info(desk, 6, c.byref(receiving_input), c.sizeof(receiving_input), None))  # UOI_IO
            check(not receiving_input.value, 'refusing to launch on the input desktop')
        finally:
            close_desktop(current)
        job = required(create_job(None, None))
        stack.callback(close, job)
        config = JobLimits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        required(limits(job, 9, c.byref(config), c.sizeof(config)))
        startup = Startup(cb=c.sizeof(Startup), lpDesktop=name)
        proc = Process()
        executable = home / 'Reva.exe'
        check(home == home.resolve() and home.parent.parent == ROOT / '_runs' and executable.resolve() == executable
              and (home / '.bridge-isolated-test').is_file() and not (home / 'venv').exists()
              and 1024 <= port <= 65535 and port not in (9021, 9022), 'unsafe launch path or port')
        exe = str(executable)
        args = [exe, '--smoke-test', '--smoke-hold', f'--fixture-port={port}']
        command = c.create_unicode_buffer(subprocess.list2cmdline(args))
        required(create(exe, command, None, None, False, 0x08000404, environment(home),
                        str(home), c.byref(startup), c.byref(proc)))
        stack.callback(close, proc.process)
        stack.callback(close, proc.thread)
        try:
            required(assign(job, proc.process))
        except BaseException:
            terminate(proc.process, 1)
            raise

        stop = api(kernel, 'TerminateJobObject', w.BOOL, handle, dword)
        try:
            check(resume(proc.thread) == 1, 'could not release suspended copy')
            yield lambda: wait(proc.process, 0) == 258
        finally:
            required(stop(job, 0))
            check(wait(proc.process, 5000) == 0, 'copy did not terminate')


class Ping(BaseHTTPRequestHandler):
    server_version = 'BridgePlay/1.0'

    def log_message(self, *args):
        pass

    def reply(self, data, status=200, headers=None):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        for key, value in Service.headers.items():
            self.send_header(key, value)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header('Content-Type', 'video/webm' if isinstance(data, bytes) else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.reply(b'', 204)

    def do_GET(self):
        service = self.server.service
        url = urlsplit(self.path)
        if url.path == '/ping':
            return self.reply(dict(ok=True, pid=os.getpid()))
        if service.origin + self.path in service.urls.values():
            service.media.add(service.origin + self.path)
            body = service.clip
            headers = {'Accept-Ranges': 'bytes'}
            if 'Range' in self.headers:
                first, last = self.headers['Range'].removeprefix('bytes=').split('-', 1)
                start, end = int(first), min(int(last or len(body)), len(body) - 1)
                headers['Content-Range'] = f'bytes {start}-{end}/{len(body)}'
                return self.reply(body[start:end + 1], 206, headers)
            return self.reply(body, 200, headers)
        if url.path == '/resolve':
            query = parse_qs(url.query)
            aid = query.get('aweme_id', [''])[0]
            if (query.get('source') != ['discover'] or aid not in service.urls or
                    self.headers.get('X-Bridge-Token') != 'synthetic-offline'):
                service.errors.append('invalid resolve')
                return self.reply({}, 400)
            return self.reply(dict(ok=True, kind='video', url=service.urls[aid], cache_expires_at=4102444800))
        self.reply(dict(ok=True, ids=[]))

    def do_POST(self):
        service = self.server.service
        if self.path not in ('/discover', '/discover/likes', '/result'):
            return self.reply(dict(ok=True))
        try:
            data = json.loads(self.rfile.read(min(4096, int(self.headers['Content-Length']))))
            if self.path == '/result':
                service.result = data
                return self.reply(dict(ok=True))
            check(self.headers.get('X-Bridge-Token') == 'synthetic-offline' and
                  self.headers.get_content_type() == 'application/json', 'invalid capability or content type')
            if self.path == '/discover/likes':
                return self.reply(service.likes(data))
            self.reply(service.discover(data))
        except (AssertionError, KeyError, TypeError, ValueError) as ex:
            service.errors.append(str(ex))
            self.reply({}, 400)


@contextmanager
def heartbeat():
    with ThreadingHTTPServer(('127.0.0.1', 0), Ping, bind_and_activate=False) as server:
        server.allow_reuse_address = False
        server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.server_bind()
        server.server_activate()
        server.service = Service(f'http://127.0.0.1:{server.server_port}')
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.service
        finally:
            server.shutdown()
            thread.join()


def prepare(home, origin, package=ROOT):
    check(home == home.resolve() and home.parent.parent == ROOT / '_runs' and not any(home.iterdir()),
          'expected an empty private directory inside _runs')
    for rel in ('Reva.exe', 'Reva.exe.config', 'desktop/runtime/WebView2Loader.dll',
                'desktop/runtime/Microsoft.Web.WebView2.Core.dll',
                'desktop/runtime/Microsoft.Web.WebView2.WinForms.dll'):
        src = package / rel
        check(src.resolve(strict=True) == src, 'unexpected redirected package file')
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, home / rel)
    binary = (home / 'Reva.exe').read_bytes()
    check('--fixture-port='.encode('utf-16le') in binary and 'bridgeDiscover'.encode('utf-16le') not in binary,
          'rebuild the release host first, refusing to launch an old copy')
    (home / '.bridge-isolated-test').touch()
    page = home / 'douyin_data/Bridge.html'
    page.parent.mkdir()
    page.write_text(synthetic_html(origin), encoding='utf-8')
    return page


def synthetic_html(origin):
    html = timeline_html()
    account = dict(id='legacy', managed=False, port=urlsplit(origin).port)
    html = html.replace('<script src="bridge-account.js"></script>',
                        f'<script>window.BRIDGE_ACCOUNT={json.dumps(account)}</script>')
    check('bridgeDiscover' not in html and 'synthetic-offline' in html and '<script src=' not in html,
          'expected current inline assets and synthetic credentials')
    policy = (f"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
              f"connect-src {origin}; media-src {origin} blob:; img-src 'self' data: blob:; font-src data:; "
              "frame-src 'none'; form-action 'none'; base-uri 'none'")
    guard = '''<script>
      window.fixtureErrors = [];
      addEventListener('securitypolicyviolation', e => fixtureErrors.push(e.violatedDirective));
      window.open = () => { fixtureErrors.push('popup'); return null; };
      new MutationObserver(records => {
        for (const r of records) for (const el of r.addedNodes)
          if (el.matches?.('iframe,webview,object,embed') || el.querySelector?.('iframe,webview,object,embed'))
            fixtureErrors.push('embedded page');
      }).observe(document, {subtree:true, childList:true});
    </script>'''
    check(html.count('<head>') == 1, 'missing head')
    html = html.replace('</body>', '<script>' + PROBE + '</script></body>')
    return html.replace('<head>', f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">{guard}')


class Service:
    headers = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Bridge-Token, Content-Type',
               'Access-Control-Allow-Methods': 'GET, POST, OPTIONS', 'Cache-Control': 'no-store'}

    def __init__(self, origin):
        self.origin = origin
        self.clip = CLIP.read_bytes()
        self.result = None
        self.calls = []
        self.ids = set()
        self.login = None
        self.confirm = False
        self.authenticated = False
        self.like_writes = 0
        self.errors = []
        self.media = set()
        self.items = [dict(aweme_id=str(7100000000000000000 + n), author=f'推荐作者{n}',
                           author_uid='123', desc=f'合成推荐{n}', duration_ms=10000,
                           create_time=1700000000 + n) for n in range(12)]
        self.urls = {item['aweme_id']: origin + '/' + item['aweme_id'] + '.webm' for item in self.items}

    def likes(self, data):
        check(data['account'] == 'legacy', 'wrong like account')
        item = self.items[6]
        if data['action'] == 'like':
            check(self.authenticated and data['aweme_id'] == item['aweme_id'], 'wrong like target')
            self.like_writes += 1
            check(self.like_writes == 1, 'duplicate write')
            check(data['item']['aweme_id'] == item['aweme_id'], 'missing local metadata')
        else:
            check(data['action'] == 'list', 'unexpected like operation')
        return dict(state='ok', mix=True, items=[dict(item, updated=1798000000)] if self.like_writes else [])

    def discover(self, data):
        check(set(data) == {'account', 'action', 'request'} and data['account'] == 'legacy', 'bad payload')
        action, key = data['action'], data['request']
        check(re.fullmatch('[0-9a-f]{32}', key), 'bad request id')
        self.calls.append(action)
        if action in ('feed', 'login'):
            check(key not in self.ids, 'request id reused')
            self.ids.add(key)
            if action == 'feed':
                return dict(state='items', authenticated=self.authenticated,
                            items=self.items[6:] if self.authenticated else self.items[:6])
            self.login = key
        else:
            check(action in ('poll', 'cancel') and key == self.login, 'unexpected login transaction')
            if action == 'cancel':
                self.login = None
                return dict(state='cancelled')
            if self.confirm:
                self.authenticated = True
                self.login = None
                return dict(state='authenticated', authenticated=True)
        return dict(state='qr', qr=QR)

PROBE = r'''
(() => {
  const $ = s => document.querySelector(s);
  const video = () => $('#play.on .player-media video.vp');
  const visible = s => $(s)?.getClientRects().length && getComputedStyle($(s)).visibility !== 'hidden';
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const require = (ok, reason) => { if (!ok) throw Error(reason); };
  async function wait(test, reason) {
    for (let i = 0; i < 160; i++) { if (test()) return; await pause(50); }
    throw Error(reason);
  }
  function click(s) {
    require(visible(s) && !$(s).disabled, 'missing control ' + s);
    $(s).click();
  }
  function structure() {
    require(!('bridgeDiscover' in window) && window === top && !frames.length &&
      !$('iframe,webview,object,embed,#discoverView,#play.on a[href^="http"]'), 'unexpected browser or link');
    require(!fixtureErrors.length && !window.__bridgeErrors.length, JSON.stringify([fixtureErrors, window.__bridgeErrors]));
  }
  const samples = [];
  async function playing(n) {
    const id = String(7100000000000000000n + BigInt(n));
    await wait(() => playId === id && video()?.videoWidth && !video().paused &&
      video().currentSrc === RESOLVER + '/' + id + '.webm', 'video ' + n);
    const v = video(), start = v.currentTime;
    await wait(() => video() === v && !v.paused && v.currentTime > start + .12, 'video clock');
    samples.push([n, start, v.currentTime]);
    structure();
  }
  async function controls() {
    if (!$('#play').classList.contains('show-controls')) togglePlayerControls();
    require(!$('#discoverTools,#discoverControls') && !visible('#discoverLogin'), 'extra corner controls');
    require(visible('#playerHud .player-rail > #discoverLike'), 'heart outside control group');
    await wait(() => ['#playerHud','#plnext','#plprev','#cplay','#ctrack','#plspeed','#plmore','#discoverRefresh'].every(visible), 'player controls');
  }
  async function scan() {
    await controls(); click('#plmore'); click('#discoverLogin');
    await wait(() => visible('#discoverScan[open] img') && $('#discoverScan img').naturalWidth, 'QR');
    require(video().paused && $('#discoverScan img').src.startsWith('data:image/png;base64,'), 'scan state');
  }
  async function step(n) {
    if (n === 0) {
      structure(); click('#discoverFeed'); require(visible('#play.on'), 'player did not open');
      await playing(0);
      require(document.fullscreenElement === $('#play'), 'expected full-screen player');
      require(!visible('#discoverLike') && !visible('#playerHud') && !visible('#discoverLogin'), 'unexpected overlay');
      await controls(); togglePlayerControls();
      await wait(() => !visible('#playerHud') && !visible('#discoverLike'), 'stray heart');
      await controls(); click('#cplay');
      await wait(() => video().paused, 'pause'); click('#cplay'); await playing(0);
      click('#plnext'); await playing(1); click('#plprev'); await playing(0); await controls();
    } else if (n === 1) {
      await scan();
    } else if (n === 2) {
      click('#discoverCancel'); await playing(0); await scan();
    } else if (n === 3) {
      await playing(6); require(!$('#discoverScan').open, 'login not completed'); await controls();
      const aid = playId;
      click('#discoverLike');
      await wait(() => IDX.localLikes[aid] && $('#discoverLike').getAttribute('aria-pressed') === 'true', 'local like');
      click('#plnext'); await playing(7); video().pause();
      await wait(() => IDX.like[aid], 'confirmed while watching next video');
      require($('#discoverLike').getAttribute('aria-pressed') === 'false' && !IDX.like[playId], 'wrong heart');
      await controls(); click('#plprev'); await playing(6); video().pause();
      await wait(() => $('#discoverLike').getAttribute('aria-pressed') === 'true' && playId === aid, 'confirmed like');
      require(DATA.like.filter(r => r.aweme_id === aid).length === 1, 'duplicate like');
      await controls();
    } else {
      click('#plmore'); require(!visible('#plopen'), 'external link'); click('#plclose');
      await wait(() => !document.fullscreenElement && !visible('#play') && playId === null, 'exit');
      structure(); return {ok:true, samples};
    }
    const width = n < 2 ? 1200 : 920;
    await wait(() => Math.abs(innerWidth - width) < 40, 'window width ' + innerWidth);
    await pause(220); structure();
    const rect = $(n === 1 || n === 2 ? '#discoverScan' : '#plctl').getBoundingClientRect();
    require(rect.width && rect.height && rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight, 'clipped controls');
    window.fixtureReady = n;
  }
  chrome.webview.addEventListener('message', async e => {
    const n = e.data?.fixtureStep;
    if (!Number.isInteger(n)) return;
    let result;
    try { result = await step(n); } catch (err) { result = {ok:false, n, error:String(err)}; }
    if (result) await fetch(RESOLVER + '/result', {method:'POST', body:JSON.stringify(result)});
  });
})();
'''


def exercise(home, document, service, alive, output):
    smoke = home / 'desktop/smoke-result.json'
    labels = ['normal-player', 'normal-scan', 'narrow-scan', 'narrow-player']
    done = 0
    initialized = False
    deadline = time.monotonic() + 65
    while time.monotonic() < deadline:
        check(alive() and not service.errors, service.errors or 'isolated host exited')
        if service.result is not None:
            check(service.result.get('ok'), service.result)
            if done == len(labels):
                break
        if smoke.exists() and not initialized:
            try:
                result = json.loads(smoke.read_text(encoding='utf-8-sig'))
            except json.JSONDecodeError:
                continue
            check(result['ok'] and result['pid'] == os.getpid() and not result['resolverOwned'] and
                  result['url'] == document.as_uri(), 'wrong smoke page or service')
            initialized = True
        path = home / 'desktop' / f'capture-{done}.png'
        if done < len(labels) and path.exists():
            try:
                data = path.read_bytes()
            except PermissionError:
                continue
            if data.endswith(b'IEND\xaeB`\x82'):
                check(data.startswith(b'\x89PNG') and len(data) > 4096, 'empty capture')
                (output / (labels[done] + '.png')).write_bytes(data)
                done += 1
                if done == 3:
                    service.confirm = True
        time.sleep(.08)
    else:
        raise TimeoutError(f'isolated smoke timed out after {done} captures: {service.calls}')
    check('cancel' in service.calls and service.authenticated and ['poll', 'feed'] in [service.calls[i:i + 2] for i in range(len(service.calls))],
          service.calls)
    check(all(service.urls[service.items[i]['aweme_id']] in service.media for i in (0, 1, 6)), 'missing video')
    check(service.like_writes == 1, 'missing single like action')
    print('Playback samples', service.result['samples'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', required=True, action='store_true')
    parser.parse_args()
    check(os.name == 'nt' and c.sizeof(c.c_void_p) == 8, '64-bit Windows required')
    runs = ROOT / '_runs'
    runs.mkdir(exist_ok=True)
    check(runs.resolve() == runs and runs.drive.endswith(':'), 'redirected runs directory')
    output = Path(tempfile.mkdtemp(prefix='discover-desktop-', dir=runs))
    print('Synthetic WebView2 screenshots', output, flush=True)
    with tempfile.TemporaryDirectory(prefix='host-', dir=output) as directory, heartbeat() as service:
        home = Path(directory)
        document = prepare(home, service.origin)
        with hidden_host(home, urlsplit(service.origin).port) as alive:
            exercise(home, document, service, alive, output)
    print('PASS isolated Reva desktop discovery')


if __name__ == '__main__':
    main()
