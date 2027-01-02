"""Offline tests. Only synthetic local installs, in-memory keys and stub processes."""
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import reva_update as u
from tools import package_windows as package, sign_update as publisher


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=u.ROOT, prefix='升级 测试-')))
        self.key = Ed25519PrivateKey.generate()
        self.original = {'Reva.exe': b'old executable', 'reva/example.py': b'old code',
                         'assets/frontend/library.js': b'old script', 'requirements.txt': b'requirements',
                         'reva_update.py': b'updater', 'Reva.exe.config': b'config'}
        self.private = {name: b'do not change' for name in ('categories.json', 'downloads/clip.mp4',
                        'accounts/example/likes.json', 'douyin_data/Bridge.html', '.bridge-accounts.json',
                        'desktop/profile/Preferences', '.browser-profile/Cookies')}
        self.old = self.config(self.original, '1.2.9')
        self.before = {**self.original, u.CONFIG: u.canonical(self.old)}
        for name, data in (self.before | self.private).items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.new = {**self.original, 'Reva.exe': b'new exe', 'reva/example.py': b'new code',
                    'assets/frontend/library.js': b'new script'}
        self.app = u.Updater(self.root)
        self.bundle()

    def tearDown(self):
        self.verify(self.private)

    def verify(self, expected):
        for name, value in expected.items():
            self.assertEqual((self.root / name).read_bytes(), value, name)

    def config(self, files, version):
        return dict(version=version, repo='example/Reva', public_key=self.key.public_key().public_bytes_raw().hex(),
                    files={name: u.digest(data) for name, data in files.items()})

    def bundle(self, version='1.2.10'):
        self.target = self.config(self.new, version)
        self.after = {**self.new, u.CONFIG: u.canonical(self.target)}
        stream = BytesIO()
        package.write_zip(stream, self.after)
        self.data = stream.getvalue()
        self.manifest = publisher.sign(self.target, self.data, self.key)
        self.fetch = Mock(side_effect=[self.manifest, self.data])

    def stage(self):
        self.app.check(self.fetch)
        self.assertTrue(self.app.ready.is_file())
        self.assertIn('download/v1.2.10/', self.fetch.call_args.args[0])
        self.verify(self.before)

    def launch(self, healthy):
        def start(trial):
            if trial:
                self.verify(self.after)
                self.assertTrue(self.app.boot.exists())
                if healthy:
                    self.app.healthy.touch()
            return SimpleNamespace(poll=lambda: 0)
        with patch.object(self.app, 'start', side_effect=start) as stub:
            self.app.launch()
        return [item.args[0] for item in stub.call_args_list]

    def test_verified_update_and_cleanup(self):
        self.stage()
        self.assertEqual(self.launch(True), [True])
        self.assertEqual(u.load(self.app.status)['state'], 'installed')
        self.verify(self.after)
        self.assertEqual({p.name for p in self.app.work.iterdir()}, {'status.json', 'supervisor.lock', 'check.lock'})

    def test_startup_failure_restores_old_and_quarantines_release(self):
        self.stage()
        self.assertEqual(self.launch(False), [True, False])
        self.verify(self.before)
        self.assertEqual(u.load(self.app.status)['state'], 'rolled_back')
        self.app.status.unlink()
        fetch = Mock(return_value=self.manifest)
        self.app.check(fetch)
        self.assertEqual(fetch.call_count, 1)
        self.assertFalse(self.app.ready.exists())

    def test_os_refuses_new_executable(self):
        self.stage()
        with patch.object(self.app, 'start', side_effect=[OSError(), None]) as stub:
            self.app.launch()
        self.assertEqual(stub.call_count, 2)
        self.verify(self.before)

    def test_replay_and_downgrade(self):
        for tag in ('1.2.9', '1.2.8', '1.0.30'):
            self.bundle(tag)
            self.app.status.unlink(missing_ok=True)
            self.app.check(self.fetch)
            self.assertEqual(self.fetch.call_count, 1)
            self.assertFalse(self.app.ready.exists())

    def test_signature_and_network_errors_fail_closed(self):
        bad = json.loads(self.manifest)
        bad['release']['version'] = '1.2.11'
        for error, response in [(InvalidSignature, [u.canonical(bad)]), (TimeoutError, [TimeoutError()]),
                                (ValueError, [self.manifest, self.data[:-5]]), (ValueError, [b'<html>'])]:
            self.app.status.unlink(missing_ok=True)
            with self.assertRaises(error):
                self.app.check(Mock(side_effect=response))
            self.assertFalse(self.app.ready.exists())
            self.assertFalse(self.app.archive.exists())
            self.app.check(self.fetch)
            self.fetch.assert_not_called()
            self.verify(self.before)

    def test_no_untrusted_origin(self):
        for url in ('http://github.com/a', 'https://github.com.evil.com/', 'https://user@github.com/',
                    'file:///program', 'https://127.0.0.1/'):
            with self.assertRaises(ValueError):
                u.trusted(url)

    def test_staged_corruption_is_rechecked(self):
        self.stage()
        self.app.archive.write_bytes(b'changed')
        self.assertEqual(self.launch(False), [False])
        self.verify(self.before)

    def test_local_modified_file_is_preserved(self):
        self.stage()
        (self.root / 'reva/example.py').write_bytes(b'modified')
        self.assertEqual(self.launch(False), [False])
        self.verify({**self.before, 'reva/example.py': b'modified'})

    def test_locked_sync_and_disable_marker(self):
        self.stage()
        with u.locked(self.root / '.bridge-operation.lock'):
            self.assertEqual(self.launch(False), [False])
        self.verify(self.before)
        self.assertTrue(self.app.ready.exists())
        with patch.object(u.subprocess, 'Popen') as run:
            self.app.start(False)
            self.assertEqual(run.call_args.kwargs['env']['REVA_UPDATE_CHILD'], 'defer')
        (self.app.work / 'disabled').touch()
        self.assertEqual(self.launch(False), [False])
        self.assertFalse(self.app.ready.exists())
        self.app.status.unlink()
        fetch = Mock()
        self.app.check(fetch)
        fetch.assert_not_called()

    def test_disk_full_before_first_replace(self):
        self.stage()
        with patch.object(u.shutil, 'disk_usage', return_value=SimpleNamespace(free=0)):
            self.assertEqual(self.launch(False), [False])
        self.verify(self.before)
        self.assertFalse(self.app.journal.exists())

    def test_interruption_after_first_replace_and_during_restore(self):
        self.stage()
        original = u.atomic
        def interrupt(path, data):
            original(path, data)
            if path == self.root / 'Reva.exe':
                raise SystemExit('power loss')
        with patch.object(u, 'atomic', side_effect=interrupt):
            with self.assertRaises(SystemExit):
                self.app.transition()
            self.assertEqual((self.root / 'Reva.exe').read_bytes(), b'new exe')
            with self.assertRaises(SystemExit):
                u.Updater(self.root).transition()
        self.assertTrue(self.app.journal.exists())
        self.assertEqual(self.launch(False), [False])
        self.verify(self.before)

    def test_late_health_after_supervisor_exit(self):
        self.stage()
        self.app.prepare()
        self.app.healthy.touch()
        self.assertEqual(self.launch(False), [False])
        self.verify(self.after)
        self.assertFalse(self.app.journal.exists())

    def test_incomplete_trial_recovered_on_next_entry(self):
        self.stage()
        self.app.prepare()
        self.assertEqual(self.launch(False), [False])
        self.verify(self.before)

    def test_mid_install_sharing_violation(self):
        self.stage()
        original = u.atomic
        def replace(path, data):
            if path == self.root / 'reva/example.py':
                raise PermissionError('locked')
            original(path, data)
        with patch.object(u, 'atomic', side_effect=replace):
            self.assertEqual(self.launch(False), [False])
        self.verify(self.before)

    def test_refuse_corrupt_backup_without_starting_partial_version(self):
        self.stage()
        self.app.prepare()
        self.app.backup.write_bytes(b'damaged')
        with patch.object(self.app, 'start') as start, self.assertRaises(ValueError):
            self.app.launch()
        start.assert_not_called()
        self.assertTrue(self.app.journal.exists())

    def test_developer_and_test_copies_never_updated(self):
        for marker in ('.git', '.reva-tester', '.bridge-isolated-test'):
            (self.root / marker).touch()
            with self.assertRaises(ValueError):
                u.Updater(self.root)
            (self.root / marker).unlink()

    def test_cannot_change_roster_or_dependencies(self):
        self.new['requirements.txt'] = b'more dependencies'
        self.bundle()
        with self.assertRaises(ValueError):
            self.app.check(self.fetch)
        self.assertFalse(self.app.ready.exists())
        for name in ('accounts/A/secret.py', '../Reva.exe', 'assets/frontend/../private',
                     'desktop/profile/abc.dll', 'categories.json', 'reva/evil:stream.py'):
            with self.assertRaises(ValueError):
                u.validate(self.config({**self.new, name: b'x'}, '1.2.10'))

    def test_zip_traversal_and_windows_case_alias(self):
        for name in ('../outside', 'REVA.EXE', 'reva\\x.py', 'x:y'):
            data = BytesIO(self.data)
            with zipfile.ZipFile(data, 'a') as archive:
                archive.writestr(name, b'x')
            with self.assertRaises(ValueError):
                publisher.sign(self.target, data.getvalue(), self.key)

    def test_hardlink_rejected(self):
        self.stage()
        os.link(self.root / 'Reva.exe', self.root / 'other')
        self.assertEqual(self.launch(False), [False])
        self.verify(self.before)

    def test_real_package_signature_and_stale_release_guard(self):
        root = self.root / 'published'
        files = package.snapshot(u.ROOT)
        config = publisher.metadata(files, 'example/Reva', '1.0.1', self.key)
        files[u.CONFIG] = u.canonical(config)
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with patch.object(package, 'FILES', tuple(sorted(files))):
            current = package.snapshot(root)
            target = root / package.OUTPUT
            target.parent.mkdir()
            package.write_zip(target, current)
            signed = publisher.build(root, self.key)
            verified = u.verify_manifest(config, u.load(signed))
            self.assertEqual(verified['sha256'], u.digest(target.read_bytes()))
            with self.assertRaises(InvalidSignature):
                publisher.sign(config, target.read_bytes(), Ed25519PrivateKey.generate())
            (root / 'reva/frontend.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Stale'):
                package.snapshot(root)

    def test_release_roster(self):
        self.assertIn('reva_update.py', package.UPDATE_FILES)
        package.check_installer((u.ROOT / 'install.ps1').read_bytes())
        u.validate(self.config(dict.fromkeys(package.UPDATE_FILES, b'fixture'), '1.0.0'))


if __name__ == '__main__':
    unittest.main()
