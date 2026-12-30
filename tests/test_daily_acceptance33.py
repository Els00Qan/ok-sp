"""Offline acceptance checks for one-click Daily failure/recovery boundaries.

Covers the user-visible paths for no game window, a stalled login page, an
unresolved charge, explicit no-spend resume, and a capture source that returns
no frames.  Also pins the opt-in overlay policy and keep-awake lifetime.

No game, desktop, settings, global input, network or real capture is used:
every window/capture/input call is replaced by a local fake or Mock.
"""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import time
import unittest
import zipfile
import json

import numpy as np

import daily
from replay import Journal as UIJournal
import entry
from daily import Daily, Route, wait_observation
from daily_vision import Plan
from diagnostics import build_diagnostics
from screen import CaptureUnavailable, StaleFrame
from task_plan import Journal, command


def run_entry(frames, *, missing_frames=0, stop_after=None, background=True,
              launch=True, valid_path=True, path='', progress=None, step=10):
    """Drive Entry.loop with synthetic frames only.

    One frame is consumed per stop.wait() tick.  Game handles are >=10; 0 is
    the desktop/no-window state.  Capture raises before ``missing_frames``.
    """
    task = entry.Entry()
    task.server_profile = entry.DEFAULT_SERVER
    task.plan = Mock(background=background, launch=launch, monthly_prompt=True,
                     cursor_sync=True)
    if progress is not None:
        task.progress.connect(progress.append)
    tick = [-1]
    limit = len(frames) if stop_after is None else stop_after
    clicks = []
    launches = []
    detected = []

    def advance(_seconds):
        tick[0] += 1
        return tick[0] >= limit

    def state():
        return frames[tick[0]]

    def clock():
        return tick[0] * step + 100

    def game():
        handle = state()[0]
        return handle if handle >= 10 else 0

    def detect(_image, _launcher, _reader):
        cue = state()[1]
        detected.append(cue)
        return cue

    def grab(_handle):
        if tick[0] < missing_frames:
            raise RuntimeError('窗口画面不可用，等待游戏恢复')
        return np.zeros((720, 1280, 3), np.uint8)

    with ExitStack() as stack:
        def stub(name, *args, **kwargs):
            return stack.enter_context(patch('entry.' + name, *args, **kwargs))

        stub('time', monotonic=clock, time=time.time)
        stub('down', return_value=False)
        stub('pressed', return_value=False)
        stub('game_pids', side_effect=lambda: {game()} if game() else set())
        stub('multiple_game_windows', return_value=False)
        stub('sole_current_game', return_value=None)
        stub('locate', side_effect=game)
        stub('game_identity', side_effect=lambda h: (h, h, 100.))
        stub('owner', side_effect=lambda h: (h, h))
        stub('read_only', return_value=False)
        stub('is_game', return_value=True)
        stub('binding', return_value=None)
        stub('game_channel', return_value='')
        stub('launcher_window', side_effect=lambda _path: 0)
        stub('launcher_channel', return_value=None)
        stub('discover', return_value='')
        stub('official', side_effect=lambda candidate: bool(candidate) and valid_path)
        stub('subprocess.Popen', side_effect=lambda *a, **k: launches.append(a))
        stub('w', SimpleNamespace(
            GetForegroundWindow=lambda: 99 if background else game(),
            IsIconic=lambda _h: False,
            IsWindowEnabled=lambda _h: True,
            error=OSError))
        capture = stub('Capture').return_value
        capture.grab.side_effect = grab
        stub('Vision')
        stub('recognize', side_effect=detect)
        stub('click', side_effect=lambda who, point, *a, **k: clicks.append((who[0], point)) or True)
        stub('retry_title', return_value='changed')
        stub('retry_confirm', return_value='changed')
        stub('retry_monthly', return_value='changed')
        stub('wake_login_cursor', return_value=False)
        stub('wake_background_title', return_value=False)
        stub('read_uid', return_value='')
        stack.enter_context(patch.object(task.stop, 'wait', side_effect=advance))
        result = task.loop(path, None)
    return SimpleNamespace(result=result, clicks=clicks, launches=launches,
                           detected=detected)


class NoGameOrStalledEntry(unittest.TestCase):
    def test_no_game_returns_clear_guidance_without_launch_or_click(self):
        for options, wanted in (
                (dict(launch=False), '请先打开游戏，或勾选启动游戏'),
                (dict(launch=True, path=''), '未找到唯一的官方启动器')):
            with self.subTest(options=options):
                progress = []
                out = run_entry([(0, None)], progress=progress, **options)
                self.assertIn(wanted, out.result)
                self.assertEqual((out.detected, out.clicks, out.launches), ([], [], []))
                self.assertIn('正在检查游戏进程和窗口', progress)

    def test_stalled_login_waits_read_only_alerts_once_and_stops_interruptibly(self):
        login = entry.Cue('auth')
        progress = []
        with patch('entry.Entry.login_required') as signal:
            out = run_entry([(10, login)] * 20, stop_after=5, progress=progress)
        self.assertEqual(out.result, entry.STOP)
        self.assertEqual((out.clicks, out.launches), ([], []))
        signal.emit.assert_called_once()
        self.assertIn(entry.AUTH, progress)

    def test_stalled_login_resumes_after_manual_page_change_without_restart(self):
        login = entry.Cue('saved_login')  # unverified saved login: never clicked
        progress = []
        frames = [(10, login)] * 6 + [(10, entry.Cue('world'))] * 12
        with patch('entry.Entry.login_required') as signal:
            out = run_entry(frames, progress=progress)
        self.assertEqual(out.result, entry.READY)
        self.assertEqual((out.clicks, out.launches), ([], []))
        signal.emit.assert_called_once()
        self.assertIn(entry.SAVED_LOGIN, progress)
        self.assertIn('已离开登录页 · 继续识别游戏', progress)

    def test_missing_frames_expire_with_explanation_and_recover_within_grace(self):
        progress = []
        frames = [(10, entry.Cue('world'))] * 80
        out = run_entry(frames, missing_frames=999, progress=progress)
        self.assertEqual((out.result, out.clicks, out.launches), (entry.ENTRY_TIMEOUT, [], []))
        self.assertEqual(out.detected, [])
        self.assertIn('等待有效窗口画面', progress)

        recovered = []
        out = run_entry(frames, missing_frames=20, progress=recovered)
        self.assertEqual((out.result, out.clicks, out.launches), (entry.READY, [], []))
        self.assertIn('等待有效窗口画面', recovered)


class PendingBillBoundary(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def prepare(self, budget=60, identity=(42, 77, 100)):
        journal = Journal(self.folder)
        journal.begin('daily', daily_budget=budget)
        if identity is not None:
            journal.record_daily_identity(identity)
        journal.dispatch()
        ledger = journal.accounts.open(
            'daily', {'energy': budget, 'leisure': 0, 'item': 0})
        return journal, ledger

    def test_pending_charge_blocks_daily_entry_and_duplicate_debit(self):
        journal, ledger = self.prepare()
        ledger.reserve('energy', 30)
        restored = Journal(self.folder)
        self.assertEqual(restored.accounts.pending, ('daily', 'energy', 30))
        self.assertIn('未决扣费', restored.daily_no_spend_problem())
        self.assertEqual(restored.accounts.rows['daily']['spent'], {})

        before = restored.path.read_bytes()
        with self.assertRaisesRegex(RuntimeError, '已有待核对消费'):
            ledger.reserve('energy', 30)
        with self.assertRaisesRegex(ValueError, '请先核对上次消费'):
            restored.accounts.open('daily', {'energy': 60, 'leisure': 0, 'item': 0})
        with self.assertRaisesRegex(ValueError, '请先核对账单'):
            restored.advance()
        self.assertEqual(restored.path.read_bytes(), before)

        job = Daily()
        job.ledger = ledger
        with patch('entry.Entry.loop') as enter_loop, patch('ui_guard.UI_TRACE', new=UIJournal()) as trace:
            with self.assertRaises(daily.roam.ReviewRequired) as caught:
                job.loop('', None)
            self.assertIn('账单待核对', str(caught.exception))
            enter_loop.assert_not_called()
            self.assertEqual([row['result'] for row in trace.snapshot()], ['bill_pending'])

    def test_manual_reconcile_settles_one_bill_exactly_once(self):
        journal, ledger = self.prepare()
        ledger.reserve('energy', 30)
        restored = Journal(self.folder)
        self.assertEqual(restored.accounts.pending, ('daily', 'energy', 30))
        restored.accounts.settle(True)
        settled = Journal(self.folder)
        self.assertIsNone(settled.accounts.pending)
        self.assertEqual(settled.accounts.rows['daily']['spent'], {'energy': 30})
        self.assertEqual(settled.daily_no_spend_problem(), '')
        before = settled.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '没有待核对的账单'):
            settled.accounts.settle(True)
        self.assertEqual(settled.path.read_bytes(), before)


class NoSpendResumeBoundary(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def prepare(self):
        journal = Journal(self.folder)
        journal.begin('daily', daily_budget=60)
        journal.record_daily_identity((42, 77, 100))
        journal.dispatch()
        ledger = journal.accounts.open(
            'daily', {'energy': 60, 'leisure': 0, 'item': 0})
        ledger.reserve('energy', 30)
        ledger.commit('energy', 30)
        return journal, ledger

    def test_resume_is_explicit_and_cannot_spend_or_clear_the_journal(self):
        _journal, _ledger = self.prepare()
        restored = Journal(self.folder)
        self.assertEqual(restored.daily_no_spend_problem(), '')
        self.assertEqual(restored.accounts.rows['daily']['spent'], {'energy': 30})
        caps = dict(restored.accounts.rows['daily']['caps'])
        before = restored.path.read_bytes()

        request = command('-t 1 -e --resume-no-spend'.split())
        self.assertTrue(request.resume_no_spend)
        self.assertEqual((request.task, request.exit, request.budget),
                         ('daily', True, 0))

        with self.assertRaisesRegex(ValueError, '游戏身份与原队列不一致'):
            restored.record_daily_identity((42, 77, 101))
        self.assertEqual(restored.path.read_bytes(), before)

        for options in (dict(budget=30), dict(coffee=True), dict(consumable=True)):
            with self.subTest(options=options):
                job = Daily()
                with patch.object(job, 'start') as start:
                    self.assertFalse(job.begin(Plan(**options), None, None,
                                               resume_identity=(42, 77, 100)))
                    start.assert_not_called()

        job = Daily()
        with patch.object(job, 'start') as start:
            self.assertTrue(job.begin(Plan(budget=0, coffee=False, consumable=False),
                                      None, None, resume_identity=(42, 77, 100)))
            start.assert_called_once()
        self.assertEqual(job.resume_identity, (42, 77, 100))

        # Resuming opens a zero-cap ledger for this attempt: historical caps
        # remain on disk for reporting, but no new charge is authorized.
        check = Journal(self.folder)
        self.assertEqual(check.accounts.rows['daily']['caps'], caps)
        opened = check.accounts.open(
            'daily', {'energy': 0, 'leisure': 0, 'item': 0})
        with self.assertRaisesRegex(RuntimeError, '本轮不允许继续消费'):
            opened.reserve('energy', 30)
        final = Journal(self.folder)
        self.assertIsNone(final.accounts.pending)
        self.assertEqual(final.accounts.rows['daily']['spent'], {'energy': 30})
        self.assertEqual(final.accounts.rows['daily']['caps'], caps)

    def test_legacy_or_interrupted_resume_keeps_reason_and_ledger(self):
        journal = Journal(self.folder)
        journal.begin('daily')
        journal.dispatch()
        ledger = journal.accounts.open(
            'daily', {'energy': 60, 'leisure': 0, 'item': 0})
        ledger.reserve('energy', 30)
        ledger.commit('energy', 30)
        legacy = Journal(self.folder)
        problem = legacy.daily_no_spend_problem()
        self.assertIn('原队列', problem)
        self.assertIn('身份', problem)
        self.assertEqual(legacy.accounts.rows['daily']['spent'], {'energy': 30})

        # A failed/no-frame worker leaves pending/active/marker untouched.
        job = Daily()
        job.plan = Plan(budget=0, coffee=False, consumable=False)
        job.resume_identity = (42, 77, 100)
        before = legacy.path.read_bytes()
        with patch('entry.Entry.loop', return_value=entry.ENTRY_TIMEOUT) as enter_loop:
            with patch('daily.locate') as locate:
                self.assertEqual(job.loop('', None), entry.ENTRY_TIMEOUT)
                locate.assert_not_called()
        enter_loop.assert_called_once()
        self.assertEqual(legacy.path.read_bytes(), before)
        self.assertEqual((legacy.pending, legacy.active), (['daily'], 'daily'))


class NoFrameRouteBoundary(unittest.TestCase):
    def fake_route(self, stop):
        route = SimpleNamespace(
            job=None, stop=stop, h=10, identity=(10, 77),
            stable=Mock(), note=Mock())
        def wait(seconds):
            if stop.wait(seconds):
                stop.set()
                raise RuntimeError('已停止日常')
        route.wait = wait
        return route

    def test_route_frame_bounds_stale_frames_and_releases_attack(self):
        route = Route.__new__(Route)
        route.plan = Plan(background=True)
        route.h = 10
        route.identity = (10, 77)
        route.epoch = 0
        route.cam = Mock()
        route.cam.grab.side_effect = StaleFrame('等待游戏画面变化')
        route.attack = Mock()
        route.note = Mock()
        now = [0.]
        route.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)
        route.valid = Mock(return_value=True)
        with patch('daily.clock', side_effect=lambda: now[0]), \
             patch('daily.w', SimpleNamespace(GetForegroundWindow=lambda: 2)):
            with self.assertRaises(StaleFrame):
                Route.frame(route)
        self.assertEqual(route.note.call_count, 1)
        self.assertIn('等待新画面', route.note.call_args.args[0])
        self.assertGreater(route.attack.release.call_count, 0)
        self.assertGreater(now[0], 6.)
        self.assertLess(now[0], 7.)

    def test_wait_observation_no_frames_is_interruptible_with_guidance(self):
        class Stop:
            def __init__(self, after):
                self.after = after
                self.calls = 0
                self.flag = False
            def is_set(self):
                return self.flag
            def set(self):
                self.flag = True
            def wait(self, seconds):
                self.calls += 1
                if self.calls >= self.after:
                    self.flag = True
                    return True
                return False

        stop = Stop(3)
        route = self.fake_route(stop)
        route.stable.side_effect = CaptureUnavailable('窗口画面不可用，等待游戏恢复')
        with patch('daily.locate', return_value=route.h), \
             patch('daily.owner', return_value=route.identity), \
             patch('daily.read_only', return_value=False), \
             patch('daily.down', return_value=False), \
             patch('daily.hotel_handoff', return_value=None):
            with self.assertRaisesRegex(RuntimeError, '已停止日常'):
                wait_observation(route, lambda _img: 'world',
                                 '未识别到预期页面', 7)
        self.assertTrue(stop.is_set())
        self.assertEqual(route.stable.call_count, 1)
        self.assertEqual(stop.calls, 3)
        self.assertEqual(route.note.call_count, 1)
        message = route.note.call_args.args[0]
        self.assertIn('画面核对暂时卡住', message)
        self.assertIn('3 秒后自动继续并重新识别', message)
        self.assertIn('只读复核', message)

    def test_wait_observation_recovers_after_transient_no_frame(self):
        stop = Mock(is_set=lambda: False, wait=lambda _seconds: False)
        route = self.fake_route(stop)
        route.wait = Mock()
        route.stable.side_effect = [CaptureUnavailable('无帧'), 'world']
        with patch('daily.locate', return_value=route.h), \
             patch('daily.owner', return_value=route.identity), \
             patch('daily.read_only', return_value=False), \
             patch('daily.down', return_value=False), \
             patch('daily.hotel_handoff', return_value=None):
            self.assertEqual(
                wait_observation(route, lambda _img: 'world', '未识别到预期页面', 7),
                'world')
        self.assertEqual(route.stable.call_count, 2)
        self.assertEqual(route.wait.call_count, 15)
        self.assertEqual(route.note.call_count, 1)


class OverlayAndAwakeBoundary(unittest.TestCase):
    def test_overlay_is_default_off_and_hidden_for_unattended_daily(self):
        import task_overlay
        from PySide6.QtCore import Qt
        self.assertFalse(task_overlay.normalize_settings({})['overlay_enabled'])
        base = dict(enabled=True, main_visible=True, assistant_foreground=True)
        self.assertTrue(task_overlay.should_show(**base))
        self.assertFalse(task_overlay.should_show(**dict(base, enabled=False)))
        for flags in (dict(headless=True), dict(managed=True), dict(child_mode=True),
                      dict(executor=True), dict(main_minimized=True),
                      dict(main_visible=False), dict(game_minimized=True),
                      dict(assistant_foreground=False)):
            with self.subTest(flags=flags):
                self.assertFalse(task_overlay.should_show(**dict(base, **flags)))
        passive = task_overlay.overlay_window_flags(False)
        self.assertTrue(passive & Qt.WindowTransparentForInput)
        self.assertTrue(passive & Qt.WindowDoesNotAcceptFocus)
        adjust = task_overlay.overlay_window_flags(True)
        self.assertFalse(adjust & Qt.WindowTransparentForInput)
        self.assertTrue(adjust & Qt.WindowDoesNotAcceptFocus)

    def test_keep_awake_only_for_active_task_and_never_blocks_on_failure(self):
        import app
        import task_awake

        calls = []
        fake_ctypes = SimpleNamespace(windll=SimpleNamespace(kernel32=SimpleNamespace(
            SetThreadExecutionState=lambda flags: calls.append(flags) or 0x80000000)))
        with patch.object(task_awake, 'ctypes', fake_ctypes), \
             patch.object(task_awake, '_default', None), \
             patch.object(task_awake.logging, 'warning'):
            awake = task_awake.TaskAwake()
            self.assertFalse(awake.release())
            self.assertTrue(awake.acquire())
            self.assertTrue(awake.active)
            self.assertTrue(awake.release())
            self.assertFalse(awake.active)
            self.assertEqual(calls, [task_awake.AWAKE_FLAGS, task_awake.RESET_FLAGS])
            self.assertEqual({call_ for call_ in calls},
                             {task_awake.AWAKE_FLAGS, task_awake.RESET_FLAGS})

            broken_ctypes = SimpleNamespace(windll=SimpleNamespace(kernel32=SimpleNamespace(
                SetThreadExecutionState=lambda flags: 0)))
            with patch.object(task_awake, 'ctypes', broken_ctypes):
                self.assertFalse(awake.acquire())
                self.assertFalse(awake.active)
            self.assertTrue(awake.acquire())

        def panel(**values):
            state = SimpleNamespace(
                running=False, entering=False, brewing=False, hotel_active=False,
                _game_boot=None, child_control=SimpleNamespace(active=False),
                suite=SimpleNamespace(running=False,
                                      patrol=SimpleNamespace(active=False)),
                worker=SimpleNamespace(preparing=False, live=False,
                                       inventory_scanning=False))
            from types import MethodType
            state.task_running = MethodType(app.Panel.task_running, state)
            state.sync_task_awake = MethodType(app.Panel.sync_task_awake, state)
            for key, value in values.items():
                setattr(state, key, value)
            return state

        with patch.object(app.task_awake, 'update', return_value=True) as update:
            idle = panel()
            self.assertFalse(idle.task_running())
            idle.sync_task_awake()
            self.assertEqual(update.call_args.args, (False,))
            running = panel(entering=True)
            self.assertTrue(running.task_running())
            running.sync_task_awake()
            self.assertEqual(update.call_args.args, (True,))
            running.entering = False
            running.sync_task_awake()
            self.assertEqual(update.call_args.args, (False,))


class DiagnosticsBoundary(unittest.TestCase):
    @patch('ui_guard.UI_TRACE', new_callable=UIJournal)
    def test_daily_entry_diagnostics_export_only_fixed_phases(self, trace):
        job = Daily()
        message = '登录未完成，UID 123456789，Alice'
        with patch('entry.Entry.loop', return_value=message), patch('daily.locate') as locate:
            self.assertEqual(job.loop('', None), message)
            locate.assert_not_called()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = build_diagnostics(root / 'daily.zip', logs_dir=root / 'logs',
                                     cfg={}, state={}, health={}, version='acceptance')
            with zipfile.ZipFile(path) as archive:
                rows = json.loads(archive.read('manifest.json'))['ui_trace']
            self.assertEqual([(r['task'], r['step'], r['result']) for r in rows],
                             [('daily', 'phase', 'entry'), ('daily', 'phase', 'entry_incomplete')])
            self.assertNotIn('123456789', json.dumps(rows))
            self.assertNotIn('Alice', json.dumps(rows))

    def test_no_frame_diagnostics_are_explainable_and_redacted(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        logs = root / 'runtime'
        logs.mkdir()
        (logs / 'assistant.log').write_text(
            '等待有效窗口画面 D:\\Users\\Alice\\ok-sp\n', encoding='utf8')
        destination = root / 'diagnostics.zip'
        path = build_diagnostics(
            destination,
            logs_dir=logs,
            cfg={'launcher_path': 'D:\\Games\\SilverPalace\\Launcher.exe'},
            state={'status': '等待有效窗口画面 · 0 帧',
                   'path': 'D:\\Users\\Alice\\ok-sp'},
            health={'frames': 0, 'rejected': {'no_frame': 1},
                    'last_frame_at': 0, 'backend': 'WGC'},
            version='acceptance')
        self.assertEqual(path, destination)
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            self.assertFalse(any(name.endswith(('.png', '.jpg')) for name in names))
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['capture']['frames'], 0)
            self.assertEqual(manifest['capture']['rejected']['no_frame'], 1)
            self.assertIn('等待有效窗口画面', manifest['state']['status'])
            self.assertNotIn('Alice', json.dumps(manifest, ensure_ascii=False))
            config = json.loads(archive.read('config-redacted.json'))
            self.assertEqual(config['launcher_path'], '<redacted>')
            self.assertIn('No screenshots', archive.read('README.txt').decode('utf8'))


if __name__ == '__main__':
    unittest.main()
