"""Precision scoring for repeated-rank flushes. Offline unittest only."""
from collections import Counter
from unittest import TestCase

from vine_rules import Rules,_choices,_cycle,best,growth_choice,mark_key,pattern,plan,transmute


class RecordedCrown(TestCase):
    def test_turn_eleven_requires_confirmed_cunning_to_finish_with_two_queens(self):
        cards='AG QY QG JG 9Y 7Y 4Y 2G'.split()
        levels={'同族':(110,18),'成对':(60,6),'三二互证':(85,9)}
        # Same turn, one green flush already played. The paired deck has two copies.
        seen=Counter(cards)+Counter('AG KG 9G 4G 3G'.split())
        for count,expected in ((0,2408),(1,3268)):
            with self.subTest(confirmed_cunning=count):
                rules=Rules(levels,('blood','coronation','heir'),3,{},moon_feather=True,cunning=count)
                self.assertEqual(rules.score('成对',cards[1:3]),expected)
                _,move=plan(cards,rules,2568,3,3,strategy='precision',round_target=15000,seen=seen)
                if count:
                    self.assertEqual((move.name,move.picks,move.score),('成对',(1,2),expected))
                else:
                    self.assertLess(move.score,2568)
                    self.assertNotEqual((move.name,move.picks),('成对',(1,2)))
                    if move.name!='弃牌':
                        self.assertFalse(set(move.picks)&{1,2})


class RepeatedRankFlush(TestCase):
    def test_recorded_snow_flush_with_a_duplicate_copy_scores_love_flush(self):
        cards='AB 9B 3B 2B 2B'.split()
        self.assertEqual(pattern(cards),'同族')
        rules=Rules(informants=('love_flush',))
        self.assertEqual(rules.score('同族',cards,(0,1,2,3,4)),924)
        move=best(cards,rules)
        self.assertEqual((move.name,move.picks,move.score),('同族',(0,1,2,3,4),924))

    def test_repeated_flushes_with_pair_or_two_pairs_are_same_family(self):
        one_pair='AB 9B 3B 2B 2B'.split()
        two_pairs='KB KB 9B 9B 2B'.split()
        trip_and_singles='AB AB AB 9B 3B'.split()
        for hand in (one_pair,two_pairs,trip_and_singles):
            with self.subTest(hand=' '.join(hand)):
                self.assertEqual(pattern(hand),'同族')
                self.assertIn((0,1,2,3,4),{m.picks for m in _choices(hand,Rules())
                                          if m.name=='同族'})

    def test_repeated_ranks_that_are_not_flush_do_not_become_same_family(self):
        for hand in ('AB 9B 3B 2B 2G','KB KR 9B 9G 2Y','AB AB AB 9G 3R'):
            with self.subTest(hand=hand):
                cards=hand.split()
                self.assertIsNone(pattern(cards))
                self.assertFalse(any(m.name=='同族' for m in _choices(cards,Rules())))

    def test_full_house_keeps_three_two_priority_even_when_suited(self):
        suited='AB AB AB 2B 2B'.split()
        self.assertEqual(pattern(suited),'三二互证')
        self.assertEqual(pattern('AB AG AB 2G 2B'.split(),True),'三二互证')
        moves=_choices(suited,Rules())
        self.assertIn('三二互证',{m.name for m in moves})
        self.assertNotIn('同族',{m.name for m in moves})

    def test_trip_plus_two_singles_is_flush_but_not_three_card_only(self):
        suited='AB AB AB 9B 3B'.split()
        self.assertEqual(pattern(suited),'同族')
        names={m.name for m in _choices(suited,Rules())}
        self.assertIn('同族',names)
        self.assertIn('三方',names)
        mixed='AB AG AB 2B 3G'.split()
        self.assertIsNone(pattern(mixed))
        self.assertEqual(pattern(mixed,True),'同族')

    def test_four_family_priority_is_not_stolen_by_a_flush(self):
        four='AB AG AR AY'.split()
        self.assertEqual(pattern(four),'四家族')
        self.assertEqual(pattern('AB AG AB AG'.split(),True),'四家族')
        # A fifth kicker in one family must not turn four-of-a-kind into 同族.
        kicker='AB AG AB AG KB'.split()
        self.assertIsNone(pattern(kicker))
        self.assertIsNone(pattern(kicker,True))
        move=best(kicker,Rules(informants=('alliance',)))
        self.assertEqual((move.name,move.picks),('四家族',(0,1,2,3)))

    def test_alliance_repeated_flush_uses_original_suits_for_scoring(self):
        cards='AB AG 2B 2G 3B'.split()
        self.assertIsNone(pattern(cards))
        self.assertEqual(pattern(cards,True),'同族')
        self.assertEqual(best(cards,Rules(informants=('alliance',))).name,'同族')

    def test_straights_need_five_distinct_ranks_and_keep_straight_flush(self):
        self.assertEqual(pattern('AY 2Y 3Y 4Y 5Y'.split()),'族中秘闻')
        self.assertEqual(pattern('AY 2B 3Y 4R 5Y'.split()),'连环')
        self.assertEqual(pattern('2Y 3Y 4Y 5Y 6Y'.split()),'族中秘闻')
        self.assertEqual(pattern('2B 3Y 4R 5G 6B'.split()),'连环')
        self.assertEqual(pattern('3B 3B 4B 5B 6B'.split()),'同族')
        self.assertIsNone(pattern('3B 3G 4Y 5R 6B'.split()))

    def test_duplicate_faces_keep_marks_on_physical_slots(self):
        cards='AB 9B 3B 2B 2B'.split()
        self.assertEqual([mark_key(cards,i) for i in (0,3,4)],['AB',3,4])
        rules=Rules(marks={3:'quill'})
        self.assertEqual(rules.score('同族',cards,(0,1,2,3,4)),770)
        # A mark on only one duplicate copy must not retrigger on the other.
        self.assertNotEqual(rules.score('同族',cards,(0,1,2,3,4)),
                            Rules(marks={'2B':'quill'}).score('同族',cards,(0,1,2,3,4)))
        both=Rules(marks={3:'quill',4:'gift'})
        self.assertEqual(both.score('同族',cards,(0,1,2,3,4)),1540)

    def test_legal_suit_conversion_still_finds_flush_and_rejects_duplicate_faces(self):
        cards='AY 3Y 5B 7B 9B'.split()
        turn=transmute(cards,Rules(),500,'Y')
        self.assertEqual((turn.name,turn.picks,turn.score),('转色',(2,3,4),510))
        illegal='AY AB 2B 3B 4B'.split()
        self.assertIsNone(transmute(illegal,Rules(),300,'B'))

    def test_growth_choice_matches_cycle_highest_rank_scoring(self):
        cards='AY KG 9B 8R 7Y 6B 4G 2R'.split()
        rules=Rules(informants=('orphan','even_mult'),discards=0,last_play=True)
        choice=growth_choice(cards,rules)
        self.assertIsNotNone(choice)
        self.assertEqual((choice.name,choice.picks,choice.score),('散证',(3,4,5,6,7),378))
        front=_cycle(cards,(0,1,2,3,4),rules)
        self.assertIsNotNone(front)
        self.assertEqual(front.score,357)
