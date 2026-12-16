"""Screen-only regression checks for in-game combat settings and cues."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from combat import ANCHORS, Guard, defense_prompt, defense_keys
from simple_combat import T, VERIFIED, Setup, Step


def paste(g,t,x,y):
    h,w=t.shape
    g[y-h//2:y-h//2+h,x-w//2:x-w//2+w]=t


def hud(icon='',caption='',stage=1):
    g=np.zeros((720,1280),np.uint8)
    for name,x,y in (('guard',1210,395),('dash',1197,424),('hp',548,667),('e',1200,600)):
        paste(g,ANCHORS[name],x,y)
    if icon:paste(g,ANCHORS['key_'+icon][stage],640,470)
    if caption:paste(g,ANCHORS['text_'+caption][stage],640,489)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class CombatPrompts(unittest.TestCase):
    def test_legend_and_color_alone_do_not_trigger_auto(self):
        img=hud()
        self.assertEqual(defense_keys(img),{'guard':'鼠标右键','dodge':'Shift'})
        guard=Guard()
        with patch.object(guard,'cue',return_value=('guard',(320,120))) as flash:
            self.assertEqual(guard.observe(img,1,prompts_only=True),('战斗中',(),''))
            flash.assert_not_called()

    def test_key_and_label_must_match(self):
        for key,text in [('guard',''),('','guard'),('dodge','guard'),('guard','dodge'),('dodge','')]:
            with self.subTest(icon=key,caption=text):
                self.assertEqual(defense_prompt(hud(key,text)),('',()))
        a=hud('guard','guard')
        a[325:480,1110:]=0
        self.assertIsNone(Guard().observe(a,1,prompts_only=True))

    def test_prompt_fires_immediately_once_then_rearms(self):
        guard=Guard()
        def react(move,now,stage=1):
            return guard.observe(hud(move,move,stage),now,600,prompts_only=True)[2]
        for move in ('guard','dodge'):
            guard.reset()
            self.assertEqual(react(move,0,0),move)
            self.assertEqual(react(move,.06,1),'')
            self.assertEqual(react(move,.22,2),'')
            self.assertEqual(react('',.32),'')
            self.assertEqual(react(move,.39),'')
            self.assertEqual(react('',.61),'')
            self.assertEqual(react(move,.75),move)

    def test_new_prompt_overrides_delayed_flash(self):
        g=Guard()
        g.pending=(1.1,(400,230))
        self.assertEqual(g.observe(hud('guard','guard'),1)[2],'guard')
        self.assertIsNone(g.pending)
        self.assertEqual(g.observe(hud('dodge','dodge'),1.15)[2],'dodge')


def settings(tab,choice,*,top=False,opened=False,selected=''):
    g=np.zeros((720,1280),np.uint8)
    for name,x,y in [('config',50,43),('close',1230,42),('combat',91,51),('tab_on',tab,43)]:
        paste(g,T[name],x,y)
    first=364 if top else 254
    for i in range(5 if top else 6):
        y=first+65*i
        paste(g,T['label'+str(i)],80 if i<3 else 96,y)
        paste(g,T['simple' if i==0 else choice if i==1 else 'on'],1087,y)
        paste(g,T['open' if opened and i==1 else 'shut'],1221,y)
    if opened:
        up=first+65+58
        paste(g,T['on'],1087,up)
        paste(g,T['off'],1087,up+49)
        if selected:paste(g,T['selected'],1220,up if selected=='on' else up+49)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class DefenseSetup(unittest.TestCase):
    def test_off_to_on_and_never_turn_off(self):
        for tab in (726,795):
            s=Setup()
            self.assertEqual(s.propose(settings(tab,'off')),Step('展开辅助化解','click',1087,319))
            self.assertEqual(s.propose(settings(tab,'off',top=True,opened=True,selected='off')),
                             Step('开启辅助化解','click',1087,487))
            self.assertEqual(s.propose(settings(tab,'on',opened=True,selected='on')),
                             Step('收起辅助化解','click',1087,319))
            self.assertEqual(s.propose(settings(tab,'on')).label,VERIFIED)
            for selected in ('','on'):
                self.assertIsNone(s.propose(settings(tab,'off',opened=True,selected=selected)))
