"""Reva's standalone Windows updater. Never import the app being replaced.

The bootstrap, runtime and dependency set stay fixed within an update channel.
Only a provisioned distribution can check for releases. No network on launch.
"""
import base64
from contextlib import contextmanager, suppress
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import urllib.request
import zipfile

ROOT = Path(__file__).absolute().parent
CONFIG = 'reva-release.json'
MANIFEST = 'Reva-update.json'
ARCHIVE = 'Reva-Windows-x64.zip'
LIMIT = 48 * 1024 * 1024
FIXED = {'reva_update.py', 'requirements.txt', 'Reva.exe.config'}
CONTEXT = b'Reva Windows x64 update v1\x00'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def version(text):
    require(re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', text), 'version')
    return tuple(map(int, text.split('.')))


def regular(path, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(valid and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, 'unsafe path')
    return info.st_size


def read(path, limit=LIMIT):
    require(regular(path) <= limit, 'file size')
    return path.read_bytes()


def load(path):
    return json.loads(read(path, 256 * 1024))


def atomic(path, data):
    regular(path.parent, True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.reva-', delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)


@contextmanager
def locked(path, seconds=0):
    # Same byte as reva.accounts.operation_lock. A normal desktop process also
    # denies all sharing on .reva-launch.lock for its entire lifetime.
    end = time.monotonic() + seconds
    while True:
        handle = None
        try:
            handle = path.open('a+b')
            regular(path)
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if handle:
                handle.close()
            if time.monotonic() >= end:
                raise
            time.sleep(.1)
    with handle:
        yield


def validate(config):
    require(set(config) == {'version', 'repo', 'public_key', 'files'}, 'release metadata')
    version(config['version'])
    require(re.fullmatch(r'[a-zA-Z0-9-]{1,39}/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}', config['repo']), 'repository')
    require(re.fullmatch('[0-9a-f]{64}', config['public_key']), 'verification key')
    files = config['files']
    require(FIXED | {'Reva.exe'} <= files.keys() and len(files) <= 512, 'incomplete release')
    require(len(set(n.casefold() for n in files)) == len(files), 'duplicate path')
    for name, checksum in files.items():
        require(re.fullmatch(r'(?:[a-zA-Z0-9_-]+\.(?:py|exe|ps1|vbs)|Reva.exe.config|requirements.txt|'
                             r'assets/Reva.ico|assets/frontend/[\w-]+\.(?:js|css|html)|'
                             r'reva/\w+\.py|douyin_signer/(?:builder|utils)/\w+\.py|'
                             r'douyin_signer/utils/acrawler_runtime/\w+\.js|desktop/runtime/[\w.-]+\.dll)', name), 'release path')
        require(re.fullmatch('[0-9a-f]{64}', checksum), 'file hash')
    return config


def destination(root, name):
    # Only called with names from the original installation's roster.
    path = root / name
    for parent in path.relative_to(root).parents:
        regular(root / parent, True)
    regular(path)
    return path


def verify_manifest(config, envelope):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    payload = envelope['release']
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(config['public_key']))
    key.verify(base64.b64decode(envelope['signature'], validate=True), CONTEXT + canonical(payload))
    require(set(payload) == {'version', 'repo', 'sha256', 'bytes'} and payload['repo'] == config['repo'], 'channel')
    version(payload['version'])
    require(type(payload['bytes']) is int and 0 < payload['bytes'] <= LIMIT, 'download size')
    require(re.fullmatch('[0-9a-f]{64}', payload['sha256']), 'archive hash')
    return payload


def unpack(config, payload, data):
    require(len(data) == payload['bytes'] and digest(data) == payload['sha256'], 'damaged archive')
    old = config['files']
    with zipfile.ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) <= 550 and sum(e.file_size for e in entries) <= LIMIT * 2, 'archive size')
        require(len({e.filename.casefold() for e in entries}) == len(entries), 'duplicate ZIP path')
        for e in entries:
            require(e.orig_filename == e.filename and stat.S_ISREG(e.external_attr >> 16) and
                    not e.flag_bits & 1 and re.fullmatch(r'[\w.-]+(?:/[\w.-]+)*', e.filename) and
                    not any(p.startswith('.') or p.endswith('.') for p in e.filename.split('/')), 'unsafe ZIP')
        # Never extract paths from a download, even for an authenticated ZIP.
        new = validate(json.loads(archive.read(CONFIG)))
        require(new['version'] == payload['version'] and new['repo'] == config['repo'] and
                new['public_key'] == config['public_key'] and new['files'].keys() == old.keys(), 'new installer needed')
        changes = {}
        for name, expected in new['files'].items():
            content = archive.read(name)
            require(digest(content) == expected, 'release hash mismatch')
            if old[name] != expected:
                require(name not in FIXED and not name.startswith('desktop/runtime/'), 'new runtime needed')
                changes[name] = content
        changes[CONFIG] = canonical(new)
        return changes


def trusted(url):
    target = urlsplit(url)
    require(target.scheme == 'https' and target.netloc in {
        'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com',
        'github-releases.githubusercontent.com'}, 'unexpected download origin')


class Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        trusted(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, limit):
    trusted(url)
    end = time.monotonic() + 90
    opener = urllib.request.build_opener(Redirects())
    with opener.open(urllib.request.Request(url, headers={'User-Agent': 'Reva-Updater/1'}), timeout=12) as response:
        trusted(response.url)
        require(response.status == 200, 'incomplete response')
        result = bytearray()
        while True:
            require(time.monotonic() < end, 'download timeout')
            chunk = response.read1(64 * 1024)
            if not chunk:
                return bytes(result)
            result.extend(chunk)
            require(len(result) <= limit, 'oversized response')


class Updater:
    def __init__(self, root):
        self.root = root
        regular(root, True)
        require(not any((root / item).exists() for item in ('.git', '.reva-tester', '.bridge-isolated-test')), 'development build')
        self.work = root / '.reva-update'
        self.work.mkdir(exist_ok=True)
        regular(self.work, True)
        self.ready = self.work / 'ready.json'
        self.archive = self.work / ARCHIVE
        self.journal = self.work / 'journal.json'
        self.backup = self.work / 'previous.zip'
        self.boot = self.work / 'booting'
        self.healthy = self.work / 'healthy'
        self.blocked = self.work / 'rejected.json'
        self.status = self.work / 'status.json'

    def record(self, state, delay=0, **fields):
        with suppress(OSError):
            atomic(self.status, canonical(dict(state=state, next_check=int(time.time()) + delay, **fields)))

    def check(self, fetch=download):
        with locked(self.work / 'check.lock'):
            if any(p.exists() for p in (self.journal, self.ready, self.boot, self.work / 'disabled')):
                return
            if self.status.exists():
                with suppress(ValueError, TypeError, OSError, KeyError):
                    if 0 < load(self.status)['next_check'] - time.time() <= 86400:
                        return
            try:
                config = validate(load(self.root / CONFIG))
                base = 'https://github.com/' + config['repo'] + '/releases/'
                envelope = json.loads(fetch(base + 'latest/download/' + MANIFEST, 16384))
                payload = verify_manifest(config, envelope)
                tag = payload['version']
                if version(tag) <= version(config['version']):
                    self.record('current', 21600)
                    return
                if self.blocked.exists() and load(self.blocked)['version'] == tag:
                    self.record('rejected', 21600, version=tag)
                    return
                data = fetch(base + 'download/v' + tag + '/' + ARCHIVE, payload['bytes'])
                unpack(config, payload, data)
                atomic(self.archive, data)
                atomic(self.ready, canonical(envelope))  # commit marker always last
                self.record('ready', version=tag)
            except Exception as exc:
                self.record('check_failed', 900, error=type(exc).__name__)
                raise

    def prepare(self):
        config = validate(load(self.root / CONFIG))
        payload = verify_manifest(config, load(self.ready))
        require(version(payload['version']) > version(config['version']), 'refusing downgrade')
        require(not self.blocked.exists() or load(self.blocked)['version'] != payload['version'], 'previously rejected')
        changes = unpack(config, payload, read(self.archive))
        old = BytesIO()
        with zipfile.ZipFile(old, 'w') as backup:
            backup.writestr(CONFIG, read(self.root / CONFIG))
            for name, expected in config['files'].items():
                content = read(destination(self.root, name))
                require(digest(content) == expected, 'local modification')
                if name in changes:
                    backup.writestr(name, content)
        data = old.getvalue()
        require(len(data) <= LIMIT and shutil.disk_usage(self.work).free > len(data) +
                sum(map(len, changes.values())) + 8 * 1024 * 1024, 'insufficient disk space')
        atomic(self.backup, data)
        require(digest(read(self.backup)) == digest(data), 'backup unavailable')
        self.healthy.unlink(missing_ok=True)
        atomic(self.journal, canonical({'version': payload['version'], 'backup': digest(data),
                                        'changed': {n: digest(b) for n, b in changes.items()}}))
        for name, content in changes.items():
            target = destination(self.root, name)
            atomic(target, content)
            require(read(target) == content, 'replacement mismatch')
        self.ready.unlink(missing_ok=True)
        self.archive.unlink(missing_ok=True)
        atomic(self.boot, b'1')
        self.record('testing', version=payload['version'])

    def finish(self, success):
        journal = load(self.journal)
        tag = journal['version']
        version(tag)
        if not success:
            data = read(self.backup)
            require(digest(data) == journal['backup'], 'backup corrupt')
            with zipfile.ZipFile(BytesIO(data)) as backup:
                old = validate(json.loads(backup.read(CONFIG)))
                names = journal['changed'].keys()
                require(set(backup.namelist()) == names and CONFIG in names and
                        names <= old['files'].keys() | {CONFIG}, 'backup paths')
                for name in names:
                    target = destination(self.root, name)
                    original = backup.read(name)
                    if name != CONFIG:
                        require(digest(original) == old['files'][name], 'backup mismatch')
                    current = read(target)
                    if current != original:
                        require(digest(current) == journal['changed'][name], 'external modification')
                        atomic(target, original)
                        require(read(target) == original, 'rollback mismatch')
            atomic(self.blocked, canonical({'version': tag}))
        self.record('installed' if success else 'rolled_back', 21600, version=tag)
        self.ready.unlink(missing_ok=True)
        self.boot.unlink(missing_ok=True)
        self.journal.unlink()
        self.cleanup()

    def cleanup(self):
        for path in (self.healthy, self.backup, self.archive):
            with suppress(OSError):
                path.unlink(missing_ok=True)

    @contextmanager
    def idle(self):
        with locked(self.root / '.reva-launch.lock', 5), locked(self.root / '.bridge-operation.lock'):
            yield

    def transition(self):
        # Re-running restore is safe if the computer lost power during restore.
        if self.journal.exists():
            self.finish(self.healthy.exists())
        elif self.ready.exists() and not (self.work / 'disabled').exists():
            try:
                self.prepare()
                return True
            except Exception as exc:
                if self.journal.exists():
                    self.finish(False)
                else:
                    self.ready.unlink(missing_ok=True)
                    self.cleanup()
                    self.record('install_failed', 900, error=type(exc).__name__)
        else:
            self.boot.unlink(missing_ok=True)
            self.ready.unlink(missing_ok=True)
            self.cleanup()
        return False

    def start(self, trial):
        env = os.environ.copy()
        env.pop('REVA_UPDATE_CHILD', None)
        if trial:
            env['REVA_UPDATE_CHILD'] = '1'
        elif self.ready.exists():
            # Skip only this attempt. Recovery markers always take priority in the host.
            env['REVA_UPDATE_CHILD'] = 'defer'
        return subprocess.Popen([str(self.root / 'Reva.exe')], cwd=self.root, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def launch(self):
        with locked(self.work / 'supervisor.lock'):
            try:
                with self.idle():
                    trial = self.transition()
            except Exception as exc:
                if self.journal.exists() or self.boot.exists():
                    self.record('recovery_pending', error=type(exc).__name__)
                    raise  # Never launch half of a release.
                self.record('busy', 900, error=type(exc).__name__)
                trial = False
            if not trial:
                self.start(False)
                return
            try:
                process = self.start(True)
            except OSError:
                process = None
            end = time.monotonic() + 120
            while process and process.poll() is None and not self.healthy.exists():
                if time.monotonic() >= end:
                    # Never force-close a slow or interactive session. Next entry
                    # consumes the journal, including a late health confirmation.
                    self.record('health_pending')
                    return
                time.sleep(.2)
            if self.healthy.exists():
                self.finish(True)
            else:
                with self.idle():
                    self.finish(False)
                self.start(False)


def main():
    if sys.argv[1:] not in (['check'], ['launch']):
        return 2
    try:
        updater = Updater(ROOT)
        if sys.argv[1] == 'check':
            updater.check()
        else:
            updater.launch()
        return 0
    except Exception as exc:
        # Avoid persisting URLs, local paths, traceback or credentials.
        print('Reva update:', type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
