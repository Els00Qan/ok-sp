"""Tests for precision v2 simulated shop build chooser."""
import random
from unittest import TestCase

from vine_precision2 import PrecisionConfig
from vine_precision_build import choose_purchase
from vine_roles import role_policy
from vine_rooms import ROOM_TARGETS
from vine_shop import COST, LAGERS, SHOP_EFFECTS


def _make_view(role, room, round_index, offers, clues, owned=(), bought=()):
    targets = ROOM_TARGETS[room]
    difficulty = room - (1 if role == 1 else 6)
    cap = {2: 6, 5: 4}.get(role, 5)
    discards = 3
    plays = 3 if role == 2 else 4
    prices = {
        name: COST[name]
        for name in offers
        if name not in owned and name not in bought and 1 <= COST[name] <= min(18, clues)
        and (name in LAGERS.values() or len(owned) < cap)
    }
    return {
        'role': role,
        'room': room,
        'difficulty': difficulty,
        'round_index': round_index,
        'total_rounds': len(targets),
        'target': targets[round_index],
        'offers': tuple(offers),
        'prices': prices,
        'clues': clues,
        'owned': list(owned),
        'bought': list(bought),
        'played': {},
        'levels': {},
        'upgrades': 0,
        'rhythm': 0,
        'unscored': 0,
        'cap': cap,
        'fields': {
            'levels': {},
            'informants': tuple(SHOP_EFFECTS[n] for n in owned),
            'discards': discards,
            'last_play': False,
            'rhythm_runs': 0,
            'upgrades': 0,
            'unscored': 0,
            'moon_feather': (role == 6),
        },
        'plays_left': 2,
        'discards_left': 1,
    }


class ShopBuildChooserTests(TestCase):
    def test_only_returns_affordable_prices_and_respects_role_vetoes(self):
        cfg = PrecisionConfig(shop_v2=True, shop_mode='v1', shop_allow_skip=False)
        # Role 6 (库拉蒂) must never buy 霜雪之冠, 血蔷之冠, 同盟
        v6 = _make_view(6, 8, 2, ('霜雪之冠', '血蔷之冠', '同盟', '同心拉格'), clues=20)
        choice6, _ = choose_purchase(v6, cfg)
        self.assertIn(choice6, v6['prices'])
        self.assertNotIn(choice6, role_policy(6).drop)
        self.assertEqual(choice6, '同心拉格')

        # Role 3 (劳伦) must never buy face informants (加冕, 上流阶层, 首秀, 安可)
        v3 = _make_view(3, 8, 2, ('加冕', '安可', '首秀', '琥珀拉格'), clues=20)
        choice3, _ = choose_purchase(v3, cfg)
        self.assertIn(choice3, v3['prices'])
        self.assertNotIn(choice3, role_policy(3).drop)
        self.assertEqual(choice3, '琥珀拉格')

    def test_seed_independent_and_deterministic(self):
        cfg = PrecisionConfig(shop_v2=True)
        # View contains no seed or deck; identical views for different env seeds must yield identical choice.
        v1 = _make_view(1, 8, 3, ('同盟', '加冕', '双射之冠', '同心拉格'), clues=12)
        v2 = _make_view(1, 8, 3, ('同盟', '加冕', '双射之冠', '同心拉格'), clues=12)
        c1 = choose_purchase(v1, cfg)
        c2 = choose_purchase(v2, cfg)
        self.assertEqual(c1, c2)
        self.assertIn(c1[0], v1['prices'])

    def test_shop_v2_false_matches_legacy_prior(self):
        v = _make_view(1, 8, 2, ('加冕', '公信之冠', '双射之冠', '同心拉格'), clues=15)
        c_off, _ = choose_purchase(v, PrecisionConfig(shop_v2=False))
        c_none, _ = choose_purchase(v, None)
        self.assertEqual(c_off, c_none)
        self.assertIn(c_off, v['prices'])

    def test_shop_mode_v2_skips_early_junk_and_buys_on_final_shop(self):
        cfg = PrecisionConfig(
            shop_v2=True, shop_mode='v2', shop_allow_skip=True,
            shop_decks=16, shop_candidates=6, shop_beta=0.55,
            shop_clue_value=0.015, shop_slot_cost=0.08, shop_k=4.0,
        )
        # Early round (round 2 of 14) with 4/5 slots filled (no 公信之冠) and weak junk on shelf -> should skip.
        v_early = _make_view(
            1, 8, 1, ('金月之冠', '饱和集', '双射之冠', '完美拉格'),
            clues=10, owned=('加冕', '首秀', '节俭', '储君之冠'),
        )
        c_early, reason = choose_purchase(v_early, cfg)
        self.assertIsNone(c_early, reason)

        # With 公信之冠 owned in midgame, cheap 3-clue lager permanently adds +2 global mult -> buys 孤独拉格.
        v_trust = _make_view(
            1, 8, 5, ('金月之冠', '饱和集', '双射之冠', '孤独拉格'),
            clues=10, owned=('公信之冠', '节俭', '首秀', '储君之冠'),
        )
        c_trust, _ = choose_purchase(v_trust, cfg)
        self.assertEqual(c_trust, '孤独拉格')

        # Final shop (round 13 of 14, rem_frac == 0) with strong item -> should buy instead of hoarding.
        v_final = _make_view(
            1, 8, 12, ('金月之冠', '储君之冠', '双射之冠', '同心拉格'),
            clues=10, owned=('公信之冠', '加冕', '首秀', '节俭'),
        )
        c_final, _ = choose_purchase(v_final, cfg)
        self.assertIn(c_final, v_final['prices'])

    def test_shop_mode_v2_respects_vetoes_affordability_and_determinism(self):
        cfg = PrecisionConfig(
            shop_v2=True, shop_mode='v2', shop_allow_skip=True,
            shop_decks=16, shop_candidates=6, shop_beta=0.55,
            shop_clue_value=0.015, shop_slot_cost=0.08, shop_k=4.0,
        )
        v6 = _make_view(6, 8, 3, ('霜雪之冠', '血蔷之冠', '同盟', '同心拉格'), clues=20)
        c6, _ = choose_purchase(v6, cfg)
        if c6 is not None:
            self.assertIn(c6, v6['prices'])
            self.assertNotIn(c6, role_policy(6).drop)

        v3 = _make_view(3, 8, 3, ('加冕', '安可', '首秀', '公信之冠'), clues=20)
        c3, _ = choose_purchase(v3, cfg)
        self.assertEqual(c3, '公信之冠')

        # Pair bundle + determinism + uncapped last_stand evaluation.
        v_ls = _make_view(1, 8, 4, ('最后一战', '公信之冠', '同心拉格', '琥珀拉格'), clues=18)
        r1 = choose_purchase(v_ls, cfg)
        r2 = choose_purchase(v_ls, cfg)
        self.assertEqual(r1, r2)
        self.assertIn(r1[0], v_ls['prices'])
        self.assertIn(r1[0], ('公信之冠', '最后一战'))

    def test_default_b4b_mature_baseline_prefers_scalers_over_early_fillers(self):
        from vine_precision2 import DEFAULT_CONFIG
        # On Room 8 early round, mature baseline must pick 公信之冠 over cheap flat fillers.
        v = _make_view(1, 8, 1, ('互斥集', '双子之冠', '公信之冠', '完美拉格'), clues=15)
        pick, _ = choose_purchase(v, DEFAULT_CONFIG)
        self.assertEqual(pick, '公信之冠')
        # Once near-term survival is covered, skip low-ceiling fillers to protect slots/clues for endgame scalers.
        v_junk = _make_view(
            1, 8, 2, ('互斥集', '孪生之冠', '金月之冠', '完美拉格'),
            clues=15, owned=('加冕', '储君之冠'),
        )
        pick_junk, reason = choose_purchase(v_junk, DEFAULT_CONFIG)
        self.assertIsNone(pick_junk, reason)
