"""One round set of 红藤秘弈 through the existing window-only input bridge."""
import time
from dataclasses import dataclass
import cv2
import numpy as np
from spcoffee import coffee_bot as core
from affairs import click720,color720,balance,fraction,digits
from screen import StaleFrame
from vine_rules import Rules,plan
from vine_entry import PATH, entrance, marker, reach_table, card_target, travel_target
from vine_route import actor,character_page,cleared,locked,start_next
from vine_vision import (counters,informants,levels,lifted,match,positions,preview,
                         read_hand,rank_at,quill_marks,shop_funds,store_offers,stamps,table)


@dataclass(frozen=True)
class VinePlan:
    rounds:int=1
    shop:bool=True
    shares:int=0
    claim:bool=False
    advice:bool=False
    cursor_sync:bool=False
    advance:bool=False
    retry_loss:bool=True
    budget:int=0
    auto_enter:bool=True

    @property
    def max_starts(self):
        # Each completed paid round must confirm at least one five-point share.
        return self.budget//5 if self.budget else self.rounds

    def __post_init__(self):
        if type(self.rounds)!=int or not 1<=self.rounds<=32:
            raise ValueError('开局次数需为 1 至 32')
        if type(self.budget)!=int or not 0<=self.budget<=300 or self.budget%5:
            raise ValueError('体力预算请填 5 至 300 的 5 的倍数')
        if type(self.shares)!=int or not 0<=self.shares<=6:
            raise ValueError('选择 0 至 6 份')
        if self.claim!=bool(self.budget or self.shares) or (self.advice and self.claim):
            raise ValueError('领取设置与体力预算不一致')
        if self.budget and self.shares:raise ValueError('不能同时指定总预算和每局份数')


# Purchases only use the temporary 秘密线索 shown at the card table.
COST={'三位之冠':4,'同心拉格':3,'五月拉格':3,'烟熏拉格':3,'双料拉格':3,
      '承继之冠':4,'赋权':3,'血亲之冠':4,'生息':2,'节俭':5,'偶数至上':6,
      '趋光':2,'长风之冠':5,'同谋':4,'三花拉格':3,
      '双射之冠':5,'饱和集':5,'首秀':5,'众者之冠':4,'流淌之冠':4,'四彩拉格':3,'琥珀拉格':3,'孤独拉格':3,
      '穷途之冠':7,'镜中之冠':5,'偶合之冠':9,'节律之冠':5,'完美拉格':3,
      '储君之冠':5,'安可':6,'公信之冠':6}
# These shop effects commute. Track confirmed purchases even before we have
# matching in-hand icons for the new informants.
SHOP_EFFECTS={'储君之冠':'heir','安可':'encore','公信之冠':'trust',
              '穷途之冠':'spare','镜中之冠':'two_pair_mult','偶合之冠':'even_mult','节律之冠':'rhythm',
              '双射之冠':'pair_mult','饱和集':'five_mult','首秀':'debut','众者之冠':'triple_mult','流淌之冠':'run_mult'}
SLOTS={'三位之冠','承继之冠','血亲之冠','节俭','偶数至上','长风之冠','同谋'}|set(SHOP_EFFECTS)
SEALS={'生息','趋光','赋权'}


ROUND_STAGES={
    'begin':'回合开始','interlude':'回合过场','win':'回合胜利','shop':'桌边服务',
    'table':'牌桌','rules':'牌型表','stamp_popup':'印章详情','stamp_target':'印章选牌',
    'informant_popup':'知情者详情',
    'loss':'失败结算','lost_options':'失败奖励','victory':'通关统计','claim':'通关奖励','skip_pending':'跳过奖励确认',
}


def stamp_popup(g,name):
    return (match(g,name+'_use',.80,(827,228,1068,277)) and
            match(g,'use',.78,(970,248,1179,292)))


OVERLAYS=('informant_popup','stamp_popup','stamp_target')


def table_overlay(g):
    if not match(g,'hand8',.74):return ''
    names=('rose','moon','quill')
    if match(g,'stamp_back') and any(match(g,k+'_text',.87) for k in names):
        return 'stamp_target'
    if match(g,'table') and match(g,'rules_icon',.75):
        if match(g,'sell',.84,(302,103,374,340)):return 'informant_popup'
        if any(stamp_popup(g,k) for k in names):return 'stamp_popup'
        if match(g,'sell',.82,(1030,205,1174,258)) and match(g,'use',.78,(970,248,1179,292)):
            return 'stamp_popup'
    return ''


SIDE_PAGES={
    'roam_item':('红藤名束详情',966,165),
    'roam_got':('红藤漫游已获得道具',640,660),
    'roam':('红藤漫游',1230,40),
}


def stage(g):
    if match(g,'loss'):
        if match(g,'loss_again') and match(g,'loss_reward') and match(g,'chest'):return 'lost_options'
        if match(g,'loss_info') and match(g,'loss_continue'):return 'loss'
        if loss_receipt(g):return 'loss_receipt'
        return ''
    if match(g,'success'):
        if match(g,'claim') and match(g,'chest'):return 'claim'
        if retry_page(g):return 'receipt' if match(g,'received') else 'skipped'
        if match(g,'win_info') and match(g,'loss_continue') and not any(
                match(g,k) for k in ('claim','chest','retry','leave','skip')):return 'victory'
        return ''
    if match(g,'begin') and match(g,'foe'):return 'begin'
    if match(g,'shop') and match(g,'next'):return 'shop'
    if match(g,'round') and match(g,'prize'):return 'win'
    if match(g,'board') and match(g,'rules'):return 'rules'
    overlay=table_overlay(g)
    if overlay:return overlay
    if table(g):return 'table'
    if card_target(g):return 'affairs'
    if travel_target(g):return 'map'
    if character_page(g):return 'hero'
    if match(g,'game_title') and match(g,'difficulty') and match(g,'start'):return 'start'
    if match(g,'desk') and match(g,'blanks'):return 'interlude'
    if match(g,'roam_title') and match(g,'roam_label') and match(g,'roam_back'):return 'roam'
    if match(g,'vine_item') and match(g,'item_label') and match(g,'item_back'):return 'roam_item'
    if match(g,'roam_got') and match(g,'roam_card') and match(g,'roam_close'):return 'roam_got'
    if match(g,'loading_title') and match(g,'loading_corner',.68):return 'loading'
    return ''

def retry_page(g):
    # 重新挑战 and 领取 occupy the same coordinates on different panels.
    return (match(g,'success') and match(g,'retry') and match(g,'leave')
            and not match(g,'claim') and not match(g,'skip') and not match(g,'chest'))


def loss_receipt(g):
    return (match(g,'loss') and match(g,'received') and
            not any(match(g,k) for k in ('chest','loss_reward','claim','loss_continue')))


def skip_dialog(text):
    question=''.join(t for t,_,y in text if y<405)
    if '奖励' not in question or not any(t in question for t in ('放弃','跳过')):
        return None
    if any(t in question for t in ('购买','消耗','花费','确认领取','是否领取','支付','兑换')):
        return None
    choices=[(x,y) for t,x,y in text if t in ('确定','确认','跳过','放弃领取')
             and 425<=y<=534 and 480<=x<=924]
    if len(choices)==1:return ('skip',*choices[0])


def same_round_prompt(before,after):
    # The blank-area prompt stays in place while the round banner fades in.
    old,new=stage(before),stage(after)
    if old not in ('interlude','begin','win'):return False
    if new==old:return True
    return (old=='interlude' and new in ('begin','win') and
            match(before,'blanks') and match(after,'blanks') and match(after,'desk'))


def same_shop_next(before,after):
    from vine_vision import corr
    if stage(before)!='shop' or stage(after)!='shop':return False
    # Ignore the gold gradient on Next only. Check its lettering, balance
    # and the four offer slots independently while the cursor was busy.
    for x,y,r,b in ((237,29,271,55),(770,635,838,655)):
        a=before[y:b,x:r]
        if a.std()<8 or corr(after[y:b,x:r],a)<.94:return False
    for x in (295,655):
        for y in (189,338):
            tile=np.s_[y:y+128,x:x+97]
            if np.mean(cv2.absdiff(before[tile],after[tile])>34)>.035:return False
    return True


def same_start_target(before,after):
    """The gold glint animates even while the same Start button is idle."""
    from vine_vision import corr
    level=selected_difficulty(before)
    if level is None or selected_difficulty(after)!=level:return False
    count=cleared(before)
    if count is None or cleared(after)!=count or locked(before,level) or locked(after,level):return False
    # Both frames already match the start button. Recheck character and stage title.
    return all(before[y:b,x:r].std()>8 and corr(after[y:b,x:r],before[y:b,x:r])>.88
               for x,y,r,b in ((210,470,474,612),(966,65,1190,114)))


def selected_difficulty(g):
    if stage(g)!='start':return None
    found=[i for i in range(8) if match(g,'edge',.76,
           (26,round(119+73.5*i),70,round(160+73.5*i)))]
    return found[0] if len(found)==1 else None


def bill(v,img,failed=False):
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    # Loss has three buttons, placing the fee and claim 64 px farther right.
    dx=64 if failed else 0
    if stage(g)!=('lost_options' if failed else 'claim'):return None
    if not match(g,'fee',.75,(760+dx,610,836+dx,642)):return None
    pair=fraction(digits(v,img,(585,388,692,415)))
    money=balance(v,img)
    if not pair or money is None:return None
    n,limit=pair
    if not 1<=n<=limit<=6:return None
    if digits(v,img,(590,481,689,505))!=str(n*5000):return None
    # The single digit 5 often disappears from the OCR detector.
    from vine_vision import BANK,corr
    scores=sorted(((corr(g[612:638,793+dx:856+dx],BANK['cost'+str(k)]),k) for k in range(1,7)),reverse=True)
    if scores[0][1]!=n or scores[0][0]<.86 or scores[0][0]-scores[1][0]<.018:return None
    if n>1 and digits(v,img,(830+dx,612,868+dx,640))!=str(n*5):return None
    return n,limit,money


def shop_pick(v,img,bought):
    cash=shop_funds(v,img)
    options=store_offers(v,img)
    # Do not replace or sell an existing informant or refresh a store.
    for name in ('公信之冠','同谋','节俭','偶数至上','首秀','储君之冠','安可','双射之冠','流淌之冠','众者之冠','饱和集',
                 '穷途之冠','偶合之冠','镜中之冠','节律之冠','长风之冠','血亲之冠','三位之冠','承继之冠',
                 '同心拉格','五月拉格','烟熏拉格','双料拉格','三花拉格','赋权','生息','趋光',
                 '琥珀拉格','四彩拉格','孤独拉格','完美拉格'):
        for title,cost,x,y in options:
            if title!=name or cost!=COST[name] or cash<cost or name in bought:continue
            if name in SLOTS|SEALS:
                box=(148,136,289,173) if name in SLOTS else (1000,266,1162,307)
                marker='知情者' if name in SLOTS else '火漆印章'
                cap=5 if name in SLOTS else 2
                text=''.join(t for t,_,_ in v.words(img,*box,.78,3))
                if name in SLOTS and '偶合之冠' in bought and text.endswith('/6'):cap=6
                if text not in [marker+str(j)+'/'+str(cap) for j in range(cap)]:continue
            return name,x,y,cash
    return None


def gray(a):
    return cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)


def require(ok,reason):
    if not ok:raise core.BotError(reason)


class Vine:
    def __init__(self,bridge,report,options,reader):
        self.b=bridge
        self.report=report
        self.opt=options
        if options.cursor_sync and not options.advice:self.b.cursor_sync=True
        self.v=reader
        self.done=self.spent=self.started=0
        self.rhythm_runs=0
        self.upgrades=0
        self.current_level=None
        self.difficulty=None
        self.owned=set()
        self.marks={}
        self.last_play=None

    def pause(self,t):
        if self.b.stop.wait(t):raise core.AbortRequested('已停止红藤秘弈')

    def sample(self):
        raw=self.b.raw()
        require(raw.shape[1]>=1280,'红藤秘弈需要至少 1280 × 720')
        return color720(raw)

    def wait(self,probe,reason,timeout=5,stable=2):
        end=time.monotonic()+timeout
        last=None
        hits=0
        while time.monotonic()<end:
            self.pause(.075)
            try:a=self.sample()
            except StaleFrame:
                hits=0
                continue
            result=probe(a,gray(a))
            hits=hits+1 if result and result==last else int(bool(result))
            if hits>=stable:return result,a
            last=result
        raise core.BotError(reason)

    def click(self,x,y,delay=.19):
        click720(self.b,x,y)
        self.pause(delay)

    def approach(self):
        def position(a,g):
            if stage(g) in ('hero','start'):return 'entered'
            return marker(g)

        for step in range(6):
            state,_=self.wait(position,'未确认红藤秘弈牌桌标记，请面向牌桌重试',
                              45 if step==0 else 4)
            if state=='entered':return
            if state=='close':
                self.report('已靠近红藤秘弈牌桌 · 按 F 进入')
                self.b.interact('F')
                self.wait(lambda a,g:stage(g) in ('hero','start'),
                          '未进入角色或关卡页，请走近牌桌后重试',12)
                return
            if step==5:break
            self.report(f'正在走向牌桌 · 第 {step+1} 步')
            self.b.interact('near')
            self.pause(.10)
        raise core.BotError('未走近牌桌，已停止')

    def same_difficulty(self,state):
        if state=='hero':
            require(stage(gray(self.sample()))=='hero','未确认红蔷薇入口')
            self.click(1107,632,.5)
        def here(a,g):
            current=selected_difficulty(g)
            if current is None or cleared(g) is None or locked(g,current):return
            who=actor(self.v,a,g,False)
            if not who or (self.current_level and who!=self.current_level[0]):return
            if self.difficulty is not None and locked(g,self.difficulty):return
            return who,current
        (who,current),_=self.wait(here,'未识别原角色和所选难度')
        if self.difficulty is None:
            # A mid-round start has no earlier level screen to restore.
            self.difficulty=current
            self.current_level=(who,current)
            self.report(f'沿用游戏当前选中关卡 · 角色 {who:02d} · 第 {current+1}/8 关')
        if current!=self.difficulty:
            self.click(106,round(120+73.5*self.difficulty),.4)
        self.wait(lambda a,g:here(a,g)==(who,self.difficulty),'未能恢复本局难度，未开局')
        self.click(1118,660,.5)

    def settlement(self,failed=False):
        opt=self.opt
        require(not failed or opt.budget>0,'未开启体力预算，不领取失败奖励')
        if not opt.claim:
            def skip(a,g):
                return stage(g)=='claim' and match(g,'skip')
            self.wait(skip,'未确认跳过按钮，未领取')
            self.click(468,659,.35)
            self.report('已选择跳过体力奖励')
            return
        old=None
        cap=opt.budget or opt.rounds*opt.shares*5
        def read(a):return bill(self.v,a,failed) if failed else bill(self.v,a)
        for _ in range(6):
            current,img=self.wait(lambda a,g:read(a),'未核对到份数、费用、奖励和余额，未领取')
            n,limit,money=current
            if old:
                expected=old[0]+(1 if old[0]<desired else -1)
                require(current==(expected,*old[1:]),'份数或余额未按预期变化，未领取')
            else:
                desired=min(limit,money//5,(cap-self.spent)//5) if opt.budget else opt.shares
                require(1<=desired<=limit and money>=desired*5,'份数上限或空闲行程不足，未领取')
            if n==desired:break
            more=n<desired
            require(match(gray(img),'more' if more else 'less',.74),'未确认加减按钮，未领取')
            require(read(self.sample())==current,'账单变化，未调节份数')
            self.click(753 if more else 530,350,.27)
            old=current
        require(n==desired and self.spent+n*5<=cap,'超过本次领取上限')
        require(read(self.sample())==current,'账单变化，未领取')
        self.report(f'核对完成 · {n} 份 · 消耗 {n*5} 点 · {n*5000:,} 银币')
        # The cursor may wait for the user to finish moving. If delayed, check
        # the entire bill again in the bridge, not just the button graphic.
        self.b.payment_check=lambda frame:read(frame)==current
        try:self.click(872 if failed else 808,659,.4)
        finally:self.b.payment_check=None
        def paid(a,g):
            return ((loss_receipt(g) if failed else stage(g)=='receipt') and balance(self.v,a)==money-n*5 and
                    any(t==str(n*5000) for t,_,_ in self.v.words(a,340,382,935,425,.76,3)))
        self.wait(paid,'已点击领取，未确认到账。请手动核对，不会重复领取',12)
        self.spent+=5*n
        self.report(f'已核对到账 · 累计消耗 {self.spent}/{cap} 点')
        return money-n*5

    def select(self,idx,stamp=False):
        chosen=[]
        for j in idx:
            def expected(a,g):
                if stamp:
                    return (match(g,'stamp_back') and lifted(np.roll(g,32,axis=0))==tuple(chosen))
                return table(g) and lifted(g)==tuple(chosen)
            _,before=self.wait(expected,'选中的牌与计划不同，已停止',2)
            target=tuple(chosen+[j])
            def selected(a,g):
                if stamp:return match(g,'stamp_back') and lifted(np.roll(g,32,axis=0))==target
                return table(g) and lifted(g)==target
            for attempt in range(2):
                self.click(positions()[j]+36,557 if stamp else 588,.23)
                try:
                    _,img=self.wait(selected,'选牌后未确认所有牌，已停止',1.45)
                    break
                except core.AbortRequested:raise
                except core.BotError:
                    # Only retry a card toggle if the exact old selection and
                    # all card faces are unchanged. Never retry a submission.
                    if attempt or stamp:raise
                    def unchanged(a,g):
                        if not expected(a,g):return False
                        diff=cv2.absdiff(a[487:655,350:944],before[487:655,350:944])
                        return np.mean(diff>25)<.009
                    self.wait(unchanged,'选牌状态已变化，未补点',.85)
                    self.report(f'第 {j+1} 张未选中，手牌未变，补点一次')
            chosen.append(j)
        return img

    def stamp(self,name,x,choice,cards):
        self.click(x,177)
        def popup(a,g):
            return stamp_popup(g,name)
        self.wait(popup,'未确认印章名称或使用按钮')
        self.click(x,268,.34)
        def panel(a,g):
            return match(g,'stamp_back') and match(g,name+'_text',.87)
        _,img=self.wait(panel,'未核对印章的目标选择页')
        check=gray(img)
        for j in choice.picks:
            k,p,m=rank_at(np.roll(check,32,axis=0),positions()[j])
            require(k==cards[j][0] and p>.74 and m>.045,'印章目标已变化，未确认')
        img=self.select(choice.picks,True)
        require(panel(img,gray(img)) and match(gray(img),'stamp_confirm'),'印章未确认选中，已停止')
        self.click(805,660,.45)
        expected=list(cards)
        for i in choice.picks:
            if name in ('moon','rose'):expected[i]=cards[i][0]+('Y' if name=='moon' else 'R')
            else:self.marks[cards[i]]=name
        self.wait(lambda a,g:read_hand(a)==tuple(expected) and name not in stamps(g),
                  '未确认印章生效后的手牌，未出牌',5)


    def shop(self,img):
        if self.opt.shop:
            purchased=set()
            for _ in range(4):
                offer=shop_pick(self.v,img,purchased|self.owned)
                if not offer:break
                name,x,y,cash=offer
                current=self.sample()
                require(stage(gray(current))=='shop' and
                        offer==shop_pick(self.v,current,purchased|self.owned),
                        '桌边服务已变化，暂停本局')
                self.report(f'桌边服务 · 购买{name} · {COST[name]} 条秘密线索')
                self.click(x,y,.65)
                purchased.add(name)
                if name in SLOTS:self.owned.add(name)
                if name not in SLOTS|SEALS:self.read_levels=True
                def updated(a,g):
                    return stage(g)=='shop' and shop_funds(self.v,a)==cash-COST[name]
                _,img=self.wait(updated,'未确认桌边购买结果，已停止',8)
                if name.endswith('拉格'):self.upgrades+=1
        require(stage(gray(self.sample()))=='shop','未确认下一回合按钮')
        self.click(802,646,.5)

    def clear_selection(self,img):
        cards=read_hand(img,allow_selected=True)
        picked=lifted(gray(img))
        require(cards and picked,'未确认选牌，未操作')
        self.report(f'已选 {len(picked)} 张 · 取消选择后重新计算')
        def unchanged(a,g):
            return (stage(g)=='table' and lifted(g)==picked and
                    read_hand(a,allow_selected=True)==cards)
        self.wait(unchanged,'接手前选牌有变化，未操作',2)
        while picked:
            j=picked[-1]
            self.click(positions()[j]+36,557,.20)
            picked=picked[:-1]
            _,img=self.wait(unchanged,'取消选牌后手牌或选择状态变化，未出牌',3)
        return img

    def play(self,img):
        cards=read_hand(img,allow_selected=self.opt.advice)
        require(cards,'未读到完整的 8 张手牌')
        g=gray(img)
        nums=counters(self.v,img)
        if not nums and not self.opt.advice:
            # The last eight cards can stay visible while scores animate, even
            # after there are no plays left. Let the next panel take over.
            def actionable(a,g):
                page=stage(g)
                if page and page!='table':return 'transition'
                if page=='table' and read_hand(a):return counters(self.v,a)
            nums,img=self.wait(actionable,'未能核对回合、弃牌次数或双方分数',8)
            if nums=='transition':return
            cards=read_hand(img)
            g=gray(img)
        require(nums,'未能核对回合、弃牌次数或双方分数')
        current,ours,target,discards,plays,total=nums
        if current!=self.round:
            self.round=current
            self.last_play=None
        if self.read_levels:
            require(not self.opt.advice and match(g,'rules_icon',.75),'未确认牌型按钮')
            check=self.sample()
            require(stage(gray(check))=='table' and read_hand(check)==cards,'读取牌型前画面变化，未点击')
            self.click(96,38,.32)
            _,panel=self.wait(lambda a,g:stage(g)=='rules','未确认牌型表，已停止')
            self.levels=levels(self.v,panel)
            require(stage(gray(self.sample()))=='rules','牌型表已关闭，未点击')
            self.read_levels=False
            self.click(639,647,.32)
            return
        # Re-read the frontmost HUD after OCR. Never click into a changed hand.
        order=informants(g)
        self.marks.update(quill_marks(g,cards))
        effects=list(order)
        for title,key in SHOP_EFFECTS.items():
            if title in self.owned and key not in effects:
                if 'unknown' in effects:effects[effects.index('unknown')]=key
                elif len(effects)<5+int('偶合之冠' in self.owned):effects.append(key)
        rules=Rules(self.levels,tuple(effects),discards,self.marks,
                    rhythm_runs=self.rhythm_runs,upgrades=self.upgrades)
        seals=stamps(g)
        key,move=plan(cards,rules,target-ours,plays,discards,seals)
        label={'rose':'生息转红','moon':'趋光转黄','quill':'赋权'}.get(key,move.name)
        self.report(f'回合 {current}/{total} · {ours}/{target} · {label} {move.text(cards)}'+
                    (f' · 预计 {move.score:,}' if move.score else ''))
        if self.opt.advice:return
        require(self.last_play!=(nums,cards),'操作后手牌未变化，已停止')
        def same(a,g):
            return read_hand(a)==cards and informants(g)==order and stamps(g)==seals
        self.wait(same,'手牌或知情者变化，已暂停',2)
        if key:
            self.stamp(key,seals[key],move,cards)
            return
        chosen=self.select(move.picks)
        discard=move.name=='弃牌'
        action='discard' if discard else 'play'
        if discard:require(discards>0,'无弃牌次数')
        else:
            require(preview(self.v,chosen)==move.name,'游戏预览与计算牌型不一致，未出牌')
        final=self.sample()
        now=gray(final)
        require(table(now) and lifted(now)==move.picks and match(now,action,.73),
                '手牌选中状态或按钮已变化，未提交')
        self.last_play=nums,cards
        self.click(461 if discard else 817,462,1.25 if discard else 1.0)
        # Only a submitted run counts. The bonus persists across rounds of this game.
        if 'rhythm' in effects and move.name in ('连环','族中秘闻'):
            self.rhythm_runs+=1

    def after_result(self,again,*,settled=False):
        # Advancing requires a verified return to selection. Repeating can
        # use the result screen's retry button, which preserves the difficulty.
        advance=again and self.opt.advance
        if not self.opt.claim and not settled:
            def after_skip(a,g):
                s=stage(g)
                if s in ('start','hero','begin'):return s
                if s=='claim':return None
                if retry_page(g):return 'receipt'
                return skip_dialog(self.v.words(a,320,188,966,554,.81,2))
            state,_=self.wait(after_skip,'已点跳过，未确认跳过结果，未消耗体力',9)
            if isinstance(state,tuple):
                current=self.sample()
                require(after_skip(current,gray(current))==state,'跳过确认界面已变化，未继续')
                self.click(*state[1:],.4)
                state,_=self.wait(after_skip,'跳过后未找到重试入口，未自动继续',9)
            if state!='receipt':
                if advance:
                    require(state in ('start','hero'),'未返回关卡选择，不能逐关挑战')
                    return start_next(self,state,stage,selected_difficulty)
                if not again and state in ('start','hero'):return
                if again and state=='begin':return
                if again and state in ('start','hero'):
                    self.same_difficulty(state)
                    return
                raise core.BotError('当前难度的重新挑战按钮未出现，已停止')
        g=gray(self.sample())
        require(retry_page(g),'结算页已变化，未重试')
        if advance:
            self.click(467,659,.55)
            screen,_=self.wait(lambda a,g:stage(g) if stage(g) in ('hero','start') else None,
                               '未返回角色或关卡选择页',15)
            return start_next(self,screen,stage,selected_difficulty)
        if again:
            self.report('重新挑战 · 沿用本局难度')
            self.click(810,659,.5)
        else:self.click(467,659,.35)

    def defeat_options(self,state):
        if state=='loss':
            self.wait(lambda a,g:stage(g)=='loss','失败结算已改变，未点击')
            self.click(640,666,.45)
        self.wait(lambda a,g:stage(g)=='lost_options','未确认失败结算页，未继续',8)

    def retry_defeat(self,paid):
        g=gray(self.sample())
        if paid:
            require(loss_receipt(g),'失败领奖页已变化，未重试')
            # A post-payment page can use the two-button layout.
            if match(g,'retry') and match(g,'leave'):x=810
            elif match(g,'loss_again'):x=649
            else:raise core.BotError('已领取，未核实失败页的重新挑战按钮，停止重试')
        else:
            require(stage(g)=='lost_options','失败结算页已变化，未重试')
            x=649
        self.report('失败后重试原关卡 · '+('已领取奖励' if paid else '跳过体力奖励'))
        self.click(x,660,.65)

    def budget_stop(self,money):
        if self.spent>=self.opt.budget:return '已用完体力预算'
        if money<5:return '空闲行程不足 5 点，已停止'
        return ''

    def summary(self,reason):
        count=str(self.started) if self.opt.budget else f'{self.started}/{self.opt.rounds}'
        spend=f'{self.spent}/{self.opt.budget}' if self.opt.budget else str(self.spent)
        return (f'{reason} · 已开局 {count} 次 · 通关 {self.done} 次'
                f' · 消耗 {spend} 点空闲行程')

    def pending_skip(self,a,g):
        # At startup a generic confirmation from a different activity must
        # never be accepted. Require the Red Vine result behind the dimmer.
        from vine_vision import BANK,corr
        for label in ('success','skip','claim'):
            t=BANK[label]
            x,y=BANK['xy_'+label]
            h,w=t.shape
            if corr(g[y-4:y+h+4,x-4:x+w+4],t)<.78:return False
        return bool(skip_dialog(self.v.words(a,320,188,966,554,.81,2)))

    def resume_result(self,state,img):
        if state=='loss_receipt' and not self.opt.retry_loss:
            return '上局失败，未开启重试'
        if self.opt.budget:
            money=balance(self.v,img)
            require(money is not None,'未核实空闲行程余额，未开局')
            reason=self.budget_stop(money)
            if reason:return reason
        self.report('已识别上局结算 · 不重复领取，从下一局开始计数')
        if state=='loss_receipt':
            self.retry_defeat(True)
        elif self.after_result(True,settled=True) is False:
            return '没有后续已解锁角色'

    def run(self):
        limit=self.opt.max_starts
        self.b.deadline=time.monotonic()+limit*1200
        self.owned=set()
        self.levels={}
        self.marks={}
        self.read_levels=False
        self.round=0
        self.last_play=None
        last=''
        entry=True
        playing=False
        nav={'hero':(1107,632),'start':(1118,660)}
        dismissed=set()
        for _ in range(limit*230):
            def ready(a,g):
                s=stage(g)
                if s=='loading' and (last or not entry):return ''
                if entry and not last and not s:
                    s=entrance(g)
                    if not s and not self.opt.advice and self.pending_skip(a,g):s='skip_pending'
                if s=='table':
                    resume=entry or last=='rules' or last in OVERLAYS
                    if not read_hand(a,allow_selected=resume):return ''
                if last=='retry' and s in ('victory','claim'):raise core.BotError('未进入新牌局，禁止重复结算')
                if last=='retry' and s in ('loss','lost_options','receipt','skipped','loss_receipt'):return ''
                if s==last and s!='table':return ''
                return s
            reason=('未识别红藤进度，请关闭其他弹窗，等待游戏画面稳定后重试' if entry and not last
                    else '等待画面超时，请确认八张手牌、当前难度或结算界面')
            s,img=self.wait(ready,reason,
                            45 if last in ('map','start','retry','loading') else 30 if last=='table' else 15)
            if self.opt.advice and s!='table':return '请在牌桌发完 8 张牌后使用提示'
            if s=='loading':
                self.report('正在加载红藤秘弈 · 等待牌局画面')
                last=s
                continue
            if s in SIDE_PAGES:
                require(entry and s not in dismissed,'未能关闭红藤漫游页面，未重复点击')
                label,x,y=SIDE_PAGES[s]
                self.report(f'关闭{label} · 返回角色选择')
                require(stage(gray(self.sample()))==s,'红藤漫游页面已变化，未点击')
                self.click(x,y,.45)
                dismissed.add(s)
                last=s
                continue
            if s in PATH or s=='venue':
                require(entry and not last,'已离开本次牌局，不会重新进场')
                if not self.opt.auto_enter:
                    return '自动进入牌桌已关闭，请从角色、关卡或牌桌开始'
                reach_table(self,s)
                last='venue'
                continue
            if self.opt.budget and s in ('start','hero'):
                money=balance(self.v,img,menu=True)
                require(money is not None,'未核实空闲行程余额，未开局')
                reason=self.budget_stop(money)
                if reason:return self.summary(reason)
            if self.opt.advance and entry and s in ('start','hero'):
                if not start_next(self,s,stage,selected_difficulty):
                    return self.summary('没有后续已解锁角色')
                entry=False
                last='start'
                continue
            if s in ('receipt','skipped','loss_receipt'):
                require(entry and last in ('','loading'),'结算状态与本局不符，未重试或领取')
                reason=self.resume_result(s,img)
                if reason:return self.summary(reason)
                entry=False
                last='retry'
                continue
            if not playing and s in ROUND_STAGES:
                if entry and not self.opt.advice:
                    self.report(f'中途接手 · {ROUND_STAGES[s]} · 当前局计入本次计划')
                    self.read_levels=s not in ('rules','victory','claim','loss','lost_options','skip_pending')
                entry=False
                require(self.started<limit,'开局次数已用完')
                self.rhythm_runs=0
                self.upgrades=0
                self.started+=1
                playing=True
                self.report(f'第 {self.started} 局 · 剩余体力预算 {self.opt.budget-self.spent} 点'
                            if self.opt.budget else f'开局 {self.started}/{limit} · 已通关 {self.done} 次')
            if last=='retry' and s in ('start','hero'):
                self.same_difficulty(s)
                last='start'
                continue
            if s in nav:
                require(entry,'已离开当前挑战，不会切换难度')
                self.report({'hero':'当前角色 · 打开关卡选择','start':'开始当前选中难度'}[s])
                if s=='hero':
                    self.pause(.38)
                    require(character_page(gray(self.sample())),'角色页变化，未点击挑战')
                if s=='start':
                    self.difficulty=selected_difficulty(gray(img))
                    who=actor(self.v,img,gray(img),False)
                    if who and self.difficulty is not None:self.current_level=(who,self.difficulty)
                self.click(*nav[s],.45)
                if s=='start':entry=False
            elif s in ('begin','interlude','win'):
                require(same_round_prompt(gray(img),gray(self.sample())),'回合画面已变化，未点击')
                self.click(640,646,.45)
            elif s=='shop':
                self.shop(img)
            elif s in OVERLAYS:
                require(stage(gray(self.sample()))==s,'牌桌弹窗变化，未操作')
                # Cancel the unfinished target or dismiss just the tooltip.
                # Do not consume, sell or confirm a seal on the user's behalf.
                if s=='stamp_target':self.click(471,659,.35)
                else:self.click(700,347,.35)
                self.wait(lambda a,g:stage(g)=='table','未返回牌桌，请手动关闭详情页')
            elif s=='table':
                if not self.opt.advice and lifted(gray(img)):
                    img=self.clear_selection(img)
                self.play(img)
                if self.opt.advice:return '仅提示 · 已在事务记录显示建议'
            elif s=='rules':
                self.levels=levels(self.v,img)
                self.read_levels=False
                require(stage(gray(self.sample()))=='rules','牌型表已关闭，未点击')
                self.click(639,647,.3)
            elif s=='victory':
                self.wait(lambda a,g:stage(g)=='victory','通关统计已变化，未点击')
                self.report('竞秘成功 · 查看奖励选项')
                self.click(640,666,.45)
            elif s in ('loss','lost_options'):
                import re
                words=self.v.words(img,465,200,830,310,.76,3)
                progress=next((m[0] for t,_,_ in words if (m:=re.search(r'[1-9][0-9]?/[1-9][0-9]?',t))),None)
                where=f' · 回合 {progress}' if progress else ''
                if self.opt.budget:
                    require(not self.spent or self.round>0,'未确认新一局出牌，不重复领取')
                    self.report(f'竞秘失败{where} · 核对可领份数')
                    self.defeat_options(s)
                    reason=self.budget_stop(self.settlement(failed=True))
                    if reason or not self.opt.retry_loss:
                        return self.summary(reason or '失败后已领取，未开启重试')
                else:
                    self.report(f'竞秘失败{where} · 本局计入开局次数')
                    if not self.opt.retry_loss or self.started>=limit:
                        return self.summary(f'竞秘失败{where}，保留结算页')
                    self.defeat_options(s)
                self.retry_defeat(bool(self.opt.budget))
            elif s in ('claim','skip_pending'):
                require(not (self.done or self.spent) or self.round>0,'未确认新一局出牌，已停止重复结算')
                if s=='skip_pending':
                    require(not self.opt.claim,'正在确认跳过奖励，与领奖设置冲突，请手动处理')
                    money=None
                else:money=self.settlement()
                self.done+=1
                reason=self.budget_stop(money) if self.opt.budget else ''
                again=self.started<limit and not reason
                if self.after_result(again) is False:return self.summary('没有后续已解锁角色')
                if not again:return self.summary(reason or '已达到开局次数')
            else:raise core.BotError('不在可开始的牌局中，已停止')
            if s in ('claim','skip_pending','loss','lost_options'):
                playing=False
                entry=False
                self.owned.clear()
                self.levels.clear()
                self.marks={}
                self.round=0
                self.last_play=None
                self.read_levels=False
                s='retry'
            last=s
        raise core.BotError('超过本次牌局操作上限，已停止')
