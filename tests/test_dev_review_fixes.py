import ast
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from character_rotation import RoleCycle
import combat
from combat import Guard
from combat_planner import AdaptiveRotation, SkillState
from rotation_driver import Director
from team_workshop import automatic_rotation


FRAME = np.zeros((720, 1280, 3), np.uint8)


class _DummyJournal:
    def __init__(self):
        self.events = []

    def add(self, kind, **data):
        self.events.append((kind, data))

    def snapshot(self):
        return []


def _make_adaptive(roster, *, slot=1, now=1.0):
    state = SkillState(roster, {})
    rot = AdaptiveRotation(state, automatic=True)
    plan = dict(automatic_rotation()['selected'], roles=dict.fromkeys(roster, 'EQ'), carry=roster[0])
    rot.configure(roster, plan)
    rot.slot = rot.candidate = slot
    rot.entered = now
    rot.cycle.reset_visit(slot)
    rot.tactics.seen.add(slot)
    return rot


class DevReviewFixTests(unittest.TestCase):
    def test_issue1_dispatched_dim_skill_blocks_same_actor_cutoff(self):
        roster = ('1501', '1009', '1013', '1507')
        rot = _make_adaptive(roster, slot=1, now=0.0)
        rot.sent(1.0, 'E')
        rot.next_cast = 1.85
        # While E is dim (in-flight awaiting feedback), lit Q must not cut off E feedback.
        act = rot.decide(2.0, 1, False, True)
        self.assertEqual(act, 'idle')
        self.assertEqual(rot.reason, '等待技能反馈')
        # If E remained continuously lit (unchanged HUD), Q can still be considered.
        act_lit = rot.decide(2.0, 1, True, True)
        self.assertIn(act_lit, ('idle', 'Q'))
        self.assertNotEqual(rot.reason, '等待技能反馈')

    def test_issue2_c4_late_q_window_and_follow_limit(self):
        roster = ('1011', '1505', '1013', '1507')
        rot = _make_adaptive(roster, slot=1, now=0.0)
        rot.sent(1.0, 'Q')
        rot.cycle.pending_q = 1.0
        rot.cycle.cancelled = True
        # Swap and dispatch limit stay open past 1.50s up to 1.90s for 1011 pending Q.
        self.assertTrue(rot.swap_blocked(2.75))
        self.assertFalse(rot.swap_blocked(2.95))

        # Late receipt at start + 1.65s succeeds and leaves a bounded follow/charge window.
        rot.cycle.receipt(2.65, 'Q', 1.0, False)
        self.assertFalse(rot.cycle.cancelled)
        self.assertGreater(rot.cycle.deadline, 2.95)
        self.assertLessEqual(rot.cycle.deadline, 3.35 + 1e-6)
        self.assertIsNotNone(rot.cycle.next_charge)
        self.assertEqual(rot.cycle.next_charge[0], 'rpm')
        self.assertAlmostEqual(rot.cycle.next_charge[1], 3.35, places=6)

        # Receipt at >= start + 1.90s is still rejected.
        c_expired = RoleCycle(roster)
        c_expired.reset_visit(1)
        c_expired.pending_q = 1.0
        c_expired.cancelled = True
        c_expired.receipt(2.90, 'Q', 1.0, False)
        self.assertTrue(c_expired.cancelled)
        self.assertIsNone(c_expired.next_charge)

        # Director.skill_feedback also honors the 1.90s window for 1011 pending Q.
        d = Director(automatic_rotation(), _DummyJournal(), lambda *_: None)
        d.roster = roster
        d.rotation = rot
        d.skills = rot.state
        d.feedback = (1, 'Q', 1.0, 0)
        d.feedback_sent = True
        rot.cycle.pending_q = 1.0
        d.skill_feedback(2.75, 1, True, False)
        self.assertIsNotNone(d.feedback)
        d.skill_feedback(2.95, 1, True, False)
        self.assertIsNone(d.feedback)

    def test_issue3_confirm_with_target_preserves_1501_burst_and_1507_reserve(self):
        # 1501 Q confirmed while a switch target is pending
        rot1 = _make_adaptive(('1501', '1009', '1013', '1507'), slot=1, now=0.0)
        rot1.dispatched = (1, 'Q', 2.0)
        rot1.target = 2
        rot1.assisting = True
        rot1.confirm(2.4, 1, 'Q', 2.0)
        self.assertFalse(rot1.assisting)
        self.assertEqual(rot1.burst_start, 2.0)
        self.assertIsNotNone(rot1.tactics.burst)
        self.assertEqual(rot1.tactics.burst.slot, 1)
        self.assertEqual(rot1.tactics.burst.kind, 'stance')
        self.assertAlmostEqual(rot1.tactics.burst.until, 14.0, places=6)

        # 1507 Q confirmed while a switch target is pending
        rot2 = _make_adaptive(('1507', '1009', '1013', '1501'), slot=1, now=0.0)
        rot2.dispatched = (1, 'Q', 3.0)
        rot2.target = 2
        rot2.assisting = True
        rot2.confirm(3.5, 1, 'Q', 3.0)
        self.assertFalse(rot2.assisting)
        self.assertAlmostEqual(rot2.tactics.reserve_until.get(1), 18.0, places=6)

    def test_issue4_1501_quench_spent_ignores_single_frame_jitter_and_settle(self):
        c = RoleCycle(('1501', '1009', '1013', '1507'))
        c.reset_visit(1)
        c.quench_spent = True
        c.quench_settle_until = 5.0
        # During settle window: even two low frames must not clear quench_spent.
        c.sample(4.6, 1, {'sword': 0, 'gauge': 80}, None)
        c.sample(4.8, 1, {'sword': 0, 'gauge': 80}, None)
        self.assertTrue(c.quench_spent)
        # After settle window: single-frame jitter must not clear quench_spent.
        c.sample(5.1, 1, {'sword': 100, 'gauge': 100}, None)
        c.sample(5.2, 1, {'sword': 0, 'gauge': 100}, None)
        self.assertTrue(c.quench_spent)
        # Two consecutive frames of sword == 0 after settle clear quench_spent.
        c.sample(5.3, 1, {'sword': 0, 'gauge': 100}, None)
        self.assertFalse(c.quench_spent)

    def test_issue5_worker_interrupts_director_in_bg_pause_and_observing(self):
        src = (SRC / 'worker.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        bg_found = obs_found = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            test_src = ast.get_source_segment(src, node.test) or ''
            body_src = '\n'.join(ast.get_source_segment(src, stmt) or '' for stmt in node.body)
            if test_src.strip() == 'bg and auto and not probe and not observing and not bg_combat':
                bg_found = True
                self.assertIn('director.interrupt(CLOCK())', body_src)
            elif test_src.strip() == 'observing' and "ui.interrupt('read_only')" in body_src:
                obs_found = True
                self.assertIn('director.interrupt(CLOCK())', body_src)
        self.assertTrue(bg_found)
        self.assertTrue(obs_found)

    def test_issue6_hold_check_signature_compat_and_director_reset_unbind(self):
        calls = []

        def one_arg(img):
            calls.append(('1', img.shape))
            return True

        def two_arg(img, now):
            calls.append(('2', img.shape, now))
            return now == 12.5

        self.assertTrue(combat.active(FRAME, hold_check=one_arg))
        self.assertTrue(combat.active(FRAME, hold_check=two_arg, now=12.5))
        self.assertFalse(combat.active(FRAME, hold_check=two_arg, now=1.0))

        g = Guard()
        g.observe(FRAME, 12.5, hold_check=one_arg)
        self.assertTrue(g.hold_confirmed)
        g.observe(FRAME, 12.5, hold_check=two_arg)
        self.assertTrue(g.hold_confirmed)
        g.observe(FRAME, 1.0, hold_check=two_arg)
        self.assertFalse(g.hold_confirmed)

        # Director.control binds guard.hold_check; Director.reset unbinds it.
        d = Director(automatic_rotation(), _DummyJournal(), lambda *_: None)
        with patch.object(d, 'tick', return_value=False):
            d.control(FRAME, 1.0, None, Mock(), lambda *a, **k: True, 0, {}, lambda: True, FRAME.shape, g, '')
        self.assertEqual(g.hold_check, d.hold_active)
        d.reset()
        self.assertIsNone(g.hold_check)

        # Director.reset must not clear a foreign hold_check.
        g.hold_check = one_arg
        d._bound_guard = g
        d.reset()
        self.assertIs(g.hold_check, one_arg)

    def test_v100_changelog_and_about_parsing(self):
        from about_ui import notes_by_version
        import i18n
        local = notes_by_version(ROOT / 'CHANGELOG.md')
        self.assertIn('v1.0.0', local)
        self.assertGreaterEqual(len(local['v1.0.0']), 10)
        self.assertLess(len('\n'.join(local['v1.0.0'])), 2200)
        self.assertIn('v0.2.29', local)
        i18n.set_language('en_US')
        try:
            for bullet in local['v1.0.0']:
                translated = i18n.t(bullet)
                self.assertFalse(any('\u4e00' <= ch <= '\u9fff' for ch in translated),
                                 f'Untranslated v1.0.0 bullet: {bullet}')
        finally:
            i18n.set_language('zh_CN')


if __name__ == '__main__':
    unittest.main()
