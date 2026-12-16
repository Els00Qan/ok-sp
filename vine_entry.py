"""Window-only navigation to the Red Vine table on the 1280 x 720 HUD."""
from pathlib import Path

import cv2
import numpy as np

from combat import active
from daily_vision import has
from simple_combat import find, page
from vine_vision import BANK, match
from spcoffee.coffee_bot import BotError


with np.load(Path(__file__).with_name('vine_access.npz'),allow_pickle=False) as src:
    UI={name:src[name] for name in src.files}


def locate(g,t,box,threshold=.78):
    x,y,r,b=box
    h,w=t.shape
    roi=g[y:b,x:r]
    if roi.shape[0]<h or roi.shape[1]<w:return None
    score=cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED)
    _,q,_,(u,v)=cv2.minMaxLoc(score)
    if q>=threshold and roi[v:v+h,u:u+w].std()>.65*t.std():
        return x+u+w//2,y+v+h//2


def menu_target(g):
    # A centred 16:10 menu can shift both top decorations together.
    title=find(g,'menu',238,202,dx=16,dy=55)
    gear=find(g,'gear',1039,217,dx=16,dy=55)
    if not title or not gear or abs(gear-title-15)>6:return None
    label=locate(g,UI['city_menu'],(229,351,371,448))
    icon=locate(g,UI['city_icon'],(156,317,298,446))
    if label and icon and 60<label[0]-icon[0]<86 and 5<label[1]-icon[1]<29:
        return label


def affairs_target(g):
    if locate(g,UI['city_title'],(32,9,198,92)):
        return locate(g,UI['affairs'],(529,180,752,346))


def card_target(g):
    if match(g,'menu',.77,(35,14,185,95)):
        return locate(g,BANK['card'],(410,437,662,602))


def travel_target(g):
    # The map side panel slides a few pixels before settling. Require the
    # same destination on the left and on the right, plus the travel button.
    if not locate(g,UI['destination'],(40,115,243,250),.74):return None
    if not match(g,'map',.76,(864,13,1131,107)):return None
    return locate(g,BANK['travel'],(949,563,1246,712),.74)


def world(g):
    if active(g):return False
    if not has(g,'mini_h',.70):return False
    if not (has(g,'mini_tab',.70) or match(g,'venue',.85)):return False
    return page(g)=='world' or has(g,'mini_alt',.70)


def _marker(g):
    """Only accept the named table directly in front of the player."""
    for key in ('venue_close','venue_front','venue_step','venue_mid','venue_far'):
        hit=locate(g,UI[key],(320,0,823,270),.73)
        if not hit:continue
        x,y=hit
        if not 360<=x<=755:continue
        if y<60 and key=='venue_close':return 'close'
        box=(x-35,max(0,y-68),x+35,y-6)
        if any(locate(g,UI[k],box,.66) for k in ('front_icon','near_icon','far_icon')):
            # The second recording approaches head-on. Its name remains lower
            # on screen than in the first recording taken from the side.
            if key in ('venue_front','venue_close') and y<=160:return 'close'
            return 'near'
    return None


def marker(g):
    # H can fade while running. Require both remaining HUD keys plus the
    # named table; this fallback alone cannot authorize opening the menu.
    if world(g) or (not active(g) and has(g,'mini_tab',.70) and has(g,'mini_alt',.70)):
        return _marker(g)


def entrance(g):
    if menu_target(g):return 'game_menu'
    if affairs_target(g):return 'city'
    if marker(g):return 'venue'
    if world(g):return 'world'
    return ''


# Each action is sent once. Losing the destination never sends Esc or F again.
PATH={
    'world':('大世界 · 打开游戏菜单',None,'game_menu'),
    'game_menu':('游戏菜单 · 城中动向',menu_target,'city'),
    'city':('城中动向 · 万能事务',affairs_target,'affairs'),
    'affairs':('万能事务 · 红藤秘弈',card_target,'map'),
    'map':('红藤秘弈 · 快速移动到牌桌',travel_target,'venue'),
}


def reach_table(bot,state):
    while state in PATH:
        label,target,expected=PATH[state]
        bot.report(label)
        if target is None:
            bot.wait(lambda a,g:entrance(g)=='world','未确认大世界，未发送菜单键',3)
            bot.b.interact('menu')
        else:
            point,_=bot.wait(lambda a,g:target(g),f'未确认「{label}」入口，请检查游戏是否响应',12)
            bot.click(*point,.4)
        state=expected
    if state!='venue':
        raise BotError('未知的红藤入口')
    bot.report('等待牌桌标记 · 确认后靠近')
    bot.approach()
