import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
TESTS = ROOT / 'tests'
for p in (str(SRC), str(TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import daily
import entry
from entry import Cue
import test_entry


class RetryUidRemediationTests(unittest.TestCase):
    def replay(self, *args, **kwargs):
        return test_entry.TestEntry.replay(self, *args, **kwargs)

    def test_retry_uid_dismisses_resume_menu_and_recovers_on_matching_uid(self):
        dismissals = []

        def fake_dismiss(identity, stop, valid, background=False):
            dismissals.append((identity, background))
            return True

        # Miss 1 (tick 0, resume, uid='') -> pause without ESC.
        # Miss 2 (after 3s pause, resume, uid='') -> calls dismiss_resume_menu once, pauses.
        # Subsequent ticks see world + two matching UID reads -> returns READY.
        frames = (
            [(10, Cue('resume', stage='menu'))] * 6
            + [(10, Cue('world'))] * 10
        )
        uids = ['', ''] + ['1000012345'] * 20
        progress = []
        with patch.object(entry, 'dismiss_resume_menu', side_effect=fake_dismiss):
            result, events, launches = self.replay(
                frames,
                uid=uids,
                step=1.3,
                background=True,
                launch=False,
                monthly=False,
                retry_game=(10, 10, 100.),
                retry_uid='1000012345',
                progress=progress,
            )

        self.assertEqual(result, entry.READY)
        self.assertEqual(events, [])
        self.assertEqual(launches, 0)
        self.assertEqual(len(dismissals), 1)
        self.assertEqual(dismissals[0], ((10, 10), True))
        self.assertTrue(
            any('当前界面未显示 UID，已尝试返回大世界后核对原账号' in msg for msg in progress),
            progress,
        )

    def test_retry_uid_caps_misses_and_stops_cleanly(self):
        dismissals = []

        def fake_dismiss(identity, stop, valid, background=False):
            dismissals.append((identity, background))
            return True

        frames = [(10, Cue('resume', stage='menu'))] * 40
        with patch.object(entry, 'dismiss_resume_menu', side_effect=fake_dismiss):
            result, events, launches = self.replay(
                frames,
                uid='',
                step=2.5,
                background=True,
                launch=False,
                retry_game=(10, 10, 100.),
                retry_uid='1000012345',
            )

        self.assertEqual(result, '重试期间未能核对原账号 UID，请回到显示 UID 的大世界后重试')
        self.assertEqual(events, [])
        self.assertEqual(launches, 0)
        self.assertEqual(len(dismissals), entry.RETRY_UID_ESC_LIMIT)

    def test_retry_uid_never_dismisses_on_world_or_conflicting_uid(self):
        dismissals = []

        def fake_dismiss(identity, stop, valid, background=False):
            dismissals.append(identity)
            return True

        # On world with missing UID: never sends ESC, stops cleanly at cap.
        world_frames = [(10, Cue('world'))] * 40
        with patch.object(entry, 'dismiss_resume_menu', side_effect=fake_dismiss):
            result, _, _ = self.replay(
                world_frames,
                uid='',
                step=2.5,
                background=True,
                launch=False,
                retry_game=(10, 10, 100.),
                retry_uid='1000012345',
            )
        self.assertEqual(result, '重试期间未能核对原账号 UID，请回到显示 UID 的大世界后重试')
        self.assertEqual(dismissals, [])

        # On resume with conflicting UID: immediately aborts without sending ESC.
        conflict_frames = [(10, Cue('resume', stage='menu'))] * 6
        with patch.object(entry, 'dismiss_resume_menu', side_effect=fake_dismiss):
            result, _, _ = self.replay(
                conflict_frames,
                uid='9999999999',
                step=1.3,
                background=True,
                launch=False,
                retry_game=(10, 10, 100.),
                retry_uid='1000012345',
            )
        self.assertEqual(result, '重试期间账号已变化，未继续任务')
        self.assertEqual(dismissals, [])

    def test_retry_uid_never_dismisses_on_non_submenu_resume_stages(self):
        for stage in ('battle', 'loot', 'weekly_loot', 'claim', 'result', 'party', 'got', ''):
            with self.subTest(stage=stage):
                dismissals = []
                frames = [(10, Cue('resume', stage=stage))] * 40
                with patch.object(entry, 'dismiss_resume_menu', side_effect=lambda *a, **k: dismissals.append(a) or True):
                    result, _, _ = self.replay(
                        frames,
                        uid='',
                        step=2.5,
                        background=True,
                        launch=False,
                        retry_game=(10, 10, 100.),
                        retry_uid='1000012345',
                    )
                self.assertEqual(result, '重试期间未能核对原账号 UID，请回到显示 UID 的大世界后重试')
                self.assertEqual(dismissals, [])


class DailyClickRetryTests(unittest.TestCase):
    def _make_daily(self, *, stamp=100.0):
        d = daily.Route.__new__(daily.Route)
        d.h = 10
        d.run_identity = (10, 10, 100.)
        d.shape = (720, 1280)
        d.stamp = stamp
        d.epoch = 1
        d.stop = threading.Event()
        d.plan = SimpleNamespace(
            group='日常',
            background=True,
            cursor_sync=True,
            mouse_guard=True,
        )
        d.cam = SimpleNamespace(method='WGC')
        d.book = SimpleNamespace(pending=False, weekly_trial=False, rematch_pending=False)
        d.valid = Mock(return_value=True)
        d.wait = Mock()
        d.note = Mock()
        d.progress = SimpleNamespace(emit=Mock())
        return d

    def test_click_not_sent_before_press_retries_in_place_and_succeeds(self):
        d = self._make_daily(stamp=100.0)
        calls = []

        def fake_bg_input(h, move, seen, cfg, allowed, shape):
            calls.append(cfg['attempt'])
            return len(calls) == 3

        with patch.object(daily, 'background_input', side_effect=fake_bg_input), \
             patch.object(daily, 'read_only', return_value=False), \
             patch.object(daily, 'clock', return_value=100.05), \
             patch.object(daily, 'hotel_handoff', return_value=None), \
             patch.object(daily, 'note_gesture'), \
             patch.object(daily, 'trace_ui'), \
             patch.object(daily.w, 'GetForegroundWindow', return_value=999), \
             patch.object(daily.w, 'ClientToScreen', return_value=(100, 100)), \
             patch.object(daily.w, 'WindowFromPoint', return_value=999):
            d.send('click', (244, 160), delay=0, retry_not_sent=True)

        self.assertEqual(len(calls), 3)
        self.assertEqual(d.wait.call_count, 2)
        self.assertEqual(len({id(a) for a in calls}), 3)

    def test_click_does_not_retry_by_default_or_inside_ui_operation(self):
        # Default send('click', ...) (e.g. claim/payment) never retries locally.
        d = self._make_daily(stamp=100.0)
        calls = []
        with patch.object(daily, 'background_input', side_effect=lambda *a: calls.append(1) or False), \
             patch.object(daily, 'read_only', return_value=False), \
             patch.object(daily, 'clock', return_value=100.05), \
             patch.object(daily, 'hotel_handoff', return_value=None), \
             patch.object(daily, 'note_gesture'), \
             patch.object(daily, 'trace_ui'), \
             patch.object(daily.w, 'GetForegroundWindow', return_value=999), \
             patch.object(daily.w, 'ClientToScreen', return_value=(100, 100)), \
             patch.object(daily.w, 'WindowFromPoint', return_value=999):
            with self.assertRaises(RuntimeError):
                d.send('click', (754, 510), delay=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(d.wait.call_count, 0)

        # Even with retry_not_sent=True, an active UiOperation gesture blocks retries.
        d2 = self._make_daily(stamp=100.0)
        calls2 = []
        with patch.object(daily, 'background_input', side_effect=lambda *a: calls2.append(1) or False), \
             patch.object(daily, 'read_only', return_value=False), \
             patch.object(daily, 'clock', return_value=100.05), \
             patch.object(daily, 'hotel_handoff', return_value=None), \
             patch.object(daily, 'note_gesture'), \
             patch.object(daily, 'trace_ui'), \
             patch.object(daily.w, 'GetForegroundWindow', return_value=999), \
             patch.object(daily.w, 'ClientToScreen', return_value=(100, 100)), \
             patch.object(daily.w, 'WindowFromPoint', return_value=999):
            with daily.UiOperation('daily', 'claim', 'payment_verified', True) as op:
                with self.assertRaises(RuntimeError):
                    with op.gesture():
                        d2.send('click', (754, 510), delay=0, retry_not_sent=True)
        self.assertEqual(len(calls2), 1)
        self.assertEqual(d2.wait.call_count, 0)

    def test_click_does_not_retry_when_pressed_switched_or_stale(self):
        for flag_name in ('pressed', 'switched', 'cursor_wait_timeout', 'cursor_moved'):
            with self.subTest(flag=flag_name):
                d = self._make_daily(stamp=100.0)
                calls = []

                def fake_bg_input(h, move, seen, cfg, allowed, shape, _flag=flag_name):
                    calls.append(1)
                    setattr(cfg['attempt'], _flag, True)
                    return False

                with patch.object(daily, 'background_input', side_effect=fake_bg_input), \
                     patch.object(daily, 'read_only', return_value=False), \
                     patch.object(daily, 'clock', return_value=100.05), \
                     patch.object(daily, 'hotel_handoff', return_value=None), \
                     patch.object(daily, 'note_gesture'), \
                     patch.object(daily, 'trace_ui'), \
                     patch.object(daily.w, 'GetForegroundWindow', return_value=999), \
                     patch.object(daily.w, 'ClientToScreen', return_value=(100, 100)), \
                     patch.object(daily.w, 'WindowFromPoint', return_value=999):
                    with self.assertRaises(RuntimeError):
                        d.send('click', (244, 160), delay=0, retry_not_sent=True)

                self.assertEqual(len(calls), 1)
                self.assertEqual(d.wait.call_count, 0)

        # Stale frame: never sends and never retries.
        d = self._make_daily(stamp=100.0)
        bg_mock = Mock(return_value=False)
        with patch.object(daily, 'background_input', bg_mock), \
             patch.object(daily, 'read_only', return_value=False), \
             patch.object(daily, 'clock', return_value=102.0), \
             patch.object(daily, 'hotel_handoff', return_value=None), \
             patch.object(daily, 'note_gesture'), \
             patch.object(daily, 'trace_ui'), \
             patch.object(daily.w, 'GetForegroundWindow', return_value=999):
            with self.assertRaises(RuntimeError):
                d.send('click', (244, 160), delay=0, retry_not_sent=True)

        bg_mock.assert_not_called()
        self.assertEqual(d.wait.call_count, 0)


class DismissResumeMenuTests(unittest.TestCase):
    def _patch_env(
        self,
        *,
        fg=999,
        iconic=False,
        enabled=True,
        is_window=True,
        post_side_effect=None,
    ):
        post_calls = []

        def fake_post(h, msg, wp, lp):
            if isinstance(post_side_effect, BaseException):
                raise post_side_effect
            if post_side_effect is not None:
                return post_side_effect(h, msg, wp, lp)
            post_calls.append((h, msg, wp, lp))
            return 1

        w_stub = SimpleNamespace(
            GetForegroundWindow=Mock(return_value=fg),
            IsIconic=Mock(return_value=iconic),
            IsWindowEnabled=Mock(return_value=enabled),
            IsWindow=Mock(return_value=is_window),
            PostMessage=Mock(side_effect=fake_post),
            error=OSError,
        )
        return w_stub, post_calls

    def test_background_posts_escape_keydown_and_keyup(self):
        w_stub, post_calls = self._patch_env(fg=999)
        stop = threading.Event()
        send_mock = Mock()
        with patch.object(entry, 'w', w_stub), \
             patch.object(entry, 'owner', return_value=(10, 10)), \
             patch.object(entry, 'read_only', return_value=False), \
             patch.object(entry, 'down', return_value=False), \
             patch.object(entry, 'pressed', return_value=False), \
             patch.object(entry, 'send', send_mock), \
             patch.object(stop, 'wait', return_value=False):
            ok = entry.dismiss_resume_menu((10, 10), stop, lambda h: True, background=True)

        self.assertTrue(ok)
        send_mock.assert_not_called()
        self.assertEqual(
            post_calls,
            [
                (10, entry.wc.WM_KEYDOWN, entry.wc.VK_ESCAPE, (1 << 16) | 1),
                (10, entry.wc.WM_KEYUP, entry.wc.VK_ESCAPE, (1 << 31) | (1 << 30) | (1 << 16) | 1),
            ],
        )

    def test_background_skips_keyup_if_owner_changed_during_hold(self):
        w_stub, post_calls = self._patch_env(fg=999)
        stop = threading.Event()
        owners = iter([(10, 10), (10, 99)])
        with patch.object(entry, 'w', w_stub), \
             patch.object(entry, 'owner', side_effect=lambda h: next(owners)), \
             patch.object(entry, 'read_only', return_value=False), \
             patch.object(entry, 'down', return_value=False), \
             patch.object(entry, 'pressed', return_value=False), \
             patch.object(stop, 'wait', return_value=False):
            ok = entry.dismiss_resume_menu((10, 10), stop, lambda h: True, background=True)

        self.assertTrue(ok)
        self.assertEqual(
            post_calls,
            [(10, entry.wc.WM_KEYDOWN, entry.wc.VK_ESCAPE, (1 << 16) | 1)],
        )

    def test_background_guards_block_unsafe_states(self):
        cases = [
            ('foreground_mismatch', dict(fg=10), {}),
            ('minimized', dict(iconic=True), {}),
            ('disabled', dict(enabled=False), {}),
            ('read_only', dict(), {'ro': True}),
            ('hotkey_down', dict(), {'hotkey': True}),
            ('stop_set', dict(), {'stopped': True}),
            ('invalid_window', dict(), {'valid': False}),
            ('post_oserror', dict(post_side_effect=OSError('denied')), {}),
        ]
        for name, env_kw, extra in cases:
            with self.subTest(case=name):
                w_stub, post_calls = self._patch_env(**env_kw)
                stop = threading.Event()
                if extra.get('stopped'):
                    stop.set()
                with patch.object(entry, 'w', w_stub), \
                     patch.object(entry, 'owner', return_value=(10, 10)), \
                     patch.object(entry, 'read_only', return_value=extra.get('ro', False)), \
                     patch.object(entry, 'down', return_value=extra.get('hotkey', False)), \
                     patch.object(entry, 'pressed', return_value=False), \
                     patch.object(stop, 'wait', return_value=False):
                    ok = entry.dismiss_resume_menu(
                        (10, 10),
                        stop,
                        lambda h: extra.get('valid', True),
                        background=True,
                    )
                self.assertFalse(ok)
                self.assertEqual(post_calls, [])

    def test_foreground_sends_menu_key_down_and_up(self):
        w_stub, post_calls = self._patch_env(fg=10)
        stop = threading.Event()
        send_calls = []
        with patch.object(entry, 'w', w_stub), \
             patch.object(entry, 'owner', return_value=(10, 10)), \
             patch.object(entry, 'read_only', return_value=False), \
             patch.object(entry, 'down', return_value=False), \
             patch.object(entry, 'pressed', return_value=False), \
             patch.object(entry, 'send', side_effect=lambda k, up: send_calls.append((k, up))), \
             patch.object(stop, 'wait', return_value=False):
            ok = entry.dismiss_resume_menu((10, 10), stop, lambda h: True, background=False)

        self.assertTrue(ok)
        self.assertEqual(post_calls, [])
        self.assertEqual(send_calls, [('menu', False), ('menu', True)])


if __name__ == '__main__':
    unittest.main()
