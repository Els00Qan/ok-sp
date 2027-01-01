"""Red Vine progression only advances through a verified clear or an unlocked portrait."""
from dataclasses import dataclass
import re
import cv2
import numpy as np
import vine_english
from vine_campaign import difficulty_label
from vine_roles import ROLE_POLICIES
from vine_vision import BANK, match, corr
from spcoffee.coffee_bot import BotError


def character_page(g,reader=None):
    if match(g,'role_heading') and match(g,'role_next') and match(g,'challenge'):
        # The button may appear before the portrait animation finishes.
        if match(g,'hero'):
            return all(match(g,'role_'+str(i),.75) for i in (2,3,4))
        return True
    return bool(reader is not None and isinstance(g,np.ndarray)
                and vine_english.character_state(reader,g) and actor(reader,g,g,True))


def character_page_any(g,reader=None):
    return character_page(g,reader)


def actor(reader,a,g,menu):
    if a is None:a=g
    rect=(72,178,190,296) if menu else (210,470,336,615)
    for scale in (1.1,1.6,2.3):
        # Both pages display the active role as a large number (e.g. 06).
        # Only a supported role may determine deck composition or shop weights.
        numbers=(t.replace(' ','') for t,_,_ in reader.words(a,*rect,.76,scale))
        hits=[int(t) for t in numbers if re.fullmatch(r'0?[1-9]',t) and int(t) in ROLE_POLICIES]
        if len(hits)==1:return hits[0]
    if match(g,'hero' if menu else 'hero_label'):return 1


def progress(reader,a,g):
    english=(vine_english.character_state(reader,g)
             if reader is not None and isinstance(g,np.ndarray) else None)
    if not character_page(g) and not (english and actor(reader,a,g,True)):return None
    boxes=[(1040,642,1210,686)]
    if english:boxes.append((820,600,1265,710))
    for box in boxes:
        for scale in (2.3,4.0,1.6,3.0):
            label=''.join(t for t,_,_ in reader.words(a,*box,.74,scale))
            m=re.search(r'(\d{1,2})\s*[/／]\s*(\d{1,2})',label)
            if m:
                if box!=boxes[0] and not re.search(
                        r'cleared|completed|finished|progress',label,re.I):
                    continue
                cleared,total=int(m[1]),int(m[2])
                if 0<=cleared<=total and 1<=total<=12:return cleared,total
    return None


def _visible_roles(g):
    hits=[]
    for number in range(2,7):
        key='role_'+str(number)
        if key not in BANK:continue
        t=BANK[key]
        response=cv2.matchTemplate(g[55:160,20:1240],t,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(response)
        if score>=.81:hits.append((number,float(score),left+20,top+55))
    # A blank/partial card can let one digit template light up at another
    # digit's slot; keep only the best-scoring role per location.
    at={}
    for number,score,x,y in hits:
        key=(x,y)
        if key not in at or score>at[key][1]:at[key]=(number,score,x,y)
    return [(number,x,y) for number,_,x,y in at.values()]


def current_from_cards(g):
    """Fallback for a character whose large number OCR was missed."""
    hits=sorted(number for number,_,_ in _visible_roles(g))
    return max(1,hits[0]-1) if hits else 0


def overview(reader,a,g,hero_hint=None,*,require_actor=False):
    if not character_page_any(g,reader):return
    hero=actor(reader,a,g,True)
    if not hero and require_actor:return None
    if not hero:hero=current_from_cards(g)
    if not hero and hero_hint:hero=hero_hint
    result=progress(reader,a,g)
    if not result:return
    return hero,result[0],result[1]


def next_portrait(g,current,max_role=6):
    """Request only a preview. A separate challenge button and clear count prove availability."""
    for number in range(current+1,max_role+1):
        if 'role_'+str(number) not in BANK:continue
        t=BANK['role_'+str(number)]
        response=cv2.matchTemplate(g[55:160,20:1240],t,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(response)
        if score<.81:raise BotError(f'未认清角色 {number:02d} 的编号，未切换')
        x,y=left+38,top+71
        if x+86>=1280:raise BotError('未识别完整的角色卡片')
        lock=corr(g[y+377:y+435,x+19:x+86],BANK['role_lock'])
        if lock>.76:continue
        if lock>.53:raise BotError('角色锁定标志不确定，未切换')
        return number,x+39,y+190
    return (0,0,0)


def arrow_point():
    x,y=BANK['xy_role_next']
    h,w=BANK['role_next'].shape
    return int(x+w//2),int(y+h//2)


def _locked_text(reader,a):
    for box,scale,threshold in (((380,470,900,720),1.8,.76),((0,0,1280,720),1.2,.74)):
        words=reader.words(a,*box,threshold,scale)
        text=''.join(t for t,_,_ in words)
        if ('未解锁' in text or '解锁条件' in text
                or re.search(r'(?:^|[^a-z])locked|notyetunlocked|unlockconditions?',vine_english.compact(text))):return True
    return False


def challenge_point(reader,img):
    if img is None:return None
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if getattr(img,'ndim',None)==3 else img
    if match(g,'challenge') and character_page(g):
        return (1107,632)
    state=vine_english.character_state(reader,img)
    if state and actor(reader,img,g,True):
        return state.challenge
    return None


def difficulty_edge(g):
    found=[i for i in range(8) if match(g,'edge',.76,
           (21,round(96+73.5*i),76,round(183+73.5*i)))]
    return found[0] if len(found)==1 else None


@dataclass(frozen=True)
class StartTarget:
    role:int
    cleared:int
    level:int
    title:str
    point:tuple

    def matches(self,other):
        return (other is not None and self.role==other.role and self.level==other.level
                and self.cleared==other.cleared and self.title==other.title
                and max(abs(a-b) for a,b in zip(self.point,other.point))<=8)


def english_target(reader,g,state=None):
    """Read all evidence from this frame. Never reuse OCR after a wait."""
    state=state or vine_english.start_state(reader,g)
    if state is None:return None
    level=difficulty_edge(g)
    if level is None or state.difficulty!=level+1:return None
    count=cleared(g)
    if count is None or level>count or locked(g,level):return None
    who=actor(reader,g,g,False)
    if not who:return None
    return StartTarget(who,count,level,state.stage_title,state.begin)


def same_begin(bot,target):
    img=bot.sample()
    if not isinstance(img,np.ndarray):return False
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    return target.matches(english_target(bot.v,g))


def _open_level(bot,img,hero,index,delay,*,recheck=None):
    if img is None:raise BotError('未确认开始按钮，未开局')
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if getattr(img,'ndim',None)==3 else img
    if not match(g,'start'):
        target=english_target(bot.v,g)
        if (target is None or target.level!=index or not hero or target.role!=hero
                or target.cleared!=index):
            raise BotError('未核实所选难度、解锁状态和目标，未开始')
        bot._start_point=target.point
        sent=bot.click(*target.point,delay,entry_check=lambda:same_begin(bot,target))
    else:
        sent=bot.click(1118,660,delay,**({'entry_check':recheck} if recheck else {}))
    if sent is False:raise BotError('未确认开始按钮，未开局')


def _advance_progress(bot,hero,cleared,total):
    """New-style role page: read 已通关 x/y for each role, switch via right arrow.

    This layout reports completion separately for each role.
    The 挑战 -> 开始竞秘 flow auto-selects the next uncleared difficulty.
    """
    reader=bot.v
    target=total
    arrow_retry=0
    for _ in range(10):
        if cleared>=target:
            old,old_cleared=hero,cleared
            expected=old+1
            bot.click(*arrow_point(),.8)
            def next_hero(a,g):
                info=overview(reader,a,g,expected)
                if not info:return
                who,count,den=info
                if den==8 or who==old:return
                return who,count,den
            try:
                (hero,cleared,total),img=bot.wait(next_hero,'未确认下一个角色',8)
            except BotError:
                raw=bot.sample()
                if _locked_text(reader,raw):return False
                if arrow_retry<1:
                    arrow_retry+=1
                    bot.report('角色页右箭头未生效 · 重试一次')
                    continue
                raise
            arrow_retry=0
            bot.report(f'角色 {old:02d} 已通关 {old_cleared}/{total}，切换到角色 {hero:02d}')
            continue
        def is_start(a,g):
            if match(g,'start'):return True
            if isinstance(g,np.ndarray) and vine_english.start_state(reader,g) is not None:
                return True
            words=reader.words(a,950,600,1250,700,.78,1.5)
            return any('开始竞秘' in t.replace(' ','') for t,_,_ in words)
        def on_challenge(a,g):
            return challenge_point(reader,g)
        # The post-victory hero page can still be animating. Make sure the
        # challenge button is actually on a stable hero page, then retry a
        # missed click once if the page is unchanged.
        point=None
        try:
            point,_=bot.wait(on_challenge,'未确认角色页挑战按钮',5)
        except BotError:
            raw=bot.sample()
            if isinstance(raw,np.ndarray):
                g=cv2.cvtColor(raw,cv2.COLOR_BGR2GRAY)
                point=on_challenge(None,g)
                if point is None:raise
            else:raise
        bot.click(*point,.65)
        for attempt in range(2):
            try:
                bot.wait(lambda a,g:'start' if is_start(a,g) else None,'未确认开始竞秘页面',10)
                break
            except BotError:
                raw=bot.sample()
                if isinstance(raw,np.ndarray):
                    g=cv2.cvtColor(raw,cv2.COLOR_BGR2GRAY)
                    point=on_challenge(None,g)
                    if attempt==0 and point is not None and character_page_any(g,reader):
                        bot.report('角色页挑战按钮未生效 · 重试一次')
                        bot.click(*point,.8)
                        continue
                raise
        _,img=bot.wait(is_start,'未确认开始竞秘按钮')
        _open_level(bot,img,hero,cleared,.45)
        if hero:bot.current_level=(hero,cleared)
        bot.difficulty=cleared
        bot.report(f'逐关挑战 · 角色 {hero:02d} · 已通关 {cleared}/{total} · 目标 {target}/{total}')
        return True
    raise BotError('没有找到可继续的角色')


def level_y(i):
    return round(120+73.5*i)


def cleared(g):
    # The HUD follows width on a short 16:9 client (e.g. 2560x1388).
    # Accept centre shifts up to 30 px, less than half the 73.5 px row pitch.
    checks=[]
    for i in range(8):
        y=level_y(i)
        patch=g[y-41:y+41,36:99]
        checks.append(corr(patch,BANK['done_mark'])>.76)
    n=sum(checks)
    if checks!=[True]*n+[False]*(8-n):return None
    return n


def locked(g,i):
    y=level_y(i)
    return corr(g[y-41:y+41,36:99],BANK['level_lock'])>.61


def _fresh(bot,probe):
    a=bot.sample()
    if not isinstance(a,np.ndarray):return False
    return probe(a,cv2.cvtColor(a,cv2.COLOR_BGR2GRAY) if a.ndim==3 else a)


def _campaign_target(bot,info,img):
    """Observe one lap at most. Card slots rotate and cannot identify the active role."""
    plan=bot.campaign
    reader=bot.v
    counts=bot.campaign_cleared
    totals=bot.campaign_totals
    pending=None
    visited=set()
    while True:
        hero,first,total=info
        if (hero not in plan.roles or hero in visited or not 1<=total<=plan.max_tier
                or total!=totals.get(hero,total) or not counts.get(hero,0)<=first<=total):
            raise BotError('角色或关卡进度矛盾，未继续推图')
        visited.add(hero)
        totals[hero]=total
        counts=bot.campaign_cleared=plan.record_clear(counts,hero,first)
        if plan.verified_complete(counts,totals):
            bot.report('多角色推图 · 已核实全部角色的通关进度')
            return None

        # Keep playing the current character until cleared. On a completed
        # character, return to a known gap before assuming an unseen one.
        if pending is None or pending.role==hero:
            target=plan.next_target(counts,{hero},totals=totals)
            if target:
                if target.difficulty!=first+1:
                    raise BotError('角色或关卡进度矛盾，未继续推图')
                return info,img
            pending=plan.next_target(counts,set(counts),totals=totals)
        if len(visited)>=len(plan.roles):
            raise BotError('尚未核实全部角色的通关进度，已暂停推图')
        following=plan.roles[(plan.roles.index(hero)+1)%len(plan.roles)]
        def unchanged(a,g):
            return (match(g,'role_next') and
                    overview(reader,a,g,require_actor=True)==info)
        if bot.click(*arrow_point(),.8,entry_check=lambda:bool(_fresh(bot,unchanged))) is False:
            raise BotError('角色页已变化，未切换')
        def arrived(a,g):
            value=overview(reader,a,g,require_actor=True)
            if value and value[0]==following:return value
        value,img=bot.wait(arrived,'未确认下一名角色，尚未核实全部通关',8)
        if not value:raise BotError('未确认下一名角色，尚未核实全部通关')
        info=value
        bot.report(f'多角色推图 · 切换到角色 {following:02d}')


def start_next(bot,initial,stage,selected):
    """Return False at the end. first is the next unplayed zero-based difficulty."""
    reader=bot.v
    previous=bot.current_level
    expected=None
    screen=initial
    campaign=getattr(bot,'campaign',None)
    if campaign is not None and screen=='start':
        # Three- and eight-tier tracks share the same difficulty screen.
        # Count the denominator on the character page before choosing a row.
        def back(a,g):
            return stage(g)=='start' and match(g,'level_back')
        bot.wait(back,'未确认关卡返回按钮')
        if bot.click(1230,40,.65,entry_check=lambda:bool(_fresh(bot,back))) is False:
            raise BotError('未确认关卡返回按钮')
        screen='hero'
    if screen=='start':
        try:
            g=cv2.cvtColor(bot.sample(),cv2.COLOR_BGR2GRAY)
            if selected(g) is None and match(g,'start') and getattr(bot,'advance_total',None)!=8:
                bot.click(1118,660,.45)
                return True
        except (AttributeError,cv2.error):
            pass
    for _ in range(6):
        if screen=='hero':
            def menu(a,g):
                info=(overview(reader,a,g,require_actor=True) if campaign is not None else
                      overview(reader,a,g,previous[0] if previous else None))
                if not info:return
                if expected is not None and info[0]!=expected:return
                if previous and expected is None:
                    if info[0]!=previous[0] or info[1]!=previous[1]+1:return
                return info
            (hero,first,total),img=bot.wait(menu,'角色或已通关数量未更新，未开局',12)
            if campaign is not None:
                choice_page=_campaign_target(bot,(hero,first,total),img)
                if choice_page is None:return False
                (hero,first,total),img=choice_page
            elif total!=8:
                bot.advance_total=total
                return _advance_progress(bot,hero,first,total)
            elif first==8:
                def portrait(a,g):
                    if menu(a,g)==(hero,first,total):return next_portrait(g,hero)
                (next_id,x,y),_=bot.wait(portrait,'未确认下一名可用角色')
                if not next_id:return False
                bot.report(f'角色 {hero:02d} 难度 I–VIII 已通关，切换到角色 {next_id:02d}')
                bot.click(x,y,.8)
                expected=next_id
                continue
            expected=hero
            point=challenge_point(reader,img)
            if point is None:raise BotError('未确认角色页挑战按钮，未开局')
            if campaign is not None:
                def same_hero(a,g):
                    return (overview(reader,a,g,require_actor=True)==(hero,first,total)
                            and challenge_point(reader,a)==point)
                if bot.click(*point,.65,entry_check=lambda:bool(_fresh(bot,same_hero))) is False:
                    raise BotError('角色页已变化，未点击挑战')
            else:
                bot.click(*point,.65)
        else:
            first=None
            total=8

        def choice(a,g):
            active=selected(g)
            if active is None:return
            who=actor(reader,a,g,False)
            count=cleared(g)
            if who is None or count is None:return
            if expected is not None and who!=expected:return
            if first is not None and count!=first:return
            if previous and who==previous[0] and count!=previous[1]+1:return
            if previous and expected is None and who!=previous[0]:return
            if count>total or (count<total and locked(g,count)):return
            return who,count,active
        (hero,index,active),img=bot.wait(choice,'未能确认下一关已解锁，未开局',10)
        if index==total:
            if campaign is not None:raise BotError('角色或关卡进度矛盾，未继续推图')
            bot.wait(lambda a,g:choice(a,g)==(hero,index,active) and match(g,'level_back'),
                     '未确认关卡返回按钮')
            bot.click(1230,40,.65)
            expected=hero
            screen='hero'
            continue
        def check_level(level):
            return bool(_fresh(bot,lambda a,g:choice(a,g)==(hero,index,level)))
        if active!=index:
            check={'entry_check':lambda:check_level(active)} if campaign is not None else {}
            if bot.click(106,level_y(index),.55,**check) is False:
                raise BotError('角色或目标关卡不一致，未开局')
        (_,img)=bot.wait(lambda a,g:choice(a,g)==(hero,index,index),'角色或目标关卡不一致，未开局')
        roman=difficulty_label(index+1) if 0<=index<8 else str(index+1)
        bot.report(f'逐关挑战 · 角色 {hero:02d} · 难度 {roman}（{index+1}/{total}）')
        _open_level(bot,img,hero,index,.5,recheck=(lambda:check_level(index)) if campaign is not None else None)
        bot.current_level=(hero,index)
        bot.difficulty=index
        return True
    raise BotError('没有找到可继续的关卡')
