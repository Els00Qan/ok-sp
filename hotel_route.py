"""Optional hotel run. Decisions use a normalized 1280 x 720 client."""
from pathlib import Path
import re

import cv2
import numpy as np

from vision import Seen

with np.load(Path(__file__).with_suffix('.npz'),allow_pickle=False) as archive:
    T=dict(archive)

PREFIX='希尔伯特旅馆 · '
DOORS={'normal':'普通战斗','hard':'困难战斗','final':'首领战斗','supply':'补给商店','event':'随机事件'}
CAPTIONS={name:kind for kind,name in DOORS.items()}
CAPTIONS.update({'战斗':'normal','精英战斗':'hard','战斗困难':'hard'})
# Route waits have no outer deadline. Turn a long wait into a manual prompt
# instead of polling silently forever.
WAIT_TIMEOUT=3.

# Count confirmed attempts across consecutive selection and upgrade pages.
# Hotel.observe revalidates the page before every click and confirmation.
CARD_ROUNDS=7
CARD_POINT=(640,222)   # Middle illustration, above the clickable keyword tooltips.
# One round is: click centre -> CARD_PICK_DELAY -> F -> CARD_F_DELAY -> next click.
CARD_PICK_DELAY=0.5    # short settle so the selection registers before F
CARD_F_DELAY=3.0       # longer wait after F for the page/upgrade animation


def card_rounds_open(rounds):
    """Whether to keep clicking+F. Replace this single function to change the
    stop criterion without touching the action layer."""
    return rounds < CARD_ROUNDS


def match(g,key,dx=0,dy=0):
    x,y=T['xy_'+key]
    x,y=x+dx,y+dy
    needle=T[key]
    h,w=needle.shape
    roi=g[y-4:y+h+4,x-4:x+w+4]
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,needle,cv2.TM_CCOEFF_NORMED))
    return q>.78 and roi[v:v+h,u:u+w].std()>.6*needle.std()


def lit(g,key):
    x,y=T['xy_'+key]
    return match(g,key) and g[y:y+22,x-45:x-7].mean()>186


def card_row(g,stage):
    keys=('gift1','gift2','gift3') if stage=='gift' else ('one','two','three')
    return all(match(g,key) for key in keys)


def floor_number(g,img=None,reader=None):
    # Read the full fraction first. The old digit templates can match the
    # first digit of 10/12, 11/12 and 12/12 as floor 1.
    if reader is not None and img is not None:
        text=''.join(t for t,_,_ in reader.words(img,19,95,106,128,.65,2.5))
        value=re.fullmatch(r'([1-9]|1[0-2])/(8|12)',text.replace(' ',''))
        if value:
            return int(value[1]) if int(value[1])<=int(value[2]) else None
        if text:return None
    roi=g[96:126,29:52]
    scores=[cv2.minMaxLoc(cv2.matchTemplate(roi,T[f'floor{i}'],cv2.TM_CCOEFF_NORMED))[1]
            for i in range(1,9)]
    best,second=sorted(scores,reverse=True)[:2]
    if best>.80 and best-second>.07:return scores.index(best)+1


def markers():
    result=[]
    for k,sizes in (('normal',(26,30,33)),('normal_small',(19,21,23)),
                    ('hard',(22,25)),('supply',(16,18,20,22,24,27)),('final',(14,15,16,17,19,21,24,27,31)),('event',(19,22,26))):
        for size in sizes:
            result.append((k.split('_')[0],cv2.resize(T[k],(size,size))))
    return result


MARKERS=markers()
BATTLE_MARKERS=[m for m in MARKERS if m[0] in ('normal','hard')]
OTHER_MARKERS=[m for m in MARKERS if m[0] not in ('normal','hard')]
SMALL_SWORDS=[cv2.resize(T['hard'],(s,s)) for s in (11,12,14,16,18)]
CAPTION_PATCHES=[cv2.resize(T['battle_text'],(s,round(s*15/26))) for s in range(14,41,2)]


def battle_caption(g,x,y,size):
    # In both 精英战斗 and 首领战斗 the final two characters sit one
    # character to the right of the crest (the 'hard' caption layout).
    if x<44 or x+44>=g.shape[1]:return None
    roi=g[y+size//2:y+size//2+44,x-44:x+44]
    best=None
    for patch in CAPTION_PATCHES:
        h,w=patch.shape
        if not .78*size<=w<=1.75*size:continue
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,patch,cv2.TM_CCOEFF_NORMED))
        offset=u+w/2-44
        if q<(.49 if size<=18 else .57) or v>size*.64:continue
        if abs(offset)<=max(3,w*.21):
            kind='normal'
        elif .30*w<=offset<=.68*w and (roi[v:v+h,u-w:u]>145).sum()>=8:
            kind='hard'
        else:continue
        if not best or q>best[0]:best=q,kind
    if best:return best[1]


def marker_hits(roi,templates):
    # Two doors can share the same sword glyph. Keep separate peaks so a
    # small score change cannot hide the ordinary door behind the harder one.
    for kind,t in templates:
        scores=cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED)
        for _ in range(3 if kind in ('normal','hard') else 1):
            _,q,_,(u,v)=cv2.minMaxLoc(scores)
            if q<.60:break
            yield kind,t,q,u,v
            if kind not in ('normal','hard') or q<.73:break
            radius=len(t)
            scores[max(0,v-radius):v+radius+1,max(0,u-radius):u+radius+1]=-1


def distant_battle(g):
    # The large hall after an elite fight can put a 12px door across the
    # room from the player. Never walk on the small crest alone (lamps, chest).
    roi=g[90:350,45:1235]
    options=[]
    for _,patch,q,u,v in marker_hits(roi,(('hard',p) for p in SMALL_SWORDS)):
        size=len(patch)
        if q<.77 or (roi[v:v+size,u:u+size]>130).sum()<size*size*.13:continue
        x,y=u+45+size//2,v+90+size//2
        kind=battle_caption(g,x,y,size)
        if kind:options.append((kind!='normal',-q,kind,x,y))
    if options:return min(options)[2:]


def threshold_center(img):
    """The crest scrolls off screen at an open door. Require both gold edges."""
    hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV)
    # At the large hall exit the character hides the middle of the mist.
    # Require a clipped battle caption above two separated, level gold bands.
    mist=cv2.inRange(hsv[408:594,170:1110],(15,65,164),(25,174,255))
    columns=np.flatnonzero(np.count_nonzero(mist,axis=0)>10)
    if 48<=len(columns)<=185:
        bands=np.split(columns,np.flatnonzero(np.diff(columns)>8)+1)
        bands=[b for b in bands if len(b)>=20]
        if len(bands)==2 and 60<bands[1][0]-bands[0][-1]<175:
            pos=[np.nonzero(mist[:,b])[0] for b in bands]
            centre=int((bands[0][0]+bands[1][-1])//2)+170
            if abs(np.median(pos[0])-np.median(pos[1]))<22 and all(np.ptp(np.percentile(p,[5,95]))<60 for p in pos):
                top=cv2.cvtColor(img[:92,centre-70:centre+70],cv2.COLOR_BGR2GRAY)
                for patch in CAPTION_PATCHES[-4:]:
                    _,q,_,(u,_)=cv2.minMaxLoc(cv2.matchTemplate(top,patch,cv2.TM_CCOEFF_NORMED))
                    if q>.64 and abs(u+patch.shape[1]//2-70)<42:return centre
    ground=cv2.inRange(hsv[450:670,110:1170],(16,68,190),(24,162,255))
    # A long diagonal stripe in the ballroom floor can be the same gold.
    # The mist at the foot of an open door occupies a short horizontal band.
    rows=np.flatnonzero(np.count_nonzero(ground,axis=1)>12)
    if not len(rows) or rows[-1]-rows[0]>135:return None
    cols=np.flatnonzero(np.count_nonzero(ground,axis=0)>16)+110
    if len(cols)<95:
        # Oblique views of the supply door have a narrow, dimmer light band.
        gold=cv2.inRange(hsv[407:670,130:1170],(15,65,164),(25,174,255))
        narrow=np.flatnonzero(np.count_nonzero(gold,axis=0)>10)+130
        if not 75<=len(narrow)<=290 or np.count_nonzero(ground[:,narrow-110])<420:return None
        a,b=np.percentile(narrow,[5,95])
        if b-a>=1.65*len(narrow):
            # A small detached reflection on the tiles can pull the mist's
            # midpoint far outside the door. Reject competing large bands.
            bands=np.split(narrow,np.flatnonzero(np.diff(narrow)>8)+1)
            main=max(bands,key=len)
            if len(main)<75 or len(narrow)-len(main)>20:return None
            if np.count_nonzero(ground[:,main-110])<420:return None
            narrow=main
            a,b=np.percentile(narrow,[5,95])
        if not 65<b-a<1.65*len(narrow):return None
        upper=cv2.inRange(hsv[:205],(11,70,78),(22,187,207))[:,narrow]
        if np.count_nonzero(upper,axis=1).max()<len(narrow)*.40:return None
        if np.count_nonzero(upper)/len(narrow)<10:return None
        return round((a+b)/2)
    if len(cols)>570:return None
    left,right=np.percentile(cols,[5,95])
    if not 132<right-left<min(620,2.2*len(cols)):return None
    lintel=cv2.inRange(hsv[:165],(12,90,96),(22,187,207))[:,cols]
    density=np.count_nonzero(lintel)/len(cols)
    if density<4:return None
    if np.count_nonzero(lintel,axis=1).max()<len(cols)*.27:
        # Seen obliquely, the lintel spans several rows. Require a dense
        # trim and broad coverage in the same narrow band above the mist.
        if density<8 or not any(np.any(lintel[y:y+20],axis=0).mean()>=.68
                                for y in range(0,146,5)):return None
    return round((left+right)/2)


def supply_caption(g,x,y,size,crest_score=0.):
    # A warm wall behind a translucent crest can remove its blue tint. Check
    # the caption directly below that crest, not the best match in the room.
    if x<48 or x+48>=g.shape[1]:return False
    roi=g[y+size//2:y+size//2+34,x-48:x+48]
    for width in (42,48,53,56,59,65):
        if not 1.9*size<=width<=2.9*size:continue
        t=cv2.resize(T['supply_text'],(width,round(width*15/42)))
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
        offset=abs(u+width//2-48)
        if q>=.61 and offset<=5 and v<=10:return True
        # The grapple prompt can obscure the first character. A weaker text
        # match must sit directly below a strong, independently matched crest.
        if crest_score>=.73 and q>=.54 and offset<=2 and v<=6:return True
    return False


def doorway(img,g,reader=None,*,hint=None):
    # The purple grapple prompt can sit right on top of a door. Never use F here.
    options=[]
    roi=g[:370,15:1265]
    x0=y0=0
    view=roi
    # Only the highest-priority door can be confirmed locally. A new
    # ordinary door outside the crop must outrank a previously seen elite.
    if hint and hint[0]!='normal':hint=None
    if hint:
        # Second observation only. Use fresh pixels for the crest, caption
        # and colour; a miss falls back to the original full search below.
        kind,hx,hy=hint
        x0,y0=max(0,hx-15-78),max(0,hy-78)
        view=roi[y0:hy+78,x0:hx-15+78]
    def candidates():
        yield from marker_hits(view,BATTLE_MARKERS)
        # Both sword families can resolve to normal, all other doors rank lower.
        if not hint and not any(o[-1]=='normal' for o in options):
            yield from marker_hits(view,OTHER_MARKERS)
    for kind,t,q,u,v in candidates():
        u+=x0
        v+=y0
        if kind=='supply' and q>=.68 and supply_caption(g,u+15+len(t)//2,v+len(t)//2,len(t),q):
            options.append((list(DOORS).index(kind),-q,u+15+len(t)//2,v+len(t)//2,kind))
            continue
        if q<.73:
            if kind not in ('normal','hard') or q<.60:continue
            text=g[v+len(t):v+len(t)+24,u:u+len(t)+30]
            if cv2.minMaxLoc(cv2.matchTemplate(text,T['battle_text'],cv2.TM_CCOEFF_NORMED))[1]<.72:continue
        size=len(t)
        x,y=u+15+size//2,v+size//2
        icon=img[v:v+size,u+15:u+15+size]
        light=roi[v:v+size,u:u+size]>130
        if light.sum()<size*size*.15:continue
        b,_,r=icon[light].mean(axis=0)
        if kind=='final' and (q<.80 or not 4<r-b<40):continue
        # Across the ballroom the crown is only 14–19 pixels wide. Lamps
        # can resemble it, so also require 战斗 below the distant crest.
        if kind=='final' and size<21 and battle_caption(g,x,y,size)!='hard':continue
        if kind in ('supply','event') and b-r<4:continue
        if kind in ('normal','hard'):
            kind=battle_caption(g,x,y,size) or ('hard' if b-r>6 else 'normal')
        # Amber wall lamps have a similar silhouette, but no white caption.
        letters=img[y+size//2:y+size*2,x-15:x+16]
        if np.count_nonzero(letters.min(axis=2)>145)<12:continue
        options.append((list(DOORS).index(kind),-q,x,y,kind))
    if hint:
        if options:
            _,_,x,y,kind=min(options)
            if kind==hint[0] and abs(x-hx)<=40 and abs(y-hy)<=42:
                return kind,x,y
        return doorway(img,g,reader)
    if not options or all(o[-1] in ('supply','event') for o in options):
        small=distant_battle(g)
        if small:return small
    if not options or all(o[-1]=='event' for o in options):
        # The purple hook can cover the distant supply glyph. Require the localized
        # name and the small bright crest immediately above it on the same door.
        for width in (42,52,59):
            caption=cv2.resize(T['supply_text'],(width,round(width*15/42)))
            _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,caption,cv2.TM_CCOEFF_NORMED))
            x,y=u+15+width//2,v-round(12*width/42)
            if q<.55 or y<14 or np.count_nonzero(g[y-8:y+8,x-8:x+8]>155)<24:continue
            crest=g[y-14:y+14,x-14:x+14]
            if any(cv2.minMaxLoc(cv2.matchTemplate(crest,t,cv2.TM_CCOEFF_NORMED))[1]>(.50 if q>.74 else .62)
                   for k,t in MARKERS if k=='supply'):
                return 'supply',x,y
        if not options and reader is not None:
            # A distant door may be smaller than the smallest crest template.
            # Require an exact caption and a luminous glyph directly above it.
            for text,x,y in reader.words(img,28,0,1252,370,.82,1.25):
                if text not in CAPTIONS or y<26 or x<40 or x>1240:continue
                if np.count_nonzero(g[max(0,y-38):y-8,x-15:x+15]>155)<24:continue
                kind=CAPTIONS[text]
                options.append((list(DOORS).index(kind),0,x,y-22,kind))
        if not options:return None
    _,_,x,y,kind=min(options)
    return kind,x,y


class Route:
    def __init__(self):
        self.vendor=False
        self.card=self.card_stage=''
        self.now=0.
        self.waiting=''
        self.wait_since=0.
        self.card_rounds=0
        self.card_clicks=0
        self.notices=0
        self.card_action=''       # '' | 'confirm' -- two-frame click+F pair
        self.in_menu=False
        self.click_ms=100
        self.until=0.
        self.pending=None
        self.reset_door()
        self.interrupt()

    def interrupt(self):
        self.last=None
        self.door_hint=None
        self.pending=None
        self.waiting=''
        self.cross_until=0.
        self.recover_at=0.
        self.back_steps=0

    def reset_door(self):
        self.floor=None
        self.door_hint=None
        self.inside_shop=False
        self.near_door=False
        self.steps=self.stalls=self.searches=self.reposition_steps=0
        self.after=None
        self.cross_until=0.
        self.walks=0
        self.threshold_turns=0
        self.sidesteps=0
        self.stale_turns=self.align_steps=0
        self.cross_steps=0
        self.recover_at=0.
        self.back_steps=self.recoveries=0
        self.approaching=False
        self.focus_kind=''
        self.lost_at=None

    def wait(self,label):
        self.last=None
        if label!=self.waiting:
            self.waiting=label
            self.wait_since=self.now
        if self.now-self.wait_since>=WAIT_TIMEOUT and '请手动' not in label:
            return Seen(PREFIX+label+' · 已停滞，请手动处理')
        return Seen(PREFIX+label)

    def propose(self,name,label,point,move='click'):
        old=self.last
        self.waiting=''
        self.last=(name,move,point)
        pt=(point[0]*2,point[1]*2)
        if (not old or old[:2]!=(name,move) or abs(point[0]-old[2][0])>40 or
                abs(point[1]-old[2][1])>42):
            return Seen(PREFIX+'核对'+label,point=pt)
        self.pending=name
        return Seen(PREFIX+label,move,pt)

    def navigate(self,img,g,now,reader=None):
        # A shop/event can lead straight to another door without a battle in between.
        floor=floor_number(g,img,reader)
        if not floor:return self.wait('等待房间进度清晰')
        if floor!=self.floor:
            self.reset_door()
            self.last=None
            self.floor=floor
        # Reserve up to two 3-back + 2-side recoveries separately. Never
        # reset the approach budget when we reacquire the same room.
        if self.steps-self.searches-min(10,self.reposition_steps)>=46:
            return self.wait('选门无进展，请手动过门')
        if self.recover_at:
            if now<self.recover_at:return self.wait('核对是否过门')
            centre=threshold_center(img)
            if self.cross_steps==1 and centre is not None and abs(centre-525)<=82:
                return self.propose('cross','继续穿过金色门框',(640,80),'walk')
            if self.recoveries>=2:return self.wait('选门无进展，请手动过门')
            # With a side approach the open door leaf can hide the threshold.
            # Reverse far enough to clear the leaf, then change the line of
            # approach. Reacquire the door instead of reusing the old bearing.
            if self.back_steps<3:
                return self.propose('retreat','退出门框重新对准',(640,360),'back')
            if self.back_steps<5 and centre is None:
                side='left' if self.recoveries==0 else 'right'
                return self.propose('bypass','侧移绕开门扇',(640,360),side)
            self.recover_at=0.
            self.back_steps=0
            self.recoveries+=1
            self.cross_steps=0
            self.after=None
            self.focus_kind=''
            self.stalls=0
            self.lost_at=None
            self.approaching=False
            self.walks=3
        # Never carry a local search across movement or a floor change.
        hint=self.door_hint if self.last and self.last[0] in DOORS else None
        target=doorway(img,g,reader,hint=hint)
        self.door_hint=target
        if self.vendor:self.inside_shop=True
        if target and target[0]=='supply':
            # The merchant and the entrance share a name and crest. A healing
            # station or vendor prompt proves we are already inside this shop.
            if not self.inside_shop and reader is not None:
                self.inside_shop=any(t in ('恢复生命值','购买') for t,_,_ in
                                     reader.words(img,25,75,1255,411,.73,1.4))
            if self.inside_shop:target=None
        # At point blank range a partially clipped crest can still match.
        # Prefer a verified, aligned threshold directly under that same crest.
        if target and target[2]<105 and (not self.focus_kind or self.focus_kind==target[0]):
            centre=threshold_center(img)
            if centre is not None and abs(centre-target[1])<95 and abs(centre-525)<=82:
                return self.propose('cross','穿过金色门框',(640,80),'walk')
        if not target and (self.approaching or not self.searches):
            centre=threshold_center(img)
            if centre is not None:
                # Never interact near a door. Rotate towards its opening, then
                # walk once and check for a room transition before moving again.
                self.lost_at=None
                if abs(centre-525)<=82:
                    return self.propose('cross','穿过金色门框',(640,80),'walk')
                if self.threshold_turns>=9:return self.wait('门框未对准，请手动过门')
                return self.propose('threshold','对准金色门框',(640+centre-525,80),
                                    'turn_left' if centre<525 else 'turn_right')
        if not target or self.focus_kind and target[0]!=self.focus_kind:
            if not target and now<self.cross_until:
                return self.propose('cross','穿过已对准的房门',(640,80),'walk')
            if self.focus_kind:
                if self.lost_at is None:self.lost_at=now
                if now-self.lost_at<1.4:
                    return self.wait('重新核对'+DOORS[self.focus_kind]+'门标')
                if self.near_door and not target:
                    # Back up enough to recover the clipped caption instead of
                    # turning away from the threshold to scan the whole room.
                    self.near_door=False
                    self.recover_at=now+.1
                    return self.wait('门标已出画，准备重新对准')
                # Reacquire on this floor without walking on an old reading
                # or replenishing the search/step budget.
                self.focus_kind=''
                self.after=self.last=None
                self.approaching=False
                self.walks=0
                self.lost_at=None
                return self.wait('重新寻找房门标记')
            # Low sensitivity can require more than 29 steps for a full turn.
            # Keep scanning and walking on separate, finite budgets.
            if not self.approaching and self.searches<60 and self.after is None:
                return self.propose('search','转动视角寻找门标',(844,200),'turn_right')
            return self.wait('等待清晰的房门标记')
        self.lost_at=None
        kind,x,y=target
        self.cross_until=0.
        # The camera sits over the character's right shoulder. Progressively
        # align with the walking line, especially near a door that opens outward.
        aim=max(548,610-17*self.walks)
        error=abs(x-aim)
        if self.after:
            old,action=self.after
            self.after=None
            turning=action.startswith('turn')
            if turning:
                unchanged=abs(x-aim-(old[0]-640))<6 and abs(y-old[1])<6
                self.stale_turns=self.stale_turns+1 if unchanged else 0
            better=error<abs(old[0]-640)-5 if turning or action in ('left','right') else abs(y-old[1])>3
            self.stalls=0 if better else self.stalls+1
        label=DOORS[kind]+'门'
        if self.stalls>=4:
            # A merchant's table can block a straight path. Move sideways
            # only while two fresh frames still show the same centred door.
            if self.sidesteps<3 and self.approaching and error<=55 and y>=135:
                return self.propose('sidestep_'+kind,'侧移绕过障碍',(x,y),'right')
            return self.wait('选门无进展，请手动过门')
        if error>(65 if not self.walks else 36):
            # Some clients ignore posted mouse motion. Use the same two-frame
            # door check and a short A/D step, only while the marker is visible.
            if self.stale_turns>=2 and 36<error<530 and self.align_steps<10:
                return self.propose(kind,'侧移对准'+label,(640+x-aim,y),'left' if x<aim else 'right')
            return self.propose(kind,'对准'+label,(640+x-aim,y),'turn_left' if x<aim else 'turn_right')
        return self.propose(kind,'走向'+label,(x,y),'walk')

    def observe(self,img,g,stage,now,reader=None):
        self.now=now
        self.vendor=stage=='shop_exit'
        if self.vendor:stage='doors'
        self.pending=None
        self.in_menu=stage in ('cards','gift','souvenir')
        if stage=='card_notice':
            self.card_action=''
            if now<self.until:return self.wait('等待卡片提示关闭')
            if self.notices>=3:return self.wait('卡片提示仍在，请手动处理')
            return self.propose('dismiss_card','点击空白处关闭卡片提示',(640,593))
        if stage in ('doors','start','approach','result'):self.notices=0
        if stage=='doors' and self.card_stage:
            # A fresh room objective supersedes the post-card animation delay.
            # Navigation still requires two matching door observations.
            self.until=0.
        # A brief unrecognised frame cancels the pending key, not the safety cap.
        if not self.in_menu:
            self.card_action=''
            self.last=None if self.card_stage else self.last
            if stage:
                self.card_clicks=self.card_rounds=0
                self.card=self.card_stage=''
        elif stage!=self.card_stage:
            self.card_stage=stage
            self.card=self.card_action=''
            self.last=None
        if self.in_menu or stage in ('approach','start','buy','shop','result'):
            self.reset_door()
        if stage!='doors':
            self.cross_until=self.recover_at=0.
            self.back_steps=0
        if not stage:
            self.in_menu=False
        if now<self.until:return self.wait('等待界面更新')
        if stage=='cards' and match(g,'recast') and match(g,'recast_hint'):
            if self.card!='recast' and match(g,'recast_arrow') and lit(g,'recast_ok'):
                return self.propose('recast','确认当前催化剂重塑',(1146,660))
            return self.wait('等待重塑结束或手动选择催化剂')
        if self.in_menu:
            # A lit confirmation also permits takeover after a manual selection.
            if not card_rounds_open(self.card_rounds):
                return Seen(PREFIX+f'选卡已尝试 {self.card_rounds} 次 · 请手动处理')
            if self.card_action=='confirm' or lit(g,'ok'):
                return self.propose('card_f','按 F 确认选卡',CARD_POINT,'F')
            if self.card_clicks>=CARD_ROUNDS:
                return Seen(PREFIX+'选卡点击次数已达上限，请手动处理')
            return self.propose('card_pick','点击卡片',CARD_POINT,'click')
        if stage=='doors':return self.navigate(img,g,now,reader)
        self.last=None
        return None

    def record(self,move,now):
        name=self.pending
        if not name:return False
        if name=='dismiss_card':
            self.notices+=1
            self.last=self.pending=None
            self.until=now+1.5
            return True
        if name=='card_pick':
            self.card_clicks+=1
            # Centre click sent; next frame presses F to confirm.
            self.card_action='confirm'
        elif name=='card_f':
            # One full click+F round done.
            self.card_action=''
            self.card_rounds+=1
        elif name=='recast':self.card='recast'
        else:
            self.steps+=1
            if name=='search':self.searches+=1
            elif name.startswith('sidestep_'):
                self.stalls=0
                self.sidesteps+=1
                self.after=None
                self.cross_until=0.
            elif name=='threshold':
                self.threshold_turns+=1
                self.cross_until=0.
            elif name=='cross':
                self.cross_steps+=1
                self.cross_until=0.
                self.recover_at=now+1.25
            elif name in ('retreat','bypass'):
                self.back_steps+=1
                self.reposition_steps+=1
            else:
                point=self.last[2]
                self.after=point,move
                self.focus_kind=name
                if move in ('left','right'):self.align_steps+=1
                if move=='walk':
                    self.walks+=1
                    self.approaching=True
                    self.near_door=point[1]<135
                    if point[1]<168:self.cross_until=now+1.35
        self.last=self.pending=None
        self.waiting=''
        if name=='card_pick':
            # Click -> short settle, then F.
            self.until=now+CARD_PICK_DELAY
        elif name=='card_f':
            # F -> long wait for the page to finish before the next click.
            self.until=now+CARD_F_DELAY
        elif move.startswith('turn_'):
            self.until=now+(.12 if name=='search' else .16)
        else:
            self.until=now+(max(40,min(400,self.click_ms))/1000 if move in ('click','hotel_card') else .10)
        return True
