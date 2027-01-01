"""Unit tests for Hilbert Hotel upgrades: card policies, free refresh, auto shop, defeat retry."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np

from actions import DEFAULTS, hotel_pause
from hotel import Hotel, PREFIX
from hotel_shop import find_free_refresh, parse_shop_balance, plan_shop_action
from silver_match import CARD_POLICIES, HotelBuild, Offer
from vision import Seen


class _FakeReader:
    def __init__(self, rows):
        self._rows = list(rows)

    def words(self, *_args, **_kwargs):
        return list(self._rows)


class CardPolicyTests(unittest.TestCase):
    def _find_offer(self, stage, want_tags, avoid_tags=()):
        from silver_match import DATA
        for cid, tags in DATA['hotel_effects'][stage].items():
            if any(t in tags for t in want_tags) and not any(t in tags for t in avoid_tags):
                title = DATA[stage][cid][0]
                return Offer(stage=stage, cid=cid, title=title, base=4, level=1)
        raise AssertionError(f'no {stage} offer matching {want_tags}')

    def test_policies_are_supported_and_safe_prefers_defensive(self):
        self.assertEqual(CARD_POLICIES, ('balanced', 'damage', 'safe'))
        build = HotelBuild()
        off_card = self._find_offer('cards', ('暴击', '普攻', '技能', '高频'), ('护盾', '治疗', '减伤', '生命'))
        def_card = self._find_offer('cards', ('护盾', '治疗'), ('暴击', '普攻', '技能', '高频', '绝技'))
        offers = (off_card, def_card)
        dmg_idx, dmg_score = build.evaluate(offers, policy='damage')
        safe_idx, safe_score = build.evaluate(offers, policy='safe')
        self.assertEqual(dmg_idx, 0)
        self.assertEqual(safe_idx, 1)
        self.assertGreater(dmg_score, 0)
        self.assertGreater(safe_score, 0)

    def test_courtesy_gift_bonus_in_balanced_and_damage(self):
        build = HotelBuild()
        off_gift = self._find_offer('gift', ('暴击', '伤害', '高频', '普攻'), ('护盾', '治疗', '减伤'))
        def_gift = self._find_offer('gift', ('护盾', '治疗'), ('暴击', '伤害', '高频', '普攻', '绝技'))
        offers = (off_gift, def_gift)
        idx_dmg, _ = build.evaluate(offers, policy='damage')
        idx_safe, _ = build.evaluate(offers, policy='safe')
        self.assertEqual(idx_dmg, 0)
        self.assertEqual(idx_safe, 1)


class FreeRefreshTests(unittest.TestCase):
    def test_detects_explicit_free_refresh(self):
        reader = _FakeReader([('免费刷新', 260, 650)])
        self.assertEqual(find_free_refresh(reader, np.zeros((10, 10, 3), dtype=np.uint8)), (260, 650))

    def test_detects_zero_cost_refresh_and_rejects_paid_or_redline(self):
        img = np.zeros((10, 10, 3), dtype=np.uint8)
        free_reader = _FakeReader([('刷新', 260, 650), ('0', 300, 652)])
        self.assertEqual(find_free_refresh(free_reader, img), (260, 650))

        paid_reader = _FakeReader([('刷新', 260, 650), ('30', 300, 652)])
        self.assertIsNone(find_free_refresh(paid_reader, img))

        redline_reader = _FakeReader([('免费刷新', 260, 650), ('充值', 500, 650)])
        self.assertIsNone(find_free_refresh(redline_reader, img))


class AutoShopTests(unittest.TestCase):
    def test_parse_balance_from_header(self):
        rows = [('补给商店', 120, 40), ('旅馆币', 1040, 42), ('240', 1120, 42), ('120', 400, 420)]
        self.assertEqual(parse_shop_balance(rows), 240)
        self.assertIsNone(parse_shop_balance([('240', 1120, 42)]))

    def test_prioritizes_gift_over_catalyst_and_respects_balance(self):
        rows = [
            ('补给商店', 120, 40),
            ('旅馆币150', 1120, 42),
            ('催化剂·锐锋', 320, 340),
            ('旅馆币100', 320, 420),
            ('礼宾卡·终伤', 640, 340),
            ('旅馆币120', 640, 420),
        ]
        act = plan_shop_action(rows, bought=0, policy='balanced')
        self.assertEqual(act.kind, 'buy')
        self.assertEqual(act.point, (640, 340))

    def test_confirm_dialog_and_redline_exit(self):
        confirm_rows = [('确认购买', 760, 480)]
        act = plan_shop_action(confirm_rows, bought=0)
        self.assertEqual(act.kind, 'wait')
        self.assertIsNone(act.point)

        redline_rows = [('确认购买', 760, 480), ('钻石充值', 640, 360)]
        act2 = plan_shop_action(redline_rows, bought=0)
        self.assertEqual(act2.kind, 'wait')
        self.assertIsNone(act2.point)

    def test_unreadable_balance_only_selects_free_and_waits_when_paid(self):
        paid_only = [('补给商店', 120, 40), ('催化剂·暴击', 320, 340), ('旅馆币80', 320, 420)]
        paid_action = plan_shop_action(paid_only, bought=0)
        self.assertEqual(paid_action.kind, 'wait')
        self.assertIsNone(paid_action.point)

        free_item = [('补给商店', 120, 40), ('礼宾卡·赠礼', 320, 340), ('免费', 320, 420)]
        act = plan_shop_action(free_item, bought=0)
        self.assertEqual(act.kind, 'buy')
        self.assertEqual(act.point, (320, 340))

    def test_hotel_pause_allows_shop_menu_exit(self):
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True, hotel_auto_shop=True)
        seen = Seen(PREFIX + '补给商店 · 无可购项，退出商店', 'menu')
        self.assertTrue(hotel_pause('menu', seen, cfg))
        cfg_off = dict(cfg, hotel_auto_shop=False)
        self.assertFalse(hotel_pause('menu', seen, cfg_off))


class DefeatRetryTests(unittest.TestCase):
    def test_defeat_retry_requires_two_frames_and_caps_at_two(self):
        h = Hotel()
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True,
                   hotel_mode='full', hotel_retry_defeat=True)
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = _FakeReader([])

        with mock.patch('hotel.room_objective', return_value=''), \
             mock.patch('hotel.defeat_page', return_value=True):
            # Frame 1: confirmation wait, no click yet
            s1 = h.observe(img, None, reader, cfg, 10.0)
            self.assertEqual(s1.action, '')
            self.assertIn('复核', s1.label)

            # Frame 2 (after 1s check interval): clicks 重新挑战 at (1618, 1318)
            s2 = h.observe(img, None, reader, cfg, 11.5)
            self.assertEqual(s2.action, 'click')
            self.assertEqual(s2.point, (1618, 1318))
            h.record(s2, 11.5)
            self.assertEqual(h.defeat_retries, 1)

            # Retry 2
            h.observe(img, None, reader, cfg, 15.0)
            s4 = h.observe(img, None, reader, cfg, 16.5)
            self.assertEqual(s4.action, 'click')
            self.assertEqual(s4.point, (1618, 1318))
            h.record(s4, 16.5)
            self.assertEqual(h.defeat_retries, 2)

            # Retry 3 -> stops cleanly instead of clicking
            s5 = h.observe(img, None, reader, cfg, 20.0)
            self.assertEqual(s5.action, '')
            self.assertIn('战斗失败，已停止', s5.label)

    def test_defeat_retry_disabled_in_sprint_mode(self):
        h = Hotel()
        h.sprint.phase = 'room'
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True,
                   hotel_mode='weekly', hotel_retry_defeat=True)
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = _FakeReader([])

        with mock.patch.object(h.sprint, 'poll', return_value=None), \
             mock.patch.object(h.sprint, 'conflicting_stay', return_value=None), \
             mock.patch('hotel.room_objective', return_value=''), \
             mock.patch('hotel.defeat_page', return_value=True):
            s1 = h.observe(img, None, reader, cfg, 10.0)
            self.assertEqual(s1.action, '')
            self.assertIn('战斗失败，已停止', s1.label)


class GenericBossTierTests(unittest.TestCase):
    def test_timed_battle_detects_other_tier_boss_via_health_bar(self):
        from hotel import timed_battle
        g = np.zeros((720, 1280), dtype=np.uint8)
        scores = {'clock': 0.85, 'enemy': 0.72, 'exit': 0.88, 'objective': 0.2,
                  'boss': 0.82, 'boss_title': 0.15}
        with mock.patch('hotel.score', side_effect=lambda _g, k: scores[k]):
            # Without visible boss health bar and without Rex title -> not boss
            self.assertEqual(timed_battle(g), '')
            # With visible top boss health bar -> detected as boss for any tier
            g[50:55, 447:640] = 220
            self.assertEqual(timed_battle(g), 'boss')


if __name__ == '__main__':
    unittest.main()
