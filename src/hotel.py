"""希尔伯特旅馆. Passive vision and decisions only; inputs go through the worker."""
import re
from project_paths import ASSETS
import cv2
import numpy as np
from vision import Seen,interaction_badge,interaction_label
from hotel_route import CARD_ROUNDS,NAV_RECHECK_MAX,WAIT_TIMEOUT,Route,SearchSweep,card_row,PhoneEvent,recast_page,floor_number,room_view,scenery_delta
from hotel_chest import Chest,offer,chest_prompt,panel
from hotel_setup import StaySetup,StayRetry,header,TIERS
from hotel_resume import DoorRecovery,room_fraction,pause_page,weekly_overlay,reset_message,unstuck_button
from hotel_sprint import Sprint,hall_score,saved
from hotel_shop import MAX_SHOP_BUYS,ShopAction,amounts_still_valid,plan_shop_action,shop_notice,shop_recast,vendor_prompt
from hotel_timer import HotelTimer
from ui_guard import ClickHistory,trace_ui
from hotel_protocol import PREFIX,PAUSE_LABEL,GLASS_RESET_LABEL,PAUSE_CLOSE_LABEL,CHECKOUT_RESET_LABEL

with np.load(ASSETS / 'hotel_hud.npz',allow_pickle=False) as data:
    T={k:data[k] for k in data}

MENU={'result':'退房离店','cards':'催化剂选择','recast':'催化剂重塑','gift':'礼宾卡选择','souvenir':'纪念品选择','shop':'商店','buy':'补给商店',
      'shop_exit':'补给商店出口','card_notice':'获得礼宾卡','finish':'已通关，请手动结算',
      'doors':'选择下一个房间','lobby':'等待房间交互','start':'开启战斗','approach':'靠近沙漏',
      'event':'随机事件电话'}
# Both start the same run: 登记入住 from the top, 续订客房 mid-way. They share
# the same row as 终止并结算, so only an exact word match may be clicked.
ENTRY=('登记入住','续订客房')
STAY_STARTED='已发起旅馆入住'
# Shared bound for the hourglass search: Approach turns at most this many
# times, and Hotel requests the native reset at the same count.
APPROACH_TURNS=6
# Same still-picture test the door navigator uses for background searches.
# Ambient animation/exposure flicker in the two side-wall crops stays below 4.
SEARCH_STILL_DELTA=4.
SEARCH_VIEW_MIN_STD=9.


def defeat_page(v,img):
    """The left button ends the stay. Never route this page to checkout."""
    if v is None:return False
    rows=v.words(img,365,622,940,704,.82,2)
    if not all(any(t==label and abs(x-cx)<38 and abs(y-659)<18 for t,x,y in rows)
               for label,cx in (('终止并结算',471),('重新挑战',809))):return False
    return any(t=='战斗失败' and abs(x-640)<48 and abs(y-161)<22
               for t,x,y in v.words(img,488,50,790,192,.82,2))


def score(g,key):
    x,y=T['xy_'+key]
    t=T[key]
    h,w=t.shape
    roi=g[y-4:y+h+4,x-4:x+w+4]
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if q>.5 and roi[v:v+h,u:u+w].std()<.55*t.std():q=0.
    if q<.78:
        from hdr_compat import match_template_hdr
        hq,_=match_template_hdr(roi,t,min_std_ratio=.55)
        if hq>q:q=hq
    # The prefix changes with the tier. Match the shared 层级 / 难度
    # suffix independently, allowing one extra character in 窃语与秘辛.
    if key=='level' and q<.78:
        tail=t[:,62:]
        strip=g[y-4:y+h+4,x+62-5:x+w+23]
        _,quality,_,(dx,dy)=cv2.minMaxLoc(cv2.matchTemplate(strip,tail,cv2.TM_CCOEFF_NORMED))
        if quality>.72 and strip[dy:dy+h,dx:dx+tail.shape[1]].std()>=.55*tail.std():
            q=max(q,quality)
        elif quality<.72:
            from hdr_compat import match_template_hdr
            hq,_=match_template_hdr(strip,tail,min_std_ratio=.55)
            if hq>.72:q=max(q,hq)
    return q


# 选择角色 and 选择办理入住的房间 are not card pages.
CARD_TITLES={'催化剂选择':'cards','催化剂重塑':'recast','礼宾卡选择':'gift','纪念品选择':'souvenir'}


def selecting(v,img):
    if v is None or img is None:return None
    for text,_,_ in v.words(img,20,20,245,70,.82,1.8):
        if text in CARD_TITLES:return text


def obscured_cards(v,img,g):
    # A tooltip may obscure the title. The three shortcut keys have different
    # positions for catalysts and courtesy cards. Require the matching viewer
    # and summary switch as well, never just a generic confirmation button.
    if v is None:return ''
    for stage,viewer in (('cards','查看催化剂'),('gift','查看礼宾卡')):
        if not card_row(g,stage):continue
        words=v.words(img,835,21,1065,66,.78,2.5)
        if (any(t==viewer and abs(x-940)<18 and abs(y-41)<10 for t,x,y in words)
                and any(t=='简述' and abs(x-1012)<14 and abs(y-40)<10 for t,x,y in words)):
            return stage
    return ''


def card_notice(v,img):
    # A souvenir may grant a courtesy card directly. This separate receipt
    # has no F prompt. Never dismiss a generic reward or purchase page.
    if v is None:return False
    titles=v.words(img,505,16,778,67,.86,2)
    if not any(t in ('获得礼宾卡','获得纪念品') and abs(x-650)<24 and abs(y-41)<12 for t,x,y in titles):return False
    return close_hint(v,img)


def close_hint(v,img):
    return v is not None and any(t=='点击空白处关闭' and abs(x-640)<20 and abs(y-593)<10
               for t,x,y in v.words(img,506,560,783,633,.82,2.5))


def room(g):
    if score(g,'result')>.78 and score(g,'trophies')>.76:return 'result'
    if recast_page(g):return 'recast'
    for k in ('cards','gift','shop'):
        if score(g,k)>.78:
            return k
    progress,level=score(g,'progress'),score(g,'level')
    # Chandeliers can overlap one HUD patch, especially in room 10.
    # A strong objective plus two independent room anchors still proves doors.
    door_score=score(g,'doors')
    if door_score>.84 and (sum(q>.78 for q in (progress,level,score(g,'exit')))>=2
            or (door_score>.91 and level>.86 and min(progress,score(g,'exit'))>.58)):
        return 'buy' if score(g,'buy')>.77 else 'doors'
    if progress<.70 or level<.68:return ''
    if score(g,'exit')<.75:
        # A light fixture can wash out the exit icon as the camera crosses the door.
        if min(progress,level,score(g,'doors'))>.82:return 'doors'
        return ''
    if score(g,'buy')>.77:return 'buy'
    if score(g,'doors')>.74:return 'doors'
    if score(g,'start_goal')>.74:
        prompt,key=score(g,'start'),score(g,'key')
        if prompt>.79 and key>.74:return 'start'
        if prompt<.52 and key<.55:return 'approach'
    return 'lobby'


def room_objective(g,v,img):
    stage=room(g)
    # OCR may classify the page, but never authorizes a click by itself.
    if stage=='cards' and v is not None and not card_row(g,'cards'):
        if recast_page(g,v,img) or selecting(v,img)=='催化剂重塑':return 'recast'
    # A different letter can still correlate with the border of the F template.
    if stage=='start' and interaction_label()!='F':
        return 'start' if interaction_badge(img,v) else 'lobby'
    if v is None or stage not in ('','lobby','approach'):return stage
    if not stage:
        # Changing tier/rank or bright scenery can spoil the level template.
        # The OCR fraction and 难度 line must replace that proof.
        # A lamp behind Esc can obscure the exit anchor in the event room.
        # The standard proof needs two HUD anchors; the progress>=.80 door
        # fallback is the narrow exception below.
        exit_score=score(g,'exit')
        progress=score(g,'progress')
        standard=progress>=.78 and (exit_score>=.78 or score(g,'level')>=.78)
        header=None
        door_ok=None
        if not standard and progress>=.80:
            # A gold door held open lowers the exit and level templates right
            # at the threshold. The readable fraction, tier line and next-room
            # caption still prove this is the door screen; without this
            # fallback the unknown-room watchdog resets the room and the
            # crossing restarts. Only spend this OCR when progress is strong.
            header=v.words(img,20,89,235,226,.76,2)
            fraction=any(re.fullmatch(r'(?:[1-8]/8|(?:[1-9]|1[0-2])/12)',s)
                         and abs(y-111)<10 for s,x,y in header)
            if (fraction
                    and any('难度' in s and abs(y-171)<10 for s,x,y in header)
                    and not timed_battle(g)):
                door_ok=door_objective(v,img,g)
                if door_ok:return 'buy' if score(g,'buy')>.77 else 'doors'
        # Cheap exit: neither the standard proof nor the door fallback can pass.
        if not standard and (exit_score<=.75 or score(g,'doors')<.40):return stage
        if header is None:
            header=v.words(img,20,89,235,226,.76,2)
        fraction=any(re.fullmatch(r'(?:[1-8]/8|(?:[1-9]|1[0-2])/12)',s) and abs(y-111)<10
                     for s,x,y in header)
        # Embers/fire can lower the progress template just below .70 while
        # "进度 x/12", the tier and the exact door caption are still readable.
        # That is a room waiting at a door, not a timed battle. Keep this
        # OCR proof independent of the failing progress template score.
        if (fraction and exit_score>.75 and not timed_battle(g)
                and any('难度' in s and abs(y-171)<10 for s,x,y in header)):
            if door_ok is None:door_ok=door_objective(v,img,g)
            if door_ok:return 'buy' if score(g,'buy')>.77 else 'doors'
        if not standard:return stage
        # Bright wallpaper can erase the tier glyphs at point blank range.
        # Keep the exact objective, room fraction and two HUD anchors.
        if (score(g,'exit')>.78 and score(g,'doors')>.7 and not timed_battle(g)
                and fraction):
            if door_ok is None:door_ok=door_objective(v,img,g)
            if door_ok:return 'buy' if score(g,'buy')>.77 else 'doors'
        if not (fraction
                and any(s.startswith(TIERS) and '难度' in s and abs(y-171)<10 for s,x,y in header)):
            return stage
    if timed_battle(g):return stage
    # New rooms and renewed rooms have different objective captions.
    words=v.words(img,32,182,230,225,.82,2)
    if any(s=='与目标交互后进行随机事件' and abs(x-134)<18 and abs(y-204)<10 for s,x,y in words):
        return 'event'
    objective=any(abs(y-204)<10 and ((s=='开启战斗' and 65<x<105) or
                  (s=='与目标交互后开启战斗' and 100<x<145)) for s,x,y in words)
    if not objective and stage!='approach' and score(g,'start_goal')<=.74:return stage
    # An interact-to-fight caption can never be a next-room door screen, even
    # when the start-goal template or the F keycap OCR misses on this frame.
    # Keep it in approach instead of letting the lobby->doors fallback take
    # the red battle marker for a selectable exit.
    fallback='approach' if objective and stage=='lobby' else stage
    prompt,key=score(g,'start'),score(g,'key')
    if prompt>.79:
        if interaction_label()=='F' and key>.74:return 'start'
        if interaction_badge(img,v):return 'start'
        return fallback
    # A washed-out text template or keycap needs both OCR hits on the same row.
    rows=v.words(img,596,345,823,404,.82,2)
    if rows:
        if ([s for s,x,y in rows if x>655]==['开启战斗']
                and any(s=='开启战斗' and abs(x-733)<20 and abs(y-375)<10 for s,x,y in rows)
                and interaction_badge(img,v,rows)):
            return 'start'
        if any(abs(y-375)<10 for s,x,y in rows):
            # Prompt-like rows with faded templates still belong to the
            # hourglass room; unrelated centre text keeps the old behaviour.
            return 'approach' if objective and (prompt>.52 or key>.55) else 'lobby'
    if prompt<.52 and key<.55:return 'approach'
    return fallback


def finish_objective(v,img):
    # The optional stamina chest is present in earlier rooms too.
    if v is None:return False
    rows=v.words(img,23,145,326,227,.75,2)
    exact=any(t in ('交互后结算本局','交五后结算本局') for t,_,_ in rows)
    if not exact:
        # A lamp behind the caption can garble OCR on the final hall. The
        # same objective row ending in 本局 plus a completed fraction
        # still proves this is the checkout hall.
        # Only the two observed OCR variants are safe with an exact final
        # fraction. Generic interaction or reward captions also occur mid-run.
        if not any(abs(y-204)<12 and ('本局' in t or t in
                   ('交互后结杏融励','交互后结香融励')) for t,_,y in rows):
            return False
    progress=room_fraction(v,img)
    if progress in ('8/8','12/12'):return True
    if exact:
        # The translucent 退房离店 exit-door caption can overlap this HUD and
        # make the final fraction read like 退12/15. The final-room numerator
        # (8 or 12) with a slightly misread denominator still proves the hall.
        match=re.search(r'(8|12)/([0-9]{1,2})',progress)
        if match and int(match.group(1))<=int(match.group(2))<=int(match.group(1))+3:
            return True
    return False


def at_checkout(stage,g,v,img):
    # Bright walls can wash out one HUD icon. Still require the exact final
    # fraction and objective before moving, even after a missed room match.
    if not finish_objective(v,img):return False
    if stage=='lobby':return True
    if stage:return False
    if sum(score(g,k)>.76 for k in ('progress','level','exit'))>=2:return True
    # The exit-door caption over the HUD can lower the level template right
    # at the settlement hall entrance; the unique finish caption plus the
    # exit and progress anchors still prove this page.
    return score(g,'exit')>.85 and score(g,'progress')>.70


def door_objective(v,img,g):
    # A bright stripe behind the task text can spoil the whole HUD patch.
    # Only check the objective inside an already verified hotel room.
    quality=score(g,'doors')
    if v is None or quality<.40:return False
    line=''.join(t for t,_,_ in v.words(img,33,185,216,222,.65,2.5))
    if '选择' in line and '房间' in line:
        if ('门进入' in line or (quality>.63 and '扇门进' in line)
                or (quality>.73 and line=='选择一扇进入下一房间')):
            return True
    # A floating battle crest can split the caption across two OCR boxes,
    # so the narrow crop may return only its tail (e.g. 一房间). Re-read a
    # wider line and accept a briefly garbled tail when the words still name
    # a selectable next-room door. An interact-to-fight caption has none of
    # these words, so it can never be taken for a door screen.
    wide=''.join(t for t,_,_ in v.words(img,33,180,240,225,.65,2.5))
    anchors=((score(g,'progress')>.80 and score(g,'exit')>.80)
             or (score(g,'level')>.78 and score(g,'exit')>.78))
    if (quality>.45 and anchors
            and '选择' in wide and not timed_battle(g)
            and (('门进' in wide and ('房间' in wide or '下一' in wide))
                 or '下一房间' in wide)):
        return True
    # The floating 补给商店 sign can obscure the entire left half of the
    # objective. Verify the unobscured half independently in the room HUD.
    if (line.endswith('进入下一房间') and quality>.55
            and score(g,'exit')>.75 and score(g,'level')>.76 and not timed_battle(g)):
        x,y=T['xy_doors']
        h,w=T['doors'].shape
        tail=T['doors'][:,w//2:]
        strip=g[y-4:y+h+4,x+w//2-4:x+w+4]
        _,q,_,(dx,dy)=cv2.minMaxLoc(cv2.matchTemplate(strip,tail,cv2.TM_CCOEFF_NORMED))
        return q>.78 and strip[dy:dy+h,dx:dx+tail.shape[1]].std()>.55*tail.std()
    return False


def timed_battle(g):
    # The ordinary quests also have a red sword and an enemy counter.
    clock=score(g,'clock')
    if clock<.68:return ''
    enemy=score(g,'enemy')
    if enemy<.49:return ''
    leave=score(g,'exit')
    if leave<.72:return ''
    if enemy<.54:
        # The red icon can fade during attack effects. Require all other
        # anchors to be strong before accepting this as a normal room.
        if clock<.76 or leave<.90 or score(g,'objective')<.90:return ''
        return '' if score(g,'boss_title')>.65 else 'normal'
    if score(g,'objective')>.69:
        # The separate promotion fight says 击败所有敌人 0/1.
        return '' if score(g,'boss_title')>.65 else 'normal'
    if score(g,'boss')>.70 and (score(g,'boss_title')>.82 or boss_health(g) is not None):return 'boss'
    return ''


NAMED_BOSSES={'窃语与秘辛层级':'经理&总监','摩登时代层级':'无魂勋爵'}


def boss_hud(g):
    return (score(g,'clock')>=.72 and score(g,'enemy')>=.76
            and score(g,'exit')>=.82 and score(g,'objective')<=.69
            and boss_health(g) is not None)


def named_target(v,img,g,tier):
    # These two boss fights have a named objective instead of an enemy
    # counter. The target must match the selected tier and the health bar.
    target=NAMED_BOSSES.get(tier)
    if not target or v is None or not boss_hud(g):return False
    def label(box):
        rows=v.words(img,*box,.74,2)
        return ''.join(t for t,_,_ in rows).replace('＆','&').translate(str.maketrans('','','“”" '))
    return (label((44,164,235,200))=='击败'+target
            and label((495,10,805,44))==target)


def boss_health(g):
    # Width of the bright part of the bar, excluding trailing red damage.
    bar=g[50:55,447:834]
    # Bright scenery in ordinary rooms can put short, detached streaks
    # in this strip. Even the last sliver of HP begins at the left edge.
    lit=(bar>166).sum(axis=0)>=3
    if np.count_nonzero(lit[:6])<3:return None
    width=int(np.count_nonzero(lit))
    return max(1,round(width*100/387))


def read_count(v,img):
    words=v.words(img,140,162,211,196,.80,4)
    raw=words[0][0] if len(words)==1 else ''
    if not re.fullmatch(r'[0-9]{1,2}/[0-9]{1,2}',raw):
        line=''.join(w[0] for w in v.words(img,42,156,240,204,.80,2.5)).replace(' ','')
        match=re.fullmatch(r'击败所有敌人[：:]?([0-9]{1,2}/[0-9]{1,2})',line)
        if not match:return None
        raw=match[1]
    a,b=map(int,raw.split('/'))
    if 0<=a<=b and b>0:return a,b


# Search at half resolution only when the hotel HUD asks us to start a fight.
# A white bar or a red door marker alone must never trigger navigation.
def glass_bank():
    bank=[]
    for key in ('blue_glass','red_glass'):
        sample=T[key]
        for h in (16,19,22,26,30,35,41,48,56,66,77,90):
            w=round(h*sample.shape[1]/sample.shape[0])
            bank.append(cv2.resize(sample,(w,h),interpolation=cv2.INTER_AREA))
    return bank


GLASSES=glass_bank()


def find_glass(img,g):
    view=cv2.resize(g[96:604,96:1184],(544,254),interpolation=cv2.INTER_AREA)
    b,green,r=cv2.split(cv2.resize(img[96:604,96:1184],(544,254),interpolation=cv2.INTER_AREA))
    glow=((b>170)&(green>120)&(cv2.subtract(b,r)>14) |
          (r>172)&(green>85)&(cv2.subtract(r,b)>24))
    integral=cv2.integral(glow.astype(np.uint8))
    best=None
    for needle in GLASSES:
        h,w=needle.shape
        # Reject windows with no luminous top or base before picking the best
        # silhouette. A higher-scoring unrelated texture must not mask the prop.
        stripe=integral[:,w:]-integral[:,:-w]
        half=h//2
        halves=stripe[half:]-stripe[:-half]
        top=halves[:len(view)-h+1]
        bottom=halves[h-half:]
        possible=np.minimum(top,bottom)>.035*h*w
        if not np.any(possible):continue
        scores=cv2.matchTemplate(view,needle,cv2.TM_CCOEFF_NORMED)
        _,quality,_,(u,v)=cv2.minMaxLoc(scores,mask=possible.astype(np.uint8))
        if quality<.63 or (best and quality<=best[0]):continue
        best=quality,96+2*u+w,96+2*v+h,2*h
    return best[1:] if best else None


class Approach:
    """One short gesture per fresh pair of hourglass observations."""
    def __init__(self):
        self.last=None
        self.after=None
        self.steps=0
        self.close_steps=0
        self.stalled=0
        self.strafe=False
        self.until=0.
        self.missing_since=None
        self.missing_turns=0
        # Background-only turn verification. Foreground search keeps its
        # original bounded rotation budget untouched.
        self.background=False
        self._clear_search_tracking()

    @staticmethod
    def _turn_scene(g):
        if not isinstance(g,np.ndarray) or g.shape!=(720,1280):return None
        if int(g[130:540,120:1160].max())<=8:return None
        view=room_view(g)
        if float(view.std())<=SEARCH_VIEW_MIN_STD:return None
        return view.copy()

    def _clear_search_tracking(self):
        self.search_background=False
        self.search_view=None
        self.turn_verify=None
        self.ineffective_turns=0
        self.background_stalled=False
        self.stalled_view=None
        self.still_at=0.

    def interrupt(self):
        # A focus/capture/layout/room change invalidates any pre-turn frame.
        self.last=None
        self._clear_search_tracking()

    def observe(self,img,g,now,reader=None,*,background=None):
        if background is None:background=self.background
        background=bool(background)
        self.background=background
        if not background:self._clear_search_tracking()
        if now<self.until:
            return Seen(PREFIX+'等待沙漏位置更新')
        target=find_glass(img,g)
        if target is None and reader is not None:
            # The character can occlude the hourglass in an elite room.
            # A caption can guide a turn, but may never trigger interaction.
            labels=[(x,y) for text,x,y in reader.words(img,238,60,1042,323,.86,1.7)
                    if text in ('精英战斗','首领战斗') and abs(x-640)>90]
            if len(labels)==1:
                x,y=labels[0]
                target=x,y,0
        prev=self.last
        if target is None:
            if background:
                # A real pan may arrive between observations, after the
                # first motion check. Do not add stalls across views or gaps.
                if self.turn_verify is not None or self.ineffective_turns:
                    view=self._turn_scene(g)
                    if self.turn_verify is None and self.ineffective_turns and (
                            view is None or now-self.still_at>3.
                            or scenery_delta(self.stalled_view,view).mean()>=SEARCH_STILL_DELTA):
                        self._clear_search_tracking()
                        self.last=None
                        self.missing_since=now
                        return Seen(PREFIX+'画面变化，重新确认沙漏位置')
                    if self.turn_verify is not None:
                        baseline,started=self.turn_verify
                        self.turn_verify=None
                        if (view is not None and .45<=now-started<=2.5
                                and scenery_delta(baseline,view).mean()<SEARCH_STILL_DELTA):
                            self.ineffective_turns+=1
                            self.stalled_view=view
                            self.still_at=now
                            self.background_stalled=self.ineffective_turns>=2
                        else:self._clear_search_tracking()
                    if self.background_stalled:
                        self.last=None
                        return Seen(PREFIX+'后台转动无效，准备重新定位沙漏')
            if self.missing_since is None:self.missing_since=now
            if now-self.missing_since>=1.2:
                self.last=None
                if self.missing_turns<APPROACH_TURNS:
                    # The hourglass can sit outside the initial view, or its
                    # glow can drop below the template right after a room
                    # transition. Rotate in place to search instead of idling.
                    self.missing_turns+=1
                    self.until=now+.45
                    self.search_background=background
                    self.search_view=self._turn_scene(g) if background else None
                    return Seen(PREFIX+'转动视角寻找沙漏','turn_right',(1640,400))
            else:
                # A one-frame detector flicker must not discard the last
                # sighted target; the next sighting can then confirm and act.
                self.last=prev
            return Seen(PREFIX+'等待沙漏进入画面')
        self._clear_search_tracking()
        self.last=target
        self.missing_since=None
        self.missing_turns=0
        x,y,h=target
        point=(2*x,2*y)
        if not prev or abs(x-prev[0])>36 or abs(y-prev[1])>36 or abs(h-prev[2])>max(12,h*.28):
            return Seen(PREFIX+'确认沙漏位置',point=point)
        aim=525 if self.strafe and h else 640
        error=abs(x-aim)
        if self.after:
            old,turn=self.after
            progressed=error<abs(old[0]-aim)-9 if turn else h>old[2]+2 or y>old[1]+5
            self.stalled=0 if progressed else self.stalled+1
            self.after=None
            if turn and self.stalled>=2 and not self.strafe and h and old[2] and abs(x-old[0])<8:
                # The game may ignore posted yaw. Align with the character's
                # walking line, but never walk based on a caption alone.
                self.strafe=True
                self.stalled=0
                aim=525
                error=abs(x-aim)
        if self.steps>=16 or self.stalled>=3:
            return Seen(PREFIX+'靠近沙漏未取得进展，请手动靠近',point=point)
        if error>max(60,h*.75):
            if self.strafe and h:
                return Seen(PREFIX+'侧移对准沙漏','left' if x<aim else 'right',point)
            move='turn_left' if x<640 else 'turn_right'
            return Seen(PREFIX+'对准沙漏',move,point)
        if h>=124:
            # An elite hourglass can already be 154 px tall outside F range.
            # Only nudge on a fresh objective and an empty interaction row.
            if self.close_steps<3 and reader is not None and any(
                    t in ('开启战斗','与目标交互后开启战斗') and abs(y-204)<10
                    for t,_,y in reader.words(img,32,182,230,225,.82,2)
            ) and not reader.words(img,596,345,823,404,.72,2):
                return Seen(PREFIX+'短步靠近沙漏','near',point)
            return Seen(PREFIX+'已靠近沙漏，等待交互键提示开启战斗',point=point)
        return Seen(PREFIX+'跑向沙漏','walk' if h<76 else 'near',point)

    def record(self,action,now,background=None):
        if self.last is None and action.startswith('turn_'):
            # Searching for an off-screen hourglass is not progress towards a
            # seen one: never spend the bounded approach budget on it.
            self.missing_since=now
            self.until=now+.45
            sent_background=(self.search_background if background is None
                             else bool(background))
            if sent_background and self.search_view is not None:
                # Arm verification only on a delivered turn. The reference is
                # the pre-turn frame; an unsent gesture is never counted.
                self.turn_verify=self.search_view,now
            else:
                self.turn_verify=None
            self.search_view=None
            return
        self.steps+=1
        if action=='near' and self.last and self.last[2]>=124:self.close_steps+=1
        self.after=self.last,action.startswith('turn_') or action in ('left','right')
        self.last=None
        self.until=now+.10


class Entry:
    """Latch the first stay. Only unchanged tabs and stay buttons can retry."""
    def __init__(self,sprint=None):
        self.sprint=sprint
        self.clicked=False
        self.at=self.probed=-100.
        self.word=''
        self.target=None
        self.sent=set()
        self.drops=''
        self.setup=StaySetup()
        self.retry=StayRetry()
        self.tab_retry=StayRetry()
        self.tab_origin=None
        self.blocked_since=0.
        self.blocked=''
        self.halted=False
        self.retry_kind=''
        self.until=0.

    def interrupt(self):
        self.retry.cancel()
        self.tab_retry.cancel()
        self.target=None
        self.blocked=''
        self.halted=False
        self.retry_kind=''

    def candidate(self,img,v,g,cfg):
        sprint=cfg.get('hotel_mode','full')!='full'
        if sprint and v is not None and saved(v,img):
            return self.setup.block('速刷检测到已有存档，未续订或终止')
        blank=weekly_overlay(v,img)
        if blank:
            self.setup.reason=''
            return '点击空白处关闭每周报酬',blank
        resume=cfg.get('queue_resume_stay')
        found=self.setup.choose(v,img,g,cfg,self.sent,'' if resume else self.drops)
        if sprint and found and found[0]=='续订客房':
            return self.setup.block('速刷检测到已有存档，未续订或终止')
        if resume and found:
            word=found[0]
            if word!='续订客房' and not (word in TIERS and word==cfg.get('hotel_level')):
                return self.setup.block('队列恢复仅允许续订已保存的客房，未变更编队或重新入住')
        return found

    def retry_point(self,img,v,g,cfg):
        # The queue has already checkpointed this press. Only this in-memory
        # latch may retry it. A new controller must still obey resume-only.
        if not self.setup.context or not self.retry.point:return
        if cfg.get('hotel_mode','full')!='full' and saved(v,img):return
        drops=self.drops if self.word=='登记入住' else ''
        found=self.setup.choose(v,img,g,cfg,self.sent,drops)
        if found and found[0]==self.word:return found[1]

    def still_valid(self,img,v,cfg):
        if self.target is None:return False
        sprint=self.sprint
        if sprint and (not sprint.current() or sprint.mode!=cfg.get('hotel_mode')
                       or sprint.phase!=('room' if self.clicked else 'entry')
                       or sprint.owned!=self.clicked or sprint.post or not sprint.before
                       or sprint.before[0]>=sprint.before[1]):return False
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        if self.clicked:
            point=self.retry_point(img,v,g,cfg)
            if not self.retry.matches(point):
                self.retry.cancel()
                return False
            found=self.word,point
        else:
            found=self.candidate(img,v,g,cfg)
            if self.selecting_tab and not self.same_tab(found):
                self.tab_retry.cancel()
                return False
        if not found or found[0]!=self.target[0] or max(abs(a-b) for a,b in zip(found[1],self.target[1]))>6:
            return False
        # Sprint.poll accepted the previous hall. Verify this dispatch frame
        # independently, including any delay spent on the final OCR scan.
        if sprint and found[0] in TIERS and hall_score(v,img)!=sprint.before:
            self.target=None
            self.tab_retry.cancel()
            return False
        return not sprint or sprint.current()

    @property
    def selecting_tab(self):
        return self.word in TIERS or self.word.startswith('选择难度 ')

    def same_tab(self,found):
        return bool(found and found[0]==self.word and self.tab_origin==self.setup.current_level)

    def observe(self,img,v,now,g,cfg):
        if self.clicked:
            self.target=None
            if now-self.at>=25:
                self.retry.cancel()
                self.halted=True
                self.retry_kind='enter_wait'
                return Seen(PREFIX+self.word+'后未确认房间，已暂停，请手动检查')
            point=self.retry.poll(now,lambda:self.retry_point(img,v,g,cfg))
            if point:
                self.target=self.word,point
                return Seen(PREFIX+self.word,'click',tuple(2*n for n in point))
            return Seen(PREFIX+self.word+' · 等待进入房间')
        if now<self.until:return Seen(PREFIX+'等待入口更新')
        # The second tab check is due 350 ms later, before the idle OCR poll.
        confirming=self.tab_retry.point and self.tab_retry.confirm_at is not None
        if self.target is None and not confirming and now-self.probed<.65:
            return Seen(PREFIX+'请确认层级、难度和编队，等待登记入住或续订客房')
        self.probed=now
        prior=self.target
        found=self.candidate(img,v,g,cfg)
        self.target=None
        if self.tab_retry.point and not self.same_tab(found):self.tab_retry.cancel()
        if self.setup.reason:
            repeated=self.blocked==self.setup.reason
            if not repeated:self.blocked_since=now
            self.blocked=self.setup.reason
            # Locked and still-fading controls can look identical. Only give
            # missing visual evidence extra time. Never bypass a save conflict.
            if self.setup.incomplete and now-self.blocked_since<6:
                self.halted=False
                return Seen(PREFIX+self.blocked+'，正在复核')
            self.halted=repeated
            return Seen(PREFIX+self.blocked)
        self.blocked=''
        if not found:
            if cfg.get('queue_resume_stay'):
                return Seen(PREFIX+'等待原房间或续订客房，请核对已保存的层级和难度')
            if self.drops and '确认通关奖励' not in self.sent:
                return Seen(PREFIX+'等待核对通关奖励 · '+self.drops+'，请显示层级或选择奖励页')
            return Seen(PREFIX+'请确认层级、难度和编队，等待登记入住或续订客房')
        word,point=found
        if word in self.sent:
            # Repeat only a verified tier/difficulty tab, never a team,
            # reward selection, or the neighbouring registration button.
            if self.selecting_tab and self.same_tab(found) and self.tab_retry.point:
                if self.tab_retry.poll(now,lambda:point):
                    self.target=found
                    return Seen(PREFIX+word,'click',tuple(2*n for n in point))
                return Seen(PREFIX+'等待'+word+'生效')
            if self.selecting_tab and self.same_tab(found):
                self.halted=True
                self.retry_kind='tab'
            elif self.selecting_tab and self.word==word:self.halted=True
            return Seen(PREFIX+word+'后页面未变化，请手动检查')
        self.target=found
        if prior and prior[0]==word and max(abs(a-b) for a,b in zip(prior[1],point))<=6:
            self.word=word
            if self.selecting_tab:
                self.tab_origin=self.setup.current_level
                self.tab_retry=StayRetry()
            return Seen(PREFIX+word,'click',(point[0]*2,point[1]*2))
        return Seen(PREFIX+'核对'+word)

    def record(self,now):
        if self.selecting_tab and self.target:
            self.tab_retry.record(self.target[1],now)
        self.sent.add(self.word)
        if self.word in ENTRY and self.target:self.retry.record(self.target[1],now)
        self.target=None
        self.until=now+1.2
        self.clicked=self.word in ENTRY
        self.at=now


def _checkout_sign(img,u,y,h):
    # A distant exit has a hollow three-sided box and a left-pointing
    # arrow above a separate short white caption. The low chest has neither.
    top=y-round(.55*h)
    half=round(h*.35)
    if top<half or u<half or u+half>=img.shape[1]:return
    patch=img[top-half:top+half+1,u-half:u+half+1].min(axis=2)
    best=(0.,0,0)
    pattern=np.zeros((10,10),np.uint8)
    pattern[0,3:]=pattern[9,3:]=pattern[:,9]=255
    pattern[4:6,:7]=pattern[3:7,1:3]=255

    for size in {round(h*f) for f in (.19,.21,.23)}:
        _,score,_,(x0,y0)=cv2.minMaxLoc(cv2.matchTemplate(
            patch,cv2.resize(pattern,(size,size)),cv2.TM_CCOEFF_NORMED))
        if score>best[0]:best=score,x0+size//2-half,y0+size//2-half
    score,dx,dy=best
    if score<.80 or abs(dx)>.09*h or abs(dy)>.06*h:return
    # The caption sits below this icon but above the purple portal.
    x=u+dx
    cy=y-round(.26*h)
    w=round(.39*h)
    t=round(.1*h)
    caption=img[cy-t:cy+t+1,x-w:x+w+1].min(axis=2)>136
    active=np.flatnonzero(caption.any(axis=0))
    if (.33*h<=len(active)<=.72*h and .018*h*h<=caption.sum()<=.06*h*h
            and active[0]<.45*w and active[-1]>1.55*w):
        return x,cy


def checkout_portal(img):
    """Steering only on the verified finish HUD when the name clips offscreen."""
    b,g,r=cv2.split(img[:510])
    mask=((b>150)&(r>85)&(b.astype('int16')-r>32)&(g.astype('int16')-r<35)).astype('uint8')
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    boxes=cv2.connectedComponentsWithStats(mask)[2][1:]
    near=[(int(x+w//2),int(y+h//2)) for x,y,w,h,area in boxes
          if y<210 and h>=200 and .25*h<w<.92*h and area>.09*w*h and 5<x and x+w<1275]
    if near:return near
    # Across the hall the four-character label is only 7 pixels high.
    # The upright portal, separate label and arrow must agree. These
    # coordinates only steer; the interaction still needs exact prompt OCR.
    far=[]
    for x,y,w,h,area in boxes:
        if (38<=h<=96 and .35*h<=w<=.72*h and area>=.48*w*h
                and 155<=y<=353 and 50<x and x+w<1230):
            sign=_checkout_sign(img,int(x+w//2),int(y),int(h))
            if sign:far.append(sign)
    return far


def first_clear_notice(v,img,buttons=None):
    """Auto-granted first-clear items can cover both result buttons."""
    if buttons is None:buttons=v.words(img,440,630,865,690,.75,2)
    def centered(rows,text,cy):
        return (len(rows)==1 and rows[0][0]==text
                and abs(rows[0][1]-640)<30 and abs(rows[0][2]-cy)<14)
    return (centered(buttons,'点击空白区域关闭',661)
            and centered(v.words(img,532,108,763,187,.75,2),'已获得',156))


class Checkout:
    """One way out. Never re-enter setup while the result is loading."""
    MAX_RESETS=3

    def __init__(self):
        self.sprint=None
        self.travel_checked=False
        self.returned=False
        self.recovery=DoorRecovery()
        self.phase=''
        self.halted=False
        self.retry_kind=''
        self.sent=set()
        self.steps=self.turns=self.backs=0
        self.align_origin=None
        self.still_turns=self.strafes=0
        self.strafe_best=None
        self.strafe_credit=0
        self.strafe_samples=[]
        self.clear_steps=0
        self.scan_view=self.scan_watch=None
        self.scan_steps=self.still_scans=0
        self.scanned=False
        self.background=False
        self.until=0.
        self.last=None
        self.resets=0
        self.reset_state=''
        self.reset_at=0.
        self.reset_attempts=0
        self.reset_click=None
        self.idle_since=None

    def begin(self,stage,now):
        self.phase=stage
        self.deadline=now+(90 if stage=='finish' else 25)
        return Seen(PREFIX+'已通关，准备退房')

    def stop(self,text,*,retry_kind=''):
        self.halted=True
        self.retry_kind=retry_kind
        return Seen(PREFIX+text)

    def confirm(self,key,text,move,point):
        old=self.last
        self.last=key,point
        if key in self.sent:return Seen(PREFIX+'等待退出画面更新')
        if not old or old[0]!=key or max(abs(a-b) for a,b in zip(old[1],point))>24:
            return Seen(PREFIX+'核对'+text)
        if key=='world':
            self.returned=self.phase=='return' and 'exit' in self.sent
            return self.stop('已退房并返回大世界')
        return Seen(PREFIX+text,move,tuple(2*n for n in point))

    def record(self,now):
        key,point=self.last
        self.last=None
        self.until=now+(.12 if key=='scan' else .24)
        self.align_origin=point if key=='align' else None
        if key=='scan':self.scan_watch.pending=True
        else:self.scan_watch=None
        if key!='strafe':self.strafe_samples.clear()
        if key=='walk':
            self.steps+=1
            if abs(point[0]-532)>138:self.clear_steps+=1
        elif key=='strafe':
            self.strafe_samples=(self.strafe_samples+[(point,now)])[-3:]
            # A distant exit at the edge of the screen can take more than
            # eight short steps. Credit only *delivered*, reverified moves
            # whose starting error improves on the best previous estimate.
            # Repeated sightings, reversals and bobbing cannot farm credit.
            offset=abs(point[0]-640)
            if not self.strafes or self.strafe_best is None:
                self.strafe_best=offset
                self.strafe_credit=0
            elif offset<=self.strafe_best-10:
                self.strafe_best=offset
                self.strafe_credit=min(12,self.strafe_credit+1)
            self.strafes+=1
        elif key=='back':self.backs+=1
        elif key=='reset_menu':
            self.reset_state='verify'
            self.reset_at=now
            self.until=now+1.1
            return
        elif key=='reset_click':
            self.reset_state='wait'
            self.reset_at=now
            self.until=now+1.0
            return
        elif key in ('align','scan'):
            self.turns+=1
            self.scanned=key=='scan'
        elif key=='widen':
            self.scan_steps+=1
            self.scan_view=None
            self.scanned=False
        else:
            self.sent.add(key)
            self.phase='result' if key in ('door','first_clear') else 'return'
            self.until=now+1.4
            self.deadline=now+45

    def approach(self,v,img,now=0.):
        if chest_prompt(v,img):
            if self.backs>=9:return self.stop('宝箱挡住退房门，请手动退房',retry_kind='checkout_path')
            return self.confirm('back','后退离开宝箱','back',(640,375))
        if any(s=='退房离店' and abs(x-718)<45 and abs(y-375)<12
               for s,x,y in v.words(img,642,346,794,404,.75,2)):
            if interaction_label()!='F' and not interaction_badge(img,v):
                self.last=None
                return Seen(PREFIX+'等待核对退房交互键')
            return self.confirm('door','退房离店','F',(632,375))
        if self.turns>=65 or self.steps>=37:return self.stop('未能靠近退房门，请手动退房',retry_kind='checkout_path')
        # A distant, partially visible caption can guide the camera only.
        doors=[(x,y) for s,x,y in v.words(img,0,0,1280,440,.61,1.55)
               if s.startswith('退房') or s.endswith('房离店')]
        if self.background and not doors:
            doors=checkout_portal(img)
        if not doors:
            # After the boss the view can tilt upward: a distant exit sits
            # below the old crop and right next to a different chest label.
            doors=[(x,y) for s,x,y in v.words(img,0,230,1280,470,.60,2.4)
                   if s=='退房离店']
        if len(doors)!=1:
            self.still_turns=0
            self.align_origin=None
            if self.background and not doors:
                # Static background yaw can leave only the blue chest in
                # view. Widen the field before searching to its left; never
                # use interact to probe. Count delivered scans, not frames.
                view=cv2.resize(np.hstack((img[225:438,45:310],img[225:438,905:1210])),(64,24))
                if self.scanned and self.scan_view is not None:
                    same=cv2.absdiff(view,self.scan_view).mean()<4
                    self.still_scans=self.still_scans+1 if same else 0
                self.scanned=False
                self.scan_view=view
                if self.still_scans>=2:
                    if self.scan_steps>=14:return self.reset_or_stop(now)
                    move='back' if self.scan_steps<6 else 'left'
                    return self.confirm('widen','后退寻找退房门' if move=='back' else '侧移寻找退房门',
                                        move,(640,360))
            if self.scan_watch is None:self.scan_watch=SearchSweep('left')
            state=self.scan_watch.observe(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),now,self.until)
            if state!='scan':
                self.last=None
                if state=='wait':return Seen(PREFIX+'等待退房画面更新')
                if state=='retry':return self.reset_or_stop(now)
                return Seen(PREFIX+'镜头未动或回到原处，停止转向并复核退房门')
            return self.confirm('scan','寻找退房门','turn_left',(275,190))
        self.scan_view=None
        self.scanned=False
        self.still_scans=0
        x,y=doors[0]
        # Hotel yaw has a higher gain than daily navigation.
        # The exit is an interaction zone, not a narrow collision gap.
        # A short step is cheaper than reversing a full background strafe.
        offset=abs(x-532)
        if offset>(138 if self.background else 68):
            point=(640+round((x-532)*.55),y)
            if self.align_origin:
                unchanged=max(abs(a-b) for a,b in zip(point,self.align_origin))<6
                self.still_turns=self.still_turns+1 if unchanged else 0
                self.align_origin=None
            if self.still_turns>=2 and not self.background:
                return self.stop('退房门位置未变，停止转向并重新定位',retry_kind='checkout_path')
            if self.background and self.still_turns>=2 and 20<x<1260:
                # The rail beside the second boss can pin the avatar against
                # a pillar. After three delivered strafes with no movement,
                # walk off the rail and reacquire the distant exit. A partial
                # caption, a near prompt or the blue chest cannot arm this.
                if (self.clear_steps<2 and 180<=offset<=330 and 215<=y<=305
                        and len(self.strafe_samples)==3
                        and all(0<now-t<=7 and abs(p[0]-point[0])<=5 and abs(p[1]-y)<=5
                                for p,t in self.strafe_samples)
                        and any(s=='退房离店' and abs(cx-x)<=8 and abs(cy-y)<=6
                                for dx,dy in ((0,0),(1,1),(-1,-1),(0,1),(1,0))
                                for s,cx,cy in v.words(img,x-52+dx,y-15+dy,x+52+dx,y+18+dy,.75,2.5))):
                    return self.confirm('walk','靠近退房门','walk',(x,y))
                if self.strafes>=8+self.strafe_credit:
                    return self.stop('退房门方向未改善，请手动靠近',retry_kind='checkout_path')
                return self.confirm('strafe','侧移靠近退房门','left' if x<532 else 'right',point)
            return self.confirm('align','对准退房门','turn_left' if x<532 else 'turn_right',point)
        self.still_turns=0
        return self.confirm('walk','靠近退房门','near' if y<140 or offset>68 else 'walk',(x,y))

    def reset_or_stop(self,now):
        """The door icon stayed unrecognized after a bounded sweep. Re-anchor
        from the room start with the game's own position reset instead of
        idling until the outer deadline."""
        if self.resets>=self.MAX_RESETS:
            self.last=None
            return self.stop('退房门连续定位失败，已停止自动重置，请手动核对')
        self.reset_state='arm'
        self.reset_attempts=0
        self.reset_at=now
        self.scan_view=self.scan_watch=None
        self.scan_steps=self.still_scans=0
        self.scanned=False
        self.idle_since=None
        self.last=('reset_menu',(640,360))
        return Seen(CHECKOUT_RESET_LABEL,'menu')

    def reset_ready(self,now):
        """Fresh exit-door search after a native reset, without stale counters."""
        self.reset_state=''
        self.resets+=1
        self.deadline=now+90
        self.until=now+1.0
        # The native reset puts the character back at the stay entrance.
        # Never carry the failed sweep, step or idle timers into the new
        # observation: a stale idle_since otherwise re-enters reset_or_stop
        # on the very next frame before the restored hall can be read.
        self.idle_since=None
        self.steps=self.turns=self.backs=0
        self.strafes=0
        self.strafe_best=None
        self.strafe_credit=0
        self.strafe_samples=[]
        self.clear_steps=0
        self.still_turns=0
        self.align_origin=None
        self.scan_view=self.scan_watch=None
        self.scan_steps=self.still_scans=0
        self.scanned=False
        self.last=None
        return Seen(PREFIX+'位置已重置，重新寻找退房门')

    def reset_observe(self,v,img,now):
        if now-self.reset_at>=25:
            paused=v is not None and any(
                t=='暂停中' and abs(x-90)<30 and abs(y-45)<20
                for t,x,y in v.words(img,0,0,420,120,.78,2))
            if paused:
                # The reset button can stay illegible or the click can be
                # missed. Re-verify and click again; never leave checkout.
                self.reset_state='verify'
                self.reset_click=None
                self.reset_at=now
                return Seen(PREFIX+'等待核对脱离卡死，重新定位房门')
            if self.reset_state=='wait':
                # The countdown may have passed unseen. The stay is still
                # active, so continue the exit-door search from the start.
                return self.reset_ready(now)
            # The menu key was not delivered or its page closed early. Ask
            # again instead of stopping the checkout with a manual prompt.
            self.reset_or_stop(now)
            return Seen(CHECKOUT_RESET_LABEL,'menu')
        if self.reset_state=='arm':
            # record() moves a sent menu command to verify. An armed,
            # undelivered proposal (e.g. stale OCR) should not spend 25 s
            # waiting for a page that never opened. Only retry from the
            # complete final objective, never from a menu or countdown.
            if (self.last==('reset_menu',(640,360)) and self.phase=='finish'
                    and self.reset_attempts<2 and now-self.reset_at>=1.2 and v is not None):
                if any(t=='暂停中' for t,_,_ in v.words(img,0,0,420,120,.78,2)):
                    self.last=None
                    self.reset_state='verify'
                    self.reset_click=None
                    self.reset_at=now
                    return Seen(PREFIX+'等待核对脱离卡死，重新定位房门')
                if (room_fraction(v,img) in ('8/8','12/12') and finish_objective(v,img)
                        and not reset_message(v,img)):
                    self.reset_attempts+=1
                    self.reset_at=now
                    return Seen(CHECKOUT_RESET_LABEL,'menu')
            if self.last is None and now-self.reset_at>=.4:
                self.reset_state='verify'
            return Seen(PREFIX+'等待暂停菜单打开')
        if self.reset_state=='verify':
            if not any(t=='暂停中' and abs(x-90)<30 and abs(y-45)<20
                       for t,x,y in v.words(img,0,0,420,120,.78,2)):
                self.last=None
                return Seen(PREFIX+'等待暂停菜单出现')
            button=unstuck_button(v,img)
            if not button:
                self.last=None
                return Seen(PREFIX+'等待脱离卡死按钮清晰')
            old,self.reset_click=self.reset_click,button
            self.last=None
            if old and max(abs(a-b) for a,b in zip(old,button))<=6:
                self.last=('reset_click',button)
                return Seen(PREFIX+'脱离卡死，重置位置','click',tuple(2*n for n in button))
            return Seen(PREFIX+'核对脱离卡死，重置位置')
        # Wait for the teleport countdown, then resume the door search from
        # the reset position with a fresh deadline.
        if reset_message(v,img):
            self.last=None
            return Seen(PREFIX+'等待位置重置完成，倒计时期间保持静止')
        if any(t=='暂停中' for t,_,_ in v.words(img,0,0,420,120,.78,2)):
            self.last=None
            return Seen(PREFIX+'等待暂停菜单关闭')
        return self.reset_ready(now)

    def observe(self,v,img,stage,now):
        from daily_vision import navigation
        if now>=self.deadline:return self.stop('未确认退房进度，请手动检查',retry_kind='checkout_wait')
        if now<self.until or v is None:return Seen(PREFIX+'等待退房画面更新')
        if self.reset_state:return self.reset_observe(v,img,now)
        if self.phase=='finish' and stage=='finish':
            self.idle_since=None
            return self.approach(v,img,now)
        if self.phase=='finish' and not stage:
            # A turned-away camera drops the hall objective below its OCR
            # gate for seconds while the door search continues. Only a
            # sustained loss re-anchors from the room start; a brief
            # transition or a loading screen keeps waiting.
            if self.idle_since is None:self.idle_since=now
            if now-self.idle_since>=6.:return self.reset_or_stop(now)
        elif self.idle_since is not None:
            self.idle_since=None
        if self.phase!='return' and (self.phase=='result' or stage=='result'):
            buttons=v.words(img,440,630,865,690,.75,2)
            def button(name,cx):
                return any(t==name and abs(x-cx)<36 and abs(y-659)<15 for t,x,y in buttons)
            if button('退出',530) and button('重新挑战',751):
                return self.confirm('exit','退出结算','click',(530,659))
            if (not stage and self.phase=='result' and 'door' in self.sent
                    and 'exit' not in self.sent and first_clear_notice(v,img,buttons)):
                return self.confirm('first_clear','关闭通关提示','click',(640,660))
        if self.phase=='return':
            if any(t=='点击空白区域关闭' for t,_,_ in v.words(img,515,632,765,688,.8,2)):
                return self.confirm('dismiss','关闭通关提示','click',(640,660))
            title=header(v,img)
            if any(t in TIERS for t in title):
                return self.confirm('tier','返回旅馆大厅','click',(1236,41))
            if title==['希尔伯特旅馆']:
                return self.confirm('hall','返回大世界','click',(1236,41))
        if not stage and navigation(img)=='world':
            return self.confirm('world','大世界','',(0,0))
        self.last=None
        return Seen(PREFIX+'等待退房结算或返回大世界')


_OBSERVE_CONTINUE=object()


class Hotel:
    def __init__(self,chest=None,checkout=None):
        self.name = '希尔伯特旅馆'
        self.foreground=False
        self.slow_ema=0.
        self.timer=HotelTimer(T)
        self.menu_history=ClickHistory()
        self.ui_step=''
        self.next_defeat_check=0.
        self.defeat_hits=0
        self.defeat_retries=0
        self.reset_shop()
        self.chest=chest or Chest()
        self.verified_until=-100.
        self.crossed_until=-100.
        self.crossed_sample=None
        self.named_proof=None
        self.start_sample=self.fight_room=None
        self.capture_sample=None
        self.started=False
        self.path=Approach()
        self.until=0.
        self.count=None
        self.next_count=None
        self.hp_samples=[]
        self.boss_low=None
        self.kind=''
        self.battle_reset_pending=False
        self.changed=0.
        self.last_valid=-100.
        self.route=Route()
        self.phone=PhoneEvent()
        self.entry=Entry()
        self.checkout=checkout or Checkout()
        self.sprint=self.checkout.sprint or Sprint()
        if self.sprint.phase!='idle':
            # A timeout may already have halted the previous controller with
            # a pending soft retry. A new controller cannot resume that stay.
            self.sprint.revoke('速刷期间窗口或任务已重建，请重新核对进度')
        self.recovery=self.checkout.recovery
        self.pause_view=None
        self.start_at=-100.
        self.start_attempts=0
        self.stage=''
        self.session_seen=False
        self.attack_blocked=False
        self.last_retry=-100.
        self.wave_steps=0
        self.last_step=-100.
        self.hp_read_at=-100.
        self.reward_page=False
        self.bill=None
        self.stay_checkpoint=False
        self.saved_floor=0
        self.floor_candidate=None
        self.nav_active_at=-100.
        self.dark_since=None
        self.dark_armed=False
        self.pause_resume_until=0.
        self.pause_resume_hits=0
        self.interrupt()

    def settings(self,cfg):
        if cfg.get('hotel_mode','full')=='full':return cfg
        return dict(cfg,hotel_claim=False,hotel_budget=0,hotel_double=False,hotel_drops='',
                    hotel_level=self.sprint.tier or cfg.get('hotel_level',''),
                    queue_resume_stay=bool(cfg.get('queue_resume_stay') and not self.sprint.done))

    def prepare_stay(self):
        # A receipt starts a new navigation and battle history. Keep the worker's
        # shared checkout, chest, capture mode and cumulative sprint limits.
        self.interrupt()
        route=Route()
        route.background,route.client_size=self.route.background,self.route.client_size
        route.window=self.route.window
        self.route=route
        self.menu_history.reset()
        self.path=Approach()
        self.phone=PhoneEvent()
        self.entry=Entry(self.sprint)
        self.recovery=self.checkout.recovery=DoorRecovery()
        self.chest.reset_room()
        self.session_seen=self.started=False
        self.start_attempts=self.wave_steps=self.saved_floor=0
        self.defeat_hits=self.defeat_retries=0
        self.reset_shop()
        self.named_proof=None
        self.count=self.next_count=self.boss_low=self.capture_sample=self.crossed_sample=None
        self.kind=''
        self.hp_samples.clear()
        self.verified_until=self.crossed_until=self.last_valid=self.start_at=self.until=-100.
        self.sprint.need_reset=False

    def budget_config(self,cfg,ledger):
        # A recovered task has a fresh Chest. Cap just this observation,
        # accounting for overlapping in-memory and on-disk charges once.
        if self.stay_checkpoint or ledger.stay_started:
            cfg=dict(cfg,queue_resume_stay=True)
        cap=cfg.get('hotel_budget',60)
        if not cfg.get('hotel_claim') or type(cap)!=int or not 0<=cap<=240:return cfg
        previous=max(0,ledger.spent('energy')-self.chest.spent)
        return dict(cfg,hotel_budget=max(0,cap-previous)) if previous else cfg

    def checkpoint_entry(self,ledger,seen):
        entry=self.entry.word in ENTRY and seen.label==PREFIX+self.entry.word
        renew=self.recovery.phase and self.recovery.last and self.recovery.last[0]=='renew'
        if not self.stay_checkpoint and seen.action=='click' and (entry or renew):
            ledger.checkpoint(STAY_STARTED)
            self.stay_checkpoint=True

    def sync_ledger(self,ledger,seen):
        """Reconcile only a receipt witnessed by the controller that paid."""
        if self.bill is not None:
            owner,fee=self.bill
            if (owner is not ledger or ledger.pending!=('energy',fee)
                    or self.stage!='chest' or self.chest.phase!='pay'):
                raise RuntimeError('未确认获得住宿激励，请核对精力账单')
            if self.chest.receipt(seen):
                ledger.commit('energy',fee)
                self.bill=None
            return
        if ledger.pending is not None:
            raise RuntimeError('住宿激励有待核实的账单，请先核对精力')
        # Reuse existing room reads. No extra OCR during a fight and no disk
        # writes for repeated navigation or after saving and re-entering.
        floor=None
        if self.stage=='chest' and self.chest.floor:
            floor=int(self.chest.floor.split('/')[0])
        elif self.stage in ('doors','shop_exit'):
            floor=getattr(self.route,'observed_floor',None)
        elif self.stage=='phone':floor=self.phone.floor
        if floor and floor==self.floor_candidate and floor>self.saved_floor:
            ledger.checkpoint(f'已确认旅馆第 {floor} 间')
            self.saved_floor=floor
        self.floor_candidate=floor

    def reserve_payment(self,ledger,seen):
        if self.stage!='chest':return False
        fee=self.chest.payment(seen)
        if not fee:return False
        if self.bill is not None or ledger.pending is not None:
            raise RuntimeError('住宿激励账单尚未核实，已停止重复领取')
        ledger.reserve('energy',fee)
        self.bill=ledger,fee
        return True

    def interrupt(self,*,slow_frame=False,keep_scan=False):
        self.named_proof=self.start_sample=None
        # A loading gap may span several seconds after a delivered F. Drop
        # pending input on any gap, and the room itself on a real interrupt.
        if not slow_frame:self.forget_fight_room()
        self.timer.reset()
        self.shop_last=self.shop_ready=None
        if self.shop_order is not None and not (slow_frame and self.shop_confirmed):
            # A slow frame after the debit may only wait for the existing
            # receipt. Drop both observations, keep the original deadline.
            # An unconfirmed debit or a real focus/capture interruption
            # always expires the order, even if a matching screen returns.
            self.shop_deadline=0.
        self.sprint.interrupt()
        self.ui_step=''
        self.last_warning=-100.
        self.floor_candidate=None
        self.route.interrupt()
        if slow_frame and not self.recovery.phase and self.recovery.since is not None:
            # Drop pending inputs, but don't give a slow OCR loop a new
            # deadline on every frame. watch() rechecks objective and floor.
            self.recovery.last=self.recovery.candidate=None
        else:self.recovery.interrupt()
        self.phone.pending=None
        self.phone.target=None
        self.checkout.last=None
        self.checkout.strafe_samples.clear()
        self.checkout.align_origin=None
        self.checkout.still_turns=0
        if not keep_scan:self.checkout.scan_watch=None
        self.chest.interrupt(keep_scan=keep_scan)
        self.entry.interrupt()
        self.stage=''
        self.hits=self.start_hits=self.result_hits=0
        self.path.interrupt()
        self.pause_resume_hits=0
        self.last_frame=self.read_at=-100.
        self.current=None
        self.recheck_count=None

    @property
    def manual_finish(self):
        return self.result_hits>=2 and not self.checkout.phase

    def retry_reason(self,seen,now):
        """Only request a soft pause. An action is never carried across it."""
        if self.bill is not None or seen.action or self.manual_finish:return ''
        if self.reward_page:
            return getattr(self.chest,'retry_kind','') if self.stage=='chest' else ''
        for item in (self.sprint,self.recovery,self.checkout,self.entry):
            if item.halted:return item.retry_kind
        if self.stage=='start' and self.started and now-self.start_at>=3 and self.start_attempts>=2:
            return 'start'
        if self.stage=='approach' and (self.path.steps>=16 or self.path.stalled>=3 or
                self.started and now-self.start_at>=3):
            return 'approach'
        if self.stage=='event' and (self.phone.steps>=15 or self.phone.presses>=2):
            return 'phone'
        if self.stage=='card_notice' and self.route.notices>=3:return 'notice'
        if self.stage in ('cards','recast','gift','souvenir'):
            if max(self.route.card_clicks,self.route.card_rounds)>=CARD_ROUNDS:return 'pick'
            if self.route.waiting and now-self.route.wait_since>=WAIT_TIMEOUT:return 'card_wait'
        return ''

    def resume_stage(self,reason,now):
        """Keep ownership, verified payments and one-shot history across a pause."""
        self.interrupt()
        self.reward_page=False
        if reason=='chest_path':
            self.chest.resume_path()
        if reason in ('recovery','route','weekly_overlay'):
            r=self.recovery
            r.retry_kind=''
            r.halted=False
            r.candidate=None
            if reason=='route':
                # The pause can clear the active floor before the next scan.
                # Preserve just the independently verified fraction if recovery
                # agrees, never a stale camera, shop, vendor or movement vote.
                old=self.route
                self.route=old.renewed()
                if (old.floor is None and old.total is None and old.marker_room is None
                        and old.confirmed_room and old.confirmed_room==(r.floor,r.total_rooms)
                        and r.total_rooms in (8,12) and r.floor and 1<=r.floor<=r.total_rooms):
                    self.route.confirmed_room=old.confirmed_room
            else:
                r.deadline=now+(20 if r.phase=='pause' else 60)
                if reason=='weekly_overlay':r.weekly_closed=False
        if reason in ('checkout_wait','checkout_path','menu') and self.checkout.halted:
            c=self.checkout
            c.halted=False
            c.retry_kind=''
            c.deadline=now+(90 if c.phase=='finish' else 25)
            if reason=='checkout_path':
                c.steps=c.turns=c.backs=c.strafes=c.scan_steps=c.still_scans=0
                c.strafe_best=None
                c.strafe_credit=0
                c.scan_view=None
                c.scanned=False
        if reason in ('sprint_timeout','menu') and self.sprint.halted and self.sprint.retry_kind==reason:
            s=self.sprint
            s.halted=False
            s.retry_kind=''
            s.last_message=''
            # Keep the exact phase. Never re-register, re-confirm checkout or
            # issue a second gift while receipt verification is outstanding.
            if reason=='sprint_timeout':
                s.set_timeout(now,{'entry':100,'room':1200}.get(s.phase,30))
        if reason=='menu':self.menu_history.reset()
        if reason=='enter_wait':
            self.entry.at=now
        elif reason=='tab':
            self.entry.sent.discard(self.entry.word)
        elif reason in ('approach','start'):
            self.path=Approach()
            self.started=False
            self.start_at=-100.
            self.start_attempts=0
        elif reason=='phone':
            self.phone.steps=self.phone.presses=0
        elif reason=='notice':
            self.route.notices=0
        elif reason=='pick':
            self.route.card_rounds=self.route.card_clicks=0
        # All action paths must acquire another pair of fresh frames.
        self.last_frame=now

    def retry_hold(self,now):
        # A held button can be lost across a room load or a stagger. Only
        # re-arm on a fresh timed battle with a confirmed count or boss HP.
        if self.attack_blocked or self.last_valid!=now or now-max(self.changed,self.last_retry,self.last_step)<8:
            return False
        if self.kind=='boss':
            if not self.boss_low or self.hp_read_at!=now:return False
        elif (self.kind!='normal' or not self.count or self.current!=self.count
                or self.count[0]>=self.count[1]):
            return False
        self.last_retry=now
        return True

    def wave_step(self,cfg,now):
        # No kill alone does not imply a corner. Only try a short strafe
        # after a recent enemy cue and two fresh, matching multi-enemy reads.
        if not (cfg.get('hotel_start') and cfg.get('hotel_route')
                and self.wave_steps<2 and self.hits>=2 and self.current==self.count
                and now-self.changed>=16 and now-self.last_step>=12
                and self.last_warning>max(self.changed,self.last_step)
                and .8<=now-self.last_warning<=8 and now>=self.until):
            return ''
        # Consume the attempt even if a stale frame or user input prevents
        # dispatch. Do not repeat a movement on the next video frame.
        move=('left','right')[self.wave_steps]
        self.wave_steps+=1
        self.last_step=now
        return move

    def battle_obscured(self,now):
        # A combat HUD can be briefly covered while the room HUD stays visible.
        # Keep the verified battle state instead of treating the frame as a
        # room transition and starting a door search.
        return (bool(self.kind) and self.last_valid>0
                and self.verified_until>=self.last_valid
                and now-self.last_valid<=1.0
                and not (self.count and self.count[0]>=self.count[1]))

    def track_health(self,hp,now):
        # A damage flash can hide part of the white bar. Confirm a decrease
        # across several readings before resetting the progress timer.
        if not hp:return
        self.hp_samples=(self.hp_samples+[hp])[-5:]
        if len(self.hp_samples)<5:return
        stable=max(self.hp_samples)
        if self.boss_low is None or stable<self.boss_low:
            self.boss_low=stable
            self.changed=now

    def reset_shop(self):
        # Only a new stay resets the cap. A dimmed modal, brief OCR miss or
        # transition back to the same room must never reset it.
        self.shop_buys=0
        self.shop_bought_keys=()
        self.shop_order=self.shop_last=self.shop_ready=None
        self.shop_recast_key=''
        self.shop_recast_notice=False
        self.shop_confirmed=self.shop_exited=self.shop_visited=self.shop_notice_sent=self.shop_bonus_sent=False
        self.shop_until=self.shop_deadline=0.

    @property
    def shop_pending_key(self):
        return self.shop_order.item_key if self.shop_order else ''

    @staticmethod
    def shop_enabled(cfg):
        return all(cfg.get(k) is True for k in ('hotel','hotel_start','hotel_route','hotel_auto_shop'))

    def shop_plan(self,img,g,v,cfg):
        stage=room(g)
        if stage=='buy' and not self.shop_visited and not self.shop_order and self.shop_buys<MAX_SHOP_BUYS:
            if ((interaction_label()=='F' and score(g,'key')>.82 or interaction_badge(img,v))
                    and vendor_prompt(g,v,img)):
                return ShopAction('enter',None,'补给商店 · 进入商店')
            return None
        if stage!='shop':
            if self.shop_order and self.shop_confirmed and self.shop_notice_sent and self.shop_bonus_sent:
                if stage=='recast' and not self.shop_recast_key:
                    return shop_recast(v,img,g,self.shop_order)
                if not stage and self.shop_recast_key and not self.shop_recast_notice:
                    from dataclasses import replace
                    target=replace(self.shop_order,item_key=self.shop_recast_key)
                    after=shop_notice(v,img,target)
                    if after:
                        return replace(after,kind='recast_notice',label='补给商店 · 关闭重塑结果')
            if not stage and self.shop_order and self.shop_confirmed and not self.shop_bonus_sent:
                return shop_notice(v,img,self.shop_order,bonus=self.shop_notice_sent)
            return None
        rows=v.words(img,15,25,1268,700,.78,1.)
        return plan_shop_action(rows,bought=self.shop_buys,policy=cfg.get('hotel_card_policy','balanced'),
                                bought_keys=self.shop_bought_keys,build=self.route.build,
                                pending=self.shop_order,confirmed=self.shop_confirmed,g=g)

    def shop_still_valid(self,img,v,seen,cfg,now):
        if (not self.shop_enabled(cfg) or self.shop_exited or not self.shop_ready
                or self.shop_ready[1]!=seen or self.stage!='shop' or img is None or v is None
                or now>=self.shop_deadline):
            return False
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        expected=self.shop_ready[0]
        return (expected.matches(self.shop_plan(img,g,v,cfg)) and
                (expected.kind!='confirm' or amounts_still_valid(v,img,expected)))

    def shop_unsent(self, seen, attempt, now):
        """Discard both observations after a proven no-press, never renew the order."""
        if (self.stage!='shop' or not self.shop_ready or self.shop_ready[1]!=seen
                or self.shop_ready[0].kind!='confirm' or self.shop_confirmed
                or not self.shop_order or not self.last_frame<=now<self.shop_deadline
                or attempt.pressed is not False or attempt.switched):
            return False
        # The cursor wait and final OCR may span the frame-gap watchdog. Start
        # observation timing again, with no click authorised. The original
        # item, slot, price, balance and absolute timeout remain mandatory.
        self.shop_last=self.shop_ready=None
        self.last_frame=now
        return True

    def observe_shop(self,img,g,v,cfg,now):
        self.route.interrupt()
        self.route.cancel_vendor_search()
        if now<self.shop_until or (self.shop_exited and now<self.shop_deadline):
            return Seen(PREFIX+'补给商店 · 等待界面更新')
        if self.shop_exited:
            return self.checkout.stop('补给商店 · 未确认退出，请手动核对')
        if not self.shop_deadline:self.shop_deadline=now+8.
        if now>=self.shop_deadline:
            return self.checkout.stop('补给商店 · 未确认商品或购买结果，请手动核对')
        action=self.shop_plan(img,g,v,cfg)
        old,self.shop_last=self.shop_last,action
        if not action:return Seen(PREFIX+'补给商店 · 等待界面更新')
        if action.kind=='wait':return Seen(PREFIX+action.label)
        if not action.matches(old):
            return Seen(PREFIX+'补给商店 · 复核商品和旅馆币')
        if action.kind=='receipt':
            self.shop_buys+=1
            self.shop_bought_keys=(*self.shop_bought_keys,action.item_key)
            self.shop_order=self.shop_last=None
            self.shop_confirmed=self.shop_notice_sent=self.shop_bonus_sent=False
            self.shop_recast_key=''
            self.shop_recast_notice=False
            self.shop_deadline=0.
            return Seen(PREFIX+action.label)
        if action.kind=='enter':
            seen=Seen(PREFIX+action.label,'F')
        elif action.kind=='exit':
            seen=Seen(PREFIX+action.label,'menu')
        else:
            seen=Seen(PREFIX+action.label,'click',(action.point[0]*2,action.point[1]*2))
        self.shop_ready=action,seen
        return seen

    def observe(self,img,battle,v,cfg,now):
        self.shop_ready=None
        self.ui_step=''
        seen=self._observe(img,battle,v,self.settings(cfg),now)
        if not seen.action:return seen
        if self.sprint.pending:self.ui_step=self.sprint.pending[0]
        elif seen.action=='click':
            if self.route.pending=='recast':self.ui_step='recast'
            elif self.checkout.phase:self.ui_step='checkout_'+self.checkout.phase
            elif self.stage=='card_notice':self.ui_step='card_notice'
        if self.ui_step:
            reason=self.menu_history.blocked(self.ui_step)
            if reason:
                trace_ui('hotel',self.ui_step,'blocked')
                self.ui_step=''
                return (self.sprint.stop(reason,retry_kind='menu') if self.sprint.phase!='idle'
                        else self.checkout.stop(reason,retry_kind='menu'))
        return seen

    def glass_reset(self,v,img,g,cfg):
        """Ask for the native in-room reset when a battle hourglass stalls."""
        if (v is None or not cfg.get('hotel_route') or self.recovery.phase
                or self.recovery.halted or self.route.inside_shop
                or self.route.vendor):
            return None
        known=None
        try:
            progress=floor_number(g,img,v,with_total=True)
        except Exception:
            progress=None
        if progress and progress[1] in (8,12) and 1<=progress[0]<=progress[1]:
            known=progress
        if not known and self.route.confirmed_room:
            known=self.route.confirmed_room
        if not known and self.recovery.floor and self.recovery.total_rooms:
            known=(self.recovery.floor,self.recovery.total_rooms)
        if not known or not (1<=known[0]<=known[1]):
            return None
        self.recovery.floor,self.recovery.total_rooms=known
        self.recovery.candidate=None
        self.recovery.expected=None
        self.recovery.context=None
        self.recovery.last=('pause',known[0])
        self.recovery.unstuck_allowed=True
        self.recovery.unstuck_permitted=True
        self.path.last=None
        self.route.interrupt()
        return Seen(GLASS_RESET_LABEL,'menu')

    @staticmethod
    def fight_context(cfg):
        if cfg.get('hotel') and cfg.get('hotel_start'):
            return (cfg.get('hotel_level'),cfg.get('hotel_difficulty'),
                    cfg.get('hotel_mode','full'),bool(cfg.get('hotel_route')))

    def forget_fight_room(self):
        if self.fight_room and self.kind=='boss':
            # Do not let the short HP-only bridge reuse a departed room.
            self.kind=''
            self.hits=0
            self.last_valid=-100.
            self.timer.reset()
        self.fight_room=None

    def observe_hourglass(self,g,img,v,cfg,now):
        # The door tracker can still say 11/12 at the last hourglass.
        # Require the live, complete fraction on both stable F prompts.
        context=self.fight_context(cfg)
        progress=floor_number(g,img,v,with_total=True) if context and v is not None else None
        previous=self.start_sample
        self.start_sample=None
        if progress:
            key=(progress,context)
            paired=bool(previous and previous[0]==key and self.start_hits>=2
                        and 0<now-previous[1]<=1.25)
            self.start_sample=(key,now,paired)
            if self.fight_room and self.fight_room!=key:self.forget_fight_room()

    def _observe(self,img,battle,v,cfg,now):
        g,slow,guard=self._observe_frame(img,battle,cfg,now)
        if guard is not None:return guard
        if self.fight_room and (self.fight_room[1]!=self.fight_context(cfg)
                or now>self.verified_until or now<self.start_at
                or (self.started and now-self.start_at>15)
                or self.shop_order is not None or self.recovery.phase or self.checkout.phase):
            self.forget_fight_room()
        if self.shop_order is not None:
            if (not self.shop_enabled(cfg) or battle or now>=self.shop_deadline):
                return self.checkout.stop('补给商店 · 未确认商品或购买结果，请手动核对')
            # While a purchase is unresolved, no other confirmation path,
            # combat fallback or menu automation can consume its dialog.
            if v is None:
                self.shop_last=None
                return Seen(PREFIX+'补给商店 · 等待界面更新')
            self.stage='shop'
            return self.observe_shop(img,g,v,cfg,now)
        sprint=self._observe_sprint(img,battle,v,cfg,now,g)
        if sprint is not _OBSERVE_CONTINUE:return sprint
        seen=self._observe_recovery_checkout(img,battle,v,cfg,now,g)
        if seen is not _OBSERVE_CONTINUE:return seen
        if battle:return self._observe_battle(img,battle,v,cfg,now,g)
        self.named_proof=None
        seen=self._observe_room(img,battle,v,cfg,now,g,slow)
        if self.stage!='start':self.start_sample=None
        if self.fight_room and (self.stage not in ('','approach','start')
                or self.defeat_hits or self.recovery.phase or self.checkout.phase):
            self.forget_fight_room()
        return seen

    def _observe_frame(self,img,battle,cfg,now):
        self.attack_blocked=True
        self.reward_page=False
        if img is None:
            self.interrupt()
            return None,None,Seen(PREFIX+'需要至少 1280 × 720 的游戏窗口')
        # Keep the first navigation observation until its matching frame.
        navigating=(not battle and not self.recovery.phase and
                    (self.stage in ('doors','shop_exit') or
                     (not self.stage and self.entry.target and self.entry.target[0] in ENTRY)))
        gap=now-self.last_frame
        slow=getattr(self,'external_slow',0.)
        if getattr(self,'foreground',False) and isinstance(gap,(int,float)) and 0<gap<=NAV_RECHECK_MAX:
            # One fast frame can make the next watchdog use too small a
            # budget while the rest of the pass is slow. Smooth the measured
            # frame interval so the search timeout reflects the real loop.
            self.slow_ema=gap if not getattr(self,'slow_ema',0.) else .7*self.slow_ema+.3*gap
            slow=max(slow,gap,self.slow_ema)
        if gap>(NAV_RECHECK_MAX if navigating else 1.25):
            # Slow samples can still prove a scan did nothing. Always drop
            # pending input and re-confirm any marker, prompt or fee.
            keep_scan=(gap<=NAV_RECHECK_MAX and not self.chest.phase and (
                self.stage=='chest' and self.chest.scan_watch is not None
                or self.checkout.phase=='finish' and self.checkout.scan_watch is not None))
            self.interrupt(slow_frame=True,keep_scan=keep_scan)
        self.last_frame=now
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        return g,slow,None

    def _observe_sprint(self,img,battle,v,cfg,now,g):
        if cfg.get('hotel_mode','full')!='full':
            self.checkout.sprint=self.sprint
            self.sprint.meter.observe(self.route.background,now)
            previous_claims=len(self.sprint.claimed)
            decision=self.sprint.poll(v,img,battle,cfg,now,recovery=self.recovery.phase)
            if len(self.sprint.claimed)>previous_claims:self.menu_history.reset()
            if self.sprint.need_reset:self.prepare_stay()
            if decision is not None:
                self.stage='sprint'
                self.entry.target=None
                return decision
            if self.sprint.phase=='entry':
                # Reading the hall score did not acquire a room. An OCR-only
                # objective, card or phone must never enter the takeover path
                # while we are still waiting for our own registration click.
                if (self.session_seen or self.entry.clicked or self.recovery.phase
                        or self.checkout.phase or self.chest.phase or self.bill is not None
                        or room_objective(g,v,img)):
                    return self.sprint.stop('检测到已有房间，速刷未接管')
                self.stage=''
                self.route.interrupt()
                self.entry.drops=''
                start=self.entry.observe(img,v,now,g,cfg)
                if self.entry.target and self.entry.target[0]=='登记入住':
                    self.sprint.meter.sample(v,img,'tier',now)
                return start
        elif self.sprint.phase!='idle':
            return self.sprint.stop('旅馆模式发生变化，请重新启动任务')
        return _OBSERVE_CONTINUE

    def _observe_recovery_checkout(self,img,battle,v,cfg,now,g):
        if battle:
            self.phone.pending=self.phone.target=None
        if self.recovery.phase:
            if battle:return self.recovery.stop('恢复期间出现战斗，请手动核对进度')
            if self.recovery.phase=='pause':
                # Both modes can use the native reset. Never combine menu
                # observations across an Alt+Tab or a client layout change.
                view=self.route.window,self.route.client_size,self.route.background
                if view!=self.pause_view:
                    self.recovery.last=None
                    self.pause_view=view
            stage=room_objective(g,v,img)
            # A returned room can already be waiting at the exit. Use the
            # same text verification as the normal post-battle route.
            if (self.recovery.phase in ('renew','unstuck') and stage in ('lobby','buy','')
                    and (stage or score(g,'level')>.76) and not timed_battle(g)
                    and door_objective(v,img,g)):
                stage='doors'
            reset_view=self.recovery.phase=='unstuck'
            seen=self.recovery.observe(v,img,g,stage,now)
            if not self.recovery.phase:
                # Saving and renewing returns to the same build.
                if self.chest.floor and not self.chest.phase:
                    # Loading the saved room is not time spent walking to its chest.
                    self.chest.reset_room()
                self.route=self.route.renewed(reset=reset_view)
                if reset_view and self.recovery.floor and self.recovery.total_rooms:
                    # The reset completion just verified this floor on the room
                    # HUD. Seed it so a stale pre-battle room number cannot make
                    # the fresh route think it just crossed a door.
                    self.route.confirmed_room=(self.recovery.floor,self.recovery.total_rooms)
                self.path=Approach()
                self.started=False
                self.start_attempts=self.start_hits=0
                self.session_seen=True
            return seen
        if battle or self.checkout.phase:
            self.entry.retry.cancel()
            self.recovery.interrupt()
        if self.checkout.phase:
            if battle:return self.checkout.stop('退房期间检测到战斗，请手动检查')
            stage=room(g)
            if at_checkout(stage,g,v,img):stage='finish'
            if not stage and panel(v,img):
                return self.checkout.stop('退房期间出现住宿激励页，未领取')
            self.checkout.background=self.route.background
            return self.checkout.observe(v,img,stage,now)
        return _OBSERVE_CONTINUE

    def _observe_room(self,img,battle,v,cfg,now,g,slow):
        self.last_warning=-100.
        raw_room=room(g)
        if (raw_room=='lobby' and self.stage=='doors' and cfg.get('hotel_route')
                and not timed_battle(g) and score(g,'level')>.70
                and score(g,'progress')>.70 and score(g,'doors')>=.40):
            # Already navigating doors and the room HUD still proves the
            # room. Skip the full objective/event OCR that would only
            # re-open the same score fallback on every frame.
            stage='doors'
        else:
            stage=room_objective(g,v,img) if cfg.get('hotel_start') else raw_room
        timed_now=timed_battle(g)
        if timed_now:
            # A battle HUD can still be confirmed after guard's own
            # battle tuple flickers off. Do not count that as an empty
            # (dark) room waiting for the pause menu.
            self.dark_since=None
            self.dark_armed=False
        # Controlled save/renew is handled above. A missing HUD alone
        # isn't a lost stay, but a verified hall or saved room is.
        if not stage and self.sprint.phase=='room':
            conflict=self.sprint.conflicting_stay(v,img)
            if conflict:return conflict
        if not stage and now>=self.next_defeat_check and cfg.get('hotel_route'):
            self.next_defeat_check=now+1.
            if defeat_page(v,img):
                if (cfg.get('hotel_retry_defeat') and cfg.get('hotel_mode','full')=='full'
                        and self.defeat_retries<2):
                    self.defeat_hits+=1
                    self.route.interrupt()
                    if self.defeat_hits<2:
                        return Seen(PREFIX+'检测到战斗失败，复核后重新挑战')
                    return Seen(PREFIX+f'战斗失败，自动重新挑战 ({self.defeat_retries+1}/2)','click',(1618,1318))
                return self.checkout.stop('战斗失败，已停止，未结算。请手动选择是否重新挑战')
            self.defeat_hits=0
        elif stage:
            self.defeat_hits=0
        if stage not in ('doors','lobby','buy',''):self.recovery.interrupt()
        from daily_vision import has,prompt
        if has(g,'reward') and has(g,'collect'):
            self.interrupt()
            self.reward_page=True
            return Seen(PREFIX+'奖励领取页，已暂停，请手动处理')
        if at_checkout(stage,g,v,img):
            stage='finish'
        if stage!='event':self.phone.target=None
        if (stage in ('lobby','') and cfg.get('hotel_route') and cfg.get('hotel_start')
                and cfg.get('hotel') and (stage or self.session_seen or
                (score(g,'progress')<.3 and score(g,'exit')<.3 and
                 (self.phone.phone_crest(img,g) or self.phone.guest_dialogue(img,v))))
                and not self.chest.phase):
            event=self.phone.observe(img,g,v,now)
            if event:
                self.recovery.interrupt()
                self.session_seen=True
                self.stage='phone'
                self.start_hits=self.result_hits=0
                self.path.interrupt()
                self.route.interrupt()
                return event
        else:self.phone.pending=None
        if (stage not in ('result','finish','cards','recast','gift','souvenir','shop','card_notice')
                and (self.battle_obscured(now) or (self.timer.protects(now,kind=self.kind)
                     and not (self.count and self.count[0]>=self.count[1])))):
            self.recheck_count=None
            self.route.interrupt()
            return Seen(PREFIX+'战斗画面被遮挡，等待恢复')
        if stage:self.timer.reset()
        self.recheck_count=None
        if stage in ('lobby','buy') and cfg.get('hotel_route') and (
                score(g,'doors')>.74 or door_objective(v,img,g)):
            stage='shop_exit' if stage=='buy' else 'doors'
        # A bright lamp or the healing-table prompt can hide the door
        # objective text for one or two frames while the room HUD and
        # the previous verified door screen are still intact. Do not drop
        # a live navigation into an idle "wait for room interaction".
        # A new floor keeps both room anchors. A nearly absent door
        # caption means that the fight/event objective must be read again.
        if (stage=='lobby' and cfg.get('hotel_route') and not timed_battle(g)
                and score(g,'level')>.70 and score(g,'progress')>.70 and score(g,'doors')>=.40):
            stage='doors'
        if not stage and cfg.get('hotel_route') and score(g,'level')>.76 and door_objective(v,img,g):
            stage='doors'
        if (not stage and cfg.get('hotel_start') and self.session_seen
                and not timed_battle(g) and g[130:540:8,120:1160:8].max()>20
                and score(g,'progress')>.60 and score(g,'level')>.60
                and score(g,'start_goal')>.62):
            # The hourglass/elite caption can be OCR-garbled (e.g.
            # 与标交互后开启战斗) while the room HUD and target icon still
            # prove the approach screen. Do not stall in the boss room.
            stage='approach'
        if stage not in ('doors','shop_exit'):self.recovery.interrupt()
        # A chest can replace the door objective text while keeping the
        # room HUD in the lobby state. Let the bounded chest state machine
        # verify the page instead of leaving both door and chest idle.
        chest_stage='doors' if stage=='lobby' else stage
        chest=self.chest.observe(v,img,g,chest_stage,cfg,now)
        if chest:
            # Losing the reward marker after combat must not bypass the
            # door watchdog. Never save on a bill, a final room or a debit.
            if (stage=='doors' and self.route.background and not self.chest.phase
                    and self.chest.floor and not self.chest.final_room and self.chest.turns>=2 and v is not None
                    and self.chest.searching and not timed_battle(g)):
                floor=int(self.chest.floor.split('/')[0])
                recovery=self.recovery.watch(floor,score(g,'doors')>.80 or door_objective(v,img,g),
                    now,total_rooms=int(self.chest.floor.split('/')[1]) if '/' in self.chest.floor else None,
                    reader=v,img=img,entry=self.entry.setup.context if self.entry.clicked else None,
                    slow=slow)
                if recovery:return recovery
            elif not chest.label.endswith('等待画面更新'):
                self.recovery.interrupt()
            self.session_seen=True
            self.stage='chest'
            self.result_hits=self.start_hits=0
            self.reward_page=self.chest.halt
            self.route.interrupt()
            self.entry.interrupt()
            return chest
        if stage not in ('doors','buy','finish','shop_exit') and prompt(img,'take',v):
            self.interrupt()
            return Seen(PREFIX+'跳过体力奖励，等待选门目标')
        if not stage and cfg.get('hotel_route'):
            title=selecting(v,img)
            if title:stage=CARD_TITLES[title]
            elif card_notice(v,img):stage='card_notice'
            elif self.session_seen:stage=obscured_cards(v,img,g)
        # The 3/3 bonus keeps the selection title but has no selectable
        # card or confirmation key. The blank-area hint takes precedence.
        if stage in ('cards','gift','souvenir') and cfg.get('hotel_route') and close_hint(v,img):
            stage='card_notice'
        if self.sprint.phase=='room':
            decision=self.sprint.before_route(v,img,stage,now)
            if decision is not None:
                self.stage='sprint'
                self.route.interrupt()
                self.recovery.interrupt()
                return decision
        if stage!=self.stage:self.result_hits=0
        self.stage=stage
        if stage:
            # A readable HUD is itself navigation evidence. Reset the
            # dark-HUD stall watch so a brief transition never arms it.
            self.nav_active_at=now
            self.dark_since=None
            self.dark_armed=False
        elif self.dark_since is None:
            self.dark_since=now
        # After a cleared room fight, use the game's own position reset
        # once before searching for the next door. This returns the
        # character to the room's door start with a clean camera instead
        # of hunting a lost crest from wherever combat left us.
        if stage=='doors' and self.battle_reset_pending and not timed_battle(g) and v is not None:
            current=floor_number(g,img,v,with_total=True)
            if current and current[0]>=current[1]:
                self.battle_reset_pending=False
            elif (current and current[0]<current[1] and self.session_seen
                    and not self.recovery.phase and not self.checkout.phase
                    and not self.chest.phase and current[0]>=1):
                self.battle_reset_pending=False
                self.route.interrupt()
                self.recovery.floor,self.recovery.total_rooms=current
                self.recovery.candidate=None
                self.recovery.expected=None
                self.recovery.context=None
                self.recovery.last=('pause',current[0])
                # Keep the pause-key protocol separate from the user-facing reason.
                self.recovery.pause_message=PREFIX+'战后重新定位房门，打开暂停菜单'
                self.recovery.unstuck_allowed=True
                self.recovery.unstuck_permitted=True
                return Seen(PAUSE_LABEL,'menu')
        if stage:
            self.entry.target=None
            self.entry.retry.cancel()
            self.session_seen=True
            self.crossed_until=-100.
            self.crossed_sample=None
        if stage in ('cards','recast','gift','souvenir','shop','doors','shop_exit','result','buy'):
            self.started=False
            self.start_attempts=0
            self.path=Approach()
        self.result_hits=self.result_hits+1 if stage in ('result','finish') else 0
        self.hits=0
        self.current=None
        self.start_hits=self.start_hits+1 if stage=='start' else 0
        if stage=='start':self.observe_hourglass(g,img,v,cfg,now)
        if stage!='approach':self.path.interrupt()
        if stage in ('result','finish'):
            self.battle_reset_pending=False
            self.verified_until=-100.
            self.route.interrupt()
            if all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route','hotel_return')):
                if self.result_hits>=2:return self.checkout.begin(stage,now)
                return Seen(PREFIX+'核对通关进度')
            return Seen(PREFIX+MENU[stage])
        elif stage in ('start','approach','lobby','doors','buy','shop_exit'):
            self.verified_until=now+15
        if (stage and self.kind and self.kind!='boss' and self.session_seen
                and stage not in ('result','finish')
                and (stage in ('cards','recast','gift','souvenir','card_notice')
                     or not timed_battle(g))):
            # Consumed at the next door screen, using that screen's own
            # floor reading (route.confirmed_room can still name the
            # previous room right after a battle).
            self.battle_reset_pending=True
        if stage:
            self.kind=''
            self.capture_sample=None
            self.count=None
            self.read_at=-100.
        if cfg.get('hotel') and cfg.get('hotel_start') and cfg.get('hotel_route') and not stage and not self.session_seen:
            self.route.interrupt()
            self.entry.drops=cfg.get('hotel_drops','') if offer(cfg,0,240) else ''
            start=self.entry.observe(img,v,now,g,cfg)
            if start:return start
        if stage in ('approach','start'):
            self.shop_visited=False
        if stage in ('buy','shop_exit') and now<self.shop_until:
            return Seen(PREFIX+'补给商店 · 等待界面更新')
        if (stage in ('buy','shop_exit') and self.shop_enabled(cfg) and v is not None
                and not self.shop_visited and self.shop_buys<MAX_SHOP_BUYS):
            self.stage='shop'
            return self.observe_shop(img,g,v,cfg,now)
        if stage!='shop' or not self.shop_enabled(cfg):
            self.shop_last=None
            if stage:
                self.shop_deadline=0.
                if stage!='shop':self.shop_exited=False
        if cfg.get('hotel_route') and cfg.get('hotel_start') and cfg.get('hotel'):
            if stage=='event':
                self.route.interrupt()
                return self.phone.approach(img,g,v,now,score(g,'key'),background=self.route.background)
            if stage=='shop' and self.shop_enabled(cfg) and v is not None:
                self.shop_visited=True
                return self.observe_shop(img,g,v,cfg,now)
            self.route.click_ms=cfg.get('hotel_click_ms',100)
            self.route.grapple_enabled=bool(cfg.get('hotel_grapple') and cfg.get('hotel_start') and interaction_label()=='F')
            self.route.card_policy=cfg.get('hotel_card_policy','balanced')
            self.route.free_refresh_enabled=cfg.get('hotel_free_refresh') is True
            # Background-only clerk lookup in newly confirmed 4/8, 4/12 or 10/12
            # shop rooms, using the same auto-shop/visited/buy-cap gates.
            self.route.vendor_search_enabled=bool(
                self.shop_enabled(cfg) and not self.shop_visited
                and self.shop_buys<MAX_SHOP_BUYS)
            route=self.route.observe(img,g,stage,now,v)
            if stage in ('doors','shop_exit') and v is not None and now>=self.route.until:
                # A vendor prompt can coexist with the exit objective.
                # Only a verified door instruction permits saving there.
                shop=self.route.inside_shop or stage=='shop_exit'
                floor=self.route.observed_floor
                total=(self.route.confirmed_room or (0,None))[1] or None
                if (not floor or total not in (8,12)):
                    # confirmed_room can be stale after a native reset or
                    # a takeover. Read the live fraction instead.
                    try:
                        live=floor_number(g,img,v,with_total=True)
                    except Exception:
                        live=None
                    if live and live[1] in (8,12) and 1<=live[0]<=live[1]:
                        floor,total=live
                if not floor and self.route.confirmed_room:
                    floor,total=self.route.confirmed_room
                # Native 脱离卡死 re-anchors from the room start without
                # consuming a stay. Allow it whenever the live room
                # fraction is known outside a shop/vendor page; the pause
                # page independently re-verifies floor, tier and rank
                # before the button is clicked. A stale confirmed_room
                # must not downgrade recovery to saving progress or to
                # the old repeated-reset stop.
                unstuck_ok=bool(not shop and not self.route.vendor
                                and floor and total in (8,12) and 1<=floor<total)
                # The level template can dip just below .76 at a bright
                # doorway; strong progress + exit anchors still prove the
                # room HUD, so a garbled door caption must not keep the
                # recovery watchdog unarmed while the route is stuck.
                room_hud=bool(floor and total in (8,12)
                              and score(g,'progress')>.70 and score(g,'level')>.70
                              and score(g,'exit')>.75)
                recovery=self.recovery.watch(floor,
                    not timed_battle(g) and
                    ((not shop and (score(g,'doors')>.80 or (unstuck_ok and room_hud)))
                     or door_objective(v,img,g)),now,
                    approaching=self.route.observed_marker,
                    progress=self.route.door_progress or self.route.heading_progress,
                    reader=v,img=img,
                    total_rooms=total,
                    stalled=self.route.recovery_reason,
                    allow_unstuck=unstuck_ok,
                    finishing=self.route.finishing_crossing(now),
                    entry=self.entry.setup.context if self.entry.clicked else None,
                    slow=slow,foreground=self.foreground)
                if recovery:return recovery
            if route:return route
        if stage in ('approach','start') and cfg.get('hotel_start'):
            if self.started:
                # Only retry on a fresh, stable F prompt. No walking during loading.
                if now-self.start_at<3.0:return Seen(PREFIX+'已触发沙漏，等待战斗')
                if self.start_attempts>=2 or stage!='start':
                    reset=self.glass_reset(v,img,g,cfg)
                    if reset:return reset
                    return Seen(PREFIX+'未确认开战，等待重新核对沙漏')
                if self.start_hits<2:return Seen(PREFIX+'再次核对沙漏提示')
                return Seen(PREFIX+'再次开启战斗','F',(1260,752))
            if stage=='start':
                return Seen(PREFIX+'开启战斗','F' if self.start_hits>=2 else '',(1260,752))
            seen=self.path.observe(img,g,now,v,background=bool(self.route.background))
            # A missing battle hourglass used to leave the run rotating or
            # idling forever (or asking for a manual approach). Once the
            # bounded search has been exhausted, or approaching has made
            # no progress, open the pause page and use the game's own
            # 脱离卡死 reset, then recognise the room again from the start.
            stuck=bool(self.path.missing_turns>=APPROACH_TURNS or self.path.steps>=16
                       or self.path.stalled>=3 or self.path.background_stalled)
            if stuck:
                reset=self.glass_reset(v,img,g,cfg)
                if reset:return reset
            return seen
        # Losing window focus can make the game open its own pause page.
        # Once the game is active again, close that page with the menu key
        # (Esc) instead of idling or running door recovery on it. Recovery
        # owns its pause pages above, so only close an unexpected pause.
        if (not stage and self.session_seen and v is not None
                and not self.recovery.phase and not self.checkout.phase
                and not self.entry.target and not self.chest.phase
                and not timed_now and not battle):
            if now>=self.pause_resume_until:
                if pause_page(v,img):
                    if self.pause_resume_hits>=1:
                        self.pause_resume_hits=0
                        self.pause_resume_until=now+.8
                        self.route.interrupt()
                        self.path.interrupt()
                        self.dark_since=None
                        self.dark_armed=False
                        return Seen(PAUSE_CLOSE_LABEL,'menu')
                    self.pause_resume_hits+=1
                    return Seen(PREFIX+'发现暂停页，确认关闭')
                self.pause_resume_hits=0
            elif self.pause_resume_hits:
                self.pause_resume_hits=0
        # A doorway close-up can leave every HUD anchor unreadable while
        # the route is mid-crossing. The route returns no action and the
        # door watchdog never arms without a readable stage. Sit idle and
        # the run dies on the outer five-minute watchdog. Open the pause
        # menu instead: the pause page re-verifies fraction, tier and
        # buttons on its own, then the native reset returns to the room
        # entrance.
        if (not stage and self.session_seen and not self.entry.target
                and not self.chest.phase and not self.checkout.phase
                and self.dark_since is not None and now-self.dark_since>=8.
                and now-self.nav_active_at<=20.
                and not timed_now
                and not (self.kind and self.verified_until>=now)
                and not self.route.finishing_crossing(now)):
            floor=(self.route.confirmed_room or (0,))[0] or self.recovery.floor
            total=(self.route.confirmed_room or (0,None))[1] or self.recovery.total_rooms
            if (not floor or total not in (8,12)) and v is not None:
                try:
                    live=floor_number(g,img,v,with_total=True)
                except Exception:
                    live=None
                if live and live[1] in (8,12):
                    floor,total=live
            if not self.dark_armed:
                self.dark_armed=True
                return Seen(PREFIX+'画面长时间无法识别，准备打开暂停菜单')
            self.dark_armed=False
            self.recovery.floor=floor or 0
            self.recovery.total_rooms=total if total in (8,12) else None
            self.recovery.candidate=None
            # This is the same door-navigation stall with an unreadable
            # screen. Prefer the native in-room reset again instead of
            # stopping after a fixed number of recoveries. The pause page
            # itself re-verifies the fraction, rank and reset button.
            self.recovery.expected=None
            self.recovery.context=None
            # The pause page itself re-verifies floor, tier and rank. Even
            # without a readable room HUD (floor unknown), opening the
            # pause page lets it adopt the live floor and reset instead of
            # giving up with a manual-check stop.
            self.recovery.unstuck_allowed=bool(
                not self.route.inside_shop and not self.route.vendor)
            self.recovery.unstuck_permitted=self.recovery.unstuck_allowed
            self.recovery.last=('pause',floor or 0)
            return Seen(PAUSE_LABEL,'menu')
        # Not in a confirmed fight: keep the idle fallback neutral so a
        # missed room HUD (e.g. at a door) is not reported as waiting for
        # a timed battle.
        return Seen(PREFIX+(MENU[stage]+' · 等待手动操作' if stage else '等待房间状态'))

    def _observe_battle(self,img,battle,v,cfg,now,g):
        if battle:
            self.chest.interrupt()
            self.result_hits=0
            self.stage=''
        self.route.interrupt()
        self.route.cancel_vendor_search()
        self.start_hits=0
        self.start_sample=None
        self.path.interrupt()
        # Progress disappears during the fight. A verified last room plus
        # the live combat HUD works for all bosses, including new names.
        progress=self.fight_room[0] if self.fight_room else None
        final=progress and progress[0]==progress[1]
        if final:
            kind='boss' if boss_hud(g) else ''
        else:
            kind=timed_battle(g)
        # Fresh handoff without a witnessed room: retain the stricter
        # two-frame, two-label proof. It cannot override a known room.
        if (not progress and not kind and cfg.get('hotel') and cfg.get('hotel_start') and cfg.get('hotel_route')
                and cfg.get('hotel_level') in NAMED_BOSSES and self.kind in ('','boss')):
            tier=cfg['hotel_level']
            previous=self.named_proof
            # Never reuse a different tier's proof, even on a fast switch.
            elapsed=now-previous[1] if previous and previous[0]==tier else 0.
            if (self.kind=='boss' and 0<elapsed<4
                    and score(g,'clock')>=.68 and score(g,'enemy')>=.54
                    and score(g,'exit')>=.72 and boss_health(g) is not None):
                kind='boss'
            elif named_target(v,img,g,tier):
                self.named_proof=tier,now
                if not 0<elapsed<=5:
                    self.attack_blocked=True
                    return Seen(PREFIX+'核对首领战斗目标')
                self.verified_until=now+8
                kind='boss'
            else:self.named_proof=None
        else:self.named_proof=None
        if (not kind and v is not None and cfg.get('hotel_start')
                and now>self.verified_until):
            # A bright hall can push the enemy anchor below its template
            # threshold while the timer, exit anchor and OCR counter still
            # prove a normal multi-enemy room fight. The guard already
            # confirmed a battle HUD (this branch is only reached then); use
            # those independent anchors so the run does not only defend.
            if score(g,'clock')>.74 and score(g,'exit')>.78:
                count=read_count(v,img)
                if count and count[1]>1 and count[0]<count[1]:
                    kind='normal'
        if not kind:
            self.last_warning=-100.
            self.recheck_count=None
            self.hits=0
            self.current=None
            # Boss effects can hide the timer while the boss HP bar is still
            # clearly on screen. Keep attacking instead of freezing until the
            # fight times out.
            hp_now=boss_health(g) if self.kind=='boss' else None
            if self.kind=='boss' and hp_now is not None and now-self.last_valid<=60:
                self.last_valid=now
                self.attack_blocked=False
                self.hp_read_at=now
                self.track_health(hp_now,now)
                title,point,react=battle
                if react in ('guard','dodge') and cfg.get(react):
                    self.last_warning=now
                    return Seen(PREFIX+title,react,point)
                boss_name='雷可司·督察' if not final and score(g,'boss_title')>.82 else '首领战斗'
                return Seen(PREFIX+f'{boss_name} · 约 {hp_now}%')
            self.attack_blocked=now>self.verified_until or now-self.last_valid>2
            # A hit effect can hide the timer exactly when the central QTE
            # appears. Only bridge a recently verified, unfinished room fight.
            title,point,react=battle
            if (not self.attack_blocked and self.battle_obscured(now)
                    and react in ('guard','dodge') and cfg.get(react)):
                return Seen(PREFIX+title,react,point)
            return Seen(PREFIX+'等待限时击败目标')
        # Effects can hide the timer for longer than the eight-second proof.
        # A brief recovery requires two matching frames of the same confirmed
        # multi-enemy objective. Never use it to start an unknown challenge.
        recovered=False
        if kind=='boss' and self.kind=='boss' and now>self.verified_until:
            hp_now=boss_health(g)
            if hp_now is not None and now-self.last_valid<=60:
                # The HP bar still proves the same boss fight even though the
                # timer HUD flickered out for more than one proof window.
                self.verified_until=now+8
                self.last_valid=now
        if now>self.verified_until:
            self.hits=0
            previous=self.recheck_count
            self.recheck_count=None
            # A slow room load can outlast the normal 15 s proof. Only a
            # dispatched threshold crossing permits fresh multi-enemy proof.
            # A world challenge, a single target or a timer alone cannot arm it.
            if (cfg.get('hotel_route') and kind=='normal' and not self.kind
                    and ((now<=self.crossed_until and self.session_seen)
                         or not self.session_seen)):
                # The second case is a mid-battle handoff: the crossing was
                # dispatched by the previous process, so there is no local
                # crossing timestamp. Two matching fresh count frames (same
                # multi-enemy total, unfinished) prove a real room fight
                # before arming; a timer or single target never does.
                count=read_count(v,img)
                sample=self.crossed_sample
                self.crossed_sample=None
                if count and count[1]>1 and count[0]<count[1]:
                    self.crossed_sample=(now,count)
                    if not sample or sample[1]!=count or not 0<now-sample[0]<=6:
                        return Seen(PREFIX+'过门后重新核对旅馆击败计数')
                    self.kind=kind
                    self.recheck_count=previous=count
            elif (cfg.get('hotel_route') and kind==self.kind=='normal' and self.count
                    and self.count[1]>1 and self.verified_until>=self.last_valid
                    and now-self.last_valid<=60):
                count=read_count(v,img)
                valid=count and count[1]==self.count[1] and self.count[0]<=count[0]<count[1]
                if valid and now-self.last_valid<=16:
                    self.recheck_count=count
                elif valid and self.session_seen and self.count[0]>0 and count==self.count:
                    # WGC can pause for several seconds between fresh frames.
                    # This proof carries no pending input across an interrupt.
                    sample=self.capture_sample
                    if not sample or sample[1]!=count or now-sample[0]>6:
                        self.capture_sample=(now,count)
                    elif now-sample[0]>=.12:
                        self.recheck_count=previous=count
                    if not self.recheck_count:
                        return Seen(PREFIX+'采集恢复，重新核对旅馆击败计数')
                else:self.capture_sample=None
            if not self.recheck_count:return Seen(PREFIX+'请先显示旅馆房间进度')
            if self.recheck_count!=previous:return Seen(PREFIX+'重新核对旅馆击败计数')
            recovered=True
            self.current=self.count=self.next_count=self.recheck_count
            self.read_at=self.changed=now
        self.recheck_count=None
        self.capture_sample=None
        self.crossed_until=-100.
        self.crossed_sample=None
        self.session_seen=True
        self.started=False
        self.start_attempts=0
        # A normal approach can enter the next fight before we see a doorway
        # close-up. Only arm a provisional elite upon actual battle evidence.
        passage=self.route.passage
        first_battle=passage is not None and passage.battle is None
        self.route.battle_seen(now)
        if (first_battle and self.route.passage is passage and passage.room==(4,12)
                and passage.marker and passage.marker[0]=='hard'
                and self.sprint.assigned!=(5,12) and not self.sprint.crossed_elite):
            self.sprint.crossed(passage.room,'hard')
        self.route.card=self.route.card_action=self.route.card_stage=''
        self.route.card_clicks=self.route.card_rounds=0
        self.verified_until=now+8
        if self.kind!=kind or (now-self.last_valid>4 and not recovered):
            self.kind=kind
            self.wave_steps=0
            self.current=self.count=self.next_count=self.boss_low=None
            self.hp_samples.clear()
            self.hits=0
            self.changed=now
        self.last_valid=now
        self.hits+=1
        self.attack_blocked=False
        title,point,react=battle
        if title!='战斗中':
            # Give visual warnings priority over basic attacks.
            move=react if react in ('guard','dodge') and cfg.get(react) else ''
            if move:self.last_warning=now
            return Seen(PREFIX+title,move,point)
        if kind=='boss':
            hp=boss_health(g)
            if hp is None:return Seen(PREFIX+'等待确认首领血条')
            self.hp_read_at=now
            self.track_health(hp,now)
            boss_name='雷可司·督察' if not final and score(g,'boss_title')>.82 else '首领战斗'
            label=PREFIX+f'{boss_name} · 约 {hp}%'
        else:
            repeated=False
            if self.current is None or now-self.read_at>=.32:
                self.read_at=now
                previous=self.current
                self.current=read_count(v,img)
                if self.current is not None:
                    # Effects can briefly turn 0/24 into 9/24. Never advance
                    # the watchdog's high-water mark on a single OCR result.
                    if self.current==self.next_count and (self.count is None or self.current[1]!=self.count[1] or self.current[0]>self.count[0]):
                        self.changed=now
                        self.wave_steps=0
                        self.count=self.current
                    self.next_count=self.current
                    repeated=previous==self.current
            if self.current is None:
                return Seen(PREFIX+'等待确认击败计数')
            done,total=self.current
            label=PREFIX+f'击败 {done}/{total}'
            if total==1:
                self.track_health(boss_health(g),now)
                label=PREFIX+f'精英战斗 · 击败 {done}/1'
            if done==total:
                self.attack_blocked=True
                self.battle_reset_pending=True
                return Seen(label+' · 已完成')
            if total>1 and repeated:
                step=self.wave_step(cfg,now)
                if step:
                    side='左' if step=='left' else '右'
                    return Seen(label+f' · 长时间无进展，向{side}短移',step)
        if self.hits>=2:
            self.menu_history.reset()
            self.timer.observe(g,now,v,kind=kind)
            if kind=='boss' or self.current==self.count:self.sprint.battle(kind,self.count)
        long_fight=kind=='boss' or total==1 or total>=10
        limit=42 if cfg.get('hotel_route') and long_fight else 18
        if now-self.changed>limit:
            if cfg.get('hotel_route') and cfg.get('auto_combat'):
                # No kill during a long wave is not proof combat has ended.
                # The worker still requires a live combat HUD and fresh input.
                return Seen(label+' · 暂无进展，继续普攻')
            # The click path needs an explicit attack action. Keep its normal
            # debounce and require an unfinished, confirmed objective.
            confirmed=(self.boss_low is not None if kind=='boss' else self.current==self.count)
            if not (cfg.get('hotel_start') and cfg.get('hotel_route') and confirmed):
                self.attack_blocked=True
                return Seen(label+' · 无进展，等待手动接管')
            label+=' · 暂无进展，继续连点'
        if self.hits<2 or now<self.until:return Seen(label)
        return Seen(label+' · 普攻','attack')

    def record(self,seen,now):
        if seen.action:self.nav_active_at=now
        if self.ui_step:
            self.menu_history.record(self.ui_step)
            if not self.sprint.pending:trace_ui('hotel',self.ui_step,'dispatched')
            self.ui_step=''
        if self.sprint.pending and seen==self.sprint.pending[3]:
            if self.sprint.pending[0]=='pause':
                self.sprint.meter.recoveries=len(self.recovery.used)+len(self.recovery.repeated)
                self.sprint.meter.unstuck_attempts=len(self.recovery.unstuck_sent)
            self.sprint.record(now)
            self.last_frame=now
            return
        if self.wave_steps and self.last_step==self.last_frame and seen.action in ('left','right'):
            self.until=now+.16
            return
        if seen.action=='click' and seen.label.startswith(PREFIX+'战斗失败，自动重新挑战'):
            self.defeat_retries+=1
            self.defeat_hits=0
            self.next_defeat_check=now+3.0
            self.until=now+1.5
            self.route.interrupt()
            self.last_frame=now
            return
        if self.stage=='shop' and self.shop_ready and self.shop_ready[1]==seen:
            action=self.shop_ready[0]
            self.shop_last=self.shop_ready=None
            if action.kind=='enter':self.shop_visited=True
            elif action.kind=='buy':self.shop_order=action
            elif action.kind=='confirm':self.shop_confirmed=True
            elif action.kind=='notice':self.shop_notice_sent=True
            elif action.kind=='bonus':self.shop_bonus_sent=True
            elif action.kind=='recast':self.shop_recast_key=action.recast_key
            elif action.kind=='recast_notice':self.shop_recast_notice=True
            elif action.kind=='exit':self.shop_exited=True
            self.shop_deadline=now+8.
            self.shop_until=now+.8
            self.last_frame=now
            return
        if seen.label in (PAUSE_LABEL,GLASS_RESET_LABEL) or self.recovery.phase:
            self.recovery.record(now)
            self.route.interrupt()
            self.last_frame=now
            return
        if self.stage=='phone' and seen.action=='click' and self.phone.pending:
            self.phone.record(now)
            return
        if self.stage=='event' and self.phone.target:
            self.phone.record_approach(now)
            self.last_frame=now
            return
        if self.checkout.phase:
            self.checkout.record(now)
            self.last_frame=now
            return
        if self.stage=='chest' and self.chest.pending:
            self.chest.record(now)
            self.last_frame=now
            return
        if seen.action=='click' and self.entry.word and seen.label==PREFIX+self.entry.word:
            if self.entry.word=='登记入住' and not self.entry.clicked:
                self.chest.new_stay(self.entry.drops)
                self.battle_reset_pending=False
                self.menu_history.reset()
                self.sprint.registered(self.entry.setup.context,now)
            self.entry.record(now)
            self.last_frame=now
            return
        crossing=self.route.pending=='cross' and seen.action=='walk'
        elite_walk=(self.sprint.phase=='room' and self.sprint.mode=='elite'
                    and self.route.pending in ('leaf_walk','leaf_diagonal') and seen.action=='walk'
                    and self.route.confirmed_room==(4,12) and self.route.focus_kind=='hard')
        if self.route.record(seen.action,now):
            if crossing or elite_walk:
                self.sprint.crossed(self.route.confirmed_room,self.route.focus_kind)
                self.crossed_until=now+60
                self.crossed_sample=None
            # A walk itself takes 460 ms. Measure capture gaps from mouse/key release.
            self.last_frame=now
            return
        if seen.action=='F' and self.stage=='start':
            sample=self.start_sample
            self.start_sample=None
            self.fight_room=sample[0] if sample and sample[2] and 0<=now-sample[1]<=1.25 else None
            self.started=True
            self.start_attempts+=1
            self.start_at=now
            self.start_hits=0
        elif seen.action in ('walk','near','turn_left','turn_right','left','right'):
            self.path.record(seen.action,now,background=bool(self.route.background))
        self.until=now+{'guard':.32,'dodge':.32,'F':.50}.get(seen.action,.16)
