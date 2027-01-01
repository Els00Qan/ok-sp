"""Offline positive & negative unit tests for src/street_hunt_guard.py and StreetHuntRunner integration.

All test cases, OCR rows, and pixel frames here are self-contained synthetic offline fixtures
(no external JSON/file dependencies, and NOT real live game captures).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np

import street_hunt_guard as guard
import street_tasks as st

# Embedded R1 acceptance cases: (should_engage, text, button) placed at (512, 300) and (793, 599).
ACCEPTANCE_R1_CASES = (
    (False, '并非狼人，未发现兽毛', '揭发'),
    (False, '未发现狼人和兽毛', '揭发'),
    (False, '未发现明显的狼人特征', '揭发'),
    (False, '没有任何狼人的破绽', '揭发'),
    (False, '普通市民，体征正常，危险等级低', '攻击'),
    (False, '敏锐', '攻击'),
    (False, '危险等级', '揭发'),
    (False, '任务目标：击杀狼人', '攻击'),
    (False, '击败狼人0/3', '揭发'),
    (False, '狼人', '攻击'),
    (False, '附近可能遭遇怪物', '讨伐'),
    (True, '骨骼粗壮', '揭发'),
    (True, '目标：狼人', '揭发'),
    (True, '看似普通市民，但袖口有血腥与兽毛', '揭穿'),
)

# Embedded R2 natural-language negative cases (rumors, places, warnings, questions, counters, etc.).
ACCEPTANCE_R2_EXTRA_CASES = (
    (False, '并无狼人迹象', '揭发'),
    (False, '无狼人踪迹', '揭发'),
    (False, '狼人已排除', '揭发'),
    (False, '该人不是狼人', '揭发'),
    (False, '此处有狼人出没', '揭发'),
    (False, '远离狼人', '揭发'),
    (False, '小心狼人', '揭发'),
    (False, '任务：找到狼人', '揭发'),
    (False, '狼人出没区域', '揭发'),
    (False, '可能是狼人', '揭发'),
    (False, '注意狼人', '揭发'),
    (False, '这是狼人吗', '揭发'),
    (False, '尚不确定他是否为狼人', '揭发'),
    (False, '未能查获狼人', '揭发'),
    (False, '该人不具备任何兽毛', '揭发'),
    (False, '击败3只狼人', '揭发'),
    (False, '狼人0/3', '揭发'),
    (False, '排除了狼人的可能', '揭发'),
    (False, '目击狼人', '揭发'),
    (False, '未发现有价值线索，继续寻找狼人', '揭发'),
    (False, '无明显异常', '揭发'),
    (False, '普通路人，表情自然', '揭发'),
    (False, '未发现骨骼粗壮', '揭发'),
    (False, '缺乏狼人证据', '揭发'),
    (False, '狼人已被击败', '揭发'),
)

# Embedded R3 physical-trait & evidence-phrase cases (positive whitelist vs. quests/rumors/negations).
ACCEPTANCE_R3_EXTRA_CASES = (
    (False, '购买兽毛', '揭发'),
    (False, '收集兽毛0/3', '揭发'),
    (False, '委托：收集兽毛', '揭发'),
    (False, '任务要求收集兽毛', '揭发'),
    (False, '案件：利爪伤痕', '揭发'),
    (False, '看起来有些血腥', '揭发'),
    (False, '消灭3名利爪狼', '揭发'),
    (False, '附近有狼嚎', '揭发'),
    (False, '记得要找出破绽', '揭发'),
    (False, '新的破绽线索', '揭发'),
    (False, '未见狼嚎', '揭发'),
    (False, '没有发现血腥痕迹', '揭发'),
    (False, '兽毛尚未发现', '揭发'),
    (False, '骨骼正常，没有骨骼粗壮的问题', '揭发'),
    (False, '并未收到银器反应的报告', '揭发'),
    (False, '是否有利爪', '揭发'),
    (False, '狼人要露出破绽了吗？', '揭发'),
    (False, '他们说他有兽毛', '揭发'),
    (True, '骨骼粗壮', '揭发'),
    (True, '利爪', '揭发'),
    (True, '兽毛', '揭发'),
    (True, '身份：狼人', '揭发'),
    (True, '发现银器反应与利爪破绽', '揭发'),
    (True, '看似普通市民，但袖口有兽毛', '揭发'),
)


class _StubReader:
    def __init__(self, frames):
        self._frames = list(frames)
        self._idx = 0

    def words(self, img, *_args, **_kwargs):
        if isinstance(img, list):
            return list(img)
        if self._idx < len(self._frames):
            rows = self._frames[self._idx]
            self._idx += 1
            return list(rows)
        return list(self._frames[-1]) if self._frames else []


class _StubRoute:
    def __init__(self, frames, *, pixel_frames=None, replacement=None):
        self.frames = list(frames)
        self.pixel_frames = list(pixel_frames) if pixel_frames is not None else None
        self.replacement = replacement
        self.idx = 0
        self.current = None
        self.reader = _StubReader(frames)
        self.actions = []
        self.clicks = []
        self.waits = 0
        self.stop = None

    def frame(self):
        i = min(self.idx, len(self.frames) - 1)
        self.idx += 1
        if self.pixel_frames is not None:
            self.current = self.pixel_frames[min(i, len(self.pixel_frames) - 1)]
        else:
            self.current = self.frames[i]
        return self.current

    def send(self, move, point=(), delay=0.0, **_kwargs):
        self.actions.append((move, point))

    def click(self, x, y, *, page_check=None, nav_check=None, **_kwargs):
        fresh = self.current if self.replacement is None else self.replacement
        if page_check is not None and page_check(fresh) != (x, y):
            raise RuntimeError('点击目标已变化')
        if nav_check is not None and nav_check(fresh) != (x, y):
            raise RuntimeError('点击目标已变化')
        self.clicks.append((x, y))

    def wait(self, _s):
        self.waits += 1


class ClueClassificationTests(unittest.TestCase):
    def test_positive_werewolf_with_expose_control(self):
        rows = [
            ('发现银器反应与利爪破绽', 620, 480),
            ('揭发', 880, 590),
        ]
        ev = guard.inspect_clue_rows(rows)
        self.assertEqual(ev.verdict, 'werewolf')
        self.assertIn('银器反应', ev.matched)
        self.assertEqual(ev.expose_control, ('揭发', 880, 590))

        g = guard.StreetHuntGuard()
        dec = g.evaluate_clue(rows)
        self.assertEqual(dec.action, 'engage')
        self.assertEqual(dec.control, ('揭发', 880, 590))

    def test_negative_werewolf_clue_without_expose_control_waits(self):
        rows = [('发现银器反应与利爪破绽', 620, 480)]
        g = guard.StreetHuntGuard()
        dec = g.evaluate_clue(rows)
        self.assertEqual(dec.action, 'wait')
        self.assertEqual(dec.verdict, 'werewolf')

    def test_negative_negated_wolf_phrase_is_passerby_not_werewolf(self):
        for line in (
            '未发现狼人异常，普通市民',
            '经核查不是狼人，无异常体征',
            '并无破绽，并非目标',
            '狼人特征未发现',
            '并非狼人，未发现兽毛',
            '未发现狼人和兽毛',
            '未发现明显的狼人特征',
            '没有任何狼人的破绽',
            '未能查获狼人',
            '缺乏狼人证据',
        ):
            verdict, _matched, negated = guard.classify_clue_safe([line], strict=True)
            self.assertEqual(verdict, 'passerby', msg=f'failed on: {line}')
            self.assertTrue(negated, msg=f'expected negated span on: {line}')

    def test_mixed_negated_and_real_anomaly_still_detects_werewolf(self):
        verdict, matched, _ = guard.classify_clue_safe(['看似并非目标，但袖口有血腥与兽毛'], strict=True)
        self.assertEqual(verdict, 'werewolf')
        self.assertIn('血腥', matched)

    def test_left_objective_counter_ignored_as_clue(self):
        rows = [('击杀狼人0/3', 120, 200), ('揭发', 880, 590)]
        ev = guard.inspect_clue_rows(rows)
        self.assertEqual(ev.verdict, 'unknown')
        dec = guard.StreetHuntGuard().evaluate_clue(rows)
        self.assertIsNotNone(dec)
        self.assertEqual(dec.action, 'wait')

    def test_legacy_classify_clue_lines_keeps_old_contract(self):
        self.assertEqual(st.classify_clue_lines(['危险等级']).kind, 'werewolf')
        self.assertEqual(guard.inspect_clue_rows([('危险等级', 512, 300), ('揭发', 793, 599)]).verdict, 'unknown')

    def test_question_marks_and_speculation_never_engage(self):
        for text in ('狼人？', '狼人?', '骨骼粗壮？', '目标：狼人?', '可能骨骼粗壮', '疑似有兽毛', '如果有獠牙'):
            rows = [(text, 512, 300), ('揭发', 793, 599)]
            with self.subTest(text=text):
                dec = guard.StreetHuntGuard().evaluate_clue(rows)
                self.assertIsNotNone(dec)
                self.assertEqual(dec.action, 'wait')

    def test_acceptance_r1_cases_guard_and_runner(self):
        self.assertEqual(len(ACCEPTANCE_R1_CASES), 14)
        self._assert_acceptance_cases(ACCEPTANCE_R1_CASES)

    def test_acceptance_r2_natural_language_cases_guard_and_runner(self):
        self.assertEqual(len(ACCEPTANCE_R2_EXTRA_CASES), 25)
        self._assert_acceptance_cases(ACCEPTANCE_R2_EXTRA_CASES)

    def test_acceptance_r3_trait_whitelist_cases_guard_and_runner(self):
        self.assertEqual(len(ACCEPTANCE_R3_EXTRA_CASES), 24)
        self._assert_acceptance_cases(ACCEPTANCE_R3_EXTRA_CASES)

    def _assert_acceptance_cases(self, cases):
        for idx, (should_engage, text, button) in enumerate(cases):
            rows = [(text, 512, 300), (button, 793, 599)]
            with self.subTest(idx=idx, should_engage=should_engage, text=text, button=button):
                g = guard.StreetHuntGuard()
                dec = g.evaluate_clue(rows)
                is_engage = (dec is not None and dec.action == 'engage')
                self.assertEqual(is_engage, should_engage, msg=f'guard mismatch: {dec}')

                fights = []
                route = _StubRoute([rows, rows, rows])
                runner = st.StreetHuntRunner(
                    route, target_kills=1, max_cycles=3, max_stalled_legs=2, max_idle_cycles=2,
                    combat_hook=lambda _r, tag: (fights.append(tag) or 'victory'),
                )
                out = runner.run()
                if should_engage:
                    self.assertTrue(out.ok, msg=f'expected engage success for {rows}')
                    self.assertEqual(fights, ['street_hunt'])
                    self.assertEqual(route.clicks, [(793, 599)])
                else:
                    self.assertFalse(out.ok, msg=f'must not engage for {rows}')
                    self.assertEqual(fights, [])
                    self.assertEqual(route.clicks, [])

    def test_mutually_exclusive_controls_and_evidence_conflicts_wait(self):
        cases = [
            # Multiple mutually exclusive actions (for werewolf, passerby, and unknown)
            [('骨骼粗壮', 512, 300), ('揭发', 793, 599), ('排除', 640, 599)],
            [('普通市民，体征正常', 512, 300), ('揭发', 793, 599), ('排除', 640, 599)],
            [('骨骼粗壮', 512, 300), ('揭发', 793, 599), ('揭穿', 640, 599)],
            [('骨骼粗壮', 512, 300), ('揭发', 793, 599), ('攻击', 640, 599)],
            [('普通市民，体征正常', 512, 300), ('排除', 793, 599), ('攻击', 640, 599)],
            # Conflicting evidence without explicit adversative turn
            [('并非狼人', 512, 300), ('骨骼粗壮', 512, 340), ('揭发', 793, 599)],
            [('普通市民，体征正常', 512, 300), ('目标：狼人', 512, 340), ('揭发', 793, 599)],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                dec = guard.StreetHuntGuard().evaluate_clue(rows)
                self.assertIsNotNone(dec)
                self.assertEqual(dec.action, 'wait')

    def test_missing_clue_with_expose_suspected_expose_or_exclude_waits_without_moving(self):
        for rows in (
            [('危险等级', 512, 300), ('揭发', 793, 599)],
            [('击败狼人0/3', 512, 300), ('揭发', 793, 599)],
            [('揭发', 793, 599)],
            [('疑似揭发', 793, 599)],
            [('揭发目标', 793, 599)],
            [('排除', 793, 599)],
            [('放行', 793, 599)],
        ):
            with self.subTest(rows=rows):
                route = _StubRoute([rows] * 5)
                runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=5, max_idle_cycles=2)
                out = runner.run()
                self.assertFalse(out.ok)
                self.assertEqual(route.clicks, [])
                self.assertEqual(route.actions, [])  # Must NOT patrol/move
                self.assertIn('连续等待', out.detail)


class FreshFrameConfirmationTests(unittest.TestCase):
    def test_engage_fresh_frame_rejects_vanished_weakened_result_modal_spend_stale_and_npc_switch(self):
        g = guard.StreetHuntGuard()
        btn = ('揭发', 793, 599)
        px_frame = np.full((720, 1280, 3), 90, dtype=np.uint8)
        px_fresh = np.full((720, 1280, 3), 95, dtype=np.uint8)
        init_rows = [('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), btn]
        init_dec = g.evaluate_clue(init_rows)
        self.assertEqual(init_dec.action, 'engage')

        # Positive sanity check: same target on fresh frame passes
        self.assertTrue(g.confirm_action(
            'engage', btn, init_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_fresh, stale_img=px_frame,
        ))
        # Different NPC with same clue & same button position -> rejected!
        other_npc_rows = [('铁匠学徒', 512, 240), ('骨骼粗壮', 512, 300), btn]
        self.assertFalse(g.confirm_action(
            'engage', btn, other_npc_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_fresh, stale_img=px_frame,
        ))
        # Button unchanged, clue vanished
        self.assertFalse(g.confirm_action('engage', btn, [btn], fresh_img=px_fresh, stale_img=px_frame))
        # Button unchanged, clue weakened to non-proof
        self.assertFalse(g.confirm_action(
            'engage', btn, [('危险等级', 512, 300), btn], fresh_img=px_fresh, stale_img=px_frame))
        # Button unchanged, turned into bounty success / result
        self.assertFalse(g.confirm_action(
            'engage', btn, init_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_fresh, stale_img=px_frame, has_result=True))
        # Persistent modal
        self.assertFalse(g.confirm_action(
            'engage', btn, init_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_fresh, stale_img=px_frame, has_modal=True))
        # Spending / redline prompt
        self.assertFalse(g.confirm_action(
            'engage', btn, init_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_fresh, stale_img=px_frame, has_redline=True))
        # Stale identical pixel frame object
        self.assertFalse(g.confirm_action(
            'engage', btn, init_rows, expected_fingerprint=init_dec.fingerprint,
            fresh_img=px_frame, stale_img=px_frame))

    def test_runner_fresh_frame_rejects_same_button_on_npc_switch_weakened_or_bounty_success(self):
        initial = [('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599)]
        for replacement in (
            [('铁匠学徒', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599)],
            [('揭发', 793, 599)],
            [('危险等级', 512, 300), ('揭发', 793, 599)],
            [('悬赏目标已达成', 640, 190), ('揭发', 793, 599)],
            [('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599), ('确认购买', 640, 356)],
            [('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599), ('取消', 640, 420)],
        ):
            with self.subTest(replacement=replacement):
                fights = []
                route = _StubRoute([initial], replacement=replacement)
                runner = st.StreetHuntRunner(
                    route, target_kills=1, max_cycles=2,
                    combat_hook=lambda _r, tag: (fights.append(tag) or 'victory'),
                )
                with self.assertRaises(RuntimeError):
                    runner.run()
                self.assertEqual(route.clicks, [])
                self.assertEqual(fights, [])

    def test_runner_exclude_fresh_frame_rejects_npc_switch_and_invalid_state(self):
        initial = [('卖花女', 512, 240), ('普通市民，体征正常', 512, 300), ('排除', 793, 599)]
        for replacement in (
            [('报童', 512, 240), ('普通市民，体征正常', 512, 300), ('排除', 793, 599)],
            [('排除', 793, 599)],
            [('骨骼粗壮', 512, 300), ('排除', 793, 599)],
            [('悬赏目标已达成', 640, 190), ('排除', 793, 599)],
            [('卖花女', 512, 240), ('普通市民，体征正常', 512, 300), ('排除', 793, 599), ('确认购买', 640, 356)],
        ):
            with self.subTest(replacement=replacement):
                route = _StubRoute([initial], replacement=replacement)
                runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=2)
                with self.assertRaises(RuntimeError):
                    runner.run()
                self.assertEqual(route.clicks, [])
                self.assertEqual(runner.excluded_passers, 0)

    def test_interact_fresh_frame_rejects_npc_switch_while_preserving_nameless_f(self):
        g = guard.StreetHuntGuard()
        interact = ('盘问', 740, 375)
        npc_a = [('卖花女', 700, 330), ('F', 632, 375), interact]
        npc_b = [('报童', 700, 330), ('F', 632, 375), interact]
        nameless = [('F', 632, 375), interact]

        dec_a = g.evaluate_interact(interact, npc_a, now=1.0)
        self.assertTrue(g.confirm_interact_target(interact, npc_a, expected_fingerprint=dec_a.fingerprint))
        self.assertFalse(g.confirm_interact_target(interact, npc_b, expected_fingerprint=dec_a.fingerprint))
        self.assertFalse(g.confirm_interact_target(interact, nameless, expected_fingerprint=dec_a.fingerprint))

        # Existing nameless F interaction interface remains intact
        dec_n = g.evaluate_interact(interact, nameless, now=2.0)
        self.assertEqual(dec_n.fingerprint, '')
        self.assertTrue(g.confirm_interact_target(interact, nameless, expected_fingerprint=dec_n.fingerprint))
        self.assertFalse(g.confirm_interact_target(interact, npc_b, expected_fingerprint=dec_n.fingerprint))


class RevisitSuppressionTests(unittest.TestCase):
    def test_excluded_named_passerby_is_suppressed_until_cooldown_expires(self):
        g = guard.StreetHuntGuard(revisit_cooldown_s=30.0, revisit_cooldown_steps=3)
        rows = [('卖花女', 700, 330), ('F', 632, 375), ('盘问', 740, 375)]
        interact = ('盘问', 740, 375)

        d1 = g.evaluate_interact(interact, rows, now=100.0)
        self.assertEqual(d1.action, 'interact')
        g.record_excluded('普通市民|卖花女', now=101.0)

        # Immediately re-encountering the same named passerby -> suppressed (patrol past)
        d2 = g.evaluate_interact(interact, rows, now=105.0)
        self.assertEqual(d2.action, 'patrol')
        self.assertEqual(g.suppressed_revisits, 1)

        # Different named NPC -> NOT suppressed
        other_rows = [('可疑绅士', 700, 330), ('F', 632, 375), ('盘问', 740, 375)]
        d3 = g.evaluate_interact(interact, other_rows, now=106.0)
        self.assertEqual(d3.action, 'interact')

        # After cooldown_steps patrol legs -> suppression expires
        for _ in range(3):
            g.revisit.advance_step()
        d4 = g.evaluate_interact(interact, rows, now=110.0)
        self.assertEqual(d4.action, 'interact')

    def test_previous_interrogation_identity_is_never_reused_for_later_npc(self):
        g = guard.StreetHuntGuard(revisit_cooldown_s=30.0, revisit_cooldown_steps=4)
        interact = ('盘问', 740, 375)
        npc_a_rows = [('卖花女', 700, 330), ('F', 632, 375), interact]
        nameless_b_rows = [('F', 632, 375), interact]

        self.assertEqual(g.evaluate_interact(interact, npc_a_rows, now=10.0).action, 'interact')
        g.note_patrol_leg(None)
        self.assertEqual(g.evaluate_interact(interact, nameless_b_rows, now=12.0).action, 'interact')
        g.record_excluded('普通市民', now=13.0)

        self.assertEqual(g.evaluate_interact(interact, npc_a_rows, now=14.0).action, 'interact')


class BoundedPatrolProgressTests(unittest.TestCase):
    def test_scenery_signature_is_tiny_uint8_thumbnail(self):
        frame = np.full((720, 1280, 3), 100, dtype=np.uint8)
        sig = guard.scenery_signature(frame)
        self.assertIsNotNone(sig)
        self.assertEqual(sig.dtype, np.uint8)
        self.assertEqual(sig.ndim, 2)
        self.assertLessEqual(sig.nbytes, 1024)

    def test_static_scenery_patrol_stops_within_bound(self):
        static_frame = np.full((720, 1280, 3), 80, dtype=np.uint8)
        g = guard.StreetHuntGuard(max_stalled_legs=3)
        self.assertIsNone(g.note_patrol_leg(static_frame))
        self.assertIsNone(g.note_patrol_leg(static_frame))
        stop = g.note_patrol_leg(static_frame)
        self.assertIsNotNone(stop)
        self.assertEqual(stop.action, 'stop')
        self.assertIn('无位移', stop.reason)

    def test_moving_scenery_resets_stall_counter(self):
        f1 = np.full((720, 1280, 3), 60, dtype=np.uint8)
        f2 = np.full((720, 1280, 3), 130, dtype=np.uint8)
        g = guard.StreetHuntGuard(max_stalled_legs=2)
        self.assertIsNone(g.note_patrol_leg(f1))
        self.assertIsNone(g.note_patrol_leg(f2))
        self.assertEqual(g.stalled_legs, 0)

    def test_abab_oscillation_stops_within_bound(self):
        frame_a = np.full((720, 1280, 3), 50, dtype=np.uint8)
        frame_a[:, 640:, :] = 180
        frame_b = np.full((720, 1280, 3), 180, dtype=np.uint8)
        frame_b[:, 640:, :] = 50

        g = guard.StreetHuntGuard(max_stalled_legs=3)
        stop = None
        for i in range(10):
            stop = g.note_patrol_leg(frame_a if i % 2 == 0 else frame_b)
            if stop is not None:
                break
        self.assertIsNotNone(stop)
        self.assertEqual(stop.action, 'stop')
        self.assertIn('反复切换', stop.reason)

    def test_forward_approach_frames_are_not_falsely_stopped(self):
        g = guard.StreetHuntGuard(max_stalled_legs=3)
        for step in range(10):
            frame = np.full((720, 1280, 3), 40, dtype=np.uint8)
            half_w = 50 + step * 35
            half_h = 40 + step * 24
            frame[360 - half_h:360 + half_h, 640 - half_w:640 + half_w, :] = 190
            dec = g.note_patrol_leg(frame)
            self.assertIsNone(dec, msg=f'falsely stopped on forward approach step {step}')
        self.assertEqual(g.stalled_legs, 0)
        self.assertEqual(g.oscillation_legs, 0)

    def test_runner_stops_on_bounded_stalled_patrol_and_idle_wait(self):
        route = _StubRoute([[('白银大道', 180, 60)]] * 10)
        runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=20, max_stalled_legs=3)
        out = runner.run()
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)
        self.assertIn('无进展', out.detail)
        self.assertLessEqual(len(route.actions), 3)

        wait_route = _StubRoute([[]] * 10)
        wait_runner = st.StreetHuntRunner(wait_route, target_kills=1, max_cycles=20, max_idle_cycles=3)
        out2 = wait_runner.run()
        self.assertFalse(out2.ok)
        self.assertIn('连续等待', out2.detail)
        self.assertEqual(wait_route.waits, 2)

    def test_runner_excludes_negated_wolf_passerby_when_only_exclude_present(self):
        fights = []
        route = _StubRoute([
            [('未发现狼人异常，体征正常', 600, 480), ('排除', 860, 590)],
            [('白银大道', 180, 60)],
        ])
        runner = st.StreetHuntRunner(
            route, target_kills=1, max_cycles=3, max_stalled_legs=2,
            combat_hook=lambda _r, tag: (fights.append(tag) or 'victory'),
        )
        out = runner.run()
        self.assertFalse(out.ok)
        self.assertEqual(fights, [])
        self.assertEqual(runner.excluded_passers, 1)
        self.assertEqual(route.clicks, [(860, 590)])

    def test_runner_waits_when_expose_and_exclude_coexist_for_passerby(self):
        fights = []
        rows = [('未发现狼人异常，体征正常', 600, 480), ('排除', 860, 590), ('揭发', 980, 590)]
        route = _StubRoute([rows] * 5)
        runner = st.StreetHuntRunner(
            route, target_kills=1, max_cycles=5, max_idle_cycles=2,
            combat_hook=lambda _r, tag: (fights.append(tag) or 'victory'),
        )
        out = runner.run()
        self.assertFalse(out.ok)
        self.assertEqual(fights, [])
        self.assertEqual(runner.excluded_passers, 0)
        self.assertEqual(route.clicks, [])
        self.assertEqual(route.actions, [])
        self.assertIn('连续等待', out.detail)


class SettlementAndCounterGuardTests(unittest.TestCase):
    def test_settlement_veto_blocks_attack_multi_expose_exclude_cancel_and_bounty_result(self):
        route = _StubRoute([])
        cases = (
            ([('攻击', 647, 602)], None),
            ([('揭发', 647, 602)], None),
            ([('揭发', 647, 602), ('揭穿', 780, 602)], None),
            ([('排除', 647, 602), ('揭发', 780, 602)], None),
            ([('排除', 647, 602)], None),
            ([('讨伐', 647, 602)], None),
            ([('进入战斗', 647, 602)], None),
            ([('逮捕', 647, 602)], None),
            ([('揭发目标', 647, 602)], None),
            ([('取消', 647, 602)], None),
            ([('放弃', 647, 602)], None),
            ([('悬赏目标已发现', 640, 205)], None),
            ([('确认购买', 640, 356)], 'redline'),
            ([('战斗失败', 640, 220)], 'failed'),
            ([('继续', 640, 600)], 'victory'),
            ([('免费领取', 640, 600)], 'victory'),
            ([], 'victory'),
        )
        for extra, expected in cases:
            rows = [('战斗胜利', 640, 170)] + extra
            with self.subTest(banner='战斗胜利', extra=extra, expected=expected):
                self.assertEqual(st.street_hunt_combat_settled(route, rows), expected)
        # Explicit hunt-complete banner behaves identically.
        self.assertEqual(st.street_hunt_combat_settled(route, [('狩猎完成', 640, 170)]), 'victory')
        self.assertEqual(st.street_hunt_combat_settled(route, [('狩猎完成', 640, 170), ('继续', 640, 600)]), 'victory')
        self.assertIsNone(st.street_hunt_combat_settled(route, [('狩猎完成', 640, 170), ('攻击', 647, 602)]))
        # A lone "继续" without a victory banner must never confirm victory.
        self.assertIsNone(st.street_hunt_combat_settled(route, [('继续', 640, 600)]))

    def test_generic_challenge_success_early_frames_are_weak_and_cannot_bypass_world(self):
        route = _StubRoute([])
        # Early ordinary-bounty footage frames: generic "挑战成功" (or OCR variant "挑战成坊")
        # alone, consecutive, or with "继续"/"免费领取" must NEVER confirm Street Hunt victory.
        for weak_rows in (
            [('挑战成功', 640, 158)],
            [('挑战成坊', 640, 158)],
            [('挑战成功', 640, 158), ('继续', 640, 600)],
            [('挑战成功', 640, 158), ('免费领取', 640, 600)],
            [('挑战成功', 640, 158), ('悬赏目标已发现', 640, 205)],
            [('挑战成功', 640, 158), ('悬赏目标已达成', 640, 205)],
        ):
            with self.subTest(weak_rows=weak_rows):
                self.assertIsNone(st.street_hunt_combat_settled(route, weak_rows))
        # Redline and failure remain top priority even alongside generic "挑战成功".
        self.assertEqual(
            st.street_hunt_combat_settled(route, [('挑战成功', 640, 158), ('确认购买', 640, 356)]),
            'redline',
        )
        self.assertEqual(
            st.street_hunt_combat_settled(route, [('挑战成功', 640, 158), ('战斗失败', 640, 220)]),
            'failed',
        )

        # Unknown baseline (before=None): seeing generic "挑战成功" before battle->world must NOT count as a kill.
        for seq in (
            [[('挑战成功', 640, 158)], [('挑战成功', 640, 158)]],
            [[('挑战成功', 640, 158)], [('挑战成功', 640, 158), ('悬赏目标已发现', 640, 205)], [('地图', 1100, 80)]],
        ):
            route_w = _StubRoute([])
            def _fake_weak_battle(*, exit_check, frames=seq):
                for frame in frames:
                    self.assertIsNone(exit_check(frame))
                return 'world'
            route_w.battle = _fake_weak_battle
            runner_w = st.StreetHuntRunner(route_w, target_kills=1, max_cycles=2)
            self.assertFalse(runner_w._battle(None, 1e18))

        # Unknown baseline (before=None): clean world return without weak banner or veto still works.
        route_clean = _StubRoute([])
        def _fake_clean_battle(*, exit_check):
            self.assertIsNone(exit_check([('地图', 1100, 80)]))
            return 'world'
        route_clean.battle = _fake_clean_battle
        self.assertTrue(st.StreetHuntRunner(route_clean, target_kills=1, max_cycles=2)._battle(None, 1e18))

        # Known baseline (before=(0, 3)): weak banner frames are ignored, and two distinct clean overworld +1 frames
        # still prove progress; mismatched total or veto/weak frames must not prove progress.
        route_prog = _StubRoute([])
        def _fake_prog_battle(*, exit_check):
            self.assertIsNone(exit_check([('挑战成功', 640, 158)]))
            self.assertIsNone(exit_check([('挑战成功', 640, 158), ('街头狩猎 1/3', 125, 140)]))
            self.assertIsNone(exit_check([('街头狩猎 1/3', 125, 140), ('地图', 1100, 80)]))
            self.assertEqual(exit_check([('街头狩猎 1/3', 125, 140), ('任务', 1100, 110)]), 'progress')
            return 'progress'
        route_prog.battle = _fake_prog_battle
        self.assertTrue(st.StreetHuntRunner(route_prog, target_kills=1, max_cycles=2)._battle((0, 3), 1e18))

        # Known baseline with mismatched total must NOT count as progress.
        route_bad_tot = _StubRoute([
            [('街头狩猎 1/5', 125, 140), ('地图', 1100, 80)],
            [('街头狩猎 1/5', 125, 140), ('任务', 1100, 110)],
            [('街头狩猎 1/5', 125, 140), ('背包', 1100, 140)],
            [('街头狩猎 1/5', 125, 140), ('角色', 1100, 170)],
        ])
        def _fake_bad_tot_battle(*, exit_check):
            self.assertIsNone(exit_check([('街头狩猎 1/5', 125, 140), ('地图', 1100, 80)]))
            self.assertIsNone(exit_check([('街头狩猎 1/5', 125, 140), ('任务', 1100, 110)]))
            return 'world'
        route_bad_tot.battle = _fake_bad_tot_battle
        self.assertFalse(st.StreetHuntRunner(route_bad_tot, target_kills=1, max_cycles=2)._battle((0, 3), 1e18))

        # Main loop must wait on generic "挑战成功" + "继续" without clicking, moving, or counting a kill.
        route_loop = _StubRoute([
            [('挑战成功', 640, 158), ('继续', 640, 600)],
            [('挑战成功', 640, 158), ('继续', 640, 600)],
        ])
        out = st.StreetHuntRunner(route_loop, target_kills=1, max_cycles=2).run()
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)
        self.assertEqual(route_loop.clicks, [])
        self.assertEqual(route_loop.actions, [])

    def test_kill_receipt_counter_rejects_bare_wolf_count_but_filters_it_from_clues(self):
        cases = (
            ('狼人1/3', None),
            ('遭遇狼人1/3', None),
            ('当前狼人1/3', None),
            ('击杀狼人1/3', (1, 3)),
            ('消灭狼人1/3', (1, 3)),
            ('街头狩猎1/3', (1, 3)),
            ('击败狼人1/3', (1, 3)),
        )
        for label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(st._hunt_counter([(label, 125, 140)]), expected)
        # Bare wolf counter and collection counter are still filtered out of clue text.
        self.assertEqual(guard.inspect_clue_rows([('狼人1/3', 512, 300), ('揭发', 793, 599)]).verdict, 'unknown')
        self.assertEqual(guard.inspect_clue_rows([('收集兽毛0/3', 512, 300), ('揭发', 793, 599)]).verdict, 'unknown')

    def test_battle_world_exit_check_uses_shared_settlement_veto(self):
        for extra in (
            [('攻击', 647, 602)],
            [('揭发', 647, 602), ('揭穿', 780, 602)],
            [('排除', 647, 602)],
            [('取消', 647, 602)],
            [('悬赏目标已发现', 640, 205)],
        ):
            with self.subTest(extra=extra):
                route = _StubRoute([[('骨骼粗壮', 512, 300), ('揭发', 793, 599)]])
                def _fake_battle(*, exit_check):
                    # Even if counter increments, veto controls must block progress and world confirmation.
                    self.assertIsNone(exit_check([('街头狩猎 1/3', 125, 140)] + extra))
                    self.assertIsNone(exit_check([('街头狩猎 1/3', 125, 140)] + extra))
                    return 'world'
                route.battle = _fake_battle
                runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=2)
                self.assertFalse(runner._battle(None, 1e18))

    def test_dialog_exclude_only_allows_explicit_labels_never_cancel_or_leave(self):
        for ok_label in ('排除', '放行', '继续搜寻', '不是目标'):
            dec = guard.StreetHuntGuard().evaluate_clue([('普通市民，体征正常', 512, 300), (ok_label, 793, 599)])
            self.assertEqual(dec.action, 'exclude', msg=f'expected exclude for {ok_label}')
        for bad_label in ('取消', '离开', '告辞', 'leave'):
            dec = guard.StreetHuntGuard().evaluate_clue([('普通市民，体征正常', 512, 300), (bad_label, 793, 599)])
            self.assertEqual(dec.action, 'wait', msg=f'must not click {bad_label} as exclude')

    def test_page_check_and_initial_frame_block_result_banners_and_interact_conflicts(self):
        class _CheckedStubRoute(_StubRoute):
            def send(self, move, point=(), delay=0.0, page_check=None, **kw):
                if page_check is not None:
                    fresh = self.current if self.replacement is None else self.replacement
                    if page_check(fresh) is None:
                        return False
                return super().send(move, point, delay, **kw)

        named_f = [('卖花女', 700, 330), ('F', 632, 375), ('盘问', 740, 375)]
        nameless_f = [('F', 632, 375), ('盘问', 740, 375)]
        engage_short = [('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599)]
        exclude_short = [('卖花女', 512, 240), ('普通路人', 512, 300), ('排除', 793, 599)]
        engage_long = [
            ('第一次印象', 471, 207), ('绅士礼帽', 534, 228), ('嫌疑人', 475, 235),
            ('可疑绅士', 512, 240), ('骨骼粗壮', 512, 300), ('揭发', 793, 599),
        ]
        exclude_long = [
            ('第一次印象', 471, 207), ('绅士礼帽', 534, 228), ('嫌疑人', 475, 235),
            ('卖花女', 512, 240), ('普通路人', 512, 300), ('排除', 793, 599),
        ]

        f_conflicts = (
            ('挑战成功', 640, 160), ('挑战成功', 640, 238), ('挑战成坊', 635, 187),
            ('狩猎完成', 640, 170), ('战斗胜利', 640, 170), ('Victory', 640, 170),
            ('战斗失败', 640, 170), ('悬赏目标已发现', 640, 199), ('悬赏目标已达成', 640, 199),
            ('继续', 640, 600), ('攻击', 975, 632), ('揭发', 916, 528),
            ('取消', 640, 600), ('确认购买', 640, 356),
        )
        banner_conflicts = (
            ('挑战成功', 640, 238), ('挑战成坊', 635, 187),
            ('狩猎完成', 640, 170), ('战斗胜利', 640, 170), ('Victory', 640, 170),
        )

        # 1. Clean positives remain actionable for F (named & nameless), engage, and exclude.
        for initial in (named_f, nameless_f):
            route = _CheckedStubRoute([initial], replacement=initial)
            st.StreetHuntRunner(route, target_kills=1, max_cycles=1).run()
            self.assertEqual(route.actions, [('F', ())])
            self.assertEqual(route.clicks, [])
        for initial in (engage_short, engage_long):
            route = _CheckedStubRoute([initial], replacement=initial)
            out = st.StreetHuntRunner(
                route, target_kills=1, max_cycles=1, combat_hook=lambda r, tag: 'victory',
            ).run()
            self.assertTrue(out.ok)
            self.assertEqual(route.clicks, [(793, 599)])
            self.assertEqual(route.actions, [])
        for initial in (exclude_short, exclude_long):
            route = _CheckedStubRoute([initial], replacement=initial)
            st.StreetHuntRunner(route, target_kills=1, max_cycles=1).run()
            self.assertEqual(route.clicks, [(793, 599)])
            self.assertEqual(route.actions, [])

        # 2. fresh_only: page_check blocks newly overlaid conflicts without sending F or clicking.
        for initial in (named_f, nameless_f):
            for extra in f_conflicts:
                with self.subTest(mode='fresh_f', named=len(initial) == 3, extra=extra):
                    route = _CheckedStubRoute([initial], replacement=initial + [extra])
                    with self.assertRaises(RuntimeError):
                        st.StreetHuntRunner(route, target_kills=1, max_cycles=1).run()
                    self.assertEqual(route.actions, [])
                    self.assertEqual(route.clicks, [])

        for initial in (engage_long, exclude_long):
            for extra in banner_conflicts:
                with self.subTest(mode='fresh_click', btn=initial[-1][0], extra=extra):
                    route = _CheckedStubRoute([initial], replacement=initial + [extra])
                    with self.assertRaises(RuntimeError):
                        st.StreetHuntRunner(
                            route, target_kills=1, max_cycles=1, combat_hook=lambda r, tag: 'victory',
                        ).run()
                    self.assertEqual(route.clicks, [])
                    self.assertEqual(route.actions, [])

        # 3. both: initial + fresh frames carrying conflict banners or F+attack wait cleanly (bounded).
        for initial in (engage_short, exclude_short, engage_long, exclude_long):
            for extra in (('狩猎完成', 640, 170), ('战斗胜利', 640, 170), ('Victory', 640, 170)):
                with self.subTest(mode='both_banner', btn=initial[-1][0], extra=extra):
                    frame = initial + [extra]
                    route = _CheckedStubRoute([frame, frame], replacement=frame)
                    out = st.StreetHuntRunner(
                        route, target_kills=1, max_cycles=2, max_idle_cycles=2,
                        combat_hook=lambda r, tag: 'victory',
                    ).run()
                    self.assertFalse(out.ok)
                    self.assertEqual(out.claimed, 0)
                    self.assertEqual(route.clicks, [])
                    self.assertEqual(route.actions, [])

        for initial in (named_f, nameless_f):
            frame = initial + [('攻击', 975, 632)]
            with self.subTest(mode='both_f_attack', named=len(initial) == 3):
                route = _CheckedStubRoute([frame, frame], replacement=frame)
                out = st.StreetHuntRunner(route, target_kills=1, max_cycles=2, max_idle_cycles=2).run()
                self.assertFalse(out.ok)
                self.assertEqual(out.claimed, 0)
                self.assertEqual(route.actions, [])
                self.assertEqual(route.clicks, [])


if __name__ == '__main__':
    unittest.main()
