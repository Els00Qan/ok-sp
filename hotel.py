"""希尔伯特旅馆. Passive vision and decisions only; inputs go through the worker."""
import re
from pathlib import Path
import cv2
import numpy as np
from vision import Seen
from hotel_route import Route,card_row,PhoneEvent
from hotel_chest import Chest,offer,chest_prompt,panel
from hotel_setup import StaySetup,header,TIERS
from hotel_resume import DoorRecovery,PAUSE_LABEL

with np.load(Path(__file__).with_name('hotel_hud.npz'),allow_pickle=False) as data:
    T={k:data[k] for k in data}

MENU={'result':'退房离店','cards':'催化剂选择','gift':'礼宾卡选择','souvenir':'纪念品选择','shop':'商店','buy':'补给商店',
      'shop_exit':'补给商店出口','card_notice':'获得礼宾卡','finish':'已通关，请手动结算',
      'doors':'选择下一个房间','lobby':'等待房间交互','start':'开启战斗','approach':'靠近沙漏'}
PREFIX='希尔伯特旅馆 · '
# Both start the same run: 登记入住 from the top, 续订客房 mid-way. They share
# the same row as 终止并结算, so only an exact word match may be clicked.
ENTRY=('登记入住','续订客房')


def score(g,key):
    x,y=T['xy_'+key]
    t=T[key]
    h,w=t.shape
    roi=g[y-4:y+h+4,x-4:x+w+4]
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if q>.5 and roi[v:v+h,u:u+w].std()<.55*t.std():q=0.
    # The prefix changes with the tier. Match the shared 层级 / 难度
    # suffix independently, allowing one extra character in 窃语与秘辛.
    if key=='level' and q<.78:
        tail=t[:,62:]
        strip=g[y-4:y+h+4,x+62-5:x+w+23]
        _,quality,_,(dx,dy)=cv2.minMaxLoc(cv2.matchTemplate(strip,tail,cv2.TM_CCOEFF_NORMED))
        if quality>.72 and strip[dy:dy+h,dx:dx+tail.shape[1]].std()>=.55*tail.std():
            q=max(q,quality)
    return q


# 选择角色 and 选择办理入住的房间 are not card pages.
CARD_TITLES={'催化剂选择':'cards','礼宾卡选择':'gift','纪念品选择':'souvenir'}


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
    # A resumed fight replaces 与目标交互后开启战斗 with just 开启战斗.
    # Only read it on the hotel HUD. F still needs the separate prompt and key.
    if stage=='lobby' and v is not None and not timed_battle(g):
        words=v.words(img,32,182,230,225,.82,2)
        if any(s=='开启战斗' and 65<x<105 and abs(y-204)<10 for s,x,y in words):
            prompt,key=score(g,'start'),score(g,'key')
            if prompt>.79 and key>.74:return 'start'
            if prompt<.52 and key<.55:return 'approach'
    return stage


def finish_objective(v,img):
    # The optional stamina chest is present in earlier rooms too.
    if v is None:return False
    if not any(t in ('交互后结算本局','交五后结算本局') for t,_,_ in v.words(img,23,145,326,227,.75,2)):
        return False
    progress=''.join(t for t,_,_ in v.words(img,19,95,106,128,.75,2.5))
    return progress in ('8/8','12/12')


def door_objective(v,img,g):
    # A bright stripe behind the task text can spoil the whole HUD patch.
    # Only check the objective inside an already verified hotel room.
    quality=score(g,'doors')
    if v is None or quality<.40:return False
    line=''.join(t for t,_,_ in v.words(img,33,185,216,222,.65,2.5))
    if '选择' not in line or '房间' not in line:return False
    # At the merchant, the floating label can overlap the middle of the
    # objective. Require a stronger template and both undamaged ends.
    # On bright wallpaper OCR can drop just 门 although both ends and the
    # objective icon are clear. Keep the exact remaining sentence in this case.
    return ('门进入' in line or (quality>.63 and '扇门进' in line)
            or (quality>.73 and line=='选择一扇进入下一房间'))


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
    if score(g,'boss')>.70 and score(g,'boss_title')>.82:return 'boss'
    return ''


def boss_health(g):
    # Width of the bright part of the bar, excluding trailing red damage.
    bar=g[50:55,447:834]
    width=int(np.count_nonzero((bar>166).sum(axis=0)>=3))
    if width<3:return None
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
        self.stalled=0
        self.strafe=False
        self.until=0.

    def observe(self,img,g,now,reader=None):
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
        self.last=target
        if target is None:
            return Seen(PREFIX+'等待沙漏进入画面')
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
            return Seen(PREFIX+'已靠近沙漏，等待 F 开启战斗',point=point)
        return Seen(PREFIX+'跑向沙漏','walk' if h<76 else 'near',point)

    def record(self,action,now):
        self.steps+=1
        self.after=self.last,action.startswith('turn_') or action in ('left','right')
        self.last=None
        self.until=now+.10


class Entry:
    """Wait for the start button, click it once, then hand over to room().

    The click is latched for the rest of the session. Repeated frames, capture
    gaps and Hotel.interrupt() must never press it a second time, because the
    room HUD can stay unrecognised after a successful click and a second press
    would restart the run. A future loop that plays several runs must clear the
    latch from the checkout (result) stage; this module deliberately has no way
    to reset it.
    """
    def __init__(self):
        self.clicked=False
        self.at=self.probed=-100.
        self.word=''
        self.target=None
        self.sent=set()
        self.drops=''
        self.setup=StaySetup()
        self.blocked=''
        self.halted=False
        self.until=0.

    def interrupt(self):
        self.target=None
        self.blocked=''
        self.halted=False

    def candidate(self,img,v,g,cfg):
        return self.setup.choose(v,img,g,cfg,self.sent,self.drops)

    def observe(self,img,v,now,g,cfg):
        if self.clicked:
            message='等待进入房间' if now-self.at<25 else '尚未确认房间，请手动检查，未重复入住'
            return Seen(PREFIX+self.word+' · '+message)
        if now<self.until:return Seen(PREFIX+'等待入口更新')
        if self.target is None and now-self.probed<.65:
            return Seen(PREFIX+'请确认层级、难度和编队，等待登记入住或续订客房')
        self.probed=now
        prior=self.target
        found=self.candidate(img,v,g,cfg)
        self.target=None
        if self.setup.reason:
            self.halted=self.blocked==self.setup.reason
            self.blocked=self.setup.reason
            return Seen(PREFIX+self.blocked)
        self.blocked=''
        if not found:
            if self.drops and '确认通关奖励' not in self.sent:
                return Seen(PREFIX+'等待核对通关奖励 · '+self.drops+'，请显示层级或选择奖励页')
            return Seen(PREFIX+'请确认层级、难度和编队，等待登记入住或续订客房')
        word,point=found
        if word in self.sent:
            return Seen(PREFIX+word+'后页面未变化，请手动检查')
        self.target=found
        if prior and prior[0]==word and max(abs(a-b) for a,b in zip(prior[1],point))<=6:
            self.word=word
            return Seen(PREFIX+word,'click',(point[0]*2,point[1]*2))
        return Seen(PREFIX+'核对'+word)

    def record(self,now):
        self.sent.add(self.word)
        self.target=None
        self.until=now+1.2
        self.clicked=self.word in ENTRY
        self.at=now


class Checkout:
    """One way out. Never re-enter setup while the result is loading."""
    def __init__(self):
        self.recovery=DoorRecovery()
        self.phase=''
        self.halted=False
        self.sent=set()
        self.steps=self.turns=self.backs=0
        self.until=0.
        self.last=None

    def begin(self,stage,now):
        self.phase=stage
        self.deadline=now+(90 if stage=='finish' else 25)
        return Seen(PREFIX+'已通关，准备退房')

    def stop(self,text):
        self.halted=True
        return Seen(PREFIX+text)

    def confirm(self,key,text,move,point):
        old=self.last
        self.last=key,point
        if key in self.sent:return Seen(PREFIX+'等待退出画面更新')
        if not old or old[0]!=key or max(abs(a-b) for a,b in zip(old[1],point))>24:
            return Seen(PREFIX+'核对'+text)
        if key=='world':return self.stop('已退房并返回大世界')
        return Seen(PREFIX+text,move,tuple(2*n for n in point))

    def record(self,now):
        key,_=self.last
        self.last=None
        self.until=now+(.12 if key=='scan' else .24)
        if key=='walk':self.steps+=1
        elif key=='back':self.backs+=1
        elif key in ('align','scan'):self.turns+=1
        else:
            self.sent.add(key)
            self.phase='result' if key=='door' else 'return'
            self.until=now+1.4
            self.deadline=now+45

    def approach(self,v,img):
        if chest_prompt(v,img):
            if self.backs>=9:return self.stop('宝箱挡住退房门，请手动退房')
            return self.confirm('back','后退离开宝箱','back',(640,375))
        if any(s=='退房离店' and abs(x-718)<45 and abs(y-375)<12
               for s,x,y in v.words(img,642,346,794,404,.75,2)):
            return self.confirm('door','退房离店','F',(632,375))
        if self.turns>=65 or self.steps>=37:return self.stop('未能靠近退房门，请手动退房')
        # A distant, partially visible caption can guide the camera only.
        doors=[(x,y) for s,x,y in v.words(img,0,18,1280,440,.61,1.55)
               if s.startswith('退房') or s.endswith('房离店')]
        if not doors:
            # After the boss the view can tilt upward: a distant exit sits
            # below the old crop and right next to a different chest label.
            doors=[(x,y) for s,x,y in v.words(img,0,230,1280,470,.60,2.4)
                   if s=='退房离店']
        if len(doors)!=1:return self.confirm('scan','寻找退房门','turn_left',(436,190))
        x,y=doors[0]
        # Hotel yaw has a higher gain than daily navigation.
        if abs(x-532)>68:
            return self.confirm('align','对准退房门','turn_left' if x<532 else 'turn_right',
                                (640+round((x-532)*.55),y))
        return self.confirm('walk','靠近退房门','near' if y<140 else 'walk',(x,y))

    def observe(self,v,img,stage,now):
        from daily_vision import navigation
        if now>=self.deadline:return self.stop('未确认退房进度，请手动检查')
        if now<self.until or v is None:return Seen(PREFIX+'等待退房画面更新')
        if self.phase=='finish' and stage=='finish':return self.approach(v,img)
        if self.phase!='return' and (self.phase=='result' or stage=='result'):
            buttons=v.words(img,440,630,865,690,.75,2)
            def button(name,cx):
                return any(t==name and abs(x-cx)<36 and abs(y-659)<15 for t,x,y in buttons)
            if button('退出',530) and button('重新挑战',751):
                return self.confirm('exit','退出结算','click',(530,659))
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


class Hotel:
    def __init__(self,chest=None,checkout=None):
        self.chest=chest or Chest()
        self.verified_until=-100.
        self.started=False
        self.path=Approach()
        self.until=0.
        self.count=None
        self.next_count=None
        self.hp_samples=[]
        self.boss_low=None
        self.kind=''
        self.changed=0.
        self.last_valid=-100.
        self.route=Route()
        self.phone=PhoneEvent()
        self.entry=Entry()
        self.checkout=checkout or Checkout()
        self.recovery=self.checkout.recovery
        self.start_at=-100.
        self.start_attempts=0
        self.stage=''
        self.session_seen=False
        self.attack_blocked=False
        self.last_retry=-100.
        self.hp_read_at=-100.
        self.reward_page=False
        self.interrupt()

    def interrupt(self):
        self.route.interrupt()
        self.recovery.interrupt()
        self.phone.pending=None
        self.checkout.last=None
        self.chest.interrupt()
        self.entry.interrupt()
        self.stage=''
        self.hits=self.start_hits=self.result_hits=0
        self.path.last=None
        self.last_frame=self.read_at=-100.
        self.current=None
        self.recheck_count=None

    @property
    def manual_finish(self):
        return self.result_hits>=2 and not self.checkout.phase

    def retry_hold(self,now):
        # A posted button can be lost across a room load or a stagger. Only
        # re-arm on a fresh timed battle with a confirmed count or boss HP.
        if self.attack_blocked or self.last_valid!=now or now-max(self.changed,self.last_retry)<8:
            return False
        if self.kind=='boss':
            if not self.boss_low or self.hp_read_at!=now:return False
        elif (self.kind!='normal' or not self.count or self.current!=self.count
                or self.count[0]>=self.count[1]):
            return False
        self.last_retry=now
        return True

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

    def observe(self,img,battle,v,cfg,now):
        self.attack_blocked=True
        self.reward_page=False
        if img is None:
            self.interrupt()
            return Seen(PREFIX+'需要至少 1280 × 720 的游戏窗口')
        if now-self.last_frame>1.25:
            self.interrupt()
        self.last_frame=now
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        if self.recovery.phase:
            if battle:return self.recovery.stop('恢复期间出现战斗，请手动核对进度')
            seen=self.recovery.observe(v,img,g,room_objective(g,v,img),now)
            if not self.recovery.phase:
                self.route=Route()
                self.path=Approach()
                self.started=False
                self.start_attempts=self.start_hits=0
                self.session_seen=True
            return seen
        if battle or self.checkout.phase:self.recovery.interrupt()
        if self.checkout.phase:
            if battle:return self.checkout.stop('退房期间检测到战斗，请手动检查')
            stage=room(g)
            if stage=='lobby' and finish_objective(v,img):stage='finish'
            if not stage and panel(v,img):
                return self.checkout.stop('退房期间出现住宿激励页，未领取')
            return self.checkout.observe(v,img,stage,now)
        if battle:
            self.chest.interrupt()
            self.result_hits=0
            self.stage=''
        if not battle:
            stage=room_objective(g,v,img) if cfg.get('hotel_start') else room(g)
            if stage not in ('doors','lobby',''):self.recovery.interrupt()
            from daily_vision import has,prompt
            if has(g,'reward') and has(g,'collect'):
                self.interrupt()
                self.reward_page=True
                return Seen(PREFIX+'奖励领取页，已暂停，请手动处理')
            if stage=='lobby' and finish_objective(v,img):
                stage='finish'
            if (stage in ('lobby','') and cfg.get('hotel_route') and cfg.get('hotel_start')
                    and cfg.get('hotel') and (stage or self.session_seen) and not self.chest.phase):
                event=self.phone.observe(img,g,v,now)
                if event:
                    self.recovery.interrupt()
                    self.session_seen=True
                    self.stage='phone'
                    self.route.interrupt()
                    return event
            else:self.phone.pending=None
            if (stage not in ('result','finish','cards','gift','souvenir','shop','card_notice')
                    and self.battle_obscured(now)):
                self.recheck_count=None
                self.route.interrupt()
                return Seen(PREFIX+'战斗画面被遮挡，等待恢复')
            self.recheck_count=None
            if stage in ('lobby','buy') and cfg.get('hotel_route') and (
                    score(g,'doors')>.74 or door_objective(v,img,g)):
                stage='shop_exit' if stage=='buy' else 'doors'
            if not stage and cfg.get('hotel_route') and score(g,'level')>.76 and door_objective(v,img,g):
                stage='doors'
            if stage!='doors':self.recovery.interrupt()
            # A chest can replace the door objective text while keeping the
            # room HUD in the lobby state. Let the bounded chest state machine
            # verify the page instead of leaving both door and chest idle.
            chest_stage='doors' if stage=='lobby' else stage
            chest=self.chest.observe(v,img,g,chest_stage,cfg,now)
            if chest:
                self.recovery.interrupt()
                self.session_seen=True
                self.stage='chest'
                self.result_hits=self.start_hits=0
                self.reward_page=self.chest.halt
                self.route.interrupt()
                self.entry.interrupt()
                return chest
            if stage not in ('doors','buy','finish','shop_exit') and prompt(img,'take'):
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
            if stage!=self.stage:self.result_hits=0
            self.stage=stage
            if stage:
                self.entry.target=None
                self.session_seen=True
            if stage in ('cards','gift','souvenir','shop','doors','shop_exit','result','buy'):
                self.started=False
                self.start_attempts=0
                self.path=Approach()
            self.result_hits=self.result_hits+1 if stage in ('result','finish') else 0
            self.hits=0
            self.current=None
            self.start_hits=self.start_hits+1 if stage=='start' else 0
            if stage!='approach':self.path.last=None
            if stage in ('result','finish'):
                self.verified_until=-100.
                self.route.interrupt()
                if all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route','hotel_return')):
                    if self.result_hits>=2:return self.checkout.begin(stage,now)
                    return Seen(PREFIX+'核对通关进度')
                return Seen(PREFIX+MENU[stage])
            elif stage in ('start','approach','lobby','doors','buy','shop_exit'):
                self.verified_until=now+15
            if stage:
                self.kind=''
                self.count=None
                self.read_at=-100.
            if cfg.get('hotel') and cfg.get('hotel_start') and cfg.get('hotel_route') and not stage and not self.session_seen:
                self.route.interrupt()
                self.entry.drops=cfg.get('hotel_drops','') if offer(cfg,0,240) else ''
                start=self.entry.observe(img,v,now,g,cfg)
                if start:return start
            if cfg.get('hotel_route') and cfg.get('hotel_start') and cfg.get('hotel'):
                self.route.click_ms=cfg.get('hotel_click_ms',100)
                route=self.route.observe(img,g,stage,now,v)
                if stage=='doors' and v is not None and now>=self.route.until:
                    recovery=self.recovery.watch(self.route.floor,
                        self.route.searching and not timed_battle(g) and
                        (score(g,'doors')>.80 or door_objective(v,img,g)),now)
                    if recovery:return recovery
                if route:return route
            if stage in ('approach','start') and cfg.get('hotel_start'):
                if self.started:
                    # Only retry on a fresh, stable F prompt. No walking during loading.
                    if now-self.start_at<3.0:return Seen(PREFIX+'已触发沙漏，等待战斗')
                    if self.start_attempts>=2 or stage!='start':
                        return Seen(PREFIX+'未确认开战，请手动检查沙漏')
                    if self.start_hits<2:return Seen(PREFIX+'再次核对沙漏提示')
                    return Seen(PREFIX+'再次开启战斗','F',(1260,752))
                if stage=='start':
                    return Seen(PREFIX+'开启战斗','F' if self.start_hits>=2 else '',(1260,752))
                return self.path.observe(img,g,now,v)
            return Seen(PREFIX+(MENU[stage]+' · 等待手动操作' if stage else '等待限时战斗'))
        self.route.interrupt()
        self.start_hits=0
        self.path.last=None
        kind=timed_battle(g)
        if not kind:
            self.recheck_count=None
            self.hits=0
            self.current=None
            self.attack_blocked=now>self.verified_until or now-self.last_valid>2
            return Seen(PREFIX+'等待限时击败目标')
        # Effects can hide the timer for longer than the eight-second proof.
        # A brief recovery requires two matching frames of the same confirmed
        # multi-enemy objective. Never use it to start an unknown challenge.
        recovered=False
        if now>self.verified_until:
            self.hits=0
            previous=self.recheck_count
            self.recheck_count=None
            if (cfg.get('hotel_route') and kind==self.kind=='normal' and self.count
                    and self.count[1]>1 and self.verified_until>=self.last_valid
                    and now-self.last_valid<=16):
                count=read_count(v,img)
                if count and count[1]==self.count[1] and self.count[0]<=count[0]<count[1]:
                    self.recheck_count=count
            if not self.recheck_count:return Seen(PREFIX+'请先显示旅馆房间进度')
            if self.recheck_count!=previous:return Seen(PREFIX+'重新核对旅馆击败计数')
            recovered=True
            self.current=self.count=self.next_count=self.recheck_count
            self.read_at=self.changed=now
        self.recheck_count=None
        self.session_seen=True
        self.started=False
        self.start_attempts=0
        self.route.reset_door()
        self.route.card=self.route.card_action=self.route.card_stage=''
        self.route.card_clicks=self.route.card_rounds=0
        self.verified_until=now+8
        if self.kind!=kind or (now-self.last_valid>4 and not recovered):
            self.kind=kind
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
            return Seen(PREFIX+title,move,point)
        if kind=='boss':
            hp=boss_health(g)
            if hp is None:return Seen(PREFIX+'等待确认首领血条')
            self.hp_read_at=now
            self.track_health(hp,now)
            label=PREFIX+f'雷可司·督察 · 约 {hp}%'
        else:
            if self.current is None or now-self.read_at>=.32:
                self.read_at=now
                self.current=read_count(v,img)
                if self.current is not None:
                    # Effects can briefly turn 0/24 into 9/24. Never advance
                    # the watchdog's high-water mark on a single OCR result.
                    if self.current==self.next_count and (self.count is None or self.current[1]!=self.count[1] or self.current[0]>self.count[0]):
                        self.changed=now
                        self.count=self.current
                    self.next_count=self.current
            if self.current is None:
                return Seen(PREFIX+'等待确认击败计数')
            done,total=self.current
            label=PREFIX+f'击败 {done}/{total}'
            if total==1:
                self.track_health(boss_health(g),now)
                label=PREFIX+f'精英战斗 · 击败 {done}/1'
            if done==total:
                self.attack_blocked=True
                return Seen(label+' · 已完成')
        long_fight=kind=='boss' or total==1 or total>=10
        limit=42 if cfg.get('hotel_route') and long_fight else 18
        if now-self.changed>limit:
            if cfg.get('hotel_route') and cfg.get('auto_combat'):
                # No kill during a long wave is not proof combat has ended.
                # The worker still requires a live combat HUD and fresh input.
                return Seen(label+' · 暂无进展，继续普攻')
            self.attack_blocked=True
            return Seen(label+' · 无进展，等待手动接管')
        if self.hits<2 or now<self.until:return Seen(label)
        return Seen(label+' · 普攻','attack')

    def record(self,seen,now):
        if seen.label==PAUSE_LABEL or self.recovery.phase:
            self.recovery.record(now)
            self.route.interrupt()
            self.last_frame=now
            return
        if self.stage=='phone' and seen.action=='click' and self.phone.pending:
            self.phone.record(now)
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
            if self.entry.word=='登记入住':
                self.chest.new_stay(self.entry.drops)
            self.entry.record(now)
            self.last_frame=now
            return
        if self.route.record(seen.action,now):
            # A walk itself takes 460 ms. Measure capture gaps from mouse/key release.
            self.last_frame=now
            return
        if seen.action=='F' and self.stage=='start':
            self.started=True
            self.start_attempts+=1
            self.start_at=now
            self.start_hits=0
        elif seen.action in ('walk','near','turn_left','turn_right','left','right'):
            self.path.record(seen.action,now)
        self.until=now+{'guard':.32,'dodge':.32,'F':.50}.get(seen.action,.16)
