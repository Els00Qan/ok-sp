"""Silver Palace daily pages and F2 training checks. Coordinates use 1280 x 720."""
from dataclasses import dataclass
from pathlib import Path
import re
import cv2
import numpy as np
from affairs import visible
from simple_combat import page

# Cross-checked with the local HUD and the two public dungeon catalogues in 使用说明.md.
GROUPS={
    '日常筹备':('实战锻炼','动机分析','资金筹集'),
    '潜质探索':('燃烧实验','凝结实验','电激实验','重力实验','辐射实验','纯化实验','腐化实验'),
    '行装整顿':('狼王的狩猎','督察的管制','乱党的骚动','滚石的炮火','异国的挑战','骑士的决斗','飞驰的灯影','逃犯的计谋'),
    '手法积累':('英雄的道路','护卫的刚韧','凶手的执意','亡者的谕示','救星的援手','证人的裁决'),
    '重案回顾':('永恒与瞬息','告别与焚毁')
}
TIER=('沿用游戏所选','一阶','二阶','三阶','四阶','五阶','六阶')
ALL_NAMES=sum(GROUPS.values(),())
DEFAULT_GROUP='日常筹备'
DEFAULT_NAME='实战锻炼'

@dataclass(frozen=True)
class Plan:
    launch:bool=True
    events:bool=True
    stages:bool=True
    gifts:bool=True
    pass_rewards:bool=True
    group:str=DEFAULT_GROUP
    name:str=DEFAULT_NAME
    tier:int=0
    budget:int=0
    double:bool=True
    guard:bool=True
    dodge:bool=True
    dodge_ms:int=200
    auto_combat:bool=True
    combat_background:bool=False
    estate:bool=False

    @property
    def unit(self):
        return 60 if self.group=='重案回顾' else 30

    def __post_init__(self):
        if self.name not in GROUPS.get(self.group,()) or self.tier not in range(7):
            raise ValueError('请重新选择历练分类、副本和难度')
        if type(self.budget)!=int or not 0<=self.budget<=240 or self.budget%self.unit:
            raise ValueError(f'预算需为 {self.unit} 的倍数，最多 240 点')
        if not any((self.events,self.stages,self.gifts,self.pass_rewards,self.estate,self.budget)):
            raise ValueError('请至少开启一项日常内容')

with np.load(Path(__file__).with_name('daily_hud.npz'),allow_pickle=False) as data:
    T={k:data[k] for k in data}

def has(g,key,q=.77,box=None):
    return visible(g,key,q,box,T)

def locate(g,key,box,q=.73):
    x,y,r,b=box
    t=T[key]
    h,w=t.shape
    roi=g[y:b,x:r]
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if score>=q and roi[v:v+h,u:u+w].std()>=max(4,.43*t.std()):
        return x+u+w//2,y+v+h//2

def gray(img):
    return cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)

def red(img,x,y,size=7):
    b,g,r=cv2.split(img[max(0,y-size):y+size+1,max(0,x-size):x+size+1])
    return np.count_nonzero((r>183)&(g<112)&(b<98))>=8

# The right-hand icon belongs to assistance. The top-left timed income and
# the left milestone panel are independent and must never be clicked here.
ESTATE=('estate_city','estate_list','estate_team')
def estate_page(g):
    if has(g,'estate_title') and has(g,'estate_tab') and has(g,'home'):
        if g[87:111,44:72].mean()>115:return 'estate_list'
    if has(g,'estate_city') and has(g,'estate_icon') and has(g,'home'):
        return 'estate_city'
    if has(g,'estate_select') and has(g,'estate_squad') and has(g,'estate_time'):
        return 'estate_team'
    return ''


_REPEAT={'一键派遣','再次派遣','重新派遣','一键再次派遣','一键重新派遣','一键协助','再次协助',
         '重新协助','一键再次协助','一键重新协助','一键派出','再次派出','继续协助','一键再派遣'}
_COLLECT={'收取','领取','一键收取','一键领取','全部领取','领取奖励','收取奖励','领取协助奖励','完成协助'}
_COST=re.compile(r'购买|支付|花费|加速|扣除|消耗|补充|兑换|付费|解锁|召回|刷新|提前结束')


def estate_choice(rows,can_collect=True,receipt=False):
    # Never accept a generic confirmation or a substring (e.g. 花费...再次派遣).
    if any(_COST.search(s) for s,_,_ in rows):return None
    repeat,claim=[],[]
    for s,x,y in rows:
        s=re.sub(r'\s+','',s)
        bottom=90<=x<=1220 and 510<=y<=697
        on_row=not receipt and 1058<=x<=1208 and 185<=y<=239
        if bottom or on_row:
            # Quantize small OCR jitter so stable() can compare fresh readings.
            point=(round(x/6)*6,round(y/6)*6)
            if s in _REPEAT:repeat.append(('repeat',*point))
            if can_collect and s in _COLLECT:claim.append(('collect',*point))
    choices=claim or repeat
    return choices[0] if len(choices)==1 else None


def estate_roster(g):
    # A turn is accepted only if the right-hand seat and its matching order
    # badge on a character card agree. A dim Begin button isn't enough.
    seats=[bool(locate(g,'estate_plus',(x-27,183,x+28,246),.82)) for x in (1046,1126)]
    if seats==[True,False]:return None
    count=2-sum(seats)
    selected={}
    available=[]
    for i in range(9):
        dx,dy=282*(i%3),170*(i//3)
        badge=(298+dx,55+dy,342+dx,102+dy)
        badges=[n for n in (1,2) if locate(g,'estate_'+str(n),badge,.88)]
        if badges:
            if len(badges)!=1 or badges[0] in selected:return None
            selected[badges[0]]=i
            continue
        if locate(g,'estate_joined',(50+dx,65+dy,187+dx,112+dy),.70):continue
        if locate(g,'estate_available',(138+dx,157+dy,305+dx,205+dy),.79):
            available.append((178+dx,153+dy))
    if set(selected)!=set(range(1,count+1)):return None
    if count==2:
        if has(g,'estate_ready',.81) and g[650:671,976:1027].mean()>190:
            return ('begin',1083,659)
        return None
    if not available:return ('manual',0,0)
    return ('pick'+str(count+1),*available[0])


def estate_action(img,reader,claimed=False):
    g=gray(img)
    state=estate_page(g)
    if state=='estate_city':return ('open',1225,110)
    if state=='estate_team':return estate_roster(g)
    receipt=claimed and has(g,'got')
    if state!='estate_list' and not receipt:
        if not claimed:return None
        # Some rewards have their own results header rather than 已获得.
        header=reader.words(img,323,33,960,244,.84,1.5)
        if not any(s in ('协助完成','协助结束','协助奖励','协助结算','获得奖励','已获得') for s,_,_ in header):
            return None
        receipt=True
    if not receipt and has(g,'estate_recall',.76):return ('busy',0,0)
    rows=list(reader.words(img,60,481,1244,705,.80,1.75))
    if not receipt:rows.extend(reader.words(img,994,145,1235,249,.79,2.5))
    else:rows.extend(reader.words(img,212,233,1060,480,.78,1.25))
    if any(_COST.search(s) for s,_,_ in rows):
        if any(s=='召回' for s,_,_ in rows):return ('busy',0,0)
        return ('manual',0,0)
    act=estate_choice(rows,not claimed,receipt)
    if act:return act
    if receipt:
        if has(g,'dismiss',.68):return ('dismiss',640,661)
        return None
    if has(g,'estate_free',.92) and has(g,'estate_offer',.79) and g[202:227,1068:1100].mean()<115:
        return ('offer',1131,214)
    # An unknown occupied row isn't a free slot, even if its state changed
    # between the animation and the next capture.
    return None


def scene(img):
    g=gray(img)
    if has(g,'got') and has(g,'dismiss',.68):return 'got'
    estate=estate_page(g)
    if estate:return estate
    if has(g,'pass_tasks') and has(g,'task_tab',.70):return 'pass_tasks'
    if has(g,'pass_track') and has(g,'track_tab',.70):return 'pass_track'
    if has(g,'pass_up',.79):return 'pass_up'
    if has(g,'reward') and has(g,'collect'):return 'claim'
    if has(g,'success') and has(g,'retry') and has(g,'exit'):return 'result'
    if has(g,'travel') and has(g,'map_reward'):return 'map'
    if has(g,'events'):
        if has(g,'first',.71):return 'first'
        if has(g,'opening',.71):return 'opening'
        return 'events'
    if has(g,'todo',.70):
        if has(g,'roam') and has(g,'levels',.68):return 'roam'
        if has(g,'training',.73) and has(g,'training_side',.63,(171,216,332,350)):return 'training'
        return 'todo'
    if has(g,'plan') and has(g,'plan_bar'):return 'plan'
    if has(g,'start',.78):return 'detail'
    return page(g)

def compact(img):
    # Right-hand shortcuts fold away after a battle. Require all three exploration cues.
    g=gray(img)
    return all(has(g,k,.70) for k in ('mini_alt','mini_tab','mini_h'))

def navigation(img):
    state=scene(img)
    if not state and compact(img):return 'world'
    return state

def menu_item(img,key):
    return scene(img)=='menu' and has(gray(img),'menu_'+key,.74)

def pass_reward(img,tab):
    # Ignore the nearby gold 解锁 and 等级购买 buttons and all individual items.
    if tab not in ('pass_tasks','pass_track') or scene(img)!=tab:return None
    dot=red(img,615 if tab=='pass_tasks' else 555,18,9)
    if not dot:return ()
    return locate(gray(img),'pass_all',(814,630,1266,688),.84)

def milestone(img):
    g=gray(img)
    if scene(img)!='roam':return None
    for i in range(5):
        y=459-round(i*57.5)
        if red(img,235,y-14) and has(g,'gift',.67,(194,y-23,245,y+24)):
            return (20*(i+1),219,y)
    return ()

def collected(img,tier):
    y=459-round((tier//20-1)*57.5)
    return scene(img)=='roam' and has(gray(img),'check',.73,(194,y-23,245,y+24)) and not red(img,235,y-14)

def event_reward(img,kind):
    # The fourteenth-day page and the opening-week page have different card spacing.
    if kind not in ('first','opening') or scene(img)!=kind:return None
    g=gray(img)
    if kind=='first':
        for y in (383,565):
            pt=locate(g,'claim_light',(602,y-27,1210,y+30),.80)
            if pt and red(img,pt[0]+32,pt[1]-89,14):return pt[0],pt[1]-54
    else:
        pt=locate(g,'claim_blue',(345,600,1264,660),.78)
        if pt and red(img,pt[0]+32,pt[1]-147,14):return pt[0],pt[1]-89
    return ()

def stage_reward(img):
    if scene(img)!='plan':return None
    pt=locate(gray(img),'plan_claim',(22,510,1245,615),.82)
    return pt if pt and red(img,pt[0]+101,pt[1]-269,12) else ()

def prompt(img,kind):
    g=gray(img)
    if kind not in ('open','take'):return False
    word=locate(g,kind,(694,357,800,397),.69)
    if not word and kind=='open':word=locate(g,'open_dim',(710,360,789,393),.74)
    if not word:return False
    return any(locate(g,k,(611,352,651,398),.70) for k in ('key','key_dim'))

def marker(img):
    # Only used immediately after a verified dungeon fight. Exclude the minimap.
    return locate(gray(img),'loot',(222,64,1090,386),.73)

def number(text):
    return re.sub(r'\s+','',text).replace('×','x').replace('X','x').replace('：',':')

def energy(v,img,area):
    rect={'claim':(1125,20,1220,55),'detail':(1056,26,1185,56),'training':(1005,24,1154,56)}[area]
    for s,_,_ in v.words(img,*rect,.76,3):
        m=re.fullmatch(r'(\d{1,3})/240\+?',number(s))
        if m and int(m[1])<=240:return int(m[1])

def cost(v,img,result=False):
    rect=(722,604,948,655) if result else (1037,603,1175,637)
    for text,_,_ in v.words(img,*rect,.75,3):
        m=re.fullmatch(r'消耗:?[^0-9]?(30|60)',number(text))
        if m:return int(m[1])

def detail(v,img):
    if scene(img)!='detail':return None
    for text,_,_ in v.words(img,952,56,1192,113,.75,2):
        text=number(text)
        m=re.fullmatch(r'(.+?)[·•.・]?(一阶|二阶|三阶|四阶|五阶|六阶)',text)
        if m and m[1] in ALL_NAMES:
            return m[1],TIER.index(m[2]),cost(v,img),energy(v,img,'detail')

def category(v,img,group):
    if scene(img)!='training':return None
    names=v.words(img,158,178,360,596,.73,3)
    matches=[(x,y) for s,x,y in names if s==group]
    return matches[0] if len(matches)==1 and len({s for s,_,_ in names if s in GROUPS})>=2 else None

def destination(v,img,name):
    if scene(img)!='training':return None
    # Cards show the name above and 前往 at their base. Some tabs instead list rows.
    # 日常筹备 / 潜质探索 use a compact grid of cards (3 across).
    grid=v.words(img,354,188,1119,583,.73,2)
    for s,x,y in grid:
        if s!=name:continue
        links=[(u,t) for text,u,t in grid if text=='前往' and abs(u-x)<54 and 69<t-y<109]
        if len(links)==1:return links[0]
    cards=v.words(img,354,188,1113,236,.73,3)
    for s,x,y in cards:
        if s!=name:continue
        buttons=v.words(img,354,526,1113,578,.75,3)
        dest=[(u,t) for text,u,t in buttons if text=='前往' and abs(u-x)<84]
        return dest[0] if len(dest)==1 else None
    rows=grid
    for s,x,y in rows:
        if s==name and x<720:
            dest=[(u,t) for text,u,t in rows if text=='前往' and u>840 and abs(t-y)<21]
            if len(dest)==1:return dest[0]

@dataclass(frozen=True)
class Bill:
    available:int
    unit:int
    selected:int
    maximum:int
    def choose(self,left,double):
        return min(self.maximum,2 if double else 1,min(left,self.available)//self.unit)

def bill(v,img):
    if scene(img)!='claim':return None
    g=gray(img)
    available=energy(v,img,'claim')
    if available is None:return None
    rows=v.words(img,446,293,697,442,.73,3)
    charges={}
    for s,x,y in rows:
        m=re.fullmatch(r'消耗[^0-9]{0,3}(\d{2,3})获取(2倍)?奖励',number(s))
        if m:
            slot=2 if m[2] else 1
            if abs(y-(320 if slot==1 else 408))>10 or slot in charges:return None
            charges[slot]=int(m[1])
    if charges.get(1) not in (30,60) or not has(g,'opt1',.76):return None
    if not has(g,'opt2',.76) or charges.get(2)!=charges[1]*2:return None
    checked=[i for i,y in ((1,319),(2,408)) if locate(g,'radio',(856,y-18,898,y+19),.88)]
    if len(checked)==1:return Bill(available,charges[1],checked[0],2)


def travel(v,img,plan):
    if scene(img)!='map':return None
    titles=v.words(img,922,20,1209,66,.76,3)
    prices=v.words(img,973,588,1197,636,.76,3)
    if not any(s==plan.name for s,_,_ in titles):return None
    if any(re.fullmatch(r'消耗[精体]力:?[^0-9]?'+str(plan.unit),number(s)) for s,_,_ in prices):
        return (1087,658)

def gate(v,img,plan):
    # The dungeon's floating name AND material family must both be present.
    words=v.words(img,293,104,960,392,.73,2)
    for s,x,y in words:
        if s==plan.name and any(t==plan.group and abs(u-x)<30 and 10<b-y<45 for t,u,b in words):
            return x,y

def receipt(v,img):
    if scene(img)!='result':return None
    count=2 if has(gray(img),'x2',.72,(300,256,972,504)) else 1
    charge=cost(v,img,True)
    if charge:return charge,count
