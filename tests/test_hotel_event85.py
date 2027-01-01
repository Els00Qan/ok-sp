"""QA85 offline positive & negative unit tests for PhoneEvent and hotel_event_guard.

All test fixtures are synthetic offline OCR rows and synthetic numpy frames
(no external files, no network, no live game control, no copied upstream assets).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np

import hotel_event_guard as event_guard
from hotel_route import PhoneEvent


class PhoneEventPreservedAndHardenedTests(unittest.TestCase):
    def setUp(self):
        self.event = PhoneEvent()
        self.room = '7/12'
        self.rows = [
            ('随机事件', 546, 256),
            ('地狱厨神', 440, 567),
            ('哈哈，我会为您准备双份的肉汁，请尽情享用！', 558, 595),
        ]
        self.choices = []
        self.reader = Mock()
        self.reader.words.side_effect = lambda img, x, *a: {
            19: [(self.room, 56, 113)],
            477: self.rows[:1],
            330: self.rows,
            775: self.choices,
        }[x]

    def see(self, now: float):
        return self.event.observe(object(), None, self.reader, now)

    # ---------- Positive: preserve all 5 original explicit free choices & deduplication ----------

    def test_takeover_requires_shifted_fraction_and_verifiable_dialogue(self):
        self.reader.words.side_effect = lambda img, x, *a: {
            19: [(self.room, 56, 103)], 477: self.rows[:1],
            330: self.rows, 775: self.choices,
        }[x]
        probe = lambda: self.event.takeover_room(object(), None, self.reader)
        self.room = '7/8'
        self.assertEqual(probe(), (7, 8))
        self.assertIsNone(self.event.pending)
        self.assertIsNone(self.event.floor)
        self.assertFalse(self.see(1.).action)
        self.assertEqual(self.see(1.4).action, 'click')
        for self.room in ('8/8', '9/8', '0/8', '7/10', '7', '7/8?'):
            self.assertIsNone(probe())
        self.room = '7/8'
        self.choices = [('支付100', 860, 353)]
        self.assertIsNone(probe())

    def test_regular_room_header_cannot_defer_settings_on_its_own(self):
        self.assertIsNone(self.event.takeover_room(object(), None, self.reader))

    def test_single_source_of_truth_between_phone_event_and_guard(self):
        self.assertIs(PhoneEvent.MEALS, event_guard.MEALS)
        self.assertIs(PhoneEvent.LUGGAGE, event_guard.LUGGAGE)
        self.assertIs(PhoneEvent.GUEST, event_guard.GUEST)
        self.assertIs(PhoneEvent.QUIZ, event_guard.QUIZ)
        self.assertIs(PhoneEvent.FRIEND, event_guard.FRIEND)
        self.assertIs(PhoneEvent.FRIEND_LINE, event_guard.FRIEND_LINE)
        self.assertIs(PhoneEvent.GUEST_LINE, event_guard.GUEST_LINE)
        self.assertIs(PhoneEvent.QUIZ_INTRO, event_guard.QUIZ_INTRO)
        self.assertIs(PhoneEvent.MENU_LINE, event_guard.MENU_LINE)

    def test_preserved_five_free_choices_all_work_unchanged(self):
        # 1. 地狱厨神 -> 食肉者狂欢 (index 0)
        self.choices = [('食肉者狂欢', 908, 347), ('减脂沙拉', 901, 393)]
        self.rows[1:] = self.choices + [('地狱厨神', 440, 567), (PhoneEvent.MENU_LINE, 610, 595)]
        self.assertFalse(self.see(1.0).action)
        step = self.see(1.3)
        self.assertEqual((step.action, step.point), ('click', (1816, 694)))
        self.assertTrue(self.event.still_valid(object(), self.reader))

        # 2. 行李寄存处 -> 华贵行李箱 (index 0)
        self.event = PhoneEvent()
        self.choices = [('华贵行李箱', 907, 347), ('破旧行李箱', 907, 393)]
        luggage_line = '一件是镶嵌着家徽浮雕的华贵行李箱，一件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件？'
        self.rows[1:] = self.choices + [('行李寄存处', 441, 567), (luggage_line, 619, 595)]
        self.assertFalse(self.see(1.0).action)
        step = self.see(1.3)
        self.assertEqual((step.action, step.point), ('click', (1814, 694)))
        self.assertTrue(self.event.still_valid(object(), self.reader))

        # 3. 希尔伯特旅馆（老朋友建议）-> 低风险的债券 (index 0)
        self.event = PhoneEvent()
        self.choices = [('低风险的债券', 914, 325), ('中风险的指数', 913, 371), ('高风险的期货', 914, 416)]
        self.rows[1:] = self.choices + [('希尔伯特旅馆', 454, 567), (PhoneEvent.FRIEND_LINE, 638, 595)]
        self.assertFalse(self.see(1.0).action)
        step = self.see(1.3)
        self.assertEqual((step.action, step.point), ('click', (1828, 650)))
        self.assertTrue(self.event.still_valid(object(), self.reader))

        # 4. 迷路的客人 -> 建议住下 (index 1)
        img = np.zeros((720, 1280, 3), np.uint8)
        img[666:672, 637:643] = (108, 174, 203)
        guest_opts = [('无能为力', 900, 347), ('建议住下', 901, 393)]
        guest_map = {
            19: [('7/12', 50, 103)],
            380: [('迷路的客人', 446, 567)],
            775: guest_opts[:],
            330: guest_opts + [('迷路的客人', 446, 567), (PhoneEvent.GUEST_LINE, 552, 595)],
        }
        g_reader = Mock()
        g_reader.words.side_effect = lambda _img, x, *a: guest_map.get(x, [])
        ev_guest = PhoneEvent()
        self.assertFalse(ev_guest.observe(img, None, g_reader, 1.0).action)
        step = ev_guest.observe(img, None, g_reader, 1.4)
        self.assertEqual((step.action, step.point), ('click', (1802, 786)))
        self.assertTrue(ev_guest.still_valid(img, g_reader))

        # 5. 主持人（知识竞赛）-> 反向竞答 (index 1)
        quiz_opts = [('参与竞答', 900, 347), ('反向竞答', 900, 393)]
        quiz_map = {
            19: [('3/12', 49, 102)],
            380: [('主持人', 433, 567)],
            775: quiz_opts[:],
            330: quiz_opts + [('主持人', 433, 567), (PhoneEvent.QUIZ_INTRO, 592, 595)],
        }
        q_reader = Mock()
        q_reader.words.side_effect = lambda _img, x, *a: quiz_map.get(x, [])
        ev_quiz = PhoneEvent()
        self.assertFalse(ev_quiz.observe(img, None, q_reader, 1.0).action)
        step = ev_quiz.observe(img, None, q_reader, 1.4)
        self.assertEqual((step.action, step.point), ('click', (1800, 786)))
        self.assertTrue(ev_quiz.still_valid(img, q_reader))

    def test_post_choice_closing_dialogue_allows_exact_lingering_chosen_group_only(self):
        # Select verified free meal first and record it.
        self.choices = [('食肉者狂欢', 908, 347), ('减脂沙拉', 901, 393)]
        self.rows[1:] = self.choices + [('地狱厨神', 440, 567), (PhoneEvent.MENU_LINE, 610, 595)]
        self.assertFalse(self.see(1.0).action)
        self.assertEqual(self.see(1.3).point, (1816, 694))
        self.event.record(1.3)

        # Re-presenting the already-chosen menu on the same floor must NEVER click again.
        self.rows[1:] = self.choices + [('地狱厨神', 440, 567), (PhoneEvent.MENU_LINE, 610, 595)]
        self.assertFalse(self.see(2.6).action)
        self.assertFalse(self.event.still_valid(object(), self.reader))

        # Clean closing dialogue with the exact same already-chosen meal group still in right column advances.
        self.rows[1:] = [('地狱厨神', 440, 567), ('哈哈，我会为您准备双份的肉汁，请尽情享用！', 558, 595)]
        self.assertFalse(self.see(3.0).action)
        step = self.see(3.4)
        self.assertEqual((step.action, step.point), ('click', (1282, 1338)))
        self.assertTrue(self.event.still_valid(object(), self.reader))

        # Any extra cost/unknown option in the right column must immediately block even after chosen=True.
        for i, bad_right in enumerate((
            self.choices + [('支付', 980, 345)],
            [('未知选项', 910, 370)],
            [('华贵行李箱', 907, 347), ('破旧行李箱', 907, 393)],
        )):
            with self.subTest(bad_right=bad_right):
                self.choices = list(bad_right)
                self.assertFalse(self.event.still_valid(object(), self.reader))
                res = self.see(4.0 + i)
                self.assertFalse(res.action)
                self.assertIn('手动', res.label)

    # ---------- Negative / Regression: reproducible PhoneEvent safety defects ----------

    def test_hidden_choice_or_price_in_right_column_blocks_phone_dialogue_advance(self):
        # Regression: coarse 330..1260 scan misses a faint option/price in 775..1260.
        # PhoneEvent must independently check 775..1260 and refuse to advance dialogue.
        for hidden in (
            [('支付500', 915, 371)],
            [('基础保险', 910, 347), ('尊享保险', 910, 393)],
            [('确认购买', 920, 380)],
            [('有代价', 910, 350)],
        ):
            with self.subTest(hidden=hidden):
                self.event = PhoneEvent()
                self.choices = list(hidden)
                self.assertFalse(self.see(1.0).action)
                res = self.see(1.3)
                self.assertFalse(res.action)
                self.assertIn('手动', res.label)
                self.assertFalse(self.event.still_valid(object(), self.reader))

    def test_still_valid_rejects_late_appearing_choice_column_overlay(self):
        # Clean dialogue becomes pending, then an option appears in 775..1260 before click.
        self.assertFalse(self.see(1.0).action)
        self.assertEqual(self.see(1.3).action, 'click')
        self.assertTrue(self.event.still_valid(object(), self.reader))
        self.choices = [('未知选项', 910, 370)]
        self.assertFalse(self.event.still_valid(object(), self.reader))

    def test_risk_cost_currency_loss_and_combat_lines_force_manual(self):
        risky_lines = (
            '只需付费500银币即可体验特别服务。',
            '这项决定会扣除30%精力，请谨慎考虑。',
            '听筒里传来低语：接受条件会失去一件道具。',
            '警告：继续前进可能触发战斗！',
            '本次服务需要付钱，完成后不可退款。',
            '是否立即下注参与本轮对局？',
            '当前生命值-200，建议先恢复状态。',
            '确认后将直接退房并结束本次旅馆行程。',
        )
        for line in risky_lines:
            with self.subTest(line=line):
                self.event = PhoneEvent()
                self.choices = []
                self.rows = [('随机事件', 546, 256), ('希尔伯特旅馆', 454, 567), (line, 600, 595)]
                self.assertFalse(self.see(1.0).action)
                res = self.see(1.3)
                self.assertFalse(res.action)
                self.assertIn('手动', res.label)

    def test_non_event_shop_and_selection_speakers_never_advance(self):
        for bad_speaker in ('商店', '补给商店', '退房', '结算', '礼宾卡选择', '纪念品选择', '催化剂选择'):
            with self.subTest(bad_speaker=bad_speaker):
                self.event = PhoneEvent()
                self.choices = []
                self.rows = [('随机事件', 546, 256), (bad_speaker, 440, 567), ('欢迎光临，请查看当前页面内容。', 600, 595)]
                self.assertFalse(self.see(1.0).action)
                res = self.see(1.3)
                self.assertFalse(res.action)
                self.assertIn('手动', res.label)

    def test_unknown_multi_option_and_loss_events_never_guess_first_or_price(self):
        # Unverified events with 2-3 options (including all-cost, all-combat, spend-risk, or unknown safe-looking)
        # must NEVER be auto-clicked by PhoneEvent (no first-option fallback, no random pick).
        scenarios = (
            ('神秘访客', '门外传来急促的敲门声，你打算怎么办？', [('选项甲', 905, 347), ('选项乙', 905, 393)]),
            ('旅馆服务员', '请问您需要哪项额外服务？', [('免费方案', 905, 347), ('付费升级', 905, 393)]),
            ('希尔伯特旅馆', '一段未收录的新随机事件对白。', [('继续调查', 905, 347), ('立刻离开', 905, 393)]),
            ('奇怪的推销员', '三档方案任君挑选。', [('廉价档', 905, 325), ('标准档', 905, 371), ('豪华档', 905, 416)]),
        )
        for speaker, line, opts in scenarios:
            with self.subTest(speaker=speaker, opts=opts):
                self.event = PhoneEvent()
                self.choices = list(opts)
                self.rows = [('随机事件', 546, 256)] + list(opts) + [(speaker, 440, 567), (line, 600, 595)]
                self.assertFalse(self.see(1.0).action)
                res = self.see(1.3)
                self.assertFalse(res.action)
                self.assertIn('手动', res.label)

    def test_obscured_crest_still_blocks_hidden_choice_column(self):
        img = np.zeros((720, 1280, 3), np.uint8)
        rows = [('件', 507, 223), ('希尔伯特旅馆', 453, 567), ('客房的座机响起，你接起听筒。', 619, 595)]
        hidden = [('任意选项', 910, 370)]
        reader = Mock()
        reader.words.side_effect = lambda _img, x, *a: {
            477: [],
            19: [('3/12', 50, 103)],
            330: rows,
            775: hidden,
        }.get(x, [])
        ev = PhoneEvent()
        with patch('hotel_route.PhoneEvent.phone_crest', return_value=(467, 216)):
            self.assertFalse(ev.observe(img, None, reader, 1.0).action)
            res = ev.observe(img, None, reader, 1.4)
            self.assertFalse(res.action)
            self.assertIn('手动', res.label)


class ReadOnlyEventClassifierTests(unittest.TestCase):
    def test_classifier_allows_only_five_verified_free_events(self):
        cases = (
            ('地狱厨神', PhoneEvent.MENU_LINE, PhoneEvent.MEALS, 0),
            (
                '行李寄存处',
                '一件是镶嵌着家徽浮雕的华贵行李箱，一件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件？',
                PhoneEvent.LUGGAGE,
                0,
            ),
            ('迷路的客人', PhoneEvent.GUEST_LINE, PhoneEvent.GUEST, 1),
            ('主持人', PhoneEvent.QUIZ_INTRO, PhoneEvent.QUIZ, 1),
            ('希尔伯特旅馆', PhoneEvent.FRIEND_LINE, PhoneEvent.FRIEND, 0),
        )
        for speaker, line, opts, expected_idx in cases:
            with self.subTest(speaker=speaker):
                rep = event_guard.classify_event_safety(speaker, line, opts)
                self.assertEqual(rep.decision, 'allow_verified_free')
                self.assertEqual(rep.choice_index, expected_idx)

    def test_classifier_marks_risk_and_unverified_events_manual_never_guessing(self):
        risk_cases = (
            ('补给商店', '欢迎选购商品', ('道具A', '道具B')),
            ('旅馆来客', '接受需要付费300银币', ('接受', '拒绝')),
            ('神秘声音', '以下两项均可能触发战斗', ('迎战A', '迎战B')),
            ('推销员', '请选择方案', ('500', '1000')),
        )
        for speaker, line, opts in risk_cases:
            with self.subTest(kind='risk', speaker=speaker):
                rep = event_guard.classify_event_safety(speaker, line, opts)
                self.assertEqual(rep.decision, 'manual_risk')
                self.assertIsNone(rep.choice_index)

        unverified_cases = (
            ('未知访客', '一段没有实录核验的新事件对白', ('方案一', '方案二')),
            ('希尔伯特旅馆', '未核实的通用旁白事件', ('选项A', '选项B', '选项C')),
        )
        for speaker, line, opts in unverified_cases:
            with self.subTest(kind='unverified', speaker=speaker):
                rep = event_guard.classify_event_safety(speaker, line, opts)
                self.assertEqual(rep.decision, 'manual_unverified')
                self.assertIsNone(rep.choice_index)


if __name__ == '__main__':
    unittest.main()
