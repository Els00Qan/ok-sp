"""Silver Palace window backend for Qian0318/sp-auto-coffee (MIT, spcoffee/LICENSE)."""
import logging,threading,time
from pathlib import Path
from screen import Capture,w,locate,read_only,is_game,cv2,win32api,win32process,win32con
from actions import down,perform,background_input,send
from viewport import Viewport, task_frame
from vision import Seen,Vision
from affairs import Affairs,CafeBot
from race import Race,RacePlan
from vine import Vine,VinePlan
from spcoffee import coffee_bot as core
from PySide6.QtCore import QObject,Signal
import pythoncom

CONFIG=Path(__file__).resolve().parent/'spcoffee'/'config.json'

class CoffeeLog(logging.Handler):
    def __init__(self,notify):
        super().__init__(logging.INFO)
        self.notify=notify
    def emit(self,record):
        self.notify(record.getMessage().replace('Esc','F8')[:95])

class Bridge:
    def __init__(self,h,config,stop,background,preview):
        self.h=h
        self.config=config
        self.stop=stop
        self.background=background
        self.cursor_sync=False
        self.cam=Capture()
        self.preview=preview
        self.next_preview=0
        self.deadline=None
        self.held=None
        self.owner=win32process.GetWindowThreadProcessId(h)
        self.dims=None
        self.last_frame=None
        self.payment_check=None
        self.bg_clicked=False
        self.coffee_click=False

    def valid(self):
        return (not self.stop.is_set() and not down(0x77)
                and (not self.deadline or time.monotonic()<self.deadline))

    def check(self):
        if not self.valid() or not is_game(self.h) or self.owner!=win32process.GetWindowThreadProcessId(self.h):
            raise core.AbortRequested('事务已停止')
        if self.deadline and time.monotonic()>self.deadline:
            raise core.AbortRequested('本次事务超时，已停止')
        bg=w.GetForegroundWindow()!=self.h
        if bg and not self.background:
            raise core.AbortRequested('游戏已切出，事务停止')
        if self.held is not None and self.held!=bg:
            raise core.AbortRequested('长按期间窗口焦点变化，已松开空格')
        return bg

    def raw(self):
        self.check()
        img=self.cam.grab(self.h)
        layout=Viewport.detect(img)
        if self.dims is not None and layout!=self.dims:
            raise core.AbortRequested('游戏画面布局变化，请重新启动事务')
        self.dims=layout
        img=layout.frame(img)
        if self.cursor_sync:self.last_frame=img
        if time.monotonic()>=self.next_preview:
            pic=cv2.resize(img,(640,360),interpolation=cv2.INTER_AREA)
            pic[337:,:139]=0
            self.preview(pic)
            self.next_preview=time.monotonic()+.6
        return img

    def grab(self):
        return core.normalize_frame(self.raw(),self.config.baseline,self.config.aspect_tolerance)

    def grab_regions(self,rects):
        frame=self.raw()
        sy,sx=frame.shape[0]/self.config.baseline[1],frame.shape[1]/self.config.baseline[0]
        out=[]
        for r in rects:
            box=frame[round(r.y*sy):round((r.y+r.h)*sy),round(r.x*sx):round((r.x+r.w)*sx)]
            out.append(cv2.resize(box,(r.w,r.h),interpolation=cv2.INTER_AREA))
        return tuple(out)

    def click(self,point):
        x,y=point
        pixel=(round(x*2560/self.config.baseline[0]),round(y*1440/self.config.baseline[1]))
        bg=self.check()
        self.bg_clicked |= bg
        method=background_input if bg else perform
        since=time.monotonic()
        def refreshed():
            if time.monotonic()-since<.7:return True
            before=self.last_frame
            self.check()
            after=self.raw()
            if before is None or before.shape!=after.shape:return False
            a,b=(task_frame(pic) for pic in (before,after))
            if self.payment_check is not None and not self.payment_check(b):return False
            from vine import stage,gray,lifted,read_hand
            ga,gb=gray(a),gray(b)
            from vine_entry import entrance
            page=stage(ga)
            if pixel==(1280,1292) and page in ('interlude','begin','win'):
                from vine import same_round_prompt
                return same_round_prompt(ga,gb)
            if (page or entrance(ga))!=(stage(gb) or entrance(gb)):return False
            if pixel==(1604,1292) and page=='shop':
                from vine import same_shop_next
                return same_shop_next(ga,gb)
            if pixel==(2236,1320) and page=='start':
                from vine import same_start_target
                return same_start_target(ga,gb)
            if page=='table':
                if lifted(ga)!=lifted(gb):return False
                if read_hand(a,allow_selected=True)!=read_hand(b,allow_selected=True):return False
            x0,y0=pixel[0]//2,pixel[1]//2
            crop=(slice(max(0,y0-18),y0+18),slice(max(0,x0-45),x0+45))
            return cv2.absdiff(ga[crop],gb[crop]).mean()<14
        opts=dict(background=self.background,cursor_sync=self.cursor_sync,refresh=refreshed,
                  coffee_click=self.coffee_click)
        if not method(self.h,'click',Seen('事务','click',pixel),opts,self.valid,self.dims):
            raise core.AbortRequested('点击条件变化，已暂停事务')
        self.stop.wait(.100 if self.coffee_click else .05)

    def interact(self,move='F'):
        if move not in ('F','near','menu'):
            raise ValueError('未知交互')
        method=background_input if self.check() else perform
        opts=dict(background=self.background,vine_entry=move=='menu')
        if not method(self.h,move,Seen('事务',move),opts,self.valid,self.dims):
            raise core.AbortRequested('交互中止')

    def key_down(self,key):
        if key.lower()!='space' or self.held is not None:
            raise core.BotError('工坊按键异常')
        bg=self.check()
        if bg:
            w.PostMessage(self.h,win32con.WM_KEYDOWN,32,0x390001)
        else:
            if down(32) or any(down(k) for k in (17,18,91,92)):
                raise core.AbortRequested('请先松开空格和修饰键')
            if w.GetForegroundWindow()!=self.h:
                raise core.AbortRequested('焦点变化，停止按键')
            send('Space',False)
        self.held=bg

    def key_up(self,key):
        mode,self.held=self.held,None
        if mode is True:
            if w.IsWindow(self.h) and self.owner==win32process.GetWindowThreadProcessId(self.h):
                w.PostMessage(self.h,win32con.WM_KEYUP,32,0xC0390001)
        elif mode is False:
            send('Space',True)

    def press(self,key):
        self.key_down(key)
        try:
            for _ in range(4):
                self.stop.wait(.012)
                self.check()
        finally:self.key_up(key)

    def close(self):
        try:
            self.key_up('space')
            if (self.bg_clicked and is_game(self.h) and w.GetForegroundWindow()!=self.h
                    and self.owner==win32process.GetWindowThreadProcessId(self.h)):
                w.PostMessage(self.h,win32con.WM_ACTIVATE,win32con.WA_INACTIVE,0)
        except w.error:
            logging.debug('Game window closed during cleanup')
        finally:self.cam.close()

class Coffee(QObject):
    finished=Signal(str)
    event=Signal(str)
    preview=Signal(object)
    def __init__(self):
        super().__init__()
        self.stop=threading.Event()
        self.thread=None

    def start(self,background,plan=None):
        self.stop.clear()
        self.thread=threading.Thread(target=self.run,args=(background,plan),name='Coffee',daemon=True)
        self.thread.start()

    def run(self,background,plan=None):
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        bridge=None
        handler=CoffeeLog(self.event.emit)
        old=core.log.level
        # Only the embedded coffee engine uses this callback. Standalone
        # spcoffee keeps its own hotkey when run without OK-SP.
        original_stop=core.esc_pressed
        core.esc_pressed=lambda: self.stop.is_set() or down(0x77)
        core.log.addHandler(handler)
        core.log.setLevel(logging.INFO)
        message='事务已停止'
        try:
            h=locate()
            if not h:raise core.BotError('请先还原游戏窗口')
            if read_only(h) and not (isinstance(plan,VinePlan) and plan.advice):raise core.BotError('游戏权限较高，请用管理员快捷方式重开助手')
            if not background:
                self.event.emit("请在 5 秒内切回游戏")
                for _ in range(100):
                    if self.stop.wait(.05):raise core.AbortRequested('事务已停止')
                    if w.GetForegroundWindow()==h:break
            cfg=core.load_config(CONFIG)
            bridge=Bridge(h,cfg,self.stop,background,self.preview.emit)
            if isinstance(plan,VinePlan):
                message=Vine(bridge,self.event.emit,plan,Vision()).run()
                return
            if isinstance(plan,RacePlan):
                message=Race(bridge,self.event.emit,plan,Vision()).run()
                return
            # Only the coffee paths use the slower click cadence.
            bridge.coffee_click=True
            bot=CafeBot(cfg)
            bot.screen=bot.input=bridge
            message=Affairs(bridge,bot,self.event.emit,plan,Vision() if plan else None).run()
        except core.BotError as exc:
            message=str(exc).replace('Esc','F8')
        except Exception as exc:
            logging.exception("Coffee")
            message='事务停止 · '+str(exc)
        finally:
            try:
                if bridge:bridge.close()
            finally:
                core.esc_pressed=original_stop
                core.log.removeHandler(handler)
                core.log.setLevel(old)
                pythoncom.CoUninitialize()
                self.finished.emit(message)
