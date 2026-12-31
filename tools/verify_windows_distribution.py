r"""Offline Windows release smoke test.

    venv\Scripts\python.exe -I -B tools\verify_windows_distribution.py

--source-smoke uses an explicitly labelled source fixture before a ZIP exists.
Only temporary files under the checkout are written. Reva.exe is never launched.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import http.client
import importlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
NOWINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
DLLS = ('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll')
PRIVATE_NAMES = {'accounts', 'douyin_data', 'history', 'venv', '.venv', '.private', '.git', '.alma',
                 '__pycache__', 'profiles', 'user data', 'userdata', 'categories.json', 'settings.json',
                 'preferences', 'cookies', 'login data', 'local state', 'favorites.json', 'likes.json',
                 'resolver.token', 'bridge.html', 'bridge-auth.js', 'bridge-account.js', 'bridge-data.js'}


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def unpack(bundle, dest):
    with zipfile.ZipFile(bundle) as archive:
        entries = {}
        for item in archive.infolist():
            parts = item.filename.rstrip('/').split('/')
            need(all(p and p not in {'.', '..'} and not p.endswith(('.', ' '))
                     and not re.search(r'[<>:"\\|?*\x00-\x1f]', p)
                     and not re.fullmatch(r'con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]', p.split('.')[0], re.I)
                     for p in parts) and not stat.S_ISLNK(item.external_attr >> 16), 'Unsafe ZIP path')
            rel = PurePosixPath(*parts)
            key = str(rel).casefold()
            need(key not in entries, 'Duplicate Windows ZIP path')
            entries[key] = (rel, item)
        installers = [rel for rel, item in entries.values() if rel.name.casefold() == 'install.cmd' and not item.is_dir()]
        need(len(installers) == 1, 'Expected exactly one install.cmd')
        prefix = installers[0].parent
        for rel, item in entries.values():
            if item.is_dir() and (rel == prefix or rel in prefix.parents):
                continue
            need(rel.is_relative_to(prefix), 'ZIP contains files outside the release directory')
            path = rel.relative_to(prefix)
            need(not any(p.casefold() in PRIVATE_NAMES or p.casefold().startswith(('.bridge', '.browser', '.login', '.env'))
                         for p in path.parts) and path.suffix.lower() not in {'.db', '.sqlite', '.sqlite3', '.har', '.log'},
                 f'Suspected user data in ZIP (entry offset {item.header_offset})')
        archive.extractall(dest)
    print(f'ZIP preflight: {len(entries)} entries, no preseeded user state by path audit', flush=True)
    return dest.joinpath(*prefix.parts)


def source_fixture(bundle):
    with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Reva.exe', 'source fixture launcher placeholder')
        for name in ('desktop/app.config', 'install.cmd', 'install.ps1', 'requirements.txt',
                     'update.ps1', 'update-launcher.vbs', '更新收藏.cmd', 'assets/Reva.ico',
                     *(f'desktop/runtime/{dll}' for dll in DLLS)):
            archive.write(ROOT / name, 'Reva.exe.config' if name == 'desktop/app.config' else name)
        for path in [*ROOT.glob('*.py'), *(p for sub in ('reva', 'assets/frontend', 'douyin_signer')
                                           for p in (ROOT / sub).rglob('*'))]:
            rel = path.relative_to(ROOT)
            if path.is_file() and path.suffix in {'.py', '.js', '.html', '.css', '.svg', '.json', '.ico', '.txt'} and \
                    not any(part in PRIVATE_NAMES or part.startswith('.') for part in rel.parts):
                archive.write(path, rel)


def clean_environment(scratch, release, host):
    keys = {'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'PROCESSOR_ARCHITECTURE',
            'PROCESSOR_ARCHITEW6432', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432', 'PROGRAMDATA'}
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in keys}
    windows = Path(env['SYSTEMROOT'])
    env['PATH'] = os.pathsep.join(map(str, [windows / 'System32', windows,
                                            windows / 'System32/WindowsPowerShell/v1.0', host.parent]))
    for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP'):
        path = scratch / key.lower()
        path.mkdir()
        env[key] = str(path)
    env.update(PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1',
               PYTHONIOENCODING='utf-8', PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX='1',
               PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD='1', LOCALBOX_ENGINE='python', BRIDGE_HOME=str(release),
               HTTP_PROXY='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9',
               ALL_PROXY='http://127.0.0.1:9', NO_PROXY='127.0.0.1,localhost')
    return env


def run(command, cwd, env, *, timeout=120):
    result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=NOWINDOW, timeout=timeout)
    for encoding in ('utf-8', 'oem', 'mbcs'):
        try:
            return result.returncode, result.stdout.decode(encoding).strip()
        except UnicodeError:
            pass
    return result.returncode, result.stdout.decode('utf-8', errors='replace').strip()


def checked(command, cwd, env):
    code, output = run(command, cwd, env)
    need(code == 0, output or f'Child exited {code}')
    return output


def snapshot(release):
    return {p.relative_to(release): None if p.is_dir() else
            ((p.stat().st_size, p.stat().st_mtime_ns) if p.relative_to(release).parts[0] == 'venv' else sha(p))
            for p in release.rglob('*')}


def installer(release, cwd, env, expected, label, markers):
    before = snapshot(release)
    command = f'"{env["COMSPEC"]}" /d /s /c ""{release / "install.cmd"}" -Check"'
    code, output = run(command, cwd, env)
    need(snapshot(release) == before, f'{label}: install.cmd -Check changed the release directory')
    output = output.replace(str(release), '<isolated release>').replace(str(ROOT), '<checkout>')
    summary = '\n'.join(line for line in output.splitlines() if line.startswith(('[', 'Reva ', '只读'))
                        or any(marker in line for marker in ('ModuleNotFoundError:', 'PackageNotFoundError:',
                                                             'RuntimeError: Playwright driver missing or empty')))
    print(f'install.cmd -Check [{label}]: exit {code}, tree unchanged\n{summary}', flush=True)
    need(code in expected and all(marker in output for marker in markers), f'{label}: unexpected diagnostic or exit')
    return code, output


@contextmanager
def hidden(path):
    other = path.with_name(path.name + '.verification-hidden')
    need(not other.exists(), 'Isolation rename collision')
    path.rename(other)
    try:
        yield
    finally:
        other.rename(path)


def collect_wheels(sources, wheelhouse):
    wheelhouse.mkdir()
    for source in sources:
        for path in source.rglob('*'):
            if path.suffix.lower() not in {'.whl', '.body'} or not path.is_file():
                continue
            try:
                with zipfile.ZipFile(path) as archive:
                    names = [n for n in archive.namelist() if re.fullmatch(r'[^/]+\.dist-info/WHEEL', n)]
                    if len(names) != 1:
                        continue
                    stem = names[0].partition('.dist-info/')[0]
                    tags = re.findall(r'^Tag: ([\w.]+-[\w.]+-[\w.]+)\s*$', archive.read(names[0]).decode(), re.M)
                    if not tags or not re.fullmatch(r'[\w.]+-[\w.!+]+', stem):
                        continue
                    target = wheelhouse / (path.name if path.suffix.lower() == '.whl' else f'{stem}-{tags[0]}.whl')
                if not target.exists():
                    shutil.copyfile(path, target)
            except (UnicodeError, zipfile.BadZipFile):
                continue
    return len(list(wheelhouse.glob('*.whl')))


def offline_audit():
    def audit(event, args):
        if event in {'socket.connect', 'socket.bind'} and (not isinstance(args[1], tuple) or args[1][0] != '127.0.0.1'):
            raise PermissionError('Offline verification blocked a non-loopback socket')
        if event in {'socket.getaddrinfo', 'socket.gethostbyname'} and args[0] != '127.0.0.1':
            raise PermissionError('Offline verification blocked DNS')
    sys.addaudithook(audit)


def copy_dependencies(requirements, source, dest):
    from pip._vendor.packaging.requirements import Requirement
    def normalize(name):
        return re.sub(r'[-_.]+', '-', name).lower()
    candidates = {normalize(d.metadata['Name']): d for d in metadata.distributions(path=[str(source)])}
    pending = [Requirement(line) for line in requirement_lines(requirements)]
    copied = {}
    while pending:
        spec = pending.pop()
        if spec.marker and not spec.marker.evaluate():
            continue
        key = normalize(spec.name)
        dist = candidates.get(key)
        need(dist is not None and dist.version in spec.specifier, f'Fallback dependency unavailable: {spec}')
        if key in copied:
            continue
        need(dist.files is not None, f'Dependency manifest unavailable: {key}')
        for file in dist.files:
            if '..' in file.parts or file.is_absolute() or file.suffix in {'.pth', '.pyc'}:
                continue
            old = source.joinpath(*file.parts)
            need(old.resolve().is_relative_to(source), 'Dependency path escaped source site-packages')
            if old.is_file():
                new = dest.joinpath(*file.parts)
                new.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old, new)
        pending.extend(Requirement(entry) for entry in (dist.requires or []))
        copied[key] = dist.version
    print('Dependency files copied: ' + ', '.join(f'{name}=={version}' for name, version in sorted(copied.items())))


def requirement_lines(path):
    lines = [line.partition('#')[0].strip() for line in path.read_text('utf-8-sig').splitlines()]
    return [line for line in lines if line]


def pip_offline(wheelhouse, requirements):
    from pip._internal.cli.main import main as pip
    from pip._vendor.packaging.requirements import Requirement
    need(all(not Requirement(line).url for line in requirement_lines(Path(requirements))), 'Direct URL in requirements')
    raise SystemExit(pip(['--isolated', '--require-virtualenv', '--disable-pip-version-check', '--no-cache-dir',
                          '--no-input', 'install', '--no-index', '--only-binary=:all:', '--find-links', wheelhouse,
                          '-r', requirements]))


def local(port, route, token=None, method='GET'):
    headers = {'X-Bridge-Token': token} if token else {}
    body = None
    if method == 'POST':
        headers['Content-Type'] = 'application/json'
        body = '{}'
    con = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        con.request(method, route, body, headers)
        response = con.getresponse()
        return response.status, json.loads(response.read())
    finally:
        con.close()


def import_probe(release):
    import site
    need(shutil.which('node') is None and shutil.which('node.exe') is None, 'System Node leaked into isolated PATH')
    need(not site.ENABLE_USER_SITE and 'PYTHONPATH' not in os.environ, 'Python user paths enabled')
    sys.path.insert(0, str(release))
    names = ('douyin_session', 'reva.account_worker', 'douyin_fav_http', 'douyin_like_http', 'douyin_signer.utils.acrawler')
    for name in names:
        module = importlib.import_module(name)
        need(Path(module.__file__).resolve().is_relative_to(release), f'Import came from outside release: {name}')
    from playwright._impl._driver import compute_driver_executable
    executable, cli = map(Path, compute_driver_executable())
    site_dir = release / 'venv/Lib/site-packages'
    need(executable.is_file() and cli.is_file() and executable.is_relative_to(site_dir) and cli.is_relative_to(site_dir),
         'Playwright bundled driver unavailable')
    print(f'Node on PATH: absent; imports passed: {", ".join(names)}; Playwright {metadata.version("playwright")} bundled driver: present')
    from douyin_signer.utils import acrawler
    try:
        acrawler.generate_ac_signature('offline-synthetic-nonce', strict=True)
    except RuntimeError as error:
        need(str(error) == 'Node.js is required for page acrawler execution', f'Unexpected acrawler result: {error}')
        print(f'acrawler strict synthetic nonce: {error}')
    else:
        raise RuntimeError('Expected acrawler strict path to require Node')


def manager_entry(release, ready):
    sys.path.insert(0, str(release))
    from reva import account_server, accounts, paths
    need(paths.ROOT == paths.HOME == release and accounts.native_builder() is None and paths.local_call('probe', {}) is None,
         'Packaged Python engine or account home not isolated')
    need(accounts.Registry(release).load()['accounts'] == [], 'Existing account in isolated home')

    class EphemeralServer(account_server.BoundedHTTPServer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            os.environ['BRIDGE_MANAGER_PORT'] = str(self.server_port)
            ready.write_text(json.dumps({'port': self.server_port, 'pid': os.getpid()}), encoding='ascii')

    account_server.PORT = 0
    account_server.BoundedHTTPServer = EphemeralServer
    raise SystemExit(account_server.main())


def wait_for(probe, child):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline and child.poll() is None:
        try:
            value = probe()
            if value:
                return value
        except (OSError, ValueError, http.client.HTTPException):
            pass
        time.sleep(.15)
    return None


def stop(child, cwd, env):
    if child.poll() is None:
        taskkill = Path(env['SYSTEMROOT']) / 'System32/taskkill.exe'
        run([taskkill, '/PID', str(child.pid), '/T', '/F'], cwd, env, timeout=10)
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=10)


def browser_probe(endpoint, url, port):
    from playwright.sync_api import sync_playwright
    errors, blocked = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(endpoint)
        context = browser.contexts[0]
        def filter_request(route):
            target = urlsplit(route.request.url)
            if route.request.url.startswith(url.rpartition('/')[0] + '/') or target.scheme in {'data', 'blob'} or (
                    target.netloc == f'127.0.0.1:{port}' and target.path in {'/accounts', '/ping', '/progress', '/maintenance/status'}
                    and route.request.method in {'GET', 'OPTIONS'}):
                route.continue_()
            else:
                blocked.append(1)
                route.abort()
        context.route('**/*', filter_request)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(url, wait_until='load', timeout=15000)
        page.wait_for_function("typeof DATA !== 'undefined' && window.BRIDGE_ACCOUNT?.managed && !!document.querySelector('#grid')")
        page.wait_for_timeout(600)
        state = page.evaluate('''() => ({title: document.title, cards: document.querySelectorAll('#grid .card').length,
            favorites: DATA.fav.length, likes: DATA.like.length, port: window.BRIDGE_ACCOUNT.managerPort,
            empty: !!document.querySelector('#grid')?.textContent.trim()})''')
        need(not errors and state['title'] and state['favorites'] == state['likes'] == state['cards'] == 0
             and state['port'] == port and state['empty'], f'Unexpected browser state: {state}, page errors: {errors}')
        print(f'Headless Edge file:// page: {state}, uncaught JavaScript errors=0, blocked requests={len(blocked)}')
        page.close()
        browser.close()


def browser_check(python, edge, release, scratch, env, port):
    profile = scratch / 'edge-profile'
    command = [edge, '--headless=new', '--mute-audio', '--no-first-run', '--no-default-browser-check',
               '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
               '--disable-crash-reporter', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
               '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--proxy-server=http://127.0.0.1:9',
               f'--proxy-bypass-list=<-loopback>;127.0.0.1:{port}', f'--user-data-dir={profile}', 'about:blank']
    with (scratch / 'edge.log').open('wb') as log:
        child = subprocess.Popen(command, cwd=scratch, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, creationflags=NOWINDOW)
        try:
            address = wait_for(lambda: int((profile / 'DevToolsActivePort').read_text('ascii').split('\n')[0]), child)
            need(address, 'Isolated Edge did not expose its DevTools endpoint')
            url = (release / 'douyin_data/Bridge.html').as_uri()
            print(checked([python, '-I', '-B', SCRIPT, '--browser-probe', f'http://127.0.0.1:{address}', url, str(port)],
                          scratch, env), flush=True)
        finally:
            stop(child, scratch, env)


def manager_check(python, release, scratch, env, label, prior=None, on_ready=None):
    ready = scratch / (label + '.port')
    log_path = scratch / (label + '.log')
    with log_path.open('wb') as log:
        child = subprocess.Popen([python, '-I', '-B', SCRIPT, '--manager-entry', release, ready],
                                 cwd=scratch, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=NOWINDOW)
        try:
            identity = wait_for(lambda: json.loads(ready.read_text('ascii')), child)
            need(identity, f'Manager bind failed: {log_path.read_text("utf-8", errors="replace")}')
            port, pid = identity['port'], identity['pid']
            def ping():
                code, body = local(port, '/ping')
                return body if code == 200 and body.get('pid') == pid else None
            reply = wait_for(ping, child)
            need(reply and reply['ok'] and Path(reply['home']) == release,
                 f'Manager readiness failed: {log_path.read_text("utf-8", errors="replace")}')
            data = release / 'douyin_data'
            token = (data / '.private/resolver.token').read_text('ascii').strip()
            need(local(port, '/accounts')[0] == 401, 'Anonymous account status did not reject')
            code, result = local(port, '/accounts', token)
            need(code == 200 and result.get('ok') and result.get('accounts') == [] and result.get('active') is None,
                 'Account state did not start empty')
            current = tuple(sha(data / file) for file in ('Bridge.html', 'Bridge-data.js', 'stamp.png')) + (token,)
            payload = (data / 'Bridge-data.js').read_text('utf-8').strip().removeprefix('window.__BRIDGE_DATA=').removesuffix(';')
            values = json.loads(payload)['data']
            need(values['fav'] == values['like'] == [] and not any(values.values()), 'Generated payload contains data')
            need(prior is None or current == prior, 'Restart changed the empty page, payload, stamp or local capability')
            print(f'{label}: /ping 200 pid={pid} port={port}, /accounts 401/200 accounts=0, '
                  f'page SHA-256={current[0]}, payload SHA-256={current[1]}', flush=True)
            if on_ready:
                on_ready(port)
            need(local(port, '/quit', token, 'POST') == (200, {'ok': True}) and child.wait(timeout=15) == 0,
                 'Manager did not exit cleanly')
            # Windows may take about two seconds to return WSAECONNREFUSED.
            con = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            try:
                con.connect()
            except ConnectionRefusedError:
                pass
            else:
                raise RuntimeError('Manager port remained open after quit')
            finally:
                con.close()
            print(f'{label}: /quit 200, exit 0, loopback port closed', flush=True)
            return current
        finally:
            stop(child, scratch, env)


def verify(args, bundle, scratch):
    release = unpack(bundle, scratch / '全新 Reva 安装')
    host = Path(sys._base_executable)
    no_node = clean_environment(scratch, release, host)
    node = shutil.which('node.exe')
    baseline = dict(no_node)
    if node:
        baseline['PATH'] += os.pathsep + str(Path(node).parent)
    outside = scratch / 'outside cwd'
    outside.mkdir()
    venv = release / 'venv'
    python = venv / 'Scripts/python.exe'
    installer(release, outside, baseline, {1}, 'fresh extraction', ('venv',))
    checked([host, '-I', '-B', '-m', 'venv', venv], outside, no_node)
    installer(release, outside, baseline, {1}, 'empty venv', ('PackageNotFoundError', 'curl_cffi'))
    requirements = release / 'requirements.txt'
    wheels = scratch / 'wheels'
    print(f'Local wheel candidates: {collect_wheels(args.wheelhouse, wheels)}', flush=True)
    code, output = run([python, '-I', '-B', SCRIPT, '--pip-offline', wheels, requirements], outside, no_node)
    sanitized = re.sub(re.escape(str(scratch)), '<scratch>', output, flags=re.I)
    print(f'pip --no-index --only-binary=:all: exit {code}\n{sanitized}', flush=True)
    if code:
        shutil.rmtree(venv)
        checked([host, '-I', '-B', '-m', 'venv', venv], outside, no_node)
        print(checked([python, '-I', '-B', SCRIPT, '--copy-dependencies', requirements,
                       args.fallback_site.resolve(), venv / 'Lib/site-packages'], outside, no_node), flush=True)
    print(checked([python, '-I', '-B', '-m', 'pip', '--disable-pip-version-check', 'check'], outside, no_node), flush=True)
    failures = []
    def phase(callback):
        try:
            return callback()
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
            print(f'FAIL: {error}', flush=True)
            failures.append(error)
            return None
    if node:
        phase(lambda: installer(release, outside, baseline, {0}, 'dependencies ready', ('requirements.txt',)))
    else:
        print('Baseline with system Node unavailable in caller PATH', flush=True)
    with hidden(release / 'reva/account_server.py'):
        phase(lambda: installer(release, outside, baseline, {1}, 'missing release module', (r'reva\account_server.py',)))
    with hidden(venv / 'Lib/site-packages/ecdsa'):
        phase(lambda: installer(release, outside, baseline, {1}, 'missing dependency', ('ModuleNotFoundError', 'ecdsa')))
    with hidden(venv / 'Lib/site-packages/playwright/driver/node.exe'):
        phase(lambda: installer(release, outside, baseline, {1}, 'missing Playwright driver',
                                ('Playwright driver missing or empty', 'node.exe')))
    with hidden(release / 'desktop/runtime/WebView2Loader.dll'):
        phase(lambda: installer(release, outside, baseline, {1}, 'missing WebView2 DLL', ('WebView2Loader.dll',)))
    phase(lambda: installer(release, outside, no_node, {0}, 'no system Node',
                            ('[提示]', 'Node.js', 'requirements.txt 版本与关键依赖导入通过')))
    phase(lambda: print(checked([python, '-I', '-B', SCRIPT, '--import-probe', release], outside, no_node), flush=True))
    need(not list(outside.iterdir()), 'The foreign working directory was modified')
    page_check = lambda port: phase(lambda: browser_check(python, args.edge, release, scratch, no_node, port))
    initial = phase(lambda: manager_check(python, release, scratch, no_node, 'no-node-first-start', on_ready=page_check))
    if initial:
        phase(lambda: manager_check(python, release, scratch, no_node, 'no-node-restart', prior=initial))
    need(not failures, f'{len(failures)} verification phases failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', nargs='?', type=Path, default=ROOT / 'dist/Reva-Windows-x64.zip')
    parser.add_argument('--source-smoke', action='store_true')
    parser.add_argument('--wheelhouse', action='append', type=Path, help='Local wheel directory or pip cache root')
    parser.add_argument('--fallback-site', type=Path, default=ROOT / 'venv/Lib/site-packages')
    parser.add_argument('--edge', type=Path)
    args = parser.parse_args()
    need(os.name == 'nt', 'Windows is required')
    args.wheelhouse = args.wheelhouse or [Path(os.environ['LOCALAPPDATA']) / 'pip/cache']
    edges = [Path(os.environ[key]) / 'Microsoft/Edge/Application/msedge.exe'
             for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA') if key in os.environ]
    args.edge = args.edge or next((path for path in edges if path.is_file()), None)
    need(args.edge and args.edge.is_file(), 'Microsoft Edge executable is required for headless rendering')
    with tempfile.TemporaryDirectory(prefix='.reva-verify-', dir=ROOT) as directory:
        scratch = Path(directory)
        bundle = args.bundle.resolve()
        if args.source_smoke:
            bundle = scratch / 'source-fixture.zip'
            source_fixture(bundle)
        need(bundle.is_file(), f'Distribution missing: {bundle.name}')
        original = sha(bundle)
        label = 'SOURCE FIXTURE (not release)' if args.source_smoke else 'DISTRIBUTION'
        print(f'{label}: {bundle.name} SHA-256={original}', flush=True)
        try:
            verify(args, bundle, scratch)
        finally:
            need(sha(bundle) == original, 'ZIP changed during verification')
    print('PASS: temporary files cleaned; input ZIP unchanged')


if __name__ == '__main__':
    actions = {'--pip-offline': pip_offline, '--copy-dependencies': copy_dependencies, '--import-probe': import_probe,
               '--manager-entry': manager_entry, '--browser-probe': browser_probe}
    action = sys.argv[1] if len(sys.argv) > 1 else ''
    if action in actions:
        offline_audit()
        specs = sys.argv[2:]
        if action in {'--copy-dependencies', '--import-probe', '--manager-entry'}:
            specs = [Path(value) for value in specs]
        if action == '--browser-probe':
            specs[-1] = int(specs[-1])
        actions[action](*specs)
    else:
        try:
            main()
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired, zipfile.BadZipFile) as error:
            print(f'FAIL: {error}', file=sys.stderr)
            raise SystemExit(1) from None
