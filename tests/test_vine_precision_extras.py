"""智能精算：普通出牌附带不计分杂牌的离线正负例。"""
from random import Random
from unittest import TestCase

import vine_rules
from vine_rules import DECK, Choice, Rules, best, pattern
from vine_precision_extras import attach_extras


class PrecisionExtrasPositive(TestCase):
    def test_pair_carries_low_isolated_junk_without_changing_score(self):
        cards = ('7Y', '7B', '2G', '5R', '9B', 'KG')
        rules = Rules()
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core), '先拿分')
        result = attach_extras(cards, rules, move, 200, 3)
        self.assertIsNot(result, move)
        self.assertIsInstance(result, Choice)
        self.assertEqual(result.name, '成对')
        self.assertEqual(result.score, move.score)
        self.assertEqual(result.picks, (0, 1, 2, 3, 4))
        self.assertTrue(set(core) <= set(result.picks))
        self.assertEqual(
            rules.score('成对', ['7Y', '7B'], core, extras=3), move.score)
        self.assertIn('智能精算', result.reason)
        self.assertIn('杂牌', result.reason)
        self.assertIn('补牌', result.reason)
        self.assertIn('牌型与得分不变', result.reason)
        self.assertIn('先拿分', result.reason)
        # 高牌 KG 不是低潜力杂牌，保留。
        self.assertNotIn(5, result.picks)

    def test_single_only_takes_lower_rank_junk_to_keep_scoring_slot(self):
        cards = ('9Y', '2G', '5R', '7B', 'KG')
        rules = Rules()
        core = (4,)
        move = Choice('散证', core, rules.score('散证', ['KG'], core))
        result = attach_extras(cards, rules, move, 100, 2)
        self.assertIsNot(result, move)
        self.assertEqual((result.name, result.score), (move.name, move.score))
        self.assertEqual(result.picks, (0, 1, 2, 3, 4))
        # 最高牌仍然是原核心 KG。
        self.assertEqual(
            vine_rules._cycle_core(cards, result.picks, False), (4,))
        self.assertEqual(pattern([cards[i] for i in result.picks]), None)

    def test_alliance_protects_family_cards_but_takes_other_family_junk(self):
        cards = ('7Y', '7R', '6Y', '8R', '9Y', '2B', '3G')
        rules = Rules(informants=('alliance',))
        core = (0, 1)
        move = Choice(
            '成对', core, rules.score('成对', ['7Y', '7R'], core))
        result = attach_extras(cards, rules, move, 400, 3)
        self.assertIsNot(result, move)
        self.assertEqual(result.name, '成对')
        self.assertEqual(result.score, move.score)
        # YR 家族已有 5 张潜质同族，6Y/8R/9Y 不能被带走。
        self.assertEqual(result.picks, (0, 1, 5, 6))
        self.assertFalse({2, 3, 4} & set(result.picks))

    def test_even_informant_protects_even_junk(self):
        cards = ('7Y', '7B', '2G', '4R', '9B', 'KG')
        rules = Rules(informants=('even',))
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core))
        result = attach_extras(cards, rules, move, 200, 3)
        self.assertIsNot(result, move)
        self.assertEqual(result.picks, (0, 1, 4))
        self.assertFalse({2, 3} & set(result.picks))

    def test_suit_bonus_informant_protects_that_suit(self):
        cards = ('7Y', '7B', '2G', '4R', '9B', 'KG')
        rules = Rules(informants=('wind',))
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core))
        result = attach_extras(cards, rules, move, 200, 3)
        self.assertIsNot(result, move)
        self.assertEqual(result.picks, (0, 1, 3, 4))
        # 2G 与 KG 都受长风加成，不能当杂牌。
        self.assertFalse({2, 5} & set(result.picks))

    def test_marks_are_protected_by_slot_or_face(self):
        cards = ('7Y', '7B', '2G', '5R', '9B', 'KG')
        core = (0, 1)
        for marks in ({2: 'quill'}, {'2G': 'gift'}):
            rules = Rules(marks=marks)
            move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core))
            result = attach_extras(cards, rules, move, 200, 3)
            self.assertIsNot(result, move)
            self.assertEqual(result.picks, (0, 1, 3, 4))
            self.assertNotIn(2, result.picks)

    def test_seen_caps_number_of_extras_and_blocks_when_no_unseen(self):
        cards = ('7Y', '7B', '2G', '5R', '9B', 'KG')
        rules = Rules()
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core))
        all_seen = DECK
        self.assertIs(
            attach_extras(cards, rules, move, 200, 3, seen=all_seen), move)
        # The pair already needs two replacement cards.
        one_left = set(DECK) - {'AY'}
        self.assertIs(attach_extras(cards, rules, move, 200, 3, seen=one_left), move)
        three_left = set(DECK) - {'AY','AB','AR'}
        result = attach_extras(cards, rules, move, 200, 3, seen=three_left)
        self.assertEqual(result.picks, (0, 1, 2))

    def test_does_not_mutate_inputs(self):
        cards = ['7Y', '7B', '2G', '5R', '9B', 'KG']
        rules = Rules(marks={2: 'quill'})
        core = (0, 1)
        original_cards = list(cards)
        original_marks = dict(rules.marks)
        reason = '先拿分'
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core), reason)
        result = attach_extras(cards, rules, move, 200, 3)
        self.assertEqual(cards, original_cards)
        self.assertEqual(rules.marks, original_marks)
        self.assertEqual(move.picks, core)
        self.assertEqual(move.reason, reason)
        self.assertEqual(list(result.picks), sorted(result.picks))
        self.assertEqual(len(set(result.picks)), len(result.picks))


class PrecisionExtrasNegative(TestCase):
    def setUp(self):
        self.cards = ('7Y', '7B', '2G', '5R', '9B', 'KG')
        self.rules = Rules()
        self.core = (0, 1)
        self.move = Choice(
            '成对', self.core,
            self.rules.score('成对', ['7Y', '7B'], self.core))

    def test_discard_special_and_inconsistent_moves_untouched(self):
        cards, rules = self.cards, self.rules
        discard = Choice('弃牌', (2, 3), 0, '换牌')
        self.assertIs(attach_extras(cards, rules, discard, 200, 3), discard)
        for name in ('转色', '印记', '不存在的牌型'):
            special = Choice(name, (0, 1), 90)
            self.assertIs(
                attach_extras(cards, rules, special, 200, 3), special)
        # 原 Choice 的得分与规则计算不一致时也不能凭感觉附带。
        wrong = Choice('成对', self.core, self.move.score + 1)
        self.assertIs(attach_extras(cards, rules, wrong, 200, 3), wrong)
        wrong_name = Choice('三方', self.core, self.move.score)
        self.assertIs(attach_extras(cards, rules, wrong_name, 200, 3), wrong_name)

    def test_cannot_pass_now_or_no_future_play_returns_original(self):
        cards, rules, move = self.cards, self.rules, self.move
        self.assertIs(attach_extras(cards, rules, move, move.score, 3), move)
        self.assertIs(attach_extras(cards, rules, move, move.score - 1, 3), move)
        self.assertIs(attach_extras(cards, rules, move, 200, 1), move)
        self.assertIs(attach_extras(cards, rules, move, 200, 0), move)

    def test_five_card_play_has_no_room_for_extras(self):
        cards = ('7Y', '7B', '2G', '2R', '2B')
        rules = Rules()
        core = (0, 1, 2, 3, 4)
        move = Choice(
            '三二互证', core,
            rules.score('三二互证', [cards[i] for i in core], core))
        self.assertIs(attach_extras(cards, rules, move, 999, 3), move)

    def test_extras_that_change_score_under_orphan_or_discard_child_are_refused(self):
        cards = self.cards
        for effect in ('orphan', 'discard_child'):
            rules = Rules(informants=(effect,))
            core = self.core
            move = Choice(
                '成对', core, rules.score('成对', ['7Y', '7B'], core))
            self.assertIs(attach_extras(cards, rules, move, 200, 3), move)

    def test_unknown_informant_is_treated_as_uncertain(self):
        rules = Rules(informants=('preferred',))
        move = Choice(
            '成对', self.core, rules.score('成对', ['7Y', '7B'], self.core))
        self.assertIs(
            attach_extras(self.cards, rules, move, 200, 3), move)

    def test_all_protected_or_high_cards_leaves_move_unchanged(self):
        cards = ('7Y', '7B', 'KG', 'QY', 'JR')
        move = Choice(
            '成对', self.core, self.rules.score('成对', ['7Y', '7B'], self.core))
        self.assertIs(
            attach_extras(cards, self.rules, move, 200, 3), move)

    def test_does_not_take_duplicate_or_straight_draw_cards(self):
        # 9B 与核心 9Y 同点数，不能被当成杂牌凑成对子。
        cards = ('9Y', '9B')
        rules = Rules()
        single = Choice('散证', (0,), rules.score('散证', ['9Y'], (0,)))
        self.assertIs(attach_extras(cards, rules, single, 100, 2), single)

        # 23456 已是连环潜力，不能为了带走 6 而拆掉顺子构件。
        straight = ('6Y', '2G', '3R', '4B', '5G')
        single = Choice('散证', (0,), rules.score('散证', ['6Y'], (0,)))
        self.assertIs(attach_extras(straight, rules, single, 200, 3), single)

    def test_does_not_form_stronger_flush_under_alliance(self):
        cards = ('7Y', '7R', '2Y', '3Y', '4Y')
        rules = Rules(informants=('alliance',))
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7R'], core))
        self.assertIs(attach_extras(cards, rules, move, 400, 3), move)

    def test_protects_other_pairs_and_four_card_straight_draw(self):
        rules = Rules()
        cards = ('7Y', '7B', '3R', '3G', '2G')
        core = (0, 1)
        move = Choice('成对', core, rules.score('成对', ['7Y', '7B'], core))
        result = attach_extras(cards, rules, move, 200, 3)
        self.assertIsNot(result, move)
        self.assertEqual(result.picks, (0, 1, 4))
        self.assertFalse({2, 3} & set(result.picks))

        draw_cards = ('5Y', '5B', '7R', '8G', '9Y', 'TR', '2B')
        move = Choice('成对', core, rules.score('成对', ['5Y', '5B'], core))
        result = attach_extras(draw_cards, rules, move, 200, 3)
        self.assertIsNot(result, move)
        self.assertEqual(result.picks, (0, 1, 6))
        self.assertFalse({2, 3, 4, 5} & set(result.picks))


class PrecisionExtrasInvariants(TestCase):
    def test_random_hands_never_change_pattern_score_or_core(self):
        rng = Random(202409)
        rules_list = [
            Rules(),
            Rules(informants=('alliance',)),
            Rules(informants=('even',)),
            Rules(informants=('wind',)),
            Rules(informants=('coronation',)),
        ]
        for _ in range(60):
            cards = tuple(rng.sample(DECK, 8))
            for rules in rules_list:
                move = best(cards, rules)
                needed = move.score * 2 + 100
                result = attach_extras(cards, rules, move, needed, 3)
                if result is move:
                    continue
                self.assertIsInstance(result, Choice)
                self.assertEqual(result.name, move.name)
                self.assertEqual(result.score, move.score)
                self.assertTrue(set(move.picks) <= set(result.picks))
                self.assertLessEqual(len(result.picks), 5)
                self.assertEqual(list(result.picks), sorted(result.picks))
                self.assertEqual(len(set(result.picks)), len(result.picks))
                extras = tuple(
                    i for i in result.picks if i not in move.picks)
                self.assertTrue(extras)
                alliance = 'alliance' in rules.informants
                self.assertEqual(
                    vine_rules._cycle_core(cards, result.picks, alliance),
                    tuple(sorted(move.picks)))
                core_cards = [cards[i] for i in move.picks]
                self.assertEqual(
                    rules.score(
                        result.name, core_cards, move.picks, extras=len(extras)),
                    move.score)
                for i in extras:
                    self.assertNotIn(i, rules.marks or {})
                    self.assertNotIn(cards[i], rules.marks or {})
                    self.assertNotIn(cards[i][0], 'TJQKA')
