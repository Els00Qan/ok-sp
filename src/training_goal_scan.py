"""Read the in-game training list. Amounts are deficits, never bag balances."""
from dataclasses import dataclass
import re

import cv2
import numpy as np

import daily_vision as dv
import game_text
import gauntlet_text
from silver_match import ROLES, TARGETS, clean, portrait_hint
from training_batch import WEEKLY

_GROUP={name:group for group,names in dv.GROUPS.items() for name in names}
_ROLE_IDS={r['name']:rid for rid,r in ROLES.items()}
# Only spellings attested on the English Training Target card. A label can
# veto a mismatching portrait but cannot establish the role on its own.
_EN_TARGET_NAMES={'1502':'gratia'}
SCROLL_POINT=(640,360)
MAX_PAGES=32
MAX_GAP_DIGITS=7
MAX_GAP=10**MAX_GAP_DIGITS-1
_DEFAULT_GAP_DIGITS=5
_LONG_GAP_TARGET='资金筹集'
_GAP_RE=re.compile(r'[1-9][0-9]{0,%d}'%(MAX_GAP_DIGITS-1))
_GROUPED_GAP_RE=re.compile(r'[1-9][0-9]{0,2}(?:,[0-9]{3})+')


def _gap_digits(name):
    # Only Funds Gathering may show a six/seven-digit deficit. Other rows
    # keep the five-digit ceiling used by the rest of the training list.
    return MAX_GAP_DIGITS if name==_LONG_GAP_TARGET else _DEFAULT_GAP_DIGITS


@dataclass(frozen=True)
class GoalRow:
    name:str
    amounts:tuple[tuple[str,int],...]
    weekly:int|None=None


@dataclass(frozen=True)
class GoalScan:
    role:str
    filtered:bool
    rows:tuple[GoalRow,...]


@dataclass(frozen=True)
class GoalPage(GoalScan):
    signature:tuple


class GoalScanError(RuntimeError):
    """A partial or changing list cannot authorize a run."""


def _english_sidebar(reader,img):
    # The list moves up to 24 px when Case Review is selected. The target
    # portrait follows the label, not the material list on the right.
    words=reader.words(img,184,182,298,249,.82,1.5)
    if len(words)!=2 or game_text.risk(words):return
    (label,x,y),(name,u,t)=sorted(words,key=lambda word:word[2])
    # Inactive cards can lose the last stroke of Target. Never accept
    # "Targer" itself; resample just the heading on a different grid.
    if game_text.token(label)=='trainingtarger':
        other=reader.words(img,189,183,302,245,.82,1.5)
        if len(other)!=2:return
        (label,a,c),(role,_,v)=sorted(other,key=lambda word:word[2])
        if role!=name or max(abs(a-x),abs(c-y),abs(v-t))>4:return
    if (game_text.token(label)!='trainingtarget' or abs(x-249)>9
            or not 192<=y<=223 or not 12<=t-y<=20 or not 210<=u<=260
            or not re.fullmatch(r"[a-z][a-z.’'\-]{1,22}",game_text.token(name))):return
    # Game names and the assistant's display translations differ. Resolve
    # the exact role ID from the same portrait as used on the combat HUD.
    top=max(180,y-17)  # Keep the top-cropped card clear of the Agenda tabs.
    hint=portrait_hint(img[top:top+43,307:349],runtime=True)
    if not hint:return
    if any((hint[0]==rid)!=(game_text.token(name)==label)
           for rid,label in _EN_TARGET_NAMES.items()):return
    return (x,y),hint[0]


def _sidebar(reader,img):
    if dv.scene(img)!='training':return
    if dv.has(dv.gray(img),'en_gauntlets',.80):return _english_sidebar(reader,img)
    words=reader.words(img,185,196,300,255,.82,3)
    entries=[(x,y) for s,x,y in words if clean(s)=='培养目标' and abs(x-232)<12 and abs(y-217)<9]
    roles=[_ROLE_IDS[clean(s)] for s,x,y in words
           if clean(s) in _ROLE_IDS and abs(y-235)<8]
    if len(entries)==len(roles)==1:return entries[0],roles[0]


def _header(reader,img):
    entry=_sidebar(reader,img)
    if not entry:return
    if dv.has(dv.gray(img),'en_gauntlets',.80):
        words=reader.words(img,355,190,642,228,.83,1.8)
        if len(words)!=1:return
        s,x,y=words[0]
        if (game_text.token(s).rstrip('.')!='materialsstillneededfortraining'
                or abs(x-493)>12 or abs(y-212)>6):return
    elif not any(clean(t)=='培养还需获取资源' and abs(x-433)<12 and abs(y-211)<7
                 for t,x,y in reader.words(img,355,190,565,228,.83,2)):return
    # The filter stays where the user left it. Do not mix two different lists.
    g=dv.gray(img[206:216,1063:1096])
    side=float(np.median(g[:,:9]))-float(np.median(g[:,-10:]))
    if abs(side)<35:return
    return entry[1],side<0


def _bands(img):
    # The 85 px right border moves with its card. A header, a partial card
    # at the top or a clipped weekly cost at the bottom is not a complete row.
    g=dv.gray(img[225:526,1095:1099])
    lit=(np.median(g,axis=1)>=80).astype(np.int8)
    edges=np.flatnonzero(np.diff(np.r_[0,lit,0])).reshape(-1,2)
    return tuple((int(a)+225,int(b)+225) for a,b in edges if b-a>=4)


def _tier(img,x,y):
    # Titles determine the item family, the bottom stripe determines quality.
    # Missing tiers collapse to the right, so the icon index is not a grade.
    rgb=np.median(img[y+20:y+29,x-16:x+16],axis=1)
    b,g,r=rgb[np.ptp(rgb,axis=1).argmax()]
    if max(r,g,b)<130:return None
    if g>r+35 and g>b+24:return 0
    if b>g+22 and g>r+20:return 1
    if b>r+22 and r>g+19:return 2
    if r>g+18 and g>b+40:return 3
    return -1


def _number_text(text,max_digits=MAX_GAP_DIGITS):
    if not isinstance(text,str):return ''
    value=clean(text)
    if ',' in value or '，' in value:
        grouped=value.replace('，',',')
        if not _GROUPED_GAP_RE.fullmatch(grouped):return ''
        value=grouped.replace(',','')
    if len(value)>max_digits:return ''
    return value if _GAP_RE.fullmatch(value) else ''


def _number_left(img,x,y):
    # 资金筹集 and other single-material rows leave the slots on the left
    # empty, so a long deficit can extend there. With an occupied neighbour,
    # keep the narrow crop; widening it would include that card's number and
    # could join two unrelated material gaps.
    if (isinstance(img,np.ndarray) and img.ndim==3 and x>=63
            and 0<=y and y+29<=img.shape[0] and x+28<=img.shape[1]):
        # The neighbour's number ends near x-38; x-34 leaves a clear gap
        # while still giving a seven-digit number enough horizontal room.
        if _tier(img,x-63,y) is not None:return x-34
    return x-48


def _corner_digits(reader,img,x,y,max_digits=MAX_GAP_DIGITS):
    # The detector sometimes skips a small white "17" against purple. Locate
    # the entire number before using recognition-only OCR. Cutting the left
    # edge of a stack (17 -> 7) would let a different deficit pass twice.
    if not isinstance(img,np.ndarray) or not hasattr(reader,'read_digits'):return
    if img.ndim!=3 or y<0 or y+23>img.shape[0] or x+26>img.shape[1]:return
    crop_left=_number_left(img,x,y) if max_digits>5 else x-24
    corner=img[y+9:y+22,crop_left:x+26]
    if corner.shape!=(13,x+26-crop_left,3):return
    _,_,stats,_=cv2.connectedComponentsWithStats(np.uint8(corner.min(axis=2)>130))
    glyphs=sorted((int(u),int(w)) for u,_,w,h,area in stats[1:]
                  if area>=3 and 2<=w<=10 and h>=9)
    if (not 1<=len(glyphs)<=max_digits or len(glyphs)!=sum(stats[1:,4]>=3)
            or not x+21<=crop_left+glyphs[-1][0]+glyphs[-1][1]<=x+25
            or glyphs[0][0]<3
            or any(not 1<=u-l-w<=5 for (l,w),(u,_) in zip(glyphs,glyphs[1:]))):return
    left=crop_left+glyphs[0][0]
    text=reader.read_digits(img[y+7:y+23,left-2:x+26])
    if (not isinstance(text,str) or len(text)>max_digits or not _GAP_RE.fullmatch(text)
            or len(text)!=len(glyphs)):return
    if reader.read_digits(img[y+8:y+23,left-1:x+25])==text:return int(text)


def _gap_reading(words,x,y,crop_left,max_digits=MAX_GAP_DIGITS):
    if any(not isinstance(s,str) or abs(t-y-16)>4 for s,u,t in words):return
    ordered=sorted(words,key=lambda w:w[1])
    if len(ordered)==1:
        s,u,t=ordered[0]
        value=_number_text(s,max_digits)
        if not value:return
        digits=len(value)
        if digits<=5:
            half=digits*4.5
            if (abs(u-(x+25-half))>5
                    or u-half<crop_left-8 or u+half>x+32):return
        else:
            # Long deficits stay right-aligned but the icon font narrows
            # them to roughly 6 px per digit instead of 9 px. Allow that
            # compressed span without changing the crop or short-number rules.
            tight=digits*3.0
            loose=digits*4.5
            if (not (x+25-loose-7<=u<=x+25-tight+7)
                    or u-loose<crop_left-8 or u+tight>x+32):return
        return int(value)
    # A 6-7 digit amount can be split into several boxes by the detector.
    # Only accept a fully numeric, single-baseline split whose combined span
    # is a long deficit; a pair of ordinary amounts must stay ambiguous.
    parts=[clean(s) for s,u,t in ordered]
    if any(not re.fullmatch(r'[0-9]+',part) for part in parts):return
    value=_number_text(''.join(parts),max_digits)
    if not value or not 6<=len(value)<=max_digits:return
    if max(t for _,_,t in ordered)-min(t for _,_,t in ordered)>2:return
    # Numeric boxes must touch at a plausible digit pitch. Disallow
    # overlaps and unrelated counters on the same baseline.
    for (left_word,right_word),(a,b) in zip(zip(ordered,ordered[1:]),zip(parts,parts[1:])):
        pitch=(right_word[1]-left_word[1])*2/(len(a)+len(b))
        if not 5.5<=pitch<=10.:return
    left=ordered[0][1]-len(parts[0])*4.5
    right=ordered[-1][1]+len(parts[-1])*4.5
    if (abs((left+right)/2-(x+25-len(value)*4.5))>7
            or abs(right-(x+25))>7
            or left<crop_left-8 or right>x+32):return
    return int(value)


def _gap(reader,img,x,y,max_digits=MAX_GAP_DIGITS):
    crop_left=_number_left(img,x,y) if max_digits>5 else x-24
    values=[]
    for scale in (3,5,6):
        words=reader.words(img,crop_left,y+2,x+28,y+27,.82,scale)
        if not words:continue
        value=_gap_reading(words,x,y,crop_left,max_digits)
        if value is None:return
        values.append(value)
        if len(values)==2:return values[0] if values[0]==values[1] else None
    corner=_corner_digits(reader,img,x,y,max_digits)
    if not values or values[0]==corner:return corner


def _row(reader,img,role,y,*,english=False):
    words=reader.words(img,391,y-22,663 if english else 625,y+23,.76,2.2)
    title=''.join(clean(t) for t,x,v in words)
    if english:
        if (not 1<=len(words)<=4 or any(abs(t-y)>5 for _,_,t in words)
                or game_text.risk(words)):return
        text=''.join(t for t,_,_ in sorted(words,key=lambda w:w[1]))
        if game_text.token(text) in ('gatheringzones','defeatingstreetpunksters'):return False
        title=gauntlet_text.title(text)
    else:
        if any(s in title for s in ('采集区','区域采集','大世界击败')):return False
        if len(words)!=1 or abs(words[0][2]-y)>5:return
    if title not in TARGETS or title not in _GROUP:return
    group=_GROUP[title]
    if group!='日常筹备' and title not in ROLES[role]['targets']:return
    costs=reader.words(img,915,y-18,951,y+17,.85,4)
    if (len(costs)!=1 or clean(costs[0][0])!=str(dv.training_unit(group))
            or abs(costs[0][1]-925)>5 or abs(costs[0][2]-y)>5):return
    weekly=None
    if group==WEEKLY:
        quota=reader.words(img,364,y-49,698 if english else 609,y-19,.78,2.5 if english else 2.8)
        if english:
            if not 1<=len(quota)<=5 or any(abs(v-y+32)>=6 for _,_,v in quota):return
            token=game_text.token(''.join(s for s,_,_ in sorted(quota,key=lambda w:w[1])))
            found=re.fullmatch(r'weeklyrewardchancesleft:([0-3])/3',token)
        else:
            token=''.join(clean(s) for s,x,v in quota if abs(v-y+32)<6)
            found=re.fullmatch('本周剩余收取奖励次数:([0-3])/3',token)
        if not found:return
        weekly=int(found[1])
    ids=TARGETS[title]
    amounts=[]
    last=4
    for j in range(4):
        x=841-j*63
        tier=_tier(img,x,y)
        if tier is None:continue
        if tier<0 or tier>=last or len(amounts)!=j:return
        last=tier
        gap=_gap(reader,img,x,y,max_digits=_gap_digits(title))
        if not gap:return
        if len(ids)==1:
            if j or group==WEEKLY and tier!=3:return
            item=ids[0]
        elif len(ids)==4:item=ids[tier]
        else:return
        amounts.append((item,gap))
    if amounts:return GoalRow(title,tuple(reversed(amounts)),weekly)


def read_page(reader,img):
    header=_header(reader,img)
    if not header:return
    role,filtered=header
    english=dv.has(dv.gray(img),'en_gauntlets',.80)
    bands=_bands(img)
    if not bands:return
    rows=[]
    for start,end in bands:
        if not 82<=end-start<=88:
            if start>228 and end<522:return
            continue
        row=_row(reader,img,role,(start+end+1)//2,english=english)
        if row is None:return
        if row:rows.append(row)
    return GoalPage(role,filtered,tuple(rows),bands)


def _same_account(img,reader,uid):
    """None means unreadable. A conflicting UID must never be retried away."""
    if not uid:return True
    from account_switch import read_uid
    value=read_uid(img,reader,digits=len(uid))
    if value:return value==uid
    # A blank wide crop can be caused by the ping indicator next to UID.
    # Confirm the entire label and all digits on two independent tight crops.
    # Never replace a conflicting read or accept the tail of a longer UID.
    complete=True
    for left,top,right in ((22,694,143),(24,692,144)):
        rows=reader.words(img,left,top,right+max(0,len(uid)-10)*12,720,.82,4)
        text=''.join(s for s,x,y in sorted(rows,key=lambda r:r[1]) if 698<=y<=715)
        match=re.fullmatch(r'UID[:：]?([0-9]+)',text,re.I)
        if not match:complete=False
        elif match[1]!=uid:return False
    return True if complete else None


def _check_uid(img,reader,uid):
    same=_same_account(img,reader,uid)
    if same is False:raise GoalScanError('培养目标 · 当前账号已变化，停止扫描')
    return same


def scan_goals(route,*,uid='',expected=None,read=None):
    """Scan in list order. Only send guarded wheel events over the list."""
    from daily import nav_target
    reader=route.reader
    read=read or read_page
    role=expected.role if expected else ''
    filtered=expected.filtered if expected else None
    weekly=None
    known={}
    def observe(img):
        nonlocal role,filtered
        if not _check_uid(img,reader,uid):return
        page=read(reader,img)
        if page is None:return
        if not role:role,filtered=page.role,page.filtered
        if (role,filtered)!=(page.role,page.filtered):
            raise GoalScanError('培养目标 · 角色或筛选已变化，停止扫描')
        return page
    def stable():
        nonlocal weekly
        page=nav_target(route,observe,'培养目标 · 未连续核对账号和同一页，请检查角色和材料数量',same=None)
        for row in page.rows:
            if row.weekly is not None:
                if weekly is not None and weekly!=row.weekly:
                    raise GoalScanError('培养目标 · 剩余周本次数变化，停止扫描')
                weekly=row.weekly
            if known.setdefault(row.name,row)!=row:
                raise GoalScanError('培养目标 · 同一副本缺口变化，停止扫描')
        return page
    page=stable()
    ordered={}
    for direction in ('scroll_up','scroll_down'):
        seen={page}
        idle=0
        for _ in range(MAX_PAGES+2):
            if direction=='scroll_down':
                for row in page.rows:ordered[row.name]=row
            def guard(img,before=page):
                if observe(img)==before:return SCROLL_POINT
            if route.send(direction,SCROLL_POINT,goal_list=True,nav_check=guard,nav_label='培养目标 · 滚动材料列表') is False:
                raise GoalScanError('培养目标 · 列表滚动未送达')
            nxt=stable()
            if nxt==page:
                idle+=1
                if idle>=2:
                    # A clipped edge means the wheel stalled before the end.
                    a,b=page.signature[0 if direction=='scroll_up' else -1]
                    if b-a<82 and ((direction=='scroll_up' and a<=228)
                                    or (direction=='scroll_down' and b>=522)):
                        raise GoalScanError('培养目标 · 列表停在半行，未确认边界')
                    break
                continue
            if nxt in seen:
                raise GoalScanError('培养目标 · 列表重复，未确认完整结果')
            if len(seen)>=MAX_PAGES:
                raise GoalScanError('培养目标 · 滚动次数已达上限，未确认完整结果')
            seen.add(nxt)
            page=nxt
            idle=0
        else:raise GoalScanError('培养目标 · 未确认列表边界，停止扫描')
    if ordered.keys()!=known.keys():
        raise GoalScanError('培养目标 · 返回顶部后未复核全部副本')
    return GoalScan(role,filtered,tuple(ordered.values()))


def collect_game_goals(route,uid='',*,expected=None,preview=False):
    """Navigate only to the list. Never click its Go or Change Target actions."""
    from daily import nav_target
    def check_uid(img):
        return _check_uid(img,route.reader,uid)
    if uid:nav_target(route,check_uid,'培养目标 · 未核对当前账号，停止扫描',same=None)
    route.todo('training')
    def entry(img):
        if not check_uid(img):return
        result=_sidebar(route.reader,img)
        if not result:return
        return () if _header(route.reader,img) else result[0]
    point=nav_target(route,entry,'培养目标 · 请先在游戏内设置培养角色')
    if point:route.send('click',point,nav_check=entry,nav_label='培养目标 · 打开游戏内目标',wait_cursor=True)
    scan=scan_goals(route,uid=uid,expected=expected)
    if not preview:
        route.home()
        if uid:nav_target(route,check_uid,'培养目标 · 返回大世界后未核对原账号',same=None)
    return scan


def game_batch(scan,budget,uid=''):
    """Only game deficits from this scan, never manual stock or fixed fallback."""
    from training_batch import Need, TrainingBatch
    if scan.role not in ROLES or type(scan.filtered) is not bool:
        raise ValueError('培养目标 · 未核对培养角色')
    by_name={}
    needs=[]
    quota=None
    first=''
    for row in sorted(scan.rows,key=lambda r:r.weekly is None):
        name=row.name
        group=_GROUP.get(name)
        if (not group or name not in TARGETS or not row.amounts or name in by_name
                or group!='日常筹备' and name not in ROLES[scan.role]['targets']):
            raise ValueError('培养目标 · 未核对目标副本')
        weekly=group==WEEKLY
        if weekly:
            if (type(row.weekly) is not int or not 0<=row.weekly<=3
                    or quota is not None and row.weekly!=quota):
                raise ValueError('培养目标 · 未核实周本共享次数')
            quota=row.weekly
        elif row.weekly is not None:raise ValueError('培养目标 · 普通本带有周本次数')
        unit=dv.training_unit(group)
        limit_gap=10**_gap_digits(name)-1
        by_name[name]=set()
        for item,gap in row.amounts:
            if (item not in TARGETS[name] or item in by_name[name]
                    or type(gap) is not int or not 1<=gap<=limit_gap):
                raise ValueError('培养目标 · 材料或缺口异常')
            by_name[name].add(item)
            if unit>budget or weekly and not quota:continue
            if weekly and not first:first=name
            needs.append(Need(len(needs),group,name,unit,item,gap,1,quota if weekly else gap))
    return TrainingBatch(tuple(needs),budget if needs else 0,account_uid=uid,
                         weekly_first=first,game_goals=True)


def describe(scan):
    from silver_match import ITEMS
    lines=[]
    for row in sorted(scan.rows,key=lambda r:r.weekly is None):
        numbers='、'.join(f'{ITEMS[item]} × {gap}' for item,gap in row.amounts)
        quota=f' · 本周可领 {row.weekly}/3 次' if row.weekly is not None else ''
        unit=dv.training_unit(_GROUP[row.name])
        lines.append(f'{row.name}{quota} · 每次 {unit} 点 · {numbers}')
    role=ROLES[scan.role]['name']
    return '\n'.join([role+' · '+('当前危情等级' if scan.filtered else '全部等级'),
                      *(lines or ['未发现可刷的历练缺口'])])


def check_refresh(progress,latest):
    """A fresh list may shrink, but cannot grant a new allowance this run."""
    initial=progress.game_scan
    if not initial or (latest.role,latest.filtered)!=(initial.role,initial.filtered):
        raise GoalScanError('培养目标 · 角色或筛选已变化，未沿用原目标')
    game_batch(latest,progress.batch.limit,progress.batch.account_uid)
    old={r.name:r for r in initial.rows}
    for row in latest.rows:
        prior=old.get(row.name)
        if not prior:continue
        if row.weekly is not None and progress.quota_checked and row.weekly>progress.weekly:
            raise GoalScanError('培养目标 · 结算后周本次数与账单不符')
        amounts=dict(prior.amounts)
        if any(item in amounts and gap>amounts[item] for item,gap in row.amounts):
            raise GoalScanError('培养目标 · 结算后材料缺口增加，请核对游戏目标')


def prepare_game_goals(route,initial):
    """Bind the unresolved plan once, before takeover or any paid action."""
    from dataclasses import replace
    from training_batch import TrainingProgress
    book=route.book
    pending=book.training.batch
    if (initial not in ('world','gate','menu','training','roam','todo')
            or book.confirmed or book.pending or pending.needs):
        raise GoalScanError('培养目标 · 需要从大世界或待办事项读取目标，未启动历练')
    if initial=='gate':
        # An interactable entrance is not permission to enter it.
        route.send('todo')
        route.wait(.46)
        route.page('roam','training','todo')
    scan=collect_game_goals(route,pending.account_uid)
    batch=game_batch(scan,pending.limit,pending.account_uid)
    progress=TrainingProgress(batch)
    progress.game_scan=scan
    plan=replace(book.plan,training=batch)
    if batch.needs:
        first=batch.needs[0]
        plan=replace(plan,group=first.group,name=first.name,
                     budget=plan.target_budget(progress.allowance(first.name,batch.limit)))
    book.training=progress
    book.limit=min(book.limit,batch.limit)
    route.plan=route.job.plan=book.plan=plan
    route.switching=True
    route.note('培养目标 · 读取游戏缺口\n'+describe(scan))
    if not batch.needs:route.note('培养目标 · 未发现可刷副本，跳过历练')
    return progress
