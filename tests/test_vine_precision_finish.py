"""Offline tests for the two-play precision finish."""
from copy import deepcopy
from unittest import TestCase

from vine_precision_finish import finish_two
from vine_rules import Rules


class PrecisionTwoPlayFinish(TestCase):
    def test_direct_win_is_played_immediately(self):
        cards='AY AR QY TR TG 7B 6Y 4G'.split()
        move=finish_two(cards,Rules(),150)
        self.assertEqual((move.name,move.picks,move.score),
                         ('双发',(0,1,3,4),164))
        self.assertIn('164',move.reason)
        self.assertIn('150',move.reason)
        self.assertIn('直接',move.reason)

    def test_orphan_five_card_growth_raises_unscored_for_second_play(self):
        cards='2Y 3B 5R 7G 9Y AY AR'.split()
        rules=Rules(informants=('orphan',))
        original=deepcopy(rules)
        move=finish_two(cards,rules,1259)
        self.assertEqual((move.name,move.picks,move.score),
                         ('散证',(0,1,2,3,4),323))
        # 323 (extras=4, unscored=0) + pair A after unscored becomes 4.
        self.assertEqual(rules.score('散证',[cards[4]],[4],extras=4),323)
        self.assertEqual(rules.score('成对',['AY','AR'],(5,6)),104)
        after=Rules(informants=('orphan',),unscored=4,last_play=True)
        self.assertEqual(after.score('成对',['AY','AR'],(5,6)),936)
        self.assertIn('323',move.reason)
        self.assertIn('936',move.reason)
        self.assertIn('1259',move.reason)
        self.assertIn('孤行累计 4 张',move.reason)
        self.assertEqual(rules,original)

    def test_rhythm_grows_before_the_second_chain(self):
        cards='2Y 3B 4R 5G 6Y 8B 9R TR JG QY'.split()
        rules=Rules(informants=('rhythm',),rhythm_runs=1)
        move=finish_two(cards,rules,888)
        self.assertEqual((move.name,move.picks,move.score),
                         ('连环',(5,6,7,8,9),468))
        # The second 连环 is scored with rhythm_runs=2, so it gets three runs.
        after=Rules(informants=('rhythm',),rhythm_runs=2,last_play=True)
        self.assertEqual(after.score('连环',cards[:5],(0,1,2,3,4)),420)
        self.assertIn('420',move.reason)
        self.assertIn('888',move.reason)
        self.assertIn('节律累计 2 次',move.reason)

    def test_slots_are_never_reused(self):
        cards='KY KR 9Y 9R 2B 3G 4G 6B'.split()
        rules=Rules()
        self.assertIsNone(finish_two(cards,rules,200))
        move=finish_two(cards,rules,196)
        self.assertEqual((move.name,move.picks,move.score),
                         ('成对',(0,1),100))
        self.assertIn('保留原第 3、4 张打成对',move.reason)
        self.assertIn('196',move.reason)
        # The same double pair twice would exceed 200 only by reusing slots.
        self.assertEqual(Rules().score('双发',cards[:4],(0,1,2,3)),156)

    def test_upgraded_levels_are_kept_for_both_plays(self):
        cards='KY KR 9Y 9R 2B 3G 4G 6B'.split()
        rules=Rules(levels={'成对':(50,4)})
        original=deepcopy(rules)
        move=finish_two(cards,rules,500)
        self.assertEqual((move.name,move.picks,move.score),
                         ('成对',(0,1),280))
        self.assertIn('552',move.reason)
        self.assertEqual(rules,original)

    def test_slot_mark_survives_for_the_second_play(self):
        cards='2Y 3B 4R 5G 6Y 8B 9R TR JG QY'.split()
        rules=Rules(informants=('last_stand',),discards=2,marks={5:'quill'})
        move=finish_two(cards,rules,2000)
        # The marked hand scores 696 as first, or 2088 when saved for last.
        self.assertEqual((move.name,move.picks,move.score),
                         ('连环',(0,1,2,3,4),240))
        self.assertIn('2088',move.reason)
        self.assertIn('2328',move.reason)
        self.assertIn('印记',move.reason)
        self.assertEqual(rules.marks,{5:'quill'})

    def test_last_stand_triples_the_second_play(self):
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        rules=Rules(informants=('last_stand',),discards=2)
        move=finish_two(cards,rules,489)
        self.assertEqual((move.name,move.picks,move.score),
                         ('散证',(0,),21))
        self.assertIn('468',move.reason)
        self.assertIn('489',move.reason)
        self.assertIn('最后一战',move.reason)
        self.assertFalse(rules.last_play)
        self.assertEqual(Rules(informants=('last_stand',),last_play=True)
                         .score('双发',['KY','KB','9Y','9G'],(1,2,3,4)),468)

    def test_two_decks_keep_physical_slots_and_slot_marks(self):
        cards='2Y 3B 4R 5G 6Y 2Y 3B 4R 5G 6Y'.split()
        plain=finish_two(cards,Rules(),480)
        self.assertEqual((plain.name,plain.picks,plain.score),
                         ('连环',(0,1,2,3,4),240))
        self.assertIn('6、7、8、9、10',plain.reason)
        self.assertIn('480',plain.reason)

        rules=Rules(informants=('last_stand',),discards=2,marks={5:'quill'})
        move=finish_two(cards,rules,1500)
        self.assertEqual((move.name,move.picks,move.score),
                         ('连环',(0,1,2,3,4),240))
        self.assertIn('1440',move.reason)
        self.assertIn('1680',move.reason)
        self.assertEqual(rules.marks,{5:'quill'})
        self.assertFalse(rules.last_play)

    def test_unreachable_target_and_progress_contract(self):
        cards='2Y 3B 4R 7G'.split()
        calls=[]
        result=finish_two(cards,Rules(),10000,
                          progress=lambda done,total:calls.append((done,total)))
        self.assertIsNone(result)
        self.assertTrue(calls)
        self.assertTrue(all(0<done<=total for done,total in calls))
        self.assertEqual({total for _,total in calls},{calls[0][1]})
        self.assertEqual([done for done,_ in calls],
                         sorted(done for done,_ in calls))
        self.assertEqual(calls[-1][0],calls[-1][1])

    def test_progress_callback_errors_propagate(self):
        cards='2Y 3B 4R 7G'.split()
        class Cancel(Exception):pass
        calls=[]
        def stop(done,total):
            calls.append(done)
            raise Cancel('stop')
        with self.assertRaises(Cancel):
            finish_two(cards,Rules(),10000,progress=stop)
        self.assertTrue(calls)
