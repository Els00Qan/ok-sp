"""Window-scoped daily route. No arbitrary popup confirmation and no stamina refills."""
from key_catalog import hotkey_name, hotkey_vk
import time
import threading
from resilience import PauseBackoff,same_nav_point
from contextlib import contextmanager
from dataclasses import replace
from PySide6.QtCore import Signal
from training_batch import TrainingProgress
from silver_match import ITEMS, TARGETS
import cv2
from actions import BasicAttack, InputAttempt, down, perform, background_input, background_combat, background_dropdown
from combat import Guard, PriorityFrame, SimpleModeWatch, active, combat_frame_limit, defense_strip
from combat_health import HoldWatch
from defense_hp import DefenseHP
from affairs import ACTIVITY_CAP,CafeHubBlocked,service_screen
import daily_vision as dv
import assist_prompt
import return_navigation
import daily_roam as roam
import game_exit
from viewport import Viewport, client_point, task_frame
from entry import Entry, Cue, READY, PERMISSION, focus, owner
from screen import Capture, CaptureUnavailable, StaleFrame, binding, game_identity, is_game, locate, read_only, w
from simple_combat import (ARROW_X, EXPANSIONS, Setup, verified_this_run, remember_verified,
                           forget_verified, combat_menu_visible)
from combat_dispatch import attack_options, refusal
from vision import Vision, Seen, interaction_label
from ui_guard import StableRegion, UiOperation, _GESTURE as _active_gesture, hotel_handoff, note_gesture, trace_ui

clock=time.monotonic
F2=('roam','training','todo')
EVENTS=('events','first','opening')
PASS=('pass_tasks','pass_track')
REMATCH_REVIEW='历练 · 再来一次后未进入战斗，已停止 · 上局已记账，未重启或重复领奖，请核对游戏画面'
START_PAGES={
    'return_ui':'可返回的其他页面',
    'city_activity':'城中动向','city_affairs':'万能事务',
    'world':'大世界','menu':'游戏菜单','todo':'待办事项','roam':'城中漫游','training':'历练列表',
    'gate':'历练入口',
    'plan':'阶段计划','pass_tasks':'侦探行令纪事','pass_track':'侦探行令行录','pass_up':'行令升级',
    'events':'城中大事','first':'城中大事','opening':'城中大事','got':'已获得',
    'estate_city':'城市地产','estate_list':'协助总览','estate_report':'协助报告','estate_team':'协助编队',
    'settings':'游戏设置','combat':'战斗设置','bag':'消耗品背包','map':'副本地图','detail':'历练详情',
    'party':'周本搭档','battle':'历练战斗','loot':'历练奖励点','weekly_loot':'周本奖励点',
    'assist_prompt':'辅助化解提示',
    'claim':'历练领取页','result':'历练结算','cafe_menu':'咖啡营业菜单','cafe_exit':'退出咖啡工坊','pin':'思维图钉传送提示',
}
IN_PROGRESS=('party','battle','loot','weekly_loot','claim')


def coffee_hub(img,reader):
    from vine_entry import affairs_target
    from affairs import cafe_entry
    g=dv.gray(img)
    if not dv.has(g,'home'):return ''
    if affairs_target(g,reader):return 'city_activity'
    if cafe_entry(g,reader)[0]=='affairs':return 'city_affairs'
    return ''


def safe_gate(img,reader,plan):
    """Accept a compact HUD only with an exact planned gate, never a partial title."""
    return (img is not None and bool(plan.budget) and dv.scene(img) in ('','world')
            and not active(img) and bool(dv.gate(reader,img,plan)))


def gate_open(img,reader,plan):
    return bool(img is not None and plan.budget and dv.prompt(img,'open',reader)
                and safe_gate(img,reader,plan))


def start_stage(img,reader,plan,layout=None):
    """Shared by the login watcher and the fresh two-frame check before acting."""
    if assist_prompt.panel(img,layout):
        if plan.budget and assist_prompt.cancel_point(reader,img,layout):return 'assist_prompt'
        return ''
    state=dv.navigation(img)
    if not state and plan.rewards and plan.coffee:
        hub=coffee_hub(img,reader)
        if hub:return hub
    if plan.budget and state in ('','world'):
        if dv.weekly_complete(img):return 'weekly_loot'
        if active(img):return 'battle'
        if dv.prompt(img,'take',reader) or (state=='world' and dv.marker(img)):return 'loot'
        if not state and plan.group=='重案回顾' and (dv.weekly_start(reader,img) or dv.weekly_no_reward(reader,img)):
            return 'party'
    if not state and service_screen(dv.gray(img)) in ('daily','peak'):return 'cafe_menu'
    if not state and dv.cafe_exit_dialog(reader,img,layout):return 'cafe_exit'
    if state in ('','map') and plan.budget and dv.pin_dialog(reader,img):return 'pin'
    if state=='map':
        # The page is known even if travel isn't authorized. Bounded recovery
        # can wait for an exit control without going back to the login loop.
        return 'map' if plan.budget and dv.travel(reader,img,plan) else 'return_ui'
    if state in ('claim','detail') and not plan.budget:return ''
    if state in ('estate_report','estate_team') and not plan.estate:return ''
    if not state and dv.has(dv.gray(img),'home') and roam.in_bag(img,reader):return 'bag'
    # Don't run result OCR on ordinary HUD frames or let generic UI recovery
    # dismiss an English receipt before takeover verifies it.
    if not state and dv.english_result_cost(reader,img):return 'result'
    if state not in START_PAGES and return_navigation.available(img,state,reader=reader):return 'return_ui'
    if not state and plan.budget and gate_open(img,reader,plan):return 'gate'
    return state if state in START_PAGES else ''



def stable_detail(route,reason,wanted=0,*,quota=False):
    evidence={}
    def read(img):
        info=dv.detail(route.reader,img,evidence)
        if info and wanted and info[0]==route.plan.name and info[1]!=wanted:
            evidence['wait']=f'仍显示{dv.TIER[info[1]]}，请核对{dv.TIER[wanted]}是否解锁'
            return None
        if quota and info and info[0]==route.plan.name and info[2]==route.plan.unit:
            remaining=dv.weekly_remaining(route.reader,img)
            if remaining is None:
                evidence['wait']='本周可收取奖励次数'
                return None
            # Include the count in the stable key along with name, tier and cost.
            return (*info,remaining)
        return info
    try:
        return route.stable(read,reason)
    except RuntimeError as exc:
        if str(exc)!=reason or not evidence:raise
        raise RuntimeError(reason+' · '+evidence['wait']) from exc


def approach_gate(route,missing=None):
    """Probe a nearby entrance or follow a verified travel destination to its prompt."""
    plan=route.plan
    travel=missing is not None
    ordinary=plan.group in ('日常筹备','潜质探索','行装整顿','手法积累')
    direct=ordinary and not (travel and route.follow_pin)
    last_ring=view=anchor=None
    stalled=0

    def entrance(img):
        nonlocal last_ring
        if not travel:
            state=dv.navigation(img)
            if state!='world':
                if state or not safe_gate(img,route.reader,plan):return False
                # No movement from an unidentified page. Only a verified
                # interaction prompt may advance the ordinary two-frame check.
                return dv.open_prompt(img,route.reader) or False
        hint=dv.open_prompt(img,route.reader)
        if hint:return hint
        if direct:
            previous,last_ring=last_ring,dv.intent_gate(img)
            if last_ring:
                # Route.stable requires two consistent observations, including position.
                if previous and any(abs(a-b)>12 for a,b in zip(previous,last_ring)):return None
                return 'ring'
        if dv.clock_in_front(img,approaching=direct and travel and step>0):return 'clock'
        if not travel:return False
        if 0<step<=2 and dv.gate_glow(img):return 'glow'
        if dv.scene(img) in ('world',''):
            loc=dv.gate(route.reader,img,plan)
            if loc:return loc[0]//40

    def observe(img):
        nonlocal view
        result=entrance(img)
        if travel:route.watch_gate(img,found=result is not None)
        if ordinary and result and result not in ('open','check_key'):
            # Watch the gate and ground, excluding the avatar and the HUD.
            view=cv2.resize(dv.gray(img[200:590,520:1000]),(80,65),interpolation=cv2.INTER_AREA)
        return result

    label=f'{interaction_label()} 开启历练'
    reason=missing or '未能核对当前位置'
    # The prompt ends the approach. Stop sending movement on stale scenery
    # or prolonged travel, then allow a delayed interaction row to appear.
    for step in range(16 if ordinary else 8):
        last_ring=view=None
        gate=route.stable(observe,reason,60 if travel and not step else 6)
        if gate=='open':return True
        if gate is False:return False
        if gate=='check_key':
            reason=f'已看到开启历练，未确认交互键 {interaction_label()}，请核对游戏按键'
            break
        if view is not None:
            if anchor is None or cv2.absdiff(view,anchor).mean()>=3:
                anchor=view
                stalled=0
            else:
                stalled+=1
                if stalled>=4:
                    reason=f'{plan.name} · 连续移动后入口画面未变化，已停止移动'
                    break
        if gate=='ring':
            move='walk' if not step and last_ring[2]<82 else 'near'
        elif gate in ('clock','glow'):
            move='walk' if travel and not direct and step==1 else 'near'
        else:
            if not 11<=gate<=20:raise RuntimeError('历练入口偏离视野，请手动靠近')
            move='walk' if not step else 'near'
        if not step:route.note(f'历练 · {plan.name} · 分段靠近入口，等待 {label}')
        route.send(move,delay=.24)
        reason=f'{plan.name} · 入口丢失或未出现「{label}」，已停止移动'
    route.note(f'历练 · 已停止移动，复核 {label}')
    route.stable(lambda img:dv.prompt(img,'open',route.reader) or None,reason,6)
    return True


class Ledger:
    """A payment in flight blocks all further payments, including after a timeout."""
    def __init__(self,plan):
        self.plan=plan
        self.limit=plan.total_budget
        self.balance_checked=False
        self.training=TrainingProgress(plan.training) if plan.training else None
        self.confirmed=0
        self.leisure=0
        self.free_claims=0
        # A capture restart replaces Route but must not grant two more
        # attempts or count the same left-hand receipt again.
        self.income_clicks=0
        self.income_confirmed=False
        self.estate_dispatched=False
        self.coffee_skipped=False
        self.completed_steps=set()
        self.item_used=False
        self.pending=0
        self.rematch_pending=False
        self.remaining=None
        self.pass_capped=False
        self.weekly_trial=False
        self.weekly_remaining=None
        self.dungeons={}
        self.materials={}
        self.unknown_energy=0
        self.elapsed={}

    @contextmanager
    def timing(self):
        name=self.plan.name
        start=time.monotonic()
        try:yield
        finally:
            duration=time.monotonic()-start
            if duration>0:self.elapsed[name]=self.elapsed.get(name,0.)+duration

    def statistics(self):
        """A copy of confirmed quantities. Never report estimated minimums."""
        materials=dict(self.materials)
        progress=self.training
        if progress and progress.before is not None:
            for item,after in progress.after.items():
                if item not in progress.before:continue
                delta=after-progress.before[item]
                known=progress.drops.get(item,0)
                if delta>0 and (delta==known or (item in progress.estimated and delta>known)):
                    materials[ITEMS[item]]=delta
                else:materials.pop(ITEMS[item],None)
        return dict(dungeons=dict(self.dungeons),materials=materials,
                    seconds={k:int(t) for k,t in self.elapsed.items() if t>=1},
                    unknown_energy=self.unknown_energy)

    def check_weekly(self,remaining):
        if type(remaining)!=int or not 0<=remaining<=3:
            raise RuntimeError('周本剩余次数无效，未进本')
        # A stale detail frame or a weekly reset cannot expand an active plan.
        if self.weekly_remaining is not None:remaining=min(remaining,self.weekly_remaining)
        self.weekly_remaining=remaining
        if self.training:
            self.training.weekly=min(self.training.weekly,remaining)
            self.training.quota_checked=True

    @property
    def left(self):
        if self.weekly_trial:return 0
        if not self.training:
            left=self.limit-self.confirmed-self.pending
            if self.weekly_remaining is not None:
                left=min(left,self.weekly_remaining*self.plan.unit-self.pending)
            return left
        if self.pending:return 0
        available=self.limit-self.confirmed
        return self.training.allowance(self.plan.name,available)

    def advance(self):
        if not self.training or self.left or not self.training.batch.needs:return False
        if self.pending:raise roam.ReviewRequired('培养目标上次领取待核对，未换本')
        if self.weekly_trial:
            self.training.weekly=0
            self.training.exhausted=True
        target=self.training.next_target(self.plan.name,self.limit-self.confirmed)
        if not target:return False
        need,amount=target
        self.plan=replace(self.plan,group=need.group,name=need.name,budget=self.plan.target_budget(amount))
        self.weekly_trial=False
        return True

    def cap_to_balance(self,available):
        # Freeze the number of whole claims before travel. Regeneration cannot add a run.
        # Keep the last 30 points for a regular target after a weekly boss.
        unit=30 if self.training else self.plan.unit
        if type(available)!=int or not 0<=available<=dv.MAX_STAMINA:
            raise RuntimeError('当前体力与上次结算预期不符，请核对')
        usable=max(0,available-self.plan.reserve)
        self.limit=min(self.limit,self.confirmed+usable//unit*unit)
        self.balance_checked=True

    def choice(self,b):
        if self.pending or not b or b.unit!=self.plan.unit:
            raise RuntimeError('历练费用不符或上一笔尚未确认')
        if (self.training and (self.training.batch.refresh_weekly or self.training.batch.weekly_first) and self.plan.group=='重案回顾'
                and not self.training.quota_checked):
            raise RuntimeError('跨周或优先周本尚未核对周本次数，未领取')
        if self.remaining is not None and not self.remaining<=b.available<=self.remaining+3:
            raise RuntimeError('当前体力与上次结算预期不符，请核对')
        # Recheck the reserve even on takeover, where no menu was visible.
        return b.choose(min(self.left,max(0,b.available-self.plan.reserve)),self.plan.double)

    def reserve(self,b):
        choice=self.choice(b)
        if not choice or choice!=b.selected:
            raise RuntimeError('余额不足或领取倍率不符，未确认领取')
        if self.plan.by_balance:self.cap_to_balance(b.available)
        self.pending=b.unit*choice
        self.remaining=b.available-self.pending

    def settle(self,result,*,amounts=None,verified=True):
        if not self.pending or result!=(self.plan.unit,self.pending//self.plan.unit):
            raise RuntimeError('结算费用或倍率不符，请手动核对')
        name=self.plan.name
        runs=self.pending//self.plan.unit
        drops={k:v for k,v in (amounts or {}).items()
               if verified and k in TARGETS.get(name,()) and type(v)==int and 0<v<=999999}
        if self.training:self.training.record(name,runs,drops,verified)
        if verified:
            self.dungeons[name]=self.dungeons.get(name,0)+runs
            for item,count in drops.items():
                self.materials[ITEMS[item]]=self.materials.get(ITEMS[item],0)+count
        else:self.unknown_energy+=self.pending
        if self.plan.group=='重案回顾' and self.weekly_remaining is not None:
            self.weekly_remaining-=self.pending//self.plan.unit
        self.confirmed+=self.pending
        self.pending=0
        self.rematch_pending=False
        return min(self.left,self.remaining-self.plan.reserve)>=self.plan.unit

    def summary(self):
        if not self.plan.budget:msg='本次未分配历练预算'
        elif not self.limit:msg='体力不足一份，已跳过历练'
        elif self.plan.by_balance and not self.balance_checked:msg='历练按余额执行'
        else:msg=f'历练 {self.confirmed}/{self.limit} 点'
        if self.plan.by_balance:
            msg+=f' · 保留体力 {self.plan.reserve} 点'
            if self.plan.budget_source:msg+=' · '+self.plan.budget_source
        elif self.plan.budget_source:msg+=f' · 预算 {self.plan.total_budget} 点（{self.plan.budget_source}）'
        if self.training and self.training.summary():msg+=' · '+self.training.summary()
        if self.leisure:msg+=f' · 咖啡 {self.leisure} 点空闲行程'
        if self.weekly_trial or (self.training and self.training.exhausted):msg+=' · 周本次数已用完，本场无奖励'
        elif self.weekly_remaining is not None:msg+=f' · 周本剩余 {self.weekly_remaining}/3'
        if self.pending:msg+=f' · {self.pending} 点待核对，勿重复领'
        return msg


class MovementBlocked(RuntimeError):
    """No further movement until another frame confirms the destination."""


class RewardSearchStopped(RuntimeError):
    """A new task attempt would replay the same ineffective camera inputs."""
    final=True


def cancel_assist_prompt(route):
    """Decline this one optional setting, never a generic confirmation."""
    route.attack.release()
    vanished=False
    def visible(img):
        return assist_prompt.panel(img,route.shape)
    def check(img):
        nonlocal vanished
        vanished=not visible(img)
        if vanished:return None
        return assist_prompt.cancel_point(route.reader,img,route.shape)
    def read(img):
        return check(img) if visible(img) else 'gone'
    def after_click(img):
        if visible(img):return None
        if not vanished:return 'closed'
        if active(img):return 'battle'
        if dv.weekly_complete(img):return 'weekly_loot'
        if dv.prompt(img,'take',route.reader):return 'loot'
        if dv.navigation(img)=='world':return 'world'

    reason='历练 · 未核实辅助化解提示和取消按钮，已停止操作，请手动处理'
    try:
        point=route.stable(read,reason,4)
    except ObservationTimeout:
        raise roam.ReviewRequired(reason) from None
    if point=='gone':return
    if route.book.pending or getattr(route.book,'rematch_pending',False):raise roam.ReviewRequired(reason)
    attempt=InputAttempt()
    epoch=route.epoch
    route.note('历练 · 检测到辅助化解提示，选择「取消」以保留当前设置')
    reason='历练 · 未确认辅助化解提示已关闭，已停止操作，未重复点击'
    try:
        # Re-read the full dialog on a fresh frame, including after a cursor wait.
        route.send('click',point,.25,page_check=check,click_attempt=attempt)
    except Exception as exc:
        if attempt.pressed:raise roam.ReviewRequired(reason) from None
        # The user may have closed the prompt as the pointer settled. Never
        # resend. Only resume on a verified game scene in the same session.
        if (not vanished or not isinstance(exc,RuntimeError) or attempt.switched
                or route.epoch!=epoch or not route.valid()):raise
    try:
        route.stable(after_click,reason,4)
    except Exception as exc:
        if attempt.pressed or isinstance(exc,ObservationTimeout):
            raise roam.ReviewRequired(reason) from None
        raise
    if not vanished:route.note('历练 · 已取消辅助化解提示，重新识别当前画面')


class RewardApproach:
    """One dungeon fight. Turn first and re-check after every short step."""
    ORDINARY_APPROACH=120
    ORDINARY_STALL=20

    def __init__(self,weekly=False):
        self.weekly=weekly
        self.scan_right=True
        self.prior=None
        self.moves=self.turns=self.scans=0
        self.progress_moves=self.progress_turns=self.progress_back=0
        self.missing_since=None
        self.settle_until=0
        self.pending=0
        self.turn_origin=None
        self.static_turns=0
        self.strafe=False
        self.orb_seen=False
        self.back_steps=0
        self.recent_maps=[]
        self.blocked=0
        self.detour=[]
        self.detours=0
        self.reframes=0
        self.deadline=65
        # Ordinary dungeons get a progress-aware approach window that starts
        # only when a trusted reward target is found. Focus/capture changes
        # invalidate positions without granting a fresh window.
        self.active=False
        self.timed=False
        self.progress_at=0.
        self.target=None
        self.progress_view=None
        self.progress_dir=None
        self.progress_history=[]
        self.elapsed=0.
        self.raw_elapsed=None
        self.frame_time=None
        self.origin_candidate=None
        self.prompt_latched=False
        self.guide_side=0
        self.guide_flips=0
        self.guide_flip_at=None
        self.guide_present=False
        self.loss_events=[]
        self.reset_scan_feedback()

    def reset_scan_feedback(self):
        self.scan_view=None
        self.still_scans=0
        self.manual_since=None

    def dismiss_assist(self,route):
        # Neither a take prompt nor a turn from before the dialog is fresh.
        # Keep the movement limits and the two-frame F requirement.
        self.invalidate_view()
        self.reset_scan_feedback()
        self.missing_since=None
        cancel_assist_prompt(route)

    def invalidate_view(self):
        # Focus and capture changes invalidate positions, not the search budget
        # or the user's opportunity to align the camera without interference.
        self.prior=self.turn_origin=self.scan_view=self.target=self.progress_view=None
        self.pending=self.static_turns=self.still_scans=self.blocked=0
        self.strafe=self.orb_seen=False
        self.recent_maps.clear()
        self.detour.clear()
        self.progress_dir=None
        self.progress_history.clear()
        self.guide_side=0
        self.guide_flips=0
        self.guide_flip_at=None
        self.guide_present=False
        self.loss_events.clear()

    def normalize_time(self,elapsed):
        if self.raw_elapsed is None:
            self.raw_elapsed=elapsed
            self.elapsed=elapsed
            return self.elapsed
        # A fighting or animation frame can restart the caller's origin. Keep
        # the already-counted approach time instead of rewinding or inflating it.
        if elapsed>self.raw_elapsed:
            self.elapsed+=elapsed-self.raw_elapsed
            self.raw_elapsed=elapsed
        return self.elapsed

    def accept_time(self,raw,allow_same_zero=False):
        """Reject late or repeated frames before they can drive an input.

        A genuine caller-origin restart starts near zero. It is held for one
        frame and only rebased if the following frame continues that new
        origin; a lone old frame can never rewind or inflate the budget.
        """
        if self.frame_time is None:
            self.frame_time=raw
            self.raw_elapsed=raw
            self.elapsed=raw
            return True,self.elapsed
        candidate=self.origin_candidate
        if candidate is not None:
            if (raw>candidate and raw<=.5 and raw<self.frame_time
                    and self.frame_time-raw>1.0):
                delta=raw-candidate
                self.origin_candidate=None
                self.frame_time=raw
                self.raw_elapsed=raw
                self.elapsed+=max(0.,delta)
                return True,self.elapsed
            if raw>=self.frame_time:
                self.origin_candidate=None
        if raw<self.frame_time:
            # A lone old frame is always intercepted. Only a near-zero
            # possible origin change is remembered for the next frame.
            if candidate is None and 0<=raw<=.5 and self.frame_time-raw>1.0:
                self.origin_candidate=raw
            return False,self.elapsed
        if raw==self.frame_time and not (allow_same_zero and raw==0):
            return False,self.elapsed
        self.origin_candidate=None
        self.frame_time=raw
        if raw>self.raw_elapsed:
            self.elapsed+=raw-self.raw_elapsed
            self.raw_elapsed=raw
        return True,self.elapsed

    def start_timing(self,elapsed):
        # The old 65s cap also counted post-fight animation and the initial
        # search. Start the ordinary approach window at the trusted target and
        # never renew it, so a recognition loop cannot extend it indefinitely.
        if self.weekly or self.timed:return
        self.timed=True
        self.progress_at=elapsed
        self.deadline=max(self.deadline,elapsed+self.ORDINARY_APPROACH)

    def mark_progress(self,img,pos,elapsed):
        if self.weekly:return
        # Compare to the last accepted position, so small real steps add
        # up but the marker's own bobbing never buys a fresh travel window.
        point=pos[:2]
        moved=False
        shifted=False
        if self.target is None:
            self.target=point
            self.progress_dir=None
            self.progress_history=[(elapsed,point[0],point[1])]
        else:
            dx=point[0]-self.target[0]
            dy=point[1]-self.target[1]
            if max(abs(dx),abs(dy))>=10:
                # Only a return towards an older, distinct anchor counts as
                # a revisit. Comparing every frame to the preceding frame
                # suppressed sustained motion in small steps. Refresh a
                # revisited anchor's time without moving it with the jitter.
                recent=[row for row in self.progress_history if elapsed-row[0]<=2.5]
                radius=min(30,max(abs(dx),abs(dy)))
                revisit=next((row for row in reversed(recent)
                              if max(abs(point[0]-row[1]),abs(point[1]-row[2]))<radius),None)
                if revisit is None:
                    self.target=point
                    self.progress_dir=(dx,dy)
                    moved=True
                    shifted=True
                    anchor=point
                else:
                    recent.remove(revisit)
                    anchor=revisit[1:]
                self.progress_history=recent[-7:]+[(elapsed,*anchor)]
        if img is not None:
            view=self.scenery(img)
            if self.progress_view is not None and (cv2.absdiff(self.progress_view,view)>12).mean()>.14:
                moved=True
                self.target=point
                self.progress_dir=None
                self.progress_history=[(elapsed,point[0],point[1])]
            self.progress_view=view
        if moved:
            self.progress_at=elapsed
            # Refresh the stall budgets, not total steps: the latter also
            # govern close-range strides, detours and the first sighting log.
            # Camera movement by itself cannot grant more turn attempts.
            self.progress_moves=self.moves
            self.progress_back=self.back_steps
            if shifted or self.strafe:
                self.progress_turns=self.turns

    def guard_turn(self,side,elapsed):
        """Stop ping-ponging when the reward guide keeps flipping sides."""
        if not side:return
        if self.guide_side and side!=self.guide_side:
            if self.guide_flip_at is None or elapsed-self.guide_flip_at>8:
                self.guide_flips=1
            else:
                self.guide_flips+=1
            self.guide_flip_at=elapsed
            if self.guide_flips>=3:
                raise RewardSearchStopped('奖励点指引反复变化，已停止转向，请对准后重新接手')
        elif self.guide_side==side and self.guide_flip_at is not None and elapsed-self.guide_flip_at>8:
            self.guide_flips=0
            self.guide_flip_at=None
        self.guide_side=side

    @staticmethod
    def scenery(img):
        # Keep the walls on both sides. Exclude the avatar, HUD, and floor flames.
        sides=cv2.hconcat([img[82:305,64:308],img[82:305,772:1210]])
        small=cv2.resize(sides,(80,26),interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)

    def search(self,route,img,elapsed):
        if self.manual_since is not None:
            if elapsed-self.manual_since>=10:
                raise RewardSearchStopped('未找到白色奖励点，已停止操作。请手动对准后重新接手，未点击领取')
            route.wait(.18)
            return
        view=self.scenery(img) if img is not None else None
        if self.scan_view is not None and view is not None:
            # Count only a fresh observation after an accepted input. Ignore
            # local particles and character animations on an otherwise static scene.
            changed=(cv2.absdiff(self.scan_view,view)>12).mean()>.14
            if changed:
                if self.scans==1 or self.still_scans>=2:
                    route.note('历练 · 已确认视野变化，继续寻找白色奖励点')
                self.reset_scan_feedback()
            else:
                self.still_scans+=1
        if self.still_scans==2 and self.scans<42:
            self.scan_right=not self.scan_right
            route.note('历练 · 连续转向后画面未变化，尝试反向小幅转动')
        if self.still_scans>=4 or self.scans>=42:
            # Only a verified weekly completion HUD permits a blind short step.
            # Never move blindly on a world HUD, a menu, or a dark transition.
            if (self.weekly and self.scans<42 and self.still_scans<6 and self.reframes<6
                    and view is not None and view.std()>9):
                background=route.plan.background is True and w.GetForegroundWindow()!=route.h
                move='right' if background else ('back','left','back','right','back','left')[self.reframes]
                route.note('历练 · 镜头无响应，尝试短按后退寻找奖励点' if move=='back'
                           else '历练 · 尝试短距离侧移，重新检查奖励点')
                if background:
                    route.send(move,delay=.45,weekly_reframe=True)
                else:
                    route.send(move,delay=.32)
                self.reframes+=1
                self.scan_view=view
                return
            self.manual_since=elapsed
            # Leave time to verify the marker and prompt even after late alignment.
            self.deadline=max(self.deadline,min(80,elapsed+15))
            reason='转向搜索已达上限' if self.scans>=42 else '镜头未响应'
            route.note(f'历练 · {reason}（转向 {self.scans} 次，换位 {self.reframes} 次），已停止移动，请在 10 秒内手动对准白色奖励点')
            route.wait(.18)
            return
        distance=135 if self.still_scans>=2 else 400
        direction='turn_right' if self.scan_right else 'turn_left'
        x=640+distance if self.scan_right else 640-distance
        route.send(direction,(x,180),.19)
        if not self.scans:route.note('历练 · 已发送转向，正在核对视野并寻找白色奖励点')
        self.scans+=1
        self.scan_view=view

    def bypass(self,route,img,behind):
        """Detect a wall or a short left/right loop from the minimap."""
        tile=cv2.cvtColor(img[60:130,91:161],cv2.COLOR_BGR2GRAY)
        tile[22:48,22:48]=0  # exclude the rotating player marker
        if not self.detour:
            repeated=any(cv2.absdiff(tile,prior).mean()<3.5 for prior in self.recent_maps)
            self.recent_maps=(self.recent_maps+[tile])[-5:]
            self.blocked=self.blocked+1 if repeated else 0
            if self.blocked<3:return False
            if self.detours>=2:raise RewardSearchStopped('奖励点附近仍有障碍，已停止移动')
            side='left' if not self.detours else 'right'
            self.detours+=1
            self.blocked=0
            self.recent_maps.clear()
            # Step away from the wall, then re-evaluate the target after sidestepping.
            self.detour=['near' if behind else 'back']+[side]*3
            route.note('历练 · 奖励点附近移动受阻，尝试绕行')
        route.send(self.detour[0],delay=.26)
        self.detour.pop(0)
        return True

    def step(self,route,img,elapsed):
        ok,elapsed=self.accept_time(elapsed,allow_same_zero=(self.prior=='take' and elapsed==0))
        if not ok:return False
        if not self.weekly:
            self.active=True
        # Enforce the hard cap before reading a late target or sending F.
        if elapsed>self.deadline:
            raise RewardSearchStopped('未能靠近历练奖励点，已停止，请对准后重新接手')
        # Weekly rewardless runs also approach the marker outside _battle.
        if assist_prompt.panel(img,getattr(route,'shape',None)):
            self.dismiss_assist(route)
            return False
        try:
            return self.approach(route,img,elapsed)
        except MovementBlocked:
            self.reset_scan_feedback()
            self.prior=None
            self.pending=0
            route.note('历练 · 转向或移动受阻，等待游戏窗口和按键空闲后重新定位')
            route.wait(.45)
            return False

    def approach(self,route,img,elapsed):
        previous=self.prior
        self.prior=None
        if self.weekly and (not dv.weekly_complete(img) or dv.navigation(img)):
            self.reset_scan_feedback()
            self.missing_since=None
            self.pending=0
            self.guide_present=False
            route.wait(.12)
            return False
        if dv.prompt(img,'take',getattr(route,'reader',None)):
            # The first prompt ends the approach immediately. Missing or
            # flickering prompt frames never authorize another movement.
            self.prompt_latched=True
            self.start_timing(elapsed)
            self.reset_scan_feedback()
            self.pending=0
            if previous=='take':
                route.note(f'历练 · 已确认 {interaction_label()} 奖励交互，打开结算页')
                route.send('F')
                return True
            self.prior='take'
            self.settle_until=elapsed+.65
        elif self.prompt_latched:
            # A flicker or lost prompt is held read-only. F still requires
            # two consecutive fresh matching prompt frames.
            self.pending=0
            route.wait(.10)
            return False
        elif elapsed<self.settle_until:
            # A prompt can flicker while the character brakes. No more steps
            # or turns until it settles. F still needs two consecutive hits.
            self.pending=0
            pass
        elif self.weekly or dv.navigation(img) in ('world',''):
            # A post-fight HUD can briefly fail the world template while the
            # white reward marker is still visible. Allow that unknown frame
            # to prove itself through the marker instead of freezing.
            pos=dv.weekly_marker(img) if self.weekly else dv.marker(img)
            if not pos:
                if self.guide_present:
                    self.guide_present=False
                    self.loss_events=[t for t in self.loss_events if elapsed-t<=8]+[elapsed]
                    if len(self.loss_events)>=4:
                        raise RewardSearchStopped('奖励点指引反复丢失，已停止移动，请对准后重新接手')
                self.detour.clear()
                self.recent_maps.clear()
                self.blocked=0
                if self.missing_since is None:self.missing_since=elapsed
                # Ignore brief occlusions. Reacquire after walking as well as
                # after combat, but never walk on an old position.
                pause=.5 if self.weekly else 2.4
                if elapsed>3 and elapsed-self.missing_since>=pause:
                    self.search(route,img,elapsed)
                    return False
            else:
                self.guide_present=True
                self.reset_scan_feedback()
                gap=None if self.missing_since is None else elapsed-self.missing_since
                self.missing_since=None
                if gap is not None and gap>=.75:self.pending=0
                stable=(isinstance(previous,tuple) and abs(previous[0]-pos[0])<60
                        and abs(previous[1]-pos[1])<50)
                if not stable:self.pending+=1
                trusted=stable or self.pending>=2
                if trusted and not self.weekly:
                    self.start_timing(elapsed)
                    self.mark_progress(img,pos,elapsed)
                # The marker animates slightly while turning. After two
                # position-reading frames without the strict pair, act on the
                # latest reading instead of freezing forever on prior checks.
                if trusted:
                    self.pending=0
                    if not self.weekly and elapsed-self.progress_at>self.ORDINARY_STALL:
                        raise RewardSearchStopped('奖励点靠近没有进展，已停止，请对准后重新接手')
                    self.scans=0  # reset the search budget for either mode
                    self.scan_right=pos[0]>640
                    if not (self.moves or self.turns or self.back_steps):
                        route.note('历练 · 已找到白色奖励点，正在靠近')
                    background=route.plan.background is True and w.GetForegroundWindow()!=route.h
                    if background and not self.weekly:
                        if not self.orb_seen and img is not None:
                            orb=dv.weekly_marker(img)
                            if orb and abs(orb[0]-pos[0])<100 and orb[1]>=pos[1]:
                                self.orb_seen=True
                        # A clamped top arrow can also refer to an object
                        # behind the camera. Back up until the loop is visible.
                        behind=pos[1]>410 or (not self.orb_seen and pos[1]<=140 and abs(pos[0]-640)<190)
                        if (self.strafe or self.back_steps) and self.bypass(route,img,behind):return False
                        if behind:
                            if self.back_steps-self.progress_back>=18:
                                raise RewardSearchStopped('未能靠近身后的奖励点')
                            self.back_steps+=1
                            route.send('back',delay=.26)
                            return False
                    if not self.weekly and not background and pos[1]>410:
                        # Foreground bottom/side off-camera arrow: it is a
                        # turn cue only, never permission to walk into it.
                        if self.turns-self.progress_turns>=120:
                            raise RewardSearchStopped('未能对准奖励点，已停止转向')
                        self.turns+=1
                        side=-1 if pos[0]<640 else 1 if pos[0]>640 else (1 if self.scan_right else -1)
                        self.guard_turn(side,elapsed)
                        route.send('turn_left' if side<0 else 'turn_right',pos,.12)
                        return False
                    if abs(pos[0]-640)>(48 if self.weekly else 86):
                        if background and self.weekly:
                            # UMG mouse movement may leave the camera fixed. Walk
                            # laterally toward the current marker and re-read it.
                            if self.moves>=60:raise RewardSearchStopped('周本奖励点仍未靠近，已停止移动')
                            self.moves+=1
                            self.guard_turn(-1 if pos[0]<640 else 1,elapsed)
                            route.send('left' if pos[0]<640 else 'right',delay=.15)
                            return False
                        if self.turns-self.progress_turns>=120:
                            raise RewardSearchStopped('未能对准奖励点，已停止转向')
                        self.turns+=1
                        if background:
                            if self.turn_origin and abs(pos[0]-self.turn_origin[0])<9 and abs(pos[1]-self.turn_origin[1])<9:
                                self.static_turns+=1
                            else:self.static_turns=0
                            self.turn_origin=pos
                            if not self.strafe and self.static_turns>=3:
                                self.strafe=True
                                route.note('历练 · 后台镜头未转动，按奖励标记侧移对准')
                            if self.strafe:
                                if self.turns-self.progress_turns>=36:
                                    raise RewardSearchStopped('侧移未能靠近奖励点，已停止移动')
                                self.guard_turn(-1 if pos[0]<640 else 1,elapsed)
                                route.send('left' if pos[0]<640 else 'right',pos,.32)
                                return False
                        self.guard_turn(-1 if pos[0]<640 else 1,elapsed)
                        route.send('turn_left' if pos[0]<640 else 'turn_right',pos,.12)
                    else:
                        self.turn_origin=None
                        if self.moves-self.progress_moves>=36:
                            raise RewardSearchStopped('未能靠近奖励点，已停止移动')
                        self.moves+=1
                        # The badge sticks to the top of the HUD arc at close
                        # range. A long stride here can cross the entire F zone.
                        # A far-side weekly boss can leave the loop a full arena
                        # away. Measure each fresh frame instead of exhausting
                        # the step budget with short taps after just two strides.
                        width=dv.weekly_loop_width(img,pos) if self.weekly else None
                        close=width>76 if width is not None else self.moves>2
                        if pos[1]<=135 or close:
                            route.send('near',delay=.25)
                        else:
                            route.send('walk',delay=.17)
                    return False
                self.prior=pos
        else:
            self.reset_scan_feedback()
            self.missing_since=None
            self.guide_present=False
        route.wait(.10)
        return False


class ObservationTimeout(RuntimeError):
    """A bounded read ended without two matching frames."""


def wait_observation(route,read,reason,timeout,*,key='page',still=None,retry_if=None,retries=None,same=None):
    """Only repeat a read inside the current transaction, never the action."""
    pauses=PauseBackoff()
    options={'still':still} if still is not None else {}
    if same is not None:options['same']=same
    def guard():
        check=getattr(getattr(route,'job',None),'handoff_check',None)
        if check:
            route.job.paused=True
            check()
        original=vars(route).get('run_identity')
        if (route.stop.is_set() or locate()!=route.h or owner(route.h)!=route.identity
                or original and game_identity(route.h)!=original
                or read_only(route.h)):
            raise roam.ReviewRequired('等待期间游戏窗口或权限变化，未继续任务')
    while True:
        try:
            value=route.stable(read,reason,timeout=timeout,**options)
        except (ObservationTimeout,StaleFrame,CaptureUnavailable) as exc:
            if (retries==0 or isinstance(exc,ObservationTimeout) and retry_if and not retry_if()):
                if pauses.count:guard()
                raise
            if retries is not None:retries-=1
            # This also covers the period between a debit and its receipt.
            # A window change must never become an ordinary task retry.
            op=hotel_handoff()
            if op:
                op.rechecks+=1
                if isinstance(exc,StaleFrame):op.gap='stale_frame'
                elif isinstance(exc,CaptureUnavailable):op.gap='unavailable'
            seconds=pauses.next(key,task='daily')
            route.note(pauses.describe('画面核对',seconds,reason+'，只读复核'))
            with pauses.waiting():
                for i in range(int(seconds*5)):
                    if i%5==0:guard()
                    route.wait(.2)
                guard()
        except RuntimeError:
            if pauses.count:guard()
            raise
        else:
            if pauses.count:guard()
            return value


def nav_target(route,read,reason,*,same=same_nav_point):
    # A slow menu opening only retries observation. The caller issues
    # input once it has a pair of fresh reads for the same named control.
    return wait_observation(route,read,reason,7,key='navigation',retries=2,same=same)


class Route:
    # A handoff can supply a page-specific read layout. Keep input coordinates
    # tied to the detected viewport and never store an extra native frame.
    frame_adapter=None

    def __init__(self,job,h,*,camera=None,reader=None):
        self.job=job
        self.book=job.book
        self.plan=self.book.plan
        self.stop=job.stop
        self.attack=job.attack
        self.h=h
        self.identity=owner(h)
        self.run_identity=vars(job).get('run_identity')
        self.reader=reader if reader is not None else Vision()
        self.cam=camera if camera is not None else Capture()
        self.epoch=0
        self.follow_pin=False
        self.at_detail=False
        self.note=job.progress.emit
        self.shape=None
        self.stamp=0

    # A temporary capture failure replaces the route, not the run ledger.
    @property
    def free(self):
        return self.book.free_claims

    @free.setter
    def free(self,count):
        self.book.free_claims=count

    def valid(self,allow_background=None):
        if allow_background is None:allow_background=self.plan.background
        if self.stop.is_set():return False
        if down(hotkey_vk()):
            self.stop.set()
            return False
        original=vars(self).get('run_identity')
        if original:
            if binding() not in (None,original) or game_identity(self.h)!=original:return False
        elif not is_game(self.h) or owner(self.h)!=self.identity:return False
        return (allow_background or w.GetForegroundWindow()==self.h) and not w.IsIconic(self.h)

    def wait(self,seconds):
        if down(hotkey_vk()) or self.stop.wait(seconds):
            self.stop.set()
            raise RuntimeError('已停止日常')

    def frame(self,allow_background=None):
        # A focus change while grabbing invalidates this frame, not the job.
        stale_since=None
        while True:
            if not self.valid(allow_background):
                self.wait_focus(allow_background)
            foreground=w.GetForegroundWindow()==self.h
            priority=vars(self).get('battle_priority')
            queued=priority.take((self.h,self.epoch,foreground)) if priority else None
            try:
                if queued:
                    raw,stamp,_=queued
                else:
                    raw=self.cam.grab(self.h)
                    stamp=clock()
            except (StaleFrame,CaptureUnavailable):
                self.attack.release()
                if not self.valid(allow_background):raise
                if stale_since is None:
                    self.epoch+=1
                    stale_since=clock()
                    self.note('历练画面暂停 · 已松开按键，等待新画面')
                if clock()-stale_since>6:raise
                self.wait(.15)
                continue
            if foreground!=(w.GetForegroundWindow()==self.h):
                self.attack.release()
                self.epoch+=1
                trace_ui('daily','capture','focus_changed')
                self.wait(.05)
                continue
            self.stamp=stamp
            if vars(self).get('last_background') is foreground:
                # Switching between two successful grabs also invalidates the
                # first read. Never combine a background and foreground bill.
                self.attack.release()
                self.epoch+=1
                trace_ui('daily','capture','focus_changed')
            self.last_background=not foreground
            layout=Viewport.detect(raw)
            if self.shape is not None and self.shape!=layout:
                self.attack.release()
                self.epoch+=1
            self.shape=layout
            self.defense_band=defense_strip(raw,layout)
            hud=layout.frame(raw)
            if self.frame_adapter is not None:
                hud=self.frame_adapter(layout,raw,hud)
            img=task_frame(hud)
            if self.valid(allow_background):
                remember=getattr(getattr(self,'reader',None),'remember_uid_frame',None)
                if remember:remember(img,hud)
                return img
            self.wait_focus(allow_background)

    def wait_focus(self,allow_background):
        if not self.valid(allow_background):
            self.attack.release()
            self.epoch+=1
            self.note('日常暂停 · 请还原游戏窗口' if w.IsIconic(self.h) else '日常暂停 · 请切回游戏窗口')
            limit=clock()+90
            while not self.valid(allow_background):
                self.wait(.12)
                if not w.IsWindow(self.h) or owner(self.h)!=self.identity:
                    raise roam.ReviewRequired('游戏窗口已变化，未转交每日任务')
                if clock()>limit:raise RuntimeError('游戏窗口长时间未返回')
            self.wait(.35)
            self.note('已回到游戏 · 重新识别')

    def stable(self,read,reason,timeout=7,*,still=None,same=None):
        if still is None:return self._read_stable(read,reason,timeout,same=same)
        if same is not None:raise ValueError('账单核对不能使用导航容差')
        with UiOperation('daily','bill','balance_check',getattr(self,'last_background',None)) as op:
            op.dispatch('read_only')
            return self._read_stable(read,reason,timeout,still,op)

    def _read_stable(self,read,reason,timeout,still=None,op=None,*,same=None):
        # Independent captures, including a new OCR reading before a debit.
        previous=None
        epoch=self.epoch
        started=clock()
        end=started+timeout
        settle=StableRegion() if still is not None else None
        while clock()<end:
            img=self.frame()
            # Capture recovery and OCR can each outlive the debit deadline.
            # Never authorize a late second match even if the image is fresh.
            if settle is not None and clock()>=end:break
            if self.epoch!=epoch:
                previous=None
                epoch=self.epoch
                # Repeated focus or size changes cannot extend a debit check.
                if settle is None:end=clock()+timeout
            if settle is not None and not settle.ready(still(img),self.stamp,key=epoch):
                previous=None
                self.wait(.13)
                continue
            value=read(img)
            if settle is not None and clock()>=end:break
            key=(value,self.shape,self.epoch)
            # A navigation label may move a few pixels between OCR passes.
            # Keep semantic fields, layout and capture epoch exact. Always
            # return the current point, never an average or an old location.
            if (value is not None and previous is not None and previous[0] is not None
                    and key[1:]==previous[1:] and (value==previous[0] or
                        (settle is None and same and same(previous[0],value)))
                    and self.valid() and clock()-self.stamp<1.1):
                if settle is not None:
                    op.background=getattr(self,'last_background',None)
                    elapsed=(clock()-started)*1000
                    op.finish('verified',observed_ms=elapsed)
                    trace_ui('daily','bill','verified',elapsed_ms=elapsed)
                return value
            previous=key
            self.wait(.13)
        if settle is not None:
            op.background=getattr(self,'last_background',None)
            elapsed=(clock()-started)*1000
            op.finish('timeout',observed_ms=elapsed)
            trace_ui('daily','bill','timeout',elapsed_ms=elapsed)
        raise ObservationTimeout(reason)

    def page(self,*names,timeout=9,starting=False,retries=None):
        anchor=None
        def check(img):
            nonlocal anchor
            if 'pass_receipt' in names:
                point=dv.pass_reward_dialog(img,self.reader)
                if point:
                    # Keep a fixed anchor across the two frames, not a Boolean:
                    # different confirmation buttons cannot agree by accident.
                    if not anchor or max(abs(a-b) for a,b in zip(anchor,point))>3:anchor=point
                    return 'pass_receipt',anchor
                anchor=None
                if point is not None:return None
            s=start_stage(img,self.reader,self.plan,self.shape) if starting else dv.navigation(img)
            if not s and not starting and 'world' in names and gate_open(img,self.reader,self.plan):
                s='world'
            return s if s in names else None
        reason='侦探行令领取后未确认回执或页签' if 'pass_receipt' in names else '未识别到预期页面'
        return wait_observation(self,check,reason,timeout,retries=retries)

    def send(self,move,point=(),delay=.56,*,hotel_button=None,nav_check=None,nav_label='',weekly_reframe=False,
             page_check=None,click_attempt=None,dropdown_owner=None,training_strip=False,goal_list=False,wait_cursor=False,
             retry_not_sent=False):
        original=vars(self).get('run_identity')
        menu=move=='menu'
        step='menu' if menu else 'input'
        if original and read_only(self.h):
            trace_ui('daily',step,'read_only')
            raise roam.ReviewRequired(PERMISSION)
        seen=Seen('每日任务',move,tuple(2*v for v in point))
        previous=w.GetForegroundWindow()
        bg=previous!=self.h
        if vars(self).get('last_background',bg)!=bg:
            trace_ui('daily',step,'focus_changed')
            if menu:trace_ui('daily',step,'game_background' if bg else 'game_foreground')
            raise StaleFrame('日常 · 识别后前后台切换，未沿用旧画面输入')
        if bg and not self.plan.background:
            if menu:trace_ui('daily',step,'background_disabled')
            raise RuntimeError('仅前台输入 · 游戏已切至后台，已取消本次操作')
        cfg=dict(prepare_combat=True,daily_nav=True,weekly_nav=self.plan.group=='重案回顾',background=bg,
                 cursor_sync=self.plan.cursor_sync,mouse_guard=self.plan.mouse_guard,allow_covered_input=self.plan.background)
        if dropdown_owner is not None:
            if not bg or move!='click' or not page_check:raise StaleFrame('战斗设置 · 窗口状态已变化')
            cfg['dropdown_owner']=dropdown_owner
        if weekly_reframe:
            if not bg or not cfg['weekly_nav'] or move not in ('left','right'):
                raise MovementBlocked('周本转向时焦点变化')
            cfg['weekly_reframe']=True
        # Only non-payment navigation can renew a decision after the cursor was busy.
        if nav_check:
            shape,epoch=self.shape,self.epoch
            attempt=click_attempt if click_attempt is not None else InputAttempt()
            cfg.update(attempt=attempt)
            def refresh_nav(force=False):
                if not self.valid() or self.shape!=shape or self.epoch!=epoch:return False
                if not force and clock()-self.stamp<1.1:return True
                fresh=nav_check(self.frame())
                if (not self.valid() or self.shape!=shape or self.epoch!=epoch
                        or clock()-self.stamp>=1.1):return False
                return None if fresh is None else same_nav_point(fresh,point)
            def reacquire_nav():
                # The user may have moved the pointer during a menu animation.
                # A blank breaks the pair. An explicit change ends this gesture.
                matches=0
                for index in range(5):
                    if index:self.wait(.13)
                    if self.book.pending or self.book.weekly_trial or self.book.rematch_pending:return False
                    if original and read_only(self.h):raise roam.ReviewRequired(PERMISSION)
                    same=refresh_nav(force=True)
                    if same is False:return False
                    matches=matches+1 if same else 0
                    if matches==2:return True
                return False
        if bg and move=='click' and hotel_button is not None:
            shape=self.shape
            def same_button():
                if nav_check is hotel_button:return refresh_nav(force=True)
                fresh=hotel_button(self.frame())
                return self.shape==shape and same_nav_point(fresh,point)
            cfg.update(hotel_button=True,refresh=same_button,stay_click=True)
        elif bg and cfg['weekly_nav'] and move=='click' and self.book.weekly_trial:
            shape,epoch=self.shape,self.epoch
            check={(754,427):dv.weekly_no_reward,(1143,659):dv.weekly_start,
                   (127,657):dv.weekly_exit,(754,426):dv.weekly_exit,
                   (525,509):dv.weekly_decline}.get(point)
            def same_prompt():
                # Entry and abandon dialogs share a button. Recheck the original intent.
                img=self.frame()
                fresh=nav_check(img) if nav_check else check(self.reader,img)
                return self.shape==shape and self.epoch==epoch and fresh==point
            if check:cfg['weekly_confirm']=same_prompt
        if bg and move=='click' and not cfg.get('weekly_confirm') and hotel_button is None:
            # A short inactive-window press can be silently ignored by UMG.
            # Recheck the age of the decision after waiting for an idle cursor.
            cfg.update(daily_button=True,stay_click=True,
                       refresh=refresh_nav if nav_check else lambda:clock()-self.stamp<1.1)
        if page_check is not None:
            # A modal can replace another at the same position even within a
            # fresh frame's lifetime. Recheck before dispatch and after waiting
            # for the cursor. Do not retry an unconfirmed click.
            shape,epoch=self.shape,self.epoch
            def same_page():
                if not self.valid() or self.shape!=shape or self.epoch!=epoch:return False
                target=page_check(self.frame())
                return (self.shape==shape and self.epoch==epoch and self.valid()
                        and clock()-self.stamp<1.1 and target==point)
            if not same_page():
                raise RuntimeError('日常 · 页面或按钮已变化，已取消点击')
            cfg['refresh']=same_page
            if click_attempt is not None:click_attempt.before_press=same_page
        sender=background_input if bg else perform
        def route_label():
            # Retain only bounded categories. HWND, screen coordinates and
            # the identity of the covering window stay local to this call.
            method={'WGC':'wgc','WGC HDR':'hdr','窗口 RenderFull':'gdi'}.get(self.cam.method,'other')
            try:
                # Escape has no cursor target. Sample only the viewport centre
                # and record the sync setting without moving the cursor.
                pos=w.ClientToScreen(self.h,client_point(self.shape,(1280,720) if menu else seen.point))
                target='visible' if w.WindowFromPoint(pos)==self.h else 'covered'
            except (OSError,w.error,ValueError):target='unknown'
            return '_'.join(('menu_'+method if menu else method,'bg' if bg else 'fg',
                             'center_'+target if menu else target,'sync' if self.plan.cursor_sync else 'direct'))
        def report_focus(route,current):
            if current!=previous:
                trace_ui('daily',route,'game_foreground' if current==self.h else
                         'game_background' if previous==self.h else 'other_foreground')
        def dispatch(*args):
            if not menu and (move!='click' or not original):return sender(*args)
            route=step if menu else route_label()
            before=w.GetForegroundWindow()
            if (before!=self.h)!=bg:
                if menu:
                    cfg['attempt'].switched=True
                    trace_ui('daily',route,'switched_before_down')
                    report_focus(route,before)
                    return False
                trace_ui('daily',route,'focus_changed')
                return False
            sent=sender(*args)
            current=w.GetForegroundWindow()
            result='sent' if sent else 'not_sent'
            if menu and not sent:
                attempt=cfg['attempt']
                if attempt.switched:result='switched_after_down' if attempt.pressed else 'switched_before_down'
                elif attempt.pressed:result='unconfirmed'
            trace_ui('daily',route,result)
            report_focus(route,before if menu and current==previous else current)
            return sent
        if nav_check:
            scrolling=move in ('scroll_down','scroll_up')
            # Only the horizontal gear strip needs ten notches. The vertical
            # goals list is independent of the previously chosen dungeon.
            cfg['training_strip']=scrolling and training_strip
            cfg['goal_list']=scrolling and goal_list
            action=nav_label or ('历练 · 滚动副本列表' if scrolling else '历练 · 再来一次'
                                  if point==(810,660) else f'历练 · 副本列表点击 {point}')
            retry=False
            busy=PauseBackoff()
            op=hotel_handoff()
            if op:op.background=bool(bg)
            while True:
                if busy.count:
                    ready=reacquire_nav()
                else:
                    ready=refresh_nav(force=retry or point in ((1087,658),(994,659)))
                if not ready:
                    raise RuntimeError(f'{action} · 未能复核原目标，已取消输入')
                try:
                    sent=dispatch(self.h,move,seen,cfg,self.valid,self.shape)
                except Exception:
                    if op and attempt.pressed:op.dispatch('unknown')
                    raise
                if op and (sent or attempt.pressed):op.delivered(sent,attempt)
                if sent:break
                # Only an unequivocally unsent navigation command can wait
                # for the user's mouse. Never re-arm a handed-off dialog.
                if ((wait_cursor or (scrolling and goal_list)) and not attempt.pressed
                        and not attempt.switched and click_attempt is None
                        and (attempt.cursor_busy or attempt.cursor_wait_timeout or attempt.cursor_moved)
                        and (scrolling or move=='click') and not page_check
                        and not self.book.weekly_trial and not self.book.pending
                        and not self.book.rematch_pending and self.valid()):
                    if op:op.rechecks+=1
                    if getattr(getattr(self,'job',None),'handoff_check',None):self.job.paused=True
                    idle_wait=busy.next('navigation',task='daily')
                    self.note(busy.describe(action,idle_wait,'输入占用，尚未按下，重新核对原目标'))
                    with busy.waiting():self.wait(idle_wait)
                    attempt=cfg['attempt']=InputAttempt()
                    continue
                if op or retry or attempt.pressed or attempt.switched or attempt.cursor_wait_timeout or not self.valid():
                    if op and not op.dispatched:op.delivered(False,attempt)
                    reason=('前后台切换' if attempt.switched else '鼠标等待超时' if attempt.cursor_wait_timeout
                            else '按下后窗口状态变化' if attempt.pressed else '窗口或输入不可用')
                    raise RuntimeError(f'{action} · {reason}')
                retry=True
                self.note(f'{action}未发出，重新核对当前页面')
                self.wait(.2)
        else:
            if menu and original:step=route_label()
            age=clock()-self.stamp
            stale=age>1.1
            op=hotel_handoff()
            if op:op.background=bool(bg)
            if click_attempt is not None:cfg['attempt']=click_attempt
            elif op or menu or move=='click':cfg['attempt']=InputAttempt()
            click_retry_limit=(2 if retry_not_sent and move=='click' and not op and not menu
                               and click_attempt is None and page_check is None
                               and _active_gesture.get() is None else 0)
            click_retries=0
            while True:
                try:
                    sent=not stale and dispatch(self.h,move,seen,cfg,self.valid,self.shape)
                except Exception as exc:
                    if op and cfg['attempt'].pressed:op.dispatch('unknown')
                    if menu:
                        trace_ui('daily',step,'error_after_down' if cfg['attempt'].pressed else 'error_before_down')
                        if cfg['attempt'].pressed:
                            raise roam.ReviewRequired('日常 · 返回键已按下，结果待核对，未重复发送') from None
                        if isinstance(exc,PermissionError) or getattr(exc,'winerror',None)==5:
                            trace_ui('daily',step,'access_denied')
                            raise roam.ReviewRequired(PERMISSION) from None
                        if isinstance(exc,(OSError,w.error)):
                            raise RuntimeError('日常 · 系统未发送返回键，请核对游戏窗口') from None
                    raise
                if op:
                    if stale:op.finish('stale_frame')
                    else:op.delivered(sent,cfg['attempt'])
                elif move=='click':note_gesture(bg,sent,cfg['attempt'],stale=stale)
                if sent or click_retries>=click_retry_limit:break
                attempt=cfg['attempt']
                if (stale or attempt.pressed or attempt.switched
                        or attempt.cursor_wait_timeout or attempt.cursor_moved
                        or not self.valid()):
                    break
                click_retries+=1
                if original:
                    trace_ui('daily',route_label(),'retry_not_sent')
                self.wait(.25)
                if not self.valid():break
                age=clock()-self.stamp
                stale=age>1.1
                if stale:break
                cfg['attempt']=InputAttempt()
            if not sent:
                if menu:
                    if stale:
                        trace_ui('daily',step,'stale_frame',elapsed_ms=age*1000)
                        raise StaleFrame('日常 · 菜单画面已过期，未发送返回键')
                    if original and (binding() not in (None,original) or game_identity(self.h)!=original):
                        trace_ui('daily',step,'window_changed')
                        raise roam.ReviewRequired('日常 · 游戏窗口已变化，未继续操作')
                    if original and read_only(self.h):
                        trace_ui('daily',step,'read_only')
                        raise roam.ReviewRequired(PERMISSION)
                    # The key can already have toggled the menu even when a
                    # focus change before key-up made the sender return False.
                    if cfg['attempt'].pressed:
                        raise roam.ReviewRequired('日常 · 返回键已按下，结果待核对，未重复发送')
                    if cfg['attempt'].switched:
                        raise StaleFrame('日常 · 输入时前后台切换，未发送返回键')
                    if original:
                        from viewport import physical_shape
                        height,width=physical_shape(self.shape)
                        try:
                            if w.IsIconic(self.h):reason='minimized'
                            elif w.GetClientRect(self.h)!=(0,0,width,height):reason='resized'
                            else:reason=None
                        except (OSError,w.error):reason='window_unavailable'
                        if reason:
                            trace_ui('daily',step,reason)
                            raise StaleFrame('日常 · 游戏窗口状态变化，未发送返回键')
                    raise RuntimeError('日常 · 返回键未发出，请检查窗口状态和手动按键')
                if move in ('turn_left','turn_right','walk','near','left','right','back'):
                    raise MovementBlocked('移动未完成，请检查游戏窗口和手动按键')
                if move=='click':
                    attempt=cfg['attempt']
                    reason=('已按下，结果待核对' if attempt.pressed else
                            '识别画面过期，未按下' if stale else
                            '前后台切换，未按下' if attempt.switched else
                            '鼠标等待超时，未按下' if attempt.cursor_wait_timeout else
                            '鼠标已移动，未按下' if attempt.cursor_moved else
                            '未按下，请核对游戏窗口、手动按键和权限')
                    raise RuntimeError(f'日常 · 点击未完成 · {reason} · 输入前帧龄 {round(age*1000)} 毫秒')
                raise RuntimeError('输入未完成，请检查窗口、手动按键和权限')
        if delay:self.wait(delay)

    def click(self,x,y,*,nav_check=None,nav_label='',wait_cursor=False,page_check=None,retry_not_sent=False):
        self.send('click',(x,y),nav_check=nav_check,nav_label=nav_label,wait_cursor=wait_cursor,
                  retry_not_sent=retry_not_sent,
                  **({'page_check':page_check} if page_check is not None else {}))

    def drag(self,x1,y1,x2,y2,*,steps=20,duration=.45):
        if down(hotkey_vk()) or self.stop.is_set():
            self.stop.set()
            raise RuntimeError('已停止日常')
        if not self.valid():
            self.wait_focus()
        import win32process
        from actions import cursor_drag,same_target
        from viewport import physical_shape
        owner=win32process.GetWindowThreadProcessId(self.h)
        height,width=physical_shape(self.shape)
        reason=['cursor_or_bounds']
        def target_exists():return bool(same_target(self.h,owner))
        def safe():
            if down(hotkey_vk()) or self.stop.is_set():
                reason[0]='已停止日常'
                return False
            if not self.valid():
                reason[0]='窗口焦点或状态未就绪'
                return False
            if not target_exists():
                reason[0]='游戏窗口已变化'
                return False
            if w.IsIconic(self.h):
                reason[0]='游戏窗口已最小化'
                return False
            rect=w.GetClientRect(self.h)
            if rect!=(0,0,width,height):
                reason[0]=f'窗口尺寸变化({rect[2]}x{rect[3]}!={width}x{height})'
                return False
            return True
        if not cursor_drag(self.h,(2*x1,2*y1),(2*x2,2*y2),self.shape,safe,target_exists,
                           steps=steps,duration=duration):
            raise RuntimeError(f'日常 · 拖动未完成 · {reason[0]}')

    def coffee_click(self,point,check):
        self.send('click',point,page_check=check)

    def leave_cafe(self):
        def verify(img):
            if not active(img):return dv.cafe_exit_dialog(self.reader,img,self.shape)
        point=verify(self.frame())
        if not point:raise RuntimeError('咖啡工坊 · 页面或按钮已变化，已取消点击')
        self.coffee_click(point,verify)

    def home(self):
        def click(point,check):
            verify=lambda img:point if check(img) else None
            self.send('click',point,hotel_button=verify,nav_check=verify,nav_label='返回大世界 · 主页',wait_cursor=True)
        state=return_navigation.recover(self.frame,click,lambda:self.send('menu'),self.wait,self.note,reader=self.reader)
        if state=='menu':
            self.send('menu')
            self.page('world')

    def leave_detail(self):
        """Back out of the weekly detail page after its Confirm screen."""
        refreshed=False
        def read(img):
            state=dv.navigation(img)
            if state in ('world','menu','detail',*F2):return state
            if not state and self.book.weekly_trial and dv.weekly_returned_to_detail(self.reader,img,self.plan.name):
                return 'detail'
        for _ in range(4):
            state=read(self.frame())
            if not state:
                # After a loading screen the fallback HDR capture can stay dim
                # even when we are already in the world. Never toggle Esc blindly.
                if not refreshed and self.cam.method=='WGC HDR':
                    self.cam.close()
                    refreshed=True
                    self.wait(.35)
                state=self.stable(read,'周本退出后未确认所在页面，已停止按键',15)
            if state=='world':return
            if state=='menu':
                self.send('menu')
                self.page('world')
                return
            self.send('menu')
            self.wait(.45)
        self.home()

    def menu(self,key):
        if self.page('world','menu')=='world':
            self.send('menu')
            self.page('menu')
        def read(a):return dv.menu_point(a,key,self.reader)
        point=nav_target(self,read,'游戏菜单未显示目标入口')
        self.send('click',point,hotel_button=read,nav_check=read,wait_cursor=True)
        self.wait(.45)

    def todo(self,target):
        state=self.page('world','menu',*F2)
        if state=='menu':
            def read(a):return dv.menu_point(a,'f2',self.reader)
            point=nav_target(self,read,'游戏菜单未显示待办事项')
            self.click(*point,nav_check=read,wait_cursor=True)
        elif state=='world':self.send('todo')
        if state not in F2:
            self.wait(.46)
            state=self.page(*F2)
        if target=='training':
            self.open_training()
        elif state!=target:
            self.click(244,160,retry_not_sent=True)
            self.wait(.37)
            self.page(target)

    def open_training(self):
        if not self.valid():raise RuntimeError('历练 · 游戏窗口已变化')
        def read(img):
            if self.valid():return dv.training_tab(self.reader,img)
        point=nav_target(self,read,'历练 · 未确认顶部「历练」标签或副本列表')
        for attempt in range(2):
            if not point:break
            self.note('历练 · '+('再次点击' if attempt else '点击')+'顶部「历练」')
            self.send('click',point,1.35,nav_check=read,wait_cursor=True)
            after=nav_target(self,read,'历练 · 点击后未确认副本列表，请检查游戏画面')
            if after and max(abs(a-b) for a,b in zip(point,after))>5:
                raise RuntimeError('历练 · 标签位置变化，已停止重复点击')
            point=after
        if point:raise RuntimeError('历练 · 点击后仍停在待办事项，未能打开副本列表')
        self.note('历练 · 已进入副本列表，核对体力和所选分类')

    def received(self,source):
        # Character animation can show a transient copy of the event page.
        self.page('got',timeout=23)
        self.click(640,661,retry_not_sent=True)
        self.page(source)
        self.free+=1

    def estate(self,initial='world',*,income_retry=False):
        trace_ui('daily','phase','estate')
        self.note('一键派遣 · 检查协助总览')
        if initial=='estate_list':
            # Leave the assistance overview and enter 城市地产 from the menu so
            # the left-top property income is not skipped on list-page takeovers.
            self.note('一键派遣 · 从协助总览返回城市地产领取收益')
            self.home()
            self.menu('estate')
            initial='estate_city'
        elif initial not in dv.ESTATE:
            self.menu('estate')
        sent=set()
        book=self.book
        started=book.estate_dispatched and not income_retry
        collected=False
        for _ in range(20):
            idle_since=None
            def read(img):
                nonlocal idle_since
                pending=book.income_clicks>0 and not book.income_confirmed
                action=dv.estate_action(img,self.reader,'collect' in sent,pending,started)
                # An occupied or disabled row may have no actionable label.
                # Give the overview time to populate. Only skip a fresh list,
                # never a pending reward, roster change or dispatch result.
                if (not action and 'open' in sent and sent<={'income','income_close','open'}
                        and dv.navigation(img)=='estate_list'):
                    if idle_since is None or idle_since[0]!=self.epoch:
                        idle_since=(self.epoch,clock())
                    if clock()-idle_since[1]>=2:return ('manual',0,0)
                    return None
                idle_since=None
                if not action:return None
                if income_retry and action[0] not in ('income','income_close','open'):
                    return None
                if action[0]=='income':
                    # A receipt may fade back into a stale copy of the badge.
                    return None if book.income_confirmed else action
                if action[0] in sent:return None
                # After dispatch, the only accepted transition is an active
                # countdown with 召回. Do not issue another team or repeat.
                if started and action[0] not in ('busy','verify','income_close'):return None
                return action
            try:
                op,x,y=self.stable(read,'一键派遣 · 未确认协助画面，未重复派遣或召回',timeout=15)
            except ObservationTimeout as exc:
                if book.income_clicks and not book.income_confirmed:
                    raise roam.ReviewRequired('一键派遣 · 未确认左上角地产收益到账，请核对领取结果') from exc
                if started:
                    raise roam.ReviewRequired('一键派遣 · 未能确认派遣结果，已暂停，未重复派遣') from exc
                if income_retry or dv.estate_page(dv.gray(self.frame()))=='estate_city':
                    raise roam.ReviewRequired('一键派遣 · 未看清左上角地产收益或倒计时，请核对城市地产页') from exc
                raise
            if op=='income' and book.income_clicks>=2:
                raise roam.ReviewRequired('一键派遣 · 已两次点击左上角地产收益，仍未确认领取，已暂停')
            # Only a receipt or a verified city cooldown can confirm a claim.
            # The state of the assistance team says nothing about the income.
            if book.income_clicks and not book.income_confirmed and op in ('income_close','open','verify'):
                book.income_confirmed=True
                self.free+=1
                self.note('一键派遣 · 已确认领取左上角地产收益')
            elif op in ('open','verify') and not book.income_clicks:
                self.note('一键派遣 · 左上角地产收益还在倒计时')
            if income_retry and op=='open':
                # This pass only revisits 城市地产 to collect the left-top
                # income; never open the assistance list or dispatch again.
                self.home()
                return
            if 'collect' in sent and not collected and op in ('dismiss','offer','repeat','busy'):
                collected=True
                self.free+=1
            if op in ('busy','manual'):
                if op=='manual':
                    if dv.navigation(self.frame())!='estate_list':
                        raise roam.ReviewRequired('一键派遣 · 需要手动确认角色或奖励，已暂停')
                    self.note('一键派遣 · 没有可确认的免费操作，跳过')
                else:
                    self.note('一键派遣 · '+('派遣成功，已确认进行中' if started else '队伍正在协助，跳过'))
                self.home()
                if not book.income_confirmed and not sent.intersection(('open','verify')) and not income_retry:
                    # Starting from the report / team page can finish dispatch
                    # before we ever see 城市地产. Re-enter once from the world
                    # to collect its top-left income; the active team is left
                    # untouched and the second pass cannot dispatch again.
                    self.note('一键派遣 · 返回城市地产补领左上角地产收益')
                    Route.estate(self,'world',income_retry=True)
                return
            labels={'income':'领取左上角地产收益','income_close':'关闭地产收益页',
                    'open':'打开右侧协助总览','collect':'领取已完成的协助奖励','dismiss':'关闭奖励页',
                    'offer':'打开空闲协助','pick1':'选择第一位可用角色','pick2':'选择第二位可用角色',
                    'begin':'确认两名角色，开始 12 小时协助','repeat':'使用游戏内的一键协助或派遣按钮',
                    'verify':'返回协助总览核对派遣状态'}
            if op not in labels or (op=='repeat' and 'offer' in sent):
                raise RuntimeError('一键派遣 · 协助页面发生变化，已暂停')
            if op=='offer':
                # The same row can turn into Recall while OCR is running.
                # Do not let an old free-slot observation authorize that row.
                epoch=self.epoch
                if read(self.frame())!=(op,x,y) or self.epoch!=epoch:
                    raise roam.ReviewRequired('一键派遣 · 空位或协助按钮已变化，未打开派遣页，请手动核对')
            if op=='income' and book.income_clicks:
                self.note('一键派遣 · 补点左上角地产收益')
            else:
                self.note('一键派遣 · '+labels[op])
            sent.add(op)
            started=started or op in ('begin','repeat')
            delay=.14 if op.startswith('pick') else .9 if op=='income' else .38
            if op not in ('income','income_close','open','verify','begin','repeat'):
                self.send('click',(x,y),delay)
                continue
            def same_city_button(img,target=(op,x,y),dispatched=started):
                current=dv.estate_action(img,self.reader,income_pending=True,started=dispatched)
                if current==target:return target[1:]
            if op in ('open','verify'):
                # Only navigation can retry a refusal before DOWN. Keep the
                # city-page check after hover, even on the second attempt.
                self.send('click',(x,y),delay,nav_check=same_city_button,nav_label='一键派遣 · '+labels[op],
                          page_check=same_city_button,click_attempt=InputAttempt())
                continue
            dispatch=op in ('begin','repeat')
            attempt=InputAttempt()
            delivered=False
            try:
                self.send('click',(x,y),delay,page_check=None if dispatch else same_city_button,
                          click_attempt=attempt)
                delivered=True
            finally:
                # An exception after mouse-down (e.g. a focus switch during
                # release) must not restore the click budget on the next grab.
                if delivered or attempt.pressed:
                    if op=='income':book.income_clicks+=1
                    if dispatch:book.estate_dispatched=True
        raise RuntimeError('一键派遣 · 未能确认派遣结果')

    def stages(self):
        self.note('日常奖励 · 阶段计划')
        self.menu('plan')
        self.page('plan')
        seen=set()
        for _ in range(6):
            pt=self.stable(dv.stage_reward,'阶段计划状态不稳定')
            if not pt or pt in seen:break
            seen.add(pt)
            self.click(*pt,page_check=dv.stage_reward)
            self.received('plan')
        self.home()

    def _pass_view(self,*names,timeout=9):
        # A claim is not idempotent. Bound the observation inside page(), not
        # just the outer loop that switches tabs or dismisses overlays.
        try:
            return self.page(*names,timeout=timeout,retries=1)
        except (ObservationTimeout,StaleFrame,CaptureUnavailable) as exc:
            if 'pass_receipt' in names:
                raise roam.ReviewRequired('侦探行令领取后未确认回执，请查看奖励弹窗，未重复领取') from exc
            raise roam.ReviewRequired('侦探行令页签未识别，请手动核对') from exc

    def pass_page(self,tab):
        # Page artwork can appear while tab switching is still disabled.
        for _ in range(2):
            source=self._pass_view(*PASS)
            if source==tab:break
            point=(593 if tab=='pass_tasks' else 532,43)
            def same_tab(img,source=source):
                if dv.navigation(img)==source:return point
            self.click(*point,nav_check=same_tab,nav_label='侦探行令 · 切换页签')
            self.wait(.40)
        self._pass_view(tab)
        reason='侦探行令有红点，但未确认「一键收取」，请手动查看'
        try:return self.stable(lambda img:dv.pass_reward(img,tab,self.reader),reason)
        except (ObservationTimeout,StaleFrame,CaptureUnavailable) as exc:
            raise roam.ReviewRequired(reason) from exc

    def close_capped_pass(self):
        self.book.pass_capped=True
        self.note('大月卡 · 已达本周经验上限，关闭侦探行令')
        self.home()

    def claim_pass_tab(self,tab):
        point=self.pass_page(tab)
        if point is None or (point==dv.PASS_CAPPED and tab!='pass_tasks'):
            raise roam.ReviewRequired('侦探行令未确认是否存在待领奖励，未继续操作')
        if point==dv.PASS_CAPPED or point==():return point
        clicked=False
        for retry in range(2):
            try:
                # Refresh the frame if OCR in pass_page made the timestamp stale (>0.5s),
                # so send() never aborts with stale_frame before pressing.
                stamp=getattr(self,'stamp',0.)
                if stamp and clock()-stamp>0.5:
                    self.frame()
                def verify(img):
                    fresh=dv.pass_reward(img,tab,self.reader)
                    if same_nav_point(point,fresh):return point
                self.click(*point,page_check=verify)
                clicked=True
                break
            except (RuntimeError,OSError) as exc:
                if getattr(exc,'final',False) or self.stop.is_set():raise
                unpressed='未按下' in str(exc) and '已按下' not in str(exc)
                if unpressed and retry==0:
                    # Strictly confirmed not pressed: re-verify the tab and retry once.
                    point=self.pass_page(tab)
                    if point==dv.PASS_CAPPED or point==():return point
                    if point is None:
                        raise roam.ReviewRequired('侦探行令未确认是否存在待领奖励，未继续操作') from exc
                    continue
                if unpressed:
                    raise roam.ReviewRequired(f'侦探行令未发出「一键收取」点击，未重复领取 · {exc}') from exc
                raise roam.ReviewRequired('侦探行令领取后未能确认结果，请检查弹窗，未重复领取') from exc
        if not clicked:
            raise roam.ReviewRequired('侦探行令未发出「一键收取」点击，未重复领取')
        try:
            self.note('侦探行令 · 已点击一键收取，等待奖励回执')
            return self.pass_finish(tab)
        except (RuntimeError,OSError) as exc:
            if getattr(exc,'final',False) or self.stop.is_set():raise
            raise roam.ReviewRequired('侦探行令领取后未能确认结果，请检查弹窗，未重复领取') from exc

    def pass_track(self):
        self.note('大月卡 · 侦探行令 · 核对行录等级奖励')
        if self.claim_pass_tab('pass_track')==dv.PASS_CAPPED:
            raise roam.ReviewRequired('侦探行令行录状态异常，未继续领取')

    def pass_finish(self,tab):
        # 纪事 can grant experience directly or show a level-up overlay.
        # 行录 can show 已获得. Never confirm a purchase or a choice dialog.
        if tab not in PASS:raise ValueError('未确认行令领取页')
        overlays=set()
        views=(*PASS,'pass_up','got','pass_receipt')
        for _ in range(4):
            state=self._pass_view(*views,timeout=11)
            kind=state[0] if isinstance(state,tuple) else state
            if kind in overlays:raise roam.ReviewRequired('行令回执未关闭，未重复确认')
            if isinstance(state,tuple) and state[0]=='pass_receipt':
                point=state[1]
                epoch,shape=self.epoch,self.shape
                def receipt(img):
                    fresh=dv.pass_reward_dialog(img,self.reader)
                    if (fresh and epoch==self.epoch and shape==self.shape and
                            max(abs(a-b) for a,b in zip(point,fresh))<=3):return fresh
                fresh=receipt(self.frame())
                if not fresh:raise roam.ReviewRequired('行令回执已变化，未点击确认')
                self.note('侦探行令 · 已核对免费奖励回执，点击确认')
                self.click(*fresh,nav_check=receipt,nav_label='侦探行令 · 确认奖励回执')
                overlays.add(kind)
                continue
            if state=='got':
                self.click(640,661)
                overlays.add(kind)
            elif state=='pass_up':
                self.wait(1.2)
                if self._pass_view(*views)=='pass_up':
                    self.click(640,555)
                    overlays.add(kind)
            else:
                if state==tab:
                    def settled(img):
                        status=dv.pass_reward(img,tab,self.reader)
                        if status in ((),dv.PASS_CAPPED):return status
                    reason='侦探行令领取状态未刷新，不再重复点击'
                    try:status=self.stable(settled,reason,5)
                    except (ObservationTimeout,StaleFrame,CaptureUnavailable) as exc:
                        raise roam.ReviewRequired(reason) from exc
                    if status==dv.PASS_CAPPED:
                        return dv.PASS_CAPPED
                elif tab!='pass_tasks' or not overlays:
                    # A page transition alone is not a reward receipt. Only
                    # accept the automatic jump after a verified overlay.
                    raise roam.ReviewRequired('行录页面已变化，请手动核对')
                self.free+=1
                return
        raise roam.ReviewRequired('侦探行令结算未结束，未重复领取')

    def battle_pass(self):
        if self.book.pass_capped:return
        self.note('大月卡 · 侦探行令 · 核对纪事')
        self.menu('pass')
        capped=self.claim_pass_tab('pass_tasks')==dv.PASS_CAPPED
        if capped:
            self.note('大月卡 · 侦探行令 · 已达本周经验上限，不再领取纪事，继续核对行录')
        self.pass_track()
        if capped:return self.close_capped_pass()
        self.home()

    def collect_tiers(self):
        # Individual completed tasks award the points that unlock the gifts.
        # The next row slides into the same slot. Never click an unchanged title.
        done=set()
        for _ in range(12):
            def read(img):
                task=roam.finished_task(img,self.reader)
                return None if task and task[0] in done else task
            row=self.stable(read,'未确认城中漫游任务进度，未重复领取')
            if not row:break
            name,x,y=row
            done.add(name)
            self.note('城中漫游 · 领取活跃 · '+name)
            self.click(x,y)
            self.wait(.38)
        seen=set()
        for _ in range(5):
            step=self.stable(dv.activity_step,'未能确认活跃奖励')
            if step=='complete':return True
            if not step:return False
            level,x,y=step
            if level in seen:raise RuntimeError('活跃奖励状态未刷新')
            seen.add(level)
            self.note(f'领取 {level} 点活跃奖励')
            self.click(x,y)
            self.received('roam')
            self.stable(lambda a:True if dv.collected(a,level) else None,'未见活跃档位领取标记')
            if level==100:return True
        return False

    def gifts(self):
        # Confirmed payouts are a lower bound even if the activity list lags.
        short=self.book.confirmed<dv.ENERGY_TARGET
        coffee=short and self.plan.coffee and not self.book.leisure and not self.book.coffee_skipped
        item=short and self.plan.consumable and not self.book.item_used
        # At most one attempt per resource. Re-read activity after each change.
        for _ in range(3):
            self.note('日常活跃 · 城中漫游')
            self.todo('roam')
            full=self.collect_tiers()
            action=''
            if not full and (coffee or item):
                try:action=roam.next_task(self,coffee,item)
                except ObservationTimeout:
                    # Optional activities must not restart the daily queue or
                    # reuse an old row after the list moved during a scroll.
                    self.note('城中漫游 · 任务列表未稳定，跳过本次补活跃，不追加消耗')
            if action=='item':
                item=False
                roam.use_food(self)
                continue
            self.home()
            if action=='coffee':
                coffee=False
                self.note(f'城中漫游 · 精力未满 150，峰值营业限一局，最多 {ACTIVITY_CAP} 点空闲行程')
                if not self.valid():raise RuntimeError('游戏窗口变化，已取消咖啡')
                try:
                    self.book.leisure=roam.run_coffee(self)
                except CafeHubBlocked:
                    self.book.coffee_skipped=True
                    self.note('万能事务入口无响应，跳过本轮咖啡补活跃，未消耗空闲行程')
                    self.takeover('city_activity')
                    continue
                if self.page('world','cafe_exit',timeout=20,starting=True)=='cafe_exit':
                    self.leave_cafe()
                    self.page('world',timeout=60)
                continue
            self.note('100 点档已领' if full else '已检查当前可领档位，不等待活跃增长')
            return full

    def _setting_click(self,setup,step,owner=None):
        def same_control(img):
            if setup.propose(img)==step:return step.x,step.y
        self.send('click',(step.x,step.y),0,page_check=same_control,dropdown_owner=owner)
        setup.record(step,clock())

    def _background_setting(self,task,setup,step):
        # WM_ACTIVATEAPP(False) can dismiss the popup. Keep only the game
        # notification paired. Neither the mouse hook nor the cursor is held
        # while observing the result, and no coordinates are reused on change.
        epoch=self.epoch
        with background_dropdown(self.h,self.valid) as owner:
            self._setting_click(setup,step,owner)
            end=clock()+1.6
            while clock()<end:
                self.wait(.10)
                frame=self.frame()
                if self.epoch!=epoch or not self.last_background or clock()>=end:return
                candidate=setup.propose(frame)
                if not candidate or candidate.label!=EXPANSIONS[step.label]:
                    setup.last=None
                    setup.count=0
                    continue
                option=setup.observe(frame,clock(),candidate)
                if option:
                    self.note(task+' · 后台已确认下拉选项 · '+option.label)
                    self._setting_click(setup,option,owner)
                    return

    def setup(self,task='历练'):
        identity=vars(self).get('run_identity')
        if verified_this_run(identity):
            self.note(task+' · 本次运行已核对简化模式，跳过重复检测')
            return
        self.note(task+' · 核对简化模式和战斗辅助')
        setup=Setup()
        # The native setup verifier normally expects the expanded F1/Esc bar.
        def needs_menu(img):
            state=dv.navigation(img)
            if state in ('settings','combat','menu'):return False
            if state=='world':return dv.compact(img)
            if not state and gate_open(img,self.reader,self.plan):return True
        if self.stable(needs_menu,'未能确认大世界或战斗设置页'):
            self.send('menu')
            self.page('menu')
        end=clock()+46
        while clock()<end:
            frame=self.frame()
            step=setup.observe(frame,clock())
            if setup.ready:
                remember_verified(identity)
                self.page('world')
                self.note(task+' · 已退出战斗设置，确认回到大世界')
                return
            if step and setup.propose(self.frame())==step:
                if step.label in EXPANSIONS:
                    label=step.label+(' · 原行仍收起，复核后点箭头' if step.x==ARROW_X else ' · 等待下拉选项')
                elif setup.history and setup.history[-1].label in EXPANSIONS:
                    label='已确认下拉选项 · '+step.label
                else:label=step.label
                self.note(task+' · '+label)
                if step.label in EXPANSIONS and self.last_background and self.plan.cursor_sync:
                    self._background_setting(task,setup,step)
                elif step.label in EXPANSIONS or step.label in EXPANSIONS.values():
                    self._setting_click(setup,step)
                else:
                    self.send(step.action,(step.x,step.y) if step.x else (),0)
                    setup.record(step,clock())
            self.wait(.12)
        raise RuntimeError('未能核对自动战斗设置')

    def select(self):
        plan=self.plan
        cap=f'按余额刷，保留体力 {plan.reserve} 点' if plan.by_balance else f'预算 {plan.budget} 点'
        self.note(f'历练 · {plan.group} / {dv.target_label(plan.name)} · {cap}')
        # A switch must not re-enter the previous dungeon under the character.
        here=False if getattr(self,'switching',False) is True else approach_gate(self)
        self.switching=False
        if here:
            self.note('历练 · 已在入口，先核对当前副本')
            self.send('F')
            name,_,fee,available=stable_detail(self,'无法确认入口对应的副本')
            if name==plan.name and fee==plan.unit and available is not None:
                self.book.cap_to_balance(available)
                if self.book.left:
                    self.at_detail=True
                    return True
                self.note('体力不足一份，跳过历练')
                self.send('menu')
                self.page('world')
                return False
            self.note('历练 · 当前入口与所选副本不同，返回历练列表')
            self.send('menu')
            self.page('world')
        self.todo('training')
        def read_list(img):
            return dv.training_choice(self.reader,img,plan.group,plan.name,plan.unit)
        try:
            pt,available=nav_target(self,read_list,'分类或当前体力无法核对',same=dv.same_training_choice)
        except RuntimeError:
            try:
                self.note('历练 · 未核对分类/体力：'+
                          dv.training_diagnostics(self.reader,self.frame()))
            except Exception:
                pass
            raise
        self.book.cap_to_balance(available)
        if not self.book.left:
            self.note('体力不足一份，跳过历练')
            self.home()
            return False
        self.note(f'历练 · 当前 {available} 点，本副本最多再消耗 {self.book.left} 点')
        def category_point(img):
            if dv.scene(img)=='training':return dv.category(self.reader,img,plan.group)
        if pt:self.click(*pt,nav_check=category_point,wait_cursor=True)
        strip=plan.group=='行装整顿'
        def read_card(img):
            if dv.scene(img)!='training':return None
            if strip:
                # Reopening F2 can preserve a previous horizontal offset.
                # A scroll decision has one field so it cannot match a click.
                order=dv.GROUPS[plan.group]
                titles=self.reader.words(img,354,188,1113,236,.73,3)
                visible=[order.index(t) for t in dv.strip_titles(titles) if t in order]
                wanted=order.index(plan.name)
                if visible and wanted<min(visible):return ('scroll_up',)
                if visible and wanted>max(visible):return ('scroll_down',)
            return dv.destination(self.reader,img,plan.name) or ('scroll_down',)
        limit=14 if strip else 5
        for index in range(limit+1):
            target=nav_target(self,read_card,'副本列表未稳定')
            if len(target)==2:break
            if index==limit:raise RuntimeError(f'滚动后未找到「{plan.name}」和对应的前往按钮')
            self.send(target[0],(935,411),training_strip=strip,wait_cursor=True,
                      nav_check=lambda img,decision=target:(935,411) if read_card(img)==decision else None)
        self.click(*target,nav_check=read_card,wait_cursor=True)
        self.note(f'历练 · 已点击「{plan.name}」，等待核对副本详情或地图')
        evidence={}
        def destination(img):
            # 重案回顾 can open the tier selector directly, without a map.
            if plan.group=='重案回顾' and dv.scene(img)=='detail':
                info=dv.detail(self.reader,img,evidence)
                if info and info[0]==plan.name and info[2]==plan.unit and info[3] is not None:
                    return 'detail',info
                if info:evidence['wait']='当前副本或单份消耗与设置不符'
                return None
            evidence.clear()
            return dv.travel(self.reader,img,plan,evidence)
        reason='未确认副本详情或地图上的副本名、费用和前往按钮'
        fee_rechecks=0
        def fee_pending():
            nonlocal fee_rechecks
            if not evidence.get('cost_ocr') or evidence.get('conflict') or fee_rechecks>=3:return False
            fee_rechecks+=1
            self.note(f'历练 · {plan.name} · 地图费用未核实，仍需每份 {plan.unit} 点，未点击前往')
            return True
        try:
            dest=wait_observation(self,destination,reason,7,key='navigation',retry_if=fee_pending)
        except RuntimeError as exc:
            if str(exc)!=reason:raise
            missing=evidence.get('wait','未连续两帧确认同一目标或识别耗时过长')
            if evidence.get('cost_ocr'):
                # Export only fixed categories, never OCR fragments or screen text.
                method='split' if evidence.get('fee_split') else 'line'
                failure=('wrong_amount' if evidence.get('fee_mismatch') else
                         'conflict' if evidence.get('conflict') else 'incomplete')
                trace_ui('daily','map_fee',method+'_'+failure)
                raise roam.ReviewRequired(f'历练 · {plan.name} · {missing}，未点击前往，请手动核对地图费用后继续') from exc
            raise RuntimeError(f'历练导航未通过核对 · {plan.name} · {missing}') from exc
        if dest[0]=='detail':
            self.at_detail=True
            self.note(f'历练 · 已直接打开「{plan.name}」，核对难度和余额')
            return True
        action='前往' if dest==(994,659) else '快速移动'
        self.note(f'历练 · 已核对{plan.name}，每份 {plan.unit} 点，点击{action}')
        self.click(*dest,nav_check=lambda img:dv.travel(self.reader,img,plan),wait_cursor=True)
        if dest==(994,659):
            self.confirm_pin()
            self.follow_pin=True
        return True

    def confirm_pin(self):
        point=self.stable(lambda a:dv.pin_dialog(self.reader,a),'未确认快速移动到最近思维图钉的提示')
        self.note('历练 · 快速移动到最近的思维图钉并追踪目标')
        self.click(*point)

    def watch_gate(self,img,*,found):
        # Only count continuous time in the world after travel. A loading
        # screen or a recognized gate (including a key mismatch) resets it.
        if found or dv.navigation(img)!='world':
            self.gate_missing_since=None
            return
        now=clock()
        if self.gate_missing_since is None:
            self.gate_missing_since=now
        elif now-self.gate_missing_since>=4:
            self.job.warn_gate(self.plan.name,self.follow_pin)
            self.gate_missing_since=now

    def approach_wolf(self):
        self.note('历练 · 从思维图钉跟随狼头标记，等待开启历练')
        def read(img):
            if dv.prompt(img,'open',self.reader) or dv.clock_in_front(img):return 'open'
            target=dv.wolf_target(img,self.plan)
            # Seeing a side marker while turning is not an entrance. Keep
            # the timer running until aligned or able to walk by minimap.
            self.watch_gate(img,found=bool(target and (not target[0] or abs(target[0][0]-640)<=78)))
            return target
        # Stop on lost tracking or lack of progress. Never follow a quest distance.
        best=None
        stuck=turns=detours=moves=0
        for step in range(130):
            target=self.stable(read,'狼头标记消失，未找到开启历练提示',60 if not step else 5)
            if target=='open':return
            hud,mini=target
            distance=dv.wolf_distance(self.reader,self.frame(),hud)
            if mini:
                dx,dy=mini[0]-126,95-mini[1]
                radius=(dx*dx+dy*dy)**.5
            if hud:
                x,y=hud
            elif dy>0:
                x,y=640+int(520*dx/max(radius,1)),300
            else:raise RuntimeError('狼头标记不在前方，已停止移动')
            if abs(x-640)>78:
                if turns>=48:raise RuntimeError('未能对准狼头标记，已停止转向')
                turns+=1
                self.send('turn_right' if x>640 else 'turn_left',(x,y),.16)
                continue
            if distance is not None and (best is None or abs(distance-best)<=15) and (best is None or distance<best):
                best=distance
                stuck=0
                if moves%4==0:self.note(f'历练 · 狼王的狩猎 · 距离 {best} 米')
            # The pin is behind a fenced garden. The badge stays at the
            # minimap rim even while approaching, so check its printed metres.
            if stuck>=3 and detours<3 and best is not None and best>25 and distance==best and hud:
                detours+=1
                self.note(f'历练 · 距离 {best} 米没有缩短，尝试右侧绕行 {detours}/3')
                for _ in range(11):
                    img=self.frame()
                    if dv.prompt(img,'open',self.reader):return
                    if not dv.wolf_target(img,self.plan):break
                    self.send('right',delay=.06)
                stuck=0
                continue
            if stuck>=6 or moves>=74:raise RuntimeError('与狼头标记的距离没有缩短，已停止移动')
            stuck+=1
            moves+=1
            far=(distance is not None and distance>5) or (distance is None and mini and radius>18)
            self.send('walk' if far else 'near',delay=.23)
        raise RuntimeError('未到达狼王的狩猎入口，已停止移动')

    def enter(self,verified=None):
        plan=self.plan
        weekly=plan.group=='重案回顾'
        if not self.at_detail:
            self.open_gate()
            verified=None
        for attempt in range(2):
            if attempt or verified is None or weekly:
                verified=stable_detail(self,'无法确认历练和难度',plan.tier if attempt else 0,quota=weekly)
            name,rank,fee,available,*quota=verified
            if name!=plan.name or fee!=plan.unit or available is None:
                raise RuntimeError('副本或消耗不符，请核对')
            if plan.by_balance:
                self.book.cap_to_balance(available)
                if self.book.limit-self.book.confirmed<fee:
                    self.note('体力不足一份，跳过历练')
                    self.leave_detail()
                    self.at_detail=False
                    return False
            elif available<fee:raise RuntimeError('体力不足，未进本')
            if weekly:
                self.book.check_weekly(quota[0] if quota else None)
                self.note(f'重案回顾 · 已核对本周可收取奖励次数 {self.book.weekly_remaining}/3')
                if not self.book.weekly_remaining:
                    if plan.by_balance or self.book.training or self.book.confirmed:
                        self.note('重案回顾 · 本周次数已用完，跳过剩余周本')
                        self.leave_detail()
                        self.at_detail=False
                        return False
                    # Preserve the user's single, explicitly selected challenge.
                    self.book.weekly_trial=True
            if plan.tier in (0,rank):
                self.note(f'进入 {name} · {dv.TIER[rank]} · 现有 {available} 点')
                if weekly:
                    self.click(1110,660)
                    self.weekly_party()
                else:
                    def same_detail(img):
                        if dv.detail(self.reader,img)==verified:return (1110,660)
                    self.click(1110,660,nav_check=same_detail,nav_label='历练 · 进入副本')
                return
            if not attempt:
                self.note(f'历练 · {name} · 从{dv.TIER[rank]}切换到{dv.TIER[plan.tier]}')
                # Weekly instances have a remaining-attempts line above the tiers.
                top=116 if plan.group=='重案回顾' else 95
                self.click(106,top+54*(plan.tier-1))
        raise RuntimeError('指定难度未解锁或切换失败，未进本')

    def weekly_party(self):
        def read(a):
            return dv.weekly_start(self.reader,a) or dv.weekly_no_reward(self.reader,a)
        for attempt in range(3):
            point=self.stable(read,'未确认周本搭档和开始战斗按钮',20)
            if point!=(754,427):break
            if attempt==2:raise RuntimeError('周本无奖励提示未关闭，已停止重复确认')
            self.note('重案回顾 · 本周奖励次数已满，确认进入，仅挑战一场，不领奖')
            self.book.weekly_trial=True
            self.click(*point)
            self.wait(.85)
        self.note('重案回顾 · 沿用当前编队，开始战斗')
        self.click(*point)

    def open_gate(self):
        plan=self.plan
        self.gate_missing_since=None
        missing=f'没有找到对应的历练入口 · {plan.name}'
        if self.follow_pin and plan.name!='狼王的狩猎':
            self.note(f'历练 · 仅传送到附近的思维图钉，请手动跑到「{plan.name}」入口解锁快速移动')
            missing=f'未找到「{plan.name}」入口，请手动跑到入口解锁快速移动后重试'
        else:
            self.note('历练 · 等待传送和入口提示')
            if self.follow_pin:
                self.approach_wolf()
                self.gate_missing_since=None
        if approach_gate(self,missing):
            self.send('F')

    def battle(self,resume='',*,exit_check=None):
        trace_ui('daily','phase','battle')
        job=getattr(self,'job',None)
        options=getattr(job,'rotation_plan',None)
        director=None
        if (self.plan.auto_combat and getattr(self.plan,'assume_combat',False)
                and options and options.get('instances') and not getattr(job,'account_locked',False)):
            from rotation_driver import Director
            director=Director(options,job.assists.p.worker.journal,self.note)
        self.battle_priority=PriorityFrame(clock) if self.plan.auto_combat else None
        panel=getattr(getattr(job,'assists',None),'p',None)
        journal=getattr(getattr(panel,'worker',None),'journal',None)
        self.battle_hp=DefenseHP(journal) if self.plan.auto_combat and journal is not None else None
        try:
            return Route._battle(self,resume,director,exit_check=exit_check)
        finally:
            self.battle_priority=None
            try:
                if director:director.reset()
                if self.battle_hp:self.battle_hp.pause()
            finally:
                self.battle_hp=None
                if self.plan.auto_combat:self.attack.release()

    def _battle(self,resume,director,*,exit_check=None):
        auto=self.plan.auto_combat
        if not resume:
            self.note('历练 · 等待战斗界面，自动战斗已开启' if auto else '历练 · 请手动战斗，结束后将继续领奖')
        if auto:self.attack.end_battle()
        guard=Guard() if auto else None
        hp=vars(self).get('battle_hp')
        mode_watch=SimpleModeWatch() if auto and not director and not self.plan.assume_combat else None
        cfg=dict(auto_combat=auto,background=self.plan.background,mouse_guard=self.plan.mouse_guard,
                 cursor_sync=self.plan.cursor_sync,
                 combat_background=self.plan.combat_background,guard=self.plan.guard,dodge=self.plan.dodge)
        if director:
            cfg.update(team_rotation=self.job.rotation_plan,assume_combat=True)
            guard.upper_ray=guard.repeat_prompts=True
        permit=background_combat(cfg)
        hold_watch=HoldWatch() if permit and not director else None
        def allowed():
            return permit and self.valid(True) and w.GetForegroundWindow()!=self.h
        previous_bg=False
        reported_hold=False
        weekly=self.plan.group=='重案回顾'
        started=clock()
        end=started+(690 if weekly else 270)
        # The initial HUD was already confirmed twice. The fight can finish
        # while the entry camera hands off to this route.
        seen=2 if resume else 0
        last=started if resume else 0
        book=vars(self).get('book')
        rematch=book is not None and getattr(book,'rematch_pending',False) is True
        if rematch and resume:book.rematch_pending=False
        # A result can flicker out during the first post-click captures. The
        # original route alone can use its remaining single retry, and only
        # before the first combat HUD or a focus/geometry change.
        rematch_check=vars(self).pop('_rematch_retry',None) if rematch and not resume else None
        probe_at=started+1
        matches=0
        if resume:weekly=weekly or self.book.weekly_trial or resume=='weekly_loot'
        reward=RewardApproach(weekly)
        epoch=self.epoch
        while clock()<end:
            self.defense_band=None
            img=self.frame(permit) if auto else self.frame()
            now=clock()
            bg=permit and w.GetForegroundWindow()!=self.h
            switched=previous_bg!=bg
            if hp and (switched or self.epoch!=epoch):hp.pause()
            if hold_watch and (switched or self.epoch!=epoch):hold_watch.reset()
            if self.epoch!=epoch:
                rematch_check=None
                epoch=self.epoch
                if guard and not switched:guard.reset()
                if director and not switched:director.interrupt(now)
                reported_hold=False
                if reward.missing_since is not None or getattr(reward,'active',False):
                    reward.invalidate_view()
                else:
                    reward=RewardApproach(weekly)
                    last=now
            if switched:
                previous_bg=bg
                reported_hold=False
                self.attack.release()
                if guard:guard.switch_focus()
                reward.invalidate_view()
                if reward.manual_since is None:
                    if reward.missing_since is not None or resume=='weekly_loot':
                        self.note('历练 · 后台寻找奖励点' if bg else '历练 · 已切回前台寻找奖励点')
                    else:
                        self.note('历练 · 后台战斗' if bg else '历练 · 已切回前台')
            # A modal suppresses the combat HUD. Intercept before either the
            # attack hold or the unknown-frame reward search can send input.
            if assist_prompt.panel(img,getattr(self,'shape',None)):
                if director:director.interrupt(now)
                if guard:guard.reset()
                if hp:hp.pause()
                if hold_watch:hold_watch.reset()
                rematch_check=None
                reported_hold=False
                reward.dismiss_assist(self)
                continue
            sample_at=getattr(self,'stamp',now)
            if director:
                director.background=bool(bg)
                if switched:director.interrupt(now)
                guard.audio_hint=director.audio(self.job.assists,self.h,self.stamp)
                cue=guard.observe(img,sample_at,self.plan.dodge_ms if self.plan.dodge else 0,
                                  strip_override=self.defense_band,background=bg,enabled=cfg)
                if cue is None:
                    if hp:hp.pause()
                    director.interrupt(now,lost=True)
                    if guard.pending:
                        self.attack.release()
                        self.wait(.012)
                        continue
                elif hasattr(director.rotation,'hud_returned'):
                    director.rotation.hud_returned(now)
            else:
                cue=guard.observe(img,sample_at,prompts_only=True,strip_override=self.defense_band,
                                  background=bg,enabled=cfg) if auto else None
                if hp and cue is None:hp.pause()
            if switched and not cue:continue  # Never advance the reward route on a handoff.
            fighting=cue is not None if auto else active(img)
            if fighting:
                seen+=1
                rematch_check=None
                if seen==2 and rematch:book.rematch_pending=False
                if not getattr(reward,'timed',False):last=now
                reward.prior=None
                reward.reset_scan_feedback()
                if mode_watch and mode_watch.observe(img,now):
                    forget_verified(vars(self).get('run_identity'))
                    self.note('历练 · 疑似未开启简化模式，请在游戏战斗设置中开启')
                if seen==2:self.note('历练 · 自动循环（测试）' if director else
                                     '历练 · 自动战斗中 · 简化模式' if auto else '历练 · 手动战斗中')
                if not auto:
                    self.wait(.12)
                    continue
                status,point,move=cue
                if hp:
                    evidence=guard.trace(hp.journal,self.stamp,clock(),bg,None) if guard.details else None
                    if clock()-self.stamp<combat_frame_limit(move):
                        hp.observe(img,self.stamp,evidence)
                    else:
                        hp.pause()
                assists=getattr(getattr(self,'job',None),'assists',None)
                if move in ('guard','dodge') and assists and not assists.allow(
                        img,move,self.plan.guard,self.plan.dodge,strip_override=self.defense_band,
                        repeat=guard.details.get('decision')=='repeat'):
                    if hp:
                        hp.journal.add('defense_skipped',move=move,reason='profile_disabled',
                                       background=bool(bg),**guard.event_link())
                    move=''
                valid=allowed if bg else self.valid
                limit=combat_frame_limit(move)
                reacting=move in ('guard','dodge') and getattr(self.plan,move)
                def missed_defense():
                    if hp and reacting:
                        hp.journal.add('defense_skipped',move=move,reason='stale_frame',
                                       age_ms=round((clock()-self.stamp)*1000),
                                       background=bool(bg),**guard.event_link())
                    guard.unsent_prompt(move)
                retry_hold=False
                if hold_watch:
                    if (bg and status=='战斗中' and not move and self.attack.posted
                            and not self.attack.defend_until and clock()-self.stamp<limit):
                        retry_hold=hold_watch.observe(img,self.stamp)=='retry_hold'
                    else:
                        hold_watch.reset()
                priority=vars(self).get('battle_priority')
                if clock()-self.stamp<limit:
                    recheck=None
                    if priority and not getattr(self,'frame_adapter',None) and hasattr(self,'cam'):
                        check_cfg=dict(cfg,prompts_only=not director)
                        recheck=lambda:priority.check(self.cam,self.h,(self.h,self.epoch,not bg),
                                                      self.shape,guard,check_cfg)
                    if director and seen<2 and not reacting:
                        self.attack.release()
                        self.wait(priority.delay(self.stamp,.033) if priority else .033)
                        continue
                    if director and seen>=2:
                        dispatch=background_input if bg else perform
                        if director.control(img,self.stamp,self.reader,self.attack,dispatch,self.h,cfg,
                                lambda bg=bg,valid=valid:valid() and (w.GetForegroundWindow()!=self.h)==bg,
                                self.shape,guard,move,recheck=recheck):
                            self.wait(priority.delay(self.stamp,.033) if priority else .033)
                            continue
                    wait_repeat=(bg and not reacting and guard.details.get('decision')=='latched'
                                 and guard.bg_retries and guard.repeat_until>now)
                    options=attack_options(cfg,guard,self.stamp,clock,recheck,reacting=reacting,
                                           waiting=wait_repeat,retry=retry_hold)
                    holding=self.attack.update(self.h,bg,valid,self.shape,options,reaction=reacting,retry=retry_hold)
                    if retry_hold:
                        self.note('历练 · 角色区域静止，已重新投递后台普攻' if holding else '历练 · 后台普攻补按未发送')
                    if bg and holding and not reported_hold:
                        reported_hold=True
                        self.note('历练 · 已向后台游戏窗口发送普攻长按')
                    if reacting and clock()-self.stamp<limit:
                        dispatch=background_input if bg else perform
                        attempt=InputAttempt()
                        attempt.on_time=lambda:0<=clock()-self.stamp<limit
                        age_ms=round((clock()-self.stamp)*1000)
                        sent=dispatch(self.h,move,Seen(status,move,point),dict(cfg,holding_attack=False,attempt=attempt),valid,self.shape)
                        guard.prompt_result(move,bg,sent)
                        if hp:
                            result='sent' if sent else ('unknown' if attempt.pressed else 'not_sent')
                            row=hp.journal.add('input',move=move,label=status,background=bool(bg),
                                               pressed=bool(attempt.pressed),result=result,
                                               **guard.event_link(),**refusal(attempt))
                            hp.dispatched(row,self.stamp,getattr(attempt,'pressed_at',None),img)
                        if not sent and not attempt.pressed:guard.unsent_prompt(move)
                        retry=guard.retry_label()
                        self.note('历练 · '+status+retry+f' · 取帧后 {age_ms}ms'+(' · 已发送' if sent else ' · 输入忙，跳过本次'))
                    elif reacting:
                        missed_defense()
                else:
                    if director:director.interrupt(now)
                    missed_defense()
                    self.attack.release()
                self.wait(priority.delay(self.stamp,.033) if priority else .033)
                continue
            # Simplified mode hides the entire HUD during ultimate animations.
            # Never start an attack here or carry it onto a known page.
            if hold_watch:hold_watch.reset()
            if exit_check is not None and now>=probe_at:
                probe_at=now+.45
                settled=exit_check(img)
                if settled:
                    self.attack.release()
                    return settled
            if (auto and not director and seen>=2 and not (weekly and dv.weekly_complete(img))
                    and not dv.navigation(img) and not dv.prompt(img,'take',self.reader)
                    and clock()-self.stamp<.16 and not combat_menu_visible(img)
                    and self.attack.sustain(self.h,bg,allowed if bg else self.valid,self.shape,cfg)):
                self.wait(.05)
                continue
            self.attack.release()
            if exit_check is not None:
                if seen>=2 and now-last>8.0 and dv.navigation(img)=='world':
                    return exit_check(img) or 'world'
                if seen<2 and now>started+45:
                    raise RuntimeError('未进入战斗，已停止')
                self.wait(.12)
                continue
            if weekly and self.book.weekly_trial and dv.weekly_complete(img):
                # The completion HUD may flash before the boss death cinematic.
                self.wait(3)
                self.stable(lambda a:True if dv.weekly_complete(a) else None,'未确认周本挑战完成',35)
                return
            if resume:
                if dv.scene(img)=='claim':return
                if not reward.weekly and dv.weekly_complete(img):reward=RewardApproach(True)
            if seen<2:
                if now>started+45:
                    if rematch:raise roam.ReviewRequired(REMATCH_REVIEW)
                    raise RuntimeError('未进入战斗，已停止')
                if rematch_check and probe_at<=now<=started+10:
                    probe_at=now+.6
                    matches=matches+1 if rematch_check(img) else 0
                    if matches>=2:
                        self.note('历练 · 重新确认上局结算页，补点一次「再来一次」')
                        self.click(810,660,nav_check=rematch_check)
                        rematch_check=None
                self.wait(.12)
                continue
            if reward.step(self,img,now-last):return
        raise RuntimeError('历练战斗超时')

    def decline_weekly_reward(self):
        """Never run the payment path when the weekly trial is explicitly free."""
        if not self.book.weekly_trial or self.plan.group!='重案回顾' or self.book.pending:
            raise RuntimeError('未确认周本试跑状态，已取消操作')
        def state(img):
            if dv.weekly_complete(img):return 'completed'
            if dv.weekly_decline_confirm(self.reader,img):return 'confirm'
            if dv.scene(img)=='claim':return 'bill'
        stage=self.stable(state,'未确认周本完成或结算画面',12)
        if stage=='completed':
            self.note('重案回顾 · 靠近奖励点，打开后只选放弃奖励')
            reward=RewardApproach(True)
            start=clock()
            epoch=self.epoch
            while True:
                img=self.frame()
                if epoch!=self.epoch:
                    reward.invalidate_view()
                    epoch=self.epoch
                if dv.scene(img)=='claim' or reward.step(self,img,clock()-start):break
        if stage!='confirm':
            def decline(img):return dv.weekly_decline(self.reader,img)
            point=self.stable(decline,'未核实周本放弃奖励按钮，未消费体力',12)
            self.click(*point,nav_check=decline)
            self.note('重案回顾 · 已选放弃奖励，核对退出确认')
        def confirm(img):return dv.weekly_decline_confirm(self.reader,img)
        point=self.stable(confirm,'未核实放弃奖励并退出历练的提示，停止操作',12)
        self.click(*point,nav_check=confirm)
        self.note('重案回顾 · 确认放弃奖励并退出当前历练')
        def landed(img):
            page=dv.navigation(img)
            if page in ('world','detail','training'):return page
            info=dv.detail(self.reader,img)
            if info and info[0]==self.plan.name:return 'detail'
        result=self.stable(landed,'未核实退出结果，未重复点击',45)
        self.note('重案回顾 · 已退出周本，未领取奖励 · '+result)
        return result

    def leave_weekly_trial(self):
        self.note('重案回顾 · 无奖励挑战完成，退出副本')
        self.send('menu',delay=1.2)
        def read(a):
            state=dv.navigation(a)
            if state in ('world','detail'):return state
            if not state and dv.weekly_returned_to_detail(self.reader,a,self.plan.name):return 'detail'
            return dv.weekly_exit(self.reader,a)
        for _ in range(4):
            action=self.stable(read,'未确认周本退出画面',35)
            if action=='world':return
            if action=='detail':
                self.leave_detail()
                return
            self.click(*action,nav_check=lambda img:dv.weekly_exit(self.reader,img))
            self.wait(1)
        self.page('world',timeout=60)

    def payout(self,resumed=False,*,known=False):
        trace_ui('daily','phase','payout')
        if self.book.weekly_trial:
            self.leave_weekly_trial()
            return False
        b=wait_observation(self,lambda a:dv.bill(self.reader,a),'未识别到奖励档位和体力余额',7,
                           key='bill',still=dv.claim_balance)
        n=self.book.choice(b)
        if resumed:self.book.cap_to_balance(b.available)
        bg=getattr(self,'last_background',None)
        if not n:
            UiOperation('daily','claim','budget_guard',bg).finish('blocked')
            raise RuntimeError('剩余预算或体力不足一份，未领取')
        if n!=b.selected:
            with UiOperation('daily','multiplier','payment_verified',bg) as multiplier:
                with multiplier.gesture():self.click(876,319 if n==1 else 408)
                if not multiplier.dispatched:multiplier.dispatch('unknown')
                b=wait_observation(self,lambda a:dv.bill(self.reader,a),'领取倍率未确认',7,
                                   key='multiplier',still=dv.claim_balance)
                multiplier.finish('verified' if b.selected==n else 'no_response')
        if b.selected!=n or self.book.choice(b)!=n:raise RuntimeError('领取倍率没有切换成功，未领取')
        amount=n*b.unit
        self.note(f'历练 · {n} 倍 · 本次 {amount} 点 · 原有 {b.available} 点')
        # 重案回顾's single ×60 dialog has one fewer row, so its Claim Rewards
        # button sits slightly higher than the two-tier page's button.
        single=b.maximum==1
        training=self.book.training
        verified=not resumed or known
        items=TARGETS.get(self.book.plan.name,()) if verified else ()
        previous={}
        amounts={}
        def receipt(img):
            nonlocal previous,amounts
            value=dv.weekly_receipt(self.reader,img) if single else dv.receipt(self.reader,img)
            if items and self.reader is not None:
                fresh=dv.reward_amounts(self.reader,img,items) if value else {}
                amounts={k:v for k,v in fresh.items() if previous.get(k)==v}
                previous=fresh
            return value
        with UiOperation('daily','claim','payment_verified',getattr(self,'last_background',None)) as op, \
                roam.payment(self,'energy',amount):
            self.book.reserve(b)
            with op.gesture():self.click(754,502 if single else 510)
            if not op.dispatched:op.dispatch('unknown')
            if single:
                point=wait_observation(self,receipt,'未确认周本结算页，不重复领取',18,key='weekly_receipt')
                self.click(*point)
                def landed(a):
                    if dv.navigation(a)=='world':return 'world'
                    info=dv.detail(self.reader,a)
                    if info and info[0]==self.plan.name:return 'detail'
                state=wait_observation(self,landed,'未确认周本结算返回',20,key='weekly_return')
                self.at_detail=state=='detail'
                result=(self.plan.unit,self.book.pending//self.plan.unit)
            else:
                result=wait_observation(self,receipt,'未见历练结算，不重复领取',18,key='training_receipt')
                # The printed cost is more reliable than a false x2 badge.
                if result and result[0]==self.book.pending:
                    result=(self.plan.unit,self.book.pending//self.plan.unit)
            # Only a matching, verified normal dungeon can repeat on takeover.
            again=self.book.settle(result,amounts=amounts,verified=verified) and (not resumed or (known and not single))
            op.finish('receipt_confirmed')
        if training:
            if not verified:
                self.note('培养目标 · 接手副本名称不明，仅计入总消耗，不抵扣指定材料缺口')
            elif training.on_fixed:
                self.note(f'固定副本 · {self.plan.name} · 已用 {training.fixed_spent} 点')
            else:
                used=training.claims[self.plan.name]
                for need in training.batch.targets(self.plan.name):
                    material=ITEMS.get(need.item,need.name)
                    source='结算识别' if need.item in amounts else '单份保底估算'
                    extra=max(0,(training.before or {}).get(need.item,need.actual)-need.actual)
                    gap=max(0,need.gap-extra-training.gains[need.index])
                    self.note(f'培养目标 · {material} · {source} · 剩余缺口 {gap} · 本副本已领 {used} 份')
        self.note('历练 · '+self.book.summary())
        if single:
            if again and not self.at_detail:
                self.note('重案回顾 · 结算已返回大世界，重新选择副本并核对体力')
                return self.select()
            if not again and self.at_detail:
                self.leave_detail()
                self.at_detail=False
            return again
        if again:
            self.note(f'历练 · 预算剩余 {self.book.left} 点，选择「再来一次」')
            epoch,shape=getattr(self,'epoch',None),getattr(self,'shape',None)
            def retry_point(img):
                if getattr(self,'epoch',None)!=epoch or getattr(self,'shape',None)!=shape:return None
                bill=dv.receipt(self.reader,img)
                if bill and (bill==result or bill[0]==amount):return (810,660)
            self.book.rematch_pending=True
            self._rematch_retry=None
            self.click(810,660,nav_check=retry_point)
            # Delivery is not proof that the game consumed the button release.
            # Retry only on two fresh matching receipts, never on the claim page.
            def still_on_result():
                if not retry_point(self.frame()):return False
                self.wait(.45)
                return bool(retry_point(self.frame()))
            if still_on_result():
                self.note('历练 · 仍在同一结算页，补点一次「再来一次」')
                self.click(810,660,nav_check=retry_point)
                if still_on_result():
                    self.book.rematch_pending=False
                    raise roam.ReviewRequired('历练 · 「再来一次」未生效，本局已记账，请手动核对结算页')
            else:self._rematch_retry=retry_point
        else:self.click(470,660)
        return again

    def takeover(self,stage):
        """Finish the active screen before starting the selected daily steps."""
        for _ in range(7):
            self.note('日常接手 · '+START_PAGES[stage])
            if stage in ('got','pass_up'):
                self.click(640,661 if stage=='got' else 555)
            elif stage in ('settings','combat') and self.plan.verify_combat and self.book.left>=self.plan.unit:
                return stage,False
            elif stage=='cafe_menu':
                def verify(img):
                    if start_stage(img,self.reader,self.plan)=='cafe_menu':return (1230,42)
                self.coffee_click((1230,42),verify)
            elif stage in ('settings','combat'):
                self.click(1230,42)
            elif stage in ('return_ui','city_activity','city_affairs','bag'):
                self.home()
                return 'world',False
            elif stage=='cafe_exit':
                self.leave_cafe()
            elif stage=='assist_prompt':
                cancel_assist_prompt(self)
            elif stage=='pin':
                # It may belong to an earlier target. Cancel only this exact free travel prompt.
                self.click(526,427)
            elif stage in (*PASS,*EVENTS,'plan'):
                if stage=='pass_tasks' and self.plan.rewards:
                    def capped(img):
                        if dv.scene(img)=='pass_tasks':return dv.pass_weekly_cap(img,self.reader)
                    if self.stable(capped,'未能核对侦探行令纪事'):
                        # Never re-claim 纪事 after the weekly cap. Check
                        # unlocked 行录 rewards once from the same pass page.
                        self.pass_track()
                        self.close_capped_pass()
                        return 'world',False
                self.home()
                return 'world',False
            elif stage in ('estate_report','estate_team'):
                self.estate(stage)
                return 'world',True
            elif stage=='detail':
                verified=stable_detail(self,'无法核对当前历练详情')
                name,_,fee,available=verified
                if name==self.plan.name and fee==self.plan.unit and available is not None:
                    self.book.cap_to_balance(available)
                if name==self.plan.name and fee==self.plan.unit and available is not None and self.book.left>=fee:
                    self.at_detail=True
                    # Just verified on two fresh frames, with no intervening input.
                    with self.book.timing():
                        if self.enter(verified) is not False:
                            self.battle()
                            while self.payout(resumed=True,known=True):self.battle()
                        self.page('world',timeout=60)
                    self.at_detail=False
                    return 'world',False
                self.send('menu')
            elif stage=='result':
                # This is an old receipt, not a payment made by this run.
                self.stable(lambda a:dv.receipt(self.reader,a),'无法确认已完成的结算页')
                self.click(470,660)
                self.page('world',timeout=60)
                return 'world',False
            elif stage in IN_PROGRESS:
                if stage=='party':self.weekly_party()
                if stage!='claim':self.battle(resume='' if stage=='party' else stage)
                self.payout(resumed=True)
                self.page('world',timeout=60)
                return 'world',False
            else:
                return stage,False
            old=stage
            stage=self.page(*(s for s in START_PAGES if s!=old),timeout=60 if old=='cafe_exit' else 16,starting=True)
        raise RuntimeError('接手页面连续变化，已停止操作')

    def next_training(self):
        # Advance only from a confirmed safe page. The same ledger, including
        # the last observed balance, stays alive across dungeons and retries.
        if not self.book.advance():return False
        self.plan=self.book.plan
        if hasattr(self,'job'):self.job.plan=self.plan
        self.at_detail=self.follow_pin=False
        self.switching=True
        self.note(f'培养目标 · 切换至{self.plan.name} · 本副本上限 {self.book.left} 点'
                  f' · 总预算剩余 {self.book.limit-self.book.confirmed} 点')
        return True

    def execute(self):
        try:
            ledger=roam.resource_ledger(self)
            if self.book.pending or (ledger is not None and ledger.pending):
                raise roam.ReviewRequired('上次日常账单待核对，未继续操作')
            if self.book.rematch_pending:raise roam.ReviewRequired(REMATCH_REVIEW)
            bounty_only=(self.plan.bounty and not (
                self.plan.launch or self.plan.budget or self.plan.estate or self.plan.rewards
                or self.plan.extra_rewards or self.plan.telegraph or self.plan.companion_gift or self.plan.street_hunt))
            street_hunt_only=(self.plan.street_hunt and not (
                self.plan.launch or self.plan.budget or self.plan.estate or self.plan.rewards
                or self.plan.extra_rewards or self.plan.telegraph or self.plan.companion_gift or self.plan.bounty))
            if bounty_only or street_hunt_only:
                if bounty_only and ledger is not None and ledger.completed('bounty'):
                    return '悬赏缉录结束 · 已核对本轮进度'
                trace_ui('daily','phase','takeover')
                self._run_daily_extras(lambda step: step in self.book.completed_steps)
                if bounty_only and ledger is not None and 'bounty' not in self.book.completed_steps:
                    # A verified empty board also completes this queue item.
                    roam.checkpoint(self,'bounty')
                trace_ui('daily','phase','complete')
                return (f'悬赏缉录结束 · 共领奖 {self.free} 次' if bounty_only else '街头狩猎结束')
            trace_ui('daily','phase','start_page')
            initial=self.page(*START_PAGES,timeout=16,starting=True)
            if initial=='assist_prompt':
                # A restart on the popup is not evidence of a battle, claim or
                # world HUD. Re-identify the underlying page before any action.
                cancel_assist_prompt(self)
                initial=self.page(*(s for s in START_PAGES if s!='assist_prompt'),timeout=16,starting=True)
            if initial=='return_ui':
                self.home()
                initial='world'
            progress=self.book.training
            if progress and progress.batch.game_goals and progress.game_scan is None:
                from training_goal_scan import prepare_game_goals
                try:progress=prepare_game_goals(self,initial)
                except (RuntimeError,ValueError) as exc:
                    raise roam.ReviewRequired('游戏培养目标未核实，未启动历练 · '+str(exc)) from exc
                initial='world'
            scan=progress and progress.batch.auto_scan and progress.items
            if scan and progress.before is None:
                from training_inventory import world_scan
                if initial!='world' or self.book.confirmed:
                    raise RuntimeError('自动核对库存需从大世界开始，未继续历练')
                progress.before=world_scan(self,progress.items,progress.batch.account_uid)
                self.note(f'培养目标 · 已读取 {len(progress.before)}/{len(progress.items)} 种材料，未识别的目标跳过')
            # Only a clean world HUD and an explicitly non-spending plan may
            # resume from checkpoints. Other screens use normal takeover.
            resume=(ledger is not None and initial=='world' and not self.plan.budget
                    and not (self.plan.rewards and (self.plan.coffee or self.plan.consumable)))
            def completed(step):
                # The book survives retries of this run only. A new run or
                # another account must still satisfy the journal resume rules.
                if step in self.book.completed_steps:return True
                if not resume:return False
                try:return ledger.completed(step)
                except RuntimeError as exc:
                    raise roam.ReviewRequired(f'日常进度读取失败，已暂停 · {exc}') from exc
            dispatched=False
            if initial in ('estate_city','estate_list') and completed('estate'):
                self.home()
                initial='world'
            if initial in START_PAGES and initial not in ('world','menu','gate',*F2,'map','estate_city','estate_list'):
                trace_ui('daily','phase','takeover')
                initial,dispatched=self.takeover(initial)
            if self.plan.training and initial in ('world','menu','gate',*F2) and not self.book.left:
                self.next_training()
            if self.plan.budget and self.book.left>=self.plan.unit and not completed('training'):
                if initial=='map':
                    self.stable(lambda a:dv.travel(self.reader,a,self.plan),'当前地图与目标副本不符')
                    self.note('历练 · 从已选副本地图返回，重新核对余额和战斗设置')
                    trace_ui('daily','map_return','verified')
                    self.send('menu')
                    try:initial=self.page('world','menu',*F2,timeout=12)
                    except Exception:
                        trace_ui('daily','map_return','unconfirmed')
                        raise
                    trace_ui('daily','map_return',{'world':'world','menu':'menu'}.get(initial,'list'))
                if initial in F2:
                    self.note('历练 · 从待办事项直接接手，沿用当前游戏战斗设置')
                else:
                    if initial not in ('world','settings','combat','gate'):self.home()
                    if self.plan.verify_combat:self.setup()
                    elif self.plan.auto_combat:self.note('历练 · 沿用游戏当前战斗设置，跳过核对和修改')
                while True:
                    trace_ui('daily','phase','select')
                    if self.select():
                        with self.book.timing():
                            trace_ui('daily','phase','enter')
                            entered=self.enter()
                            while entered is not False:
                                self.battle()
                                if not self.payout():break
                                if self.plan.group=='重案回顾':entered=self.enter()
                            self.page('world',timeout=60)
                    # select() also verifies the world HUD on insufficient funds.
                    initial='world'
                    if not self.plan.training or not self.next_training():break
                if self.plan.training:
                    self.note('培养目标 · 本轮可刷目标已完成或余额不足一份 · '+self.book.summary())
            if scan and progress.claims and not progress.after:
                from training_inventory import world_scan
                wanted={n.item for n in progress.batch.needs if n.item and n.name in progress.claims}
                if wanted:
                    try:progress.after=world_scan(self,wanted,progress.batch.account_uid)
                    except RuntimeError as exc:
                        raise roam.ReviewRequired('历练后库存未核实，请手动核对 · '+str(exc)) from exc
                    _,review,report=progress.reconcile()
                    self.note('培养目标 · '+report)
                    if review:raise roam.ReviewRequired('历练后库存或掉落待核对，已暂停')
            if (progress and progress.batch.game_goals and progress.claims
                    and progress.game_after is None and not completed('training')):
                from training_goal_scan import check_refresh, collect_game_goals, describe
                try:
                    latest=collect_game_goals(self,progress.batch.account_uid,expected=progress.game_scan)
                    check_refresh(progress,latest)
                    progress.game_after=latest
                except (RuntimeError,ValueError) as exc:
                    raise roam.ReviewRequired('培养目标 · 历练后未核实最新缺口，已保留账单 · '+str(exc)) from exc
                self.note('培养目标 · 历练后剩余缺口\n'+describe(progress.game_after))
            if self.plan.budget:
                roam.checkpoint(self,'training')
                self.book.completed_steps.add('training')
            if self.plan.estate and not completed('estate'):
                if not dispatched:
                    if initial in F2:
                        self.home()
                        initial='world'
                    self.estate(initial)
                roam.checkpoint(self,'estate')
                self.book.completed_steps.add('estate')
            elif self.plan.estate:
                self.note('本轮已核对派遣，跳过重复检查')
            if self.plan.rewards:
                if initial in dv.ESTATE and not self.plan.estate:self.home()
                for step,run in (('gifts',self.gifts),('pass',self.battle_pass),('stages',self.stages)):
                    if not completed(step):
                        trace_ui('daily','phase',step)
                        run()
                        roam.checkpoint(self,step)
                        self.book.completed_steps.add(step)
            if self.plan.has_extras:
                self._run_daily_extras(completed)
            trace_ui('daily','phase','complete')
            bounty_only=(self.plan.bounty and not (
                self.plan.launch or self.plan.budget or self.plan.estate or self.plan.rewards
                or self.plan.extra_rewards or self.plan.telegraph or self.plan.companion_gift or self.plan.street_hunt))
            if bounty_only:
                return f'悬赏缉录结束 · 共领奖 {self.free} 次'
            street_hunt_only=(self.plan.street_hunt and not (
                self.plan.launch or self.plan.budget or self.plan.estate or self.plan.rewards
                or self.plan.extra_rewards or self.plan.telegraph or self.plan.companion_gift or self.plan.bounty))
            if street_hunt_only:
                return '街头狩猎结束'
            return f'日常结束 · 共领奖 {self.free} 次 · '+self.book.summary()
        finally:
            self.attack.release()
            self.cam.close()

    def _run_daily_extras(self, completed):
        import daily_extras
        import street_tasks
        steps = []
        if self.plan.extra_rewards:
            steps.append(('extra_rewards', lambda: daily_extras.run_extra_rewards(self)))
        if self.plan.telegraph:
            steps.append(('telegraph', lambda: [daily_extras.run_telegraph(self)]))
        if self.plan.companion_gift:
            steps.append(('companion_gift', lambda: [daily_extras.run_companion_gifts(self)]))
        def _combat_hook(route, tag):
            if route.plan.auto_combat:
                return route.battle(exit_check=lambda img: street_tasks.bounty_combat_settled(route, img))
        if self.plan.bounty:
            steps.append(('bounty', lambda: [street_tasks.run_bounty(self, combat_hook=_combat_hook)]))
        if self.plan.street_hunt:
            # StreetHuntRunner waits for a battle result even with automation off.
            steps.append(('street_hunt', lambda: [street_tasks.run_street_hunt(self)]))

        labels = {'extra_rewards': '额外领奖', 'telegraph': '每日发报', 'companion_gift': '同谋赠礼',
                  'bounty': '悬赏缉录', 'street_hunt': '街头狩猎'}
        for step, runner in steps:
            if self.stop.is_set():
                raise RuntimeError('已停止日常')
            if completed(step):
                continue
            trace_ui('daily', 'phase', step)
            try:
                outcomes = runner()
            except Exception as exc:
                if self.stop.is_set() or getattr(exc, 'final', False):
                    raise
                # Retrying a whole runner could resubmit a gift or an order.
                # Only retry individual inputs known not to have been sent.
                raise roam.ReviewRequired(f'日常 · {labels[step]} 中断，未重复操作 · {exc}') from exc
            if self.stop.is_set():
                raise RuntimeError('已停止日常')
            if not outcomes:
                raise roam.ReviewRequired(f'日常 · {labels[step]} 未返回结果，已暂停')
            self.free += sum(o.claimed for o in outcomes if o.step != 'street_hunt')
            self.note(daily_extras.summarize_outcomes(outcomes))
            for outcome in outcomes:
                if not outcome.ok:
                    raise roam.ReviewRequired(outcome.detail or f'日常 · {labels[step]} 结果待核对')
            if all(o.skipped for o in outcomes):
                continue
            if self.stop.is_set():
                raise RuntimeError('已停止日常')
            roam.checkpoint(self, step)
            self.book.completed_steps.add(step)


class Daily(Entry):
    gate_warning=Signal(str)

    def warn_gate(self,name,pin):
        if name in self.warned_gates or self.stop.is_set():return
        self.warned_gates.add(name)
        hint=('只到达附近的思维图钉，请跟随地图标记跑到入口，解锁快速移动。' if pin else
              '请手动靠近副本入口，首次到访需先解锁快速移动。')
        msg=f'未找到「{name}」入口。{hint}出现「开启历练」后助手会继续。'
        self.progress.emit(msg)
        self.gate_warning.emit(msg)

    def __init__(self):
        super().__init__()
        self.name = '每日任务'
        self.warned_gates=set()
        self.deferred_exit=None
        self.ledger=None
        self.attack=BasicAttack()
        self.plan=dv.Plan()
        self.close_assistant=False
        self.book=Ledger(self.plan)

    def begin(self,plan,path,folder,*,resume_identity=None):
        if self.thread and self.thread.is_alive():return False
        if resume_identity and (plan.total_budget or plan.coffee or plan.consumable):return False
        self.resume_identity=resume_identity
        self.plan=plan
        self.completed_identity=None
        self.deferred_exit=None
        self.close_assistant=False
        self.book=Ledger(plan)
        self.warned_gates.clear()
        self.start(path,folder)
        return True

    def detect(self,img,launcher,reader):
        if not launcher:
            try:
                layout=Viewport.detect(img)
                img=layout.frame(img)
            except ValueError:return Cue('idle')
            if not self.plan.launch_only:
                state=start_stage(task_frame(img),reader,self.plan,layout)
                if state=='return_ui':
                    # Login, loading and account prompts have priority over navigation.
                    cue=super().detect(img,launcher,reader)
                    if cue.kind!='idle' or cue.stage:return cue
                if state=='gate':
                    # An uninitialized/replaced ledger belongs to another plan.
                    # For the current plan, pending or exhausted budget blocks it.
                    current=getattr(self.book,'plan',None)==self.plan
                    if self.book.pending or (current and self.book.left<self.plan.unit):
                        state=''
                if state and state!='world':return Cue('resume',stage=state)
        return super().detect(img,launcher,reader)

    def stopped(self):
        return '日常已停止 · '+self.book.summary()

    def finish(self,h,identity,result):
        self.completed_identity=self.run_identity
        if not self.plan.exit_after:return result
        if self.plan.training is not None:
            # TrainingGoals belongs to the UI thread. Retain the exact window
            # identity until the final inventory and bill have been persisted.
            self.deferred_exit=(h,identity,self.run_identity)
            return result
        return self._close_game(h,identity,self.run_identity,result)

    def close_after_training(self,result):
        target=self.deferred_exit
        self.deferred_exit=None
        if not target or self.stop.is_set():return False
        def shutdown():
            try:message=self._close_game(*target,result)
            except Exception as exc:
                message=result+' · 退出未完成（'+type(exc).__name__+'），已保留助手'
            self.finished.emit(self.stopped() if self.stop.is_set() else message)
        thread=threading.Thread(target=shutdown,name='SP-training-exit',daemon=True)
        # closeEvent joins self.thread, which must always be a started worker.
        thread.start()
        self.thread=thread
        return True

    def _close_game(self,h,identity,expected,result):
        self.progress.emit(f'每日任务完成 · 3 秒后退出游戏、启动器和助手，{hotkey_name()} 取消')
        def cancel(delay):
            return self.stop.wait(delay) or down(hotkey_vk())
        note=game_exit.close_client(h,identity,expected,getattr(self,'game_launcher_path',None),
                                    cancel,self.progress.emit)
        if note:return result+' · '+note+'，已保留助手'
        self.close_assistant=True
        return result

    def loop(self,path,folder):
        if self.stop.is_set():return self.stopped()
        if self.book.pending or (self.ledger is not None and self.ledger.pending):
            trace_ui('daily','phase','bill_pending')
            raise roam.ReviewRequired('上次日常账单待核对，未重新进入游戏或继续操作')
        if self.book.rematch_pending:
            trace_ui('daily','phase','rematch_pending')
            raise roam.ReviewRequired(REMATCH_REVIEW)
        # Entry.run resets the session when the worker starts. A no-spend
        # resume must still go through Entry's original-client retry checks.
        if original:=getattr(self,'resume_identity',None):self.run_identity=original
        standalone_street=(not self.plan.launch and (self.plan.bounty or self.plan.street_hunt) and not (
            self.plan.budget or self.plan.estate or self.plan.rewards
            or self.plan.extra_rewards or self.plan.telegraph or self.plan.companion_gift))
        h=locate() if standalone_street else None
        if h:
            self.ready_owner=owner(h)
            trace_ui('daily','phase','entry_ready')
        else:
            trace_ui('daily','phase','entry')
            msg=super().loop(path,folder)
            trace_ui('daily','phase','entry_ready' if msg==READY else 'entry_incomplete')
            if msg!=READY:return msg
            if self.plan.launch_only and not self.plan.exit_after:
                self.completed_identity=self.run_identity
                return msg
            h=locate()
        if not h:return '请先进入游戏大世界，或勾选启动游戏'
        if ((self.run_identity and game_identity(h)!=self.run_identity)
                or (getattr(self,'ready_owner',None) and owner(h)!=self.ready_owner)):
            return '游戏窗口已变化，未转交每日任务'
        if read_only(h):return PERMISSION
        if self.stop.is_set():return self.stopped()
        if not self.plan.background and not focus(h):self.progress.emit('日常暂停 · 请切回游戏窗口')
        try:
            if self.plan.launch_only:return self.finish(h,owner(h),READY)
            self.progress.emit('正在核对日常起点 · 允许后台运行' if self.plan.background else '正在核对日常起点 · 请保持游戏在前台')
            route=Route(self,h)
            if ((self.run_identity and game_identity(h)!=self.run_identity)
                    or (getattr(self,'ready_owner',None) and route.identity!=self.ready_owner)):
                route.cam.close()
                return '游戏窗口已变化，未转交每日任务'
            result=route.execute()
            return self.finish(h,route.identity,result)
        except Exception:
            if self.stop.is_set():return self.stopped()
            # Entry.run rechecks this run with the original account and ledger.
            raise
