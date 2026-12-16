"""Offline endgame planning. No capture, key or mouse input."""
from itertools import combinations
from random import Random
from unittest import TestCase

from vine_rules import DECK,Rules,best,pattern,plan,_choices


class Strategy(TestCase):
    cards=tuple('AY AR QY TR TG 7B 6Y 4G'.split())

    def test_reported_first_round_finishes_with_double_pair(self):
        seal,move=plan(self.cards,Rules(discards=3),150,4,3,{'quill'})
        self.assertEqual((seal,move.name,move.picks,move.score),('','双发',(0,1,3,4),164))

    def test_two_separate_pairs_can_beat_a_single_double_pair(self):
        # One double pair is 164. Two separate pairs are 104 + 100.
        rules=Rules(discards=3)
        move=plan(self.cards,rules,200,2,3)[1]
        self.assertEqual((move.picks,move.score),((0,1),104))
        remaining=tuple(c for i,c in enumerate(self.cards) if i not in move.picks)
        self.assertEqual(best(remaining,rules).score,100)
        self.assertEqual(plan(self.cards,rules,200,1,0)[1].name,'双发')

    def test_last_play_cannot_submit_a_known_loss_while_a_draw_remains(self):
        cards='AY AB AG 7R 7Y 6Y 3B 2G'.split()
        self.assertEqual(best(cards,Rules()).score,642)
        # Three aces have an out to four of a kind for 992.
        turn=plan(cards,Rules(discards=1),900,1,1)[1]
        self.assertEqual((turn.name,turn.picks),('弃牌',(3,4,5,6,7)))
        self.assertEqual(plan(cards,Rules(),900,1,0)[1].name,'三二互证')

    def test_keep_four_toward_a_boosted_straight_or_flush(self):
        for hand,bonus,needed,drop in [
                ('AY KR QY JB 9G 7B 6Y 4G','run_mult',1300,(4,5,6,7)),
                ('AY KR QY JB 8Y 7B 6Y 4G','blood',1000,(1,3,5,7))]:
            turn=plan(hand.split(),Rules(informants=(bonus,),discards=1),needed,1,1)[1]
            self.assertEqual((turn.name,turn.picks),('弃牌',drop))

    def test_spare_bonus_is_not_assumed_after_second_to_last_discard(self):
        cards='AY AR QY JB 9G 7B 6Y 4G'.split()
        rules=Rules(informants=('spare',),discards=2)
        move=plan(cards,rules,2000,2,2)[1]
        self.assertEqual((move.name,move.score),('成对',884))
        self.assertEqual(rules.discards,2)

    def test_fast_scoring_preserves_every_legal_subset_and_duplicate_slot(self):
        rng=Random(319)
        cases=['AY 2Y 3Y 4Y 5Y 5Y 5B 5G'.split(),'TB TY TR 5G 5G 5R 6R 7Y'.split()]
        cases.extend(rng.choices(DECK,k=8) for _ in range(75))
        for cards in cases:
            rules=Rules(informants=('heir','wind'),marks={4:'quill'})
            expected={}
            for n in range(1,6):
                for idx in combinations(range(8),n):
                    hand=[cards[i] for i in idx]
                    name=pattern(hand)
                    if name:expected[idx]=(name,rules.score(name,hand,idx))
            moves=_choices(cards,rules)
            self.assertEqual(len(moves),len(expected))
            self.assertEqual({m.picks:(m.name,m.score) for m in moves},expected)

    def test_keep_known_rose_conversion_instead_of_spending_the_four(self):
        rules=Rules({'同族':(65,9)},('crown','chain','blood'),4)
        cards='AR KR TG 6B 4R 4B 4G 2G'.split()
        seal,turn=plan(cards,rules,1500,4,4,{'quill','rose'})
        self.assertEqual((seal,turn.name,turn.picks),('','弃牌',(3,5,6,7)))
        # Feed the observed replacement cards. The resulting flush beats 1500.
        drawn='AR KR TY TG 9R 8G 4R 3Y'.split()
        rules.discards=3
        seal,turn=plan(drawn,rules,1500,4,3,{'quill','rose'})
        self.assertEqual((seal,turn.score),('rose',1557))
        self.assertEqual([drawn[i][0] for i in turn.picks],['T','8'])
