from key_catalog import KEY_NAMES, hotkey_name, hotkey_vk
from screen import Capture, CaptureUnavailable, locate, w, is_game, cv2, read_only, StaleFrame, redact_preview_uid
from vision import Vision,Seen,story_cursor
from entry import PERMISSION, STAGE_NAMES, recognize as recognize_entry
from viewport import Viewport, task_frame
from combat import Guard,PriorityFrame,SimpleModeWatch,active,combat_frame_limit,defense_strip
from daily_vision import navigation, weekly_complete
from hotel import Hotel, Checkout, room, timed_battle, MENU as HOTEL_MENU, ENTRY, PREFIX as HOTEL_PREFIX
from hotel_route import NAV_RECHECK_MAX,same_card_view,same_recast_view,grapple_prompt,scenery_delta
from hotel_protocol import PAUSE_LABEL
from hotel_chest import Chest
from quest import Quest, LABELS, MOVES
from explore_assist import ExploreAssist
import onboarding
from actions import down,Gate, InputAttempt, perform, background_input, DEFAULTS, BasicAttack, background_combat, VIRTUAL
from simple_combat import Setup, verified_this_run, remember_verified, forget_verified, combat_menu_visible
from combat_dispatch import attack_options, refusal
from replay import Journal
from ui_guard import HotelTrace,TaskTrace,VisualTrace,hotel_observation
from combat_health import CombatHealth, IncidentBuffer
from diagnostics import MemorySpan,memory_samples
import threading
import time
import logging
import re
import detail_log
import resilience
import pythoncom
from PySide6.QtCore import QObject, Signal

CLOCK=time.monotonic


def explore_assist_seen(assist, vision, small, cfg, *, in_combat=False, now=None, recheck=False):
    """Run opt-in exploration real-time assist (grapple/interact/fast_travel) on a 720p frame."""
    if in_combat or small is None or not any(cfg.get(k) for k in ('auto_grapple','auto_interact','fast_travel')):
        return None
    rows=vision.words(small,0,0,1280,720,.75,1.)
    act=assist.evaluate(rows,in_combat=in_combat,
                        auto_grapple=bool(cfg.get('auto_grapple')),
                        auto_interact=bool(cfg.get('auto_interact')),
                        fast_travel=bool(cfg.get('fast_travel')),
                        frame=small,reader=vision,recheck=recheck,now=now)
    if act is None:
        return None
    pt=(act.point[0]*2,act.point[1]*2) if act.point else ()
    if act.kind=='grapple':
        return Seen('开荒辅助 · '+act.detail,'grapple',pt)
    if act.kind=='interact':
        return Seen('开荒辅助 · '+act.detail,'F',pt)
    if act.kind=='fast_travel' and pt:
        return Seen('开荒辅助 · '+act.detail,'click',pt)
    return None


def recheck_exploration(cam,scope,bg,allowed,assist,vision,cfg,seen):
    # The cursor may have waited for the user. Re-identify the target on the
    # same capture device and window immediately before the actual down edge.
    h,identity,layout,method,foreground=scope
    def ready():
        return (allowed() and (foreground!=h)==bg and cam.method==method
                and w.GetForegroundWindow()==foreground and not down(hotkey_vk())
                and is_game(h,return_identity=True)==identity and not read_only(h))
    if not ready():return False
    started=CLOCK()
    try:
        raw=cam.grab(h)
        if Viewport.detect(raw)!=layout:return False
        current=task_frame(layout.frame(raw))
        if active(current,allow_hotel=True):return False
        other=explore_assist_seen(assist,vision,current,cfg,recheck=True)
    except (StaleFrame,CaptureUnavailable,ValueError):
        return False
    return bool(other and assist.same_seen(seen,other) and CLOCK()-started<.55 and ready())


class FrameLog:
    """Limit each event type independently, even when labels change every frame."""
    def __init__(self):
        self.next_at={}

    def record(self,kind,mode,label,stamp,*fields,ready_age_ms=None):
        if not detail_log.enabled():return
        now=CLOCK()
        if now<self.next_at.get(kind,0):return
        self.next_at[kind]=now+.25
        elapsed=round((now-stamp)*1000)
        timing=(f'帧龄 {elapsed}ms' if ready_age_ms is None else
                f'动作前帧龄 {ready_age_ms}ms · 含操作共 {elapsed}ms')
        detail_log.log(' · '.join((kind,mode,label,*map(str,fields),timing)))


def story_pointer(h,bg,img):
    # WGC can omit a hardware cursor. Count it only over the actual foreground
    # game client. In background mode the desktop cursor belongs to another app.
    if not bg and w.GetForegroundWindow()==h:
        try:
            flags,handle,pos=w.GetCursorInfo()
            if flags==1 and handle and w.WindowFromPoint(pos)==h:
                x,y=w.ScreenToClient(h,pos)
                _,_,width,height=w.GetClientRect(h)
                if 0<=x<width and 0<=y<height:return True
        except (OSError,w.error):
            pass
    return story_cursor(img)


def story_recheck(cam,h,bg,layout,previous,seen,*,reader=None,cfg=None,opening=False):
    """OCR can take several frames. Recheck before any cursor motion or key."""
    try:
        raw=cam.grab(h)
        if Viewport.detect(raw)!=layout:return False
    except (StaleFrame,CaptureUnavailable,ValueError):
        return False
    if (w.GetForegroundWindow()!=h)!=bg:return False
    current=task_frame(layout.frame(raw))
    if not story_pointer(h,bg,current):return False
    if seen.action in ('skip','next','space') and onboarding.multiple_choices(current):return False
    # The summary's right-hand button is a skip, not a StoryConfirmation.
    # A dialog can cover the page without changing the pixels under that button.
    summary=seen.action=='skip' and seen.label=='剧情梗概 · 跳过剧情'
    if opening or summary:
        if reader is None or cfg is None:return False
        blocked,side=onboarding.screen_check(reader,current)
        if blocked or not onboarding.safe_story(seen,seen.action=='confirm',side):return False
        if seen.action!='confirm':
            fresh=reader.scan(layout.frame(raw),cfg,summary)
            if (fresh.action!=seen.action or fresh.label!=seen.label or len(fresh.point)!=len(seen.point)
                    or any(abs(a-b)>16 for a,b in zip(fresh.point,seen.point))):return False
    if seen.action=='confirm':
        from vision import StoryConfirmation
        if not isinstance(seen,StoryConfirmation) or reader is None or down(hotkey_vk()):return False
        fresh=reader.scan(layout.frame(raw),cfg,pending=True)
        if not seen.same_dialog(fresh):return False
    if seen.point:
        x,y=(n//2 for n in seen.point)
        roi=(slice(max(0,y-9),y+10),slice(max(0,x-17),x+18))
        if not current[roi].size or max(cv2.mean(cv2.absdiff(current[roi],previous[roi])))>35:return False
    return True


HOTEL_ACTION_TTL=.4
# Refresh early on a door approach or an existing stay. The outer deadline
# still discards stalled recognition, including a slow verification pass.
HOTEL_NAV_REFRESH=.15
SETUP_WAIT=35.
SETUP_WAIT_MESSAGE='未能识别简化模式设置页，已暂停 · 请停在大世界、菜单或战斗设置页后重试'


def same_grapple_view(current,target,point,reader):
    if reader is None or not target or not point:return False
    hook=grapple_prompt(current,cv2.cvtColor(current,cv2.COLOR_BGR2GRAY),target,reader)
    return bool(hook and all(abs(a*2-b)<=24 for a,b in zip(hook,point)))


def same_door_view(previous,current,reader=None,route=None):
    """Verify the objective and scene, or reacquire the same labelled walk."""
    if previous.shape!=current.shape:return False
    # Idle animations can cover the middle of the view. Check the objective
    # and floor, both sides of the room, then the overall camera movement.
    g=cv2.cvtColor(current,cv2.COLOR_BGR2GRAY)
    from hotel import door_objective,timed_battle
    from hotel_route import floor_number
    # The clock may appear before the door HUD has faded out.
    if timed_battle(g):return False
    stage=room(g)
    if stage!='doors':
        shop_exit=stage=='buy' and route and route.vendor
        if ((stage not in ('','lobby','approach') and not shop_exit) or not reader
                or not door_objective(reader,current,g)):return False
        # Reacquire the floor if only text proves a partially covered HUD.
        if (route and route.confirmed_room and
                floor_number(g,current,reader,with_total=True)!=route.confirmed_room):return False
    old=cv2.cvtColor(previous,cv2.COLOR_BGR2GRAY)
    searching=route and route.background and route.pending in ('search','reframe','reframe_back')
    delta=(scenery_delta if searching else cv2.absdiff)(old,g)
    if searching:
        # Lighting may affect the room without touching the fixed HUD.
        hud=cv2.absdiff(old[:222,:220],g[:222,:220])
        if hud.mean()<delta[:222,:220].mean():delta[:222,:220]=hud
    scene=delta[16:470,24:1256].mean()
    stable=(scene<5 and delta[88:222,20:220].mean()<3 and delta[196:214,48:210].mean()<3
            and delta[40:465,825:1210].mean()<4 and delta[225:440,30:275].mean()<5)
    if route:
        # A small change to the room fraction or crest can disappear into
        # the scene average. Stop a retreat if the old lane lights up again.
        stable=stable and delta[95:128,19:106].mean()<4
        if route.pending=='retreat' and route.approach_x is not None:
            x=route.approach_x
            lane=delta[12:220,max(0,x-80):x+80]
            if cv2.resize(lane,(10,13),interpolation=cv2.INTER_AREA).max()>12:return False
        if route.door_hint and route.pending==route.door_hint[0]:
            _,x,y=route.door_hint
            crest=delta[max(0,y-18):y+45,max(0,x-36):x+36]
            stable=stable and crest.size and crest.mean()<6
    if route and route.pending in ('threshold','threshold_back') and getattr(route,'leaf_hint',None) is not None:
        from hotel_gate import open_leaf_centre
        if (not route.background or stage!='doors' or not reader or not route.last
                or not route.crossing_ready(route.now) or not route.confirmed_room
                or route.last[:2] not in (('threshold','right'),('threshold','left'),('threshold_back','back'))):
            return False
        before,after=open_leaf_centre(previous),open_leaf_centre(current)
        if (before is None or after is None or abs(before-route.leaf_hint)>8 or abs(before-after)>24
                or abs(after-525)<=95 or (before-525)*(after-525)<=0):
            return False
        if route.pending=='threshold' and route.last[1]!=('right' if after>525 else 'left'):
            return False
        # The brass glare animates behind the HUD. Verify both fractions
        # directly while retaining the stability checks outside that strip.
        if (scene>=5 or delta[40:465,825:1210].mean()>=4 or delta[225:440,30:275].mean()>=5
                or delta[196:214,48:210].mean()>=3 or delta[88:222,20:220].mean()>=3):
            return False
        return (floor_number(old,previous,reader,with_total=True)==route.confirmed_room
                and floor_number(g,current,reader,with_total=True)==route.confirmed_room)
    if route and route.pending=='cross' and getattr(route,'silver_until',0):
        from hotel_route import silver_shop_centre
        # The silver shop exit is verified by its own complete arch on both
        # fresh frames, not by the full-scene average that animated mist or
        # the moving avatar can spoil in background mode.
        if (not route.background or route.vendor
                or route.confirmed_room not in ((4,12),(10,12))
                or route._room()!=route.confirmed_room
                or not route.last or route.last[:2]!=('cross','walk')
                or reader is None or not 0<=route.now<=route.silver_until
                or stage!='doors' or room(old)!='doors'
                or timed_battle(old) or scene>=18):
            return False
        before,after=silver_shop_centre(previous),silver_shop_centre(current)
        if not (before and after and abs(before-after)<=24):
            return False
        if previous is current or not cv2.absdiff(previous,current).any():
            return False
        try:
            before_room=floor_number(old,previous,reader,with_total=True)
            after_room=floor_number(g,current,reader,with_total=True)
        except AttributeError:
            return False
        return bool(before_room==after_room==route.confirmed_room)
    if route and route.pending=='silver_align':
        from hotel_route import silver_shop_edge
        # A moving silver veil shines through the left HUD. Re-read both
        # room fractions and the jamb itself before a bounded correction.
        if (not route.background or route.confirmed_room not in ((4,12),(10,12))
                or not route.last or route.last[:2]!=('silver_align','left')
                or reader is None or scene>=18 or delta[40:465,825:1210].mean()>=4):
            return False
        before,after=silver_shop_edge(previous),silver_shop_edge(current)
        return bool(before and after and abs(before-after)<=16
                    and floor_number(old,previous,reader,with_total=True)==route.confirmed_room
                    and floor_number(g,current,reader,with_total=True)==route.confirmed_room)
    if route and route.pending=='event':
        # Only a currently confirmed solo event on the short route. A
        # motionless wall must never substitute for the 6/8 HUD and sign.
        if stage!='doors' or reader is None or scene>=18 or not route.door_hint:return False
        if stable:return route.sole_event_door(route.door_hint,current,g,reader)
        return (route.confirm_walk(current,g,reader) or route.confirm_turn(current,g,reader)
                or route.confirm_event_shift(current,g,reader))
    if stable:return True
    if (route and stage=='doors' and route.pending=='final' and scene<8
            and reader is not None and room(old)=='doors' and not timed_battle(old)
            and route.last and route.last[1] in ('left','right')
            and delta[196:214,48:210].mean()<3 and delta[95:128,19:106].mean()<9):
        return bool(route.confirmed_room==floor_number(old,previous,reader,with_total=True)
                    and route.confirm_final_shift(current,g,reader))
    # After a measured approach allow a small back-off through peripheral
    # idle motion only when a fresh read still proves this exact room. The
    # lane check above also applies when the surrounding view is unstable.
    if (route and stage=='doors' and scene<18 and reader is not None
            and route.pending=='retreat' and route.last and route.last[0]=='retreat'
            and route.last[1] in ('back','left','right') and route.walk_at is not None
            and route.confirmed_room and route.confirmed_room==route._room()
            and delta[88:222,20:220].mean()<3):
        fraction=delta[95:128,19:106]
        if fraction.mean()>=4:
            # An animated doorway can shine through the translucent counter.
            # Only back off if both complete fractions agree and the white
            # strokes stay fixed. Never extend this to crossing or turning.
            before=old[95:128,19:106]>210
            after=g[95:128,19:106]>210
            if (not route.background or route.last[1]!='back' or fraction.mean()>=9
                    or delta[196:214,48:210].mean()>=3 or before.sum()<24
                    or (before!=after).sum()>3 or room(old)!='doors'
                    or timed_battle(old) or floor_number(old,previous,reader,with_total=True)!=route.confirmed_room):
                return False
        return floor_number(g,current,reader,with_total=True)==route.confirmed_room
    # Any other drift requires reacquiring the labelled walk.
    return bool(route and stage=='doors' and scene<18
                and route.confirm_walk(current,g,reader))


class StayWords:
    """Reuse only identical OCR crops within one background renewal click."""
    def __init__(self,reader):
        self.reader=reader
        self.cache={}

    def words(self,img,x,y,r,b,threshold=.83,scale=1.):
        key=x,y,r,b,threshold,scale
        crop=img[y:b,x:r]
        hit=self.cache.get(key)
        if hit is None or cv2.norm(crop,hit[0],cv2.NORM_INF)!=0:
            rows=self.reader.words(img,*key)
            self.cache[key]=crop.copy(),rows
            return rows
        return hit[1]


class HotelNavigation:
    """Only a recent navigation observation may be revalidated, never a payment."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.skips=0
        self.reported=-100.

    @staticmethod
    def recheck(grab,verify,limit,*,refresh_at=HOTEL_ACTION_TTL):
        img=grab()
        at=CLOCK()
        if img is None or not verify(img):return None,'target_changed'
        elapsed=CLOCK()-at
        if elapsed>=limit:return None,'stale_frame'
        if elapsed>=refresh_at:
            # OCR itself can be slow. Require another visually unchanged
            # frame, including small local changes such as a replaced button.
            latest=grab()
            at=CLOCK()
            if latest is None or img.shape!=latest.shape:return None,'target_changed'
            delta=cv2.absdiff(img,latest)
            if cv2.resize(delta,(64,36),interpolation=cv2.INTER_AREA).max()>12:
                return None,'target_changed'
        return at,''

    def skipped(self,worker,seen,age,limit,bg,reason,*,recognition=None,**link):
        door=seen.action in MOVES or seen.action=='F'
        self.skips+=1
        ms=round(age*1000)
        first=round(recognition*1000) if recognition is not None else ms
        worker.journal.add('hotel_move_skipped' if door else 'hotel_entry_skipped',
                           label=seen.label,move=seen.action,reason=reason,age_ms=ms,recognition_ms=first,
                           limit_ms=round(limit*1000),background=bool(bg),consecutive=self.skips,**link)
        now=CLOCK()
        if self.skips not in (1,3) and now-self.reported<10:return
        self.reported=now
        action='未发送移动' if door else '未点击'
        target=seen.label.removeprefix(HOTEL_PREFIX)
        if door:target=f'选门（{target}）'
        why='画面超时' if reason=='stale_frame' else '新画面未通过复核'
        count=f'连续 {self.skips} 次' if self.skips>1 else ''
        extra=f'，含复核共 {ms} 毫秒' if ms>first else ''
        note=f'旅馆 · {target}识别耗时 {first} 毫秒{extra}，{why}，{count}{action}，正在重试'
        worker.status.emit(note)
        worker.event.emit(note)


def hotel_door_run(pending,point,*,recover=False,after_detour=False,background=False):
    """Sprint once a labelled door is aligned or its crossing committed."""
    if recover:return False
    # A lateral tap can move a near crest from 514 to 658 on the 1280
    # view. Walking a short step lets us remeasure before we hit the open
    # leaf. Keep the normal sprint for aligned doors and committed crossings.
    if (background and pending in ('normal','hard') and point
            and 200<=point[1]<390 and point[0]>=1240):
        return False
    # A right detour round the healing table leaves the door to the
    # left. Walk clear of the table, then reacquire before sprinting.
    if (after_detour and pending in ('normal','hard') and point
            and 330<=point[1]<420 and point[0]<1060):
        return False
    return bool((point and pending in ('normal','hard','final','supply','event'))
                or pending in ('leaf_walk','cross'))


def owned_sprint_room(hotel,ledger):
    s=hotel.sprint
    return (s.phase=='room' and s.owned and not s.post and not s.pending
            and s.awaiting is None and not hotel.recovery.phase and not hotel.checkout.phase
            and not hotel.recovery.halted and not hotel.checkout.halted and not hotel.entry.halted
            and not hotel.chest.phase and not hotel.reward_page and not hotel.manual_finish
            and hotel.bill is None and (ledger is None or ledger.pending is None))


def same_door_step(hotel,ledger,h,layout,stamp):
    r=hotel.route
    room=r.confirmed_room
    return (owned_sprint_room(hotel,ledger) and hotel.sprint.context and not hotel.sprint.halted
            and room and r.room_probe==(room,stamp) and r.observed_floor==room[0]
            and r.pending and r.scene is not None
            and r.view_key==(True,(layout.width,layout.height),h)
            and w.GetClientRect(h)==(0,0,layout.width,layout.height)
            and w.GetForegroundWindow()!=h and not down(hotkey_vk()) and not read_only(h))


class Worker(QObject):
    status=Signal(str)
    mode_warning=Signal(str)
    event=Signal(str)
    preview=Signal(object)
    objective=Signal(str)
    hotel_retry=Signal(object)
    ocr_text=Signal(str)
    halted=Signal(str)
    portrait=Signal(object)
    inventory=Signal(object)
    game_goals=Signal(object)
    weekly_quota=Signal(object)
    hotel_receipt=Signal(object)
    template_frame=Signal(object)

    def __init__(self):
        super().__init__()
        self.cfg=self.edition_config(DEFAULTS)
        self.live=False
        self.preparing=False
        self.checked=None
        self.combat_paused=False
        self.attack=BasicAttack()
        # Keep several minutes of skill, defense and switch evidence even
        # when a fast rotation produces multiple events per input.
        self.journal=Journal(limit=2400)
        self.clips=IncidentBuffer()
        self.health=CombatHealth(self.journal,self.clips,self.event.emit)
        self.task_trace=TaskTrace()
        self.version=0
        self.run_target=None
        self.run_hotel=None
        self.exit=threading.Event()
        self.probe=False
        self.inventory_scanning=False
        self.goal_scanning=False
        self.inventory_items=()
        self.inventory_version=0
        self.ledger=None
        self.hotel_chest=Chest()
        self.hotel_config_dir=None
        self.hotel_checkout=Checkout()
        self.hotel_rounds_done=0
        self.room_timer=None
        self.retry_budget=resilience.RetryBudget()
        self.pauses=resilience.PauseBackoff()
        self.thread=threading.Thread(target=self.run,name='SilverPalace',daemon=True)

    def edition_config(self,cfg):
        return dict(cfg)

    def same_target(self,h):
        current=self.run_target
        return current is None or (
            current[0]==h and is_game(h,return_identity=True)==current[1])

    def halt_hotel_bill(self,error,version):
        if version!=self.version:return
        self.attack.end_battle()
        self.live=self.preparing=False
        self.halted.emit('希尔伯特旅馆 · 已暂停 · '+str(error))

    def retry_pause(self,version,key,reason):
        """The task remains active. A stop request or configuration change cancels the wait."""
        def active():
            return version==self.version and (self.live or self.preparing) and not self.exit.is_set()
        if not active():return False
        self.attack.end_battle()
        delay=self.pauses.next(key,task='hotel' if self.cfg.get('hotel') else 'worker')
        label='希尔伯特旅馆' if self.cfg.get('hotel') else '助手'
        message=self.pauses.describe(label,delay,str(reason)[:150])
        self.journal.add('retry_pause',reason=str(key)[:52],seconds=delay,retry=self.pauses.count)
        self.event.emit(message)
        self.status.emit(message)
        for tick in range(round(delay*10),0,-1):
            if not active() or self.exit.wait(.1):
                self.pauses.interrupt()
                return False
            if tick>1 and tick%10==1:
                self.status.emit(f'{label} · {tick//10} 秒后重新识别，{hotkey_name()} 停止')
        if not active():
            self.pauses.interrupt()
            return False
        self.pauses.recheck()
        self.event.emit(label+' · 自动继续，重新识别当前画面')
        return True

    def pause_hotel(self,version,key,reason,hotel,ledger,h):
        # Only an observation of the active game may renew the queue's
        # watchdog. A broken capture loop cannot masquerade as progress.
        if (ledger is not None and ledger is self.ledger and version==self.version
                and self.live and self.run_hotel is hotel and self.run_target
                and hotel.bill is None and ledger.pending is None and self.same_target(h)):
            self.hotel_retry.emit((version,ledger,self.run_target,CLOCK()))
        return self.retry_pause(version,key,reason)

    def configure(self,cfg,live,prepare=False):
        # Keep a verified window across pauses inside a run. A fresh
        # game window, disabling combat or a new setup request invalidates it.
        paused_hotel=self.cfg.get('hotel')
        if cfg.get('hotel'):
            cfg=dict(cfg,assume_combat=False)
            cfg.pop('team_rotation',None)
            if cfg.get('hotel_mode','full')!='full':
                cfg.update(hotel_claim=False,hotel_budget=0,hotel_double=False)
        prepare=prepare and not cfg.get('assume_combat',False)
        if not cfg.get('auto_combat') or prepare or (self.live and not live and not paused_hotel):
            self.checked=None
        if not (self.live or self.preparing) or not (live or prepare):
            self.run_target=None
        self.run_hotel=None
        self.live=False
        self.preparing=False
        self.version+=1
        self.pauses.reset()
        self.retry_budget.reset()
        self.attack.release()
        # A capture retry during checkout must not treat the difficulty
        # screen as a fresh registration. Reset only for a new hotel task.
        if cfg.get('hotel') and not paused_hotel:
            self.hotel_checkout=Checkout()
            self.hotel_rounds_done=0
        self.cfg=self.edition_config(cfg)
        self.clips.enable(cfg.get('combat_replay',False))
        self.live=live
        self.preparing=prepare and not live and cfg.get('auto_combat',False)
        self.journal.add('configure',live=bool(live),preparing=bool(self.preparing),
                         background=bool(cfg.get('background')),
                         auto_combat=bool(cfg.get('auto_combat')),assume_combat=bool(cfg.get('assume_combat')))
        if not (live or self.preparing) or not cfg.get('auto_combat'):
            self.combat_paused=False

    @staticmethod
    def manual_stay(cfg,ledger):
        return (ledger is None and cfg.get('hotel_manual') is True
                and all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route'))
                and cfg.get('hotel_mode','full')=='full'
                and not cfg.get('managed_task') and not cfg.get('queue_resume_stay'))

    def travel_to_hotel(self,hotel,cfg,ledger,version,h,cam,vision,picture,battle,seen):
        # Existing saves, room takeovers, queues and all in-flight checkout
        # screens stay in the hotel state machine, even after focus loss.
        check=hotel.checkout
        if check.travel_checked or not self.manual_stay(cfg,ledger):return False
        if (battle or hotel.session_seen or hotel.stage or hotel.entry.clicked or
                hotel.entry.target or hotel.entry.halted or hotel.entry.sent
                or hotel.bill is not None or hotel.reward_page or check.phase or check.halted
                or hotel.recovery.phase or seen.action):
            check.travel_checked=True
            return False
        from hotel_entry import needs_travel, travel_from_worker
        if not needs_travel(picture):return False
        if not self.live or version!=self.version or self.exit.is_set():return True
        check.travel_checked=True
        self.attack.end_battle()
        try:
            travel_from_worker(self,h,cam,vision,cfg,self.attack,version)
        except Exception as exc:
            # The route already bounded its own rechecks. Do not repeat a
            # possibly delivered transfer after a capture or target change.
            if self.live and version==self.version and not self.exit.is_set():
                self.live=False
                self.halted.emit(HOTEL_PREFIX+'前往旅馆已停止 · '+str(exc))
            logging.info('Hotel travel ended: %s',type(exc).__name__)
        return True

    def next_hotel(self,hotel,cfg,ledger,version,h):
        """Return (repeat, final message) only for verified manual checkouts."""
        total=cfg.get('hotel_loops',1)
        if (not self.manual_stay(cfg,ledger) or type(total) is not int or not 2<=total<=99
                or not cfg.get('hotel_return') or cfg.get('hotel_claim')
                or hotel.checkout is not self.hotel_checkout or not hotel.checkout.returned
                or not hotel.checkout.halted or hotel.reward_page or hotel.bill is not None
                or hotel.entry.halted or hotel.recovery.halted or hotel.sprint.halted):
            return False,''
        def active():
            return (self.live and version==self.version and not self.exit.is_set()
                    and self.ledger is None and self.run_target and self.same_target(h)
                    and not read_only(h) and not down(hotkey_vk()))
        stopped=HOTEL_PREFIX+'循环已停止，未开始下一局'
        if not active():return False,stopped
        self.hotel_rounds_done+=1
        count=f'{self.hotel_rounds_done}/{total}'
        if self.hotel_rounds_done>=total:
            return False,HOTEL_PREFIX+f'循环完成 {count} 次，已退房返回大世界'
        message=HOTEL_PREFIX+f'已退房 {count} 次，等待下一局'
        self.status.emit(message)
        self.event.emit(message)
        for _ in range(30):
            if self.exit.wait(.05) or not active():return False,stopped
        # A loop reuses the same run target and chest, including any limits.
        # Only the completed room state is discarded.
        self.hotel_checkout=Checkout()
        self.run_hotel=None
        return True,''

    def combat_focus(self,bg):
        if bg:self.attack.release()
        if not self.cfg.get('auto_combat') or not (self.live or self.preparing):return
        if self.combat_paused==bg:return
        self.combat_paused=bg
        self.event.emit('游戏已切至后台 · 自动战斗已暂停' if bg else
                        '自动战斗恢复 · 重新确认战斗画面')

    def guide_wait(self,opening,message,version,quest):
        if version!=self.version:return
        self.attack.end_battle()
        quest.interrupt()
        self.task_trace.interrupt('changed')
        self.status.emit(message)
        if opening.halted:
            self.live=self.preparing=False
            self.halted.emit(message)
        else:self.exit.wait(.18)

    def cancel_setup(self):
        self.preparing=False
        self.combat_paused=False
        self.version+=1
        self.journal.add('cancel_setup')

    def check_combat(self,setup,cam,h,bg,layout,small,version):
        def valid():
            return (version==self.version and (self.live or self.preparing) and
                    not self.exit.is_set() and self.same_target(h) and (w.GetForegroundWindow()!=h)==bg and
                    (not bg or background_combat(self.cfg)) and not read_only(h))
        if not valid():
            setup.suspend()
            return True
        if not setup.verified:
            step=setup.propose(small)
            if step is None:
                # Story/dialogue/high-priority pages take over an unfinished
                # check. Do not let the old setup deadline interrupt them.
                setup.preempt()
                return False
            step=setup.observe(small,CLOCK(),step)
        else:
            step=setup.observe(small,CLOCK())
        if step is None:
            self.status.emit('核对简化模式 · 请停在大世界、菜单或战斗设置页')
            self.exit.wait(.10)
            # Tell the loop whether this is a setup page at all. Unknown pages
            # may be story/dialogue and must keep their controls working.
            return True if not setup.verified else setup.propose(small) is not None
        if not valid():return True
        self.task_trace.setup(step.action,bg,ready=setup.ready,
                              same=bool(not setup.ready and setup.history and setup.history[-1]==step))
        if setup.ready:
            self.checked=h
            self.preparing=False
            remember_verified(self.run_target[1] if self.run_target and self.run_target[0]==h else None)
            message='已开启游戏辅助化解，简化进攻已开启 · '+('战斗时长按普攻' if self.live else f'按 {hotkey_name()} 启动助手')
            self.status.emit(message)
            self.event.emit(message)
            return True
        def refresh():
            if not valid():return False
            img=cam.grab(h)
            if Viewport.detect(img)!=layout:return False
            fresh=task_frame(layout.frame(img))
            return setup.propose(fresh)==step
        options=dict(self.cfg,prepare_combat=True,allow_covered_input=self.cfg.get('background',False))
        dispatch=background_input if bg else perform
        if not refresh():
            self.task_trace.interrupt('changed')
            return True
        attempt=InputAttempt()
        options['attempt']=attempt
        sent=dispatch(h,step.action,step.seen(),options,valid,layout)
        self.task_trace.delivered(sent,attempt)
        if sent:
            self.event.emit('自动战斗 · '+step.label)
            setup.record(step,CLOCK())
        elif attempt.pressed:
            # A focus change can occur between the down edge and the return.
            setup.mark_uncertain(step,CLOCK())
        return True

    def run(self):
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            while not self.exit.is_set():
                try:
                    self.loop()
                    break
                except Exception as e:
                    if resilience.recoverable(e,self.exit) and (self.live or self.preparing):
                        # Capture construction can fail before a controller exists.
                        self.retry_pause(self.version,resilience.failure_site(e),resilience.failure_reason(e))
                        continue
                    logging.exception("Capture thread failed; retrying in 5s")
                    if not self.retry_budget.fail(e):
                        self.live=False
                        self.preparing=False
                        msg=resilience.retry_exhausted_message('助手',self.retry_budget.max_attempts,e)
                        logging.error('%s；同一位置连续 %d 次',msg,self.retry_budget.same_site)
                        self.event.emit(msg)
                        self.status.emit(msg)
                        self.halted.emit(msg)
                        break
                    msg=resilience.retry_message(e,'助手')
                    self.event.emit(msg)
                    self.status.emit(msg)
                    if self.exit.wait(resilience.RETRY_DELAY):break
                    self.version+=1
                    self.event.emit('已等待 5 秒，自动继续任务')
        finally:
            pythoncom.CoUninitialize()

    def loop(self):
        cam=Capture()
        health=self.health
        # A supervised run can select a larger journal before starting.
        # Keep input_seq and the feedback in the same sequence space.
        health.journal=self.journal
        guard=Guard()
        priority=PriorityFrame(CLOCK)
        scan_started=None
        attack=self.attack
        director=None
        setup=Setup()
        quest=Quest()
        prev_task=None
        h=0
        last=-1
        gate=Gate()
        vision=None
        idle_since=None
        update=0
        last_bg=None
        previous_layout=None
        setup_wait=None
        last_state=None
        frame_log=FrameLog()
        ui=HotelTrace()
        tasks=self.task_trace
        combat_move=VisualTrace()
        resources=MemorySpan('worker')
        try:
            while not self.exit.wait(priority.delay(scan_started,.025)):
                scan_started=None
                if not self.live and not self.preparing and not self.probe :
                    priority.queued=priority.last_hud=None
                    priority.close()
                    combat_move.finish('stopped')
                    ui.interrupt('stopped')
                    tasks.interrupt('stopped')
                    if health.last is not None:health.pause('已暂停')
                    if director:director.reset()
                    attack.release()
                    cam.close()
                    resources.close()
                    if vision is not None:
                        if idle_since is None:idle_since=time.monotonic()
                        elif time.monotonic()-idle_since>=20:vision=None
                    memory_samples.idle()
                    self.exit.wait(.09)
                    continue
                idle_since=None
                version=self.version
                cfg=self.cfg
                if not resources.number or version!=last:resources.begin(cfg=cfg,probe=bool(self.probe))
                room_timer=self.room_timer
                probe=self.probe
                if probe=='inventory_scan':stock={}
                goal_scan=None
                quota=None
                ledger=self.ledger if cfg.get('hotel') and self.live and not probe else None
                self.probe=False
                if version!=last:
                    priority.queued=priority.last_hud=None
                    combat_move.finish('interrupted')
                    ui.interrupt()
                    tasks.interrupt()
                    health.pause('等待战斗')
                    if director:director.reset()
                    director=None
                    if (cfg.get('team_rotation') and cfg.get('auto_combat') and cfg.get('assume_combat')
                            and not cfg.get('hotel')
                            and not cfg.get('managed_task')):
                        from rotation_driver import Director
                        director=Director(cfg['team_rotation'],self.journal,self.event.emit)
                    guard.upper_ray=guard.repeat_prompts=bool(director)
                    setup_suspended=False
                    simple_watch=SimpleModeWatch()
                    attack.release()
                    setup=Setup()
                    setup_wait=None
                    last_state=None
                    last_door_report=None
                    door_nav=HotelNavigation()
                    entry_nav=HotelNavigation()
                    last_hold_report=-100.
                    last_resume_report=-100.
                    resume_defense=None
                    last=version
                    gate=Gate()
                    opening=onboarding.OpeningGuide()
                    guard.reset()
                    quest=Quest()
                    explore=ExploreAssist()
                    last_explore_ocr=0.
                    # Construct only for a new task. Even a temporary Hotel
                    # invalidates an active sprint on the shared Checkout.
                    if cfg.get('hotel') and self.run_hotel is not None:
                        hotel=self.run_hotel
                        hotel.interrupt()
                    else:
                        hotel=Hotel(self.hotel_chest,self.hotel_checkout)
                        if cfg.get('hotel') and version==self.version:self.run_hotel=hotel
                    prev_task=None
                attempt=None
                try:
                    # A minimized game may stop rendering. Keep the verified window
                    # for restoration but release input and discard all pending cues.
                    if director and probe:director.interrupt(CLOCK())
                    if h and w.IsWindow(h) and w.IsIconic(h):
                        combat_move.finish('unavailable')
                        ui.interrupt('unavailable')
                        tasks.interrupt('unavailable')
                        health.pause('游戏已最小化')
                        resume_defense=None
                        if director:director.reset()
                        self.combat_focus(True)
                        last_bg=True
                        guard.reset()
                        gate=Gate()
                        setup.suspend()
                        quest.interrupt()
                        hotel.interrupt()
                        cam.close()
                        setup_wait=None
                        self.status.emit('游戏已最小化 · 自动战斗已暂停')
                        self.exit.wait(.15)
                        continue
                    identity=is_game(h,return_identity=True) if h else None
                    if not identity:
                        combat_move.finish('unavailable')
                        ui.interrupt('unavailable')
                        tasks.interrupt('unavailable')
                        health.pause('等待游戏窗口')
                        resume_defense=None
                        if director:director.reset()
                        attack.release()
                        setup=Setup()
                        self.checked=None
                        setup_suspended=False
                        simple_watch=SimpleModeWatch()
                        setup_wait=None
                        h=locate()
                        identity=is_game(h,return_identity=True) if h else None
                        quest.interrupt()
                        hotel.interrupt()
                        guard.reset()
                        gate=Gate()
                        if not identity:
                            h=0
                            self.combat_focus(True)
                            cam.close()
                            self.status.emit('未找到游戏，请启动或还原白银之城，详情见「诊断」')
                            self.exit.wait(.45)
                            continue
                    if version!=self.version:continue
                    if not probe:
                        if self.run_target is None:
                            self.run_target=(h,identity)
                        elif self.run_target!=(h,identity):
                            # Do not hand a live stay, attack or remaining budget to
                            # a replacement process, even if it reused the HWND.
                            attack.end_battle()
                            ui.interrupt('changed')
                            tasks.interrupt('changed')
                            self.live=self.preparing=False
                            self.halted.emit('游戏窗口或进程已更换，已停止，请核对后重新启动任务')
                            continue
                    observing=read_only(h)
                    bg=w.GetForegroundWindow()!=h
                    bg_allowed=cfg['background'] and not observing and not probe
                    bg_combat=bg_allowed and background_combat(cfg)
                    self.combat_focus(bg and not bg_combat)
                    if bg!=last_bg:
                        priority.queued=priority.last_hud=None
                        combat_move.finish('focus_changed')
                        ui.interrupt('focus_changed')
                        tasks.interrupt('focus_changed')
                        health.pause('重新确认战斗',cut=False)
                        if director:director.interrupt(CLOCK())
                        resume_defense=None
                        if last_bg is not None and cfg.get('auto_combat') and not probe:
                            self.journal.add('combat_focus',background=bool(bg),enabled=bool(bg_combat),
                                             held=bool(attack.held or attack.posted),observing=bool(observing))
                        attack.release()
                        setup.suspend()
                        gate=Gate()
                        quest.interrupt()
                        hotel.interrupt()
                        guard.switch_focus()
                        last_bg=bg
                        setup_wait=None
                    if not probe and bg and not cfg["background"]:
                        health.pause('后台运行关闭')
                        self.status.emit("后台运行已关闭 · 切回游戏后继续")
                        gate=Gate()
                        cam.close()
                        setup_wait=None
                        self.exit.wait(.16)
                        continue
                    if probe in ('inventory_scan','game_goals'):
                        from training_inventory import probe as scan_bag
                        cam.close()
                        try:
                            if probe=='game_goals':
                                goal_scan=scan_bag(self,h,(),self.inventory_version,game_goals=True)
                            else:stock=scan_bag(self,h,self.inventory_items,self.inventory_version)
                        except RuntimeError as exc:
                            prefix='培养目标读取已停止 · ' if probe=='game_goals' else '背包扫描已停止 · '
                            self.event.emit(prefix+str(exc))
                        continue
                    if vision is None:
                        self.status.emit("正在载入中文识别模型…")
                        vision=Vision()
                    capture_start=CLOCK()
                    scope=(h,identity,version,bg)
                    queued=priority.take(scope)
                    pulse=priority.take_pulse(scope)
                    pulse_only=bool(pulse and not queued and director and director.automatic
                                    and cfg.get('auto_combat') and not probe and not observing)
                    if pulse_only:queued=pulse
                    try:
                        if queued and cfg.get('auto_combat') and not probe and not observing:
                            raw,stamp,capture_start=queued
                        else:
                            raw=cam.grab(h)
                            stamp=CLOCK()
                    except StaleFrame:
                        ui.capture_gap('stale_frame')
                        combat_move.finish('stale_frame')
                        tasks.interrupt('stale_frame')
                        health.lost_capture(CLOCK())
                        resume_defense=None
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        gate=Gate()
                        setup_wait=None
                        self.status.emit("画面暂停，等待新帧")
                        self.exit.wait(.35)
                        continue
                    except RuntimeError:
                        ui.capture_gap('unavailable')
                        combat_move.finish('unavailable')
                        tasks.interrupt('unavailable')
                        health.lost_capture(CLOCK())
                        resume_defense=None
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        cam.close()
                        gate=Gate()
                        setup_wait=None
                        self.status.emit("等待新画面 · 若游戏已最小化，请还原窗口")
                        self.exit.wait(.6)
                        continue
                    layout=Viewport.detect(raw)
                    if previous_layout is not None and previous_layout!=layout:
                        combat_move.finish('changed')
                        ui.interrupt('changed')
                        tasks.interrupt('changed')
                        health.pause('窗口尺寸变化')
                        resume_defense=None
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        gate=Gate()
                        setup.suspend()
                        quest.interrupt()
                        hotel.interrupt()
                        setup_wait=None
                    previous_layout=layout
                    strip=defense_strip(raw,layout)
                    raw=layout.frame(raw)
                    small=task_frame(raw)
                    resources.frame(clips=self.clips)
                    if probe or observing:tasks.interrupt('read_only')
                    if probe or observing:combat_move.finish('read_only')
                    else:combat_move.observe(small,stamp)
                    if probe=='weekly_quota':
                        from daily_vision import weekly_snapshot
                        first=weekly_snapshot(vision,small)
                        if first and not self.exit.wait(.14) and is_game(h) and not w.IsIconic(h):
                            try:second=cam.grab(h)
                            except RuntimeError:continue
                            if (Viewport.detect(second)==layout and
                                    weekly_snapshot(vision,task_frame(layout.frame(second)))==first):
                                quota=first
                        continue
                    if probe=='inventory':
                        from silver_match import read_inventory
                        self.inventory.emit(read_inventory(vision,small))
                        continue
                    if probe=='portrait':
                        if navigation(small)=='world' or active(small):self.portrait.emit(small.copy())
                        else:self.event.emit('请在大世界或战斗中采集角色头像')
                        continue
                    stage=recognize_entry(raw,False,vision) if probe else None
                    if probe=='template':
                        self.template_frame.emit(None if stage.kind in ('auth','saved_login','review') else small.copy())
                        continue
                    if probe=='ocr' and stage.kind in ('auth','saved_login'):
                        self.ocr_text.emit(STAGE_NAMES[stage.kind])
                    elif probe=='ocr':
                        # Explicit, one-shot OCR. Exclude the UID strip, never log the text.
                        rows=vision.words(small,0,0,1280,673,.78,1.25)
                        self.ocr_text.emit('  ·  '.join(s for s,_,_ in rows) or '当前画面未识别出文字')
                    auto=cfg.get('auto_combat',False)
                    if probe or observing or not auto:
                        health.pause('仅识别' if probe or observing else '自动战斗未开启')
                    if director:
                        director.background=bg
                        guard.audio_hint=director.audio(getattr(self,'assists',None),h,stamp)
                    battle=guard.observe(small,stamp,cfg['dodge_ms'] if cfg['dodge'] else 0,
                                         prompts_only=auto and not director,allow_hotel=auto and (not director or cfg.get('hotel',False)),
                                         strip_override=strip,background=bg and bg_allowed and cfg.get('combat_background',False),
                                         enabled=cfg)
                    defense_row=None
                    if pulse_only and guard.details:
                        guard.details['during_input']=True
                    if guard.details and not probe and not observing:
                        defense_row=guard.trace(self.journal,stamp,CLOCK(),bg,round((stamp-capture_start)*1000))
                    if battle and battle[2] in ('guard','dodge') and getattr(self,'assists',None) and not probe:
                        if not self.assists.allow(small,battle[2],cfg['guard'],cfg['dodge'],
                                                  strip_override=strip,repeat=guard.details.get('decision')=='repeat'):
                            if not observing:
                                self.journal.add('defense_skipped',move=battle[2],reason='profile_disabled',
                                                 background=bool(bg),**guard.event_link())
                            battle=(battle[0],battle[1],'')
                    if pulse_only:
                        # The frame may predate the release. It can start the
                        # ordinary dodge timer or offer a defense, never a
                        # skill, switch, prompt interaction or menu action.
                        scan_started=capture_start
                        if (not battle or battle[2] not in ('guard','dodge')
                                or not cfg.get(battle[2]) or (bg and not bg_combat)):
                            continue
                    task_seen=None
                    explore_seen=None
                    story_visible=False
                    story_active=False
                    hotel_on=cfg.get('hotel',False)
                    guided=bool((self.live or self.preparing) and not probe and not observing
                                and onboarding.enabled(cfg))
                    if guided:
                        # Opting into guidance does not authorize skipping a
                        # cutscene or fighting. The normal talk switch remains authoritative.
                        cfg=dict(cfg,skip=False,quest_fight=False)
                        if down(hotkey_vk()):
                            gate=Gate()
                            self.guide_wait(opening,f'开局引导 · 等待松开 {hotkey_name()}',version,quest)
                            continue
                        guide_scope=(h,identity,layout,cam.method,w.GetForegroundWindow(),bool(battle))
                        scope_changed=opening.bind(guide_scope)
                        if scope_changed:
                            quest.interrupt()
                            gate=Gate()
                        cursor_in_battle=bool(battle and auto and story_cursor(small))
                        if not battle or (auto and (scope_changed or cursor_in_battle or stamp<opening.until)):
                            attack.release()
                            blocked=opening.before(vision,small,stamp)
                            if blocked:
                                gate=Gate()
                                self.guide_wait(opening,blocked,version,quest)
                                continue
                            if cursor_in_battle:
                                self.guide_wait(opening,'开局引导 · 等待战斗界面恢复',version,quest)
                                continue
                        elif not auto:
                            self.guide_wait(opening,'开局引导 · 等待手动结束战斗',version,quest)
                            continue
                    elif opening.scope is not None:
                        opening.bind(None)
                        quest.interrupt()
                        gate=Gate()
                    if bg and auto and not probe and not observing and not bg_combat:
                        health.pause('后台战斗暂停')
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        hotel.interrupt()
                        self.status.emit('自动战斗已暂停 · 等待切回游戏')
                        self.exit.wait(.14)
                        continue
                    verify=auto and h and not probe and not cfg.get('assume_combat',False)
                    cached=verify and verified_this_run(identity)
                    if verify and self.checked==h and not cached:self.checked=None
                    if cached and self.checked!=h:
                        self.checked=h
                        self.preparing=False
                        self.journal.add('setup_cached')
                        message='本次运行已核对简化模式，跳过重复检测 · '+('战斗时长按普攻' if self.live else f'按 {hotkey_name()} 启动助手')
                        self.status.emit(message)
                        self.event.emit(message)
                    need_setup=verify and not setup_suspended and (self.preparing or self.checked!=h)
                    setup_deferred=False
                    if not need_setup:setup_wait=None
                    if need_setup and hotel_on and small is not None:
                        # A desk or a room has no access to the world settings menu.
                        # Do not mark this takeover as a successful settings check.
                        from hotel_entry import at_desk
                        from hotel import score as hotel_score
                        takeover_gray=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
                        header=None
                        try:header_rows=vision.words(small,10,60,250,235,.72,2.)
                        except Exception:header_rows=None
                        if isinstance(header_rows,list):
                            keys=set()
                            for text,_,_ in header_rows:
                                match=re.fullmatch(r'([1-9][0-9]?)/(8|12)',text)
                                if match:header=(int(match[1]),int(match[2]))
                                for key in ('难度','层级','进度','一扇门','下一房间'):
                                    if key in text:keys.add(key)
                            if len(keys)<2:header=None
                        readable_room=room(takeover_gray)
                        desk_now=not setup.history and at_desk(small,vision)
                        mid_stay=(header is not None
                                  or (hotel_score(takeover_gray,'progress')>.72
                                      and max(hotel_score(takeover_gray,'exit'),
                                              hotel_score(takeover_gray,'level'),
                                              hotel_score(takeover_gray,'doors'))>.60))
                        if (not (battle or readable_room or desk_now or mid_stay)
                                and not setup.history and cfg.get('hotel_route') and cfg.get('hotel_start')):
                            header=hotel.phone.takeover_room(small,takeover_gray,vision)
                            mid_stay=header is not None
                        if battle or readable_room or desk_now or mid_stay:
                            setup_suspended=True
                            need_setup=False
                            setup_wait=None
                            setup.suspend()
                            if mid_stay and not battle and not readable_room and not desk_now:
                                # A doorway close-up can keep every HUD template
                                # below threshold, so the readable-stage branch
                                # never marks the stay. Seed it here: the entry
                                # observer must not mistake the room header for
                                # the desk, and the idle watchdog needs a floor
                                # before it may use the pause page.
                                hotel.session_seen=True
                                hotel.nav_active_at=CLOCK()
                                hotel.dark_since=None
                                if header:
                                    hotel.route.confirmed_room=header
                                    hotel.recovery.total_rooms=header[1]
                            self.event.emit('旅馆 · 中途接手，战斗中仅提醒简化模式状态')
                    if need_setup:
                        attack.release()
                        if observing:
                            raise RuntimeError(PERMISSION)
                        if battle:
                            self.status.emit('等待退出战斗后核对简化模式')
                            self.exit.wait(.18)
                            continue
                        if self.check_combat(setup,cam,h,bg,layout,small,version):
                            setup_wait=None
                            continue
                        # No setup page is visible. Story/dialogue controls must
                        # not be blocked while the settings check is waiting for
                        # the world menu to return.
                        if setup_wait is None:setup_wait=stamp
                        if not (cfg.get('talk') or cfg.get('skip')):
                            if CLOCK()-setup_wait>=SETUP_WAIT:
                                raise RuntimeError(SETUP_WAIT_MESSAGE)
                            continue
                        setup_deferred=True
                    allowed=lambda: (not observing and (self.live or setup_deferred and self.preparing) and version==self.version
                                     and (ledger is None or ledger is self.ledger) and not self.exit.is_set()
                                     and self.same_target(h))
                    if director and not probe:
                        keep_scanning=not observing and (not bg or bg_combat)
                        if (keep_scanning and (director.automatic or cfg.get('guard') or cfg.get('dodge'))
                                and priority.track(stamp,bool(battle))):
                            scan_started=capture_start
                        if not battle:director.interrupt(stamp,lost=True)
                        elif hasattr(director.rotation,'hud_returned'):director.rotation.hud_returned(stamp)
                        if (not battle and director.automatic and keep_scanning and not guard.pending
                                and priority.reacquiring(stamp)):
                            # No attacks on a missing HUD. Avoid blocking the next defense
                            # frame with full-screen dialogue OCR while a skill obscures it.
                            scan_started=capture_start
                            health.pause('等待战斗画面',cut=False)
                            resume_defense=None
                            attack.release()
                            gate=Gate()
                            continue
                        if not battle and guard.pending:
                            health.pause('等待战斗画面',cut=False)
                            attack.release()
                            self.exit.wait(.012)
                            continue
                    basic=bool(auto and (not bg or bg_combat) and battle)
                    if not basic and health.last is not None:
                        health.pause('等待战斗画面')
                        resume_defense=None
                    room_stage=room(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)) if auto and not battle else ''
                    if not battle and attack.locked and not guided:
                        state=navigation(small)
                        if hotel_on and room_stage in ('lobby','doors') and hotel.battle_obscured(stamp):
                            attack.release()
                        elif state=='world' or (room_stage and room_stage!='lobby') or weekly_complete(small):
                            attack.end_battle()
                        elif (auto and not director and not state and not probe and not observing and CLOCK()-stamp<.16
                              and not combat_menu_visible(small) and attack.sustain(h,bg,allowed,layout,cfg)):
                            continue
                    if not basic or observing or probe:attack.release()
                    # Deferring the settings check for dialogue never starts a
                    # tracked-objective movement while the assistant is paused.
                    quest_on=cfg.get('quest',False) and not hotel_on and not (setup_deferred and not self.live)
                    controller=quest
                    if probe and stage.kind in STAGE_NAMES:
                        seen=Seen(STAGE_NAMES[stage.kind],point=tuple(2*n for n in stage.point))
                    elif hotel_on:
                        controller=hotel
                        hotel.route.background=bg
                        hotel.route.client_size=(layout.width,layout.height)
                        hotel.route.window=h
                        backend='PostMessage' if bg else 'SendInput'
                        hotel.route.motion.configure(self.hotel_config_dir,window=h,
                                                     profile=f'{cam.method}-{backend}',fov_deg=None)
                        picture=small if raw.shape[1]>=1280 else None
                        options=hotel.budget_config(cfg,ledger) if ledger is not None else cfg
                        options=hotel.settings(options)
                        previous_receipt=hotel.sprint.meter.receipt
                        hotel.external_slow=(max(0.,stamp-hotel.last_frame)
                                             if isinstance(getattr(hotel,'last_frame',None),(int,float))
                                             and hotel.last_frame>0 else 0.)
                        hotel.foreground=not bg
                        with hotel_observation() as evidence:
                            seen=task_seen=hotel.observe(picture,battle,vision,options,stamp)
                        if (not probe and not observing and self.live and allowed()
                                and cfg.get('hotel_manual')
                                and self.travel_to_hotel(hotel,cfg,ledger,version,h,cam,vision,
                                                         picture,battle,seen)):
                            ui.interrupt('travel')
                            continue
                        receipt=hotel.sprint.meter.receipt
                        receipt_id=ui.observe(hotel,seen,bg,stamp,evidence,frame=picture,
                                              doors=hotel.stage in ('doors','shop_exit'),battle=bool(battle),
                                              receipt=receipt if receipt is not previous_receipt else None)
                        if receipt is not None and receipt is not previous_receipt and allowed():
                            self.journal.add('hotel_receipt',mode=receipt.mode,background=bool(bg),
                                             display=receipt.display,round=receipt.number,
                                             previous=receipt.before,current=receipt.after,cap=receipt.cap,
                                             seconds=receipt.elapsed_ms/1000,energy_reserved=hotel.chest.spent,
                                             start_energy=receipt.start_energy,end_energy=receipt.end_energy,
                                             recoveries=receipt.recoveries,unstuck_attempts=receipt.unstuck_attempts,
                                             **({'op_id':receipt_id} if receipt_id else {}))
                            self.hotel_receipt.emit(receipt)
                            self.event.emit(f'希尔伯特旅馆 · 速刷第 {receipt.number} 局 · 周功绩 {receipt.after}/{receipt.cap}'
                                            f' · 本局 +{receipt.gained} · {receipt.elapsed_ms/1000:.0f} 秒'
                                            f' · {receipt.balance_label} · {receipt.recovery_label}')
                        if room_timer is not None and allowed():
                            try:room_timer.sample(hotel,picture,battle,vision,stamp)
                            except Exception:
                                logging.exception('旅馆房间计时暂停')
                                if self.room_timer is room_timer:self.room_timer=None
                        if ledger is not None and allowed():
                            try:hotel.sync_ledger(ledger,seen)
                            except RuntimeError as exc:
                                self.halt_hotel_bill(exc,version)
                                continue
                        stop_hotel=(hotel.reward_page or hotel.entry.halted or hotel.checkout.halted
                                    or hotel.recovery.halted or hotel.sprint.halted)
                        # A room timer may expire while a verified fight is
                        # still active. Never relax a save or checkout conflict.
                        room_timeout=(hotel.sprint.retry_kind=='sprint_timeout'
                                      and owned_sprint_room(hotel,ledger))
                        retry=hotel.retry_reason(seen,stamp) if not probe and (not battle or room_timeout) else ''
                        if retry and self.live and version==self.version:
                            ui.interrupt('retry')
                            health.pause('旅馆暂停复核')
                            guard.reset()
                            gate=Gate()
                            entry_nav.reset()
                            door_nav.reset()
                            if self.pause_hotel(version,retry,seen.label,hotel,ledger,h):
                                hotel.resume_stage(retry,CLOCK())
                            continue
                        if (hotel.manual_finish or stop_hotel) and self.live and version==self.version and not probe:
                            attack.end_battle()
                            repeat,message=self.next_hotel(hotel,cfg,ledger,version,h)
                            if repeat:
                                last=-1
                                continue
                            if version!=self.version or not self.live or self.exit.is_set():continue
                            self.live=False
                            self.halted.emit(message or (seen.label if stop_hotel or hotel.stage=='finish'
                                                else '希尔伯特旅馆已到退房页，任务结束，请手动结算'))
                            continue
                        # Guard already proves a live battle; the hotel count and
                        # boss-health OCR only enrich its label. Do not make the
                        # held attack depend on that OCR: when a later fight's count
                        # or HP was not recognised, seen.action stayed empty and
                        # only guard/dodge prompts were handled. Keep holding while
                        # the battle is live, and stop only when the count is
                        # confirmed complete or the room proof has been lost.
                        # Release our hold before a verified combat strafe and
                        # dispatch it through the usual short-lived action gate.
                        basic=basic and not (hotel.attack_blocked or seen.action in ('left','right')
                                             or '已完成' in seen.label
                                             or '请先显示旅馆房间进度' in seen.label)
                        if not basic:
                            if health.last is not None:health.pause('旅馆战斗暂停')
                            resume_defense=None
                            if director:director.interrupt(stamp,lost=True)
                            attack.release()
                    elif auto and room_stage in ('cards','recast','gift','shop','doors','result'):
                        # Standalone combat does not opt in to room choices.
                        quest.interrupt()
                        gate=Gate()
                        seen=Seen('旅馆 · '+HOTEL_MENU[room_stage]+' · 请手动操作或运行「希尔伯特旅馆」')
                    elif auto and battle:
                        title,point,react=battle
                        quest.interrupt()
                        normal=(('自动循环（测试） · '+director.name if director.verified is not None
                                 else '自动循环（测试） · 等待匹配队伍') if director else '简化模式 · 长按普攻')
                        seen=Seen(normal if title=='战斗中' else title,
                                  react if react and cfg.get(react) else '',point)
                    elif battle:
                        title,point,react=battle
                        seen=Seen(title,react if react and cfg[react] else '',point)
                        quest.last=None
                        quest.scene='战斗中 · 暂停寻路'
                        if quest_on and cfg['quest_fight'] and title=='战斗中':
                            task_seen=quest.combat(small,vision,stamp)
                            if task_seen:seen=task_seen
                    else:
                        quest.goal=''
                        quest.combat_hits=0
                        quest.last_combat=-10
                        story_scope=(h,identity,layout,cam.method,w.GetForegroundWindow())
                        pending=gate.story_pending(stamp,story_scope)
                        if quest_on and not pending:
                            task_seen=quest.scan(raw,vision,cfg,stamp,bg,probe=probe)
                        if task_seen:
                            seen=task_seen
                            gate=Gate()
                        else:
                            quest.last=None
                            seen=vision.scan(raw,cfg,pending)
                            story_active=bool(seen.action or pending)
                            if seen.action:
                                story_visible=story_pointer(h,bg,small)
                                if not story_visible:
                                    seen=Seen('剧情 · 等待游戏光标出现')
                            elif (not pending and not guided and not probe and not observing
                                    and any(cfg.get(k) for k in ('auto_grapple','auto_interact','fast_travel'))
                                    and stamp-last_explore_ocr>=.45):
                                last_explore_ocr=stamp
                                explore_seen=explore_assist_seen(explore,vision,small,cfg,in_combat=bool(battle),now=stamp)
                                if explore_seen:
                                    seen=explore_seen
                                    gate=Gate()
                        if guided:
                            blocked=opening.review(vision,small,seen,quest if task_seen else None,stamp,
                                                   pending=pending)
                            if blocked:
                                gate=Gate()
                                self.guide_wait(opening,blocked,version,quest)
                                continue
                    if not probe and not observing:
                        judged=guard.details.get('decision')
                        tasks.observe(seen,bg,stamp,battle=bool(battle),quest=quest if quest_on else None,
                                      cue=guard.prompt if judged in ('first','repeat','latched') else '',
                                      decision=judged)
                        if battle and seen.action in ('guard','dodge'):
                            repeated=judged=='repeat'
                            prior=health.pending.operation if repeated and health.pending else None
                            tasks.choose(seen.action,bg,stamp,repeat=repeated,
                                         retry_of=prior.op_id if prior else None,
                                         evidence=defense_row,
                                         score=guard.details.get('caption'),prompt=judged in ('first','repeat'))
                    warning=''
                    if seen.action=='confirm' and gate.confirmed is not None and stamp<gate.retry_at:
                        seconds=max(1,int(gate.retry_at-stamp+.99))
                        warning=f'跳过剧情 · {seconds} 秒后重新核对原确认框'
                    if basic and not director and (hotel_on or not cfg.get('assume_combat')) and not probe and not observing:
                        notify=simple_watch.observe(small,stamp)
                        if simple_watch.warned:
                            warning=('旅馆' if hotel_on else '自动战斗')+' · 疑似未开启简化模式，请在游戏战斗设置中开启'
                            if notify:
                                # Stay in the current fight. Recheck at the next safe launch.
                                forget_verified(identity)
                                self.checked=None
                                setup_suspended=True
                                self.event.emit(warning)
                                self.mode_warning.emit(warning)
                    display_label=(hotel.recovery.pause_message
                                   if hotel_on and seen.label==PAUSE_LABEL else seen.label)
                    if hotel_on or quest_on:
                        if hotel_on:
                            current=display_label.split(' · 普攻')[0]
                        elif quest_on:
                            current=quest.scene or '等待任务追踪栏'
                        if prev_task!=current:
                            self.objective.emit(current)
                            prev_task=current
                    mode=("后台" if bg else "前台")+("仅识别" if observing or probe else "运行")
                    state_key=(display_label,seen.action,tuple(seen.point))
                    log_label='跟随追踪' if quest_on and task_seen else display_label
                    if state_key!=last_state:
                        self.journal.add('state',label=log_label,action=seen.action,
                                         point=list(seen.point),background=bool(bg),
                                         observing=bool(observing or probe),**(ui.link() or tasks.link()))
                        frame_log.record('状态',mode,log_label,stamp)
                        last_state=state_key
                    self.status.emit(f"{mode} · {cam.method} · {warning or display_label} / {layout.label}")
                    if probe or stamp>=update:
                        pic=cv2.resize(raw,(640,360),interpolation=cv2.INTER_AREA)
                        redact_preview_uid(pic)
                        if seen.point and cfg.get('show_marks',True):
                            x,y=[i//4 for i in seen.point]
                            cv2.circle(pic,(x,y),12,(132,240,76),2)
                        self.preview.emit(pic)
                        update=stamp+.6
                    if probe:
                        gate=Gate()
                        ui.interrupt('read_only')
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        self.event.emit("仅识别    "+display_label)
                        continue
                    if observing:
                        gate=Gate()
                        ui.interrupt('read_only')
                        if director:director.interrupt(CLOCK())
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        if not battle:self.exit.wait(.19)
                        continue
                    # A slow first observation must survive until the second
                    # matching frame. No other click inherits this exception.
                    navigating=hotel_on and not battle and not hotel.recovery.phase
                    doors=navigating and hotel.stage in ('doors','shop_exit')
                    door_move=doors and seen.action in MOVES
                    grapple=doors and hotel.stage=='doors' and seen.action=='F' and hotel.route.pending=='grapple'
                    entry_target=hotel.entry.target if navigating and not hotel.stage else None
                    # Reading the whole desk can exceed 400 ms even when the
                    # tier button never moves. Reprove only a matching tab or
                    # registration, with the same deadline and post-wait guard.
                    entry_click=bool(entry_target and seen.action=='click'
                                     and (hotel.entry.word in ENTRY or hotel.entry.selecting_tab)
                                     and entry_target[0]==hotel.entry.word and seen.label==HOTEL_PREFIX+hotel.entry.word)
                    nav=None
                    if doors and (door_move or grapple or not seen.action):nav=door_nav
                    elif entry_click or (entry_target and not seen.action and entry_target[0] in ENTRY):
                        nav=entry_nav
                    nav_stamp=stamp
                    nav_timing={}
                    rechecked=False
                    if nav:
                        age=CLOCK()-stamp
                        renew=entry_click and hotel.entry.word=='续订客房'
                        refresh_at=HOTEL_NAV_REFRESH if (door_move and hotel.stage=='doors') or renew else HOTEL_ACTION_TTL
                        nav_timing['recognition_ms']=round(age*1000)
                        nav_limit=NAV_RECHECK_MAX
                        if age>=nav_limit:
                            if entry_target:hotel.entry.target=None
                            if seen.action or entry_target:
                                ui.cancel('stale_frame')
                                nav.skipped(self,seen,age,nav_limit,bg,'stale_frame',**ui.link())
                            continue
                        def grab_nav():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return
                            fresh=cam.grab(h)
                            if (Viewport.detect(fresh)==layout and allowed() and
                                    (w.GetForegroundWindow()!=h)==bg):return task_frame(layout.frame(fresh))
                        def verify_nav(current):
                            if grapple:return same_grapple_view(current,hotel.route.door_hint,seen.point,vision)
                            if door_move:return same_door_view(small,current,vision,hotel.route)
                            return hotel.entry.still_valid(current,entry_reader,options)
                        entry_reader=(StayWords(vision) if renew and bg and cfg.get('cursor_sync',True) else vision)
                        if seen.action and (grapple or age>=refresh_at):
                            nav_stamp,reason=nav.recheck(grab_nav,verify_nav,nav_limit,refresh_at=refresh_at)
                            if reason:
                                ui.cancel('stale_frame' if reason=='stale_frame' else 'changed')
                                nav.skipped(self,seen,CLOCK()-stamp,nav_limit,bg,reason,recognition=age,**ui.link())
                                continue
                            rechecked=True
                    card_move=(hotel_on and not battle and hotel.stage in ('cards','recast','gift')
                               and hotel.route.pending in ('card_pick','card_f','recast') and bool(seen.action))
                    if card_move:
                        def refresh_card():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            try:
                                fresh=cam.grab(h)
                                if Viewport.detect(fresh)!=layout:return False
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                return False
                            current=task_frame(layout.frame(fresh))
                            if hotel.route.pending=='recast':
                                valid=same_recast_view(small,current,vision)
                                if not valid:hotel.route.recast_view=None
                                return valid
                            return same_card_view(small,current,hotel.stage,hotel.route.pending=='card_f')
                        if CLOCK()-stamp>=.85 or not refresh_card():
                            ui.cancel('changed')
                            hotel.route.last=None
                            continue
                        if (bg or hotel.route.pending=='recast') and seen.action=='click' and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_card)
                    stable=allowed() and (w.GetForegroundWindow()!=h)==bg
                    sprint_action=bool(hotel_on and not battle and hotel.sprint.pending and seen.action)
                    if not stable or (not nav and CLOCK()-stamp>(NAV_RECHECK_MAX if sprint_action else .85)):
                        ui.cancel('stale_frame' if stable else 'focus_changed')
                        tasks.interrupt('stale_frame' if stable else 'focus_changed')
                        health.pause('等待稳定画面')
                        resume_defense=None
                        reason='窗口或前台状态变化' if not stable else '整帧门 0.85s'
                        frame_log.record('丢弃',mode,log_label,stamp,reason)
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        gate=Gate()
                        if battle:guard.unsent_prompt(seen.action)
                        guard.switch_focus()
                        quest.interrupt()
                        hotel.interrupt(slow_frame=stable and hotel_on and hotel.stage in ('doors','shop_exit','shop'))
                        setup_wait=None
                        continue
                    battle_limit=combat_frame_limit(seen.action)
                    if basic:
                        gate=Gate()
                        decision=guard.details.get('decision')
                        cue=guard.prompt if decision in ('first','repeat','latched') else ''
                        was_posted=bool(attack.posted)
                        retry_hold=False
                        if CLOCK()-stamp<battle_limit:
                            retry_hold=health.observe(small,stamp,bg,cue,decision,evidence=defense_row,
                                check_hold=bool(bg and was_posted and not attack.defend_until
                                                and not hotel_on and not director and not seen.action))
                        if CLOCK()-stamp>=battle_limit:
                            health.pause('战斗帧超时')
                            resume_defense=None
                            if director:director.interrupt(CLOCK())
                            if seen.action in ('guard','dodge'):
                                tasks.interrupt('stale_frame')
                                self.journal.add('defense_skipped',move=seen.action,reason='stale_frame',
                                                 age_ms=round((CLOCK()-stamp)*1000),background=bool(bg),**guard.event_link())
                            guard.unsent_prompt(seen.action)
                            attack.release()
                            continue
                        reacting=seen.action in ('guard','dodge')
                        retry_attack=retry_hold
                        if (hotel_on and not cue and not reacting and not attack.defend_until
                                and not health.pending and battle[0]=='战斗中'
                                and (was_posted if bg else attack.held and cfg.get('hotel_route'))
                                and hotel.retry_hold(stamp)):
                            if bg:
                                retry_attack=True
                            else:
                                # Keep target lock. Reacquire on the next fresh
                                # combat frame through BasicAttack's usual checks.
                                attack.release()
                                self.journal.add('hotel_rearm',background=False,reason='no_progress')
                                self.event.emit('希尔伯特旅馆 · 进度未变化，松开普攻并重新核对战斗画面')
                        check_cfg=dict(cfg,prompts_only=not director,allow_hotel=not director or hotel_on)
                        def recheck_attack():
                            return priority.check(cam,h,scope,layout,guard,check_cfg)
                        def sample_press():
                            priority.start_pulse(cam,h,scope,layout)
                        if director and director.control(
                                small,stamp,vision,attack,background_input if bg else perform,h,cfg,
                                lambda allowed=allowed,h=h,bg=bg,version=version: (
                                    self.version==version and allowed() and (w.GetForegroundWindow()!=h)==bg),
                                layout,guard,seen.action,
                                recheck=recheck_attack,
                                during_press=sample_press if cfg.get('guard') or cfg.get('dodge') else None):
                            health.holds.stop('interrupted')
                            continue
                        if reacting and (attack.held or was_posted) and not attack.defend_until:
                            resume_defense=(h,bg,seen.action,stamp)
                        # Don't insert a new left-down between two defensive messages.
                        # A clear cue, an actual repeat or the bounded deadline ends the wait.
                        wait_repeat=bool(bg and not reacting and health.pending and cue==health.pending.move
                                         and guard.repeat_until>stamp and stamp-health.pending.start<.45)
                        options=attack_options(cfg,guard,stamp,CLOCK,recheck_attack,reacting=reacting,
                                               waiting=wait_repeat,retry=retry_hold)
                        health.holds.before(attack,bg,stamp,retry=retry_attack,reacting=reacting,
                                            waiting=options['wait_repeat'])
                        holding=attack.update(h,bg,allowed,layout,options,retry=retry_attack,reaction=reacting)
                        health.holds.after(attack,holding,small,bg,stamp)
                        if not reacting:health.held(holding,retry_hold)
                        if holding and not reacting and resume_defense:
                            target,background,defense,paused=resume_defense
                            resume_defense=None
                            if (h,bg)==(target,background) and 0<stamp-paused<=2:
                                elapsed=round((stamp-paused)*1000)
                                self.journal.add('attack_resumed',background=bool(bg),after=defense,elapsed_ms=elapsed,
                                                 **health.holds.link())
                                if stamp-last_resume_report>=3:
                                    last_resume_report=stamp
                                    self.event.emit(('后台' if bg else '前台')+f' · 防御后已重新按下普攻 · {elapsed} ms')
                        if bg and holding and (retry_attack or not was_posted):
                            self.journal.add('background_attack',hotel=hotel_on,mode='PostMessage',**health.holds.link())
                            if hotel_on and (retry_attack or stamp-last_hold_report>=3):
                                last_hold_report=stamp
                                reason='进度未变化，已重新投递普攻' if retry_attack else '已投递后台普攻'
                                self.event.emit('希尔伯特旅馆 · '+reason+' · '+seen.label.split(' · ',1)[-1])
                        elif hotel_on and retry_attack and not holding:
                            self.event.emit('希尔伯特旅馆 · 普攻补按未发送，等待新战斗画面')
                        if not reacting:continue
                        cfg=dict(cfg,holding_attack=False)
                    if hotel_on:
                        recovering=hotel.recovery.phase or seen.label==PAUSE_LABEL
                        limit=(battle_limit if battle else NAV_RECHECK_MAX if sprint_action else
                               .8 if recovering else HOTEL_ACTION_TTL)
                        # Shop and free refresh proposals always go through
                        # a separate fresh-frame check before dispatch.
                        offer_move=not battle and ((hotel.stage=='shop' and hotel.shop_ready is not None)
                                                   or hotel.route.pending=='card_refresh')
                        # A question can take longer than the click TTL to
                        # read. Like a shop offer, revalidate its entire state
                        # after the cursor wait; never post from the first frame.
                        phone_click=(not battle and hotel.stage=='phone' and seen.action=='click'
                                     and hotel.phone.pending and hotel.phone.point==seen.point)
                        fresh=bool(card_move or offer_move or phone_click) or CLOCK()-nav_stamp<limit
                        move=seen.action if fresh else None
                        if battle and move in ('left','right'):
                            if battle[0]!='战斗中' or not cfg.get('hotel_start') or not cfg.get('hotel_route'):
                                continue
                            cfg=dict(cfg,verified_battle=True)
                        if seen.action and not fresh:
                            ui.cancel('stale_frame')
                            frame_log.record('丢弃',mode,display_label,nav_stamp,f'动作门 {limit:g}s',seen.action)
                    elif battle:
                        gate=Gate()
                        move=seen.action if CLOCK()-stamp<battle_limit else None
                    elif task_seen:
                        move=controller.choose(seen,CLOCK()) if CLOCK()-stamp<.50 else None
                        if move and guided:
                            def guide_allowed(base=allowed,scope=guide_scope):
                                return (base() and not down(hotkey_vk()) and cam.method==scope[3]
                                        and w.GetForegroundWindow()==scope[4] and not read_only(h))
                            allowed=guide_allowed
                            # Each of the two independent observations must
                            # meet the age limit. Include capture and OCR in
                            # the final check, never date it after recognition.
                            checked_at=CLOCK()
                            if checked_at-capture_start>=.50 or (guide_scope[4]!=h)!=bg or not allowed():
                                quest.interrupt()
                                continue
                            try:
                                confirmation=cam.grab(h)
                                if Viewport.detect(confirmation)!=layout:
                                    quest.interrupt()
                                    continue
                                confirmation=layout.frame(confirmation)
                                valid=onboarding.recheck_quest(confirmation,task_frame(confirmation),vision,
                                                               cfg,seen,quest.scene,checked_at,bg)
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                valid=False
                            finally:confirmation=None
                            if not valid or CLOCK()-checked_at>=.50 or not allowed():
                                quest.interrupt()
                                tasks.interrupt('changed')
                                continue
                    elif explore_seen:
                        move=seen.action if CLOCK()-stamp<.55 else None
                        if move:tasks.choose(seen.action,bg,stamp)
                    else:
                        move=gate.choose(seen,cfg,CLOCK(),cursor_visible=story_visible)
                        if move:tasks.choose(seen.action,bg,stamp)
                        story_stamp=stamp
                        if move and guided:
                            story_stamp=CLOCK()
                            if (story_stamp-capture_start>=.55 or guide_scope[:5]!=story_scope or (story_scope[4]!=h)!=bg
                                    or not allowed() or down(hotkey_vk()) or read_only(h)
                                    or cam.method!=story_scope[3] or w.GetForegroundWindow()!=story_scope[4]):
                                tasks.interrupt('changed')
                                gate.cancel_confirmation()
                                continue
                        if move and not story_recheck(cam,h,bg,layout,small,seen,reader=vision,cfg=cfg,opening=guided):
                            tasks.interrupt('changed')
                            gate.cancel_confirmation()
                            continue
                        if move=='click' or (move and guided):
                            if move=='click':cfg=dict(cfg,story_deadline=story_stamp+.55)
                            def story_allowed(base=allowed,scope=story_scope):
                                return (base() and not down(hotkey_vk()) and cam.method==scope[3]
                                        and w.GetForegroundWindow()==scope[4] and (not guided or not read_only(h)))
                            allowed=story_allowed
                            if guided and not allowed():
                                tasks.interrupt('changed')
                                gate.cancel_confirmation()
                                continue
                        if move and CLOCK()-story_stamp>.55:
                            tasks.interrupt('stale_frame')
                            # A matched but slow OCR pass is not a click.
                            # Retain only the same-dialog check for later.
                            if seen.action=='confirm' and CLOCK()-story_stamp<=.85 and allowed():
                                gate.wait_confirmation(seen,CLOCK())
                            else:gate.cancel_confirmation()
                            continue
                    if battle and not move and seen.action in ('guard','dodge'):
                        tasks.interrupt('stale_frame')
                        self.journal.add('defense_skipped',move=seen.action,reason='stale_frame',
                                         age_ms=round((CLOCK()-stamp)*1000),background=bool(bg),**guard.event_link())
                        guard.unsent_prompt(seen.action)
                    if move and task_seen and quest_on and not tasks.current:
                        tasks.choose(seen.action,bg,stamp,quest=True)
                    dispatch=background_input if bg else perform
                    if bg and move in ('attack','guard','dodge'):
                        if not (bg_allowed and battle):continue
                        cfg=dict(cfg,verified_battle=True)
                    attempt=InputAttempt()
                    if explore_seen and move:
                        attempt.before_press=lambda:recheck_exploration(
                            cam,story_scope,bg,allowed,explore,vision,cfg,seen)
                    if battle and move in ('guard','dodge'):
                        # Focus restoration can outlive the original cue.
                        attempt.on_time=lambda:0<=CLOCK()-stamp<combat_frame_limit(move)
                    covered=bool(cfg.get('background') and hotel_on and not cfg.get('hotel_claim'))
                    if door_move and hotel.route.pending=='search':
                        retry_yaw=bool(bg and hotel.stage=='doors' and hotel.route.failed_scans==1
                                       and hotel.route.confirmed_room and not hotel.route.reframes)
                        cfg=dict(cfg,hotel_search=True,hotel_search_retry=retry_yaw)
                    if bg and door_move and hotel.route.pending in ('reframe','reframe_back'):
                        cfg=dict(cfg,hotel_reframe=True)
                    if hotel_on and move=='walk':
                        # Crossing pulses get the longer hold in the foreground
                        # as well.  A close doorway must keep moving while the
                        # crest is off-screen, instead of using a short .46 s
                        # approach tap and immediately re-checking OCR.
                        crossing=hotel.route.pending in ('leaf_walk','cross')
                        # Once a verified battle door is found and aligned,
                        # run the lane and the threshold instead of tapping W,
                        # stopping and re-identifying between every pulse.
                        running=bool(door_move and hotel_door_run(
                            hotel.route.pending,seen.point,recover=hotel.route.recover_at,
                            after_detour=bg and bool(hotel.route.sidesteps),background=bg))
                        run_stop=None
                        if running:
                            def run_stop():
                                if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return True
                                try:
                                    grab=cam.grab(h)
                                    if Viewport.detect(grab)!=layout:return True
                                    view=task_frame(layout.frame(grab))
                                    gray=cv2.cvtColor(view,cv2.COLOR_BGR2GRAY)
                                except Exception:
                                    return True
                                if timed_battle(gray):return True
                                area=gray[130:540,120:1160]
                                if area.size and area.max()<=8:return True
                                return room(gray) in ('cards','result','finish','gift','souvenir',
                                                      'recast','shop','buy','card_notice')
                        cfg=dict(cfg,hotel_diagonal=bg and hotel.route.pending=='leaf_diagonal',
                                 hotel_cross=crossing,hotel_run=running,hotel_run_stop=run_stop)
                    stay=None
                    if sprint_action and move in ('click','menu'):
                        def refresh_sprint():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            checked_at=CLOCK()
                            try:
                                img=cam.grab(h)
                                if Viewport.detect(img)!=layout:return False
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                return False
                            valid=hotel.sprint.still_valid(vision,task_frame(layout.frame(img)),seen,checked_at)
                            return (valid and CLOCK()-checked_at<1.25 and CLOCK()<hotel.sprint.deadline and allowed()
                                    and (w.GetForegroundWindow()!=h)==bg)
                        if move=='click' and bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_sprint)
                        elif not refresh_sprint():
                            ui.cancel('changed')
                            continue
                        if move=='menu':cfg=dict(cfg,sprint_verified=True)
                    elif hotel_on and move=='click' and hotel.recovery.phase:
                        if hotel.recovery.last and hotel.recovery.last[0]=='renew':
                            stay=hotel.recovery.retry
                        def refresh_recovery():
                            if not allowed() or CLOCK()>=hotel.recovery.deadline:return False
                            img=cam.grab(h)
                            return (Viewport.detect(img)==layout and
                                    hotel.recovery.still_valid(vision,task_frame(layout.frame(img))))
                        if bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_recovery,card_retry=True)
                        elif not refresh_recovery():continue
                    elif hotel_on and offer_move and move in ('click','menu','F'):
                        def refresh_hotel_offer():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            checked_at=CLOCK()
                            try:
                                fresh=cam.grab(h)
                                if Viewport.detect(fresh)!=layout:return False
                                current=task_frame(layout.frame(fresh)).copy()
                                if hotel.stage=='shop':
                                    valid=hotel.shop_still_valid(current,vision,seen,cfg,checked_at)
                                else:
                                    valid=(cfg.get('hotel_free_refresh') is True and
                                           hotel.route.refresh_still_valid(small,current,vision,seen))
                                # A slow OCR response cannot authorize a
                                # changed or older frame, even at the cursor.
                                if valid and CLOCK()-checked_at>=HOTEL_ACTION_TTL:
                                    from hotel_shop import same_offer_frame, same_shop_offer
                                    offer=(hotel.shop_ready[0] if hotel.stage=='shop'
                                           and hotel.shop_ready and hotel.shop_ready[1]==seen else None)
                                    shelf=offer and offer.kind in ('buy','confirm','exit')
                                    if CLOCK()-checked_at>=(1.45 if shelf else .85) or not allowed():return False
                                    checked_at=CLOCK()
                                    last=cam.grab(h)
                                    if Viewport.detect(last)!=layout:return False
                                    latest=task_frame(layout.frame(last))
                                    valid=(same_shop_offer(current,latest,vision,offer) if shelf
                                           else same_offer_frame(current,latest))
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                return False
                            return (valid and (hotel.stage!='shop' or CLOCK()<hotel.shop_deadline)
                                    and CLOCK()-checked_at<HOTEL_ACTION_TTL and allowed()
                                    and (w.GetForegroundWindow()!=h)==bg)
                        # The background cursor may wait several seconds.
                        # Re-read after that wait, before any actual press.
                        aligned=move=='click' and cfg.get('cursor_sync',True)
                        if not (bg and aligned) and not refresh_hotel_offer():
                            ui.cancel('changed')
                            continue
                        if aligned:cfg=dict(cfg,refresh=refresh_hotel_offer)
                    elif hotel_on and move=='click' and hotel.stage=='phone':
                        def refresh_phone():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            checked_at=CLOCK()
                            try:
                                img=cam.grab(h)
                                valid=(Viewport.detect(img)==layout and
                                       hotel.phone.still_valid(task_frame(layout.frame(img)),vision))
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                return False
                            return (valid and CLOCK()-checked_at<HOTEL_ACTION_TTL and allowed()
                                    and (w.GetForegroundWindow()!=h)==bg)
                        aligned=cfg.get('cursor_sync',True)
                        if not (bg and aligned) and not refresh_phone():
                            ui.cancel('changed')
                            continue
                        if aligned:cfg=dict(cfg,refresh=refresh_phone,card_retry=True)
                    elif (hotel_on and move=='click' and hotel.entry.target and
                          seen.label==HOTEL_PREFIX+hotel.entry.word and
                          (ledger is not None or hotel.entry.word in ENTRY or hotel.entry.selecting_tab
                           or hotel.sprint.phase=='entry')):
                        if hotel.entry.word in ENTRY:stay=hotel.entry.retry
                        elif hotel.entry.selecting_tab:stay=hotel.entry.tab_retry
                        def refresh_entry():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            if entry_click:
                                checked,reason=entry_nav.recheck(grab_nav,verify_nav,nav_limit,refresh_at=refresh_at)
                                if reason:
                                    entry_nav.skipped(self,seen,CLOCK()-stamp,nav_limit,bg,reason,recognition=age)
                                    return False
                                if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                                ready_age=CLOCK()-checked
                                nav_timing['ready_age_ms']=round(ready_age*1000)
                                return ready_age<HOTEL_ACTION_TTL
                            img=cam.grab(h)
                            return (Viewport.detect(img)==layout and
                                    hotel.entry.still_valid(task_frame(layout.frame(img)),vision,options))
                        if bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_entry)
                        elif not rechecked and not refresh_entry():continue
                    if stay is not None:
                        cfg=dict(cfg,stay_click=True)
                    if hotel_on and move=='F' and hotel.route.pending=='grapple':
                        # Never reuse a hook that has disappeared or changed to an NPC prompt.
                        if not (cfg.get('hotel_grapple') and cfg.get('hotel_start') and cfg.get('hotel_route')
                                and hotel.stage=='doors' and allowed()):continue
                        if (not grapple or not rechecked or CLOCK()-nav_stamp>=HOTEL_ACTION_TTL
                                or not allowed() or (w.GetForegroundWindow()!=h)!=bg
                                or any(down(k) for k in (1,2,4,5,6,ord('F')))):
                            self.event.emit('旅馆 · 钩索提示或输入状态变化，改为步行')
                            continue
                    debit=False
                    if ledger is not None and move=='click':
                        if not allowed():continue
                        try:
                            hotel.checkpoint_entry(ledger,seen)
                            debit=hotel.reserve_payment(ledger,seen)
                        except RuntimeError as exc:
                            self.halt_hotel_bill(exc,version)
                            continue
                        if debit and (not allowed() or CLOCK()-stamp>=HOTEL_ACTION_TTL):
                            self.halt_hotel_bill('账单已预留，画面已变化，请核对精力',version)
                            continue
                        if debit and bg and cfg.get('cursor_sync',True):
                            # Cursor alignment may wait for several seconds.
                            # Confirm the same cost and pending bill again.
                            def refresh_payment():
                                fee=hotel.bill[1]
                                if not allowed() or ledger.pending!=('energy',fee):return False
                                img=cam.grab(h)
                                return (Viewport.detect(img)==layout and
                                        hotel.chest.payment_visible(vision,task_frame(layout.frame(img)),fee))
                            cfg=dict(cfg,refresh=refresh_payment)
                    observed=None
                    if battle and move in ('attack','left','right') and not (ui.current or tasks.current):
                        observed=combat_move.begin('tap' if move=='attack' else move,bg,small,stamp,'battle_confirmed')
                    if move and nav and 'ready_age_ms' not in nav_timing:
                        nav_timing['ready_age_ms']=round((CLOCK()-nav_stamp)*1000)
                    sent=bool(move and dispatch(h,move,seen,dict(cfg,attempt=attempt,allow_covered_input=covered),allowed,layout))
                    if (not sent and move=='click' and hotel_on and not battle and hotel.stage=='shop'
                            and not attempt.pressed and not attempt.switched and allowed()
                            and (w.GetForegroundWindow()!=h)==bg):
                        hotel.shop_unsent(seen,attempt,CLOCK())
                    if explore_seen and sent:
                        self.journal.add('explore_assist',label=seen.label,action=move,background=bool(bg))
                    if observed:observed.delivered(sent,attempt)
                    if move and ui.current:ui.dispatch(sent,attempt,stamp)
                    if move and tasks.current:
                        tasks.delivered(sent,attempt,external=basic and move in ('guard','dodge'))
                    if nav and (sent or attempt.pressed):nav.reset()
                    if battle and move in ('guard','dodge'):
                        guard.prompt_result(move,bg,sent)
                        # A refused initial press needs fresh recognition.
                        if not sent and not attempt.pressed:guard.unsent_prompt(move)
                    if debit and not sent and not attempt.pressed:
                        self.halt_hotel_bill('未确认领取操作，请核对精力账单',version)
                        continue
                    if move:
                        if (move=='click' and seen.action=='confirm' and 'story_deadline' in cfg
                                and not sent and not attempt.pressed):
                            if allowed() and not attempt.switched:gate.wait_confirmation(seen,CLOCK())
                            else:gate.cancel_confirmation()
                        if 'story_deadline' in cfg and attempt.cursor_moved and not attempt.pressed:
                            # A user or the game took the pointer. Do not immediately pull it back.
                            gate.hits=0
                            gate.until=CLOCK()+.35
                        if stay is not None and not attempt.pressed and allowed() and (
                                attempt.cursor_busy or attempt.cursor_wait_timeout):
                            ui.interrupt('cursor_busy')
                            hotel.interrupt()
                            entry_nav.reset()
                            self.pause_hotel(version,'cursor',seen.label+' · '+(
                                attempt.cursor_busy or '等待鼠标空闲超时')+'，未按下',hotel,ledger,h)
                            continue
                        if hotel_on and (sprint_action or hotel.recovery.phase or stay is not None) and attempt.cursor_moved:
                            self.journal.add('hotel_cursor',restored=attempt.cursor_restored,**ui.link())
                        result='sent' if sent else ('unknown' if attempt.pressed else 'not_sent')
                        link=observed.link() if observed else ui.link() or tasks.link()
                        defending=basic and move in ('guard','dodge')
                        warning_link=guard.event_link() if defending else {}
                        if defending and attempt.mouse_notified:
                            warning_link['mouse_notified']=True
                        result_row=self.journal.add('input',move=move,label=log_label,background=bool(bg),
                                         pressed=bool(attempt.pressed),result=result,**nav_timing,**link,
                                         **warning_link,**refusal(attempt))
                        if defending:
                            health.dispatched(result_row,stamp,decision,tasks.current,frame=small,
                                              sent_at=getattr(attempt,'pressed_at',None))
                        frame_log.record('输入',mode,log_label,stamp,move,result,
                                         ready_age_ms=nav_timing.get('ready_age_ms'))
                        if hotel_on and battle and move in ('left','right') and sent:
                            self.event.emit(seen.label+' · 已发送侧移，重新确认战斗画面')
                        if door_move:
                            retry=cfg.get('hotel_search_retry',False)
                            report=hotel.route.floor,hotel.route.pending,move,result,bg,retry
                            if last_door_report!=report:
                                last_door_report=report
                                message={'sent':'后台投递' if bg else '前台发送',
                                         'unknown':'移动中断','not_sent':'移动未发送'}[result]
                                label=HOTEL_PREFIX+'镜头未转动，延长间隔重试' if retry else seen.label
                                self.event.emit(f'{message}    {label}    →    {LABELS[move]}')
                    # Input helpers set attempt.pressed before sending the press.
                    # A focus/size change while holding may return False after
                    # that press was delivered; record the cooldown anyway so the
                    # same action is not sent again by the next loop.
                    if sent or (attempt.pressed and not basic):
                        if not basic:
                            if (not sent and hotel_on and hotel.sprint.phase!='idle'
                                    and (sprint_action or entry_click or door_move)):
                                if version!=self.version or not self.live or self.exit.is_set():continue
                                if (door_move and bg and not attempt.switched and not cfg.get('hotel_claim')
                                        and self.run_hotel is hotel and self.run_target and allowed()
                                        and same_door_step(hotel,ledger,h,layout,stamp)):
                                    # The background helper already released the keys. Keep
                                    # only the pre-step scene, never record a successful move.
                                    hotel.route.passage=None
                                    hotel.route.track_passage(move,CLOCK())
                                    hotel.interrupt()
                                    ui.interrupt('retry')
                                    guard.reset()
                                    gate=Gate()
                                    self.pause_hotel(version,'door_step','移动中断，重新核对房间',hotel,ledger,h)
                                    continue
                                # A partial gesture must never establish ownership or
                                # hand a settlement confirmation to a different window.
                                halted=hotel.sprint.stop('速刷输入中断，已停止，请核对游戏画面')
                                self.live=False
                                self.halted.emit(halted.label)
                                continue
                            if task_seen:
                                if door_move:
                                    hotel.route.move_ms=(attempt.move_ms if sent and bg and not attempt.switched else 0.)
                                controller.record(seen,CLOCK())
                                if hotel_on and hotel.stage=='shop' and (not sent or attempt.switched):
                                    hotel.interrupt()
                            else:
                                gate.record(seen,move,CLOCK())
                                # Keep the cooldown on a partial gesture, but
                                # revoke any authority to accept a dialog.
                                if not sent or attempt.switched:gate.cancel_confirmation()
                            if stay is not None and not sent:stay.cancel()
                    if sent:
                        # Prompt reactions are already debounced by Guard.
                        name={**LABELS,'menu':'Esc','grapple':'按 '+KEY_NAMES.get(VIRTUAL['grapple'],'T'),'hotel_card':'旅馆选卡键','hold':'长按左键','Space':'空格','guard':'右键化解','dodge':(KEY_NAMES.get(VIRTUAL.get('dodge'), '')+' 闪避').strip()}[move]
                        if move not in MOVES and move!='attack':
                            retry=f' · 补点 {stay.presses-1}/2' if stay is not None and stay.presses>1 else ''
                            if move in ('guard','dodge'):retry=guard.retry_label()
                            self.event.emit(('后台投递    ' if bg else '前台    ')+display_label+retry+'    →    '+name)
                    if setup_deferred:
                        # The default no-controls label also contains 剧情.
                        # Only a positive observation may extend the setup wait.
                        if (move or seen.action or task_seen is not None
                                or seen.label!='等待剧情控件' and any(word in seen.label for word in ('剧情','对话','跳过'))):
                            setup_wait=CLOCK()
                        elif setup_wait is not None and CLOCK()-setup_wait>=SETUP_WAIT:
                            raise RuntimeError(SETUP_WAIT_MESSAGE)
                    if not battle:
                        if hotel_on and (hotel.route.in_menu or hotel.route.searching):self.exit.wait(.015)
                        elif story_active:
                            if gate.confirmed is not None and CLOCK()<gate.retry_at:self.exit.wait(.14)
                            elif not story_visible:self.exit.wait(.025)
                        elif task_seen or scan_started is None:
                            self.exit.wait(.055 if task_seen else (.13 if seen.label.startswith('探索') else .19))
                except Exception as e:
                    combat_move.finish('error')
                    if tasks.current and attempt and attempt.pressed:tasks.current.dispatch('unknown')
                    tasks.interrupt('error')
                    ui.interrupt('error')
                    health.pause('战斗复核中断')
                    attack.release()
                    cam.close()
                    self.journal.add('error',message=str(e))
                    logging.exception("Probe or input error")
                    if ledger is not None and hotel.bill is not None:
                        self.halt_hotel_bill('领取中断，请核对精力账单',version)
                        continue
                    if (not probe and version==self.version and (self.live or self.preparing)
                            and resilience.recoverable(e,self.exit)):
                        # Keep the current room, budget, menu latches and sprint.
                        # Rebuilding Hotel here would invalidate the active stay.
                        if cfg.get('hotel') and attempt is not None and attempt.pressed:
                            self.halt_hotel_bill('操作已按下，结果不明，未重复操作',version)
                            continue
                        hotel.interrupt()
                        quest.interrupt()
                        guard.reset()
                        gate=Gate()
                        entry_nav.reset()
                        door_nav.reset()
                        setup.suspend()
                        setup_wait=None
                        resume_defense=None
                        if director:director.interrupt(CLOCK(),lost=True)
                        self.retry_pause(version,resilience.failure_site(e),resilience.failure_reason(e))
                        continue
                    raise
                finally:
                    # The loop itself also lives through a pause. A stale
                    # quota probe can otherwise pin a second full-size frame.
                    raw=second=picture=small=strip=pic=None
                    ui.end_frame()
                    tasks.end_frame()
                    if probe=='inventory_scan':
                        self.inventory_scanning=False
                        self.inventory.emit(stock if version==self.version else {})
                    if probe=='game_goals':
                        self.goal_scanning=False
                        self.inventory_scanning=False
                        self.game_goals.emit(goal_scan if version==self.version else None)
                    if probe=='weekly_quota':self.weekly_quota.emit(quota)
        finally:
            combat_move.finish('stopped')
            ui.interrupt('stopped')
            tasks.interrupt('stopped')
            if director:director.reset()
            health.pause('已停止')
            attack.release()
            priority.close()
            cam.close()
            resources.close()
