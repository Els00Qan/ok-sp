"""Bounty conversations, discovery and settlement are three distinct transitions."""
import sys
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import bounty_flow as flow
import street_tasks as st
import vision


PROMPT = [('F', 632, 375), ('对话', 736, 375)]
SKIP = [('跳过', 1227, 52)]
QUESTION = [('是否跳过本段剧情？', 640, 352), ('取消', 526, 427), ('确认', 754, 427)]
SUMMARY = [('剧情梗概', 640, 215), ('继续观看', 455, 550), ('跳过剧情', 819, 550)]
FOUND = [('挑战成功', 638, 161), ('悬赏目标已发现', 640, 190), ('前往', 640, 658)]
DONE = [('挑战成功', 638, 161), ('悬赏目标已达成', 640, 190), ('返回', 472, 658), ('查看其他悬赏', 808, 658)]
END = [('今日悬赏已完成', 640, 350)]
CASE = [('悬赏缉录', 106, 43), ('悬赏目标', 122, 245), ('已完成1/2', 1178, 630)]


class Route:
    """One recorded screen per grab. The guard can see a different screen."""
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.current = []
        self.actions = []
        self.stop = Event()
        self.plan = SimpleNamespace()
        self.reader = self
        self.stamp = 0
        self.replacements = []
        self.reads = 0
        self.notes = []

    def frame(self):
        self.reads += 1
        self.current = next(self.frames, self.current)
        return self.current

    def words(self, img, x1, y1, x2, y2, *args):
        return [(t, x, y) for t, x, y in img if x1 <= x < x2 and y1 <= y < y2]

    def click(self, x, y, *, nav_check=None, page_check=None, **kw):
        if page_check:
            if page_check(self.replacements.pop(0) if self.replacements else self.current) != (x, y):
                raise RuntimeError('页面或按钮已变化')
            if nav_check and nav_check(self.current) != (x, y):
                raise RuntimeError('未能复核原目标')
        self.actions.append(('click', x, y))

    def send(self, key, *args, page_check=None, **kw):
        if page_check and page_check(self.replacements.pop(0) if self.replacements else self.current) != ():
            raise RuntimeError('页面或按钮已变化')
        self.actions.append((key,))

    def home(self):
        self.actions.append(('home',))

    def wait(self, seconds):
        pass

    def note(self, text):
        self.notes.append(text)


class BountyInvestigationTests(unittest.TestCase):
    def test_dialogue_discovery_then_tracking_is_not_an_order(self):
        r = Route([('8m', 620, 388)], [('3m', 641, 392)], PROMPT, [], SKIP,
                  QUESTION, [], FOUND[:1], FOUND[:2], FOUND, [], CASE, END)
        outcome = st.run_bounty(r)
        self.assertTrue(outcome.ok, r.notes)
        self.assertEqual(outcome.claimed, 0)
        self.assertEqual(r.actions, [('walk',), ('near',), ('F',), ('click', 1227, 52),
                                     ('click', 754, 427), ('click', 640, 658),
                                     ('click', 644, 300), ('home',)])

    def test_dialogue_skip_with_summary_and_multiple_objectives(self):
        r = Route(SKIP, SUMMARY, [], FOUND, CASE, SKIP, FOUND, CASE, DONE, END)
        outcome = st.run_bounty(r)
        self.assertTrue(outcome.ok, r.notes)
        self.assertEqual(outcome.claimed, 1)
        self.assertEqual(r.actions.count(('click', 640, 658)), 2)
        self.assertIn(('click', 819, 550), r.actions)
        self.assertEqual(r.actions.count(('click', 808, 658)), 1)
        self.assertNotIn(('F',), r.actions)

    def test_animation_toast_and_missing_button_do_not_click(self):
        for screen in (FOUND[:1], FOUND[:2], DONE[:2], [('悬赏日标已达成', 630, 469)],
                       [('挑战成坊', 638, 160), ('前往', 640, 658)], FOUND[:2]+DONE[2:]):
            with self.subTest(screen=screen):
                r = Route(screen)
                outcome = st.run_bounty(r)
                self.assertFalse(outcome.ok)
                self.assertEqual(outcome.claimed, 0)
                self.assertEqual(r.actions, [])
                self.assertLess(r.reads, 20)

    def test_animation_and_gaps_before_two_separate_buttons(self):
        r = Route(FOUND[:2], [], FOUND, [], CASE, [('悬赏目标已达成', 639, 468)],
                  [], DONE[:1], DONE[:2], DONE, [], END)
        outcome = st.run_bounty(r)
        self.assertEqual((outcome.ok, outcome.claimed), (True, 1))
        self.assertEqual(r.actions, [('click', 640, 658), ('click', 644, 300), ('click', 808, 658), ('home',)])

    def test_missed_click_retries_only_if_still_same_control(self):
        r = Route(*([FOUND]*7 + [CASE] + [DONE]*7 + [END]))
        outcome = st.run_bounty(r)
        self.assertEqual((outcome.ok, outcome.claimed), (True, 1))
        self.assertEqual(r.actions.count(('click', 640, 658)), 2)
        self.assertEqual(r.actions.count(('click', 808, 658)), 2)

    def test_frozen_dialogue_or_result_cannot_complete_or_spam(self):
        for screen in (PROMPT, SKIP, FOUND, DONE):
            with self.subTest(screen=screen):
                r = Route(screen)
                outcome = st.run_bounty(r)
                self.assertFalse(outcome.ok)
                self.assertEqual(outcome.claimed, 0)
                self.assertLessEqual(len(r.actions), 2)
                self.assertNotIn(('home',), r.actions)

    def test_guard_replaces_the_original_frame_before_press(self):
        for first, other in [(FOUND, DONE), (SKIP, FOUND), (PROMPT, [('F', 632, 375), ('交付', 736, 375)]),
                             (FOUND, FOUND+[('付费刷新', 740, 250)])]:
            with self.subTest(first=first, other=other):
                r = Route(first, END)
                r.replacements = [other]
                outcome = st.run_bounty(r)
                self.assertEqual(outcome.claimed, 0)
                self.assertEqual(r.actions, [('home',)])

    def test_no_story_confirmation_without_our_skip(self):
        self.assertIsNone(flow.detect(None, QUESTION))
        for other in ([('是否领取奖励并跳过剧情', 640, 355), *QUESTION[1:]],
                      [('是否跳过剧情', 640, 351), ('确定', 754, 427)],
                      [('剧情', 640, 307), *QUESTION[1:]], QUESTION+[('充值', 420, 300)]):
            cue = flow.detect(None, other, pending=True)
            self.assertFalse(cue and cue.point)
        r = Route(SKIP, QUESTION)
        self.assertFalse(st.run_bounty(r).ok)
        self.assertEqual(r.actions.count(('click', 754, 427)), 1)

    def test_only_talk_on_the_bound_interaction_row(self):
        for words in ([('F', 632, 375), ('领取', 738, 375)],
                      [('F', 632, 375), ('万事公契栏', 748, 375)],
                      [('F', 632, 375), ('对话', 86, 205)],
                      [('E', 632, 375), ('交谈', 712, 374)], PROMPT[1:],
                      PROMPT+[('商店', 793, 371)], PROMPT+[('开启', 780, 375)]):
            cue = flow.detect(None, words, approaching=True)
            self.assertFalse(cue and cue.kind == 'talk')
        with patch.object(vision, 'interaction_label', return_value='G'):
            self.assertEqual(flow.detect(None, [('G', 632, 375), ('愁眉苦脸的警员', 750, 375)]), flow.Cue('talk'))
            self.assertNotEqual(flow.detect(None, PROMPT), flow.Cue('talk'))

    def test_target_prompt_beats_combat_dot_and_navigation(self):
        r = Route(PROMPT+[('3m', 495, 300), ('宣战', 1220, 520)], SKIP, FOUND, END)
        with patch.object(st, '_detect_red_lockon', return_value=(645, 315)):
            outcome = st.run_bounty(r, combat_hook=lambda *_: self.fail('unexpected combat'))
        self.assertTrue(outcome.ok)
        self.assertEqual(r.actions[0], ('F',))
        self.assertNotIn(('attack',), r.actions)

    def test_distant_story_marker_does_not_override_local_target(self):
        self.assertIsNone(st._find_target_marker([('655m', 739, 396)]))
        self.assertEqual(st._find_target_marker([('655m', 643, 396), ('4m', 520, 412)]), (4, 520, 412))
        r = Route([('8m', 495, 380)], PROMPT, SKIP, FOUND, END)
        st.run_bounty(r)
        self.assertEqual(r.actions[:2], [('turn_left',), ('F',)])

    def test_combat_and_discovery_are_distinct(self):
        r = Route([('击败所有敌人：0/3', 124, 215)], FOUND, CASE, DONE, END)
        combat = []
        outcome = st.run_bounty(r, combat_hook=lambda _, tag: combat.append(tag))
        self.assertEqual(combat, ['bounty_fight'])
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.claimed, 1)
        self.assertEqual(st.bounty_combat_settled(r, SKIP), 'dialogue')
        self.assertEqual(st.bounty_combat_settled(r, FOUND), 'step')

    def test_real_template_position_and_blank_image(self):
        frame = np.zeros((1440, 2560, 3), dtype=np.uint8)
        self.assertIsNone(flow.skip_icon(frame))
        h, w = vision.ANCHORS['arrows'].shape
        arrow = cv2.cvtColor(vision.ANCHORS['arrows'], cv2.COLOR_GRAY2BGR)
        frame[80:80+h, 2430:2430+w] = arrow
        self.assertEqual(flow.skip_icon(frame), (round((2430+w//2)/2), round((80+h//2)/2)))

    def test_remaining_charges_and_combat_markers_are_not_receipts(self):
        for foreign in ([('5m', 602, 397)], [('击败所有敌人：0/3', 127, 210)],
                        [('战斗失败', 640, 300)], SKIP, PROMPT, FOUND):
            with self.subTest(foreign=foreign):
                r = Route(DONE, foreign)
                outcome = st.run_bounty(r, max_orders=1)
                self.assertFalse(outcome.ok)
                self.assertEqual(outcome.claimed, 0)
                self.assertEqual(r.actions, [('click', 808, 658)])

    def test_prompt_after_approach_uses_actual_interaction_row(self):
        for text in ('窗|对话', '画对话', '面愁眉苦脸的警员', '交谈', '与愁眉苦脸的警员对话'):
            with self.subTest(text=text):
                r = Route([('13m', 678, 410)], [('F', 630, 376), (text, 725, 375)],
                          SKIP, FOUND, CASE, END)
                self.assertTrue(st.run_bounty(r).ok)
                self.assertEqual(r.actions[:3], [('walk',), ('F',), ('click', 1227, 52)])

    def test_non_talk_prompt_blocks_motion_attack_and_rewards(self):
        for text in ('领取奖励', '画|交付', '打开宝箱', '观察', '调查'):
            with self.subTest(text=text):
                r = Route([('6m', 680, 420), ('F', 632, 375), (text, 732, 375)])
                with patch.object(st, '_detect_red_lockon', return_value=(643, 390)):
                    self.assertFalse(st.run_bounty(r).ok)
                self.assertFalse(r.actions)

    def test_crop_cannot_override_explicit_board_or_competing_choices(self):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        cropped = SimpleNamespace(words=lambda *_: PROMPT[1:])
        for row in ('画|万事公契栏', '窗万事公契栏', '领取奖励', '提交'):
            self.assertNotEqual(flow.detect(img, [PROMPT[0], (row, 725, 375)], cropped,
                                            approaching=True), flow.Cue('talk'))
        self.assertEqual(flow.detect(img, PROMPT[:1], cropped, approaching=True), flow.Cue('talk'))

    def test_story_guard_cancels_confirmation_on_crop_conflict(self):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        for wrong in ([], QUESTION+[('消耗30点', 630, 330)], QUESTION+[('同意', 641, 427)]):
            crop = SimpleNamespace(words=lambda *_: wrong)
            self.assertEqual(flow.detect(img, QUESTION, crop, pending=True), flow.WAIT)
        crop = SimpleNamespace(words=lambda *_: QUESTION)
        self.assertEqual(flow.detect(img, QUESTION, crop, pending=True), flow.Cue('confirm', (754, 427)))
        r = Route(QUESTION+[('6m', 621, 387)])
        self.assertFalse(st.run_bounty(r).ok)
        self.assertEqual(r.actions, [])

    def test_summary_can_lead_to_verified_skip_question(self):
        r = Route(SKIP, SUMMARY, QUESTION, [], FOUND, CASE, END)
        self.assertTrue(st.run_bounty(r).ok)
        self.assertEqual(r.actions[1:4], [('click', 819, 550), ('click', 754, 427), ('click', 640, 658)])

    def test_case_heading_waits_for_controls_and_guard_rejects_replacement(self):
        r = Route(CASE[:1], CASE, END)
        r.replacements = [FOUND]
        self.assertTrue(st.run_bounty(r).ok)
        self.assertEqual(r.actions, [('home',)])
        r = Route(CASE)
        self.assertFalse(st.run_bounty(r).ok)
        self.assertEqual(r.actions, [('click', 644, 300)]*2)

    def test_follow_case_track_and_map_then_second_target(self):
        track = CASE+[('追踪调查', 1082, 658)]
        travel = [('快速移动', 1084, 658)]
        r = Route(PROMPT, SKIP, FOUND, CASE, track, travel, [],
                  [('13m', 690, 380)], [('4m', 625, 384)], PROMPT, SKIP, DONE, CASE)
        out = st.run_bounty(r, max_orders=1)
        self.assertEqual((out.ok, out.claimed), (True, 1), r.notes)
        self.assertEqual(r.actions, [('F',), ('click', 1227, 52), ('click', 640, 658),
                                     ('click', 644, 300), ('click', 1082, 658),
                                     ('click', 1084, 658), ('walk',), ('near',), ('F',),
                                     ('click', 1227, 52), ('click', 808, 658), ('home',)])

    def test_button_at_same_position_is_not_a_valid_replacement(self):
        track = CASE+[('追踪调查', 1082, 658)]
        r = Route(track, END)
        r.replacements = [[('快速移动', 1082, 658)]]
        self.assertTrue(st.run_bounty(r).ok)
        self.assertEqual(r.actions, [('home',)])

    def test_lost_claim_does_not_count_an_order(self):
        r = Route(CASE + [('领取奖励', 900, 580)])
        outcome = st.run_bounty(r)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.claimed, 0)
        self.assertEqual(r.actions, [('click', 900, 580)])

    def test_stop_before_press_and_initial_redline_never_recover(self):
        r = Route(PROMPT)
        r.stop.set()
        self.assertFalse(st.run_bounty(r).ok)
        self.assertFalse(r.actions)
        r = Route([('付费刷新', 900, 580)])
        self.assertFalse(st.run_bounty(r).ok)
        self.assertFalse(r.actions)

    def test_ambiguous_buttons_dim_text_and_late_animation_wait(self):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = SimpleNamespace(words=lambda *_: FOUND[2:])
        self.assertEqual(flow.detect(img, FOUND, reader), flow.WAIT)
        img[649:669, 640:648, 1] = 244
        self.assertEqual(flow.detect(img, FOUND, reader), flow.Cue('step', (640, 658)))
        self.assertEqual(flow.detect(img, FOUND[:2]+DONE[2:], reader), flow.WAIT)
        self.assertEqual(flow.detect(img, FOUND[:2]+[('前往', 640, 682)], reader), flow.WAIT)
        self.assertEqual(flow.detect(img, FOUND+[('前往', 643, 655)], reader), flow.WAIT)
        self.assertEqual(flow.detect(img, FOUND[:2]+[('前径', 640, 657)], reader), flow.Cue('step', (640, 657)))

    def test_battle_hook_does_not_stop_on_a_lone_talk_label(self):
        r = Route()
        self.assertIsNone(st.bounty_combat_settled(r, [('对话', 743, 375)]))
        with patch.object(flow, 'skip_icon', return_value=(1229, 52)):
            self.assertEqual(st.bounty_combat_settled(r, []), 'dialogue')

    def test_single_red_object_can_only_request_a_local_war_reread(self):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = SimpleNamespace(words=lambda *_: [('宣战', 1218, 523)])
        with patch.object(st, '_detect_red_lockon', return_value=(624, 353)):
            self.assertFalse(st._can_challenge(img, [('抓取', 1220, 522)], reader))
            self.assertTrue(st._can_challenge(img, [('战', 1220, 522)], reader))
            self.assertFalse(st._can_challenge(img, [], reader, (13, 658, 389)))
            reader.words = lambda *_: []
            self.assertFalse(st._can_challenge(img, [], reader))

    def test_challenge_cancelled_when_a_talk_prompt_appears_before_input(self):
        war = [('宣战', 1218, 523)]
        r = Route(war, PROMPT, SKIP, FOUND, END)
        r.replacements = [PROMPT]
        out = st.run_bounty(r, combat_hook=lambda *_: self.fail('premature battle'))
        self.assertTrue(out.ok, r.notes)
        self.assertEqual(r.actions, [('F',), ('click', 1227, 52), ('click', 640, 658), ('home',)])

    def test_attack_hands_over_to_discovery_without_calling_battle(self):
        r = Route([('宣战', 1218, 522)], FOUND, CASE, END)
        out = st.run_bounty(r, combat_hook=lambda *_: self.fail('already discovered'))
        self.assertTrue(out.ok)
        self.assertEqual(r.actions, [('attack',), ('click', 640, 658), ('click', 644, 300), ('home',)])

    def test_already_in_combat_never_reopens_a_challenge(self):
        r = Route([('宣战', 1218, 522), ('击败所有敌人：0/3', 135, 250)], DONE, END)
        fights = []
        out = st.run_bounty(r, combat_hook=lambda _, tag: fights.append(tag))
        self.assertTrue(out.ok)
        self.assertEqual(fights, ['bounty_fight'])
        self.assertNotIn(('attack',), r.actions)

    def test_unresponsive_turn_or_approach_stops_before_repeating_forever(self):
        for x in (440, 650):
            r = Route([('4m', x, 410)])
            out = st.run_bounty(r)
            self.assertFalse(out.ok)
            self.assertIn('距离未变化', out.detail)
            self.assertLessEqual(len(r.actions), 6)
            self.assertNotIn(('home',), r.actions)

    def test_map_takeover_requires_travel_question_not_a_shared_button(self):
        travel = [('悬赏目标', 1000, 40), ('快速移动', 1082, 658)]
        confirm = [('是否快速移动至目标附近', 641, 354), *QUESTION[1:]]
        r = Route(travel, confirm, [], PROMPT, SKIP, FOUND, CASE, END)
        out = st.run_bounty(r)
        self.assertTrue(out.ok, r.notes)
        self.assertEqual(r.actions[:3], [('click', 1082, 658), ('click', 754, 427), ('F',)])
        for unsafe in (QUESTION, confirm+[('消耗30点', 626, 316)], confirm[::2],
                       confirm+[('付费刷新', 630, 307)], confirm+[('放弃奖励', 729, 376)]):
            with self.subTest(unsafe=unsafe):
                r = Route(travel, unsafe)
                self.assertFalse(st.run_bounty(r).ok, r.notes)
                self.assertEqual(r.actions, [('click', 1082, 658)])
        r = Route(travel, confirm)
        self.assertFalse(st.run_bounty(r).ok)
        self.assertEqual(r.actions.count(('click', 754, 427)), 1)

    def test_wrong_fresh_confirmation_same_position_never_clicks(self):
        travel = [('悬赏目标', 1000, 40), ('快速移动', 1082, 658)]
        confirm = [('是否快速移动至目标附近', 641, 354), *QUESTION[1:]]
        r = Route(travel, confirm, QUESTION)
        r.replacements = [travel, QUESTION]
        self.assertFalse(st.run_bounty(r).ok)
        self.assertEqual(r.actions, [('click', 1082, 658)])

    def test_failed_tracking_is_not_a_successful_order(self):
        track = CASE+[('追踪调查', 1082, 658)]
        r = Route(track, [('付费刷新', 642, 350)])
        out = st.run_bounty(r)
        self.assertFalse(out.ok)
        self.assertFalse(out.skipped)
        self.assertEqual(r.actions, [('click', 1082, 658)])

    def test_outcomes_do_not_write_a_failed_bounty_checkpoint(self):
        import daily
        r = Route(FOUND)
        r.plan = SimpleNamespace(extra_rewards=False, telegraph=False, companion_gift=False,
                                 bounty=True, street_hunt=True, auto_combat=False)
        r.free = 0
        r.book = SimpleNamespace(completed_steps=set())
        with patch.object(daily.roam, 'checkpoint') as checkpoint, patch.object(st, 'run_street_hunt') as hunt:
            with self.assertRaises(daily.roam.ReviewRequired):
                daily.Route._run_daily_extras(r, lambda _:False)
            checkpoint.assert_not_called()
            hunt.assert_not_called()
        self.assertEqual(r.book.completed_steps, set())
        self.assertEqual(r.free, 0)


if __name__ == '__main__':
    unittest.main()
