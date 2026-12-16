"""Window-only navigation for 城中动向 / 万能事务. All coordinates below are 720p."""
from pathlib import Path
import time
import re
from dataclasses import dataclass
import cv2
import numpy as np

from spcoffee import coffee_bot as core
from vision import match
from viewport import task_frame

with np.load(Path(__file__).with_name('affairs_hud.npz')) as archive:
    T = {k:archive[k] for k in archive}


def color720(frame):
    return task_frame(frame)


def gray720(frame):
    if frame.shape[:2] != (720,1280):
        frame = task_frame(frame)
    return cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY) if frame.ndim==3 else frame


def visible(g,key,threshold=.80,region=None,bank=T):
    t = bank[key]
    h,w = t.shape
    if region is None:
        x,y = bank['xy_'+key]
        region = (max(0,x-5),max(0,y-5),x+w+5,y+h+5)
    x,y,r,b = region
    roi = g[y:b,x:r]
    _,value,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    # Correlation alone also matches a disabled or dimmed control behind a modal.
    if value < threshold:
        return False
    patch = roi[v:v+h,u:u+w]
    return patch.std() > t.std()*.72 and patch.max() >= t.max()*.74


def screen_name(g):
    if visible(g,'heading') and visible(g,'card'):
        return 'affairs'
    if visible(g,'map') and visible(g,'travel'):
        return 'map'
    if visible(g,'cafe'):
        if visible(g,'start') and (visible(g,'daily') or visible(g,'last_row')):
            return 'daily'
        if visible(g,'peak') and visible(g,'peak_start'):
            return 'peak'
    if visible(g,'complete'):
        if visible(g,'exit') and visible(g,'retry') and visible(g,'obtained'):
            return 'receipt'
        if visible(g,'claim') and visible(g,'chest'):
            return 'claim'
        return 'settling'
    if visible(g,'counter',.78):
        f,_ = match(cv2.resize(g[353:400,600:661],(122,94)),'f')
        if f>.79:
            return 'counter'
    return ''


def counter_ahead(g):
    """The floating name and cup grow together on the last steps to the counter."""
    from vine_entry import locate,world
    if not world(g):
        return False
    for scale in (1.,1.1,1.2,1.3,1.4,1.5):
        label = cv2.resize(T['sign'],None,fx=scale,fy=scale)
        point = locate(g,label,(427,100,855,345),.64)
        if not point:
            continue
        x,y = point
        cup = cv2.resize(T['cup_sign'],None,fx=scale,fy=scale)
        if locate(g,cup,(x-36,y-96,x+36,y-12),.70):
            return True
    return False


class CafeAnalyzer(core.Analyzer):
    """Secondary two-label check for scaled or compressed order panels."""
    def _detect_step(self,gray):
        g = gray720(gray)
        if visible(g,'beans') and visible(g,'cups'):
            return self.config.steps[0],{'step1':100}
        if visible(g,'base') and visible(g,'syrup'):
            return self.config.steps[1],{'step2':100}
        return super()._detect_step(gray)


class CafeBot(core.CoffeeBot):
    def __init__(self,config):
        self.config = config
        self.analyzer = CafeAnalyzer(config)
        self.screen = self.input = None


def click720(bridge,x,y):
    w,h = bridge.config.baseline
    bridge.click((round(x*w/1280),round(y*h/720)))



@dataclass(frozen=True)
class Plan:
    mode: str
    rounds: int
    budget: int
    exact_ten: bool=False

    def __post_init__(self):
        if self.exact_ten and (self.mode,self.rounds,self.budget)!=('peak',1,10):
            raise ValueError('城中漫游只允许一局峰值营业，恰好 10 点')
        if self.mode not in ('daily','peak') or not 1<=self.rounds<=15 or (self.budget!=0 and not 2<=self.budget<=300):
            raise ValueError('营业设置超出范围')


@dataclass(frozen=True)
class Bill:
    balance: int
    count: int
    maximum: int
    cost: int
    coins: int
    adjustable: bool


def digits(v,img,rect):
    tokens = v.words(img,*rect,.85,4)
    return tokens[0][0] if len(tokens)==1 else ''


def fraction(text):
    m = re.fullmatch(r'(\d{1,3})/(\d{1,3})',text)
    if not m:
        return None
    a,b = map(int,m.groups())
    if b==0 or a>b:
        return None
    return a,b


def balance(v,img,menu=False):
    pair = fraction(digits(v,img,(1080,23,1150,56) if menu else (1150,26,1225,54)))
    if pair and pair[1]==300:
        return pair[0]


def bill(v,img,mode):
    g = gray720(img)
    if screen_name(g)!='claim' or not visible(g,'fee',.76,(803,607,885,640)):
        return None
    _,q,_,(x,_) = cv2.minMaxLoc(cv2.matchTemplate(g[610:640,847:920],T['ticket'],cv2.TM_CCOEFF_NORMED))
    if q<.81:
        return None
    left = 847+x+16
    money = balance(v,img)
    parts = fraction(digits(v,img,(585,388,692,415)))
    cost = digits(v,img,(left,610,left+39,639))
    coins = digits(v,img,(590,481,689,505))
    if (money is None or not parts or not re.fullmatch(r'[1-9]\d{0,2}',cost)
            or not re.fullmatch(r'[1-9]\d{2,6}',coins)):
        return None
    n,limit = parts
    cost,coins = int(cost),int(coins)
    if not n or coins!=cost*1000:
        return None
    if mode=='daily':
        if (n,limit,cost)!=(1,1,20):
            return None
    elif cost!=n*2:
        return None
    return Bill(money,n,limit,cost,coins,visible(g,'minus',.78))


class Affairs:
    """Each navigation input is sent once and has to produce the next screen."""
    def __init__(self,bridge,bot,report,plan,reader):
        self.plan = plan
        self.v = reader
        self.spent = self.done = self.coins = 0
        self.bridge = bridge
        self.bot = bot
        self.report = report

    def wait(self,allowed,timeout,reason,allow_session=False):
        deadline = time.monotonic()+timeout
        last = None
        while time.monotonic()<deadline:
            frame = self.bridge.grab()
            g = gray720(frame)
            name = screen_name(g)
            if not name and 'approach' in allowed and counter_ahead(g):
                name = 'approach'
            if not name and allowed.intersection(('world','game_menu','city')):
                from vine_entry import menu_target,affairs_target,world
                if 'game_menu' in allowed and menu_target(g):
                    name = 'game_menu'
                elif 'city' in allowed and affairs_target(g):
                    name = 'city'
                elif 'world' in allowed and world(g):
                    name = 'world'
            if not name and allow_session:
                obs = self.bot.analyzer.analyze(frame)
                if obs.step:
                    name = 'playing'
                elif self.plan is None and self.bot.analyzer.detect_entry(frame).is_menu:
                    name = 'menu'
            if name in allowed and name==last:
                return name,frame
            last = name
            self.bridge.stop.wait(.065)
        raise core.BotError(reason)

    def enter(self):
        from vine_entry import menu_target,affairs_target
        stage,frame = self.wait({'world','game_menu','city','affairs','map','approach','counter',
                                 'daily','peak','menu','playing','claim','receipt'},8,
                                '请从大世界、城中动向或咖啡工坊开始',True)
        if stage=='world':
            self.report('大世界 · 打开游戏菜单')
            self.bridge.interact('menu')
            stage,frame = self.wait({'game_menu'},8,'未找到游戏菜单中的城中动向')
        for source,target,label,destination in (
                ('game_menu',menu_target,'城中动向','city'),
                ('city',affairs_target,'万能事务','affairs')):
            if stage!=source:
                continue
            point = target(gray720(frame))
            if not point:
                raise core.BotError(f'未确认「{label}」入口')
            self.report(f'咖啡工坊 · 进入{label}')
            click720(self.bridge,*point)
            stage,frame = self.wait({destination},12,f'未能打开「{label}」')
        if stage=='affairs':
            self.report('万能事务 · 进入咖啡工坊')
            click720(self.bridge,127,521)
            stage,frame = self.wait({'map','counter','daily','peak'},12,'未找到咖啡工坊地图')
        arrival = {'approach','counter','daily','peak'}
        if stage=='map':
            self.report('咖啡工坊 · 快速移动到柜台')
            click720(self.bridge,1079,657)
            stage,frame = self.wait(arrival,40,'请面向咖啡工坊柜台，等待 F 提示')
        for step in range(4):
            if stage!='approach':
                break
            self.report(f'咖啡工坊 · 走近柜台，第 {step+1} 步')
            self.bridge.interact('near')
            self.bridge.stop.wait(.18)
            stage,frame = self.wait(arrival,4,'未找到柜台标记，已停止前进')
        if stage=='approach':
            raise core.BotError('未出现 F 咖啡工坊提示，已停止前进')
        if stage=='counter':
            self.report('柜台 · 按 F 进入')
            self.bridge.interact()
            stage,frame = self.wait({'daily','peak'},12,'未打开咖啡工坊菜单')
        if self.plan is None:
            if stage in ('daily','peak','menu'):
                self.report('只制作 · 沿用当前营业模式')
                self.bot._enter_from_menu()
            return stage
        return self.start_menu(stage,frame)

    def start_menu(self,stage,frame):
        if stage not in ('daily','peak'):
            return stage
        if stage!=self.plan.mode:
            click720(self.bridge,118 if stage=='peak' else 278,82)
            stage,frame = self.wait({self.plan.mode},6,'未能切换营业模式')
        if stage=='daily' and not visible(gray720(frame),'lesson'):
            if not visible(gray720(frame),'last_row'):
                raise core.BotError('没有找到末关「理论与实践」')
            click720(self.bridge,131,592)
            self.bridge.stop.wait(.55)
            stage,frame = self.wait({'daily'},5,'未能切换日常关卡')
        if stage=='daily' and not visible(gray720(frame),'lesson'):
            raise core.BotError('未确认选中「理论与实践」')
        if self.plan.budget:
            available = balance(self.v,color720(frame),menu=True)
            if self.plan.exact_ten and (available is None or available<10):
                self.report('空闲行程不足 10 点或余额不清楚，跳过咖啡')
                return 'insufficient'
            if available is None or available < self.minimum:
                raise core.BotError('空闲行程不足或余额无法识别，未开局')
        if not self.bot.analyzer.detect_entry(frame).is_menu:
            raise core.BotError('开始制作按钮未通过复核')
        self.report(('理论与实践' if stage=='daily' else '峰值营业')+' · 开始制作')
        self.bridge.click(self.bridge.config.entry.click)
        return stage

    @property
    def minimum(self):
        if self.plan.exact_ten:return 10
        return 20 if self.plan.mode=='daily' else 2

    def read_bill(self,previous=None):
        last = None
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            frame = color720(self.bridge.grab())
            current = bill(self.v,frame,self.plan.mode)
            if current and current==last:
                if previous is None or (current.maximum==previous.maximum
                        and current.count==previous.count-1 and current.balance==previous.balance):
                    return current
            last = current
            self.bridge.stop.wait(.085)
        raise core.BotError('未确认份数、银币与空闲行程消耗，请手动查看结算')

    def collect(self):
        if not self.plan or not self.plan.budget:
            raise core.BotError('领取奖励已关闭')
        charge = self.read_bill()
        if self.plan.exact_ten and (self.done or self.spent or charge.balance<10 or charge.cost<10):
            raise core.BotError('峰值营业无法领取恰好 10 点，未确认领取')
        allowed = min(charge.balance,self.plan.budget-self.spent)
        while charge.cost>allowed:
            if (self.plan.mode!='peak' or not charge.adjustable or charge.count<2
                    or allowed<2 or charge.maximum>100):
                raise core.BotError('余额或剩余预算不足，已保留结算页')
            click720(self.bridge,530,350)
            self.bridge.stop.wait(.22)
            charge = self.read_bill(charge)
        if self.plan.exact_ten and (charge.count,charge.cost,charge.coins)!=(5,10,10000):
            raise core.BotError('未确认 5 份、10 点空闲行程，未确认领取')
        self.report(f'领取 {charge.count} 份 · 消耗 {charge.cost} 空闲行程')
        click720(self.bridge,864,660)
        # Never retry a debit. Require the receipt, actual reward and new balance.
        expires = time.monotonic()+9
        while time.monotonic()<expires:
            img = color720(self.bridge.grab())
            if screen_name(gray720(img))=='receipt':
                coins = digits(self.v,img,(592,384,685,421))
                after = balance(self.v,img)
                if coins==str(charge.coins) and after==charge.balance-charge.cost:
                    self.done += 1
                    self.spent += charge.cost
                    self.coins += charge.coins
                    self.report(f'已核对 {coins} 银币 · 空闲行程剩余 {after}')
                    click720(self.bridge,469,660)
                    return after
            self.bridge.stop.wait(.16)
        raise core.BotError('领取已点击一次，未确认到账，请手动查看，未重试')

    def replay(self):
        """Only the central replay button on an unclaimed result can start a new order."""
        from vine import skip_dialog
        _,frame = self.wait({'claim'},12,'未找到营业结算，未重新挑战')
        if not visible(gray720(frame),'retry',.82,(548,630,742,693)):
            raise core.BotError('未确认中间的重新挑战按钮，已保留结算页')
        self.report('不领奖 · 重新挑战')
        click720(self.bridge,640,659)
        self.bot.analyzer.clear_recorded_order_row()
        deadline = time.monotonic()+35
        confirmed = False
        last = None
        while time.monotonic()<deadline:
            frame = self.bridge.grab()
            page = screen_name(gray720(frame))
            if page in ('daily','peak') and page==last:
                self.start_menu(page,frame)
                return
            if not page and self.bot.analyzer.analyze(frame).step:
                return
            if not confirmed and page in ('','settling'):
                words = self.v.words(color720(frame),320,188,966,554,.81,2)
                prompt = skip_dialog(words)
                if prompt and prompt==last:
                    self.report('已确认跳过本局奖励')
                    click720(self.bridge,*prompt[1:])
                    confirmed = True
                    prompt = None
                page = prompt
            last = page
            self.bridge.stop.wait(.10)
        raise core.BotError('未确认下一局开始，未领取奖励，也未重复点击')

    def run_unpaid(self):
        self.bridge.deadline = time.monotonic()+720
        if self.enter() in ('claim','receipt'):
            return '已在结算页，保留当前奖励，未开局'
        for number in range(1,self.plan.rounds+1):
            self.bridge.deadline = time.monotonic()+720
            if number>1:
                self.replay()
            self.report(f'第 {number}/{self.plan.rounds} 局 · 不领取奖励')
            self.bot._run_session()
            self.done += 1
        return f'已完成 {self.done} 局 · 未领取奖励，消耗 0 点空闲行程'

    def run(self):
        if self.plan is None:
            self.bridge.deadline = time.monotonic()+720
            if self.enter() not in ('claim','receipt'):
                self.bot._run_session()
            return '已到结算页 · 未领取奖励'
        if self.plan.budget==0:
            return self.run_unpaid()
        while self.done<self.plan.rounds and self.plan.budget-self.spent>=self.minimum:
            self.report(f'第 {self.done+1} 局 · 剩余预算 {self.plan.budget-self.spent}')
            self.bridge.deadline = time.monotonic()+720
            stage = self.enter()
            if self.plan.exact_ten:
                if stage=='insufficient':return '未消耗空闲行程'
                if stage!='peak':raise core.BotError('未确认本次峰值营业开局，未领取')
            if stage=='receipt':
                return '已在领取后的页面，未重复操作'
            if stage!='claim':
                self.bot._run_session()
                self.wait({'claim'},10,'未发现可领取的营业奖励，已停止')
            after = self.collect()
            if (self.done==self.plan.rounds or after<self.minimum
                    or self.plan.budget-self.spent<self.minimum):
                break
            self.wait({'daily','peak'},10,'已领取，未能返回营业菜单')
            self.bot.analyzer.clear_recorded_order_row()
        return f'已核对 {self.done} 局 · 消耗 {self.spent} · 共 {self.coins:,} 银币'
