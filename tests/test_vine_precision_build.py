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
        cfg = PrecisionConfig(shop_v2=True)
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
