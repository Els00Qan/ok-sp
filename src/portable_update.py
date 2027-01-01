"""Portable-launcher last step for the pinned PyAppify package updater.

The helper runs with python -I next to the staged package_apply.py. Keep the
standalone part stdlib-only. PyAppify still validates, applies and rolls back
the app files, handles eligible delta fallbacks and owns the restart.
"""
from contextlib import suppress
from functools import partial
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time


MANUAL_MIGRATION = (
    '手动迁移时，请先退出助手并备份 data，将新版完整包解压到可写的新目录，'
    '仅复制 settings-standard.json 和个人配置到对应位置。'
)


def retained_hint(location=None):
    place = f'（位于 {location}）' if location else ''
    return f'已保留更新包{place}，无需重新下载。{MANUAL_MIGRATION}'


def blocked_message(reason, location=None):
    return f'{str(reason).rstrip("。")}。{retained_hint(location)}'


def winerror(exc):
    code = getattr(exc, 'winerror', None)
    if not isinstance(code, int):
        code = getattr(exc, 'errno', None)
    if not isinstance(code, int):
        args = getattr(exc, 'args', ())
        if args and isinstance(args[0], int):
            code = args[0]
    return code if isinstance(code, int) else None


class UpdateBlocked(RuntimeError):
    """A local condition blocks installing the retained package."""


class UpdaterUnsupported(UpdateBlocked):
    """The installed updater cannot process this update by itself."""


class LauncherBusy(UpdateBlocked):
    """Launcher replacement is blocked; retry the same downloaded job."""


def _job_location(job):
    path = job.get('package_path') if isinstance(job, dict) else None
    return Path(path).parent if isinstance(path, str) and path else None


def _sync_failure(exc, ap, location):
    hint = retained_hint(location)
    recovery = getattr(ap, 'RecoveryRequired', None)
    apply_error = getattr(ap, 'ApplyError', None)
    if recovery is not None and isinstance(exc, recovery):
        return f'Manual recovery required. Package retained; do not download the full package again. {exc}。{hint}'
    if isinstance(exc, OSError) and (isinstance(exc, PermissionError) or winerror(exc) in (5, 19, 32, 33)):
        if winerror(exc) in (32, 33):
            return ('Cannot replace ok-sp.exe: still occupied by the launcher or another program. '
                    f'Close the launcher and retry. Package retained; do not download again. {hint}')
        return ('Cannot replace ok-sp.exe: no write permission for the install directory, '
                f'or blocked by another program. Package retained; do not download again. {hint}')
    if isinstance(exc, OSError):
        return (f'Cannot replace ok-sp.exe due to a local file error. '
                f'Package retained; do not download again. {exc}。{hint}')
    if (apply_error is not None and isinstance(exc, apply_error)
            and str(exc) in ('Launcher changed during update', 'Launcher path was occupied during update')):
        return ('Cannot replace ok-sp.exe: another program changed or occupied the launcher during update. '
                f'Package retained; do not download again. {exc}。{hint}')
    return (f'The old updater could not handle this launcher update. '
            f'Package retained; do not download again. {exc}。{hint}')


def _owned_hash(ap, path, hashes):
    if hashes and os.path.isfile(path) and not os.path.islink(path):
        current = ap.sha256_file(path)
        if current in hashes:
            return current
    return None


def _rename(source, target):
    # Windows rename never overwrites a competing replacement.
    for attempt in range(4):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(.10)


def _sync(ap, original, app_dir, package, previous_hashes, log):
    path = ap.launcher_path(app_dir, package)
    if not path or not os.path.lexists(path):
        return original(app_dir, package, previous_hashes)
    current = _owned_hash(ap, path, previous_hashes)
    if not current:
        # Preserve the pinned updater's custom-launcher and downgrade rules.
        return original(app_dir, package, previous_hashes)
    record = ap.manifest_files(package).get(ap.PORTABLE_LAUNCHER)
    if record and record['sha256'] == current:
        return False  # Repair of an unchanged, verified root binary.
    update_dir = Path(app_dir) / ap.UPDATE_DIR
    update_dir.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix='launcher-', dir=update_dir))
    saved = backup / Path(path).name
    try:
        _rename(path, saved)
        try:
            if _owned_hash(ap, saved, previous_hashes) != current:
                raise ap.ApplyError("Launcher changed during update")
            # The target is now vacant. An empty allowlist prevents PyAppify
            # from overwriting a new file if one appears in the meantime.
            if record and not original(app_dir, package, ()):
                raise ap.ApplyError("Launcher path was occupied during update")
        except Exception:
            try:
                _rename(saved, path)
            except OSError as exc:
                raise ap.RecoveryRequired(
                    f"Launcher restore failed. Original retained at {saved}") from exc
            raise
        try:
            saved.unlink()
        except OSError:
            # Loaded Windows images remain locked until their last process exits.
            try:
                ap._add_leftover(app_dir, str(backup))
            except (OSError, ValueError, TypeError, AttributeError):
                log.warning("Old launcher retained at %s", saved)
        return True
    finally:
        with suppress(OSError):
            backup.rmdir()


def run_job(ap, apply, job, log):
    """Only override the root sync in this standalone applier process."""
    if os.name != 'nt':
        return apply(job, log)
    original = getattr(ap, 'sync_launcher', None)
    if not callable(original):
        job['full_fallback'] = None
        job['cleanup'] = []
        reason = _sync_failure(AttributeError('sync_launcher unavailable'), ap, _job_location(job))
        log.error('%s', reason)
        raise UpdaterUnsupported(reason)
    logged = False
    def sync(app_dir, package, previous_hashes=()):
        nonlocal logged
        try:
            return _sync(ap, original, app_dir, package, previous_hashes, log)
        except Exception as exc:
            # A different ZIP cannot resolve a local lock or an ownership conflict.
            job['full_fallback'] = None
            job['cleanup'] = []
            logged = True
            log.error('%s', _sync_failure(exc, ap, _job_location(job)))
            raise
    ap.sync_launcher = sync
    try:
        try:
            return apply(job, log)
        except (AttributeError, NotImplementedError) as exc:
            if not logged:
                job['full_fallback'] = None
                job['cleanup'] = []
                log.error('%s', _sync_failure(exc, ap, _job_location(job)))
            raise
    finally:
        ap.sync_launcher = original


def main():
    spec = importlib.util.spec_from_file_location(
        '_staged_pyappify', Path(__file__).with_name('package_apply.py'))
    ap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ap)
    # Let the pinned main() manage logging, job removal and error reporting.
    ap.run_job = partial(run_job, ap, ap.run_job)
    return ap.main()


if __name__ == '__main__':
    sys.exit(main())
