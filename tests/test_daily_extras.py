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

    def drag(self, x1, y1, x2, y2):
        self.actions.append(('drag', x1, y1, x2, y2))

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

        # Direct takeover on live 4-slot newspaper layout ('未完成版面选稿' -> drag 4 slots -> '交付印版' -> '离开印版/确认' -> '顺利发行/完成工作')
        live_route = FakeRoute([
            [('发报', 80, 40), ('收益预估', 60, 95), ('待选讯息', 1020, 50), ('未完成版面选稿', 1107, 664)],
            [('发报', 80, 40), ('待选讯息', 1020, 50), ('未完成版面选稿', 1107, 664)],
            [('发报', 80, 40), ('交付印版', 1107, 664)],
            [('离开印版', 640, 280), ('是否确认交付印版？', 640, 355), ('取消', 525, 427), ('确认', 750, 427)],
            [('顺利发行', 1130, 50), ('完成工作', 1139, 659)],
            [('恭喜获得', 640, 220)],
            [('今日已发报', 640, 360)],
        ])
        live_out = de.run_telegraph(live_route)
        self.assertTrue(live_out.ok)
        self.assertEqual(live_out.claimed, 1)
        top_card = de.TELEGRAPH_CARDS[0]
        for slot_xy in de.TELEGRAPH_SLOTS:
            self.assertIn(('drag', top_card[0], top_card[1], slot_xy[0], slot_xy[1]), live_route.actions)
        self.assertIn(('click', 1107, 664), live_route.actions)
        self.assertIn(('click', 750, 427), live_route.actions)
        self.assertIn(('click', 1139, 659), live_route.actions)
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

        # Full Xicheng-Z visit flow: Esc -> 同谋 -> 赠礼 -> 确认传送 -> 对话(F) -> 赠送礼物(F) -> 选红心 -> 赠送
        visit_route = FakeRoute([
            [('菜单', 100, 100)],
            [('同谋', 755, 400)],
            [('赠礼', 548, 175)],
            [('是否前往向阿芙拉赠送礼物？', 640, 350), ('确认', 750, 425)],
            [('对话', 760, 400)],
            [('赠送礼物', 1010, 420)],
            [('赠送礼物', 90, 40), ('3/3', 1160, 500)],
            [('赠送礼物', 90, 40), ('赠送', 1150, 660)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500)],
        ])
        visit_route.frame = lambda: frame
        visit_out = de.run_companion_gifts(visit_route, max_gifts=3)
        self.assertTrue(visit_out.ok)
        self.assertEqual(visit_out.claimed, 1)
        self.assertIn(('click', de.GIFT_INVITE_XY[0], de.GIFT_INVITE_XY[1]), visit_route.actions)
        self.assertIn(('click', 750, 425), visit_route.actions)
        self.assertEqual(visit_route.actions.count(('F',)), 2)
        self.assertIn(('click', 74, 593), visit_route.actions)
        self.assertIn(('click', 1150, 660), visit_route.actions)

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

    def test_open_menu_entry_ignores_menu_shop_tiles_and_flips_to_page2(self):
        # Menu Page 1 contains 商城 and 破幕 tiles alongside 同谋: must still open 同谋.
        page1_rows = [('商城', 780, 290), ('破幕', 900, 290), ('同谋', 755, 380), ('待办事项', 370, 290)]
        route_p1 = FakeRoute([page1_rows])
        self.assertTrue(de._open_menu_entry(route_p1, de._GIFT_ENTRY))
        self.assertIn(('click', 755, 380), route_p1.actions)
        self.assertNotIn(('click', de.MENU_NEXT_PAGE_XY[0], de.MENU_NEXT_PAGE_XY[1]), route_p1.actions)

        # Menu Page 1 lacks 发报; must click '>' (1120, 343) to reach Menu Page 2 and click 发报.
        page2_rows = [('合成', 225, 290), ('悬赏缉录', 300, 290), ('发报', 225, 380), ('雀鸟邮件', 755, 290)]
        route_p2 = FakeRoute([page1_rows, page2_rows])
        self.assertTrue(de._open_menu_entry(route_p2, de._TELEGRAPH_ENTRY))
        self.assertIn(('click', de.MENU_NEXT_PAGE_XY[0], de.MENU_NEXT_PAGE_XY[1]), route_p2.actions)
        self.assertIn(('click', 225, 380), route_p2.actions)

    def test_bounty_registered_as_standalone_manual_task(self):
        import task_view
        self.assertIn('bounty', task_view.TASKS)
        self.assertEqual(task_view.TASKS['bounty'].group, 'manual')
        self.assertEqual(task_view.TASKS['bounty'].name, '自动悬赏缉录')
        self.assertIn('street_hunt', task_view.TASKS)
        self.assertEqual(task_view.TASKS['street_hunt'].group, 'manual')
        self.assertEqual(task_view.TASKS['street_hunt'].name, '自动刷狼人（街头狩猎）')

    def test_click_point_refreshes_frame_and_uses_nav_check_when_supported(self):
        class NavRoute:
            def __init__(self):
                self.stamp = 0.0
                self.frames = 0
                self.calls = []

            def frame(self):
                self.frames += 1
                self.stamp = 123.0
                return object()

            def click(self, x, y, *, nav_check=None, nav_label='', wait_cursor=False):
                self.calls.append((x, y, callable(nav_check), wait_cursor))

            def wait(self, s):
                pass

        r = NavRoute()
        de._click_point(r, 755, 400, wait_s=0.0)
        self.assertEqual(r.frames, 1)
        self.assertEqual(r.calls, [(755, 400, True, True)])

    def test_detect_heart_gifts_skips_dim_unusable_bar(self):
        import numpy as np
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for slot in (0, 1):
            x1 = int(1280 * (0.041 + slot * 0.0492))
            x2 = int(1280 * (0.059 + slot * 0.0492))
            frame[int(720 * 0.796):int(720 * 0.822), x1:x2] = (111, 111, 255)
            rx1 = int(1280 * (0.044 + slot * 0.0492))
            rx2 = int(1280 * (0.072 + slot * 0.0492))
            # Slot 0: dim grey bar (unusable); Slot 1: bright gold bar (usable)
            bar_color = (70, 75, 80) if slot == 0 else (90, 185, 220)
            frame[int(720 * 0.858):int(720 * 0.864), rx1:rx2] = bar_color
        self.assertEqual(de.detect_heart_gifts(frame, bgr=True), [(137, 593)])

    def test_companion_gifts_switches_roster_when_occupied(self):
        import numpy as np
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        x1 = int(1280 * 0.041)
        x2 = int(1280 * 0.059)
        frame[int(720 * 0.796):int(720 * 0.822), x1:x2] = (111, 111, 255)
        route = FakeRoute([
            [('菜单', 100, 100)],
            [('同谋', 755, 400)],
            [('侧写', 70, 135), ('310/800', 440, 290), ('赠礼', 548, 175)],
            [('阿芙拉已被任务占用，请取消任务追踪后再试', 640, 105)],
            [('侧写', 70, 135), ('120/500', 440, 290), ('赠礼', 548, 175)],
            [('是否前往向新同谋赠送礼物？', 640, 350), ('确认', 750, 425)],
            [('对话', 760, 400)],
            [('赠送礼物', 1010, 420)],
            [('赠送礼物', 90, 40), ('3/3', 1160, 500), ('今日可赠送:5', 1150, 535)],
            [('赠送礼物', 90, 40), ('赠送', 1150, 660)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500), ('今日可赠送:4', 1150, 535)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500), ('今日可赠送:4', 1150, 535)],
        ])
        route.frame = lambda: frame
        out = de.run_companion_gifts(route, max_gifts=3)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertIn(('settings_next',), route.actions)

    def test_companion_gifts_skips_multiple_maxed_companions_to_find_unmaxed(self):
        import numpy as np
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        x1 = int(1280 * 0.041)
        x2 = int(1280 * 0.059)
        frame[int(720 * 0.796):int(720 * 0.822), x1:x2] = (111, 111, 255)
        route = FakeRoute([
            [('菜单', 100, 100)],
            [('同谋', 755, 400)],
            [('侧写', 80, 35), ('厄什栗', 95, 55), ('默契等级', 455, 185), ('已满级', 455, 290), ('赠礼', 548, 175)],
            [('侧写', 80, 35), ('角色二', 95, 55), ('默契等级', 455, 185), ('已满级', 455, 290), ('赠礼', 548, 175)],
            [('侧写', 80, 35), ('角色三', 95, 55), ('默契等级', 455, 185), ('已满级', 455, 290), ('赠礼', 548, 175)],
            [('侧写', 80, 35), ('角色四', 95, 55), ('默契等级', 455, 185), ('120/500', 455, 290), ('赠礼', 548, 175)],
            [('是否前往事务所门口向角色四赠送礼物？', 640, 350), ('确认', 750, 425)],
            [('对话', 760, 400)],
            [('赠送礼物', 1010, 420)],
            [('赠送礼物', 90, 40), ('3/3', 1160, 500), ('今日可赠送:5', 1150, 535)],
            [('赠送礼物', 90, 40), ('赠送', 1150, 660)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500), ('今日可赠送:4', 1150, 535)],
        ])
        route.frame = lambda: frame
        out = de.run_companion_gifts(route, max_gifts=3)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(route.actions.count(('settings_next',)), 3)

    def test_companion_gifts_does_not_mistake_maxed_profile_for_gift_page(self):
        import numpy as np
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        x1 = int(1280 * 0.041)
        x2 = int(1280 * 0.059)
        frame[int(720 * 0.796):int(720 * 0.822), x1:x2] = (111, 111, 255)
        maxed_profile = [('侧写', 80, 35), ('厄什栗', 95, 55), ('默契等级', 455, 185), ('已满级', 455, 290), ('赠礼', 548, 175)]
        self.assertFalse(de._on_gift_page(maxed_profile))
        self.assertTrue(de._on_companion_profile_page(maxed_profile))
        route = FakeRoute([
            maxed_profile,
            [('侧写', 80, 35), ('角色二', 95, 55), ('默契等级', 455, 185), ('120/500', 455, 290), ('赠礼', 548, 175)],
            [('是否前往事务所门口向角色二赠送礼物？', 640, 350), ('确认', 750, 425)],
            [('对话', 760, 400)],
            [('赠送礼物', 1010, 420)],
            [('赠送礼物', 90, 40), ('3/3', 1160, 500), ('今日可赠送:5', 1150, 535)],
            [('赠送礼物', 90, 40), ('赠送', 1150, 660)],
            [('赠送礼物', 90, 40), ('0/3', 1160, 500), ('今日可赠送:4', 1150, 535)],
        ])
        route.frame = lambda: frame
        out = de.run_companion_gifts(route, max_gifts=3)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(route.actions.count(('settings_next',)), 1)


if __name__ == '__main__':
    unittest.main()
