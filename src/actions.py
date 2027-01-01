"""Cooldowns, foreground gestures and window-specific background input."""
import ctypes as c
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Callable
from mouse_guard import gesture as mouse_gesture
from key_catalog import EXTENDED_VKS, hotkey_vk
from viewport import client_point, physical_shape
import logging
import time
import threading
import win32api
import win32con as wc
import win32process
from screen import u, w, is_game

DEFAULTS=dict(background=True, talk=True, skip=False, combat_replay=False, auto_execute=False,
              auto_combat=False, assume_combat=False, combat_background=True, guard=True, dodge=True, dodge_ms=200, hold=1150,
              quest=False, navigate=True, quest_fight=False, onboarding=False,
              auto_grapple=False, auto_interact=False, fast_travel=False,
              vine_speed_2x=False, vine_all_roles=False,
              hotel=False, hotel_start=False, hotel_route=False, hotel_grapple=False, hotel_return=True, hotel_click_ms=100,
              hotel_card_policy='balanced', hotel_free_refresh=False, hotel_auto_shop=False, hotel_retry_defeat=False,
              hotel_level='', hotel_difficulty=0, hotel_team=0,
              hotel_mode='full', hotel_runs=90, hotel_loops=1, hotel_free='manual',
              hotel_claim=False, hotel_budget=60, hotel_double=False, hotel_drops='',
              cursor_sync=True)


def normalize_story_settings(cfg):
    """Merge the old separate 跳过剧情 sub-switch into the renamed talk task.

    The task formerly called 推进对话 now means 跳过剧情 and owns all of its
    paths.  A legacy config with talk off + skip on must stay enabled; the
    hidden skip key must not keep overriding a user who turns the new switch off.
    """
    if cfg.get('skip') and not cfg.get('talk',True):cfg['talk']=True
    cfg['skip']=False
    return cfg
class Gate:
    def __init__(self):
        from resilience import PauseBackoff
        self.last=None
        self.hits=0
        self.until=0
        self.pending=0
        self.clicked=None
        self.retry_at=0
        self.repeats=0
        self.scope=None
        self.confirmed=self.candidate=None
        self.confirm_stamp=None
        self.confirm_pauses=PauseBackoff()

    def cancel_confirmation(self):
        self.pending=0
        self.hits=0
        self.confirmed=self.candidate=self.confirm_stamp=None
        self.confirm_pauses.reset()

    def story_pending(self,stamp,scope):
        if self.scope is not None and scope!=self.scope:
            self.cancel_confirmation()
        self.scope=scope
        if self.confirm_stamp is not None and not 0<=stamp-self.confirm_stamp<=1.35:
            self.cancel_confirmation()
        return self.pending>stamp or self.confirmed is not None

    def choose(self, seen, cfg, now, *, cursor_visible=False):
        key=(seen.action,seen.label)
        if (not cursor_visible and self.confirmed is None
                and (seen.action=='confirm' or seen.label=='剧情 · 等待游戏光标出现')):
            self.candidate=self.confirm_stamp=None
            self.hits=0
            return
        if self.confirmed is not None or self.candidate is not None:
            original=self.confirmed or self.candidate
            if (not cursor_visible or not original.same_dialog(seen)
                    or not 0<now-self.confirm_stamp<=1.35):
                self.cancel_confirmation()
                return
        if seen.action=='confirm':
            from vision import StoryConfirmation
            if (not cursor_visible or not isinstance(seen,StoryConfirmation) or not seen.rows
                    or (self.confirmed is None and self.pending<=now)
                    or not (cfg.get('skip') or cfg.get('talk'))):
                self.cancel_confirmation()
                return
            self.confirm_stamp=now
            self.candidate=self.candidate or seen
            if self.confirmed is not None and now<self.retry_at:
                # No observation during cooldown counts toward the new pair.
                self.hits=0
                return
        elif self.pending and seen.action!='skip' and seen.label!='等待跳过提示':
            self.cancel_confirmation()
        if not seen.action or not cursor_visible:
            self.hits=0
            return
        if self.last==key and (not seen.point or max(abs(a-b) for a,b in zip(self.point,seen.point)) < 45):
            self.hits+=1
        else:
            self.hits=1
        self.last,self.point=key,seen.point
        if now<self.until or self.hits<2 or (key==self.clicked and now<self.retry_at):
            return
        if seen.action=='space':
            return 'Space'
        if seen.action in ('skip','next','confirm'):
            return 'click'

    def wait_confirmation(self,seen,now):
        self.hits=0
        self.pending=0
        if self.candidate is not None and self.candidate.same_dialog(seen):
            self.confirmed=self.candidate
            self.confirm_stamp=now
            self.retry_at=now+self.confirm_pauses.next('confirm',now)
        else:self.cancel_confirmation()

    def record(self, seen, move, now):
        # A verified new page can proceed promptly. Re-clicking the same
        # control is slower to avoid double input during fade animations.
        self.until=now+(.08 if move=='click' else .16)
        key=(seen.action,seen.label)
        self.repeats=min(self.repeats+1,2) if key==self.clicked and now<self.retry_at+.7 else 0
        self.clicked=key
        delay=.48*(1+self.repeats) if seen.action in ('skip','confirm') else .32
        self.retry_at=now+delay
        self.hits=0
        if seen.action=='skip':
            self.cancel_confirmation()
            self.pending=now+4
        elif seen.action=='confirm':
            self.wait_confirmation(seen,now)

class Mouse(c.Structure):
    _fields_=[('x',c.c_long),('y',c.c_long),('data',c.c_ulong),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Key(c.Structure):
    _fields_=[('vk',c.c_ushort),('scan',c.c_ushort),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Event(c.Union):
    _fields_=[('mouse',Mouse),('key',Key)]
class Input(c.Structure):
    _fields_=[('kind',c.c_ulong),('event',Event)]

WHEEL={'scroll_down':-120,'scroll_up':120}
SETTINGS_KEYS=('settings_prev','settings_next')
SCANS={'settings_prev':0x10,'settings_next':0x12,'hotel_card':3,'menu':1,'todo':60,'F':33,'grapple':20,'Space':57,'dodge':42,'walk':17,'near':17,'left':30,'right':32,'back':31}
VIRTUAL={'settings_prev':ord('Q'),'settings_next':ord('E'),'hotel_card':ord('2'),'menu':wc.VK_ESCAPE,'todo':wc.VK_F2,'F':ord('F'),'grapple':ord('T'),'Space':wc.VK_SPACE,'dodge':wc.VK_SHIFT,
         'walk':87,'near':87,'left':65,'right':68,'back':83}
DURATION={'walk':.46,'near':.16,'left':.20,'right':.20,'back':.20}
# Only the verified team driver and the single-fight diagnostic can issue these.
for _key,_scan in zip('123456EQ',(2,3,4,5,6,7,0x12,0x10)):
    SCANS['trial_'+_key]=_scan
    VIRTUAL['trial_'+_key]=ord(_key)
SCANS['trial_holdE']=SCANS['trial_E']
VIRTUAL['trial_holdE']=VIRTUAL['trial_E']
DURATION['trial_holdE']=.52

# Script key names refer to the live game bindings. Resolve a binding only
# once at key-down, as a later profile switch must release the original key.
COMBO_KEYS={'W':'walk','A':'left','S':'back','D':'right','SPACE':'Space',
            'SHIFT':'dodge','F':'F',**{k:'trial_'+k for k in 'EQ1234'}}
COMBO_EDGES={'trial_down','trial_up','trial_mdown','trial_mup','trial_rdown','trial_rup'}


def _combat_busy(*,except_vk=None):
    # Only use this in the foreground. Typing in another application is not
    # a request to move a character. Posted edges never set the physical state.
    keys=(1,2,4,9,16,17,18,27,49,50,51,52,53,54,69,81,91,92,
          *(VIRTUAL[k] for k in ('walk','left','back','right','F','Space','dodge')))
    return any(down(k) for k in keys if k!=except_vk)


@dataclass(eq=False)
class _ComboEdge:
    h:int
    owner:tuple
    up:tuple
    stop:threading.Event
    retry:bool=False
    notified:bool=False
    lifted:bool=False
    attempt:object=None


class ComboHolds:
    """Only the director which pressed an edge may release it.

    Keep the recipient and the key-up message from the instant of the press.
    A watchdog also lifts the edge if frame delivery stops during a hold.
    """
    def __init__(self):
        self._lock=threading.RLock()
        self._pending={}

    def release(self,label=None,expected=None):
        with self._lock:
            complete=True
            for key in tuple(self._pending) if label is None else (label,):
                item=self._pending.get(key)
                if item is None or expected is not None and expected is not item:continue
                try:
                    if not item.lifted:
                        _post_up(item.h,item.owner,item.up)
                        item.lifted=True
                        if isinstance(item.attempt, InputAttempt):
                            item.attempt.released_at=time.monotonic()
                    if item.notified:
                        _end_mouse_notification(item.h,item.owner)
                except Exception:
                    if not item.retry:
                        log.exception('出招表松键失败')
                    item.retry=True
                    complete=False
                    continue
                self._pending.pop(key)
                item.stop.set()
            return complete

    def retry_release(self):
        """Repair failed key-ups without truncating another live timed hold."""
        with self._lock:
            complete=True
            for key,item in tuple(self._pending.items()):
                if item.retry and not self.release(key,item):complete=False
            return complete

    def press(self,label,h,owner,press,up,valid,span,attempt,*,notify=False):
        stop=threading.Event()
        item=_ComboEdge(h,owner,up,stop,attempt=attempt)
        def watch():
            try:
                while True:
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or stop.wait(min(.04,remaining)) or item.retry or not valid():break
            except Exception:
                log.exception('出招表持键检查失败')
            finally:
                # The director may already have been stopped or replaced.
                # A late watchdog can only lift its own generation of the key.
                for _ in range(3):
                    if self.release(label,item) or stop.wait(.04):break
        with self._lock:
            if not self.retry_release():return _refuse(attempt,'release_pending')
            if label in self._pending:return _refuse(attempt,'already_held')
            if any((p.h,p.owner)!=(h,owner) or p.up[:2]==up[:2] for p in self._pending.values()):
                return _refuse(attempt,'hold_conflict')
            if not valid() or not _on_time(attempt):return False
            if notify:
                if not _post_automatic_mouse(h,owner,press,attempt,valid):return False
                item.notified=True
            else:
                w.PostMessage(h,*press)
            self._pending[label]=item
            try:
                _mark_pressed(attempt)
                deadline=time.monotonic()+span
                if not valid():
                    self.release(label,item)
                    return False
                threading.Thread(target=watch,daemon=True,name='combo-release').start()
            except Exception:
                self.release(label,item)
                raise
            return True


def _combo_edge(h,move,seen,cfg,allowed,shape,*,background):
    holds=cfg.get('combo_holds')
    attempt=cfg.get('attempt')
    if not isinstance(holds,ComboHolds):return _refuse(attempt,'invalid_action')
    edge,sep,key=move.partition(':')
    mouse=edge in ('trial_mdown','trial_mup','trial_rdown','trial_rup')
    if seen.action!=move or mouse and sep or not mouse and key not in COMBO_KEYS:
        holds.release()
        return _refuse(attempt,'invalid_action')
    label=('R' if edge.startswith('trial_r') else 'L') if mouse else key
    if edge.endswith('up'):
        # Losing authorization must not strand an earlier press. The stored
        # owner and message, never a new binding or target, define this edge.
        return holds.release(label) or _refuse(attempt,'release_pending')
    try:
        ok=_combo_press(h,label,mouse,cfg,allowed,shape,background,holds)
    except Exception:
        holds.release()
        raise
    if not ok:holds.release()
    return ok


def _edge_authorized(plan, cfg, label, span):
    if not isinstance(plan,dict):return False
    if plan.get('roster') is True:return True
    # Automatic rotation is not a script. Only two bounded, role-specific
    # holds can be requested. Never authorize movement, Q or a right click.
    if (plan.get('free_rotation') is not True or not isinstance(plan.get('plans'),dict)
            or not plan['plans'] or not all(isinstance(p,dict) and p.get('adaptive') is True
                                          for p in plan['plans'].values())
            or type(span) not in (float,int)):
        return False
    actor=cfg.get('automatic_hold_actor')
    # Only the three-stage loading gesture can outlast a short charge.
    # It also needs continuous on-field verification in safe() below.
    if label=='L' and actor=='1509' and cfg.get('automatic_loading') is True:
        return .10<=span<=4.80
    if not .10<=span<=.70:return False
    return ((label=='E' and actor in ('1001','1002','1006','1013','1016')) or
            (label=='L' and actor in ('1011','1013','1014','1501','1504','1505','1509')))


def _combo_press(h,label,mouse,cfg,allowed,shape,background,holds):
    plan=cfg.get('team_rotation')
    attempt=cfg.get('attempt')
    span=cfg.get('combo_seconds',10.)
    if (not rotation_allowed('trial_down',cfg) or not _edge_authorized(plan,cfg,label,span)
            or background and not background_combat(cfg)):
        return _refuse(attempt,'disabled')
    if type(span) not in (float,int) or not 0<=span<=10:return _refuse(attempt,'invalid_duration')
    height,width=physical_shape(shape)
    if not allowed():return _refuse(attempt,'not_allowed')
    if not is_game(h):return _refuse(attempt,'invalid_target')
    owner=win32process.GetWindowThreadProcessId(h)
    def safe():
        if not _combat_ready(h,owner,background,attempt,'trial_down',cfg,allowed,width,height,rotation=True):
            return False
        if cfg.get('team_rotation') is not plan or not _edge_authorized(plan,cfg,label,span):
            return _refuse(attempt,'disabled')
        if plan.get('free_rotation') is True and span>.70:
            stamp=getattr(attempt,'holder_at',None)
            if stamp is None or not 0<=time.monotonic()-stamp<=.45:
                return _refuse(attempt,'not_allowed')
        if not background and (_combat_busy() or down(vk)
                or w.GetCursorInfo()[0]==1 and w.WindowFromPoint(w.GetCursorPos())==h):
            return _refuse(attempt,'manual_input')
        return True
    if mouse:
        pos=((height//2)<<16)|(width//2)
        if label=='L':
            vk=wc.VK_LBUTTON
            press=(wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            release=(wc.WM_LBUTTONUP,0,pos)
        else:
            vk=wc.VK_RBUTTON
            press=(wc.WM_RBUTTONDOWN,wc.MK_RBUTTON,pos)
            release=(wc.WM_RBUTTONUP,0,pos)
    else:
        binding=COMBO_KEYS[label]
        scan,vk=SCANS[binding],VIRTUAL[binding]
        flags=(scan<<16)|1|(int(extended_key(vk))<<24)
        press=(wc.WM_KEYDOWN,vk,flags)
        release=(wc.WM_KEYUP,vk,flags|0xC0000000)
    if not safe() or not _check_before_press(attempt,h,safe):return False
    if not mouse and (scan,vk)!=(SCANS[binding],VIRTUAL[binding]):
        return _refuse(attempt,'binding_changed')
    if down(vk) and not (background and getattr(attempt,'other_focus',None)):
        return _refuse(attempt,'manual_input')
    return holds.press(label,h,owner,press,release,safe,max(.01,span),attempt,
                       notify=bool(background and mouse and _automatic_mouse(cfg)))


def rotation_allowed(move,cfg):
    return (not str(move).startswith('trial_') or
            (cfg.get('verified_battle') and cfg.get('auto_combat')
             and (cfg.get('team_rotation') or cfg.get('weekly_trial'))
             and not cfg.get('hotel')
             and not any(cfg.get(k) for k in ('daily_nav','prepare_combat','managed_task'))))


def _combat_pulse(move,cfg):
    return (move.startswith('trial_') or move in ('attack','guard','dodge')
            or move in ('F','left','right') and cfg.get('verified_battle'))


def _rotation_pulse(move,cfg):
    # Snapshot the authorization required by the original proposal. A
    # revoked rotation cannot become an ordinary quest tap during recheck.
    return bool(move.startswith('trial_') or (move in ('attack','F') and cfg.get('verified_battle')
                and (cfg.get('team_rotation') or cfg.get('weekly_trial'))))


COFFEE_SETTLE=.100
# Leave room for the 96 ms button press and scheduler jitter inside the 200 ms guard.
GUARDED_COFFEE_SETTLE=.065
COFFEE_PRESS=.096
STAY_PRESS=.096
CURSOR_STILL=.100
CURSOR_WAIT=10.
BACKGROUND_REFRESH_LIMIT=3
BACKGROUND_REFRESH_INTERVAL=.35
log=logging.getLogger('coffee_bot')

def stay_delay(cfg):
    if not cfg.get('stay_click'):return 0.
    return max(50,min(400,cfg.get('hotel_click_ms',100)))/1000


def duration(move,cfg,default):
    if move=='attack' and cfg.get('rotation_tap') and cfg.get('verified_battle'):return .035
    # A normal approach pulse stops short of the transition plane.
    if move=='walk' and cfg.get('hotel') and cfg.get('hotel_route') and cfg.get('hotel_cross'):
        return 1.50 if cfg.get('hotel_run') else 1.08
    if move=='click' and cfg.get('stay_click'):return STAY_PRESS
    if move=='hotel_card':return .12
    if move=='click' and cfg.get('coffee_click'):return COFFEE_PRESS
    return cfg['hold']/1000 if move=='hold' else DURATION.get(move,default)


def hotel_battle_strafe(delay,label,point):
    """Scale a small posted correction before the last sprint (2560 canvas)."""
    if (label in ('希尔伯特旅馆 · 侧移对准普通战斗门','希尔伯特旅馆 · 侧移对准困难战斗门')
            and 270<=point[1]<390):
        # At y=175 on the recognition canvas a 55 ms tap moved the
        # crest by 140 px across the entire lane. Give the next frame
        # a chance to remeasure a smaller lateral correction.
        error=abs(point[0]-1280)
        if 0<error<=220:return min(delay,max(.023,error/4700))
    return delay


def hotel_door_walk_delay(delay,hotel,move,label,point,cfg):
    """Tune one walk pulse towards a labelled hotel door.

    Once the battle crest is found and aligned, a run pulse covers the lane
    (and the threshold) instead of tapping W and re-identifying every step.
    """
    if not (hotel and move=='walk' and point and not cfg.get('hotel_cross')
            and label.startswith('希尔伯特旅馆 · 走向') and label.endswith('门')):
        return delay
    if point[1]>=410:delay=.92
    elif point[1]>=300:delay=.68
    elif point[1]<180 and 880<=point[0]<=1220:delay=1.20
    elif point[1]<180 and 800<=point[0]<890:delay=.76
    elif point[1]<210 and 320<=point[0]<800:
        # A head-on battle door is already close and aligned.
        # Walk through in one useful pulse instead of tapping W
        # for .46 s and re-reading the crest between every tap.
        delay=1.08
    if cfg.get('hotel_run'):
        # Aligned to a recognized battle door: one sprint pulse
        # covers the remaining lane (or carries through the
        # threshold) so the next frame is not another stop-and-
        # identify step.
        delay=max(delay,1.60 if point[1]<210 else 1.30)
    return delay


def extended_key(vk):
    return vk in EXTENDED_VKS

def card_key(point):
    # Only the verified columns can override the default middle shortcut.
    vk=VIRTUAL['hotel_card']
    if vk==ord('2') and point:
        from silver_match import CENTRES
        for left,_,right in CENTRES.values():
            if point==(2*left,444):return ord('1')
            if point==(2*right,444):return ord('3')
    return vk


def send(key,up,*,vk=None,binding=None):
    if key in SCANS:
        if binding is not None:scan,vk=binding
        else:scan=SCANS[key] if vk is None else win32api.MapVirtualKey(vk,0)
        flags=8 | (2 if up else 0) | int(extended_key(VIRTUAL[key] if vk is None else vk))
        inp=Input(1,Event(key=Key(0,scan,flags,0,0)))
    elif key=='lock_on':
        inp=Input(0,Event(mouse=Mouse(0,0,0,wc.MOUSEEVENTF_MIDDLEUP if up else wc.MOUSEEVENTF_MIDDLEDOWN,0,0)))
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
                and cfg.get('combat_background'))

def same_target(h,owner):
    try:
        return bool(w.IsWindow(h)) and win32process.GetWindowThreadProcessId(h)==owner
    except Exception:
        return None


def _post_up(h,owner,up):
    # A failed lookup is not evidence that the original process disappeared.
    # A closed or reused HWND, in contrast, must never get the old edge.
    live=same_target(h,owner)
    if live is None:raise RuntimeError('松键时无法核对原游戏窗口')
    if live:w.PostMessage(h,*up)


def _finish_pulse(lift):
    # Retry a transient rejection immediately. Never enqueue a delayed
    # desktop up which might belong to a later physical press by the player.
    try:lift()
    except Exception:
        log.warning('按键释放被拒绝，立即重试',exc_info=True)
        lift()

def _attack_app_state(h,owner,active):
    # The client filters background mouse input by app state. Do not change
    # system focus or send WM_ACTIVATE. Real foreground activation takes over.
    fg=w.GetForegroundWindow()
    if fg==h or not same_target(h,owner):return False
    # An Alt+Tab popup can disappear between reading the foreground handle
    # and looking up its thread. Wait for a new frame, never guess the target.
    try:tid=win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    except (OSError,win32api.error):return False
    if w.GetForegroundWindow()!=fg or not same_target(h,owner):return False
    w.PostMessage(h,wc.WM_ACTIVATEAPP,int(active),tid)
    return True


def _automatic_mouse(cfg):
    plan=cfg.get('team_rotation')
    return (isinstance(plan,dict) and plan.get('free_rotation') is True
            and cfg.get('assume_combat') and not cfg.get('holding_attack')
            and background_combat(cfg) and rotation_allowed('trial_down',cfg))


def _end_mouse_notification(h,owner):
    # A real foreground transition takes ownership. Never deactivate a
    # newly focused game or a different client reusing the same window.
    if (not _attack_app_state(h,owner,False) and w.GetForegroundWindow()!=h
            and same_target(h,owner) is not False):
        raise RuntimeError('后台鼠标操作结束时无法核对原游戏窗口')


def _post_automatic_mouse(h,owner,press,attempt,valid):
    # Same client-side notification as sustained attacks. This is a
    # bounded gesture, not a focus change. Do not sleep through a parry.
    if not _attack_app_state(h,owner,True):
        return _refuse(attempt,'target_changed')
    posted=False
    try:
        if not valid() or not _on_time(attempt):return False
        w.PostMessage(h,*press)
        posted=True
        if isinstance(attempt,InputAttempt):attempt.mouse_notified=True
        return True
    finally:
        if not posted:_finish_pulse(lambda:_end_mouse_notification(h,owner))


@contextmanager
def background_dropdown(h,valid):
    """Keep one UMG menu open across two separately guarded gestures."""
    if not valid() or not is_game(h) or w.GetForegroundWindow()==h:
        raise RuntimeError('战斗设置 · 后台窗口状态变化，已取消展开')
    owner=win32process.GetWindowThreadProcessId(h)
    if not valid() or not _attack_app_state(h,owner,True):
        raise RuntimeError('战斗设置 · 无法确认后台窗口')
    try:
        yield owner
    finally:
        _attack_app_state(h,owner,False)

class BasicAttack:
    """One held attack, released on HUD loss, intervention or focus change."""
    def __init__(self):
        self.held=None
        self.mouse_guard=False
        self.posted=None
        self.posted_covered=False
        self._posted_down=False
        self._left_seen=False
        self._middle=None
        self._notified=None
        self._release_failed=False
        self._generation=0
        self._checking=False
        self.hits=0
        self._candidate=None
        self._candidate_at=0.
        self.lock=threading.RLock()
        self.last=self.last_combat=0.
        self.locked=None
        self.last_route=None
        self._last_size=None
        self.resume_target=None
        self.refreshes=0
        self.refresh_at=0.
        self._refresh_target=None
        self.defend_until=0.

    def end_battle(self):
        # A short HUD loss or focus change releases input but must never
        # toggle the target off when we resume the same fight.
        with self.lock:
            self.release()
            self.locked=None
            self.last_route=None
            self._last_size=None
            self._refresh_target=None

    def lock_on(self,h,owner,pos=None):
        if self.locked==(h,owner):return True
        if pos is None:
            send('lock_on',False)
        else:
            if not same_target(h,owner):return False
            w.PostMessage(h,wc.WM_MBUTTONDOWN,wc.MK_MBUTTON,pos)
        self._middle=(h,owner,pos)
        self.locked=(h,owner)
        try:
            current,_=self._unlocked(time.sleep,.045)
        finally:
            self._lift_middle()
        return current

    def _lift_middle(self):
        if self._middle:
            h,owner,pos=self._middle
            if pos is None:send('lock_on',True)
            else:_post_up(h,owner,(wc.WM_MBUTTONUP,0,pos))
            self._middle=None

    def _lift_attack(self):
        # A paused background app notification and a pressed mouse button
        # are separate obligations. Clear each only after its own successful up.
        if self._posted_down:
            h,owner,pos=self.posted
            _post_up(h,owner,(wc.WM_LBUTTONUP,0,pos))
            self._posted_down=False
        if self.held:
            if not self._left_seen or down(wc.VK_LBUTTON):send('attack',True)
            self.held=None
        self._left_seen=False

    def _clear_candidate(self):
        self.resume_target=None
        self._candidate=None
        self.hits=0

    def release(self):
        with self.lock:
            self._generation+=1
            self.defend_until=0.
            self._clear_candidate()
            self.refreshes=0
            self.refresh_at=0.
            try:
                self._lift_middle()
                self._lift_attack()
                self.posted=None
                self.posted_covered=False
                if self._notified:
                    h,owner=self._notified
                    if (not _attack_app_state(h,owner,False) and w.GetForegroundWindow()!=h
                            and same_target(h,owner) is not False):
                        self._release_failed=True
                        return False
                    self._notified=None
            except Exception:
                if not self._release_failed:log.exception('普攻松键失败，等待重试')
                self._release_failed=True
                return False
            self._release_failed=False
            return True

    def _manual(self,*,covered=False):
        # A posted hold does not own any physical button. For SendInput only
        # our own left-down is exempt. A visible game cursor can mean a menu.
        return (_combat_busy(except_vk=wc.VK_LBUTTON if self.held else None)
                or not covered and w.GetCursorInfo()[0]==1)

    def _posted_valid(self,h,bg,shape,cfg):
        target,owner,_=self.posted
        return (target==h and bg!=self.posted_covered and background_combat(cfg)
                and same_target(h,owner) and physical_shape(shape)==self._last_size
                and not w.IsIconic(h) and (w.GetForegroundWindow()!=h)==bg
                and w.GetClientRect(h)==(0,0,self._last_size[1],self._last_size[0])
                and (bg or w.WindowFromPoint(w.GetCursorPos())!=h and not self._manual(covered=True)))

    def watch(self):
        # The UI timer keeps polling even if capture or a preflight stalls.
        with self.lock:
            if self._release_failed:
                self.release()
                return
            if not (self.held or self.posted or self._middle or self._notified):return
            try:
                if down(hotkey_vk()):
                    self.release()
                    return
                if self.held:
                    h,owner,width,height=self.held
                    if w.GetForegroundWindow()!=h:
                        self.release()
                        return
                    if not down(wc.VK_LBUTTON):
                        # A physical click already released our SendInput hold.
                        self.held=None
                        self.release()
                        return
                    self._left_seen=True
                    if (not same_target(h,owner) or w.IsIconic(h) or self._manual()
                            or w.GetClientRect(h)!=(0,0,width,height)
                            or w.WindowFromPoint(w.GetCursorPos())!=h):
                        self.release()
                        return
                elif self.posted:
                    h,owner,_=self.posted
                    if (not same_target(h,owner) or w.IsIconic(h)
                            or (w.GetForegroundWindow()==h)!=self.posted_covered
                            or w.GetClientRect(h)!=(0,0,self._last_size[1],self._last_size[0])
                            or self.posted_covered and (w.WindowFromPoint(w.GetCursorPos())==h
                                                        or self._manual(covered=True))):
                        self.release()
                        return
                if time.monotonic()-self.last>.32:
                    target=self.posted if self._posted_down and not self.posted_covered else None
                    if self.release():self.resume_target=target
            except Exception:
                self.release()
                log.exception('普攻持键检查失败')

    @contextmanager
    def _frame(self):
        with self.lock:
            try:
                yield
            except Exception:
                self.release()
                raise

    def sustain(self,h,bg,allowed,shape,cfg):
        """Bridge skill animations only for an existing hold on a live frame."""
        with self._frame():
            self.mouse_guard=bool(cfg and cfg.get('mouse_guard'))
            now=time.monotonic()
            if (self._release_failed or not allowed() or down(hotkey_vk()) or down(wc.VK_ESCAPE)
                    or cfg and (cfg.get('auto_combat') is False or cfg.get('wait_repeat'))):
                self.release()
                return False
            if self.defend_until or self._checking or now-self.last_combat>5:return False
            if self.posted:
                if not self._posted_valid(h,bg,shape,cfg) or not self._posted_down:
                    self.release()
                    return False
                ok=self._background(h,allowed,shape,covered=not bg)
            else:
                if not self.held:return False
                ok=self._update(h,bg,allowed,shape)
            if ok:self.last=now
            return ok

    def update(self,h,bg,allowed,shape,cfg=None,*,retry=False,reaction=False):
        with self._frame():
            self.mouse_guard=bool(cfg and cfg.get('mouse_guard'))
            now=time.monotonic()
            waiting=bool(cfg and cfg.get('wait_repeat'))
            if self._release_failed:
                self.release()
                return False
            if reaction or waiting:
                # Always lift before asking for a fresh HUD or dispatching a
                # defense. A latched warning cannot start or refresh a hold.
                self._generation+=1
                self._clear_candidate()
                self._lift_attack()
                if self.posted and (not allowed() or down(hotkey_vk())
                                    or not self._posted_valid(h,bg,shape,cfg)):
                    self.release()
                    return False
                if reaction:self.defend_until=now+.12
                elif not self.defend_until:self.defend_until=now
                return False
            if self._checking:return False
            if (not allowed() or down(hotkey_vk()) or cfg and cfg.get('auto_combat') is False
                    or self.defend_until and self.posted and not self._posted_valid(h,bg,shape,cfg)):
                self.release()
                return False
            if self.defend_until and now<self.defend_until:return False
            if not self.posted:self.defend_until=0.
            if retry and bg and self._posted_down and not self.posted_covered:
                # Preserve only the validated target. Ordinary checks still
                # require the same HWND, owner, route and exact client size.
                target=self.posted
                if not self.release():return False
                self.resume_target=target
            covered=(not bg and background_combat(cfg) and w.GetForegroundWindow()==h
                     and w.WindowFromPoint(w.GetCursorPos())!=h)
            route=(bg,covered)
            resume,self.resume_target=self.resume_target,None
            handoff=self.last_route is not None and route!=self.last_route
            if handoff:
                if not self.release():return False
                self.last_route=None
            if ((handoff or resume and bg and resume[:2]==self.locked)
                    and background_combat(cfg) and 0<=now-self.last_combat<.75
                    and self.locked and self.locked[0]==h and same_target(*self.locked)
                    and self._last_size==physical_shape(shape)):
                self.hits=1
            self.last=self.last_combat=now
            check=cfg.get('attack_recheck') if cfg else None
            on_time=cfg.get('attack_on_time') if cfg else None
            def permitted():
                return (allowed() and (not cfg or cfg.get('auto_combat',True) and not cfg.get('wait_repeat'))
                        and (not (bg or covered) or background_combat(cfg)))
            if bg or covered:
                if self.held or not background_combat(cfg):
                    self.release()
                    return False
                ok=self._background(h,permitted,shape,covered=covered,fresh=True,check=check,on_time=on_time)
                if ok and retry and cfg and cfg.get('recover_hold'):
                    self.refreshes=BACKGROUND_REFRESH_LIMIT
            elif self.posted:
                self.release()
                return False
            else:
                ok=self._update(h,bg,permitted,shape,check=check,on_time=on_time)
            if ok:
                self.last_route=route
                self._last_size=physical_shape(shape)
            return ok

    def _confirmed(self,identity):
        # Do not splice a frame from an old process, window size or input
        # route onto the first combat frame of a different one.
        if self._candidate is not None and (identity!=self._candidate
                or not 0<=self.last-self._candidate_at<.75):
            self.hits=0
        self._candidate=identity
        self._candidate_at=self.last
        self.hits+=1
        return self.hits>=2

    def _unlocked(self,operation,*args):
        # Activation, lock-on and capture may take longer than the watchdog.
        # A stop can always release its own input and invalidate this frame.
        generation=self._generation
        self._checking=True
        self.lock.release()
        try:
            result=operation(*args)
        finally:
            self.lock.acquire()
            self._checking=False
        return generation==self._generation,result

    def _press(self,h,owner,size,ready,check,on_time,*,pos=None,covered=False):
        foreground=pos is None or covered
        with ExitStack() as protection:
            locking=self.locked!=(h,owner)
            if locking:
                protection.enter_context(mouse_gesture(h,self.mouse_guard,foreground=foreground))
                if not ready() or on_time and not on_time():return False
                if not self.lock_on(h,owner,pos):return False
            if check is not None:
                protection.close()
                if not ready():return False
                current,blocked=self._unlocked(check)
                if not current or blocked:return False
            if not locking or check is not None:
                protection.enter_context(mouse_gesture(h,self.mouse_guard,foreground=foreground))
            if not ready() or on_time and not on_time():return False
            if pos is None:
                send('attack',False)
                self.held=(h,owner,size[1],size[0])
                self._left_seen=down(wc.VK_LBUTTON)
            else:
                w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
                self.posted=(h,owner,pos)
                self.posted_covered=covered
                self._posted_down=True
            return ready()

    def _background(self,h,allowed,shape,covered=False,fresh=False,check=None,on_time=None):
        # Never move the pointer, take focus or inject desktop input.
        height,width=size=physical_shape(shape)
        if not allowed() or not is_game(h):
            self.release()
            return False
        owner=win32process.GetWindowThreadProcessId(h)
        pos=((height//2)<<16)|(width//2)
        def ready():
            return (allowed() and not down(hotkey_vk()) and same_target(h,owner)
                    and not w.IsIconic(h) and (w.GetForegroundWindow()==h)==covered
                    and w.GetClientRect(h)==(0,0,width,height)
                    and (not covered or w.WindowFromPoint(w.GetCursorPos())!=h
                         and not self._manual(covered=True)))
        if (not ready() or self.posted and (self.posted_covered!=covered
                or self.posted!=(h,owner,pos) or self._last_size!=size)):
            self.release()
            return False
        if self.posted:
            if not fresh:return self._posted_down
            resuming=not self._posted_down
            if not resuming and (covered or self.refreshes>=BACKGROUND_REFRESH_LIMIT
                    or time.monotonic()-self.refresh_at<BACKGROUND_REFRESH_INTERVAL):
                return True
            if not self._press(h,owner,size,ready,check,on_time,pos=pos,covered=covered):
                self.release()
                return False
            self.defend_until=0.
            self.refresh_at=time.monotonic()
            # A defense should not restart a burst of rapid left-downs.
            self.refreshes=BACKGROUND_REFRESH_LIMIT if resuming else self.refreshes+1
            return True
        if not self._confirmed((h,owner,size,covered)):return False
        if not covered:
            if not ready() or not _attack_app_state(h,owner,True):
                self.release()
                return False
            self._notified=(h,owner)
            current,_=self._unlocked(time.sleep,.065)
            if not current:
                self.release()
                return False
        if not self._press(h,owner,size,ready,check,on_time,pos=pos,covered=covered):
            self.release()
            return False
        self.refreshes=BACKGROUND_REFRESH_LIMIT if self._refresh_target==(h,owner) else 0
        if not covered:self._refresh_target=(h,owner)
        self.refresh_at=time.monotonic()
        return True

    def _update(self,h,bg,allowed,shape,check=None,on_time=None):
        if bg or not allowed() or not is_game(h):
            self.release()
            return False
        height,width=size=physical_shape(shape)
        owner=win32process.GetWindowThreadProcessId(h)
        identity=(h,owner,width,height)
        def ready():
            return (allowed() and not down(hotkey_vk()) and same_target(h,owner)
                    and w.GetForegroundWindow()==h and not w.IsIconic(h)
                    and w.GetClientRect(h)==(0,0,width,height)
                    and w.WindowFromPoint(w.GetCursorPos())==h and not self._manual())
        if not ready() or self.held and identity!=self.held:
            self.release()
            return False
        if self.held:
            if down(wc.VK_LBUTTON):self._left_seen=True
            elif self._left_seen:
                self.held=None
                self.release()
                return False
            return True
        if not self._confirmed(identity):return False
        if not self._press(h,owner,size,ready,check,on_time):
            self.release()
            return False
        return True

@dataclass
class InputAttempt:
    """Focus can change before a press, or while its release is still owed."""
    switched:bool=False
    pressed:bool=False
    cursor_busy:str=''
    cursor_moved:bool=False
    cursor_restored:bool=False
    cursor_wait_timeout:bool=False
    # A conservative timing sample, recorded only for a complete, single-axis
    # key pulse. Loading time and the subsequent WGC wait are not movement.
    move_ms:float=0.
    before_press:Callable[[],bool]|None=None
    pressed_at:float|None=None
    refused_by:str=''
    on_time:Callable[[],bool]|None=None
    during_press:Callable[[],None]|None=None
    mouse_notified:bool=False
    holder_at:float|None=None
    released_at:float|None=None
    other_focus:tuple|None=None

    def sample_once(self):
        # The callback submits a read-only frame request. It must never wait
        # for a frame or send input. A missed sample cannot cancel key-up.
        sample, self.during_press = self.during_press, None
        if sample is not None:
            try:sample()
            except Exception:
                log.debug('Combat pulse sample unavailable',exc_info=True)


def _refuse(attempt,reason):
    """Keep the first failed check, including an interruption after down."""
    if isinstance(attempt,InputAttempt) and not attempt.refused_by:
        attempt.refused_by=reason
    return False


def _on_time(attempt):
    """Final clock-only check after mouse protection is re-established."""
    return (not isinstance(attempt,InputAttempt) or attempt.on_time is None
            or attempt.on_time() or _refuse(attempt,'stale_frame'))


def _mark_pressed(attempt):
    """A later cancellation must preserve the first down, including its time."""
    if attempt is None:return
    attempt.pressed=True
    if isinstance(attempt,InputAttempt) and attempt.pressed_at is None:
        attempt.pressed_at=time.monotonic()


def _check_before_press(attempt,h,ready,protection=None,active=None,*,foreground=False):
    """Recheck the hovered control without holding the physical mouse hook."""
    if not isinstance(attempt,InputAttempt) or attempt.before_press is None:return True
    guarded=active is not None and active()
    if protection is not None:protection.close()
    if not attempt.before_press() or not ready():return _refuse(attempt,'before_press')
    if guarded:
        resumed=protection.enter_context(mouse_gesture(h,True,foreground=foreground))
        if not resumed() or not ready():return _refuse(attempt,'mouse_guard')
    return True


def _complete_move(attempt,started):
    if attempt is None or started is None:return
    elapsed=(time.perf_counter_ns()-started)/1e6
    if 10<=elapsed<=1500:attempt.move_ms=elapsed


def mode_matches(h,background,attempt):
    if (w.GetForegroundWindow()!=h)==background:
        # Alt+Tab can block foreground input before Windows changes focus.
        if background or attempt is None or not any(down(k) for k in (9,18,91,92)):
            return True
    if attempt is not None:attempt.switched=True
    return _refuse(attempt,'focus_changed')


def other_app_focus(h):
    """Identity proof for a physical key held in a different foreground app."""
    try:
        fg=w.GetForegroundWindow()
        if not fg or fg==h or w.IsIconic(h) or not is_game(h):return
        target=win32process.GetWindowThreadProcessId(h)
        other=win32process.GetWindowThreadProcessId(fg)
        if target[1] and other[1] and target[1]!=other[1] and fg==w.GetForegroundWindow():
            return h,target,fg,other
    except (w.error,OSError):
        return


def _combat_ready(h,owner,background,attempt,move,cfg,allowed,width,height,*,rotation):
    """Check the same conditions before, during and after a combat pulse."""
    if not allowed():return _refuse(attempt,'not_allowed')
    if not mode_matches(h,background,attempt):return False
    if owner is not None and not same_target(h,owner):return _refuse(attempt,'target_changed')
    if w.IsIconic(h):return _refuse(attempt,'minimized')
    if down(hotkey_vk()):return _refuse(attempt,'hotkey')
    if isinstance(attempt,InputAttempt) and attempt.other_focus and not attempt.pressed:
        if not background or not background_combat(cfg) or other_app_focus(h)!=attempt.other_focus:
            return _refuse(attempt,'manual_input')
    if not background and any(down(k) for k in (17,18,27,91,92)):
        return _refuse(attempt,'manual_input')
    if w.GetClientRect(h)!=(0,0,width,height):return _refuse(attempt,'size_changed')
    if rotation and not rotation_allowed('trial_down',cfg):return _refuse(attempt,'disabled')
    if move in ('guard','dodge') and not cfg.get(move,True):return _refuse(attempt,'disabled')
    if background:
        if (not cfg.get('background') or rotation and not background_combat(cfg)
                or move in ('guard','dodge') and not cfg.get('combat_background')):
            return _refuse(attempt,'disabled')
    return True


def wheel_delta(move,cfg):
    # At 1440p one notch moves the goal list just 12–13 reference pixels.
    # Keep overlapping rows. Only the horizontal gear strip needs ten notches.
    notches=4 if cfg.get('goal_list') else 10 if cfg.get('training_strip') else 1
    return WHEEL[move]*notches

def post_wheel(h,move,x,y,safe,cfg):
    sx,sy=w.ClientToScreen(h,(x,y))
    if not safe():return False
    w.PostMessage(h,wc.WM_MOUSEMOVE,0,(y<<16)|x)
    if not safe():return False
    w.PostMessage(h,wc.WM_MOUSEWHEEL,(wheel_delta(move,cfg)&0xffff)<<16,((sy&0xffff)<<16)|(sx&0xffff))
    return True

def post_turn(h,move,seen,shape,cfg,safe,*,owner=None):
    if not seen.point:return False
    height,width=physical_shape(shape)
    x,_=client_point(shape,seen.point)
    cx,cy=width//2,height//2
    if not 0<=x<width or x==cx or (move=='turn_left')!=(x<cx):return False
    percent,gain=(42,2) if cfg.get('weekly_nav') else (11,.56)
    if cfg.get('quest') and cfg.get('navigate') and seen.action==move:percent,gain=4,.11
    if cfg.get('hotel'):percent,gain=(29,1.8) if cfg.get('hotel_route') else (4,.11)
    if cfg.get('hotel') and cfg.get('hotel_route') and cfg.get('hotel_search'):
        percent=41
    limit=width*percent//100
    dx=max(-limit,min(limit,round((x-cx)*gain)))
    if not dx or not safe():return False
    # Keep the two samples in different game ticks. A pair of back-to-back
    # moves can collapse into the same endpoint on every scan. As for held
    # attacks, only notify the background client, never activate its window.
    scoped=owner is not None and (cfg.get('hotel') or cfg.get('daily_nav'))
    # On a confirmed missed search, separate the samples far enough for
    # a 10 FPS client. Keep the same displacement and recheck cancellation
    # every 35 ms, including while waiting for the second point to register.
    retry=(scoped and cfg.get('hotel') and cfg.get('hotel_route') and
           cfg.get('hotel_search') and cfg.get('hotel_search_retry'))
    if scoped and not _attack_app_state(h,owner,True):return False
    try:
        if scoped and not safe():return False
        for offset in (0,dx):
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,(cy<<16)|(cx+offset))
            if scoped:
                for _ in range(3 if retry else 1):
                    time.sleep(.035)
                    if not safe():return False
            elif not offset and not safe():return False
        return True
    finally:
        if scoped:_attack_app_state(h,owner,False)

def post_reframe(h,owner,press,release,pos,safe,attempt,*,mouse_guard=False):
    # Ask for a recenter while facing the direction of motion. This is
    # only an input attempt; later optical feedback must establish yaw.
    if not safe() or not _attack_app_state(h,owner,True):return False
    try:
        if not safe():return False
        started=time.perf_counter_ns()
        w.PostMessage(h,*press)
        try:
            _mark_pressed(attempt)
            for _ in range(8):
                time.sleep(.02)
                if not safe():return False
            with mouse_gesture(h,mouse_guard):
                if mouse_guard and not safe():return False
                w.PostMessage(h,wc.WM_MBUTTONDOWN,wc.MK_MBUTTON,pos)
                try:
                    for _ in range(5):
                        time.sleep(.02)
                        if not safe():return False
                finally:
                    if same_target(h,owner):w.PostMessage(h,wc.WM_MBUTTONUP,0,pos)
        finally:
            if same_target(h,owner):w.PostMessage(h,*release)
            else:started=None
        if started is None or not safe():return False
        _complete_move(attempt,started)
        return True
    finally:
        _attack_app_state(h,owner,False)

def confined_camera(h,width,height):
    # Unreal's foreground camera pins the pointer to the centre and confines
    # it just inside the client. A topmost overlay can win the hit test there.
    if w.GetForegroundWindow()!=h or w.IsIconic(h):return False
    x,y=w.ClientToScreen(h,(0,0))
    rect=(c.c_long*4)()
    if not u.GetClipCursor(c.byref(rect)):return False
    return all(0<d<=3 for d in (rect[0]-x,rect[1]-y,x+width-rect[2],y+height-rect[3]))

def hotel_pause(move,seen,cfg):
    if move!='menu' or not all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route')):return False
    if seen.action!=move:return False
    from hotel_protocol import is_pause_label,PAUSE_SPRINT
    if is_pause_label(seen.label):return True
    if cfg.get('hotel_auto_shop') and seen.label.startswith('希尔伯特旅馆 · 补给商店'):return True
    from hotel_sprint import MODES
    return (seen.label==PAUSE_SPRINT and cfg.get('hotel_mode') in MODES
            and cfg.get('sprint_verified') is True and not cfg.get('hotel_claim'))

def captured_center(h,width,height):
    return (confined_camera(h,width,height) and
            w.GetCursorPos()==w.ClientToScreen(h,(width//2,height//2)))

def story_click(h,x,y,cfg,safe,*,background,target_exists=None):
    """One verified story control. Never sleep between cursor placement and press."""
    sync=not background or cfg.get('cursor_sync',True)
    attempt=cfg.get('attempt')
    foreground=w.GetForegroundWindow()
    goal=w.ClientToScreen(h,(x,y))
    pos=(y<<16)|x
    def idle():
        return not any(down(k) for k in (1,2,4,5,6,9,17,18,91,92))
    def ready():
        return (safe() and w.GetForegroundWindow()==foreground and idle()
                and time.monotonic()<cfg['story_deadline']
                and (background or w.WindowFromPoint(goal)==h))
    if not ready():return False
    with mouse_gesture(h,cfg.get('mouse_guard'),foreground=not background) as active:
        old=w.GetCursorPos() if sync else None
        # Without a hook, yield to a moving pointer before touching it. The
        # worker will read a new frame instead of chasing an obsolete target.
        if sync and not (active and active()):
            time.sleep(.016)
            if w.GetCursorPos()!=old:return False
        if not ready():return False
        moved=False
        try:
            if sync and old!=goal:
                win32api.SetCursorPos(goal)
                moved=True
                if attempt is not None:attempt.cursor_moved=True
            if background:w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            if not ready() or (sync and w.GetCursorPos()!=goal):return False
            if background:w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            else:send('click',False)
            try:
                _mark_pressed(attempt)
                time.sleep(.026)
            finally:
                if not background:send('click',True)
                elif target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            if background and moved:time.sleep(.008)
            if w.GetForegroundWindow()!=foreground:
                if attempt is not None:attempt.switched=True
                return False
            return safe()
        finally:
            if (moved and w.GetForegroundWindow()==foreground and idle()
                    and w.GetCursorPos()==goal):
                win32api.SetCursorPos(old)
                if attempt is not None:attempt.cursor_restored=w.GetCursorPos()==old


def perform(h, move, seen, cfg, allowed, shape):
    if move.partition(':')[0] in COMBO_EDGES:
        return _combo_edge(h,move,seen,cfg,allowed,shape,background=False)
    if not rotation_allowed(move,cfg):return _refuse(cfg.get('attempt'),'disabled')
    if move not in SCANS and move not in WHEEL and move not in ('click','hold','guard','attack','turn_left','turn_right'):
        return False
    if move=='walk' and cfg.get('hotel_run') and cfg.get('hotel'):
        if (not cfg.get('hotel_start') or not cfg.get('hotel_route') or seen is None
                or seen.action!=move or not seen.label.startswith('希尔伯特旅馆 · ')):return False
    if move=='todo' and not cfg.get('daily_nav'):return False
    if move=='grapple' and not cfg.get('auto_grapple'):return False
    if move=='menu' and not (cfg.get('prepare_combat') or cfg.get('vine_entry') or hotel_pause(move,seen,cfg)):return False
    if (move in WHEEL or move in SETTINGS_KEYS) and not cfg.get('prepare_combat'):return False
    height,width=physical_shape(shape)
    attempt=cfg.get('attempt')
    combat=_combat_pulse(move,cfg)
    rotation=_rotation_pulse(move,cfg)
    binding=(SCANS[move],VIRTUAL[move]) if combat and move in SCANS else None
    recipient=None
    def safe():
        if combat:
            return _combat_ready(h,recipient,False,attempt,move,cfg,allowed,width,height,rotation=rotation)
        return (allowed() and mode_matches(h,False,attempt) and not down(hotkey_vk())
                and w.GetClientRect(h)==(0,0,width,height)
                and not any(down(k) for k in (17,18,91,92)))
    blocked=(2,VIRTUAL['dodge']) if move in ('guard','dodge') else (1,2,VIRTUAL['F'],VIRTUAL['Space'])
    if move in SETTINGS_KEYS:blocked+=(16,VIRTUAL['settings_next'],VIRTUAL['settings_prev'])
    if cfg.get('hotel') and move in ('walk','near','turn_left','turn_right','F') and not cfg.get('hotel_start'):
        return False
    if move=='hotel_card':
        if seen.action!=move or not all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route')):return False
        blocked+=(49,50,51,52,16,VIRTUAL['hotel_card'])
    if cfg.get('hotel') and (move=='attack' or (cfg.get('verified_battle') and move in ('left','right'))):
        blocked+=(16,49,50,51,52,69,81)
    if move in DURATION or move in ('turn_left','turn_right','attack'):
        blocked+=tuple(VIRTUAL[k] for k in ('walk','left','back','right'))+(16,)
    if combat and move in VIRTUAL:blocked+=(VIRTUAL[move],)
    if not safe():return False
    if not is_game(h):return _refuse(attempt,'invalid_target')
    if any(down(k) for k in blocked):return _refuse(attempt,'manual_input')
    if combat:recipient=win32process.GetWindowThreadProcessId(h)
    if move in ('turn_left','turn_right'):
        can_turn = (cfg.get('daily_nav') or cfg.get('quest') and cfg.get('navigate')
                    or cfg.get('hotel') and cfg.get('hotel_start'))
        if not (can_turn and seen.point and safe()):return False
        with mouse_gesture(h,cfg.get('mouse_guard'),foreground=True):
            if cfg.get('mouse_guard') and not safe():return False
            covered=w.WindowFromPoint(w.GetCursorPos())!=h
            if (covered and not cfg.get('allow_covered_input')
                    and cfg.get('hotel') and cfg.get('hotel_route')
                    and cfg.get('hotel_start') and w.GetForegroundWindow()==h
                    and safe() and not any(down(k) for k in blocked)):
                # Restoring the game to the foreground without a click (or
                # passing focus through another window) can leave the desktop
                # pointer outside the client. Relative yaw is then delivered
                # to the wrong window and rejected as covered. Re-centre the
                # pointer inside the verified foreground client; never move it
                # when another window still covers the centre.
                cx,cy=w.ClientToScreen(h,(width//2,height//2))
                if w.WindowFromPoint((cx,cy))==h:
                    win32api.SetCursorPos((cx,cy))
                    time.sleep(.025)
                    covered=w.WindowFromPoint(w.GetCursorPos())!=h
            if covered:
                if not cfg.get('allow_covered_input'):return False
                # Yaw can leave the pointer along the horizontal camera axis
                # under an overlay. Re-arm only this hotel's
                # foreground camera, never a freely moving desktop pointer.
                if (cfg.get('cursor_sync') and cfg.get('hotel') and cfg.get('hotel_route')
                        and confined_camera(h,width,height)):
                    cx,cy=w.ClientToScreen(h,(width//2,height//2))
                    px,py=w.GetCursorPos()
                    if py==cy and px!=cx and safe() and not any(down(k) for k in blocked):
                        win32api.SetCursorPos((cx,cy))
                if not (cfg.get('cursor_sync') and captured_center(h,width,height)):
                    return post_turn(h,move,seen,shape,cfg,safe)
            # Small relative yaw, followed by a fresh reading of the marker.
            if cfg.get('hotel') and cfg.get('hotel_route'):
                # Door targets are in 2560-wide coordinates. Recheck after a partial turn.
                limit=1040 if cfg.get('hotel_search') else 730
                dx=max(-limit,min(limit,round((seen.point[0]-1280)*1.8)))
            elif cfg.get('daily_nav') and cfg.get('weekly_nav'):
                # In the weekly arena the loop is a world object, not a HUD badge.
                dx=max(-1080,min(1080,round((seen.point[0]-1280)*2)))
            elif cfg.get('daily_nav'):
                # Reward badges sit on a HUD arc. A proportional partial turn
                # followed by another capture avoids dozens of tiny corrections.
                dx=max(-280,min(280,round((seen.point[0]-1280)*.56)))
            else:
                dx=max(-95,min(95,round((seen.point[0]-1280)*.11)))
            if (move=='turn_left')!=(dx<0):return False
            inp=Input(0,Event(mouse=Mouse(dx,0,0,1,0,0)))
            if covered and (not captured_center(h,width,height) or any(down(k) for k in blocked)):return False
            return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
    hotel_click=(move in ('click','hotel_card') and cfg.get('hotel') and cfg.get('hotel_route')
                 and not cfg.get('prepare_combat') and seen.label.startswith('希尔伯特旅馆 · '))
    with ExitStack() as protection:
        active=None
        if move=="click" or move in WHEEL:
            x,y=client_point(shape,seen.point)
            if not (0<=x<width and 0<=y<height):return False
            if move=='click' and 'story_deadline' in cfg:
                return story_click(h,x,y,cfg,safe,background=False)
            pos=w.ClientToScreen(h,(x,y))
            if (cfg.get('allow_covered_input')
                    and safe() and w.WindowFromPoint(pos)!=h):
                # A topmost window can cover a focused game. Never click the desktop through it.
                owner=win32process.GetWindowThreadProcessId(h)
                def present():return same_target(h,owner)
                def ready():return safe() and present() and not w.IsIconic(h) and not any(down(k) for k in blocked)
                if move in WHEEL:
                    with mouse_gesture(h,cfg.get('mouse_guard'),foreground=True):
                        return post_wheel(h,move,x,y,ready,cfg)
                if cfg.get('cursor_sync') and (cfg.get('refresh') or cfg.get('stay_click') or cfg.get('mouse_guard')):
                    return cursor_message(h,x,y,(y<<16)|x,ready,present,cfg.get('refresh'),
                                          cfg.get('card_retry',False),attempt,coffee_retry=cfg.get('coffee_retry',False),
                                          stay_wait=stay_delay(cfg),mouse_guard=cfg.get('mouse_guard',False),foreground=True)
                return bool(cfg.get('cursor_sync')) and cursor_click(h,x,y,(y<<16)|x,ready,present,attempt)
            if not safe() or w.WindowFromPoint(pos)!=h:
                return False
            active=protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=True))
            if cfg.get('mouse_guard') and (not safe() or w.WindowFromPoint(pos)!=h or down(1) or down(2)):return False
            win32api.SetCursorPos(pos)
            if move=='click' and cfg.get('coffee_click'):
                time.sleep(GUARDED_COFFEE_SETTLE if active and active() else COFFEE_SETTLE)
                if down(1) or down(2):return False
            else:
                time.sleep(.020 if hotel_click else .034)
            if not safe() or w.GetCursorPos()!=pos or w.WindowFromPoint(pos)!=h or down(1) or down(2):
                return False
            if move=='click' and not _check_before_press(
                    attempt,h,lambda:safe() and w.GetCursorPos()==pos and w.WindowFromPoint(pos)==h
                    and not down(1) and not down(2),protection,active,foreground=True):
                return False
            if move in WHEEL:
                inp=Input(0,Event(mouse=Mouse(0,0,wheel_delta(move,cfg)&0xffffffff,0x800,0,0)))
                return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
        if move in ("hold","guard","attack") and w.WindowFromPoint(w.GetCursorPos())!=h:
            if move=='guard' and seen.action==move and background_combat(cfg):
                return background_input(h,move,seen,cfg,safe,shape,covered_guard=True)
            return _refuse(attempt,'covered')
        if move in ('hold','guard','attack'):
            active=protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=True))
            if cfg.get('mouse_guard') and (w.WindowFromPoint(w.GetCursorPos())!=h or any(down(k) for k in blocked)):
                return _refuse(attempt,'mouse_guard')
        if not safe():
            return False
        if combat:
            def ready():
                if not safe():return False
                if binding and binding!=(SCANS[move],VIRTUAL[move]):
                    return _refuse(attempt,'binding_changed')
                if move in ('guard','attack') and w.WindowFromPoint(w.GetCursorPos())!=h:
                    return _refuse(attempt,'covered')
                if any(down(k) for k in blocked) or (move not in ('guard','dodge')
                        and (_combat_busy() or w.GetCursorInfo()[0]==1)):
                    return _refuse(attempt,'manual_input')
                return True
            if not ready() or not _check_before_press(
                    attempt,h,ready,protection,active,foreground=True):return False
        elif move in ('F','grapple') and not _check_before_press(
                attempt,h,lambda:safe() and not any(down(k) for k in (*blocked,VIRTUAL[move]))):
            return False
        # Snapshot the same key for both edges, even across a binding change.
        key_args={}
        if move in SCANS:
            if move=='hotel_card':
                # The selected card key comes from the point, not the table.
                key_args={'vk':card_key(seen.point)}
            else:
                key_args={'binding':binding or (SCANS[move],VIRTUAL[move])}
        if combat and not _on_time(attempt):return False
        run=bool(cfg.get('hotel') and cfg.get('hotel_route')
                 and move=='walk' and cfg.get('hotel_run'))
        if run:
            run_binding=(SCANS['dodge'],VIRTUAL['dodge'])
            if down(run_binding[1]) or not safe():return False
            send('dodge',False,binding=run_binding)
        try:
            send(move,False,**key_args)
            try:
                _mark_pressed(attempt)
                if move in ('hold','attack'):protection.close()
                delay=duration(move,cfg,.040 if hotel_click else .058)
                if run:delay=hotel_door_walk_delay(delay,True,move,seen.label,seen.point,cfg)
                until=time.monotonic()+delay
                if combat and isinstance(attempt,InputAttempt):attempt.sample_once()
                run_stop=cfg.get('hotel_run_stop') if run else None
                next_stop=0.
                while time.monotonic()<until:
                    if not safe():
                        return False
                    if binding and move in DURATION and _combat_busy(except_vk=binding[1]):
                        return _refuse(attempt,'manual_input')
                    if run_stop and time.monotonic()>=next_stop:
                        try:
                            if run_stop():break
                        except Exception:
                            break
                        next_stop=time.monotonic()+.09
                    time.sleep(.012)
            finally:
                if combat:_finish_pulse(lambda:send(move,True,**key_args))
                else:send(move,True,**key_args)
        finally:
            if run:send('dodge',True,binding=run_binding)
        if combat and not safe():return False
    if cfg.get('stay_click'):time.sleep(stay_delay(cfg))
    return True


def protected_click(h,x,y,pos,safe,target_exists,idle,attempt,*,foreground=False,stay=False):
    """None means protection was unavailable before any cursor change."""
    goal=w.ClientToScreen(h,(x,y))
    with ExitStack() as protection:
        active=protection.enter_context(mouse_gesture(h,True,foreground=foreground))
        if not active():return None
        if not safe() or not idle():return False
        old=w.GetCursorPos()
        try:
            win32api.SetCursorPos(goal)
            if attempt is not None:attempt.cursor_moved=True
            if not safe():return False
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            time.sleep(.035)
            if not (active() and safe() and idle() and w.GetCursorPos()==goal):return False
            if not _check_before_press(attempt,h,lambda:safe() and idle() and w.GetCursorPos()==goal,
                                      protection,active,foreground=foreground):return False
            w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            try:
                _mark_pressed(attempt)
                time.sleep(STAY_PRESS if stay else .040)
            finally:
                if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            # Background menu presses need time at the target *after* UP.
            # 35 + 96 + 50 ms leaves headroom under the 200 ms mouse guard.
            time.sleep(.050 if stay else .035)
            return safe()
        finally:
            if (w.GetForegroundWindow()==h)==foreground and w.GetCursorPos()==goal and idle():
                win32api.SetCursorPos(old)
                if attempt is not None:attempt.cursor_restored=w.GetCursorPos()==old


def cursor_message(h,x,y,pos,safe,target_exists,refresh,card_retry=False,attempt=None,coffee_retry=False,*,stay_wait=0.,mouse_guard=False,foreground=False):
    """Keep the short card gesture separate from the slower coffee menu retry."""
    settle=COFFEE_SETTLE if coffee_retry else .065 if card_retry or stay_wait else .025
    idle=lambda: not any(down(k) for k in (1,2,4,5,6,17,18,91,92))
    # Guarded coffee retries return to the bridge for a bounded wait and
    # fresh button checks. Never continue moving a cursor the user took over.
    guarded=coffee_retry and attempt is not None
    def idle_at(point):
        moved=w.GetCursorPos()!=point
        if not moved and idle():return True
        if guarded:attempt.cursor_busy='鼠标移动' if moved else '按键占用'
        return False
    alignments=0
    quiet=.100 if coffee_retry else .030
    waiting=False
    wait_ticks=0
    max_wait_ticks=round(CURSOR_WAIT/CURSOR_STILL)
    def wait_still():
        nonlocal wait_ticks
        if wait_ticks==0:
            log.info('点击复核 · 后台点击暂停，等待鼠标停止移动 0.1 秒后继续（最多 10 秒）')
        while safe() and wait_ticks<max_wait_ticks:
            before=w.GetCursorPos()
            time.sleep(CURSOR_STILL)
            wait_ticks+=1
            if w.GetCursorPos()==before and idle():
                log.info('点击复核 · 鼠标已停止 0.1 秒，继续原点击')
                return before
        if wait_ticks>=max_wait_ticks and safe() and attempt is not None:
            attempt.cursor_wait_timeout=True
        return None
    # A transient cursor/input busy state must wait and resume, not abort the
    # task. Monitor for up to 10 seconds, resuming after 0.1 seconds of quiet.
    while safe():
        if mouse_guard:
            if not idle():
                if guarded:
                    attempt.cursor_busy='按键占用'
                    return False
                if wait_still() is None:return False
                continue
            if refresh and not refresh():return False
            if not safe():return False
            if not idle():continue
            stay=bool(stay_wait and not foreground)
            sent=protected_click(h,x,y,pos,safe,target_exists,idle,attempt,foreground=foreground,stay=stay)
            if sent is not None:
                if sent and stay_wait:time.sleep(max(0.,stay_wait-(.050 if stay else 0.)))
                return sent
            mouse_guard=False
        if waiting:
            old=wait_still()
            if old is None:return False
        else:
            old=w.GetCursorPos()
            time.sleep(quiet)
            quiet=.120 if coffee_retry else .100
        if not idle_at(old):
            if guarded:return False
            waiting=True
            continue
        if not safe():return False
        if refresh and not refresh():return False
        if not safe():return False
        if not idle_at(old):
            if guarded:return False
            waiting=True
            continue
        goal=w.ClientToScreen(h,(x,y))
        try:
            win32api.SetCursorPos(goal)
            if attempt is not None:attempt.cursor_moved=True
            # SetCursorPos alone does not update Unreal's UMG pointer state.
            if safe():w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            time.sleep(settle)
            if not idle_at(goal):
                if coffee_retry:return False
                if stay_wait:
                    # No down was sent. Recheck the button after idle before
                    # trying to align again, even when the queue is checkpointed.
                    alignments+=1
                    if alignments>=3:
                        if attempt is not None:attempt.cursor_busy='鼠标连续三次偏离按钮'
                        return False
                waiting=True
                continue
            if not safe():return False
            if not _check_before_press(attempt,h,lambda:safe() and idle_at(goal)):return False
            w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            try:
                _mark_pressed(attempt)
                time.sleep(STAY_PRESS if stay_wait else COFFEE_PRESS if coffee_retry else settle)
            finally:
                if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            # Keep the verified pointer in place while Unreal consumes mouse-up.
            time.sleep(stay_wait or (COFFEE_SETTLE if coffee_retry else .020))
            return safe()
        finally:
            # Never pull the cursor back out from under the user. A game that
            # grabbed it is handled by the still-cursor monitor, not by a wait here.
            if ((w.GetForegroundWindow()==h)==foreground and not (attempt and attempt.switched)
                    and w.GetCursorPos()==goal and idle()):
                win32api.SetCursorPos(old)
                if attempt is not None and (card_retry or stay_wait):
                    attempt.cursor_restored=w.GetCursorPos()==old
    return False


def cursor_click(h,x,y,pos,safe,target_exists,attempt=None):
    """Move the real cursor, click through window messages, then put it back.

    Unreal reads the real cursor for UMG buttons, so a plain WM_LBUTTONDOWN
    misses them. This follows ok-script's GenshinInteraction.do_click: one
    SetCursorPos, one WM_MOUSEMOVE, DOWN/UP, then restore. There is no idle
    wait and no retry loop, so a game that keeps pulling the cursor back can
    never trap the caller here.
    """
    if not safe():return False
    foreground=w.GetForegroundWindow()
    old=w.GetCursorPos()
    goal=w.ClientToScreen(h,(x,y))
    try:
        win32api.SetCursorPos(goal)
        time.sleep(.001)
        if not safe():return False
        w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
        time.sleep(.025)
        if not safe():return False
        if not _check_before_press(attempt,h,lambda:safe() and w.GetCursorPos()==goal
                                   and not down(1) and not down(2)):return False
        w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        try:
            _mark_pressed(attempt)
            time.sleep(.020)
        finally:
            if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
        time.sleep(.020)
        return safe()
    finally:
        if (w.GetForegroundWindow()==foreground and w.GetCursorPos() in (goal,old)
                and not down(1) and not down(2)):
            win32api.SetCursorPos(old)


def cursor_drag(h,start,end,shape,safe,target_exists,*,steps=20,duration=.45):
    """Move the real cursor and drag through window messages for Unreal UMG drag-and-drop."""
    if not safe():return False
    height,width=physical_shape(shape)
    x1,y1=client_point(shape,start)
    x2,y2=client_point(shape,end)
    if not (0<=x1<width and 0<=y1<height and 0<=x2<width and 0<=y2<height):
        return False
    foreground=w.GetForegroundWindow()
    old=w.GetCursorPos()
    start_scr=w.ClientToScreen(h,(x1,y1))
    end_scr=w.ClientToScreen(h,(x2,y2))
    pos1=(y1<<16)|x1
    last_pos=pos1
    last_scr=start_scr
    pressed=False
    try:
        win32api.SetCursorPos(start_scr)
        time.sleep(.015)
        if not safe():return False
        w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos1)
        time.sleep(.045)
        if not safe():return False
        w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos1)
        pressed=True
        time.sleep(.07)
        step_count=max(2,int(steps))
        step_sleep=max(.008,float(duration)/step_count)
        for i in range(1,step_count+1):
            if not safe():return False
            t=i/step_count
            cx=int(round(x1+(x2-x1)*t))
            cy=int(round(y1+(y2-y1)*t))
            last_scr=w.ClientToScreen(h,(cx,cy))
            last_pos=(cy<<16)|cx
            win32api.SetCursorPos(last_scr)
            w.PostMessage(h,wc.WM_MOUSEMOVE,wc.MK_LBUTTON,last_pos)
            time.sleep(step_sleep)
        time.sleep(.08)
        return safe()
    finally:
        if pressed and target_exists():
            w.PostMessage(h,wc.WM_LBUTTONUP,0,last_pos)
            time.sleep(.035)
        if (w.GetForegroundWindow()==foreground and w.GetCursorPos() in (start_scr,end_scr,last_scr,old)
                and not down(1) and not down(2)):
            win32api.SetCursorPos(old)


def background_input(h, move, seen, cfg, allowed, shape, *, covered_guard=False):
    """Button messages target only the game. Cursor positioning is explicit opt-in."""
    attempt=cfg.get('attempt')
    if covered_guard and (move!='guard' or seen.action!=move or not background_combat(cfg)):
        return _refuse(attempt,'covered')
    if move.partition(':')[0] in COMBO_EDGES:
        if covered_guard:return False
        return _combo_edge(h,move,seen,cfg,allowed,shape,background=True)
    if not rotation_allowed(move,cfg):return _refuse(attempt,'disabled')
    combat=_combat_pulse(move,cfg)
    rotation=_rotation_pulse(move,cfg)
    if rotation and not background_combat(cfg):return _refuse(attempt,'disabled')
    daily=cfg.get('daily_nav') and cfg.get('prepare_combat')
    setup=cfg.get('prepare_combat') and background_combat(cfg)
    hotel=cfg.get('hotel') and not setup
    if hotel and seen is None:return False
    if hotel and move=='walk' and cfg.get('hotel_run') and not cfg.get('hotel_route'):return False
    if move=='menu' and not (daily or setup or cfg.get('vine_entry') or hotel_pause(move,seen,cfg)):return False
    if move=='todo' and not daily:return False
    if move=='grapple' and not cfg.get('auto_grapple'):return False
    if (move in WHEEL or cfg.get('prepare_combat')) and not (daily or setup):return False
    if move in SETTINGS_KEYS and not (daily or setup):return False
    if setup and move not in ('menu','click',*WHEEL,*SETTINGS_KEYS):return False
    if move=='hotel_card' and not hotel:return False
    if hotel:
        if seen.action!=move or not seen.label.startswith('希尔伯特旅馆 · '):return False
        if move not in ('attack','guard','dodge'):
            if not cfg.get('hotel_start'):return False
            if move in ('hotel_card','click','back','left','right'):
                if not cfg.get('hotel_route'):return False
            elif move not in ('walk','near','F','turn_left','turn_right','menu'):return False
    if move=='attack' and not (daily or (cfg.get('verified_battle') and
                              (hotel or cfg.get('quest') and cfg.get('quest_fight')))):
        return _refuse(attempt,'battle_unverified')
    if move in ('guard','dodge'):
        if not cfg.get(move) or not cfg.get('combat_background'):return _refuse(attempt,'disabled')
        if not cfg.get('verified_battle') and not background_combat(cfg):
            return _refuse(attempt,'battle_unverified')
    if not cfg.get('background'):return _refuse(attempt,'disabled')
    if not is_game(h):return _refuse(attempt,'invalid_target')
    if not allowed():return _refuse(attempt,'not_allowed')
    owner=win32process.GetWindowThreadProcessId(h)
    if attempt is not None and hotel:attempt.move_ms=0.
    def target_exists():
        return same_target(h,owner)
    def safe():
        if combat:
            if covered_guard and any(down(k) for k in (2,9,17,18,27,91,92,VIRTUAL['dodge'])):
                return _refuse(attempt,'manual_input')
            return _combat_ready(h,owner,not covered_guard,attempt,move,cfg,allowed,width,height,rotation=rotation)
        return (allowed() and target_exists() and not w.IsIconic(h)
                and mode_matches(h,not covered_guard,attempt) and not down(hotkey_vk())
                and w.GetClientRect(h)==(0,0,width,height))
    height,width=physical_shape(shape)
    if not safe():
        return False
    if (daily or setup) and move in WHEEL:
        x,y=client_point(shape,seen.point)
        if not (0<=x<width and 0<=y<height):return False
        with mouse_gesture(h,cfg.get('mouse_guard')):
            if daily:
                if not _attack_app_state(h,owner,True):return False
                try:
                    time.sleep(.06)
                    if not safe():return False
                    return post_wheel(h,move,x,y,safe,cfg)
                finally:
                    _attack_app_state(h,owner,False)
            return post_wheel(h,move,x,y,safe,cfg)
    quest_turn=cfg.get('quest') and cfg.get('navigate') and seen.action==move
    if (daily or hotel or quest_turn) and move in ('turn_left','turn_right'):
        with mouse_gesture(h,cfg.get('mouse_guard')):
            return post_turn(h,move,seen,shape,cfg,safe,owner=owner)
    if move in VIRTUAL:
        vk=card_key(seen.point) if move=='hotel_card' else VIRTUAL[move]
        flags=(win32api.MapVirtualKey(vk,0)<<16)|1|(int(extended_key(vk))<<24)
        press=(wc.WM_KEYDOWN,vk,flags)
        release=(wc.WM_KEYUP,vk,flags|0xC0000000)
    elif move=='guard':
        pos=((height//2)<<16)|(width//2)
        held=wc.MK_LBUTTON if cfg.get('holding_attack') else 0
        press=(wc.WM_RBUTTONDOWN,wc.MK_RBUTTON|held,pos)
        release=(wc.WM_RBUTTONUP,held,pos)
    elif move in ('click','hold','attack'):
        # Grabbing uses the existing aim. Story buttons use client coordinates.
        x,y=seen.point if move=='click' else (1280,720)
        x,y=client_point(shape,(x,y))
        if not (0<=x<width and 0<=y<height):
            return False
        pos=(y<<16)|x
        press=(wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        release=(wc.WM_LBUTTONUP,0,pos)
        if move=='click':
            if 'story_deadline' in cfg:
                return story_click(h,x,y,cfg,safe,background=True,target_exists=target_exists)
            # Even a posted WA_ACTIVE can cause this client to take focus.
            if not safe():return False
            if (cfg.get('cursor_sync',True) and
                    ((daily and (cfg.get('hotel_button') or cfg.get('daily_button')) and cfg.get('refresh')) or
                     (cfg.get('coffee_entry') and cfg.get('coffee_click') and cfg.get('refresh')) or
                     (cfg.get('vine_button') and cfg.get('refresh')) or
                     (hotel and cfg.get('hotel_route') and
                      (not cfg.get('hotel_claim') or cfg.get('refresh') or
                       not seen.label.startswith('希尔伯特旅馆 · 住宿激励 · 领取'))))):
                # The same client that filters mouse attacks also drops the
                # daily and hotel menu presses while its app state is inactive.
                paired=daily and cfg.get('dropdown_owner') is not None
                if paired:
                    if cfg['dropdown_owner']!=owner:return False
                elif not _attack_app_state(h,owner,True):return False
                try:
                    time.sleep(.18)
                    if not safe():return False
                    return cursor_message(h,x,y,pos,safe,target_exists,cfg.get('refresh'),
                                          True,attempt,coffee_retry=bool(cfg.get('coffee_entry') or cfg.get('vine_button')),
                                          stay_wait=stay_delay(cfg),mouse_guard=cfg.get('mouse_guard',False))
                finally:
                    if not paired:_attack_app_state(h,owner,False)
            if (daily and cfg.get('hotel_button') or cfg.get('vine_button')) and not cfg.get('cursor_sync',True):
                if not cfg.get('refresh') or not cfg['refresh']() or not safe():return False
            if daily and cfg.get('weekly_nav') and cfg.get('weekly_confirm'):
                # Recheck the weekly trial menu after the cursor settles.
                check=cfg['weekly_confirm']
                if not cfg.get('cursor_sync',True):
                    if not check() or not safe():return False
                else:
                    for retry in range(3):
                        if retry:time.sleep(.7)
                        if not safe() or not _attack_app_state(h,owner,True):return False
                        gesture=attempt if attempt is not None else InputAttempt()
                        gesture.cursor_busy=''
                        try:
                            time.sleep(.22)
                            ok=cursor_message(h,x,y,pos,safe,target_exists,check,
                                              attempt=gesture,coffee_retry=True,mouse_guard=cfg.get('mouse_guard',False))
                        finally:
                            if w.GetForegroundWindow()!=h:_attack_app_state(h,owner,False)
                        # Never replay a press, even if the window changed on release.
                        if ok or gesture.pressed or not gesture.cursor_busy:return ok
                    return False
            # Unreal reads the real cursor for UMG buttons, so a message-only
            # click misses cards, buttons and menus. Verified retries keep the
            # guarded path that re-reads the screen before pressing.
            if cfg.get('cursor_sync',True):
                if cfg.get('refresh') or cfg.get('card_retry') or cfg.get('coffee_retry') or cfg.get('stay_click') or cfg.get('mouse_guard'):
                    return cursor_message(h,x,y,pos,safe,target_exists,cfg.get('refresh'),
                                          cfg.get('card_retry',False),attempt,
                                          coffee_retry=cfg.get('coffee_retry',False),stay_wait=stay_delay(cfg),
                                          mouse_guard=cfg.get('mouse_guard',False))
                return cursor_click(h,x,y,pos,safe,target_exists,attempt)
    else:
        return False
    if not safe():
        return False
    if hotel and cfg.get('hotel_reframe'):
        # Recentring is only part of a freshly verified search, never a
        # normal retreat from a threshold or a combat sidestep.
        if not ((move in ('left','right') and seen.label=='希尔伯特旅馆 · 侧移寻找门标')
                or (move=='back' and seen.label=='希尔伯特旅馆 · 后撤重置视角寻找门标')):
            return False
        return post_reframe(h,owner,press,release,((height//2)<<16)|(width//2),safe,attempt,mouse_guard=cfg.get('mouse_guard'))
    if (move in ('left','right') and daily and cfg.get('weekly_nav')
            and cfg.get('weekly_reframe') and seen.label=='每日任务'):
        return post_reframe(h,owner,press,release,((height//2)<<16)|(width//2),safe,attempt,mouse_guard=cfg.get('mouse_guard'))
    with ExitStack() as protection:
        active=None
        if move in ('click','guard','attack','hold'):
            active=protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=covered_guard))
            if not safe():return False
            if move=='click':
                w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
                if cfg.get('coffee_click'):
                    time.sleep(GUARDED_COFFEE_SETTLE if active and active() else COFFEE_SETTLE)
                else:
                    time.sleep(.065 if cfg.get('card_retry') else .035)
                if not safe():return False
                if not _check_before_press(attempt,h,safe,protection,active):return False
        if combat and not _check_before_press(
                attempt,h,safe,protection,active,foreground=covered_guard):return False
        if not combat and move in ('F','grapple') and not _check_before_press(
                attempt,h,lambda:safe() and VIRTUAL[move]==vk and not down(vk)):
            return False
        if combat and move in VIRTUAL and VIRTUAL[move]!=vk:return _refuse(attempt,'binding_changed')
        side_release=None
        run=bool(hotel and move=='walk' and cfg.get('hotel_run'))
        if run:
            run_vk=VIRTUAL['dodge']
            if down(run_vk) or not safe():return False
        run_release=None
        started=time.perf_counter_ns() if hotel and move in ('left','right','back','walk') else None
        if combat and not _on_time(attempt):return False
        notify=(move in ('guard','attack') and not covered_guard and _automatic_mouse(cfg))
        settings_app=daily and (move in SETTINGS_KEYS or move in ('F','attack'))
        if notify:
            if not _post_automatic_mouse(h,owner,press,attempt,safe):return False
        elif settings_app:
            if not _attack_app_state(h,owner,True):return False
            time.sleep(.08)
            if not safe():
                _attack_app_state(h,owner,False)
                return False
            w.PostMessage(h,*press)
        else:
            w.PostMessage(h,*press)
        try:
            if run:
                if VIRTUAL['dodge']!=run_vk or not safe():return False
                run_flags=(win32api.MapVirtualKey(run_vk,0)<<16)|1|(int(extended_key(run_vk))<<24)
                w.PostMessage(h,wc.WM_KEYDOWN,run_vk,run_flags)
                run_release=(wc.WM_KEYUP,run_vk,run_flags|0xC0000000)
            _mark_pressed(attempt)
            if move in ('attack','hold'):protection.close()
            delay=duration(move,cfg,.085)
            if hotel and move in ('left','right') and seen.label=='希尔伯特旅馆 · 住宿激励 · 侧移对准宝箱':
                delay=min(.24,max(.045,abs(seen.point[0]-1170)/2000))
            if daily and move in ('left','right') and seen.point:
                delay=min(delay,max(.065,abs(seen.point[0]-1280)/2800))
            # Menu inputs from other tasks can legitimately have no Seen.
            if hotel and move=='walk':
                delay=hotel_door_walk_delay(delay,hotel,move,seen.label,seen.point,cfg)
            if (hotel and move=='walk' and cfg.get('hotel_route') and not cfg.get('hotel_cross')
                    and seen.label=='希尔伯特旅馆 · 短步绕过立柱复核门标'):
                delay=.27
            shop_left=hotel and move=='walk' and seen.label=='希尔伯特旅馆 · 向左斜穿补给商店门槛'
            diagonal=(hotel and move=='walk' and cfg.get('hotel_route') and cfg.get('hotel_diagonal')
                      and seen.point and 190<seen.point[0]<(890 if shop_left else 782))
            right_entry=(hotel and move=='walk' and cfg.get('hotel_route') and seen.point
                         and seen.label=='希尔伯特旅馆 · 向右斜穿金色门槛'
                         and 1110<seen.point[0]<=1520 and seen.point[1]==160)
            if diagonal or right_entry:
                started=None
                if not safe():return False
                vk=VIRTUAL['right' if right_entry else 'left']
                flags=(win32api.MapVirtualKey(vk,0)<<16)|1|(int(extended_key(vk))<<24)
                w.PostMessage(h,wc.WM_KEYDOWN,vk,flags)
                side_release=(wc.WM_KEYUP,vk,flags|0xC0000000)
                if right_entry:
                    delay=1.05
                    side_until=time.monotonic()+(seen.point[0]-1010)/2750
                elif shop_left:
                    delay=1.05
                    side_until=time.monotonic()+(1010-seen.point[0])/2000
                else:
                    side_until=time.monotonic()+min(delay,max(.13,(1000-seen.point[0])/1450))
            if hotel and move in ('left','right') and seen.point:
                # Signed alignment error on the 2560 canvas. A full strafe close
                # to the threshold overshoots the opening and hits the door leaf.
                error=abs(seen.point[0]-1280)
                if seen.label=='希尔伯特旅馆 · 住宿激励 · 侧移对准宝箱':
                    delay=min(delay,max(.055,abs(seen.point[0]-1170)/2300))
                if error and seen.label.startswith('希尔伯特旅馆 · 侧移对准'):
                    delay=min(delay,max(.055,error/2300))
                    if seen.point[1]<270:
                        delay=min(.10,max(.025,error/6100))
                        if seen.point[1]<200:
                            delay=min(.052,max(.016,error/12500))
                    delay=hotel_battle_strafe(delay,seen.label,seen.point)
                    if seen.point[1]>=410 and error>=230 and seen.label.endswith('门'):
                        delay=min(.41,error/1230)
            until=time.monotonic()+delay
            if combat and isinstance(attempt,InputAttempt):attempt.sample_once()
            run_stop=cfg.get('hotel_run_stop') if run else None
            next_stop=0.
            while time.monotonic()<until:
                if not safe():
                    return False
                if side_release and time.monotonic()>=side_until:
                    w.PostMessage(h,*side_release)
                    side_release=None
                if run_stop and time.monotonic()>=next_stop:
                    try:
                        if run_stop():break
                    except Exception:
                        break
                    next_stop=time.monotonic()+.09
                time.sleep(.012)
        finally:
            if combat:
                try:_finish_pulse(lambda:_post_up(h,owner,release))
                finally:
                    if notify:_finish_pulse(lambda:_end_mouse_notification(h,owner))
            elif target_exists():
                try:
                    if side_release:w.PostMessage(h,*side_release)
                finally:
                    try:
                        w.PostMessage(h,*release)
                    finally:
                        try:
                            if run_release:w.PostMessage(h,*run_release)
                        finally:
                            if settings_app:_attack_app_state(h,owner,False)
            else:
                if settings_app:_attack_app_state(h,owner,False)
                started=None
        if combat and not safe():return False
        _complete_move(attempt,started)
    if cfg.get('stay_click'):time.sleep(stay_delay(cfg))
    return True
