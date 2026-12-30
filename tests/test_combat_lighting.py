"""Offline synthetic checks for strict lit E/Q recognition under bad lighting.

Every frame is generated locally with the real silhouette templates; no game,
capture, desktop or network resource is used.
"""
import unittest

import cv2
import numpy as np

from role_policy import default_roles
from rotation_trial import _icons, lit_skill

POSITIONS={'E':(1202,589,'2'),'Q':(1130,651,'3')}
RED_BG=(15,25,70)
RED_FG=(120,140,250)
FLOOR_BG=(120,145,165)


def scene(colour):
    frame=np.zeros((720,1280,3),np.uint8)
    frame[:]=colour
    return frame


def render(frame,rid,key,bg,fg,*,shift=(0,0),scale=1.):
    x,y,suffix=POSITIONS[key]
    template=_icons()[rid+suffix]
    size=int(round(38*scale))
    glyph=(template if size==38 else
           cv2.resize(template,(size,size),interpolation=cv2.INTER_LINEAR))
    alpha=np.clip((glyph.astype(np.float32)-45.)/125.,0.,1.)[...,None]
    top=y-size//2+shift[1]
    left=x-size//2+shift[0]
    region=frame[top:top+size,left:left+size].astype(np.float32)
    blended=region*(1-alpha)+np.array(fg,np.float32)*alpha
    frame[top:top+size,left:left+size]=np.clip(blended,0,255).astype(np.uint8)


class DegradedLightingTests(unittest.TestCase):
    def test_red_cast_keeps_all_catalogue_icons_readable(self):
        roles=sorted(default_roles())
        for rid in roles:
            for key in 'EQ':
                with self.subTest(role=rid,key=key):
                    frame=scene(RED_BG)
                    render(frame,rid,key,RED_BG,RED_FG)
                    self.assertTrue(lit_skill(frame,rid,key))
        for rid,key in (('1509','Q'),('1501','E')):
            with self.subTest(role=rid,key=key,ring=True):
                frame=scene(RED_BG)
                render(frame,rid,key,RED_BG,RED_FG)
                self.assertTrue(lit_skill(frame,rid,key,use_ring=True))

    def test_bright_floor_and_small_glare_keep_icon_readable(self):
        for key in 'EQ':
            with self.subTest(key=key):
                frame=scene(FLOOR_BG)
                render(frame,'1509',key,FLOOR_BG,RED_FG)
                x,y,_=POSITIONS[key]
                frame[y-22:y-16,x-22:x-14]=(215,225,235)
                self.assertTrue(lit_skill(frame,'1509',key))
                self.assertTrue(lit_skill(frame,'1509',key,use_ring=True))

    def test_template_shift_and_scale_drift_are_tolerated(self):
        for key in 'EQ':
            with self.subTest(key=key,case='shift'):
                frame=scene(RED_BG)
                render(frame,'1509',key,RED_BG,RED_FG,shift=(1,-1))
                self.assertTrue(lit_skill(frame,'1509',key))
            with self.subTest(key=key,case='scale'):
                frame=scene(RED_BG)
                render(frame,'1509',key,RED_BG,RED_FG,scale=1.06)
                self.assertTrue(lit_skill(frame,'1509',key))

    def test_normal_clear_and_dark_icon_readings_are_unchanged(self):
        for rid,key in (('1509','Q'),('1501','E')):
            with self.subTest(role=rid,key=key):
                x,y,suffix=POSITIONS[key]
                template=_icons()[rid+suffix]
                frame=scene((0,0,0))
                frame[y-19:y+19,x-19:x+19]=template[...,None]
                self.assertTrue(lit_skill(frame,rid,key))
                frame[y-19:y+19,x-19:x+19]=(template//2)[...,None]
                self.assertFalse(lit_skill(frame,rid,key))
                self.assertFalse(lit_skill(frame,rid,key,use_ring=True))


class NegativeLightingTests(unittest.TestCase):
    def test_f_key_and_f_glyph_are_rejected(self):
        frame=scene(RED_BG)
        render(frame,'1509','E',RED_BG,RED_FG)
        self.assertFalse(lit_skill(frame,'1509','F'))
        self.assertFalse(lit_skill(frame,'1509','F',use_ring=True))
        glyph=np.zeros((38,38),np.uint8)
        cv2.putText(glyph,'F',(10,30),cv2.FONT_HERSHEY_SIMPLEX,1.05,255,3,cv2.LINE_AA)
        alpha=np.clip((glyph.astype(np.float32)-45.)/125.,0.,1.)[...,None]
        for key in 'EQ':
            with self.subTest(key=key):
                x,y,_=POSITIONS[key]
                frame=scene(RED_BG)
                region=frame[y-19:y+19,x-19:x+19].astype(np.float32)
                frame[y-19:y+19,x-19:x+19]=np.clip(
                    region*(1-alpha)+np.array(RED_FG,np.float32)*alpha,
                    0,255).astype(np.uint8)
                self.assertFalse(lit_skill(frame,'1509',key))
                self.assertFalse(lit_skill(frame,'1509',key,use_ring=True))

    def test_single_light_band_is_not_a_skill(self):
        for key in 'EQ':
            x,y,_=POSITIONS[key]
            for shape in ('horizontal','vertical','diagonal'):
                with self.subTest(key=key,shape=shape):
                    frame=scene(RED_BG)
                    if shape=='horizontal':
                        frame[y-5:y+5,x-22:x+22]=(235,240,245)
                    elif shape=='vertical':
                        frame[y-22:y+22,x-5:x+5]=(235,240,245)
                    else:
                        cv2.line(frame,(x-20,y+16),(x+20,y-16),
                                 (235,240,245),5,cv2.LINE_AA)
                    self.assertFalse(lit_skill(frame,'1509',key))
                    self.assertFalse(lit_skill(frame,'1509',key,use_ring=True))

    def test_overexposure_and_grey_cooldown_are_rejected(self):
        for bg,fg in (((250,250,250),(255,255,255)),
                      ((245,245,245),(255,255,255))):
            frame=scene(bg)
            render(frame,'1509','Q',bg,fg)
            self.assertFalse(lit_skill(frame,'1509','Q'))
            self.assertFalse(lit_skill(frame,'1509','Q',use_ring=True))
        frame=np.full((720,1280,3),255,np.uint8)
        for key in 'EQ':
            self.assertFalse(lit_skill(frame,'1509',key))
            self.assertFalse(lit_skill(frame,'1509',key,use_ring=True))
        for bg,fg in (((12,16,26),(90,100,110)),
                      ((70,55,135),(110,115,120))):
            for key in 'EQ':
                with self.subTest(bg=bg,key=key):
                    frame=scene(bg)
                    render(frame,'1509',key,bg,fg)
                    self.assertFalse(lit_skill(frame,'1509',key))
                    self.assertFalse(lit_skill(frame,'1509',key,use_ring=True))

    def test_unknown_and_competing_roles_are_rejected(self):
        icons=_icons()
        for key in 'EQ':
            with self.subTest(key=key):
                frame=scene(RED_BG)
                render(frame,'1509',key,RED_BG,RED_FG)
                self.assertTrue(lit_skill(frame,'1509',key))
                for bad in (None,'','9999','15090'):
                    self.assertFalse(lit_skill(frame,bad,key,use_ring=True),bad)
                template=icons['1509'+POSITIONS[key][2]]
                other=next((rid for rid in default_roles()
                            if rid!='1509'
                            and icons[rid+POSITIONS[key][2]] is not template),None)
                self.assertIsNotNone(other)
                self.assertFalse(lit_skill(frame,other,key,use_ring=True))


if __name__=='__main__':
    unittest.main()
