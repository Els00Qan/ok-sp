"""Offline, read-only SilverWiki facts. Account counts only come from the game."""
from functools import lru_cache
from dataclasses import dataclass
from project_paths import ASSETS
import json
import re
import unicodedata
from zipfile import BadZipFile

import cv2
import numpy as np

DATA=json.loads((ASSETS / 'silver_index.json').read_bytes())
ITEMS=DATA['items']
# Observed English names on Gauntlet cards or the selected inventory item.
# The assistant's display translations differ. Never infer a missing tier.
EN_ITEMS={
    '1':'Ounce','11300001':'Everburning Chainsword','11300002':'Embryo in a Bottle',
    '11201001':'The Science of All Things: Volume I',
    '11201002':'The Science of All Things: Volume II',
    '11201003':'The Science of All Things: Volume III',
    '11201004':'The Science of All Things: Volume IV',
    '12220001':'Paper Bookmark of Conspiracy','12230001':'Steel Bookmark of Deceit',
    '12240001':'Gold Bookmark of Simulation','12250001':'Crystal Bookmark of Provenance',
    '11740001':'Rectified High-Temp Concentrate','11740002':'Rectified Condensate Concentrate',
    '11740004':'Rectified Darkmatter Concentrate','11740006':'Rectified Essence Concentrate',
    '11401001':"Hero's Instinct",'11401002':"Hero's Insight",'11401003':"Hero's Gauntlet",
    '11402001':"Guardian's Instinct",'11402002':"Guardian's Insight",'11402003':"Guardian's Gauntlet",
    '11403001':"Outlaw's Instinct",'11403002':"Outlaw's Insight",
    '11403003':"Outlaw's Gauntlet",'11403004':"Outlaw's Legacy",
    '11404001':"Victim's Instinct",'11405001':"Saviour's Instinct",
}
TARGETS=DATA['targets']
ROLES=DATA['roles']
BY_ITEM={item:title for title,ids in TARGETS.items() for item in ids}
CENTRES={'gift':(342,640,938),'cards':(332,640,948)}
CARD_POLICIES=('balanced','damage','safe')
_OFFENSIVE_TAGS=('暴击','伤害','攻击','普攻','技能','绝技','高频','破韧','谐振','奇袭技')
_DEFENSIVE_TAGS=('护盾','治疗','生存','生命','减伤','恢复')


def valid_party(team):
    """Explicit rotations preserve each portrait ID, including both detectives."""
    return (isinstance(team,(list,tuple)) and len(team)==4
            and all(isinstance(rid,str) and rid in ROLES for rid in team)
            and len(set(team))==4)


def clean(text):
    return ''.join(unicodedata.normalize('NFKC',text).split())


def _cards(stage):
    index={}
    for cid,(title,attr) in DATA[stage].items():
        key=clean(title)
        # A name shared by different catalysts is not a stable identity.
        if key in index:
            index[key]=None
            continue
        score=attr if stage=='gift' else {
            '主控 · 增益':4,'主控 · 特效':3,'协战 · 增益':2,'协战 · 生存':1
        }.get(attr,0)
        index[key]=(cid,title,score)
    return index


CARD_INDEX={s:_cards(s) for s in CENTRES}


@dataclass(frozen=True)
class Offer:
    stage:str
    cid:str
    title:str
    base:int
    level:int=0
    previous:int=0

    @property
    def tags(self):
        return DATA['hotel_effects'][self.stage][self.cid]


def read_offers(stage,reader,img,*,retry=False):
    """Identify three cards. Same-name catalysts need both badges in their own column."""
    if stage not in CENTRES or reader is None:return None
    xs=CENTRES[stage]
    y1,y2=(265,305) if stage=='gift' else (264,325)
    slots=[[],[],[]]
    levels=[[],[],[]]
    scale=(3. if retry else 2.) if stage=='gift' else 1.75
    for text,x,y in reader.words(img,205,y1,1075,y2,.80,scale):
        if not y1<=y<y2:continue
        i=min(range(3),key=lambda j:abs(xs[j]-x))
        if abs(xs[i]-x)>60:continue
        text=clean(text)
        if stage=='cards' and abs(y-281)<10:
            lv=re.fullmatch(r'Lv([1-3])(?:[>›→]Lv([2-3]))?',text,re.I)
            if not lv:return None
            a,b=lv.groups()
            if b and int(b)!=int(a)+1:return None
            levels[i].append((int(b or a),int(a) if b else 0))
        else:
            # The recognizer mixes traditional and simplified glyphs on this row.
            if stage=='cards':text=text.replace('煙','烟')
            slots[i].append(text)
    if any(len(slot)!=1 for slot in slots):return None
    titles=[slot[0] for slot in slots]
    if len(set(titles))!=3:return None
    if stage=='gift' or not any(levels):
        cards=[CARD_INDEX[stage].get(t) for t in titles]
        # A thin stroke in 鸣铳 disappears at 2x on some frames. Use a fresh
        # full row at 3x only if the other two identities are unchanged.
        if stage=='gift' and not retry and cards.count(None)==1:
            other=read_offers(stage,reader,img,retry=True)
            if other and all(not card or card[0]==new.cid for card,new in zip(cards,other)):
                return other
        if not all(cards):return None
        return tuple(Offer(stage,*item) for item in cards)
    if not all(len(l)==1 for l in levels):return None
    # At the last upgrade the two badges move up to make room for the icons.
    rows=reader.words(img,205,420,1075,492,.80,1.75)
    result=[]
    for i,x in enumerate(xs):
        badges=sorted((u,y,clean(t)) for t,u,y in rows if abs(u-x)<115)
        if len(badges)!=2:return None
        (u,y,a),(v,z,b)=badges
        if abs(u-x+49)>20 or abs(v-x-49)>20 or abs(y-z)>6 or min(abs(y-443),abs(y-474))>9:
            return None
        matches=[(cid,name) for cid,(name,tag) in DATA['cards'].items()
                 if clean(name)==titles[i] and clean(tag)==a+'·'+b]
        if len(matches)!=1:return None
        result.append(Offer(stage,*matches[0],30,*levels[i][0]))
    return tuple(result)


class HotelBuild:
    """Per-stay evidence. Never carry a recognizer guess across stays."""
    def __init__(self):
        self.team=()
        self.sample=None
        self.next_scan=0.
        self.buffs={}
        self.interrupt()

    def interrupt(self):
        self.sample=None
        self.offers=self.picked=self.confirmed=None

    def observe_party(self,img,now):
        if now<self.next_scan or not isinstance(img,np.ndarray) or img.shape!=(720,1280,3):return
        # These are the hotel HUD slots, not the selected recommendation.
        # Only use known portraits seen twice. Empty slots add no affinity.
        ids=[]
        for x,y,s in ((130,534,21),(196,589,18),(149,658,18),(79,607,18)):
            crop=img[y-s:y+s,x-s:x+s]
            hit=portrait_hint(cv2.resize(crop,(42,43)),runtime=True)
            ids.append(hit[0] if hit else None)
        seen=tuple(ids)
        self.next_scan=now+.25
        if not seen[0] or len(set(filter(None,seen)))!=sum(bool(k) for k in seen):
            self.sample=None
            return
        if seen==self.sample:
            self.team=seen
            self.next_scan=now+5.
        elif self.team!=seen:self.team=()
        self.sample=seen

    def remember(self,offer,level):
        self.buffs[offer.stage,offer.cid]=level

    def observe_page(self,stage):
        # A click alone does not grant a buff. Require a delivered confirmation
        # followed by a different verified page. Ignore transient blank frames.
        if not stage:
            self.offers=self.picked=None
            return
        if self.confirmed and stage!=self.confirmed.stage:
            if stage in ('gift','cards','card_notice','souvenir','doors','shop_exit','approach','start'):
                self.remember(self.confirmed,self.confirmed.level or 1)
            self.confirmed=None
        if self.picked and stage!=self.picked.stage:self.picked=None
        if self.offers and stage!=self.offers[0].stage:self.offers=None

    def evaluate(self,offers,*,policy='balanced'):
        if not offers:return None,0
        if policy not in CARD_POLICIES:policy='balanced'
        traits={}
        for (stage,cid),level in self.buffs.items():
            for tag in DATA['hotel_effects'][stage][cid]:
                traits[tag]=max(level,traits.get(tag,0))
        # The upgrade row also proves existing buffs on mid-stay takeover.
        for card in offers:
            if card.previous:
                for tag in card.tags:traits[tag]=max(card.previous,traits.get(tag,0))
        main=ROLES[self.team[0]] if self.team else None
        partners=[ROLES[k] for k in self.team[1:] if k]
        def score(card):
            tags=card.tags
            value=card.base
            owner=DATA['exclusive'].get(card.cid) if card.stage=='gift' else None
            if owner:
                if not main or owner not in self.team:return -1
                value+=65 if owner==self.team[0] else 24
            if main:
                if main['element'] in tags:value+=28
                if any(p['element'] in tags for p in partners):value+=12
                if '技能' in tags and '战技' in main['role']:value+=8
                if '谐振' in tags and '谐振' in main['role']:value+=8
                if '奇袭技' in tags:value+=4*len(partners)
            # Prefer finishing an upgrade and reinforcing a mechanic in use.
            # Never count the offered next level as an already held buff.
            value+=9*card.previous+3*card.level
            linked=max((traits.get(t,0) for t in tags if t in ('高频','低频','破韧','持续')),default=0)
            if linked:value+=(45+15*linked if card.stage=='gift' else 8*linked)
            if any(t in traits for t in tags if t in ('普攻','技能','绝技','暴击','护盾','治疗')):value+=10
            if policy=='damage':
                if any(t in _OFFENSIVE_TAGS for t in tags):value+=12
                if any(t in _DEFENSIVE_TAGS for t in tags) and not any(t in _OFFENSIVE_TAGS for t in tags):value-=6
            elif policy=='safe':
                if any(t in _DEFENSIVE_TAGS for t in tags):value+=16
                if card.previous:value+=6
            return value
        scores=list(map(score,offers))
        best=max(range(len(offers)),key=lambda i:(scores[i],i==1))
        return (best,scores[best]) if scores[best]>0 else (None,scores[best])

    def choose(self,offers,*,policy='balanced'):
        best,_=self.evaluate(offers,policy=policy)
        return best


def card_choice(stage,reader,img,build=None,*,policy='balanced'):
    """Return a position only after all three identities have been resolved."""
    build=build or HotelBuild()
    from hdr_compat import read_hotel_offers_hdr
    offers=read_hotel_offers_hdr(stage,reader,img,read_offers)
    if offers and offers==build.offers:
        for card in offers:
            if card.previous:build.remember(card,card.previous)
    build.offers=offers
    best=build.choose(offers,policy=policy)
    if best is None:return None
    return CENTRES[stage][best],offers[best].title


def english_inventory_tab(words):
    if len(words)!=2:return
    (head,x,y),(text,u,v)=sorted(words,key=lambda w:w[2])
    if (clean(head)!='Inventory' or abs(x-96)>8 or abs(y-34)>4
            or abs(v-52)>5):return
    if clean(text)=='Motives' and abs(u-98)<=8:return '动机'
    if clean(text)=='EnhancementMaterials' and abs(u-146)<=10:return '养成材料'


def _english_material(rows):
    """Match both title lines (including the volume) above the type label."""
    if not 3<=len(rows)<=6:return
    *parts,kind,material=sorted(rows,key=lambda w:w[2])
    if (clean(kind[0])!='Enhancement' or clean(material[0])!='Materials'
            or abs(kind[1]-984)>8 or abs(material[1]-970)>8
            or not 121<=kind[2]<=147 or not 13<=material[2]-kind[2]<=21):return
    if not 102<=parts[0][2]<=118 or not 13<=kind[2]-parts[-1][2]<=25:return
    # A title can be split horizontally by OCR as well as wrapped.
    first=[p for p in parts if p[2]-parts[0][2]<=5]
    rest=parts[len(first):]
    if (any(not 940<=x<=1096 for _,x,_ in parts)
            or any(not 14<=y-parts[0][2]<=23 for _,_,y in rest)):return
    text=''.join(clean(t) for line in (first,rest) for t,_,_ in sorted(line,key=lambda w:w[1]))
    key=text.replace('’',"'").casefold()
    return next((item for item,name in EN_ITEMS.items() if item!='1' and clean(name).casefold()==key),None)


def _english_inventory_count(reader,img):
    # The detector drops small "x1" stacks. Read the full printed quantity
    # including x, then recognize the numeric portion independently. The
    # right edge must fit the number of digits, including any leading 1.
    recognise=getattr(getattr(reader,'ocr',None),'ocr',None)
    if not callable(recognise) or not isinstance(img,np.ndarray) or img.shape!=(720,1280,3):return
    ys,xs=np.where(img[195:220,938:1036].min(axis=2)>130)
    if not len(xs) or not 2<=xs.min()<=6 or ys.min()<2 or ys.max()>21:return
    right=938+int(xs.max())+1
    try:
        result=recognise(np.ascontiguousarray(img[197:217,938:right+4]),det=False,cls=False)
        if not result or not result[0] or len(result[0])!=1:return
        text,confidence=result[0][0]
        if not isinstance(text,str) or not .85<=confidence<=1:return
        value=re.fullmatch(r'[xX×]([1-9][0-9]{0,4})',clean(text))
        if not value:return
        digits=value[1]
        if abs(right-946-12*len(digits))>4:return
        if reader.read_digits(img[197:217,949:right+4])==digits:return int(digits)
    except (ValueError,TypeError,IndexError,RuntimeError,cv2.error):
        return


def _english_inventory(reader,img):
    first=None
    for scale in (2.,1.8,2.5,1.5,3.):
        rows=reader.words(img,931,90,1103,180,.86,scale)
        item=_english_material(rows)
        if not item:continue
        if first is None:
            first=item
            continue
        if first!=item:return
        count=_english_inventory_count(reader,img)
        if count:return item,count
        return


def read_inventory(reader,img):
    """Read the selected item's detail panel twice at different OCR scales."""
    words=reader.words(img,0,0,305,80,.80,1.8)
    if english_inventory_tab(words)=='养成材料':return _english_inventory(reader,img)
    header={clean(t) for t,_,_ in words}
    if '背包' not in header:return None
    by_name={clean(n):k for k,n in ITEMS.items()}
    readings=[]
    for scale in (2.,3.):
        rows=reader.words(img,925,85,1215,226,.86,scale)
        # The book title and tier often arrive as two boxes on one line.
        # Require the full item name, including its tier, at both scales.
        parts=sorted((x,y,clean(t)) for t,x,y in rows if 94<=y<=127 and x<1110 and clean(t)!='养成材料')
        if not parts or max(p[1] for p in parts)-min(p[1] for p in parts)>6:return None
        title=''.join(p[2] for p in parts)
        title=re.sub(r'^[《(]?万物研究》','《万物研究》',title)
        item=by_name.get(title)
        counts=[clean(t) for t,x,y in rows if 185<=y<=221 and x<1060]
        if not item or len(counts)!=1:return None
        m=re.fullmatch(r'[xX×]([1-9][0-9]{0,4})',counts[0])
        if not m:return None
        readings.append((item,int(m[1])))
    return readings[0] if readings[0]==readings[1] else None


@lru_cache(maxsize=1)
def _heads():
    with np.load(ASSETS / 'silver_heads.npz',allow_pickle=False) as data:
        return {s:data[s] for s in data.files}


def portrait_hint(crop,*,runtime=False):
    """Rank every known skin, including roles with no configured override."""
    if (not isinstance(crop,np.ndarray) or crop.shape!=(43,42,3)
            or crop.dtype!=np.uint8 or crop.std()<10):return None
    try:heads=_heads()
    except (OSError,ValueError,BadZipFile,EOFError):return None
    # The hero thumbnail in the right-hand slot and the top slot differs
    # slightly in scale. Compare a skin's best score, never two copies of it.
    variants=[cv2.resize(crop,(w,w+1),interpolation=cv2.INTER_AREA) for w in (21,23)]
    scores=[]
    for rid,r in ROLES.items():
        for sid in r['skins']:
            ref=heads.get(sid)
            if ref is None or ref.shape!=(15,15,3) or ref.dtype!=np.uint8:return None
            best=-2.
            for small in variants:
                _,corr,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(small,ref,cv2.TM_CCOEFF_NORMED))
                delta=cv2.absdiff(small[y:y+15,x:x+15],ref).mean()
                best=max(best,corr-delta/255)
            scores.append((best,rid,sid))
    if len(scores)<2:return None
    first,second=sorted(scores,reverse=True)[:2]
    threshold,margin=(.56,.12) if runtime else (.46,.10)
    if first[0]<threshold or first[0]-second[0]<margin:return None
    _,rid,sid=first
    return rid,sid
