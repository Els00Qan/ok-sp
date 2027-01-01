"""QA81 #73: large funding deficits on an unfiltered Training Target page.

The in-game Funds Gathering row can show a six/seven-digit ounce deficit
(1774120) in a compressed, right-aligned font. Only that row may read more
than five digits; every other target stays capped at five digits in both OCR
and game_batch. Fees, quotas, materials and budget limits remain unchanged.
"""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
import training_goal_scan as gs
from training_batch import TrainingProgress


FUNDS=gs.GoalRow('资金筹集',(('1',1774120),))
X,Y=841,300


def glyph_image(count,*,right=23,width=4,gap=2,neighbour=False):
    """Draw `count` white digits ending near x+right on a 1280x720 card."""
    img=np.zeros((720,1280,3),np.uint8)
    start=X+right-(count*width+(count-1)*gap)
    for i in range(count):
        left=start+i*(width+gap)
        img[Y+10:Y+21,left:left+width]=239
    if neighbour:
        # The card to the left contributes its own quality stripe; older
        # builds only looked at x-24 and could not overlap that number.
        img[Y+20:Y+29,X-63-16:X-63+16]=(0,200,255)
    return img


class FundsDigits(TestCase):
    def test_real_compressed_seven_digits_at_observed_coordinates(self):
        # Real aligned 1920x1080 capture: all three OCR scales return this
        # single right-aligned, horizontally compressed box.
        words=[('1774120',845,Y+15)]
        reader=Mock()
        reader.words.side_effect=[words,words]
        self.assertEqual(gs._gap(reader,None,X,Y),1774120)
        reader=Mock()
        reader.words.side_effect=[words,words]
        self.assertEqual(
            gs._gap(reader,None,X,Y,max_digits=gs._gap_digits('资金筹集')),
            1774120)
        # Without the Funds Gathering allowance the same box is rejected.
        reader=Mock()
        reader.words.side_effect=[words]
        self.assertIsNone(gs._gap(reader,None,X,Y,max_digits=5))

    def test_seven_digit_deficit_from_whole_split_or_grouped_ocr(self):
        variants=(
            [('1774120',845,Y+15)],                       # compressed real box
            [('1774120',834,Y+15)],                       # uncompressed width
            [('1774120',837,Y+17)],                       # small jitter
            [('1,774,120',845,Y+15)],
            [('1，774，120',845,Y+15)],
            [('1774',821,Y+15),('120',852,Y+15)],         # detector split
        )
        for words in variants:
            with self.subTest(words=words):
                reader=Mock()
                reader.words.side_effect=[words,words]
                self.assertEqual(gs._gap(reader,None,X,Y),1774120)

    def test_malformed_or_oversized_deficits_still_fail_closed(self):
        bad=(
            [('17741200',830,Y+15)],       # eight digits
            [('01774120',830,Y+15)],       # leading zero
            [('1774120',780,Y+15)],        # far outside the card
            [('1774120',865,Y+15)],        # too far right
            [('-1774120',834,Y+15)],
            [('1774120',834,Y+30)],        # wrong baseline
            [('177',819,Y+15),('4',820,Y+15),('120',852,Y+15)],  # overlapping boxes
            [('1774',821,Y+15),('120',900,Y+15)],  # disconnected split
            [('17',857,Y+15),('13',860,Y+15)],      # short pair is not joined
            [('1774120',845,Y+15),('30',927,Y+15)], # fee must not be joined
        )
        for words in bad:
            with self.subTest(words=words):
                reader=Mock()
                reader.words.side_effect=[words,words]
                self.assertIsNone(gs._gap(reader,None,X,Y))

    def test_disagreeing_reads_are_not_repaired_by_taking_a_longer_value(self):
        reader=Mock()
        reader.words.side_effect=[[('1774120',845,Y+15)],
                                  [('177412',848,Y+15)]]
        self.assertIsNone(gs._gap(reader,None,X,Y))

    def test_corner_fallback_reads_seven_full_glyphs_but_not_a_clipped_tail(self):
        img=glyph_image(7)
        reader=Mock()
        reader.read_digits.side_effect=['1774120','1774120']
        self.assertEqual(gs._number_left(img,X,Y),X-48)
        self.assertEqual(gs._corner_digits(reader,img,X,Y),1774120)
        # The same glyphs are rejected under the ordinary five-digit ceiling.
        self.assertIsNone(gs._corner_digits(Mock(),img,X,Y,max_digits=5))

        # A long number that fits only with the empty left slots available is
        # accepted when the neighbour is empty ...
        long_img=glyph_image(7,width=6,gap=4)
        reader=Mock()
        reader.read_digits.side_effect=['1774120','1774120']
        self.assertEqual(gs._number_left(long_img,X,Y),X-48)
        self.assertEqual(gs._corner_digits(reader,long_img,X,Y),1774120)

        # ... but not when the neighbouring slot clips its leading glyphs.
        long_img[Y+20:Y+29,X-63-16:X-63+16]=(0,200,255)
        reader=Mock()
        reader.read_digits.side_effect=['1774120','1774120']
        self.assertEqual(gs._number_left(long_img,X,Y),X-34)
        self.assertIsNone(gs._corner_digits(reader,long_img,X,Y))

    def test_eight_glyphs_are_not_accepted_by_the_small_number_fallback(self):
        img=glyph_image(8,right=23,width=4,gap=2)
        reader=Mock()
        reader.read_digits.side_effect=['17741200','17741200']
        self.assertIsNone(gs._corner_digits(reader,img,X,Y))

    def test_wider_crop_never_reaches_into_an_occupied_left_slot(self):
        img=glyph_image(7)
        reader=Mock()
        reader.words.side_effect=[[('1774120',845,Y+15)],[('1774120',845,Y+15)]]
        self.assertEqual(gs._gap(reader,img,X,Y),1774120)
        self.assertEqual(reader.words.call_args_list[0].args[1],X-48)

        img[Y+20:Y+29,X-63-16:X-63+16]=(0,200,255)
        reader=Mock()
        reader.words.side_effect=[[('1774120',845,Y+15)],[('1774120',845,Y+15)]]
        self.assertEqual(gs._gap(reader,img,X,Y),1774120)
        self.assertEqual(reader.words.call_args_list[0].args[1],X-34)


class FundsPage(TestCase):
    def test_real_funds_row_and_page_at_observed_coordinates(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[Y+20:Y+29,X-16:X+16]=(255,200,0)   # BGR blue stripe -> tier 1
        self.assertEqual(gs._tier(img,X,Y),1)
        replies=[
            [('资金筹集',439,299)],
            [('30',927,300)],
            [('1774120',845,315)],
            [('1774120',845,315)],
        ]
        reader=Mock()
        reader.words.side_effect=list(replies)
        self.assertEqual(gs._row(reader,img,'1502',Y),FUNDS)

        reader=Mock()
        reader.words.side_effect=list(replies)
        with (patch.object(gs,'_header',return_value=('1502',False)),
              patch.object(gs,'_bands',return_value=((257,343),)),
              patch.object(dv,'has',return_value=False)):
            page=gs.read_page(reader,img)
        self.assertEqual(page,gs.GoalPage('1502',False,(FUNDS,),((257,343),)))

    def test_other_rows_allow_at_most_five_digits(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[Y+20:Y+29,X-16:X+16]=(255,200,0)
        for text,u in (('177412',848),('1774120',845)):
            with self.subTest(text=text):
                reader=Mock()
                reader.words.side_effect=[
                    [('凝结实验',500,Y)],[('30',925,Y)],[(text,u,Y+15)],
                ]
                self.assertIsNone(gs._row(reader,img,'1502',Y))
        # Five digits still parse with the original short-number geometry.
        five=[('17741',844,Y+15)]
        reader=Mock()
        reader.words.side_effect=[
            [('凝结实验',500,Y)],[('30',925,Y)],five,five,
        ]
        self.assertEqual(gs._row(reader,img,'1502',Y),
                         gs.GoalRow('凝结实验',(('11730002',17741),)))

    def test_unfiltered_page_keeps_all_rows_around_the_funds_card(self):
        other=gs.GoalRow('实战锻炼',(('11201001',21),('11201002',25),
                                    ('11201003',66),('11201004',88)))
        with (patch.object(gs,'_header',return_value=('1502',False)),
              patch.object(gs,'_bands',return_value=((257,343),(353,439),(438,524))),
              patch.object(gs,'_row',side_effect=[other,FUNDS,other]),
              patch.object(dv,'has',return_value=False)):
            page=gs.read_page(Mock(),np.zeros((720,1280,3),np.uint8))
        self.assertFalse(page.filtered)
        self.assertEqual(page.rows,(other,FUNDS,other))
        self.assertEqual(len(page.signature),3)

    def test_fee_and_weekly_quota_are_still_enforced(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[Y+20:Y+29,X-16:X+16]=(255,200,0)
        # Wrong stamina cost for 日常筹备 is rejected before the gap is read.
        reader=Mock()
        reader.words.side_effect=[[('资金筹集',500,Y)],[('60',925,Y)]]
        self.assertIsNone(gs._row(reader,img,'1502',Y))
        # A weekly row still requires 60 stamina and a 0..3/3 quota.
        weekly_img=np.zeros((720,1280,3),np.uint8)
        weekly_img[Y+20:Y+29,X-16:X+16]=(0,200,255)  # tier 3 for weekly
        reader=Mock()
        reader.words.side_effect=[
            [('告别与焚毁',500,Y)],[('60',925,Y)],
            [('本周剩余收取奖励次数：3/3',483,Y-32)],
            [('17741',844,Y+15)],[('17741',844,Y+15)],
        ]
        self.assertEqual(gs._row(reader,weekly_img,'1502',Y),
                         gs.GoalRow('告别与焚毁',(('11300001',17741),),3))
        # Even a valid weekly row cannot read a six/seven-digit deficit.
        reader=Mock()
        reader.words.side_effect=[
            [('告别与焚毁',500,Y)],[('60',925,Y)],
            [('本周剩余收取奖励次数：3/3',483,Y-32)],
            [('1774120',845,Y+15)],
        ]
        self.assertIsNone(gs._row(reader,weekly_img,'1502',Y))
        reader=Mock()
        reader.words.side_effect=[
            [('告别与焚毁',500,Y)],[('60',925,Y)],
            [('本周剩余收取奖励次数：4/3',483,Y-32)],
        ]
        self.assertIsNone(gs._row(reader,weekly_img,'1502',Y))
        reader=Mock()
        reader.words.side_effect=[[('告别与焚毁',500,Y)],[('30',925,Y)]]
        self.assertIsNone(gs._row(reader,weekly_img,'1502',Y))


class FundsBudget(TestCase):
    def test_seven_digit_gap_is_valid_but_budget_and_resources_stay_bounded(self):
        self.assertEqual(gs.MAX_GAP,9999999)
        self.assertEqual(gs._gap_digits('资金筹集'),7)
        self.assertEqual(gs._gap_digits('凝结实验'),5)
        self.assertEqual(gs._number_text('1774120',7),'1774120')
        self.assertEqual(gs._number_text('1774120',5),'')
        batch=gs.game_batch(gs.GoalScan('1502',False,(FUNDS,)),210)
        self.assertEqual(batch.limit,210)
        need=batch.needs[0]
        self.assertEqual((need.name,need.item,need.gap,need.unit,need.drop),
                         ('资金筹集','1',1774120,30,1))
        self.assertEqual(batch.fallback,None)
        progress=TrainingProgress(batch)
        self.assertEqual(progress.allowance('资金筹集',210),210)
        self.assertEqual(progress.allowance('资金筹集',60),60)
        self.assertEqual(gs.game_batch(gs.GoalScan('1502',False,(FUNDS,)),0).limit,0)

        weekly=gs.GoalRow('告别与焚毁',(('11300001',17741),),3)
        week_batch=gs.game_batch(gs.GoalScan('1502',False,(weekly,)),210)
        self.assertEqual(week_batch.needs[0].unit,60)
        self.assertEqual(week_batch.needs[0].gap,17741)
        self.assertEqual(week_batch.needs[0].remaining,3)
        self.assertEqual(TrainingProgress(week_batch).allowance('告别与焚毁',210),180)

    def test_boundaries_and_unrelated_material_or_weekly_flags_are_rejected(self):
        for gap,valid in ((1,True),(99999,True),(100000,True),(9999999,True),
                          (0,False),(-1,False),(10000000,False),(True,False)):
            with self.subTest(gap=gap):
                scan=gs.GoalScan('1502',False,(gs.GoalRow('资金筹集',(('1',gap),)),))
                if valid:self.assertEqual(gs.game_batch(scan,210).needs[0].gap,gap)
                else:
                    with self.assertRaises(ValueError):gs.game_batch(scan,210)
        # All other targets stop at five digits in game_batch as well.
        for gap,valid in ((1,True),(99999,True),(100000,False),(1774120,False)):
            with self.subTest(other_gap=gap):
                scan=gs.GoalScan('1502',False,
                                 (gs.GoalRow('凝结实验',(('11740002',gap),)),))
                if valid:self.assertEqual(gs.game_batch(scan,210).needs[0].gap,gap)
                else:
                    with self.assertRaises(ValueError):gs.game_batch(scan,210)
        bad_rows=(
            gs.GoalRow('资金筹集',(('11201001',1774120),)),  # unrelated material
            gs.GoalRow('资金筹集',(('1',1774120),),0),        # quota on ordinary row
            gs.GoalRow('告别与焚毁',(('11300001',17741),),4),
            gs.GoalRow('告别与焚毁',(('11300001',17741),),True),
            gs.GoalRow('告别与焚毁',(('11300001',1774120),),3), # 7 digits not weekly
            gs.GoalRow('告别与焚毁',(('1',17741),),3),        # wrong material family
            gs.GoalRow('凝结实验',(('11740002',1774120),)),    # long gap not funds
        )
        for row in bad_rows:
            with self.subTest(row=row),self.assertRaises(ValueError):
                gs.game_batch(gs.GoalScan('1502',False,(row,)),210)

    def test_refresh_accepts_a_shrinking_large_gap_but_not_a_growing_one(self):
        scan=gs.GoalScan('1502',False,(FUNDS,))
        progress=TrainingProgress(gs.game_batch(scan,210))
        progress.game_scan=scan
        progress.quota_checked=True
        smaller=gs.GoalScan('1502',False,(gs.GoalRow('资金筹集',(('1',1774100),)),))
        gs.check_refresh(progress,smaller)
        larger=gs.GoalScan('1502',False,(gs.GoalRow('资金筹集',(('1',1774130),)),))
        with self.assertRaises(gs.GoalScanError):gs.check_refresh(progress,larger)
        wrong=gs.GoalScan('1502',True,(FUNDS,))
        with self.assertRaises(gs.GoalScanError):gs.check_refresh(progress,wrong)

    def test_description_shows_the_exact_large_deficit(self):
        text=gs.describe(gs.GoalScan('1502',False,(FUNDS,)))
        self.assertIn('资金筹集 · 每次 30 点 · 盎司 × 1774120',text)
        self.assertIn('库拉蒂 · 全部等级',text)
