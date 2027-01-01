"""Offline QA81 regression tests for #76 (child title wake) and #67 (foreground monthly retry).

No live game, physical input, network, or live managed session.
"""
from contextlib import ExitStack
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import entry
from entry import Cue, Viewport
from server_profile import ServerProfile
from tests import test_entry
from tests.test_entry_asia63 import BADGE, MENU, START


GLOBAL = ServerProfile('global', 'Asia')
HINT = entry.classify(MENU + BADGE, international=True)
CAPTION = entry.classify(MENU + BADGE + START, international=True)


class _DummyStop:
    def __init__(self, triggered=False):
        self.triggered = triggered

    def is_set(self):
        return self.triggered

    def wait(self, _seconds):
        return self.triggered


class TestChildTitleWake76(TestCase):
    def test_child_title_cursor_distinguishes_no_desktop_visible_hidden_and_input_blocked(self):
        layout = Viewport(720, 1280)
        client = (10, 10, 100.)
        goal = (743, 559)

        def run_case(*, child=True, cursor_info=(1, 1, (20, 20)), last_input=123,
                     retry_input=123, foreground=99, win_at_goal=10, rect=(0, 0, 1280, 720),
                     ro=False, iconic=False, enabled=True, is_pressed=False, hotkey=False,
                     until=105., now=100., stop=False, after_cursor=None, after_input=None):
            pos = [cursor_info[2] if isinstance(cursor_info, tuple) and len(cursor_info) == 3 else (0, 0)]
            cursor_calls = [0]
            input_calls = [0]
            set_pos_calls = []
            move_calls = []

            def get_cursor_info():
                cursor_calls[0] += 1
                if after_cursor is not None and cursor_calls[0] >= 2:
                    return after_cursor
                return cursor_info

            def get_last_input():
                input_calls[0] += 1
                if after_input is not None and input_calls[0] >= 2:
                    return after_input
                return last_input

            def set_cursor_pos(pt):
                set_pos_calls.append(pt)
                pos[0] = pt

            def mouse_event(*args):
                move_calls.append(args)
                if args[0] == entry.wc.MOUSEEVENTF_MOVE:
                    pos[0] = (pos[0][0] + args[1], pos[0][1] + args[2])

            fake_w = Mock(
                GetCursorInfo=Mock(side_effect=get_cursor_info),
                GetCursorPos=Mock(side_effect=lambda: pos[0]),
                GetForegroundWindow=Mock(return_value=foreground),
                IsIconic=Mock(return_value=iconic),
                IsWindowEnabled=Mock(return_value=enabled),
                GetClientRect=Mock(return_value=rect),
                ClientToScreen=Mock(return_value=goal),
                WindowFromPoint=Mock(side_effect=lambda pt: win_at_goal if pt == goal else 99),
                SetForegroundWindow=Mock(),
            )
            fake_api = Mock(
                GetLastInputInfo=Mock(side_effect=get_last_input),
                SetCursorPos=Mock(side_effect=set_cursor_pos),
                mouse_event=Mock(side_effect=mouse_event),
            )
            with (patch('managed_session.active_child_session', return_value=child),
                  patch('entry.w', fake_w),
                  patch('entry.win32api', fake_api),
                  patch('entry.is_game', return_value=True),
                  patch('entry.locate', return_value=10),
                  patch('entry.game_identity', return_value=client),
                  patch('entry.read_only', return_value=ro),
                  patch('entry.pressed', return_value=is_pressed),
                  patch('entry.down', return_value=hotkey),
                  patch('entry.time.monotonic', return_value=now)):
                status = entry.wake_child_title_cursor(
                    client, layout, _DummyStop(stop), until=until, retry_input=retry_input
                )
            fake_w.SetForegroundWindow.assert_not_called()
            return status, set_pos_calls, move_calls

        # 1. Main desktop / headless -> no_desktop, zero physical cursor input.
        for kwargs in (
            dict(child=False),
            dict(cursor_info=Mock()),
            dict(last_input=None),
        ):
            status, set_pos, moves = run_case(**kwargs)
            self.assertEqual(status, 'no_desktop', kwargs)
            self.assertEqual(set_pos, [])
            self.assertEqual(moves, [])

        # 2. Visible cursor in isolated child desktop -> sent_visible + restore + no focus steal.
        status, set_pos, moves = run_case(cursor_info=(1, 1, (20, 20)))
        self.assertEqual(status, 'sent_visible')
        self.assertEqual(set_pos, [goal, (20, 20)])
        self.assertEqual(moves, [(entry.wc.MOUSEEVENTF_MOVE, 3, 0, 0, 0)])

        # 3. Hidden cursor in isolated child desktop -> sent_hidden + restore.
        status, set_pos, moves = run_case(cursor_info=(0, 0, (20, 20)))
        self.assertEqual(status, 'sent_hidden')
        self.assertEqual(set_pos, [goal, (20, 20)])
        self.assertEqual(moves, [(entry.wc.MOUSEEVENTF_MOVE, 3, 0, 0, 0)])

        # 4. Input blocked conditions -> input_blocked, zero mouse_event.
        for kwargs in (
            dict(cursor_info=(2, 1, (20, 20))),
            dict(ro=True),
            dict(win_at_goal=99),
            dict(retry_input=999),
            dict(is_pressed=True),
            dict(hotkey=True),
            dict(foreground=10),
            dict(enabled=False),
            dict(iconic=True),
            dict(until=99.),
            dict(rect=(0, 0, 1920, 1080)),
            dict(after_cursor=(1, 1, (25, 25))),
            dict(after_input=124),
            dict(stop=True),
        ):
            status, _, moves = run_case(**kwargs)
            self.assertEqual(status, 'input_blocked', kwargs)
            self.assertEqual(moves, [], kwargs)

    def test_foreground_child_visible_cursor_outside_window_isolated_from_main_desktop(self):
        layout = Viewport(720, 1280)
        goal = (743, 559)

        for child, win_at_goal, expected in (
            (False, 10, False),  # Main desktop must never warp cursor from outside the game.
            (True, 99, False),   # Covered target inside child desktop must not warp.
            (True, 10, True),    # Isolated child desktop with uncovered target nudges and restores.
        ):
            pos = [(20, 20)]
            set_pos = []
            moves = []

            def set_cursor(pt):
                set_pos.append(pt)
                pos[0] = pt

            def nudge(*args):
                moves.append(args)
                pos[0] = (pos[0][0] + args[1], pos[0][1] + args[2])

            fake_w = Mock(
                GetCursorInfo=Mock(return_value=(1, 1, (20, 20))),
                GetCursorPos=Mock(side_effect=lambda: pos[0]),
                GetForegroundWindow=Mock(return_value=10),
                IsIconic=Mock(return_value=False),
                IsWindowEnabled=Mock(return_value=True),
                GetClientRect=Mock(return_value=(0, 0, 1280, 720)),
                ClientToScreen=Mock(return_value=goal),
                WindowFromPoint=Mock(side_effect=lambda pt: win_at_goal if pt == goal else 99),
            )
            fake_api = Mock(
                GetLastInputInfo=Mock(return_value=123),
                SetCursorPos=Mock(side_effect=set_cursor),
                mouse_event=Mock(side_effect=nudge),
            )
            with (patch('managed_session.active_child_session', return_value=child),
                  patch('entry.w', fake_w),
                  patch('entry.win32api', fake_api),
                  patch('entry.is_game', return_value=True),
                  patch('entry.owner', return_value=(10, 10)),
                  patch('entry.read_only', return_value=False),
                  patch('entry.pressed', return_value=False),
                  patch('entry.down', return_value=False),
                  patch('entry.time.monotonic', return_value=100.)):
                result = entry.wake_login_cursor(
                    (10, 10), _DummyStop(), allow_visible=True, until=105., child_layout=layout
                )
            self.assertIs(result, expected)
            if expected:
                self.assertEqual(set_pos, [goal, (20, 20)])
                self.assertEqual(moves, [(entry.wc.MOUSEEVENTF_MOVE, 3, 0, 0, 0)])
            else:
                self.assertEqual(set_pos, [])
                self.assertEqual(moves, [])

    def test_cn_child_only_nudges_after_full_menu_logo_and_no_input(self):
        hint = entry.classify(test_entry.CN_LOGO)
        caption = entry.classify(test_entry.CN_LOGO + [('CLICK TO START', 640, 509)])
        self.assertTrue(hint.missing_caption)
        for count in (0, 1, 2):
            with (self.subTest(count=count),
                  patch('managed_session.active_child_session', return_value=True),
                  patch('entry.pressed', return_value=False),
                  patch('entry.win32api.GetLastInputInfo', return_value=100),
                  patch('entry.wake_background_title', return_value=True) as post,
                  patch('entry.wake_child_title_cursor', return_value='sent_visible') as nudge,
                  patch('entry._retry_background', side_effect=AssertionError('no blind click'))):
                frames=[(10,hint)]*14+[(10,caption)]*count
                _, clicks, _=test_entry.TestEntry().replay(frames,background=True,channel=entry.LAUNCHER,step=1)
                post.assert_called_once()
                nudge.assert_called_once()
                self.assertEqual(clicks, [(10,caption.point)] if count==2 else [])

    def test_cn_child_user_input_or_weak_hint_cancels_nudge(self):
        hint = entry.classify(test_entry.CN_LOGO)
        for interrupted in (False,True):
            frames=[(10,hint)]*8
            if interrupted:frames[3]=(10,entry.Cue('idle',stage='title_hint'))
            with (patch('managed_session.active_child_session',return_value=True),
                  patch('entry.pressed',return_value=False),
                  patch('entry.win32api.GetLastInputInfo',
                        side_effect=lambda:100 if interrupted or entry.time.monotonic()<103 else 101),
                  patch('entry.wake_background_title',return_value=True),
                  patch('entry.wake_child_title_cursor') as nudge):
                _, clicks, _=test_entry.TestEntry().replay(frames,background=True,channel=entry.LAUNCHER,step=1)
                nudge.assert_not_called()
                self.assertFalse(clicks)

    def test_child_title_loop_wakes_once_without_focus_and_rechecks_caption(self):
        def run_loop(cues, *, child=True, change_input_at=None):
            bg_moves = []
            cursor_wakes = []
            last_input = [123]

            def post(client, layout, stop, *, foreground=False, until=None, retry_input=None):
                bg_moves.append((entry.time.monotonic(), foreground, retry_input))
                return True

            def child_cursor(client, layout, stop, *, until=None, retry_input=None, mouse_guard=False):
                cursor_wakes.append((entry.time.monotonic(), retry_input))
                return 'sent_visible'

            def detect(task, img, launcher, reader):
                if change_input_at is not None and entry.time.monotonic() >= change_input_at:
                    last_input[0] = 456
                return entry.recognize(img, launcher, reader)

            with (patch('managed_session.active_child_session', return_value=child),
                  patch('entry.win32api.GetLastInputInfo', side_effect=lambda: last_input[0]),
                  patch.object(entry.Entry, 'detect', detect),
                  patch('entry.wake_background_title', side_effect=post),
                  patch('entry.wake_child_title_cursor', side_effect=child_cursor),
                  patch('entry.wake_login_cursor', return_value=False) as fg_wake):
                result, clicks, _ = test_entry.TestEntry().replay(
                    [(10, cue) for cue in cues],
                    profile=GLOBAL,
                    background=True,
                    channel=entry.GLOBAL_LAUNCHER,
                    step=1.0,
                )
            fg_wake.assert_not_called()
            return result, clicks, bg_moves, cursor_wakes

        # Child session: local move at t=101, delayed local move at t=104,
        # single child cursor wake at t=107; single CAPTION frame must NOT click.
        _, clicks, bg_moves, cursor_wakes = run_loop([HINT] * 8 + [CAPTION])
        self.assertEqual(bg_moves, [(101., False, None), (104., False, 123)])
        self.assertEqual(cursor_wakes, [(107., 123)])
        self.assertEqual(clicks, [])

        # Two fresh CAPTION frames after the child cursor wake allow clicking START GAME.
        _, clicks, _, cursor_wakes = run_loop([HINT] * 8 + [CAPTION, CAPTION])
        self.assertEqual(cursor_wakes, [(107., 123)])
        self.assertEqual(clicks, [(10, CAPTION.point)])

        # Main desktop (child=False): never arms or invokes child cursor wake.
        _, _, bg_moves, cursor_wakes = run_loop([HINT] * 10, child=False)
        self.assertEqual(bg_moves, [(101., False, None)])
        self.assertEqual(cursor_wakes, [])

        # User input before t=107 cancels the pending child cursor wake.
        _, _, _, cursor_wakes = run_loop([HINT] * 10, change_input_at=105.)
        self.assertEqual(cursor_wakes, [])


class TestForegroundMonthly67(TestCase):
    def test_retry_monthly_foreground_unit_guards(self):
        layout = Viewport(1080, 1920)
        card = Cue('monthly', (640, 565), '28')

        def run_case(*, fg=10, rect=(0, 0, 1920, 1080), stamp=500, idle_input=500,
                     after_stamp=None, cursor=(960, 540), after_cursor=None,
                     is_pressed=False, hotkey=False, ro=False, iconic=False, enabled=True,
                     refresh_ok=True, click_ok=True, cue=card):
            stamp_calls = [0]
            pos_calls = [0]

            def get_stamp():
                stamp_calls[0] += 1
                if after_stamp is not None and stamp_calls[0] >= 2:
                    return after_stamp
                return stamp

            def get_pos():
                pos_calls[0] += 1
                if after_cursor is not None and pos_calls[0] >= 2:
                    return after_cursor
                return cursor

            fake_w = Mock(
                GetForegroundWindow=Mock(return_value=fg),
                IsIconic=Mock(return_value=iconic),
                IsWindowEnabled=Mock(return_value=enabled),
                GetClientRect=Mock(return_value=rect),
                GetCursorPos=Mock(side_effect=get_pos),
            )
            fake_api = Mock(GetLastInputInfo=Mock(side_effect=get_stamp))
            with (patch('entry.w', fake_w),
                  patch('entry.win32api', fake_api),
                  patch('entry.is_game', return_value=True),
                  patch('entry.owner', return_value=(10, 10)),
                  patch('entry.locate', return_value=10),
                  patch('entry.read_only', return_value=ro),
                  patch('entry.pressed', return_value=is_pressed),
                  patch('entry.down', return_value=hotkey),
                  patch('entry.click', return_value=click_ok) as do_click):
                result = entry.retry_monthly_foreground(
                    (10, 10), cue, layout, _DummyStop(), lambda: refresh_ok, idle_input=idle_input
                )
            return result, do_click.call_count

        self.assertEqual(run_case(), ('sent', 1))

        for kwargs in (
            dict(fg=99),
            dict(rect=(0, 0, 1280, 720)),
            dict(stamp=501),
            dict(after_stamp=501),
            dict(after_cursor=(965, 540)),
            dict(is_pressed=True),
            dict(hotkey=True),
            dict(ro=True),
            dict(iconic=True),
            dict(enabled=False),
            dict(refresh_ok=False),
            dict(cue=Cue('monthly', (640, 565), '')),
            dict(cue=Cue('reward', (640, 667))),
        ):
            result, count = run_case(**kwargs)
            self.assertEqual((result, count), ('changed', 0), kwargs)

    def _replay_fg_1080p(self, sequence, *, uid='1000000001', step=1.0, input_stamp=500,
                         fg_window=10, change_stamp_at=None, lose_focus_at=None, ledger_dir=None):
        clicks = []
        retries = []
        stamp_box = [input_stamp]
        tick = [-1]

        def clock():
            return tick[0] * step + 100.

        def get_stamp():
            if change_stamp_at is not None and clock() >= change_stamp_at:
                stamp_box[0] = input_stamp + 1
            return stamp_box[0]

        def get_fg():
            if lose_focus_at is not None and clock() >= lose_focus_at:
                return 99
            return fg_window

        def fg_retry(identity, cue, layout, stop, refresh, *, mouse_guard=False, idle_input=None, valid=None):
            retries.append((clock(), cue.kind, cue.monthly_days, idle_input))
            if not refresh():
                return 'changed'
            clicks.append((identity[0], cue.point))
            return 'sent'

        task = entry.Entry()
        task.plan = Mock(background=False, launch=True, monthly_prompt=True, running_game_only=False)

        def advance(_):
            tick[0] += 1
            return tick[0] >= len(sequence)

        def state():
            return sequence[tick[0]]

        with ExitStack() as stack:
            def stub(name, **kwargs):
                return stack.enter_context(patch('entry.' + name, **kwargs))

            if ledger_dir is None:
                ledger_dir = stack.enter_context(tempfile.TemporaryDirectory())
            stack.enter_context(patch.object(entry.monthly_ledger, 'ACCOUNTS', Path(ledger_dir)))
            stub('time', monotonic=clock, time=entry.monthly_ledger.time.time)
            if isinstance(uid, list):
                stub('read_uid', side_effect=uid)
            else:
                stub('read_uid', return_value=uid)
            stub('down', return_value=False)
            stub('pressed', return_value=False)
            stub('game_channel', return_value=None)
            stub('subprocess.Popen', side_effect=AssertionError('unexpected launch'))
            stub('game_pids', return_value={10})
            stub('multiple_game_windows', return_value=False)
            stub('locate', side_effect=lambda: state()[0])
            stub('game_identity', side_effect=lambda h: (h, h, 100.))
            stub('is_game', return_value=True)
            stub('owner', side_effect=lambda h: (h, h))
            stub('read_only', return_value=False)
            stub('focus')
            stub('w', GetForegroundWindow=get_fg, IsIconic=lambda _h: False, IsWindowEnabled=lambda _h: True)
            stub('win32api', GetLastInputInfo=get_stamp)
            grab = stub('Capture').return_value.grab
            grab.return_value = np.full((1080, 1920, 3), 56, np.uint8)
            stub('Vision')
            stub('recognize', side_effect=lambda *args: state()[1])
            stub('click', side_effect=lambda who, pt, *a, **k: (clicks.append((who[0], pt)), True)[1])
            stub('retry_monthly_foreground', side_effect=fg_retry)
            stub('wake_login_cursor', return_value=False)
            task.stop = Mock(wait=advance, is_set=lambda: False)
            result = task.loop('Launcher.exe', None)
        return result, clicks, retries

    def test_foreground_monthly_1080p_retries_once_and_marks_only_on_world(self):
        claim = (10, Cue('monthly', (640, 565), '28'))
        close = (10, Cue('monthly_close', (640, 566), '28'))
        world = (10, Cue('world'))
        uid = '1000000001'

        # Swallowed first click on claim & close -> one retry each, ledger marked on world.
        with tempfile.TemporaryDirectory() as d, patch.object(entry.monthly_ledger, 'ACCOUNTS', Path(d)):
            trace = [claim] * 6 + [close] * 5 + [world] * 3
            result, clicks, retries = self._replay_fg_1080p(trace, uid=uid, ledger_dir=d)
            self.assertEqual(result, entry.READY)
            self.assertEqual(clicks, [(10, (640, 565))] * 2 + [(10, (640, 566))] * 2)
            self.assertEqual(len(retries), 2)
            self.assertFalse(entry.monthly_ledger.needs_check(uid))

        # No receipt after retry -> pauses at >8s, never clicks a 3rd time, NEVER marks ledger.
        with tempfile.TemporaryDirectory() as d, patch.object(entry.monthly_ledger, 'ACCOUNTS', Path(d)):
            result, clicks, retries = self._replay_fg_1080p([claim] * 16, uid=uid, ledger_dir=d)
            self.assertEqual(result, entry.STOP)
            self.assertEqual(clicks, [(10, (640, 565))] * 2)
            self.assertEqual(len(retries), 1)
            self.assertTrue(entry.monthly_ledger.needs_check(uid))

    def test_foreground_monthly_blocks_retry_on_unverified_or_changed_conditions(self):
        claim = (10, Cue('monthly', (640, 565), '28'))
        claim_27 = (10, Cue('monthly', (640, 565), '27'))
        uid = '1000000001'

        # Unverified UID -> never retries in foreground.
        _, clicks, retries = self._replay_fg_1080p([claim] * 12, uid='')
        self.assertEqual(clicks, [(10, (640, 565))])
        self.assertEqual(retries, [])

        # UID changes after first click -> aborts, no retry, no receipt.
        with tempfile.TemporaryDirectory() as d, patch.object(entry.monthly_ledger, 'ACCOUNTS', Path(d)):
            result, clicks, retries = self._replay_fg_1080p(
                [claim] * 8,
                uid=[uid, uid, '1000000002', '1000000002'],
                ledger_dir=d,
            )
            self.assertIn('UID 发生变化', result)
            self.assertEqual(clicks, [(10, (640, 565))])
            self.assertEqual(retries, [])
            self.assertTrue(entry.monthly_ledger.needs_check(uid))

        # Days change -> clears pending foreground retry.
        _, clicks, retries = self._replay_fg_1080p([claim] * 3 + [claim_27] + [claim] * 8, uid=uid)
        self.assertEqual(clicks, [(10, (640, 565))])
        self.assertEqual(retries, [])

        # User intervention (GetLastInputInfo changes after first click) -> no retry.
        _, clicks, retries = self._replay_fg_1080p([claim] * 12, uid=uid, change_stamp_at=103.)
        self.assertEqual(clicks, [(10, (640, 565))])
        self.assertEqual(retries, [])

        # Window loses foreground -> no retry.
        _, clicks, retries = self._replay_fg_1080p([claim] * 12, uid=uid, lose_focus_at=103.)
        self.assertEqual(clicks, [(10, (640, 565))])
        self.assertEqual(retries, [])
