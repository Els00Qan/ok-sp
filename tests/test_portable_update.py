"""Offline portable update contracts. No installed executable or network is used."""
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from pyappify import package_apply as ap, package_update as pu
import portable_update as guard
import update_sources
import update_ui


@unittest.skipUnless(os.name == 'nt', 'Windows portable launcher')
class PortableLauncher(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / 'data/apps/ok-sp'
        self.stage = self.folder / ap.UPDATE_DIR
        self.stage.mkdir(parents=True)
        (self.root / 'ok-sp.cmd').touch()
        self.target = self.root / 'ok-sp.exe'
        self.target.write_bytes(b'old')
        self.old = {ap.PORTABLE_LAUNCHER: b'old', 'status.txt': b'old'}
        self.new = {ap.PORTABLE_LAUNCHER: b'new', 'status.txt': b'new'}
        for name, body in self.old.items():
            (self.folder / name).write_bytes(body)
        self.manifest = self.folder / ap.PACKAGE_FILE
        self.manifest.write_text(self.spec('v1.0.0', self.old), 'utf8')
        self.job_path = self.stage / pu.JOB_FILE
        self.delta = self.stage / 'incremental.zip'
        self.full = self.stage / 'full.zip'
        self.job = dict(app_dir=str(self.folder), pid=os.getpid(), version='v1.0.1',
                        package_path=str(self.delta), cleanup=[str(self.delta)],
                        full_fallback={'url': 'mock://full'})
        self.archives()
        self.job_path.write_text(json.dumps(self.job), 'utf8')
        self.download = self.enterContext(patch.object(ap, 'download', return_value=str(self.full)))
        self.restart = self.enterContext(patch.object(ap, 'relaunch'))
        self.enterContext(patch.object(pu, 'find_app_dir', return_value=str(self.folder)))
        self.log = logging.Logger('test-portable')
        self.log.addHandler(logging.NullHandler())

    @staticmethod
    def spec(version, files):
        return json.dumps(dict(format=1, app='ok-sp', platform='win32', profile='Standard',
                               version=version, files={
                                   k: dict(size=len(v), sha256=hashlib.sha256(v).hexdigest())
                                   for k, v in files.items()}))

    def archives(self):
        prefix = 'data/apps/ok-sp/'
        for path in (self.delta, self.full):
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr(prefix + ap.PACKAGE_FILE, self.spec('v1.0.1', self.new))
                for name, body in self.new.items():
                    archive.writestr(prefix + name, body)
                if path == self.delta:
                    archive.writestr(ap.CHANGES_FILE, json.dumps(dict(
                        modified=[prefix + k for k in self.new],
                        deleted=[prefix + k for k in self.old.keys() - self.new.keys()])))

    def apply(self):
        self.job['pid'] = 0
        return guard.run_job(ap, ap.run_job, self.job, self.log)

    def assert_unchanged(self):
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(json.loads(self.manifest.read_bytes())['version'], 'v1.0.0')
        for name, body in self.old.items():
            self.assertEqual((self.folder / name).read_bytes(), body)
        self.download.assert_not_called()
        self.assertTrue(self.delta.exists())

    def test_stages_standalone_guard_for_both_source_types(self):
        for target in (self.delta, self.full):
            self.job['package_path'] = str(target)
            self.job_path.write_text(json.dumps(self.job), 'utf8')
            with patch.object(pu, '_start_applier') as start:
                update_ui.start_install(str(self.job_path))
                script = self.stage / 'portable_update.py'
                start.assert_called_once()
                self.assertEqual(
                    [Path(arg).resolve() for arg in start.call_args.args],
                    [script.resolve(), self.job_path.resolve(), self.stage.resolve()],
                )
                self.assertEqual(script.read_bytes(), Path(guard.__file__).read_bytes())
                self.assertEqual((self.stage / pu.APPLY_SCRIPT).read_bytes(), Path(ap.__file__).read_bytes())

    def test_hold_without_delete_sharing_blocks_before_shutdown_then_reuses_zip(self):
        import win32file, win32con
        handle = win32file.CreateFile(str(self.target), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                      None, win32con.OPEN_EXISTING, 0, None)
        try:
            with self.assertRaises(guard.LauncherBusy), patch.object(pu, '_start_applier') as start:
                update_ui.start_install(str(self.job_path))
            start.assert_not_called()
            self.assert_unchanged()
        finally:
            handle.Close()
        self.assertTrue(Path(update_sources.prepare_applier(self.job_path)).is_file())
        self.assertTrue(self.apply())
        self.assertEqual(self.target.read_bytes(), b'new')
        self.download.assert_not_called()

    def test_reject_unrelated_install_and_stale_pid(self):
        for key, value in [('pid', 0), ('package_path', str(self.root / 'full.zip')),
                           ('app_dir', str(self.root))]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.job_path.write_text(json.dumps({**self.job, key: value}), 'utf8')
                update_sources.prepare_applier(self.job_path)
        self.assert_unchanged()

    def test_rename_failure_rolls_back_without_full_fallback(self):
        with patch.object(guard, '_rename', side_effect=PermissionError(5, 'busy')):
            self.assertFalse(self.apply())
        self.assert_unchanged()
        self.restart.assert_called_once()

    def test_locked_between_preflight_and_apply_keeps_zip_and_root(self):
        update_sources.prepare_applier(self.job_path)
        with patch.object(ap, 'sync_launcher', side_effect=PermissionError(5, 'locked')):
            self.assertFalse(self.apply())
        self.assert_unchanged()
        self.assertFalse(list(self.stage.glob('launcher-*')))

    def test_no_overwrite_if_another_file_appears_during_promotion(self):
        def competing_install(*args):
            self.target.write_bytes(b'custom')
            return False
        with patch.object(ap, 'sync_launcher', side_effect=competing_install), self.assertLogs(self.log) as messages:
            self.assertFalse(self.apply())
        self.assertIn('Manual recovery required', '\n'.join(messages.output))
        self.assertNotIn('Close the launcher', '\n'.join(messages.output))
        self.assertTrue(self.delta.is_file())
        self.assertEqual(self.target.read_bytes(), b'custom')
        self.assertEqual(next(self.stage.glob('launcher-*/ok-sp.exe')).read_bytes(), b'old')
        self.restart.assert_not_called()
        self.download.assert_not_called()

    def test_unrecognized_root_is_preserved(self):
        self.target.write_bytes(b'custom')
        self.assertTrue(self.apply())
        self.assertEqual(self.target.read_bytes(), b'custom')
        self.download.assert_not_called()

    def test_missing_root_is_recreated(self):
        self.target.unlink()
        self.assertTrue(self.apply())
        self.assertEqual(self.target.read_bytes(), b'new')

    def test_downgrade_with_owned_root_but_no_new_launcher(self):
        self.new.pop(ap.PORTABLE_LAUNCHER)
        self.archives()
        self.assertTrue(self.apply())
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.stage.glob('launcher-*')))

    def test_launcher_uses_actual_hash_if_allowlist_has_multiple_entries(self):
        rel = ap.PORTABLE_LAUNCHER
        (self.folder / rel).write_bytes(self.new[rel])
        new = json.loads(self.spec('v1.0.1', self.new))
        hashes = (ap.sha256_file(self.target), new['files'][rel]['sha256'])
        self.assertTrue(guard._sync(ap, ap.sync_launcher, str(self.folder), new, hashes, self.log))
        self.assertEqual(self.target.read_bytes(), self.new[rel])
        self.assertFalse(guard._sync(ap, ap.sync_launcher, str(self.folder), new, hashes, self.log))

    def test_invalid_archive_with_launcher_lock_gives_clear_error(self):
        import win32file, win32con
        handle = win32file.CreateFile(str(self.target), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                      None, win32con.OPEN_EXISTING, 0, None)
        self.addCleanup(handle.Close)
        for payload in (None, '{}', '[]', '{'):
            with zipfile.ZipFile(self.delta, 'w') as archive:
                if payload is not None:
                    archive.writestr('data/apps/ok-sp/' + ap.PACKAGE_FILE, payload)
            with self.assertRaisesRegex(ValueError, '更新包无效'):
                update_sources.prepare_applier(self.job_path)
        self.assert_unchanged()

    def test_full_retry_requires_a_matching_fresh_digest_and_manifest(self):
        import threading
        fresh = self.full.read_bytes()
        digest = hashlib.sha256(fresh).hexdigest()
        old = json.loads(self.manifest.read_bytes())
        def receive(url, target, *args):
            Path(target).write_bytes(fresh)
        with patch.object(pu, '_download', side_effect=receive) as download, patch.object(pu, '_relaunch_info', return_value={}):
            def stage(version='v1.0.1'):
                return update_sources.stage_full(self.folder, old, version, [],
                    'https://example.invalid/full.zip', digest.upper(), 1, threading.Event())
            result = stage()
            download.assert_not_called()
            self.assertEqual(json.loads(Path(result['job_path']).read_bytes())['pid'], os.getpid())
            self.full.write_bytes(b'damaged')
            stage()
            download.assert_called_once()
            with self.assertRaises(ap.ApplyError):
                stage('v3.0.0')
            download.assert_called_once()

    def test_unrelated_bad_delta_still_uses_full_package(self):
        (self.folder / 'status.txt').write_bytes(b'damaged')
        self.assertTrue(self.apply())
        self.download.assert_called_once()
        self.assertEqual(self.target.read_bytes(), b'new')
        self.assertEqual((self.folder / 'status.txt').read_bytes(), b'new')

    def test_corrupt_launcher_never_promoted(self):
        for path in (self.delta, self.full):
            path.write_bytes(b'corrupt')
        self.assertFalse(self.apply())
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(json.loads(self.manifest.read_bytes())['version'], 'v1.0.0')
