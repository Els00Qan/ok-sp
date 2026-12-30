"""Recognize the in-game assisted parry suggestion on a 1280 × 720 task frame."""
import re

import cv2
import numpy as np

import game_text


def _centered(layout,pos):
    """Sample a centre-anchored point from the game's extended HUD bands."""
    extent=layout.logical[-1]
    size,units=(layout.height,720) if layout.vertical else (layout.width,1280)
    native=pos*extent/units+(size-extent)//2
    return np.interp(native,layout.physical,layout.logical)*units/extent


def panel(img,layout=None):
    """Cheap, read-only screen gate. Geometry alone never authorizes input."""
    if not isinstance(img,np.ndarray) or img.shape!=(720,1280,3):return None
    title_x=346
    title_y,buttons=218,485
    if getattr(layout,'tall_hud',False) is True:
        title_y=layout.centered_y(title_y)
        buttons=layout.centered_y(buttons)
    elif getattr(layout,'vertical',True) is False and len(layout.logical)==6:
        # Invert the wide HUD's transition band for the centre-anchored title.
        title_x=round(_centered(layout,title_x))
    g=img[:,:,1]
    if g[buttons,694]<105 and g[buttons,812]<105:return None
    # Dark panel on both sides of the single line, with a blue title ribbon
    # and a pair of wide buttons. Skip OCR entirely on normal battle frames.
    if (np.count_nonzero(g[305:411:96,370:916:18]>90)>4
            or np.count_nonzero(g[340:364:3,400:881:5]>132)<45):return None
    header=img[title_y-12:title_y+13:2,title_x-36:title_x+37:3]
    if (np.count_nonzero(header[:,:,1]>135)<12
            or np.count_nonzero(header[:,:,0]>header[:,:,1].astype(np.int16)+14)<35):
        return None
    return title_x,title_y,buttons


def cancel_point(reader,img,layout=None):
    """Accept only the full question with Cancel on the left and Confirm on the right."""
    area=panel(img,layout)
    if not area or reader is None:return None
    _,_,cancel_y=area
    x,y,b=346,218,485
    if area!=(x,y,b):
        # Restore only the OCR frame. The click remains in sampled HUD
        # coordinates, which Route.send maps back to the physical viewport.
        xs,ys=np.arange(1280,dtype=np.float32),np.arange(720,dtype=np.float32)
        if layout.vertical:ys=(_centered(layout,ys+.5)-.5).astype(np.float32)
        else:xs=(_centered(layout,xs+.5)-.5).astype(np.float32)
        xx,yy=np.meshgrid(xs,ys)
        img=cv2.remap(img,xx,yy,cv2.INTER_CUBIC)
    # Exclude the decorative glyphs to the right of the title, but check the
    # whole body for competing content, including any additional buttons.
    title=reader.words(img,x-51,y-18,x+53,y+19,.78,1.75)
    if len(title)!=1:return None
    label,u,v=title[0]
    if game_text.token(label)!='模式切换' or abs(u-x)>14 or abs(v-y)>9:return None
    rows=reader.words(img,292,y+24,987,b+28,.62,1.35)
    if len(rows)<3 or game_text.dialog_conflict(rows,None):return None
    question=sorted((r for r in rows if abs(r[2]-351)<=10),key=lambda r:r[1])
    buttons=sorted((r for r in rows if abs(r[2]-b)<=9),key=lambda r:r[1])
    if not question or len(buttons)!=2 or len(rows)!=len(question)+2:return None
    if (any(not 375<=u<=905 for _,u,_ in question)
            or len(question)==1 and abs(question[0][1]-640)>20):return None
    text=''.join(game_text.token(s) for s,_,_ in question)
    if not re.fullmatch(r'是否开启辅助化解\??即使暂不开启,?后续也可在设置中自?行?更改[。.]?',text):return None
    if '自行' not in text:
        # Whole-panel OCR sometimes drops one or both characters. Require
        # the complete sentence from an independent crop in that case.
        line=reader.words(img,345,325,935,380,.78,1.2)
        if len(line)!=1:return None
        label,u,v=line[0]
        if abs(u-640)>20 or abs(v-351)>10 or not re.fullmatch(
                r'是否开启辅助化解\??即使暂不开启,?后续也可在设置中自行更改[。.]?',game_text.token(label)):
            return None
    (left,lx,ly),(right,rx,ry)=buttons
    if ((game_text.token(left),game_text.token(right))!=('取消','确认')
            or abs(lx-525)>11 or abs(rx-754)>11 or abs(ly-ry)>6):return None
    # Use the centre of the verified left button so a one-pixel OCR shift
    # cannot invalidate a second check after the pointer settles.
    return 525,cancel_y
