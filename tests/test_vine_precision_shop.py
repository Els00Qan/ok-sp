"""智能精算商店选购的离线单元测试。"""
import unittest

from vine_precision_shop import SUPPORTED_EFFECTS, rank_offers
from vine_rules import Rules


from vine_shop import SHOP_EFFECTS as EFFECTS


def call(order, offers, owned=(), rules=None, **overrides):
    params = dict(hero=1, round_num=3, total_rounds=10, target=600, cap=6)
    params.update(overrides)
    return rank_offers(order, offers, owned, EFFECTS,
                       rules if rules is not None else Rules(), **params)


class PrecisionShopContract(unittest.TestCase):
    def test_evaluates_modelable_visible_offer_without_moving_unknown_items(self):
        order = ('无关拉格', '加冕', '双射之冠', '同心拉格')
        offers = ('无关拉格', '加冕')
        ranked, reason = call(order, offers)
        self.assertEqual(set(ranked), set(order))
        self.assertEqual(len(ranked), len(order))
        self.assertEqual(ranked[0], '无关拉格')
        self.assertEqual(ranked[1], '加冕')
        self.assertTrue(reason)
        self.assertIn('加冕', reason)
        # 无关商品保留原有相对顺序。
        self.assertLess(ranked.index('无关拉格'), ranked.index('同心拉格'))
        self.assertNotIn('幽灵商品', ranked)

    def test_full_or_unknown_capacity_keeps_original_order(self):
        order = ('同心拉格', '加冕', '双射之冠')
        for owned, cap in [
            (('加冕', '双射之冠'), 2),
            (('加冕',), 0),
        ]:
            ranked, reason = call(order, ('加冕', '双射之冠'),
                                  owned=owned, cap=cap)
            self.assertEqual(ranked, order)
            self.assertTrue(reason)
        ranked, reason = call(order, ('加冕',), cap=None)
        self.assertEqual(ranked, order)
        self.assertTrue(reason)
        # Rules 已占满槽位也必须保守保持原顺序。
        rules = Rules(informants=('coronation', 'pair_mult'))
        ranked, reason = call(order, ('加冕',), rules=rules,
                              owned=(), cap=2)
        self.assertEqual(ranked, order)
        self.assertIn('满', reason)

    def test_unknown_unmodeled_owned_and_outside_order_are_not_promoted(self):
        order = ('霜雪之冠', '挑剔', '加冕', '同心拉格')
        # 挑剔(extra_draw) 与苦修/辐射均非可靠分数模型。
        ranked, _ = call(order, ('挑剔', '苦修', '辐射', '幽灵商品'))
        self.assertEqual(ranked, order)
        # 已拥有/已经生效的不重复购买，也不改变原顺序。
        rules = Rules(informants=('coronation',))
        ranked, _ = call(order, ('加冕',), rules=rules)
        self.assertEqual(ranked, order)
        ranked, _ = call(order, ('加冕',), owned=('加冕',))
        self.assertEqual(ranked, order)

    def test_supported_effects_exclude_economy_and_unmodeled_keys(self):
        for key in ('extra_draw', 'kuxiu', 'radiate', 'jump', 'hand_limit',
                    'education', 'networking', 'preferred', 'odd_chips',
                    'income', 'achiever', 'miser', 'robber', 'dormant'):
            self.assertNotIn(key, SUPPORTED_EFFECTS)
        for key in ('coronation', 'encore', 'flush_mult', 'partners',
                    'alliance', 'gold_moon', 'last_stand', 'orphan'):
            self.assertIn(key, SUPPORTED_EFFECTS)

    def test_deterministic_and_no_mutation(self):
        order = ('加冕', '双射之冠', '节俭', '同心拉格')
        offers = ('节俭', '加冕', '双射之冠')
        rules = Rules(levels={'同族': (120, 12)},
                      informants=('alliance',), discards=2)
        before = (tuple(order), tuple(offers), tuple(rules.informants))
        first = call(order, offers, owned=('同盟',), rules=rules)
        second = call(order, offers, owned=('同盟',), rules=rules)
        self.assertEqual(first, second)
        self.assertEqual(before, (tuple(order), tuple(offers),
                                  tuple(rules.informants)))

    def test_progress_reports_bounded_work_and_can_cancel(self):
        order = ('加冕', '双射之冠', '节俭')
        batches = []
        ranked, _ = call(order, order,
                         progress=lambda done, total: batches.append((done, total)))
        self.assertTrue(ranked)
        self.assertTrue(batches)
        total = batches[0][1]
        self.assertGreater(total, 0)
        self.assertEqual(batches[-1], (total, total))
        self.assertEqual([done for done, _ in batches],
                         sorted(done for done, _ in batches))

        def stop(done, total):
            if done:
                raise InterruptedError('stop')
        with self.assertRaises(InterruptedError):
            call(order, order, progress=stop)

        def abort_first(done, total):
            return False
        fallback, reason = call(order, order, progress=abort_first)
        self.assertEqual(fallback, order)
        self.assertIn('取消', reason)


class PrecisionShopDecisions(unittest.TestCase):
    def test_role_3_ignores_face_dependent_informants(self):
        order = ('加冕', '双射之冠', '同心拉格')
        ranked, _ = call(order, ('加冕', '双射之冠'), hero=3)
        self.assertEqual(ranked[0], '双射之冠')
        self.assertLess(ranked.index('双射之冠'), ranked.index('加冕'))
        # 只有无法兑现的人物牌知情者时保持原顺序。
        ranked, reason = call(order, ('加冕',), hero=3)
        self.assertEqual(ranked, order)
        self.assertTrue(reason)

    def test_role_6_moon_feather_deck_prefers_live_suit_bonuses(self):
        order = ('霜雪之冠', '血蔷之冠', '金月之冠', '长风之冠')
        ranked, _ = call(order, tuple(order), hero=6)
        top_two = set(ranked[:2])
        self.assertEqual(top_two, {'金月之冠', '长风之冠'})
        self.assertLess(ranked.index('金月之冠'), ranked.index('霜雪之冠'))
        self.assertLess(ranked.index('长风之冠'), ranked.index('血蔷之冠'))
        # 死亡花色加成没有可靠提升，单独出现时原序不动。
        dead_order = ('霜雪之冠', '血蔷之冠', '同心拉格')
        ranked, _ = call(dead_order, ('霜雪之冠', '血蔷之冠'), hero=6)
        self.assertEqual(ranked, dead_order)

    def test_existing_coronation_synergy_values_encore(self):
        order = ('双射之冠', '安可')
        rules = Rules(informants=('coronation',))
        ranked, _ = call(order, tuple(order), rules=rules, hero=1)
        self.assertEqual(ranked[0], '安可')
        # 已有协同来自 owned 时也参与比较。
        ranked, _ = call(order, tuple(order), owned=('加冕',), hero=1)
        self.assertEqual(ranked[0], '安可')

    def test_role_policy_boost_and_weaken_affect_ranking(self):
        order = ('最后一战', '节俭')
        ranked, _ = call(order, tuple(order), hero=4)
        self.assertEqual(ranked[0], '节俭')

    def test_target_and_round_are_used_without_looking_ahead(self):
        order = ('加冕', '双射之冠', '节俭')
        offers = tuple(order)
        early = call(order, offers, round_num=1, total_rounds=10,
                     target=400, hero=1)
        late = call(order, offers, round_num=10, total_rounds=10,
                    target=4000, hero=1)
        self.assertEqual(set(early[0]), set(order))
        self.assertEqual(set(late[0]), set(order))
        self.assertEqual(early, call(order, offers, round_num=1,
                                     total_rounds=10, target=400, hero=1))
        self.assertEqual(late, call(order, offers, round_num=10,
                                    total_rounds=10, target=4000, hero=1))
        self.assertIsInstance(early[1], str)
        self.assertTrue(early[1])

    def test_excessive_local_score_is_capped_by_target(self):
        # 顺与从只抬升少量顺子手牌，且容易在低目标下远超目标；
        # 饱和集/公信之冠类全局倍率应保持稳定，不应让单类过量得分霸榜。
        order = ('顺与从', '同乐之冠', '公信之冠')
        offers = tuple(order)
        ranked, _ = call(order, offers, target=150, round_num=9,
                         total_rounds=10, hero=1)
        self.assertEqual(set(ranked), set(order))
        self.assertTrue(ranked)
        # 全局倍率在这组低目标试手中优先。
        self.assertEqual(ranked[0], '公信之冠')


if __name__ == '__main__':
    unittest.main()
