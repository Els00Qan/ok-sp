"""Cooldowns, foreground gestures and window-specific background input."""
import ctypes as c
from viewport import client_point, physical_shape
import time
import threading
import win32api
import win32con as wc
import win32process
from screen import u, w, is_game

DEFAULTS=dict(background=True, talk=True, skip=False,
              auto_combat=False, combat_background=False, guard=True, dodge=True, dodge_ms=200, hold=1150,
              quest=False, navigate=True, quest_fight=False,
              hotel=False, hotel_start=False, hotel_route=False, hotel_click_ms=100)
class Gate:
    def __init__(self):
        self.last=None
        self.hits=0
        self.until=0
        self.pending=0
        self.tried=None
        self.fallback=0
        self.failed=0
        self.no_target=0
        self.latch=None

    def choose(self, seen, cfg, now):
        key=(seen.action,seen.label)
        if not seen.action:
            self.hits=0
            self.no_target+=1
            if self.no_target>=3:
                self.latch=None
                self.tried=None
            return
        self.no_target=0
        if self.last==key and (not seen.point or max(abs(a-b) for a,b in zip(self.point,seen.point)) < 45):
            self.hits+=1
        else:
            self.hits=1
        self.last,self.point=key,seen.point
        if now<self.until or self.hits<2:
            return
        if seen.action=='space':
            return 'Space'
        if seen.action in ('skip','next','confirm'):
            return 'click'

    def record(self, seen, move, now):
        self.until=now+(.65 if move=='hold' else .84)
        self.hits=0
        if seen.action=='skip':
            self.pending=now+4
        elif seen.action=='confirm':
            self.pending=0

class Mouse(c.Structure):
    _fields_=[('x',c.c_long),('y',c.c_long),('data',c.c_ulong),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Key(c.Structure):
    _fields_=[('vk',c.c_ushort),('scan',c.c_ushort),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Event(c.Union):
    _fields_=[('mouse',Mouse),('key',Key)]
class Input(c.Structure):
    _fields_=[('kind',c.c_ulong),('event',Event)]

WHEEL={'scroll_down':-120,'scroll_up':120}
SCANS={'hotel_card':2,'menu':1,'todo':60,'F':33,'Space':57,'dodge':42,'walk':17,'near':17,'left':30,'right':32,'back':31}
VIRTUAL={'menu':wc.VK_ESCAPE,'todo':wc.VK_F2,'F':ord('F'),'Space':wc.VK_SPACE,'dodge':wc.VK_SHIFT,
         'walk':87,'near':87,'left':65,'right':68,'back':83}
DURATION={'walk':.46,'near':.16,'left':.20,'right':.20,'back':.20}
COFFEE_SETTLE=.100
COFFEE_PRESS=.096

def duration(move,cfg,default):
    if move=='click' and cfg.get('coffee_click'):return COFFEE_PRESS
    return cfg['hold']/1000 if move=='hold' else DURATION.get(move,default)
def send(key,up):
    if key in SCANS:
        inp=Input(1,Event(key=Key(0,SCANS[key],8 | (2 if up else 0),0,0)))
    elif key=='guard':
        inp=Input(0,Event(mouse=Mouse(0,0,0,16 if up else 8,0,0)))
    elif key in ('hold','click','attack'):
        inp=Input(0,Event(mouse=Mouse(0,0,0,4 if up else 2,0,0)))
    else:
        raise ValueError('未知操作')
    if u.SendInput(1,c.byref(inp),c.sizeof(Input))!=1:
        raise RuntimeError("系统拒绝输入，请检查助手与游戏权限是否一致")

def down(vk):
    return bool(u.GetAsyncKeyState(vk)&0x8000)

def background_combat(cfg):
    return bool(cfg and cfg.get('auto_combat') and cfg.get('background')
                and cfg.get('combat_background') and not cfg.get('hotel'))

def same_target(h,owner):
    try:
        return w.IsWindow(h) and win32process.GetWindowThreadProcessId(h)==owner
    except Exception:
        return False

class BasicAttack:
    """One held attack, released on HUD loss, intervention or focus change."""
    def __init__(self):
        self.held=None
        self.posted=None
        self.hits=0
        self.lock=threading.RLock()
        self.last=0.

    def release(self):
        with self.lock:
            self.hits=0
            if self.posted:
                h,owner,pos=self.posted
                if same_target(h,owner):
                    w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
                self.posted=None
            if not self.held:return
            send('attack',True)
            self.held=None

    def watch(self):
        # The independent UI timer keeps polling even if the next WGC frame stalls.
        with self.lock:
            if not (self.held or self.posted):return
            if down(wc.VK_F8) or time.monotonic()-self.last>.32:
                self.release()
            elif self.held and self.held[0]!=w.GetForegroundWindow():
                self.release()
            elif self.posted:
                h,owner,_=self.posted
                if not same_target(h,owner) or w.GetForegroundWindow()==h or w.IsIconic(h):
                    self.release()

    def update(self,h,bg,allowed,shape,cfg=None):
        with self.lock:
            self.last=time.monotonic()
            if bg:
                if self.held or not background_combat(cfg):
                    self.release()
                    return False
                return self._background(h,allowed,shape)
            if self.posted:
                self.release()
                return False
            return self._update(h,bg,allowed,shape)

    def _background(self,h,allowed,shape):
        # A separate window message pair. Never move, activate or inject desktop input.
        if not allowed() or not is_game(h) or down(wc.VK_F8) or w.IsIconic(h) or w.GetForegroundWindow()==h:
            self.release()
            return False
        _,_,width,height=w.GetClientRect(h)
        owner=win32process.GetWindowThreadProcessId(h)
        pos=((height//2)<<16)|(width//2)
        if (height,width)!=physical_shape(shape) or (self.posted and self.posted!=(h,owner,pos)):
            self.release()
            return False
        if self.posted:return True
        self.hits+=1
        if self.hits<2:return False
        if not allowed() or not same_target(h,owner) or w.GetForegroundWindow()==h or w.IsIconic(h):
            self.release()
            return False
        w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        self.posted=(h,owner,pos)
        return True

    def _update(self,h,bg,allowed,shape):
        if (bg or not allowed() or not is_game(h) or down(wc.VK_F8) or
            any(down(k) for k in (2,16,17,18,91,92)) or w.GetForegroundWindow()!=h):
            self.release()
            return False
        _,_,width,height=w.GetClientRect(h)
        identity=(h,win32process.GetWindowThreadProcessId(h),width,height)
        if (height,width)!=physical_shape(shape) or (self.held and identity!=self.held):
            self.release()
            return False
        if w.WindowFromPoint(w.GetCursorPos())!=h:
            self.release()
            return False
        if self.held:return True
        self.hits+=1
        if self.hits<2 or down(1) or not allowed():return False
        if w.GetForegroundWindow()!=h:return False
        send('attack',False)
        self.held=identity
        return True

def perform(h, move, seen, cfg, allowed, shape):
    if move not in SCANS and move not in WHEEL and move not in ('click','hold','guard','attack','turn_left','turn_right'):
        return False
    if move=='todo' and not cfg.get('daily_nav'):return False
    if move=='menu' and not (cfg.get('prepare_combat') or cfg.get('vine_entry')):return False
    if move in WHEEL and not cfg.get('prepare_combat'):return False
    height,width=physical_shape(shape)
    def safe():
        return (allowed() and w.GetForegroundWindow()==h and not down(0x77)
                and w.GetClientRect(h)==(0,0,width,height)
                and not any(down(k) for k in (17,18,91,92)))
    blocked={'guard':(2,16),'dodge':(16,2)}.get(move,(1,2,70,32))
    if cfg.get('hotel') and move in ('walk','near','turn_left','turn_right','F') and not cfg.get('hotel_start'):
        return False
    if move=='hotel_card':
        if seen.action!=move or not all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route')):return False
        blocked+=(49,50,51,52,16)
    if cfg.get('hotel') and move=='attack':
        blocked+=(16,49,50,51,52,69,81)
    if move in DURATION or move in ('turn_left','turn_right','attack'):
        blocked+=(87,65,83,68,16)
    if not safe() or not is_game(h) or any(down(k) for k in blocked):
        return False
    if move in ('turn_left','turn_right'):
        can_turn = (cfg.get('daily_nav') or cfg.get('quest') and cfg.get('navigate')
                    or cfg.get('hotel') and cfg.get('hotel_start'))
        if not (can_turn and seen.point and safe()):return False
        if w.WindowFromPoint(w.GetCursorPos())!=h:return False
        # Small relative yaw, followed by a fresh reading of the marker.
        if cfg.get('hotel') and cfg.get('hotel_route'):
            # Door targets are in 2560-wide coordinates. Recheck after a partial turn.
            dx=max(-730,min(730,round((seen.point[0]-1280)*1.8)))
        else:
            dx=max(-95,min(95,round((seen.point[0]-1280)*.11)))
        if (move=='turn_left')!=(dx<0):return False
        inp=Input(0,Event(mouse=Mouse(dx,0,0,1,0,0)))
        return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
    hotel_click=(move in ('click','hotel_card') and cfg.get('hotel') and cfg.get('hotel_route')
                 and not cfg.get('prepare_combat') and seen.label.startswith('希尔伯特旅馆 · '))
    if move=="click" or move in WHEEL:
        x,y=client_point(shape,seen.point)
        if not (0<=x<width and 0<=y<height):return False
        pos=w.ClientToScreen(h,(x,y))
        if w.WindowFromPoint(pos)!=h or not safe():
            return False
        win32api.SetCursorPos(pos)
        if move=='click' and cfg.get('coffee_click'):
            time.sleep(COFFEE_SETTLE)
            if down(1) or down(2):return False
        else:
            time.sleep(.020 if hotel_click else .034)
        if w.GetCursorPos()!=pos or w.WindowFromPoint(pos)!=h:
            return False
        if move in WHEEL:
            inp=Input(0,Event(mouse=Mouse(0,0,WHEEL[move]&0xffffffff,0x800,0,0)))
            return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
    if move in ("hold","guard","attack") and w.WindowFromPoint(w.GetCursorPos())!=h:
        return False
    if not safe():
        return False
    send(move,False)
    try:
        until=time.monotonic()+duration(move,cfg,.040 if hotel_click else .058)
        while time.monotonic()<until:
            if not safe():
                return False
            time.sleep(.012)
    finally:
        send(move,True)
    return True

def cursor_message(h,x,y,pos,safe,target_exists,refresh):
    """On a quiet desktop, check for 30 ms and borrow the cursor for 70 ms."""
    idle=lambda: not any(down(k) for k in (1,2,4,5,6,17,18,91,92))
    quiet=.030
    while safe():
        old=w.GetCursorPos()
        time.sleep(quiet)
        # If the user is active, require a longer quiet period before retrying.
        quiet=.080
        if w.GetCursorPos()!=old or not idle():continue
        if not safe():return False
        if refresh and not refresh():return False
        if not safe():return False
        if w.GetCursorPos()!=old or not idle():continue
        goal=w.ClientToScreen(h,(x,y))
        try:
            win32api.SetCursorPos(goal)
            time.sleep(.025)
            if w.GetCursorPos()!=goal or not idle():continue
            if not safe():return False
            w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            try:
                time.sleep(.025)
            finally:
                if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            time.sleep(.020)
            return safe()
        finally:
            if w.GetCursorPos()==goal and idle():win32api.SetCursorPos(old)
    return False


def background_input(h, move, seen, cfg, allowed, shape):
    """Button messages target only the game. Cursor positioning is explicit opt-in."""
    if move=='menu' and not cfg.get('vine_entry'):return False
    if move in ('todo','hotel_card') or move in WHEEL or cfg.get('prepare_combat'):return False
    if cfg.get('hotel') or move=='attack':return False
    if move in ('guard','dodge') and not (background_combat(cfg) and cfg.get(move)):return False
    if not cfg.get('background') or not is_game(h) or not allowed():
        return False
    owner=win32process.GetWindowThreadProcessId(h)
    def target_exists():
        return same_target(h,owner)
    def safe():
        return (allowed() and target_exists() and not w.IsIconic(h)
                and w.GetForegroundWindow()!=h and not down(wc.VK_F8)
                and w.GetClientRect(h)==(0,0,width,height))
    height,width=physical_shape(shape)
    if not safe():
        return False
    if move in VIRTUAL:
        vk=VIRTUAL[move]
        flags=(win32api.MapVirtualKey(vk,0)<<16)|1
        press=(wc.WM_KEYDOWN,vk,flags)
        release=(wc.WM_KEYUP,vk,flags|0xC0000000)
    elif move=='guard':
        pos=((height//2)<<16)|(width//2)
        press=(wc.WM_RBUTTONDOWN,wc.MK_RBUTTON,pos)
        release=(wc.WM_RBUTTONUP,0,pos)
    elif move in ('click','hold'):
        # Grabbing uses the existing aim. Story buttons use client coordinates.
        x,y=seen.point if move=='click' else (1280,720)
        x,y=client_point(shape,(x,y))
        if not (0<=x<width and 0<=y<height):
            return False
        pos=(y<<16)|x
        press=(wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        release=(wc.WM_LBUTTONUP,0,pos)
        if move=='click':
            # Match OK-WW's window message sequence. This does not raise the
            # window or direct physical clicks to the desktop.
            w.PostMessage(h,wc.WM_ACTIVATE,wc.WA_ACTIVE,0)
            if not safe():return False
            if cfg.get('cursor_sync'):
                return cursor_message(h,x,y,pos,safe,target_exists,cfg.get('refresh'))
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            time.sleep(COFFEE_SETTLE if cfg.get('coffee_click') else .035)
    else:
        return False
    if not safe():
        return False
    w.PostMessage(h,*press)
    try:
        until=time.monotonic()+duration(move,cfg,.085)
        while time.monotonic()<until:
            if not safe():
                return False
            time.sleep(.012)
    finally:
        if target_exists():
            w.PostMessage(h,*release)
    return True
