"""End-to-end strategy checks through the same public entry point as the table."""
from collections import Counter
import re
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import vine
from vine_rules import DECK, STRATEGIES, Rules, best, plan
from vine_precision_shop import rank_offers


def solve(hand, needed, plays, discards, *, rules=None, **kwargs):
    return plan(hand, rules or Rules(), needed, plays, discards,
                strategy='precision', **kwargs)


class PrecisionEntry(TestCase):
    def test_quill_does_not_follow_an_unmarked_copy_into_the_next_deal(self):
        bot=vine.Vine(Mock(),Mock(),vine.VinePlan(strategy='precision'),Mock())
        # Two physical copies of the yellow ace can arrive consecutively.
        first=('AY','AG','JG','TY','9G','8Y','6Y','3G')
        replacement=('AY','QG','JG','TY','9G','8Y','3Y','2G')
        pair=('AY','AY','QY','QG','4Y','4Y','3Y','2G')
        with patch('vine.quill_marks',side_effect=[{'AY':'quill'},{},{1:'quill'}]):
            original=bot._visible_marks(None,first)
            current=bot._visible_marks(None,replacement)
            twins=bot._visible_marks(None,pair)
        self.assertEqual(original,{0:'quill'})
        self.assertEqual(current,{})
        self.assertEqual(twins,{1:'quill'})
        normal=Rules().score('散证',['AY'],(0,))
        self.assertEqual(Rules(marks=twins).score('散证',['AY'],(0,)),normal)
        self.assertGreater(Rules(marks=twins).score('散证',['AY'],(1,)),normal)

    def test_original_engines_remain_available_with_precision_default(self):
        self.assertEqual(list(STRATEGIES), ['smart', 'flush', 'classic', 'growth',
                                            'highscore', 'precision'])
        self.assertEqual(STRATEGIES['precision'], '智能精算')
        self.assertEqual(vine.VinePlan().strategy, 'precision')
        for key in STRATEGIES:
            self.assertEqual(vine.VinePlan(strategy=key).strategy,key)

    def test_replay_discard_cases_with_missed_candidates(self):
        for hand, deck, gap, picks, odds in (
            ('TG 8Y 8B 8G 7G 5Y 2B 2R', '3Y 7Y 5R 6G TY 3R AB 5G 2G 9R',
             550, (0, 6, 7), '85/120'),
            ('AB KY JR TB TR 8Y 6B 6G', '2B 5R 4R QR 8B 2R TG 5G JG AR',
             450, (0, 1, 5, 6, 7), '189/252'),
        ):
            with self.subTest(gap=gap):
                item, move = solve(hand.split(), gap, 1, 1, seen=set(DECK)-set(deck.split()))
                self.assertEqual((item, move.name, move.picks), ('', '弃牌', picks))
                self.assertIn(odds, move.reason)

    def test_eleven_card_evidence_retains_or_discards_last_slot(self):
        from itertools import combinations
        from math import comb
        for hand, pool, gap, drop_last in (
            ('AG 9B 8Y 8R 7B 7R 5G 4Y 4B 3Y 3R', 'TR JY 6R QY 9R KB', 190, False),
            ('KR JR JG 8B 7B 7G 6Y 6G 4B 4G 2G', '8Y TB 9B 9G QG 3Y', 524, True),
        ):
            cards = tuple(hand.split())
            rules = Rules(informants=('hand_limit',))
            calls = []
            _, move = solve(cards, gap, 1, 1, rules=rules, seen=set(DECK)-set(pool.split()),
                            progress=lambda i, n: calls.append((i, n)))
            self.assertEqual(calls[-1], (1023, 1023))
            self.assertEqual(move.name, '弃牌')
            self.assertEqual(10 in move.picks, drop_last)
            kept = tuple(c for i, c in enumerate(cards) if i not in move.picks)
            count = comb(6, len(move.picks))
            self.assertIn(f'{count}/{count}', move.reason)
            for draw in combinations(pool.split(), len(move.picks)):
                self.assertGreaterEqual(best(kept + draw, rules).score, gap)

    def test_duplicate_suit_win_never_discards_or_stamps(self):
        hand = 'AB 9B 3B 2B 2B 7G 8R 6R'.split()
        with patch('vine_precision_end.final_redraw') as redraw:
            item, move = solve(hand, 924, 1, 1, rules=Rules(informants=('love_flush',)),
                               stamps={'quill', 'moon'})
        self.assertEqual((item, move.name, move.score), ('', '同族', 924))
        redraw.assert_not_called()

    def test_direct_stamp_has_priority_over_unconfirmed_draw(self):
        hand = 'AY 9Y 7Y 5Y 2Y 7R 6B 3G'.split()
        gap = best(hand, Rules()).score + 1
        with patch('vine_precision_end.final_redraw') as redraw:
            item, move = solve(hand, gap, 1, 1, stamps={'quill'})
        self.assertEqual(item, 'quill')
        self.assertGreaterEqual(move.score, gap)
        redraw.assert_not_called()

    def test_visible_two_play_finish_preserves_the_other_slots(self):
        hand = '2Y 3B 5R 7G 9Y AY AR'.split()
        rules = Rules(informants=('orphan',))
        _, first = solve(hand, 1259, 2, 1, rules=rules)
        self.assertEqual((first.name, first.score, first.picks), ('散证', 323, (0, 1, 2, 3, 4)))
        self.assertIn('936', first.reason)
        self.assertEqual(rules.unscored, 0)

    def test_made_hand_is_not_split_for_underpowered_pair(self):
        hand = 'AY KY JY 8Y 7Y 7G 5G 2G'.split()
        with patch('vine_rules.PRECISION_ENGINE', 'v1'):
            item, move = solve(hand, 2250, 4, 3, rules=Rules(moon_feather=True))
            self.assertEqual((item, move.name), ('', '同族'))
            self.assertEqual(move.picks, (0, 1, 2, 3, 4))
        # In default v2 engine, may discard non-flush kickers to chase straight flush,
        # but never splits the made flush to play the underpowered 7Y-7G pair.
        item2, move2 = solve(hand, 2250, 4, 3, rules=Rules(moon_feather=True))
        self.assertEqual(item2, '')
        self.assertNotEqual(move2.picks, (4, 5))

    def test_precision_engine_switch_v1_rollback(self):
        import vine_rules
        hand = tuple('KY KG QY QB TY 5R 5G 4R'.split())
        seen = set('JB AG 7B 2R 9B 6R 4G 9Y 3Y 8Y 4B JR TR'.split()) | set(hand)
        self.assertEqual(vine_rules.PRECISION_ENGINE, 'v2')
        _, v2_move = solve(hand, 280, 3, 0, seen=seen, round_target=300)
        self.assertEqual((v2_move.name, len(v2_move.picks)), ('成对', 2))
        with patch('vine_rules.PRECISION_ENGINE', 'v1'):
            _, v1_move = solve(hand, 280, 3, 0, seen=seen, round_target=300)
            self.assertEqual((v1_move.name, v1_move.picks), ('双发', (0, 1, 5, 6, 7)))

    def test_uncertain_multiplication_order_never_claims_rank_order_odds(self):
        from vine_precision_end import final_redraw
        cards = 'KY 8Y AB 7B JR TR QG 2G'.split()
        rules = Rules(informants=('coronation', 'gold_moon'), discards=1)
        seen = set(DECK) - set('2Y 2R 3R 4G 5R 6R 8B 9B TG KG'.split())
        self.assertIsNone(final_redraw(cards, rules, 375, seen))
        _, choice = solve(cards, 375, 1, 1, rules=rules, seen=seen)
        self.assertNotIn('达标概率', choice.reason)

    def test_hidden_bonus_or_mark_does_not_advertise_exact_odds(self):
        hand = 'AB KY JR TB TR 8Y 6B 6G'.split()
        for rules in (Rules(marks={1:'gift'}), Rules(informants=('unknown',))):
            _, action = solve(hand, 650, 1, 1, rules=rules)
            self.assertNotIn('达标概率', action.reason)
            self.assertTrue(1 <= len(action.picks) <= 5)

    def test_cancellation_stops_all_paths_without_substituting_a_move(self):
        hand = 'AB KY JR TB TR 8Y 6B 6G'.split()
        for plays, discards in ((1, 1), (2, 0), (3, 3)):
            with self.subTest(plays=plays):
                calls = []
                def stop(done, count):
                    calls.append((done, count))
                    if len(calls) == 2:
                        raise InterruptedError('stop')
                with self.assertRaisesRegex(InterruptedError, 'stop'):
                    solve(hand, 5500, plays, discards, progress=stop)
                self.assertEqual(len(calls), 2)

class PrecisionShopping(TestCase):
    def setUp(self):
        self.reader = Mock()
        self.bot = vine.Vine(SimpleNamespace(stop=Event()), Mock(),
                             vine.VinePlan(strategy='precision'), self.reader)
        self.bot.current_level = (1, 5)
        self.bot.round = 3
        self.bot.shop_context = (3, 12, 300, ())
        self.order = ('安可', '加冕', '同心拉格', '公信之冠')
        self.offers = [('同心拉格', 3, 10, 20), ('加冕', 8, 30, 40), ('安可', 6, 50, 60)]
        self.cash = self.enterContext(patch('vine.shop_funds', return_value=14))
        self.rank = self.enterContext(patch('vine_precision_shop.rank_offers', wraps=rank_offers))

    def order_at(self, text):
        slot = re.search(r'知情者(\d+)/(\d+)', text)
        return self.bot._precision_order(self.order, self.offers, slot, object())

    def test_rank_only_live_affordable_candidates_and_recalculate_after_purchase(self):
        first = self.order_at('知情者0/5')
        self.assertEqual(first[0], '加冕')
        self.assertCountEqual(first, self.order)
        self.bot._shop_credit('加冕')
        self.cash.return_value = 6
        second = self.order_at('知情者1/5')
        self.assertEqual(second[0], '安可')
        self.assertNotIn('加冕', self.rank.call_args.args[1])
        self.assertEqual(self.rank.call_args.args[4].informants, ('coronation',))
        self.assertEqual(self.bot.owned, {'加冕'})
        self.assertEqual(self.rank.call_count, 2)

    def test_unknown_stale_full_or_invalid_state_does_not_change_order(self):
        for count in ('', '知情者1/5', '知情者5/5', '知情者0/9'):
            self.assertEqual(self.order_at(count), self.order)
        self.bot.shop_context = (2, 12, 225, ())
        self.assertEqual(self.order_at('知情者0/5'), self.order)
        self.bot.shop_context = (3, 12, 300, ())
        self.bot._shop_credit('同心拉格')
        self.assertEqual(self.order_at('知情者0/5'), self.order)
        self.rank.assert_not_called()

    def test_rank_never_bypasses_real_pick_validation(self):
        self.reader.words.return_value = [('知情者0/5', 0, 0)]
        order = self.order_at('知情者0/5')
        with patch('vine.store_offers', return_value=[('加冕', 8, 30, 40)]):
            self.assertEqual(vine.shop_pick(self.reader, None, set(), order), ('加冕', 30, 40, 14, 8))
            self.cash.return_value = 7
            self.assertIsNone(vine.shop_pick(self.reader, None, set(), order))
            self.cash.return_value = 14
            self.reader.words.return_value = [('知情者5/5', 0, 0)]
            self.assertIsNone(vine.shop_pick(self.reader, None, set(), order))

    def test_role_policies_still_exclude_dead_bonuses(self):
        for hero, excluded in ((3, {'加冕', '安可', '首秀'}), (6, {'同盟', '血蔷之冠', '霜雪之冠'})):
            self.assertTrue(excluded.isdisjoint(vine.shop_order('precision', Counter(), (), hero)))

    def test_cancel_propagates_without_credit_or_purchase(self):
        self.bot.b.stop.set()
        with self.assertRaises(vine.core.AbortRequested):
            self.order_at('知情者0/5')
        self.assertFalse(self.bot.owned)


class PrecisionRechecks(TestCase):
    def test_trial_hands_model_real_hand_sizes_and_physical_decks(self):
        from vine_precision_shop import _trial_hands
        from vine_roles import role_deck
        for hero in range(1, 7):
            hands = _trial_hands(hero)
            self.assertEqual(len(hands), 32)
            self.assertTrue(all(len(hand) == (10 if hero == 5 else 8) for hand in hands))
            self.assertTrue(all(Counter(hand) <= Counter(role_deck(hero)) for hand in hands))
            suits = Counter(card[1] for hand in hands for card in hand)
            self.assertEqual(len(set(suits.values())), 1)

    def test_lookahead_requires_exact_room_and_current_target(self):
        from vine_rooms import next_targets
        expected = (1500, 2250, 3000, 4000, 6000, 8000)
        self.assertEqual(next_targets(1, 7, 3, 14, 300), expected)
        self.assertEqual(next_targets(2, 2, 3, 14, 300), expected)
        self.assertEqual(next_targets(5, 2, 13, 14, 25000), (37500,))
        for unknown in ((5, None, 3, 14, 300), (None, 2, 3, 14, 300),
                        (6, 0, 3, 14, 300), (5, 2, 4, 14, 1100),
                        (5, 2, 14, 14, 37500), (1, -1, 1, 12, 150)):
            self.assertEqual(next_targets(*unknown), ())
        order = ('同心拉格', '加冕')
        for difficulty, label in ((2, '下一回合'), (None, '优先选')):
            result, reason = rank_offers(order, order, (), vine.SHOP_EFFECTS, Rules(),
                                         hero=2, round_num=3, total_rounds=14, target=300,
                                         difficulty=difficulty, cap=6)
            self.assertIn(label, reason)
            self.assertEqual('下一回合' in reason, difficulty is not None)
            self.assertCountEqual(result, order)

    def test_unknown_owned_effect_and_missing_role_keep_fallback(self):
        order = ('同心拉格', '安可', '加冕')
        for hero, effects in ((None, ()), (4, ('unknown',)), (4, ('radiate',))):
            result, _ = rank_offers(order, order, (), vine.SHOP_EFFECTS,
                                    Rules(informants=effects), hero=hero,
                                    round_num=1, total_rounds=14, target=150, cap=4)
            self.assertEqual(result, order)

    def test_unknown_or_invalid_prices_cannot_promote_offers(self):
        order = ('同心拉格', '加冕')
        for price in (0, -1, 19, True, None, '5'):
            result, _ = rank_offers(order, {'加冕':price}, (), vine.SHOP_EFFECTS,
                                    Rules(), hero=1, round_num=1, total_rounds=12, target=150, cap=5)
            self.assertEqual(result, order)

    def test_cheap_weak_items_do_not_claim_the_last_slot_by_default(self):
        order = vine.shop_order('precision', Counter(), {'同乐之冠', '加冕', '血亲之冠'}, 5)
        self.assertIn('公信之冠', order)
        self.assertTrue({'二进之冠', '穷途之冠', '孤行之冠'}.isdisjoint(order))
