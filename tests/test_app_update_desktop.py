"""Opt-in native release update test.

Run with python -B -m tests.test_app_update_desktop --desktop.
Both boot outcomes use WebView2 on an invisible desktop with a private
profile, a dead loopback proxy, and a synthetic page.
"""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
from socketserver import TCPServer
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import venv

ROOT = Path(__file__).resolve().parents[1]
SDK = ('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll')


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def api(dll, name, result, *args):
    function = getattr(dll, name)
    function.argtypes, function.restype = args, result
    return function


def win(result):
    if not result:
        raise c.WinError(c.get_last_error())
    return result


class Startup(c.Structure):
    _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('lpDesktop', w.LPWSTR),
                ('title', w.LPWSTR), ('geometry_and_flags', w.DWORD * 8),
                ('show', w.WORD), ('size', w.WORD), ('data', c.c_void_p),
                ('stdio', w.HANDLE * 3)]


class Process(c.Structure):
    _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]


class JobLimits(c.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64.
    _fields_ = [('time_limits', c.c_longlong * 2), ('flags', w.DWORD),
                ('remaining_limits', c.c_byte * 124)]


class JobAccounting(c.Structure):
    _fields_ = [('times', c.c_longlong * 4), ('faults', w.DWORD),
                ('total', w.DWORD), ('active', w.DWORD), ('terminated', w.DWORD)]


def private_environment(home):
    env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE') if key in os.environ}
    env['PATH'] = str(Path(env['SYSTEMROOT']) / 'System32')
    for key in ('TEMP', 'TMP', 'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA'):
        path = home / 'environment' / key.lower()
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env['WEBVIEW2_USER_DATA_FOLDER'] = str(home / 'desktop' / 'profile')
    env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = (
        '--disable-background-networking --disable-component-update --disable-sync '
        '--disable-extensions --disable-crash-reporter --mute-audio '
        '--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE 127.0.0.1" '
        '--proxy-bypass-list=<-loopback>')
    return env


@contextmanager
def hidden_host(home, env):
    # Keep the invisible desktop and kill-on-close job alive across both hosts.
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
    query = api(kernel, 'QueryInformationJobObject', w.BOOL, handle, c.c_int, ptr, dword, ptr)
    close = api(kernel, 'CloseHandle', w.BOOL, handle)
    create = api(kernel, 'CreateProcessW', w.BOOL, string, w.LPWSTR, ptr, ptr, w.BOOL,
                 dword, ptr, string, ptr, ptr)
    resume = api(kernel, 'ResumeThread', dword, handle)
    terminate = api(kernel, 'TerminateProcess', w.BOOL, handle, dword)
    stop = api(kernel, 'TerminateJobObject', w.BOOL, handle, dword)
    wait = api(kernel, 'WaitForSingleObject', dword, handle, dword)
    exit_code = api(kernel, 'GetExitCodeProcess', w.BOOL, handle, ptr)

    def name_of(obj):
        value = c.create_unicode_buffer(256)
        win(info(obj, 2, value, c.sizeof(value), None))  # UOI_NAME
        return value.value

    name = 'RevaUpdate_' + home.name
    with ExitStack() as stack:
        # Reserve an exclusive loopback port without listening. WebView2 has no
        # direct proxy fallback, and the host's native pings use their own port.
        proxy = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        proxy.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        proxy.bind(('127.0.0.1', 0))
        proxy_port = proxy.getsockname()[1]
        require(proxy_port not in (9021, 9022, 29121, 29122), 'reserved production/test proxy port')
        desk = win(desktop(name, None, None, 0, 0x01FF, None))
        stack.callback(close_desktop, desk)
        current = win(input_desktop(0, False, 1))
        try:
            receiving_input = w.BOOL(True)
            win(info(desk, 6, c.byref(receiving_input), c.sizeof(receiving_input), None))  # UOI_IO
            require(name_of(desk) == name and name_of(current).casefold() != name.casefold()
                    and not receiving_input.value, 'refusing to launch outside the invisible desktop')
        finally:
            close_desktop(current)
        job = win(create_job(None, None))
        stack.callback(close, job)
        config = JobLimits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, no breakaway.
        win(limits(job, 9, c.byref(config), c.sizeof(config)))
        startup = Startup(cb=c.sizeof(Startup), lpDesktop=name)
        proc = Process()
        executable = home / 'Reva.exe'
        require(executable.resolve(strict=True) == executable and home.parent in (ROOT, ROOT / '_runs'),
                'unsafe launch path')
        env = dict(env, REVA_FIXTURE_DESKTOP=name)
        env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] += f' --proxy-server=http://127.0.0.1:{proxy_port}'
        block = c.create_unicode_buffer(''.join(f'{k}={env[k]}\0' for k in sorted(env)) + '\0')
        command = c.create_unicode_buffer(subprocess.list2cmdline([str(executable)]))
        win(create(str(executable), command, None, None, False, 0x08000404, block,
                   str(home), c.byref(startup), c.byref(proc)))
        stack.callback(close, proc.process)
        stack.callback(close, proc.thread)
        try:
            win(assign(job, proc.process))
        except BaseException:
            win(terminate(proc.process, 1))
            wait(proc.process, 5000)
            raise

        def wait_for_exit(timeout):
            code = w.DWORD()
            require(wait(proc.process, timeout) == 0, 'initial host did not exit after handoff')
            win(exit_code(proc.process, c.byref(code)))
            return code.value

        try:
            require(resume(proc.thread) == 1, 'could not resume the isolated host')
            yield wait_for_exit
        finally:
            win(stop(job, 1))
            deadline = time.monotonic() + 5
            while True:
                accounting = JobAccounting()
                win(query(job, 1, c.byref(accounting), c.sizeof(accounting), None))
                if not accounting.active:
                    break
                require(time.monotonic() < deadline, 'isolated job did not drain')
                time.sleep(.05)


# Only the synthetic fixture and allowlisted runtime files are staged.
def copy_file(relative, destination):
    path = ROOT / relative
    require(path.resolve(strict=True) == path and path.is_file(), f'unsafe source: {relative}')
    shutil.copyfile(path, destination)


def build_host(home, env, port, health):
    source = (ROOT / 'desktop' / 'RevaApp.cs').read_text(encoding='utf-8-sig')
    require('private static int DelegateUpdateLaunch()' in source, 'native release handoff is missing')
    # Rewrite only the approved port literals, including display text. Fail
    # closed if the host grows another HTTP destination or starts using a proxy.
    require(set(re.findall(r'https?://[^\s"\']+', source)) <= {'http://127.0.0.1:'}
            and 'new HttpClientHandler { UseProxy = false }' in source,
            'review changed native network paths before running the fixture')
    require(all(f'"{value}"' in source for value in (9021, 9022)), 'review changed port definitions')
    source = re.sub(r'\b(?:9021|9022|29121|29122)\b', str(port), source)
    runtime = home / 'desktop' / 'runtime'
    runtime.mkdir(parents=True)
    for name in SDK:
        copy_file(f'desktop/runtime/{name}', runtime / name)
    for name in ('app.manifest', 'app.config'):
        copy_file(f'desktop/{name}', home / ('Reva.exe.config' if name == 'app.config' else name))
    (home / 'RevaApp.cs').write_text(source, encoding='utf-8-sig')
    framework = Path(env['SYSTEMROOT']) / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319'
    refs = ('System.dll', 'System.Core.dll', 'System.Drawing.dll', 'System.Windows.Forms.dll',
            'System.Net.Http.dll', 'System.Web.Extensions.dll', *(str(runtime / name) for name in SDK[:2]))
    result = subprocess.run([str(framework / 'csc.exe'), '/nologo', '/target:winexe', '/platform:x64',
                             '/optimize+', '/out:Reva.exe', '/win32manifest:app.manifest',
                             *(f'/reference:{ref}' for ref in refs), 'RevaApp.cs'],
                            cwd=home, env=env, capture_output=True, text=True, errors='replace',
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    require(result.returncode == 0, result.stdout + result.stderr)
    return True


UPDATER = r'''
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time

root = Path(__file__).resolve().parent
state = root / '.reva-update'
api = c.WinDLL('kernel32', use_last_error=True)
user = c.WinDLL('user32', use_last_error=True)
api.GetCurrentThreadId.restype = w.DWORD
user.GetThreadDesktop.argtypes = (w.DWORD,)
user.GetThreadDesktop.restype = w.HANDLE
user.GetUserObjectInformationW.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p)
user.GetUserObjectInformationW.restype = w.BOOL
create = api.CreateFileW
create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
create.restype = w.HANDLE
api.CloseHandle.argtypes = (w.HANDLE,)
api.CloseHandle.restype = w.BOOL


def publish(name, data):
    temporary = state / (name + '.tmp')
    temporary.write_text(json.dumps(data), encoding='utf-8')
    temporary.replace(state / name)


def main():
    action, = sys.argv[1:]
    desktop = c.create_unicode_buffer(256)
    if not user.GetUserObjectInformationW(user.GetThreadDesktop(api.GetCurrentThreadId()),
                                          2, desktop, c.sizeof(desktop), None):
        raise c.WinError(c.get_last_error())
    if desktop.value != os.environ['REVA_FIXTURE_DESKTOP']:
        raise RuntimeError('updater did not inherit the fixture desktop')
    call = {'argv': sys.orig_argv, 'cwd': str(Path.cwd()), 'exe': sys.executable,
            'isolated': sys.flags.isolated, 'no_bytecode': sys.dont_write_bytecode,
            'desktop': desktop.value, 'child': os.environ.get('REVA_UPDATE_CHILD')}
    if action == 'check':
        publish('check-call.json', dict(call, healthy=(state / 'healthy').is_file()))
        return
    if action != 'launch' or (state / 'launch-call.json').exists():
        raise RuntimeError('unexpected or duplicate delegation')
    publish('launch-call.json', call)
    deadline = time.monotonic() + 15
    while not (state / 'initial-exited').exists():
        if time.monotonic() >= deadline:
            raise TimeoutError('initial host did not exit')
        time.sleep(.025)
    lock = create(str(root / '.reva-launch.lock'), 0xC0000000, 0, None, 3, 0x80, None)
    if lock == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    if not api.CloseHandle(lock):
        raise c.WinError(c.get_last_error())
    (state / 'ready.json').unlink()
    (state / 'booting').touch(exist_ok=False)
    env = dict(os.environ, REVA_UPDATE_CHILD='1')
    with subprocess.Popen([str(root / 'Reva.exe')], cwd=root, env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW) as child:
        publish('restart.json', {'pid': child.pid, 'child': env['REVA_UPDATE_CHILD'],
                                 'lock_released': True, 'booting': True})
        while child.poll() is None:
            if (state / 'healthy').is_file():
                publish('healthy-seen.json', {'pid': child.pid})
                break
            time.sleep(.025)
        publish('restart-exit.json', {'code': child.wait()})


try:
    main()
except Exception as error:
    publish('fixture-error.json', {'error': repr(error)})
    raise SystemExit(1)
'''


@contextmanager
def local_service(home, health):
    class Ping(BaseHTTPRequestHandler):
        server_version = 'BridgePlay/1.0'

        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            if self.path != '/ping':
                self.send_error(404)
                return
            body = json.dumps({'ok': True, 'pid': os.getpid(), 'home': str(home)}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    requests = []
    with ThreadingHTTPServer(('127.0.0.1', 0), Ping, bind_and_activate=False) as server:
        server.allow_reuse_address = False
        server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # HTTPServer.server_bind calls getfqdn. Bind the numeric loopback
        # address directly so creating the fixture cannot trigger DNS.
        TCPServer.server_bind(server)
        server.server_name, server.server_port = server.server_address
        require(server.server_port not in (9021, 9022, 29121, 29122), 'reserved production/test port')
        server.server_activate()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join()


def stage_fixture(home, health):
    venv.EnvBuilder(with_pip=False).create(home / 'venv')
    package = home / 'reva'
    package.mkdir()
    (package / '__init__.py').touch()
    (package / 'accounts.py').write_text(
        'import sys\nraise SystemExit(sys.argv[1:] != ["prepare"])\n', encoding='utf-8')
    page = home / 'douyin_data' / 'Bridge.html'
    page.parent.mkdir()
    # A loadable library without search initialization must fail the boot probe.
    search_script = '''<script>
const librarySearchMenu = document.getElementById('search');
const grid = document.getElementById('grid');
librarySearchMenu.oninput = () => {
    const item = 'Synthetic update fixture';
    grid.textContent = item.toLowerCase().includes(librarySearchMenu.value.toLowerCase()) ? item : '';
};
librarySearchMenu.oninput();
</script>''' if health else ''
    page.write_text(f'''<!doctype html>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<title>Reva</title>
<body data-tab="library">
<input id="search" type="search"><div id="grid"></div>
{search_script}
</body>''', encoding='utf-8')
    require(not any((home / name).exists() for name in ('.git', '.bridge-isolated-test', '.reva-tester')),
            'release activation would be disabled')
    (home / 'reva_update.py').write_text(UPDATER, encoding='utf-8')
    (home / 'reva-release.json').write_text('{"version":"0.0.0-test"}', encoding='utf-8')
    state = home / '.reva-update'
    state.mkdir()
    (state / 'ready.json').write_text('{"version":"0.0.1-test"}', encoding='utf-8')
    return state


def wait_for(state, name, *, health=False, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        error = state / 'fixture-error.json'
        require(not error.exists(), error.read_text(encoding='utf-8') if error.exists() else '')
        path = state / name
        if path.exists():
            return path
        exited = state / 'restart-exit.json'
        if health and exited.exists():
            raise AssertionError(f'restarted host exited before {name}: {exited.read_text(encoding="utf-8")}')
        time.sleep(.05)
    raise TimeoutError(f'missing {name}')


def verify_call(home, path, action):
    call = json.loads(path.read_text(encoding='utf-8'))
    python = home / 'venv' / 'Scripts' / 'python.exe'
    require(Path(call['exe']) == python and Path(call['argv'][0]) == python
            and call['argv'][1:] == ['-I', '-B', 'reva_update.py', action]
            and Path(call['cwd']) == home and call['isolated'] == 1 and call['no_bytecode']
            and call['child'] is None, f'unexpected updater invocation: {call}')


def exercise(home, state, health, requests, wait_for_exit):
    require(wait_for_exit(15000) == 0, 'initial host did not exit successfully')
    verify_call(home, wait_for(state, 'launch-call.json', health=health), 'launch')
    require((state / 'ready.json').is_file() and not (state / 'healthy').exists(), 'unexpected initial state')
    (state / 'initial-exited').touch(exist_ok=False)
    restart = json.loads(wait_for(state, 'restart.json', health=health).read_text(encoding='utf-8'))
    require(restart['pid'] > 0 and restart['child'] == '1' and restart['lock_released']
            and restart['booting'] and (state / 'booting').is_file() and not (state / 'ready.json').exists(),
            f'unexpected restart: {restart}')
    if health:
        seen = wait_for(state, 'healthy-seen.json', health=True, timeout=45)
        require((state / 'healthy').is_file() and json.loads(seen.read_text(encoding='utf-8')) == {'pid': restart['pid']},
                'updater did not observe the restarted host health marker')
        check = wait_for(state, 'check-call.json', health=True)
        verify_call(home, check, 'check')
        require(json.loads(check.read_text(encoding='utf-8'))['healthy'], 'check ran before health confirmation')
    else:
        result = wait_for(state, 'restart-exit.json', timeout=45)
        require(json.loads(result.read_text(encoding='utf-8')) == {'code': 1}, 'expected controlled startup failure')
        require(not any((state / name).exists() for name in ('healthy', 'healthy-seen.json', 'check-call.json')),
                'failed boot unexpectedly became healthy or checked for updates')
    require(len(requests) >= 2 and set(requests) == {'/ping'}, f'unexpected local service requests: {requests}')


class AppUpdateDesktopTest(unittest.TestCase):
    desktop = False

    def test_release_handoff_reports_healthy_then_checks(self):
        self.run_release_handoff(health=True)

    def test_release_handoff_rejects_uninitialized_library(self):
        self.run_release_handoff(health=False)

    def run_release_handoff(self, health):
        if not self.desktop:
            self.skipTest('requires --desktop')
        if os.name != 'nt' or c.sizeof(c.c_void_p) != 8:
            self.skipTest('requires x64 Windows')
        runs = ROOT / '_runs'
        if not runs.exists() and not runs.is_symlink():
            runs = ROOT
        require(runs.is_dir() and runs.resolve(strict=True) == runs and len(runs.drive) == 2,
                'expected a local fixture parent directory')
        with tempfile.TemporaryDirectory(prefix='update-desktop-', dir=runs) as directory:
            home = Path(directory)
            env = private_environment(home)
            with local_service(home, health) as (port, requests):
                build_host(home, env, port, health)
                state = stage_fixture(home, health)
                with hidden_host(home, env) as wait_for_exit:
                    exercise(home, state, health, requests, wait_for_exit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', action='store_true', help='run on a private Windows desktop')
    AppUpdateDesktopTest.desktop = parser.parse_args().desktop
    unittest.main(argv=[sys.argv[0]], verbosity=2)


if __name__ == '__main__':
    main()
