"""Offline checks for the badge, map panel and pre-press target identity."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import affairs
import daily_vision
import explore_assist as ea
import simple_combat
import vision


def blank():
    return np.zeros((720, 1280, 3), np.uint8)


def paste(img, template, x, y):
    h, w = template.shape
    x, y = x - w // 2, y - h // 2
    img[y:y+h, x:x+w] = template[:, :, None]


def prompt(*, x=630, y=376, compact=False):
    img = blank()
    glyph = daily_vision.T['key'] if compact else cv2.resize(
        vision.ANCHORS['f'], (19, 19), interpolation=cv2.INTER_AREA)
    paste(img, glyph, x, y)
    return img


def map_frame(x=1084, y=658, *, dark=False, name='West bank'):
    img = blank()
    paste(img, simple_combat.T['close'], 1231, 44)
    cv2.putText(img, name, (930, 50), cv2.FONT_HERSHEY_SIMPLEX, .8,
                (240, 240, 240), 2, cv2.LINE_AA)
    for deg in range(0, 360, 90):
        cv2.ellipse(img, (640, 360), (24, 24), deg, -27, 27, (120, 216, 250), 2)
    img[y-19:y+20, x-140:x+141] = (191, 222, 234)
    if dark:
        img[y-18:y+19, x-140:x+141] = 5
    paste(img, (affairs.T if dark else daily_vision.T)['travel'], x, y)
    return img


class ExploreInteractionTests(unittest.TestCase):
    def check(self, rows, frame=None, **kwargs):
        return ea.ExploreAssist().evaluate(rows, frame=frame, auto_interact=True, now=12, **kwargs)

    def test_qa77_blank_frame_is_not_an_interaction(self):
        for rows in ([('打开', 800, 396)], [('打开', 800, 396), ('离开', 790, 354)],
                     [('打开', 720, 375)], [('F', 630, 375), ('打开', 720, 375)]):
            self.assertIsNone(self.check(rows, blank()))
            self.assertIsNone(self.check(rows, interact_badge_ok=True))

    def test_toggles_and_combat_apply_to_a_genuine_prompt_and_its_recheck(self):
        for rows, image, key in (([('采集', 720, 376)], prompt(), 'auto_interact'),
                                 ([('快速移动', 1084, 658)], map_frame(), 'fast_travel'),
                                 ([('使用钩索', 640, 420)], blank(), 'auto_grapple')):
            with self.subTest(key=key):
                assist = ea.ExploreAssist()
                self.assertIsNone(assist.evaluate(rows, frame=image, now=7))
                self.assertIsNone(assist.evaluate(rows, frame=image, in_combat=True, now=7, **{key: True}))
                self.assertIsNotNone(assist.evaluate(rows, frame=image, now=7, **{key: True}))
                self.assertIsNone(assist.evaluate(rows, frame=image, now=7, recheck=True))
                self.assertIsNone(assist.evaluate(rows, frame=image, in_combat=True, now=7,
                                                  recheck=True, **{key: True}))

    def test_active_caption_has_its_own_badge(self):
        for compact in (True, False):
            for text in ('开启宝箱', '打开', '采集', '调查', '激活思维图钉', '收集碎片',
                         '拾取', '触碰', 'Open Chest', 'Pick Up', 'Collect'):
                with self.subTest(compact=compact, text=text):
                    act = self.check([(text, 720, 375)], prompt(compact=compact))
                    self.assertEqual((act.kind, act.key), ('interact', 'f'))
        self.assertIsNotNone(self.check([('F', 630, 375), ('采集', 755, 376),
                                         ('召唤马匹V', 1213, 578)], prompt()))

    def test_badge_mismatch_and_adjacent_rows(self):
        rows = [('开启宝箱', 720, 375)]
        for img in (prompt(x=594), prompt(y=413), prompt() // 2):
            self.assertIsNone(self.check(rows, img))
        self.assertIsNone(self.check(rows, prompt(), interact_badge_ok=False))
        for x, y in ((630, 375), (720, 354), (780, 420), (960, 375)):
            self.assertIsNone(self.check([('采集', x, y)], prompt()))
        for other in (('E', 630, 375), ('离开', 790, 354), ('交谈', 780, 415),
                      ('调查', 780, 417), ('商人', 715, 375), ('x20', 938, 375),
                      ('道具', 980, 420), ('对话', 680, 555), ('使用钥匙', 710, 460)):
            with self.subTest(other=other):
                self.assertIsNone(self.check(rows + [other], prompt()))

    def test_custom_binding_needs_the_actual_keycap(self):
        with patch.object(vision, 'interaction_label', return_value='G'):
            rows = [('采集', 720, 375)]
            self.assertIsNone(self.check(rows, prompt()))
            self.assertIsNone(self.check(rows + [('F', 630, 375)], prompt()))
            self.assertIsNone(self.check(rows + [('G', 630, 375)], blank()))
            img = blank()
            cv2.putText(img, 'G', (625, 381), cv2.FONT_HERSHEY_SIMPLEX, .55,
                        (180, 225, 244), 2)
            self.assertIsNotNone(self.check(rows + [('G', 631, 375)], img))

    def test_sensitive_or_ambiguous_commands_never_use_the_safe_substring(self):
        for text in ('万事公契栏', '打开背包', '打开商店', '打开对话', '打开悬赏缉录',
                     '无法开启宝箱', '未激活', '请调查周围', '使用道具', '开启挑战',
                     'Open Inventory', 'Open Shop', 'Reopen', 'Collect all', 'Open with key'):
            self.assertFalse(ea.is_safe_interact_row(text), text)
            self.assertIsNone(self.check([(text, 721, 375)], prompt()))

    def test_page_redlines_and_split_words(self):
        for extra in ([('付费购买', 620, 230)], [('购', 500, 140), ('买', 530, 142)],
                      [('对', 610, 200), ('话', 634, 201)], [('输入验证码', 420, 70)],
                      [('召唤马匹', 680, 470)], [('使用物品', 640, 516)], [('消耗', 1000, 612)]):
            self.assertIsNone(self.check([('采集', 720, 375)] + extra, prompt()))

    def test_recheck_does_not_advance_the_cooldown(self):
        assist = ea.ExploreAssist()
        def scan(t, *, recheck=False, img=None):
            return assist.evaluate([('采集', 720, 375)], frame=prompt() if img is None else img,
                                   auto_interact=True, now=t, recheck=recheck)
        self.assertIsNotNone(scan(10))
        self.assertIsNone(scan(10.1))
        self.assertIsNotNone(scan(10.5, recheck=True))
        self.assertIsNone(scan(10.5, recheck=True, img=blank()))
        self.assertIsNotNone(scan(10.7))


class ExploreMapTests(unittest.TestCase):
    button = ('快速移动', 1084, 658)

    def plan(self, rows, frame):
        return ea.ExploreAssist().evaluate(rows, frame=frame, fast_travel=True, now=12)

    def test_qa77_missing_map_and_unavailable_travel(self):
        self.assertIsNone(self.plan([('快速移动', 1000, 651)], blank()))
        self.assertIsNone(self.plan([('地图', 150, 50), ('无法快速移动', 1000, 651)], blank()))
        for text in ('无法快速移动', '未开启快速移动', '快速移动不可用', '快速移动 10',
                     'Not available: Fast Travel', 'Teleport disabled', 'Fast Travel unavailable'):
            self.assertIsNone(self.plan([('地图', 150, 50), (text, 1084, 658)], map_frame()))

    def test_map_pin_and_active_control_are_independent_of_caption(self):
        # The real panel names a place, never the word "map".
        for dark in (True, False):
            for text in ('快速移动', '快速传送', 'Fast Travel', 'Teleport'):
                with self.subTest(dark=dark, text=text):
                    act = self.plan([(text, 1084, 658)], map_frame(dark=dark))
                    self.assertEqual((act.kind, act.point), ('fast_travel', (1084, 658)))
            for y, x in ((slice(320, 400), slice(600, 680)), (slice(24, 62), slice(910, 1190)),
                         (slice(0, 80), slice(1200, 1280)), (slice(625, 705), slice(900, 1260))):
                img = map_frame(dark=dark)
                img[y, x] = 0
                self.assertIsNone(self.plan([('大地图', 120, 50), self.button], img))
            img = map_frame(dark=dark)
            img[610:, 900:] //= 2
            self.assertIsNone(self.plan([self.button], img))
            img = map_frame(dark=dark)
            area = img[610:, 900:]
            area[:] = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)[:, :, None]
            self.assertIsNone(self.plan([self.button], img))
        img = map_frame()
        img[320:400, 600:680] = (120, 216, 250)
        self.assertIsNone(self.plan([self.button], img))

    def test_place_descriptions_do_not_count_as_prices(self):
        for caption in ('Coffeehouse', 'Secrets are the currency of the realm',
                        '此处发布悬赏。接取悬赏委托', '夺一门火炮而变得不可一世。'):
            self.assertIsNotNone(self.plan([self.button, (caption, 1080, 120)], map_frame()))

    def test_refuse_split_negation_price_dialog_and_twin_buttons(self):
        for other in (('无法', 990, 659), ('10', 1199, 655), ('×1', 1030, 602),
                      ('取消追踪', 1160, 662), ('消耗精力', 975, 518), ('道具', 640, 405),
                      ('是否前往', 631, 272), ('对话记录', 62, 27), ('Use item', 585, 548),
                      ('Fee: 30', 1074, 551), ('10 coins', 664, 341), ('银币', 991, 545),
                      ('Cancel', 734, 466), ('Buy', 1111, 632), ('快速移动', 1120, 659)):
            with self.subTest(other=other):
                self.assertIsNone(self.plan([self.button, other], map_frame()))

    def test_recheck_same_control_different_destination(self):
        assist = ea.ExploreAssist()
        def scan(img, t, recheck=False):
            return assist.evaluate([self.button], frame=img, fast_travel=True, now=t, recheck=recheck)
        self.assertIsNotNone(scan(map_frame(), 10))
        self.assertIsNone(scan(map_frame(), 10.1))
        self.assertIsNotNone(scan(map_frame(dark=True), 10.2, True))
        self.assertIsNone(scan(map_frame(name='Central'), 10.2, True))
        self.assertIsNone(scan(blank(), 10.2, True))
        self.assertIsNotNone(scan(map_frame(name='Central'), 11.9))

    def test_compare_worker_observations(self):
        same = ea.ExploreAssist.same_seen
        a = vision.Seen('采集', 'F')
        self.assertTrue(same(a, a))
        self.assertFalse(same(a, None))
        self.assertFalse(same(a, vision.Seen('开启宝箱', 'F')))
        self.assertFalse(same(a, vision.Seen('采集', 'grapple')))
        b = vision.Seen('快速移动', 'click', (2160, 1320))
        self.assertTrue(same(b, vision.Seen('快速移动', 'click', (2164, 1326))))
        self.assertFalse(same(b, vision.Seen('快速移动', 'click', (1920, 1320))))


if __name__ == '__main__':
    unittest.main()
