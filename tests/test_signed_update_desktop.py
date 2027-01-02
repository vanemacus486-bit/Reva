"""Exercise the real release supervisor on a private, offline Windows desktop.

Run in the project venv with -B -m tests.test_signed_update_desktop --desktop.
"""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import reva_update as update
from tools import package_windows, sign_update
from tests import test_app_update_desktop as desktop
from tests.test_dashboard import dashboard_html


def exercise(home, fail):
    env = desktop.private_environment(home)
    with desktop.local_service(home, True) as (port, requests):
        desktop.build_host(home, env, port, True)
        desktop.stage_fixture(home, True)
        # The isolated launcher needs the same signature verifier as a release.
        site = update.ROOT / 'venv/Lib/site-packages'
        desktop.require((site / 'cryptography').is_dir(), 'missing project runtime')
        (home / 'venv/Lib/site-packages/release.pth').write_text(str(site) + '\n', encoding='utf-8')
        page = home / 'douyin_data/Bridge.html'
        page.write_text(dashboard_html(f'http://127.0.0.1:{port}'), encoding='utf-8')
        key = Ed25519PrivateKey.generate()
        files = package_windows.snapshot(update.ROOT)
        files['Reva.exe'] = (home / 'Reva.exe').read_bytes()
        files['reva/accounts.py'] = (home / 'reva/accounts.py').read_bytes()
        config = sign_update.metadata(files, 'example/Reva', '1.2.9', key)
        files[update.CONFIG] = update.canonical(config)
        for name, data in files.items():
            path = home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        app = update.Updater(home)
        app.ready.unlink()
        # Compile the second version for exactly the same isolated loopback service.
        # No release app or service can touch the production ports, even on rollback.
        candidate = home / 'candidate'
        candidate.mkdir()
        desktop.build_host(candidate, env, port, True)
        new = dict(files)
        new['Reva.exe'] = (candidate / 'Reva.exe').read_bytes()
        desktop.require(new['Reva.exe'] != files['Reva.exe'], 'test requires two distinct executables')
        new['reva/accounts.py'] = b'raise SystemExit(1)\n' if fail else files['reva/accounts.py'] + b'\n# next\n'
        new_config = sign_update.metadata(new, config['repo'], '1.2.10', key)
        new[update.CONFIG] = update.canonical(new_config)
        stream = BytesIO()
        package_windows.write_zip(stream, dict(sorted(new.items())))
        archive = stream.getvalue()
        manifest = sign_update.sign(new_config, archive, key)
        app.check(lambda url, limit: manifest if url.endswith(update.MANIFEST) else archive)
        desktop.require(app.ready.is_file(), 'not staged')
        expected = 'rolled_back' if fail else 'installed'
        with desktop.hidden_host(home, env) as wait:
            desktop.require(wait(15000) == 0, 'initial host failed')
            deadline = time.monotonic() + 50
            while time.monotonic() < deadline:
                state = update.load(app.status)['state']
                if state == expected and not app.journal.exists() and len(requests) >= 2:
                    break
                time.sleep(.15)
            else:
                raise AssertionError(f'expected {expected}, got {state}, {len(requests)} local requests')
            for name, data in (files if fail else new).items():
                desktop.require((home / name).read_bytes() == data, name)
            desktop.require(app.blocked.exists() == fail and not app.ready.exists(), 'recovery markers')
            desktop.require(page.read_text(encoding='utf-8') == dashboard_html(f'http://127.0.0.1:{port}'), 'user page changed')
            print(f'{expected}: both EXEs exercised, {len(files)} release files checked')


class SignedDesktopTests(unittest.TestCase):
    enabled = False

    def test_signed_update_and_failed_boot(self):
        if not self.enabled or sys.platform != 'win32':
            self.skipTest('requires Windows and --desktop')
        for fail in (False, True):
            with self.subTest(failure=fail), tempfile.TemporaryDirectory(dir=update.ROOT / '_runs', prefix='signed-') as root:
                exercise(Path(root), fail)


if __name__ == '__main__':
    SignedDesktopTests.enabled = sys.argv[1:] == ['--desktop']
    unittest.main(argv=[sys.argv[0]], verbosity=2)
