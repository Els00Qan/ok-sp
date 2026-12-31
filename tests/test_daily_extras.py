import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import daily_extras as de
import daily_vision as dv


class FakeReader:
    def __init__(self, frames_words):
        self._frames = list(frames_words)
        self._idx = 0

    def words(self, img, x1, y1, x2, y2):
        if not self._frames:
            return []
        cur = self._frames[min(self._idx, len(self._frames) - 1)]
        if self._idx < len(self._frames) - 1:
            self._idx += 1
        return cur


class FakeRoute:
    def __init__(self, frames_words, *, menu_events_ok=True):
        self.reader = FakeReader(frames_words)
        self.actions = []
        self.menu_events_ok = menu_events_ok

    def frame(self):
        return object()

    def send(self, kind, *args):
        self.actions.append((kind, *args))

    def click(self, x, y):
        self.actions.append(('click', x, y))

    def wait(self, s):
        self.actions.append(('wait', s))

    def home(self):
        self.actions.append(('home',))

    def menu(self, key):
        self.actions.append(('menu_nav', key))
        return self.menu_events_ok if key == 'events' else False


class DailyExtrasTests(unittest.TestCase):
    def test_redline_blocks_spending_gacha_and_auth(self):
        self.assertTrue(de.has_redline([('前往充值', 600, 400)]))
        self.assertTrue(de.has_redline([('破幕十连', 500, 300)]))
        self.assertTrue(de.has_redline([('消耗60哲人石购买礼包', 640, 360)]))
        self.assertTrue(de.has_redline([('请输入验证码登录', 640, 360)]))
        self.assertEqual(de.has_redline([('一键领取', 900, 620), ('今日活跃 100', 300, 120)]), '')

    def test_claim_mail_happy_path(self):
        route = FakeRoute([
            [('邮件', 1100, 120), ('背包', 1000, 120)],
            [('一键领取', 980, 640)],
            [('恭喜获得', 640, 220)],
            [('邮件列表为空', 640, 360)],
            [('邮件列表为空', 640, 360)],
        ])
        out = de.claim_mail(route)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertIn(('click', 1100, 120), route.actions)
        self.assertIn(('click', 980, 640), route.actions)
        self.assertIn(('home',), route.actions)

    def test_claim_mail_aborts_on_redline(self):
        route = FakeRoute([
            [('邮件', 1100, 120)],
            [('特惠礼包', 640, 300), ('立即购买', 640, 420), ('一键领取', 980, 640)],
        ])
        out = de.claim_mail(route)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)
        self.assertNotIn(('click', 980, 640), route.actions)

    def test_claim_menu_rewards_and_event_checkins(self):
        route = FakeRoute([
            # Reputation: menu -> claim -> dismiss_got check -> loop exit check
            [('声望', 300, 200)],
            [('领取奖励', 900, 500)],
            [('声望已满', 640, 360)],
            [('声望已满', 640, 360)],
            # Achievement (missing -> skipped)
            [('菜单', 100, 100)],
            # Exploration: menu -> claim -> dismiss_got check -> loop exit check
            [('探索', 300, 320)],
            [('全部领取', 920, 560)],
            [('无更多奖励', 640, 360)],
            [('无更多奖励', 640, 360)],
        ])
        outs = de.claim_menu_rewards(route)
        self.assertEqual([o.step for o in outs], ['reputation', 'achievement', 'exploration'])
        self.assertEqual(outs[0].claimed, 1)
        self.assertTrue(outs[1].skipped)
        self.assertEqual(outs[2].claimed, 1)

        ev_route = FakeRoute([
            [('开幕签到', 180, 220), ('十四日推演', 180, 300)],
            [('签到', 860, 540)],
            [('今日已签', 860, 540)],
            [('开幕签到', 180, 220), ('十四日推演', 180, 300)],
            [('领取', 880, 560)],
            [('已领取', 880, 560)],
        ])
        ev_out = de.claim_event_checkins(ev_route)
        self.assertTrue(ev_out.ok)
        self.assertEqual(ev_out.claimed, 2)

    def test_telegraph_fills_sends_and_stops_on_done(self):
        route = FakeRoute([
            [('菜单', 100, 100)],
            [('每日发报', 420, 260)],
            [('自动填版', 780, 560)],
            [('发报', 960, 600)],
            [('恭喜获得', 640, 220)],
            [('今日已发报', 640, 360)],
            [('今日已发报', 640, 360)],
        ])
        out = de.run_telegraph(route)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertIn(('click', 780, 560), route.actions)
        self.assertIn(('click', 960, 600), route.actions)

        # Direct takeover on live 4-slot newspaper layout ('未完成版面选稿' -> fills 4 slots -> '交付印版')
        live_route = FakeRoute([
            [('发报', 80, 40), ('收益预估', 60, 95), ('待选讯息', 1020, 50), ('未完成版面选稿', 1107, 664)],
            [('发报', 80, 40), ('待选讯息', 1020, 50), ('未完成版面选稿', 1107, 664)],
            [('发报', 80, 40), ('交付印版', 1107, 664)],
            [('恭喜获得', 640, 220)],
            [('今日已发报', 640, 360)],
            [('今日已发报', 640, 360)],
        ])
        live_out = de.run_telegraph(live_route)
        self.assertTrue(live_out.ok)
        self.assertEqual(live_out.claimed, 1)
        for slot_xy in de.TELEGRAPH_SLOTS:
            self.assertIn(('click', slot_xy[0], slot_xy[1]), live_route.actions)
        self.assertEqual(live_route.actions.count(('click', de.TELEGRAPH_CARDS[0][0], de.TELEGRAPH_CARDS[0][1])), 4)
        self.assertIn(('click', 1107, 664), live_route.actions)
        self.assertNotIn(('click', 80, 40), live_route.actions)

    def test_telegraph_blocks_paid_refresh(self):
        route = FakeRoute([
            [('菜单', 100, 100)],
            [('每日发报', 420, 260)],
            [('付费刷新', 780, 560), ('消耗20哲人石', 780, 590)],
        ])
        out = de.run_telegraph(route)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)

    def test_companion_gifts_uses_heart_detector_and_respects_redline(self):
        route = FakeRoute([
            [('菜单', 100, 100)],  # Not yet on gift page
            [('同谋', 500, 260)],
            [('赠礼', 880, 180)],
            [('赠送', 980, 620)],
            [('赠送', 980, 620)],
            [('今日已达上限', 640, 360)],
            [('今日已达上限', 640, 360)],
        ])
        out = de.run_companion_gifts(route, max_gifts=3, heart_detector=lambda _img: (720, 420))
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertIn(('click', 720, 420), route.actions)
        self.assertIn(('click', 980, 620), route.actions)

        # Direct takeover on live 赠送礼物 screen (with calibrated coral-pink heart badge)
        import numpy as np
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        # Paint coral-pink heart badge (BGR=[111, 111, 255]) in slot 0 and slot 1 top-left corners
        for slot in (0, 1):
            x1 = int(1280 * (0.041 + slot * 0.0492))
            x2 = int(1280 * (0.059 + slot * 0.0492))
            frame[int(720 * 0.796):int(720 * 0.822), x1:x2] = (111, 111, 255)
        self.assertEqual(de.detect_heart_gifts(frame, bgr=True), [(74, 593), (137, 593)])
        self.assertEqual(de.detect_heart_gift(frame, bgr=True), (74, 593))

        # Already on 赠送礼物 page, ignores top-left title at y=40 and stops on 0/3
        live_route = FakeRoute([
            [('赠送礼物', 90, 40), ('默契等级', 1180, 110), ('3/3', 1160, 500), ('请选择要赠送的礼物', 1150, 660)],
            [('赠送礼物', 90, 40), ('3/3', 1160, 500), ('请选择要赠送的礼物', 1150, 660)],
            [('赠送礼物', 90, 40), ('赠送礼物', 1150, 660)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500)],
        ])
        live_route.frame = lambda: frame
        live_out = de.run_companion_gifts(live_route, max_gifts=3)
        self.assertTrue(live_out.ok)
        self.assertEqual(live_out.claimed, 1)
        self.assertIn(('click', 74, 593), live_route.actions)
        self.assertIn(('click', 1150, 660), live_route.actions)
        self.assertNotIn(('click', 90, 40), live_route.actions)

        # Redline when trying to buy a gift
        bad_route = FakeRoute([
            [('菜单', 100, 100)],
            [('同谋', 500, 260)],
            [('赠礼', 880, 180)],
            [('购买礼物', 720, 420), ('赠送', 980, 620)],
        ])
        bad_out = de.run_companion_gifts(bad_route, max_gifts=2)
        self.assertFalse(bad_out.ok)
        self.assertEqual(bad_out.claimed, 0)

    def test_plan_allows_extras_only_and_preserves_defaults(self):
        default_plan = dv.Plan()
        self.assertFalse(default_plan.extra_rewards)
        self.assertFalse(default_plan.telegraph)
        self.assertFalse(default_plan.companion_gift)
        self.assertFalse(default_plan.bounty)
        self.assertFalse(default_plan.street_hunt)
        self.assertFalse(default_plan.has_extras)

        extras_only = dv.Plan(launch=False, rewards=False, estate=False, budget=0, extra_rewards=True)
        self.assertTrue(extras_only.has_extras)
        self.assertFalse(extras_only.launch_only)


if __name__ == '__main__':
    unittest.main()
