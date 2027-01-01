"""Bounty takeover must not adopt rewards from other activities."""
import unittest
from unittest.mock import patch

import street_tasks as st
from tests.test_bounty_flow import Route, END, CASE, DONE


class BountySafety(unittest.TestCase):
    def test_never_claim_an_unrelated_reward_from_cold_start(self):
        for hint in ('历练结束', '领取活跃奖励', '旅馆住宿激励', '消耗精力 30', '消耗空闲行程 20', '邮件'):
            with self.subTest(hint=hint):
                r = Route([(hint, 640, 220), ('领取奖励', 900, 580)])
                with patch.object(st, '_open_menu_entry', return_value=False):
                    out = st.run_bounty(r)
                self.assertNotIn(('click', 900, 580), r.actions)
                self.assertFalse(out.ok)

    def test_lone_generic_all_done_is_not_proof_of_bounty_success(self):
        for status in ('已全部完成', '剩余次数0'):
            with self.subTest(status=status):
                r = Route([('城中漫游', 140, 45), (status, 615, 271)])
                with patch.object(st, '_open_menu_entry', return_value=False):
                    out = st.run_bounty(r)
                self.assertFalse(out.ok)

    def test_claim_recheck_rejects_replaced_activity_at_same_position(self):
        r = Route(CASE + [('领取奖励', 900, 580)], END)
        r.replacements = [[('日常任务', 106, 43), ('领取奖励', 900, 580)]]
        st.run_bounty(r)
        self.assertNotIn(('click', 900, 580), r.actions)

    def test_unchanged_takeover_detail_waits_for_receipt_not_tapping_accept_twice(self):
        detail = [('安保部员', 380, 458), ('悬赏奖励', 570, 285), ('接取悬赏令', 730, 476)]
        r = Route(detail)
        out = st.run_bounty(r, max_steps=6)
        self.assertFalse(out.ok)
        self.assertEqual(r.actions, [('click', 730, 476)])

    def test_generic_map_must_not_travel_to_an_unrelated_dungeon(self):
        r = Route([('滚石的炮火', 993, 41), ('消耗精力:30', 1078, 610), ('快速移动', 1084, 658)])
        with patch.object(st, '_open_menu_entry', return_value=False):
            out = st.run_bounty(r, max_steps=3)
        self.assertFalse(out.ok)
        self.assertNotIn(('click', 1084, 658), r.actions)

    def test_completed_card_followed_by_claim_is_one_order_even_at_limit(self):
        for limit in (1, 3):
            with self.subTest(limit=limit):
                r = Route(DONE, CASE + [('领取悬赏', 900, 580)], [('恭喜获得', 620, 210)], END, END)
                out = st.run_bounty(r, max_orders=limit)
                self.assertTrue(out.ok)
                self.assertEqual(r.actions.count(('click', 900, 580)), 1)
                self.assertEqual(out.claimed, 1)

    def test_post_card_claim_requires_its_own_receipt(self):
        r = Route(DONE, CASE + [('领取悬赏', 900, 580)])
        out = st.run_bounty(r, max_orders=1)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)
        self.assertEqual(r.actions.count(('click', 900, 580)), 1)

    def test_navigation_caption_in_unrelated_page_does_not_authorize_the_reward(self):
        r = Route([('日常任务', 120, 45), ('完成悬赏', 480, 325), ('领取奖励', 900, 580)])
        with patch.object(st, '_open_menu_entry', return_value=False):
            st.run_bounty(r, max_steps=3)
        self.assertNotIn(('click', 900, 580), r.actions)

    def test_cold_map_needs_an_anchor_and_map_recheck_must_keep_it(self):
        travel = [('快速移动', 1084, 658)]
        for first, fresh in ((travel, []), ([('悬赏目标', 1000, 40)]+travel, travel)):
            r = Route(first)
            if fresh:
                r.replacements = [fresh]
            with patch.object(st, '_open_menu_entry', return_value=False):
                out = st.run_bounty(r, max_steps=2)
            self.assertFalse(out.ok)
            self.assertNotIn(('click', 1084, 658), r.actions)

    def test_cold_board_and_tracked_enemy_maps_but_not_general_enemy_preview(self):
        travel = [('快速移动', 1084, 658)]
        self.assertTrue(st._bounty_map(None, [('画万事公契栏1/240+', 1032, 41)] + travel))
        preview = [('敌人预览', 950, 253)] + travel
        self.assertFalse(st._bounty_map(None, preview))
        with patch.object(st, '_find_map_waypoint', return_value=(640, 360)):
            self.assertTrue(st._bounty_map(object(), preview))
            self.assertFalse(st._bounty_map(object(), preview + [('消耗精力 30', 1062, 610)]))
            self.assertFalse(st._bounty_map(object(), [('敌人预览', 550, 240)] + travel))

    def test_claim_with_an_explicit_charge_is_forbidden_even_below_case_heading(self):
        r = Route(CASE + [('消耗精力:30', 1050, 527), ('领取奖励', 900, 580)])
        self.assertFalse(st.run_bounty(r).ok)
        self.assertFalse(r.actions)
