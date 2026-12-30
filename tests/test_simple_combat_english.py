"""English combat settings. Rebuild only the visible controls at captured offsets."""
import unittest

import cv2
import numpy as np

from simple_combat import NAMES, VERIFIED, Setup, Step, T


def settings(y=313, *, mode='simple', off=None, opened=None, marked=(), above=False):
    g=np.zeros((720,1280),np.uint8)

    def paste(key,x,y):
        t=T[key]
        h,w=t.shape
        left,top=x-w//2,y-h//2
        g[top:top+h,left:left+w]=t

    for key,x,r in [('config',50,43),('close',1230,42),('tab_on',795,43),('en_combat',100,53)]:
        paste(key,x,r)
    for i,x in enumerate((109,93,97,104,99,132)):
        r=y+65*i
        if r>643:break
        paste('en_label'+str(i),x,r)
        paste('en_'+(mode if not i else 'off' if off==i else 'on'),1087,r)
        paste('open' if i==opened else 'shut',1221,r)
    if opened is not None:
        top=y+65*opened+(-107 if above else 58)
        g[top-24:top+74,933:1242]=0
        for j,name in enumerate(('classic','simple') if not opened else ('on','off')):
            paste('en_'+name,1087,top+49*j)
            if name in marked:paste('selected',1220,top+49*j)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class EnglishCombatSettings(unittest.TestCase):
    def test_real_scroll_offsets_allow_one_lost_notch_before_full_verification(self):
        for lost in (False,True):
            s=Setup()
            positions=([364] if lost else [])+[364,351,338,326,313]
            for i,y in enumerate(positions):
                img=settings(y)
                self.assertIsNone(s.observe(img,i*2))
                step=s.observe(img,i*2+.1)
                self.assertEqual(step.action,'menu' if i==len(positions)-1 else 'scroll_down')
                s.record(step,i*2+.1)
            self.assertTrue(s.verified)
            self.assertEqual(step.label,VERIFIED)

    def test_english_requires_the_correct_tab_title_and_all_six_rows(self):
        s=Setup()
        self.assertEqual(s.propose(settings(274)),Step(VERIFIED,'menu'))
        for x,y,w,h in [(100,53,68,24),(795,43,58,54),(109,313,140,24),
                        (104,508,128,26),(132,638,182,24),(1087,638,36,26)]:
            img=settings()
            img[y-h//2:y+h//2,x-w//2:x+w//2]=0
            step=s.propose(img)
            self.assertNotEqual(getattr(step,'label',None),VERIFIED)
            self.assertNotEqual(getattr(step,'action',None),'click')
        img=settings()
        # A translated page mid-transition must not borrow a Chinese value.
        h,w=T['on'].shape
        img[622:654,1060:1114]=0
        img[638-h//2:638-h//2+h,1087-w//2:1087-w//2+w]=T['on'][:,:,None]
        self.assertIsNone(s.propose(img))

    def test_classic_switch_requires_the_selected_classic_and_both_options(self):
        s=Setup()
        first=s.propose(settings(364,mode='classic'))
        self.assertEqual(first,Step('展开操作模式','click',1087,364))
        s.record(first,0)
        for marks in ((),('simple',),('simple','classic')):
            self.assertIsNone(s.propose(settings(364,mode='classic',opened=0,marked=marks)))
        img=settings(364,mode='classic',opened=0,marked=('classic',))
        self.assertEqual(s.propose(img),Step('选择简化模式','click',1087,471))
        img[455:485,1025:1150]=0
        self.assertIsNone(s.propose(img))

    def test_open_option_cannot_follow_an_unexpected_scroll_between_clicks(self):
        for i,mode,mark in [(0,'classic','classic'),(1,'simple','off'),(5,'simple','off')]:
            s=Setup()
            s.record(s.propose(settings(mode=mode,off=i)),0)
            shifted=settings(300,mode=mode,off=i,opened=i,marked=(mark,),above=i==5)
            self.assertIsNone(s.propose(shifted))

    def test_casual_and_enabled_parry_only_collapse_confirmed_menus(self):
        s=Setup()
        for i,key in [(0,'simple'),(1,'on')]:
            img=settings(364,opened=i,marked=(key,))
            self.assertEqual(s.propose(img),Step('收起'+NAMES[i],'click',1087,364+i*65))
            self.assertIsNone(s.propose(settings(364,opened=i)))

    def test_off_needs_a_checked_option_in_the_same_dropdown_above_or_below(self):
        for i in range(1,6):
            s=Setup()
            first=s.propose(settings(off=i))
            self.assertEqual(first,Step('展开'+NAMES[i],'click',1087,313+i*65))
            s.record(first,0)
            above=i>=4
            for marks in ((),('on',),('on','off')):
                self.assertIsNone(s.propose(settings(off=i,opened=i,marked=marks,above=above)))
            img=settings(off=i,opened=i,marked=('off',),above=above)
            self.assertEqual(s.propose(img),Step('开启'+NAMES[i],'click',1087,313+i*65+(-107 if above else 58)))
