"""Replay localized Warrant and Phase Plan controls without game input."""
import unittest
from unittest.mock import Mock, patch

import daily
import daily_vision as dv
from tests.test_english_agenda import hud


def records():
    img=hud('home','en_warrant','en_records','task_tab','en_week_cap','en_collect_all')
    img[14:22,611:619]=(6,36,231)
    return img


def reader(buttons=None,counts=('2800/12000','2800/12000')):
    ocr=Mock()
    def words(img,l,t,r,b,*_):
        if l==818:
            return [('Collect All',938,659),('View Vision of Truth',1150,659)] if buttons is None else buttons
        if l==926:return [('Wekly EXP Limit.2800/12000',1020,177)]
        if 1010<l<1050:return [(counts[int(t==161)],1062,177)]
        return []
    ocr.words.side_effect=words
    return ocr


class EnglishWarrant(unittest.TestCase):
    def test_name_active_tab_and_home_must_agree(self):
        for label,tab,stage in [('en_records','task_tab','pass_tasks'),('en_journal','track_tab','pass_track')]:
            controls=('home','en_warrant',label,tab)
            img=hud(*controls)
            self.assertEqual(dv.scene(img),stage)
            self.assertNotEqual(dv.scene(img//2),stage)
            for missing in controls:
                self.assertNotEqual(dv.scene(hud(*(k for k in controls if k!=missing))),stage)
        self.assertNotIn(dv.scene(hud('home','en_warrant','en_journal','task_tab')),daily.PASS)

    def test_only_recognized_control_is_left_of_premium_preview(self):
        img=records()
        self.assertEqual(dv.pass_reward(img,'pass_tasks',reader()),(938,659))
        self.assertIsNone(dv.pass_reward(img,'pass_track',reader()))
        for extra in [[('Purchase Levels',1150,659)],[('View Vision of Truth',945,654)],
                      [('View Vision of Truth',1150,659),('Buy',1080,659)],
                      [('Claim All',938,659)],[('View Vision of Truth',1150,644)]]:
            with self.subTest(extra=extra):
                rows=[('Collect All',938,659)]+extra
                self.assertIsNone(dv.pass_reward(img,'pass_tasks',reader(rows)))
        img[645:676,888:982]=0
        self.assertIsNone(dv.pass_reward(img,'pass_tasks',reader()))
        img[8:29,605:626]=0
        self.assertEqual(dv.pass_reward(img,'pass_tasks',reader()),())

    def test_caption_fragment_is_not_a_limit_or_permission(self):
        img=records()
        for pair in [('12000/12000','12000/12000'),('12000/12000','2800/12000'),
                     ('12000/1200','12000/1200'),('0/0','0/0'),('',''),('1/10','1/100')]:
            expectation=dv.PASS_CAPPED if pair[0]==pair[1]=='12000/12000' else None
            self.assertEqual(dv.pass_reward(img,'pass_tasks',reader(counts=pair)),expectation,pair)
        img[167:186,932:1031]=0
        self.assertIsNone(dv.pass_reward(img,'pass_tasks',reader()))

    def test_animated_skyline_requires_exact_caption_and_three_identical_counters(self):
        img=records()
        img[166:187,932:1031]=0
        for caption,counter,x,want in (
                ('Weekly EXP Limit:', '2800/12000', 978, (938,659)),
                ('Weekly EXP Limit', '2800/12000', 984, (938,659)),
                ('Weekly EXP Limi', '2800/12000', 984, None),
                ('Weekly EXP Limit', '2800/12000', 951, None),
                ('Weekly EXP Limit', '12800/12000', 984, None),
                ('Weekly EXP Limit', '12000/12000', 984, None),
                ('Weekly EXP Limit', '', 984, None)):
            with self.subTest(caption=caption,counter=counter,x=x):
                ocr=reader()
                normal=ocr.words.side_effect
                def words(frame,l,*args):
                    if l==916:return [(caption,x,177)]
                    if l==926:return [('WeklyEXPLimita'+counter,1018,177)]
                    return normal(frame,l,*args)
                ocr.words.side_effect=words
                self.assertEqual(dv.pass_reward(img,'pass_tasks',ocr),want)

    def test_dispatch_rechecks_red_dot_and_caption_again(self):
        route=Mock(reader=reader(), stamp=0.)
        route.pass_page.return_value=(937,659)
        daily.Route.claim_pass_tab(route,'pass_tasks')
        check=route.click.call_args.kwargs['page_check']
        img=records()
        self.assertEqual(check(img),(937,659))
        self.assertIsNone(check(hud('home','en_warrant','en_journal','track_tab')))
        img[8:29,605:626]=0
        self.assertIsNone(check(img))

    def test_only_stale_pass_frame_is_recaptured_before_the_click(self):
        for stamp,n in ((0.,0),(9.4,1),(9.5,0),(9.9,0)):
            with self.subTest(stamp=stamp), patch.object(daily,'clock',return_value=10.):
                route=Mock(reader=reader(),stamp=stamp)
                route.pass_page.return_value=(937,659)
                daily.Route.claim_pass_tab(route,'pass_tasks')
                self.assertEqual(route.frame.call_count,n)
                route.click.assert_called_once()
                self.assertIsNone(route.click.call_args.kwargs['page_check'](hud('home')))

    def test_phase_plan_and_city_events_are_not_reward_tasks(self):
        img=hud('home','en_plan','en_completed')
        self.assertEqual(dv.scene(img),'plan')
        self.assertEqual(dv.stage_reward(img),())
        for keys in [('en_plan',),('home','en_plan'),('home','en_completed')]:
            self.assertIsNone(dv.stage_reward(hud(*keys)))
        self.assertEqual(dv.scene(hud('home','en_city_events')),'events')
        self.assertNotEqual(dv.scene(hud('en_city_events')),'events')
