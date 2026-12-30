"""Offline launcher OCR regressions. No live windows or input."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import entry
from entry import Cue, Flow, classify
from tests import test_entry


START = [('启动游戏', 1100, 590)]
READY = Cue('start', (1100, 590))
# The CN launcher lists this notice and shows a shorter title in its carousel.
NOTICE = '「二分法：回归」技术测试充值返还领取说明'
FEED = [('公告', 86, 421), ('《白银之城》公测常见问题', 185, 480),
        (NOTICE, 229, 522), ('修复与优化说明', 137, 562)]
BANNER = [('法：回归技术测试', 212, 287), ('充值返还领取说明', 302, 320)]


class LauncherNews(unittest.TestCase):
    def test_real_notice_and_banner_allow_only_the_start_button(self):
        for rows in (FEED, BANNER, FEED + BANNER):
            with self.subTest(rows=rows):
                self.assertEqual(classify(rows + START, True), READY)
                self.assertEqual(classify(rows, True), Cue('idle'))
                self.assertFalse(classify(rows + [('启动游戏', 196, 582)], True).point)
                self.assertFalse(classify(rows + START + [('开始游戏', 990, 580)], True).point)
                self.assertEqual(classify(rows + START + [('正在更新', 1070, 600)], True).kind, 'busy')

    def test_release_date_ornament_requires_the_original_banner_and_location(self):
        # OCR at 1366x768 reads the small decorative star near the date as $.
        home = [('白银之城', 95, 44), ('充值返还领取说明', 314, 480),
                ('活动', 88, 547), ('公告', 176, 545), ('开始游戏', 1126, 582)]
        caption = ('全球公测开启', 344, 243)
        date = ('$202612.14', 115, 224)
        self.assertEqual(classify(home + [date, caption], True), Cue('start', (1126, 582)))
        for rows in ([date], [date, ('全球公测开启', 617, 243)],
                     [caption, ('$202612.14', 635, 327)], [caption, ('$202612.15', 115, 224)],
                     [caption, ('$20', 115, 224)], [caption, date, ('￥6', 115, 343)],
                     [caption, date, ('支付', 217, 481)]):
            self.assertEqual(classify(home + rows, True).kind, 'review')

    def test_complete_headlines_and_localized_captions(self):
        for title in ('[二分法：回归」技术测试充值返还领取说明', '[二分法：回归]技术测试充值返还领取说明',
                      '活动奖励兑换', '奖励兑换', '充值活动', '【活动】充值返利活动开启',
                      '限时充值活动公告', '技術測試充值返還領取說明', '活動獎勵兌換',
                      'Top-up Event', 'Reward Exchange'):
            with self.subTest(title=title):
                rows = [(title, 172, 225)]
                self.assertEqual(classify(START + rows, True), READY)
                self.assertEqual(classify(rows + [('Start Game', 1100, 590)], True), READY)
                self.assertEqual(classify(START + [(title, 638, 354)], True).kind, 'review')

    def test_only_neighbouring_fragments_of_one_title_can_join(self):
        split = [('领取说明', 286, 488), ('充值', 166, 485), ('返还', 216, 487)]
        for rows in (split, [('活动', 180, 230), ('充值', 136, 228)],
                     [('奖励', 220, 513), ('兑换', 264, 511)]):
            self.assertEqual(classify(START + rows, True), READY)
        for other in [('活动', 177, 260), ('活动', 340, 225), ('活动', 640, 225)]:
            self.assertEqual(classify(START + [('充值', 136, 225), other], True).kind, 'review')
        for other in [('立即', 88, 225), ('30', 213, 227), ('前往', 95, 226)]:
            self.assertEqual(classify(START + [('充值活动', 138, 225), other], True).kind, 'review')

    def test_real_warnings_anywhere_still_block_even_with_news(self):
        for label in ('充值', '兑换', '支付', '购买', 'Top-up', '付款10元', '立即充值活动',
                      '充值活动确认', '充值返还领取说明，扣款', '是否兑换奖励', '确认', '取消',
                      '「支付」充值返还领取说明', '用户协议', '验证码', '隐私政策', '更新失败',
                      '网络错误', '选择服务器', 'Login', 'Confirm', 'Privacy Policy'):
            for x, y in ((220, 540), (640, 359), (1080, 532)):
                with self.subTest(label=label, point=(x, y)):
                    cue = classify(START + FEED + BANNER + [(label, x, y)], True)
                    self.assertIn(cue.kind, ('review', 'auth', 'server'))
                    self.assertFalse(cue.point)
        for a, b in (('付', '款'), ('确', '认'), ('Top', '-up'), ('用', '户协议')):
            rows = [(b, 230, 545)] + FEED + [(a, 180, 540)]
            self.assertFalse(classify(START + rows, True).point)

    def test_crop_cannot_erase_full_page_warning_or_override_ambiguous_button(self):
        img = np.zeros((720, 1280, 3), np.uint8)
        reader = Mock()
        reader.words.side_effect = [FEED, START]
        self.assertEqual(entry.recognize(img, True, reader), READY)
        self.assertEqual(reader.words.call_count, 2)
        for extra in ([('确认', 635, 405)], [('充值', 190, 600)], START + [('开始游戏', 990, 570)]):
            reader = Mock()
            reader.words.side_effect = [FEED + extra]
            self.assertFalse(entry.recognize(img, True, reader).point)
            reader.words.assert_called_once()
        reader.words.side_effect = [FEED, START + [('支付', 1050, 561)]]
        self.assertFalse(entry.recognize(img, True, reader).point)

    def test_news_is_not_exempt_in_game_or_on_login_receipts(self):
        self.assertTrue(entry.game_text.risk(FEED))
        self.assertFalse(classify(FEED + [('点击进入游戏', 640, 574)]).point)
        self.assertFalse(classify(BANNER + [('剩余天数：20天', 630, 190),
                                            ('点击领取', 640, 560)]).point)

    def test_rotating_banner_does_not_skip_two_frame_check_or_allow_a_second_click(self):
        flow = Flow()
        owner = (101, 202)
        a = classify(START + FEED, True)
        b = classify(START + FEED + BANNER, True)
        self.assertFalse(flow.stable(owner, a))
        self.assertTrue(flow.stable(owner, b))
        self.assertTrue(flow.can_send(owner, b))
        flow.mark(owner, b.kind, 0, b.point)
        self.assertFalse(flow.can_send(owner, a))

    def test_startup_replay_clicks_once_and_only_logs_fixed_codes_on_block(self):
        replay = test_entry.TestEntry().replay
        frames = [(1, classify(START + rows, True)) for rows in (FEED, BANNER) * 4]
        result, clicks, _ = replay(frames + [(12, Cue('world'))] * 12, background=True)
        self.assertEqual(result, entry.READY)
        self.assertEqual(clicks, [(1, READY.point)])
        for warning, code in (('用户协议', 'prompt'), ('确认', 'action_or_error'), ('支付30元', 'risk')):
            cue = classify(START + FEED + [(warning, 640, 379)], True)
            with patch.object(entry, 'trace_ui') as trace:
                result, clicks, _ = replay([(1, cue)] * 3, background=True)
            self.assertIn('已停止', result)
            self.assertEqual(clicks, [])
            trace.assert_called_once_with('entry', 'launcher_review', code)
