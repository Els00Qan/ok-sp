"""Window-only navigation for 城中动向 / 万能事务. All coordinates below are 720p."""
from pathlib import Path
import time
import re
from dataclasses import dataclass
import cv2
import numpy as np

from spcoffee import coffee_bot as core
from vision import match

with np.load(Path(__file__).with_name('affairs_hud.npz')) as archive:
    T = {k:archive[k] for k in archive}


def color720(frame):
    return cv2.resize(frame,(1280,720),interpolation=cv2.INTER_AREA)


def gray720(frame):
    if frame.shape[:2] != (720,1280):
        frame = cv2.resize(frame,(1280,720),interpolation=cv2.INTER_AREA)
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

    def __post_init__(self):
        if self.mode not in ('daily','peak') or not 1<=self.rounds<=15 or not 2<=self.budget<=300:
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
            if not name and allow_session:
                obs = self.bot.analyzer.analyze(frame)
                if obs.step:
                    name = 'playing'
            if name in allowed and name==last:
                return name,frame
            last = name
            self.bridge.stop.wait(.065)
        raise core.BotError(reason)

    def enter(self):
        stage,frame = self.wait({'affairs','map','counter','daily','peak','playing',
                                 'claim','receipt'},8,'未找到咖啡工坊入口或制作界面',True)
        if stage=='affairs':
            self.report('万能事务 · 进入咖啡工坊')
            click720(self.bridge,127,521)
            stage,frame = self.wait({'map','counter','daily','peak'},12,'未找到咖啡工坊地图')
        if stage=='map':
            self.report('咖啡工坊 · 快速移动到柜台')
            click720(self.bridge,1079,657)
            stage,frame = self.wait({'counter','daily','peak'},35,'请走近柜台，等待 F 咖啡工坊提示')
        if stage=='counter':
            self.report('柜台 · 按 F 进入')
            self.bridge.interact()
            stage,frame = self.wait({'daily','peak'},12,'未打开咖啡工坊菜单')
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
        available = balance(self.v,color720(frame),menu=True)
        if available is None or available < self.minimum:
            raise core.BotError('空闲行程不足或余额无法识别，未开局')
        if not self.bot.analyzer.detect_entry(frame).is_menu:
            raise core.BotError('开始制作按钮未通过复核')
        self.report(('理论与实践' if stage=='daily' else '峰值营业')+' · 开始制作')
        self.bridge.click(self.bridge.config.entry.click)
        return stage

    @property
    def minimum(self):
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
        charge = self.read_bill()
        allowed = min(charge.balance,self.plan.budget-self.spent)
        while charge.cost>allowed:
            if (self.plan.mode!='peak' or not charge.adjustable or charge.count<2
                    or allowed<2 or charge.maximum>100):
                raise core.BotError('余额或剩余预算不足，已保留结算页')
            click720(self.bridge,530,350)
            self.bridge.stop.wait(.22)
            charge = self.read_bill(charge)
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

    def run(self):
        while self.done<self.plan.rounds and self.plan.budget-self.spent>=self.minimum:
            self.report(f'第 {self.done+1} 局 · 剩余预算 {self.plan.budget-self.spent}')
            self.bridge.deadline = time.monotonic()+720
            stage = self.enter()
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
