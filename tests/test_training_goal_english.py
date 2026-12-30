"""English Training Target, isolated from the assistant display language."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
import training_goal_scan as gs


class EnglishGoals(TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()

    def test_sidebar_follows_portrait_when_case_review_scrolled_up(self):
        self.img[202:245,307:349]=100
        for y in (219,204,195,194):
            with self.subTest(y=y), patch.object(gs,'portrait_hint',return_value=('1502','101502000')) as hint:
                self.reader.words.return_value=[('Training Target',249,y),('Gratia',221,y+16)]
                self.assertEqual(gs._english_sidebar(self.reader,self.img),((249,y),'1502'))
                self.assertTrue(hint.call_args.kwargs['runtime'])
                top=max(180,y-17)
                np.testing.assert_array_equal(hint.call_args.args[0],self.img[top:top+43,307:349])

    def test_sidebar_needs_the_complete_target_and_a_verified_portrait(self):
        label=('Training Target',248,218)
        name=('Gratia',220,235)
        self.reader.words.return_value=[label,name]
        self.assertIsNone(gs._english_sidebar(self.reader,self.img))
        with patch.object(gs,'portrait_hint',return_value=('1502','101502000')):
            for words in ([label], [label,name,name], [label,('Gratia',220,250)],
                          [('Change Training Target',248,218),name],
                          [label,('Choose',220,235)], [label,('Other',220,235)],
                          [('Training Target',300,218),name]):
                self.reader.words.return_value=words
                self.assertIsNone(gs._english_sidebar(self.reader,self.img),words)
        with patch.object(gs,'portrait_hint',return_value=('1501','101501000')):
            self.reader.words.return_value=[label,name]
            self.assertIsNone(gs._english_sidebar(self.reader,self.img))

    def test_material_heading_and_filter_are_required(self):
        head=('Materials still needed for training.',493,212)
        with (patch.object(gs,'_sidebar',return_value=((248,218),'1502')),
              patch.object(dv,'has',return_value=True)):
            self.reader.words.return_value=[head]
            self.assertIsNone(gs._header(self.reader,self.img))
            for side,want in ((1063,False),(1086,True)):
                self.img.fill(0)
                self.img[206:216,side:side+10]=205
                self.assertEqual(gs._header(self.reader,self.img),('1502',want))
            for words in ([head,head],[('Training materials',493,212)],
                          [(head[0],493,237)],[('Materials still needed for training. Buy',493,212)]):
                self.reader.words.return_value=words
                self.assertIsNone(gs._header(self.reader,self.img),words)

    def test_faded_card_requires_a_second_complete_heading_and_the_same_role(self):
        partial=('Training Targer',248,204)
        full=('Training Target',249,205)
        role=('Gratia',220,220)
        with patch.object(gs,'portrait_hint',return_value=('1502','101502000')):
            for other,want in [([full,role],True),([partial,role],False),([full],False),
                               ([full,('Other',220,220)],False),
                               ([('Training Target',248,214),role],False)]:
                self.reader.words.side_effect=[[partial,role],other]
                self.assertEqual(bool(gs._english_sidebar(self.reader,self.img)),want,other)

    def test_titles_require_the_correct_character_cost_and_tier(self):
        names=[('Glaciei',533,395),('Experimentum',448,396)]
        for rows,cost,want in ((names,'30',True), (names,'60',False), (names,'-30',False),
                               ([('Experimentum Ignis',478,396)],'30',False),
                               ([names[0],('Experimentum',448,376)],'30',False),
                               ([names[0]],'30',False),
                               (names+[('Buy',610,395)],'30',False)):
            self.reader.words.side_effect=[rows,[(cost,925,396)]]
            with (patch.object(gs,'_tier',side_effect=[2,None,None,None]),
                  patch.object(gs,'_gap',return_value=29)):
                row=gs._row(self.reader,self.img,'1502',396,english=True)
                target=gs.GoalRow('凝结实验',(('11740002',29),))
                self.assertEqual(row,target if want else None,(rows,cost))

    def test_skip_non_dungeon_but_stop_on_unknown_rows(self):
        for text,want in (('Gathering zones',False),('Defeating Street Punksters',False),
                          ('Defeating Street Punksters Buy',None),('Gathering zones buy',None),
                          ('Unknown',None)):
            self.reader.words.return_value=[(text,456,492)]
            self.assertIs(gs._row(self.reader,self.img,'1502',492,english=True),want,text)

    def test_weekly_quota_is_separate_from_the_fee_and_deficit(self):
        title=[('Farewells and Cinders',477,469)]
        def read(quota,fee='60'):
            self.reader.words.side_effect=[title,[(fee,925,469)],quota]
            with (patch.object(gs,'_tier',side_effect=[3,None,None,None]),
                  patch.object(gs,'_gap',return_value=29)):
                return gs._row(self.reader,self.img,'1502',468,english=True)
        header=('Weekly Reward Chances Left:',465,435)
        for remaining in range(4):
            result=read([(f'{remaining}/3',594,436),header])
            self.assertEqual(result,gs.GoalRow('告别与焚毁',(('11300001',29),),remaining))
        for quota in ('2/2','4/3','29','0','12/3','2 / 3 Buy',''):
            self.assertIsNone(read([header,(quota,594,435)]))
        self.assertIsNone(read([header,('2/3',594,465)]))
        self.assertIsNone(read([header,('2/3',594,435)],'30'))
        ordinary=gs.GoalRow('凝结实验',(('11740002',17),))
        scan=gs.GoalScan('1502',False,(ordinary,read([header,('2/3',594,435)])))
        batch=gs.game_batch(scan,133)
        self.assertEqual(batch.needs[0].name,'告别与焚毁')
        self.assertEqual(batch.weekly_first,batch.needs[0].name)

    def test_small_number_fallback_cannot_lose_the_leading_digit(self):
        # Model both white glyphs at the bottom of the same material card.
        x,y=841,300
        for u in (10,17):self.img[y+10:y+21,x+u:x+u+6]=239
        self.reader.words.return_value=[]
        for readings,expected in ((['17','17'],17),(['7'],None),(['17','11'],None),
                                  (['00'],None),(['-1'],None)):
            self.reader.read_digits.side_effect=readings
            self.assertEqual(gs._gap(self.reader,self.img,x,y),expected)
        self.reader.words.side_effect=[[('18',857,315)],[],[]]
        self.reader.read_digits.side_effect=['17','17']
        self.assertIsNone(gs._gap(self.reader,self.img,x,y))
        self.img[y+14:y+17,x+7:x+9]=240
        self.assertIsNone(gs._corner_digits(self.reader,self.img,x,y))

    def test_printed_award_excludes_inventory_cost_or_duplicate_amount(self):
        title=('Everburning Chainsword',529,340)
        amount=('×2',624,341)
        def award(*rows):
            self.reader.words.return_value=rows
            return dv.reward_amounts(self.reader,self.img,('11300001','11300002'))
        self.assertEqual(award(title,amount),{'11300001':2})
        self.assertEqual(award(('Embryo in a Bottle ×3',529,340)),{'11300002':3})
        self.assertEqual(award(title,amount,('Owned',370,338)),{})
        self.assertEqual(award(title,amount,('ned',391,341),('Ow',370,338)),{})
        self.assertEqual(award(title,amount,('Cost',391,342)),{})
        self.assertEqual(award(title,amount,('不灭的淬火链剑×2',554,410)),{})
        self.assertEqual(award(('Undying Tempered Chainsword×2',551,340)),{})

    def test_ounce_receipt_does_not_use_price_or_balance(self):
        amount=('Ounce ×10000',539,340)
        for marker in ('Price', 'Balance', 'Purchase', '消耗', '余额', '拥有', ''):
            self.reader.words.return_value=[amount]+([(marker,420,343)] if marker else [])
            self.assertEqual(dv.reward_amounts(self.reader,self.img,('1',)),{} if marker else {'1':10000})
