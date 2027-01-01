"""Normal combat only. All input still goes through the worker's guarded dispatcher."""
import logging
import threading
import time

import numpy as np

from actions import ComboHolds, InputAttempt, VIRTUAL, background_combat, down, other_app_focus
from combo_axis import ComboAxis, ROLE_ALIASES, role_script
from role_policy import TEAM_NAME, parse_plan
from silver_match import valid_party
from rotation_trial import (CINDERELLA, CinderellaRotation, DetectiveRotation,
                            active_slot, detective_lineup, detective_resources, exhausted_slot,
                            skill_signal as lit_skill,
                            read_portrait, read_team, same_holder)
from team_workshop import TEAMS, for_confirmed_roster, free_rotation, validate
from combat_resources import FIRE_MIN_PERCENT, gauge, reactor_full, slot_meter, slot_names, track_visible
from character_rotation import HOLDS
from resource_marks import bounce_prompt, cannon_sight, delivery_ready, delivery_wings, joint_delivery
from combat_planner import SkillState, AdaptiveRotation
from combat_party import PartyRecovery
from combat_dispatch import OffenseGate, refusal
from execution_prompt import ExecutionGate, ExecutionPause, ExecutionSignal, MAX_FRAME_GAP, resolve_interaction_key
from local_axis import parse_axis
from vision import Seen
from ui_guard import UiOperation, VisualTrace


class Charge:
    """Cancelable E hold. Defense must not wait for a full charge."""
    def __init__(self):
        self.worker=None
        self.cancel=threading.Event()
        self.sent=False
        self.attempt=None

    def begin(self,dispatch,h,cfg,valid,shape):
        self.cancel.clear()
        self.sent=False
        self.attempt=cfg.get('attempt')
        def run():
            try:
                self.sent=dispatch(h,'trial_holdE',Seen('侦探蓄力','trial_holdE'),cfg,
                                   lambda:not self.cancel.is_set() and valid(),shape)
            except Exception:
                logging.exception('长 E 输入中断')
        self.worker=threading.Thread(target=run,daemon=True)
        self.worker.start()

    def release(self):
        self.cancel.set()
        if self.worker:
            self.worker.join()
            self.worker=None


class Director:
    def __init__(self,plan,journal,emit):
        self.roster_mode=plan.get('roster') is True
        if self.roster_mode:
            # The roster branch accepts any four distinct catalogued roles.
            self.plan=parse_plan(plan)
            self.plans={}
        else:
            self.plan=validate(plan.get('selected',plan))
            self.plans={k:validate(v) for k,v in plan.get('plans',{}).items()}
            if any(k!=v['team'] for k,v in self.plans.items()):raise ValueError('编队配置不匹配')
        if self.roster_mode:
            self.name,self.expected=TEAM_NAME,None
        else:
            self.name,self.expected=TEAMS[self.plan['team']]
        # Only the built-in selector may improvise. A fixed plan or imported
        # timeline must never silently turn into a different battle mode.
        self.automatic=(plan.get('free_rotation') is True and bool(self.plans)
                        and all(p.get('adaptive') for p in self.plans.values()))
        self.pulse_at=0.
        self.defense_until=0.
        self.warning_at=None
        self.use_sound=plan.get('sound') is True
        self.round_base=max((v.get('round',0) for v in journal.snapshot()
                             if v.get('kind')=='rotation' and type(v.get('round')) is int),default=0)
        self.journal=journal
        self.emit=emit
        self.charge=Charge()
        self.holds=ComboHolds()
        self.auto_edge=None
        self.last_window=None
        self.background=None
        self.skill_op=self.switch_op=None
        self.visual=VisualTrace()
        self.previous=None
        self._bound_guard=None
        self.auto_execute=isinstance(plan,dict) and plan.get('auto_execute') is True
        self.execution=ExecutionGate()
        self.reset()

    def audio(self,assists,h,stamp):
        if (self.roster_mode or self.automatic) and self.last_window and h and self.last_window!=h:
            self.reset()
        if not self.use_sound or not assists:return None
        audio=getattr(assists,'audio',None)
        if not audio or audio.stop.is_set():return None
        import win32process
        try:
            if win32process.GetWindowThreadProcessId(h)[1]!=audio.observer.pid:return None
        except Exception:return None
        return audio.observer.hint(stamp)

    @staticmethod
    def _held_to_term(cycle, edge):
        # The physical release can precede processing the next captured frame.
        return bool(edge and edge.pressed_at is not None and edge.released_at is not None
                    and round((edge.released_at-edge.pressed_at)*1000) >= round(cycle.hold_span*1000))

    def release_holds(self,reason='中断长按'):
        self.holds.release()
        r=getattr(self,'rotation',None)
        if isinstance(r,AdaptiveRotation) and r.cycle:
            c=r.cycle
            if c.held:
                attempt=self.auto_edge
                now=time.monotonic()
                if c.rid=='1013' and c.held=='trial_mdown':
                    # A late frame can outlive a press that ended early.
                    complete=(self._held_to_term(c,attempt) if attempt and attempt.pressed_at is not None
                              else reason=='长按到时')
                    if not complete:
                        c.release_until=0.
                        if reason=='长按到时':reason='中断长按'
                if c.loading_hold:
                    # Do not inherit the maximum watchdog deadline on an
                    # early stop. A new E still needs fresh ammunition.
                    c.loading_hold=False
                    c.next_tap=now+.10
                    c.pay_sample=None
                    c.stable={}
                    r.next_cast=min(r.next_cast,c.next_tap)
                if attempt and attempt.pressed_at is not None and attempt.released_at is not None:
                    if reason=='中断长按' and self._held_to_term(c,attempt):
                        reason='长按到时'
                    self.journal.add('rotation_release',slot=r.slot,actor=c.rid,role=c.name,
                                     team=self.plan['team'],round=self.round_base+r.rounds+1,
                                     combat_action='attack' if c.held=='trial_mdown' else 'E',
                                     reason=reason,held_ms=max(0,round(
                                         (attempt.released_at-attempt.pressed_at)*1000)))
                self.auto_edge=None
            c.held=''
            c.held_until=0.
        if isinstance(r,ComboAxis):
            r.release_held()
            r.pending_release=()

    def reset(self):
        guard=getattr(self,'_bound_guard',None)
        if guard is not None and getattr(guard,'hold_check',None)==self.hold_active:
            guard.hold_check=None
        self._bound_guard=None
        self.charge.release()
        self.release_holds()
        if getattr(self,'feedback',None):
            self.finish_feedback(time.monotonic(),'战斗结束或编队变化，停止复核')
        self.end_operations()
        self.execution.reset()
        self.execution_pause=None
        self._tick_cfg=None
        self.unmatched_since=None
        self.hold_review=None
        self.hold_gap_at=None
        self.load_warning=None
        self._execute_combat=False
        self._execute_blocked=False
        self._weak_hold=False
        self.held_defense=''
        self.held_warning=None
        if getattr(self,'rotation',None):
            self.round_base+=getattr(self.rotation,'rounds',0)+1
        self.blocked_until=0.
        self.rotation=None
        self.skills=self.axis_cooldowns=None
        self.defense_resume=False
        self.resume_warning=None
        self.previous=None
        self.retry_after=None
        self.candidate=None
        self.candidate_frames=0
        self.candidate_stamp=None
        self.roster=None
        self.party=PartyRecovery()
        self.check_at=0.
        self.verified=None
        self.recheck_until=None
        self.feedback=None
        self.held_skill=False
        self.cast_bars={}
        self.feedback_sent=True
        self.feedback_stamp=None
        self.meter=self.last_meter=self.meter_at_cast=None
        self.bars=None
        self.uncertain=set()
        self.uncertain_dim=set()
        self.uncertain_at=None
        self.last_lit=None
        self.drop_frames=0
        self.q_animation=False
        self.last_seen=None

    def end_operations(self,*,keep_skill=False,keep_switch=False):
        if self.skill_op and not keep_skill:
            self.skill_op.finish('interrupted')
            self.skill_op=None
        if self.switch_op and not keep_switch:
            self.switch_op.finish('interrupted')
            self.switch_op=None
        if self.visual.op and self.visual.op.step=='charge' and not self.visual.op.dispatched:
            self.visual.op.delivered(self.charge.sent,self.charge.attempt)
        self.visual.finish('interrupted')

    def trace(self,reason,key='',**data):
        r=self.rotation
        step=r.step if r else None
        if isinstance(r,ComboAxis) and r.entry:
            data['timeline_step']=r.entry_step
        state=(reason,key,r.slot if r else None,step,data.get('timeline_step'))
        if key=='pending':state+=(data.get('warning_id'),)
        if self.previous==state and (not key or key=='pending'):return
        self.previous=state
        if self.meter and self.last_meter and r and r.slot==self.last_meter[0]:
            data.update(resource=self.meter[0],sword=self.meter[1])
            if self.bars:
                for name,value in self.bars.items():
                    if value is not None and name not in data:
                        data[name]=value
        if self.skills and r:
            now=time.monotonic()
            data.update(self.skills.summary(r.slot,now))
            if isinstance(r,AdaptiveRotation) and r.tactics:
                data.update(r.tactics.describe(now))
                if key.isdigit() or '留场普攻' in reason:
                    data['bench']=r.bench(now)
        data.update(self.action_fields(key))
        if self.automatic and r:
            data['automatic']=True
            if r.slot and r.entered and (key or reason=='切人已确认'):
                data['visit_ms']=max(0,round((time.monotonic()-r.entered)*1000))
            if getattr(r,'gravity',None) and r.gravity.job:
                data['entry_job']=r.gravity.job
            if self.bars and self.bars.get('delivery')==100:
                data['delivery']=100
            if self.bars and 'sight' in self.bars:
                data['sight']=self.bars['sight']
                if r.cycle and r.cycle.fire_started and r.cycle.rid=='1509':
                    data['volley_taps']=r.cycle.fired
                    data['rounds_verified']=r.cycle.rounds_verified
                    if r.cycle.fire_until:
                        data['rounds_pending']=r.cycle.remaining
                    for field in ('lance','heavy'):
                        data[field]=r.cycle.stable.get(field)
            if self.bars and self.bars.get('joint') is not None:
                data['joint']=self.bars['joint']
            if self.bars and self.bars.get('dial') is not None:
                data['dial']=self.bars['dial']
        self.journal.add('rotation',team='pending' if self.automatic and not r else self.plan['team'],reason=reason,key=key,
                         round=self.round_base+getattr(r,'rounds',0)+1,
                         slot=state[2],step=state[3],**data)
        if (key and key not in ('tap','pending')) or reason in ('编队不符，暂停打轴','已确认编队','切人未确认，改用普攻','已跳过力竭角色'):
            label=('自动循环 · '+self.name) if self.automatic else ('本地打轴 · '+self.name)
            self.emit(label+' · '+reason+(' · '+key if key else ''))

    @staticmethod
    def action_fields(key):
        # The archive scrubs the generic key field. Store only known combat
        # labels, never user-entered keys, macro text or the keyboard layout.
        if key in ('E','Q','holdE'):return {'skill':key}
        if key=='trial_mdown':return {'combat_action':'attack','held_skill':True}
        if key in ('trial_down:E','trial_down:Q'):return {'skill':key[-1],'held_skill':True}
        if key in ('1','2','3','4'):return {'target_slot':int(key)}
        if key in ('guard','dodge','pending','tap','attack','execute','F'):
            return {'combat_action':key}
        return {}

    def clear_sample(self,now):
        """Invalidate live readings even when a switch exits decide() early."""
        self.execution.interrupt()
        self.meter=self.last_meter=self.bars=self.last_lit=None
        self.feedback_stamp=None
        if self.feedback:self.feedback=(*self.feedback[:3],0)
        if self.skills:self.skills.pending.clear()
        if self.axis_cooldowns:self.axis_cooldowns.pending.clear()
        self.drop_frames=0
        self.uncertain_dim.clear()
        self.uncertain_at=None
        r=self.rotation
        if hasattr(r,'observe_resource'):
            r.observe_resource(now,None,None)
        elif isinstance(r,ComboAxis):
            r.sample_resource(None,None,now)

    def interrupt(self,now,*,lost=False,defense='',warning_id=None):
        brief=bool(lost and not defense and self.last_seen is not None and 0<=now-self.last_seen<=.65)
        if not brief:
            self.execution_pause=None
        r=self.rotation
        position=r.position(now) if defense and hasattr(r,'position') else {}
        c=getattr(r,'cycle',None)
        # A red warning can release a hold several frames before the dodge.
        # Keep the reason for that one release, never the button or old bars.
        warning,self.load_warning=self.load_warning,None
        review_until=0.
        if (defense in ('pending','guard','dodge','latched') and c and c.rid=='1509'
                and not c.load_retried and c.actor==r.slot and not r.target
                and not r.fallback and not self.party.missing):
            if defense=='latched':
                # A returning cue can preserve the same unfinished review.
                # It cannot grant a new load, extend a deadline or revive
                # one that a fresh magazine reading already cancelled.
                if (warning and type(warning_id) is int and warning[:3]==(warning_id,r.slot,c)
                        and warning[3]<=now<warning[4] and c.load_retry_until==warning[4]):
                    review_until=warning[4]
            elif (c.loading_hold and self.auto_edge and self.auto_edge.pressed_at is not None
                    and self.auto_edge.released_at is None and now<c.held_until):
                review_until=now+.95
            elif (type(warning_id) is int and self.hold_gap_at is not None
                  and c.charge_attempted and not c.fire_started and not r.tried
                  and self.hold_review and self.hold_review[1:3]==(r.slot,c.rid)
                  and 0<=now-self.hold_review[0]<.92 and 0<=now-self.hold_gap_at<=.25):
                # A brief HUD loss already lifted the button. Retain only
                # the original review deadline through the warning.
                review_until=self.hold_review[0]+.92
            elif (type(warning_id) is int and self.hold_gap_at is not None
                  and c.load_after_gap and now<c.load_retry_until
                  and 0<=now-self.hold_gap_at<.92):
                # The empty pair can arrive one frame before the new
                # holder pair. A dodge in that gap still owns the input.
                review_until=self.hold_gap_at+.92
            elif (warning and type(warning_id) is int and warning[:3]==(warning_id,r.slot,c)
                  and warning[3]<=now<warning[4]):
                review_until=warning[4]
            if review_until and type(warning_id) is int:
                self.load_warning=(warning_id,r.slot,c,review_until-.95,review_until)
        # Drop the physical edge immediately, even on a single missing HUD
        # frame. Only a measured *short* release can request a fresh decision.
        if not lost or defense or self.last_seen is None or now-self.last_seen>.25:
            self.hold_review=None
        elif self.hold_review:
            self.hold_gap_at=now
            self.check_at=0.
        edge=self.auto_edge
        seal=bool(c and c.rid=='1013' and c.held=='trial_mdown'
                  and c.letter_attempted and not c.letter_spent and c.bars.get('joint')==100)
        review=bool(lost and not defense and c and c.held and not c.hold_rechecked
                    and self.automatic and c.actor==r.slot and not r.target
                    and not self.party.missing and self.last_seen is not None
                    and 0<=now-self.last_seen<=.25 and not self.q_animation
                    and edge and edge.pressed_at is not None and edge.released_at is None
                    and (seal or c.loading_hold and not c.load_retried or
                         c.held=='trial_down:E' and c.rid in ('1001','1002','1013')))
        self.charge.release()
        self.release_holds('防御优先' if defense else '中断长按')
        if review and edge.released_at is not None:
            elapsed=edge.released_at-edge.pressed_at
            limit=1.15 if c.rid=='1509' else .40 if seal else .22
            if 0<elapsed<=limit:
                self.hold_review=(now,r.slot,c.rid,c.bars.get('ammo'),seal)
                self.hold_gap_at=now
                self.check_at=0.
        self.execution.interrupt()
        # A burst animation can briefly hide the HUD. A focus or capture
        # interruption must instead invalidate any later visual attribution.
        # A short flash doesn't invalidate the identity of a pending swap.
        # Its operation still needs two matching observations of the target.
        tracking=bool(self.switch_op and isinstance(r,AdaptiveRotation) and r.automatic
                      and (lost or defense) and r.target==self.expected_slot
                      and now<=r.retry_at)
        self.end_operations(keep_skill=lost or bool(defense),keep_switch=tracking)
        if not lost and not defense:
            # Keep a delivered Q eligible for two entirely new readings on
            # the same roster, but never resume an old free-team directive.
            if isinstance(r,AdaptiveRotation):r.cancel_request()
            self.defense_resume=False
            self.resume_warning=self.held_warning=None
            self.held_defense=''
        if lost and self._battle_expired(now):
            self.reset()
            return
        if defense:self.last_seen=now
        self.clear_sample(now)
        self.retry_after=None
        if self.feedback and lost and self.feedback[1]=='Q' and now-self.feedback[2]<=1.2:
            self.q_animation=True
        if not r:
            if not defense:self.candidate=None
            return
        if lost and hasattr(r,'hud_lost'):r.hud_lost(now)
        if defense:
            r.defend(now)
            if review_until and defense in ('guard','dodge','latched'):
                c.load_retry_until=review_until
            self.defense_resume=bool(position)
            self.resume_warning=warning_id if type(warning_id) is int else None
            if defense=='latched':return  # A returning warning is not another defensive input.
            if self.resume_warning:position['warning_id']=self.resume_warning
            self.trace('等待红光闪避' if defense=='pending' else '防御优先',defense,**position)
        else:
            if isinstance(r,AdaptiveRotation) and r.cycle:
                brief=lost and self.last_seen is not None and 0<=now-self.last_seen<=.65
                # A HUD flash can hide the draw after button-up. Keep only
                # its original deadline, never the press or pre-gap readings.
                arrow_until=(c.release_until if c.rid=='1013' and c.actor==r.slot and not r.target else 0.)
                r.interrupt(now,movie=lost and self.q_animation,recovery=.04 if brief else None,
                            brief_hud=brief)
                if brief and not self.q_animation and now<arrow_until:
                    c.release_until=arrow_until
            else:
                r.interrupt(now)
            if not lost:
                self.check_at=0.
                self.verified=None

    def match(self,img,now,*,fresh=False):
        if self.recheck_until is not None and now>self.recheck_until:
            self.reset()
        if not fresh and now<self.check_at:return self.rotation is not None and self.verified is not None
        found=read_team(img)
        self.check_at=now+.25
        partial=False
        if not found and self.automatic and self.roster:
            partial=self.party.partial(img,now,self.roster)
            if partial:
                found=self.roster
            elif self.party.pending:
                self.check_at=now+.08
        if not found:
            self.candidate=None
            if self.automatic and self.roster:
                # A failed check must not cost another quarter of a second
                # before we even look for a returning party.
                self.check_at=min(self.check_at,now+.06)
            if (not self.roster_mode and self.plan['team']!='free' and
                    not (self.automatic and (self.party.pending or self.party.missing)) and
                    self.verified is not None and now-self.verified<4):return True
            if (self.verified is not None or
                    self.roster_mode and self.rotation is not None and self.recheck_until is None):
                # Pause the custom script on the first missing portrait. A Q
                # movie can hide it for several seconds. Keep the same step
                # across that gap without renewing the deadline on each miss.
                self.verified=None
                self.recheck_until=now+(5. if self.roster_mode else 1.)
                if self.feedback and self.feedback[1]=='Q' and self.automatic:
                    self.recheck_until=max(self.recheck_until,self.feedback[2]+5.5)
                self.interrupt(now,lost=True)
            self.trace('等待四人头像')
            return False
        def matches(team):
            expected=TEAMS[team][1]
            return sorted(found)==sorted(expected) if expected==CINDERELLA else detective_lineup(found)==expected
        if self.roster_mode:
            timeline=self.plan.get('timeline')
            team='roster' if (valid_party(found) and
                              (not timeline or tuple(found)==tuple(timeline['team'])) and
                              all(rid in self.plan['policies'] or ROLE_ALIASES.get(rid) in self.plan['policies']
                                  for rid in found)) else None
        else:
            plans=self.plans or {self.plan['team']:self.plan}
            team=next((k for k in plans if matches(k)),None)
            if not team and self.automatic:
                generic=free_rotation(found)
                if generic:team='free'
        if not team:
            if self.rotation or self.candidate:self.reset()
            self.check_at=now+.6
            if self.automatic:
                self.trace('编队无法确认，仅点按普攻和防御')
                if self.warning_at is None or now-self.warning_at>=15:
                    self.warning_at=now
                    self.emit('自动循环 · 编队无法确认，仅点按普攻和防御')
            else:
                self.trace('编队不符，暂停打轴')
            return False
        if self.roster!=found:
            if (self.candidate!=found or team=='free' and
                    (self.candidate_stamp is None or not 0<now-self.candidate_stamp<=.8)):
                self.reset()
                self.check_at=now+.20
                self.candidate=found
                self.candidate_stamp=now
                self.candidate_frames=1
                if self.roster_mode:self.recheck_until=now+1.
                return False
            # Require one more independent team reading before allowing an
            # unlisted lineup to use skill and switch keys.
            if team=='free' and self.candidate_frames<2:
                if now-self.candidate_stamp>=.10:
                    self.candidate_frames+=1
                    self.candidate_stamp=now
                self.check_at=self.candidate_stamp+.20
                return False
            if team=='free' and now-self.candidate_stamp<.10:return False
            self.warning_at=None
            self.roster=found
            if self.roster_mode:
                runtime=self.plan
                # Read countdowns for receipts only. A custom axis still owns
                # its conditions, timing and skill order.
                self.axis_cooldowns=SkillState(found,{})
                scripts={rid:role_script(self.plan['policies'],rid,found) for rid in found}
                policy=ComboAxis(found,scripts,self.plan.get('entry') or '',
                                 self.plan.get('opener') or 0,self.plan.get('fallback') or '')
            else:
                if team=='free':
                    self.plan=runtime=generic
                    self.name,self.expected='自由编队',found
                else:
                    self.plan=plans[team]
                    self.name,self.expected=TEAMS[team]
                    runtime=for_confirmed_roster(self.plan,found)
                self.skills=SkillState(found,runtime.get('buffs',{}))
                if 'axis' in runtime:
                    policy=parse_axis(runtime['axis'],found)
                elif runtime.get('adaptive'):
                    policy=AdaptiveRotation(self.skills,automatic=self.automatic)
                else:
                    cls=CinderellaRotation if self.expected==CINDERELLA else DetectiveRotation
                    policy=cls(found)
            self.rotation=policy.configure(found,runtime)
            self.trace('已确认编队',roster=list(found))
        if self.automatic:
            r=self.rotation
            if partial:
                slot=self.party.missing
                if slot not in r.exhausted:
                    r.exhausted.add(slot)
                    if r.tactics:r.tactics.skip(slot)
                    if r.target==slot:r.skip_exhausted(now)
                    self.trace(f'已确认 {slot} 号位力竭，其余队友继续循环')
            else:
                was=self.party.missing
                self.party.full(img,now)
                if was and not self.party.missing:
                    r.exhausted.discard(was)
        self.recheck_until=None
        self.verified=now
        self.check_at=now+(.18 if self.party.missing else 2.)
        return True

    def _auto_execute_enabled(self,cfg):
        if isinstance(cfg,dict) and 'auto_execute' in cfg:
            return cfg.get('auto_execute') is True
        return self.auto_execute is True

    def _execution_security_ok(self,cfg):
        return (isinstance(cfg,dict) and cfg.get('auto_combat') is True
                and not any(cfg.get(k) for k in ('hotel','managed_task','daily_nav','prepare_combat')))

    def _execution_signal(self,img,now,rotation,slot,rid,cfg):
        use_axis=isinstance(rotation,ComboAxis) and getattr(rotation,'uses_execute',False)
        use_auto=self._auto_execute_enabled(cfg)
        cycle=getattr(rotation,'cycle',None)
        # Collect live pairs during the tail of a recovery. A new action
        # still waits for the current owner and an actual release.
        locked=0.
        if cycle:
            # An on-field execution is not a departure. Protect the actual
            # cast animation and every paid follow-up, but do not wait out
            # the additional switch cooldown on the confirmed damage dealer.
            locked=rotation.next_cast
            if slot!=rotation.slot or rotation.primary_slot(now)!=slot:
                locked=max(locked,cycle.swap_after)
            else:
                locked=max(locked,cycle.recover_until)
        # Observe the old prompt disappearing while the execution animation
        # winds down. The recovery gate below still forbids any new input.
        # The first frames of an execution can hide the old prompt. Only
        # count absences in the last observation interval of recovery.
        clearing=(cycle and self.execution.fired and locked-now<=MAX_FRAME_GAP
                  and slot==rotation.slot and not self.party.missing
                  and not self.party.pending and now>=rotation.resume)
        if (not slot or not (use_axis or use_auto) or getattr(rotation,'held',None)
                or not use_axis and slot!=rotation.slot
                or cycle and (cycle.held or cycle.remaining or cycle.next_charge or cycle.fire_until
                              or (locked-now>.22 and not clearing) or now<cycle.jump_until
                              or now<cycle.release_until or now<cycle.quench_settle_until
                              or now<cycle.joint_until
                              or now<(cycle.finish_until or 0.) or now<cycle.load_retry_until
                              or rotation.in_burst(slot,now) or rotation.fallback
                              or cycle.bars.get('sight')==100 or cycle.bars.get('joint')==100
                              or cycle.bars.get('delivery')==100 or cycle.repeat(now)
                              or rotation.volley_open(now) and not rotation.execution_between_shots(now,slot))
                or getattr(rotation,'pending_release',False) or getattr(rotation,'target',None)
                or isinstance(rotation,ComboAxis) and rotation.cycling(now)):
            self.execution.interrupt()
            return ExecutionSignal(False,None,'')
        combat=(bool(getattr(self,'_execute_combat',False))
                and self._execution_security_ok(cfg))
        blocked=bool(getattr(self,'_execute_blocked',False))
        key_label=resolve_interaction_key()
        signal=self.execution.observe(
            img,now,combat=combat,actor=(slot,rid),blocked=blocked,
            allow=key_label is not None,label=key_label or 'F')
        if cycle and (now<locked or rotation.dispatched or self.feedback):
            return ExecutionSignal(False,None,'')
        return signal

    def read_meter(self,img,slot,now,*,sampled=None):
        """Debounce the primary reading and retain all bars for this frame."""
        rid=self.roster[slot-1] if self.roster and slot and 0<slot<=len(self.roster) else None
        names=slot_names(rid)
        self.bars={}
        sword=False
        if sampled is not None:
            self.bars=dict(sampled)
        elif names==('gauge',):
            reading=gauge(img,rid)
            self.bars['gauge']=reading[0] if reading else None
            sword=bool(reading and reading[1])
            if rid=='1501':
                self.bars['sword']=(100 if sword else 0) if reading else None
        else:
            self.bars={k:slot_meter(img,rid,k) for k in names}
        primary=self.bars.get(names[0]) if names else None
        reading=(primary,sword) if primary is not None else None
        last=self.last_meter
        self.last_meter=(slot,now,reading) if reading is not None and slot else None
        self.meter=None
        if (last and reading and last[0]==slot and 0<now-last[1]<=.35
                and abs(reading[0]-last[2][0])<=15):
            self.meter=(reading[0],reading[1] and last[2][1])

    def start_feedback(self,now,key,sent,op,*,held=False):
        if self.feedback:self.finish_feedback(now,'下一技能已输入，结束复核')
        self.q_animation=False
        if isinstance(self.rotation,AdaptiveRotation):
            self.rotation.after_movie=self.rotation.movie_return=0.
        self.meter_at_cast=self.meter
        self.cast_bars=dict(self.bars or {})
        self.held_skill=held
        self.feedback=(self.rotation.slot,key,now,0)
        self.feedback_sent=bool(sent)
        cd_state=self.skills or self.axis_cooldowns
        if cd_state:cd_state.pending.pop((self.rotation.slot,key),None)
        self.skill_op=op

    def skill_feedback(self,now,slot,e,q,*,cooldowns=()):
        # Observe the icon on the original character only. A dim icon alone
        # does not prove a hit, and a still-lit Q must never trigger a replay.
        if self.feedback is None:return
        owner,key,start,dim=self.feedback
        if now<=start:return
        if self.feedback_stamp is not None:
            if now<=self.feedback_stamp:return
            if now-self.feedback_stamp>.35:self.drop_frames=dim=0
        self.feedback_stamp=now
        cycle=getattr(self.rotation,'cycle',None)
        gun=bool(self.automatic and cycle and cycle.rid=='1509' and key=='E'
                 and cycle.fire_started==start and cycle.fire_until)
        late_c4=bool(self.automatic and cycle and cycle.rid=='1011' and key=='Q'
                     and cycle.pending_q==start)
        limit=(5.5 if self.automatic else 5.) if key=='Q' and self.q_animation else (
            2.5 if gun else (1.9 if late_c4 else 1.5))
        # The first frame out of a burst may briefly light a different rim.
        # Hold the original skill open until the same second slot is seen
        # twice, as in Rotation.observe. Never credit the other slot's bars.
        if (self.automatic and owner!=slot and now-start<=limit
                and self.rotation and self.rotation.candidate!=slot):
            self.drop_frames=0
            self.feedback=(owner,key,start,0)
            return
        # Chain speed can decay on its own, and switching to a firearm
        # does not spend a round until an attack. Only use a direct E cost.
        rid=self.roster[owner-1] if self.roster and 0<owner<=len(self.roster) else None
        full_bounce=(rid=='1505' and self.meter_at_cast and self.meter_at_cast[0]==100
                     and self.meter and self.meter[0]==0)
        if (owner==slot and key=='E' and not self.held_skill
                and (rid in ('1001','1002','1006','1501','1502') or full_bounce)
                and self.meter_at_cast and self.meter
                and self.meter_at_cast[0]-self.meter[0]>=15):
            self.drop_frames+=1
        else:
            self.drop_frames=0
        jump=(self.automatic and self.feedback_sent and cycle and cycle.actor==owner
              and rid=='1505' and key=='E' and not self.held_skill
              and self.rotation.dispatched==(owner,key,start))
        # At low frame rates the second fresh sample may straddle the
        # normal timeout. Only an actual dial pair can complete that check.
        launch=(jump and cycle.count==1 and now<cycle.jump_until
                and self.cast_bars.get('dial') is None and cycle.dial_pair(now,e))
        if owner!=slot or (now-start>limit and not launch):
            self.finish_feedback(now,'切人，停止复核' if owner!=slot else '未确认图标变化')
            return
        signal=e if key=='E' else q
        if gun:
            # E stays lit while aiming. The new sight, not a transient
            # icon dim or an input count, acknowledges the stance change.
            if not (cycle.stable.get('sight')==100 and 'lance' in cycle.stable
                    and 'heavy' in cycle.stable and cycle.shots_left()):
                return
            reason='已确认枪炮瞄准'
        elif launch:
            # The ordinary launch leaves E bright and does not move the bar.
            reason='跃击转盘已出现'
        elif (jump and cycle.count>=2 and self.cast_bars.get('dial') is True
              and self.meter_at_cast and self.meter
              and self.meter[0]-self.meter_at_cast[0] in (25,50)):
            # Two matching quarter-step readings, never sugar or input.
            reason='蓬松度已增加'
            if self.meter[0]==100:
                cycle.full_dial(now)
        elif (self.automatic and cycle and cycle.actor==owner and key=='E'
              and self.held_skill and rid in ('1001','1002')
              and self.cast_bars.get('charge')==100 and cycle.stable.get('charge')==0):
            reason='已确认势能清空'
        elif (self.automatic and cycle and cycle.actor==owner and rid=='1013' and key=='E'
              and self.held_skill and self.cast_bars.get('delivery')==100
              and self.cast_bars.get('joint')==0 and cycle.stable.get('joint')==100):
            reason='联合送递已亮起'
        elif (self.automatic and cycle and cycle.actor==owner and rid=='1013' and key=='E'
              and not self.held_skill and self.cast_bars.get('delivery')!=100
              and cycle.stable.get('delivery')==100):
            reason='多线送递已亮起'
        elif self.drop_frames>=2:
            reason='资源条连续下降'
        elif (jump and self.meter_at_cast and (self.meter_at_cast[0]==100
              or cycle.count>=2 and now-start<.80)):
            # A transient dim can precede a gain. The enhanced jump needs
            # its actual cost even when E stays dark.
            return
        elif (self.automatic and self.feedback_sent and rid in ('1001','1002')
                and key=='E' and not self.held_skill and self.meter_at_cast
                and self.meter_at_cast[0] > 0 and not signal and key not in cooldowns
                and now-start < .80):
            # A dim glyph can precede the first spent pip by half a second.
            # Preserve the receipt during the existing .85 s recovery. A
            # measured drop above still resolves immediately. A dim icon
            # alone must never enable a second shot.
            self.feedback=(owner,key,start,1 if signal is False else 0)
            return
        elif key in cooldowns and not signal:
            reason='已连续核对技能冷却'
        elif signal is None or signal:
            self.feedback=(owner,key,start,0)
            return
        elif not dim:
            self.feedback=(owner,key,start,1)
            return
        elif (self.automatic and key=='Q' and now-start<=limit-.15 and (
                (self.skills and (owner,'Q') in self.skills.pending) or
                (self.q_animation and rid in ('1001','1002') and now-start>=3.
                 and isinstance(self.rotation,AdaptiveRotation)
                 and self.rotation.movie_return and now-self.rotation.movie_return<.25))):
            self.feedback=(owner,key,start,1)
            return
        else:
            reason='图标已连续两帧变暗'
        if self.feedback_sent:
            if self.skills and key=='Q':self.skills.confirm_q(owner,start)
            if hasattr(self.rotation,'confirm'):
                self.rotation.confirm(now,owner,key,start,resource=reason=='资源条连续下降')
        self.finish_feedback(now,reason)

    def finish_feedback(self,now,reason):
        owner,key,start,_=self.feedback
        if isinstance(self.rotation,AdaptiveRotation):self.rotation.end_feedback(owner,key,start)
        op,self.skill_op=self.skill_op,None
        if op:
            op.finish({'图标已连续两帧变暗':'icon_dim','资源条连续下降':'resource_drop',
                       '已连续核对技能冷却':'cooldown','已确认枪炮瞄准':'stance_ready',
                       '跃击转盘已出现':'stance_ready','蓬松度已增加':'increased',
                       '多线送递已亮起':'stance_ready','联合送递已亮起':'stance_ready',
                       '已确认势能清空':'resource_drop',
                       '切人，停止复核':'character_changed','未确认图标变化':'timeout'}.get(reason,'unconfirmed'))
        state=self.skills or self.axis_cooldowns
        extra={}
        if self.held_skill:extra['held_skill']=True
        if state and reason=='已连续核对技能冷却':
            extra['cd_seconds']=round(max(0.,state.ends.get((owner,key),0.)-now),1)
        before=self.meter_at_cast[0] if self.meter_at_cast else None
        after=self.meter[0] if self.meter and self.last_meter and self.last_meter[0]==owner else None
        if reason=='已确认势能清空':
            before,after=100,0
        self.journal.add('skill_feedback',slot=owner,key=key,skill=key,reason=reason,team=self.plan['team'],
                         delivered=self.feedback_sent,**extra,before=before,after=after,
                         round=self.round_base+getattr(self.rotation,'rounds',0)+1,
                         elapsed_ms=round((now-start)*1000),**(op.link() if op else {}))
        self.feedback=self.meter_at_cast=self.feedback_stamp=None
        self.cast_bars={}
        self.held_skill=False
        self.feedback_sent=True
        self.drop_frames=0

    def _review_short_hold(self,now,slot,rid,e):
        """Never replay an edge. A new charge needs its original unspent HUD."""
        start,owner,role,ammo,seal=self.hold_review
        r=self.rotation
        c=getattr(r,'cycle',None)
        if (not c or not 0<now-start<=.92 or slot!=owner or rid!=role or c.actor!=slot
                or r.target or r.fallback or self.party.missing or c.hold_rechecked
                or self.verified is None or self.hold_gap_at is None
                or not 0<=self.verified-self.hold_gap_at<=.25):
            self.hold_review=None
            return
        # Allow the missing-HUD burst to pass. Every new gap clears the
        # samples, but never extends the overall deadline for this visit.
        if rid=='1509':
            available=c.stable.get('lance')==c.stable.get('heavy')==0
            changed=any((c.bars.get(k) or 0)>0 for k in ('lance','heavy','sight'))
        elif seal:
            available=c.stable.get('joint')==100
            changed=c.letter_spent or c.bars.get('joint') not in (None,100)
        elif rid=='1013':
            available=e is True and c.stable.get('delivery')==100
            changed=c.bars.get('joint')==100 or e is False
        else:
            available=(ammo is not None and e is True and c.stable.get('charge')==100
                       and c.stable.get('ammo')==ammo)
            changed=(e is False or c.bars.get('charge') not in (None,100)
                     or c.bars.get('ammo') not in (None,ammo))
        if changed:
            self.hold_review=None
            return
        if not available or now-self.hold_gap_at<.20:
            return
        self.hold_review=None
        if rid=='1509':
            # The gap can span several missing frames. Once the owner is
            # back, a warning must still respect the first gap's deadline.
            self.hold_gap_at=start
            c.load_retry_until=now+.36
            c.load_after_gap=True
        elif seal:
            c.letter_attempted=False
        else:
            # The edge ended early. A new decision must still pass the
            # ordinary icon pair, skill policy and live input checks.
            c.charge_attempted=False
            r.next_cast=min(r.next_cast,now)
        c.hold_rechecked=True
        self.trace('战斗画面已恢复，重新核对蓄力')

    def hold_active(self,img,now=None):
        """Confirm an already-owned 1509 load or 1013 hold on this exact frame.

        Weak HUD evidence only maintains an unreleased physical edge within its
        original deadline; it can never initiate a hold, tap, skill or switch.
        """
        if (not self.automatic or not isinstance(img,np.ndarray)
                or img.shape!=(720,1280,3) or img.dtype!=np.uint8):
            return False
        if now is None:
            now=time.monotonic()
        r=self.rotation
        c=getattr(r,'cycle',None)
        edge=self.auto_edge
        if (not isinstance(r,AdaptiveRotation) or not c or not self.roster
                or len(self.roster)!=4 or self.verified is None
                or r.slot not in (1,2,3,4) or c.actor!=r.slot or r.target or r.fallback
                or self.party.missing or self.q_animation or not c.held
                or self.last_seen is None or not 0<now-self.last_seen<=.45
                or now>=c.held_until or not edge or edge.released_at is not None):
            return False
        if edge.pressed_at is not None and (
                not 0<=now-edge.pressed_at<c.hold_span or self._held_to_term(c,edge)):
            return False
        loading=c.rid=='1509' and c.loading_hold and c.held=='trial_mdown'
        delivery=(c.rid=='1013' and not c.loading_hold and
                  (c.held=='trial_down:E' or c.held=='trial_mdown' and c.letter_attempted))
        if not (loading or delivery):
            return False
        if loading and edge.holder_at is not None and not 0<=now-edge.holder_at<=.45:
            return False
        import cv2
        from combat import hud_scores
        from hotel import score
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        guard,dash,e,q,hp,task=hud_scores(gray)
        if not (score(gray,'clock')>.68
                or max(guard,dash)>.55 and max(hp,task)>.55
                or hp>.70 and max(guard,dash,task)>.46):
            return False
        if loading:
            if (cannon_sight(img) or slot_meter(img,'1509','lance') not in (0,33,67,100)
                    or slot_meter(img,'1509','heavy') not in (0,100)):
                return False
        elif c.held=='trial_mdown':
            if joint_delivery(img) not in (0,100):
                return False
        elif not (delivery_ready(img) or delivery_wings(img) or joint_delivery(img) in (0,100)):
            return False
        if read_team(img)!=tuple(self.roster):
            return False
        slot=active_slot(img)
        if slot is not None:
            return slot==r.slot
        return same_holder(img,r.slot,self.roster,loading=loading,charging=delivery)

    def _battle_expired(self,now):
        if self.last_seen is None or now-self.last_seen<=5.:
            return False
        # Watch the accepted Q, not the frame before dispatch. A long movie
        # may keep the visit alive, never input permission or cached readings.
        return not (self.automatic and self.q_animation and self.feedback
                    and self.feedback_sent and self.feedback[1]=='Q'
                    and 0<=now-self.feedback[2]<=5.5)

    def decide(self,img,now,reader):
        if self._battle_expired(now):self.reset()
        # A single quiet frame between a red cue and its dodge does not
        # disarm the original warning. A new owner or expiry always does.
        if self.load_warning:
            _,owner,cycle,first,expiry=self.load_warning
            if (not first<=now<expiry or getattr(self.rotation,'cycle',None) is not cycle
                    or self.rotation.slot!=owner or cycle.load_retried):
                self.load_warning=None
        self.last_seen=now
        if not self.match(img,now):
            self.charge.release()
            if self.automatic or self.roster_mode:
                self.release_holds()
                # Let a real opener take the first input. A persistently
                # unrecognised team can still use the rate-limited fallback.
                if self.unmatched_since is None:self.unmatched_since=now
                if self.rotation or self.candidate or now-self.unmatched_since<.5:
                    return 'idle'
            return None
        self.unmatched_since=None
        r=self.rotation
        if isinstance(r,AdaptiveRotation) and r.tactics:r.expire_request(now)
        slot=(active_slot(img,unavailable=self.party.missing) if self.party.missing
              else active_slot(img))
        # same_holder can continue an already owned press through a
        # portrait effect. It cannot attest to a new interaction.
        direct_slot=slot
        pause=self.execution_pause
        if pause:
            state=(pause.observe(img,now,slot) if self.automatic and isinstance(r,AdaptiveRotation)
                   and r.cycle and r.slot==pause.slot and not r.target and not self.party.missing else '')
            if state=='paused':
                self.clear_sample(now)
                r.lit=None
                self.trace('处决动画，等待计时恢复')
                return 'idle'
            if state!='checking':
                self.execution_pause=None
                if state=='resumed':
                    # The first returning frame has no stable ammunition
                    # pair. Do not treat that as an empty skill and leave.
                    r.next_cast=max(r.next_cast,now+.06)
                    if direct_slot==pause.slot:
                        r.cycle.execution_refill=(now,pause.ammo)
                    self.trace('计时已恢复，复核当前角色和资源')
        if (not slot and self.automatic and isinstance(r,AdaptiveRotation)
                and r.slot and not r.target and not r.fallback and not self.party.missing
                and r.cycle and r.cycle.actor==r.slot):
            c=r.cycle
            charging=bool(c.held and not c.loading_hold)
            if (not charging or c.rid in ('1001','1002','1013')) and same_holder(
                    img,r.slot,self.roster,loading=c.loading_hold,charging=charging):
                slot=r.slot
        if isinstance(r,AdaptiveRotation) and r.cycle and r.cycle.held:
            c=r.cycle
            edge=self.auto_edge
            if not slot:
                self.interrupt(now,lost=True)
                self.trace('等待主控头像')
                return 'idle'
            if slot!=r.slot:
                self.release_holds()
                c.held=''
                c.release_until=0.
                if self._weak_hold:
                    self.interrupt(now,lost=True)
                    return 'idle'
            elif now>=c.held_until or self._held_to_term(c,edge):
                self.release_holds('长按到时')
                if self._weak_hold:
                    return 'idle'
            elif edge and (edge.released_at is not None or
                           c.loading_hold and edge.holder_at is not None and now-edge.holder_at>.45):
                # The watchdog already lifted the physical edge. Don't
                # simulate the rest of a charge or replay it after a pause.
                self.release_holds('中断长按')
                r.interrupt(now)
                return 'idle'
            else:
                self.execution.interrupt()
                if c.loading_hold:
                    steel=slot_meter(img,c.rid,'lance')
                    heavy=slot_meter(img,c.rid,'heavy')
                    self.read_meter(img,slot,now,sampled={'lance':steel,'heavy':heavy})
                    status=c.load_status(now,steel,heavy)
                    if status:
                        self.release_holds(status)
                        self.trace('汀思黎，'+status,lance=steel,heavy=heavy)
                    elif edge:
                        edge.holder_at=now
                return 'idle'
        if self._weak_hold:
            self.interrupt(now,lost=True)
            return 'idle'
        if isinstance(r,ComboAxis) and (r.pending_release or not slot or r.slot and slot!=r.slot):
            self.release_holds()
        if not slot or r.fallback:
            self.clear_sample(now)
        if (hasattr(r,'skip_exhausted') and r.target and slot!=r.target
                and exhausted_slot(reader,img,r.target)):
            self.clear_sample(now)
            self.retry_after=None
            r.fallback=False
            r.skip_exhausted(now)
            self.trace('已跳过力竭角色')
            return 'idle'
        if r.fallback:
            if (self.automatic and isinstance(r,AdaptiveRotation) and r.target and slot
                    and slot==r.slot and self.verified is not None):
                if self.retry_after!=slot:
                    self.retry_after=slot
                    return 'idle'
                self.retry_after=None
                if self.verified!=now and (not self.match(img,now,fresh=True) or self.verified!=now):
                    return 'idle'
                target=r.target
                if not target or target in r.exhausted:
                    return 'idle'
                r.defer_switch(now)
                self.trace('切人未确认，重新选择队友',target=target)
                return 'idle'
            self.trace('切人未确认，改用普攻')
            # A late slot change or a manual handoff can recover without
            # restarting the opener or blindly sending a third retry.
            if not r.target or not slot or slot==r.slot:
                self.retry_after=None
                return None
            if self.retry_after!=slot:
                self.retry_after=slot
                return None
            self.retry_after=None
            r.fallback=False
            r.interrupt(now)
            self.trace('已检测到换人，复核后续轴')
            return None
        if self.charge.worker:
            if self.charge.worker.is_alive() and slot in (None,1):
                if slot is None:
                    r.resources=None
                    r.observe(now,None,False,False)
                return 'idle'
            if slot and slot!=1:r.hold_until=0.
            self.charge.release()
            charge=self.visual.op
            if charge and charge.step=='charge':
                charge.delivered(self.charge.sent,self.charge.attempt)
                self.visual.start=now
            if not self.charge.sent and not getattr(self.charge.attempt,'pressed',False):
                r.hold_until=0.
                r.failures+=1
                self.trace('蓄力未按下，重新核对',**(charge.link() if charge else {}))
            else:
                self.trace('长 E 已松开，复核势能','holdE',sent=self.charge.sent,
                           pressed=getattr(self.charge.attempt,'pressed',False),**(charge.link() if charge else {}))
        if not slot:
            if self.hold_review and 0<=now-self.hold_review[0]<=.25:
                self.hold_gap_at=now
                self.check_at=0.
            else:
                self.hold_review=None
            if isinstance(r,DetectiveRotation):r.resources=None
            if self.skills:self.skills.pending.clear()
            if self.axis_cooldowns:self.axis_cooldowns.pending.clear()
            if self.feedback:
                self.feedback=(*self.feedback[:3],0)
                if self.feedback[1]=='Q' and now-self.feedback[2]<=1.2:self.q_animation=True
            r.observe(now,None,False,False)
            self.trace('等待主控头像')
            return 'idle' if self.automatic or self.roster_mode else None
        rid=self.roster[slot-1]
        if isinstance(r,ComboAxis):
            r.sample_resource(img,slot,now)
            self.read_meter(img,slot,now,sampled=r.slots)
        else:
            # The gauge reader also measures the sword. Require its own
            # landmark just as slot_meter does for the plain numeric bars.
            frame=None if 'gauge' in slot_names(rid) and not track_visible(img,rid) else img
            self.read_meter(frame,slot,now)
        if isinstance(r,DetectiveRotation):
            r.resources=detective_resources(img,self.bars) if slot==1 else None
        e,q=(lit_skill(img,rid,k,use_ring=self.roster_mode) for k in 'EQ')
        if self.automatic and rid=='1509':
            self.bars['sight']=100 if cannon_sight(img) else 0
        if self.automatic and rid=='1013':
            # E needs illuminated wings. The charged attack instead needs
            # the centre seal and is available even when E is dark.
            self.bars['joint']=joint_delivery(img)
            if e is not False and delivery_ready(img):
                self.bars['delivery']=100
                e=True
        if self.automatic and rid=='1505' and (r.cycle.jump_end > now or not r.cycle.count):
            # Keep an absent dial distinct from a pointer outside the arc.
            if r.cycle.jump_full:
                self.bars['dial']=bounce_prompt(img,full=True) if self.bars.get('fluff')==100 else None
            else:
                self.bars['dial']=bounce_prompt(img)
        raw_e,raw_q=e,q
        if isinstance(r,AdaptiveRotation) and r.cycle:
            arrow=rid=='1013' and r.cycle.actor==slot and r.cycle.release_until
            r.observe_resource(now,slot,self.bars,reactor=reactor_full(img))
            if arrow and not r.cycle.release_until:
                spent=r.cycle.letter_spent
                self.trace('梭闪，联合送递已消耗' if spent else '梭闪，联合送递消耗未确认',
                           letter_spent=spent,before=100,after=r.cycle.stable.get('joint'))
        elif hasattr(r,'observe_resource'):r.observe_resource(now,slot,self.bars)
        cd_state=self.skills or self.axis_cooldowns
        bright=tuple(k for k,lit in (('E',e),('Q',q)) if lit)
        cooldowns=cd_state.observe(img,slot,now,bright=bright) if cd_state else ()
        if (self.q_animation and self.feedback and self.feedback[0]==slot
                and isinstance(r,AdaptiveRotation) and r.cycle and not r.after_movie):
            r.movie_return=now
            r.after_movie=min(self.feedback[2]+5.5,now+.75)
        self.skill_feedback(now,slot,e,q,cooldowns=cooldowns)
        if 'E' in cooldowns:e=False
        if 'Q' in cooldowns:q=False
        if self.skills:
            self.skills.record_icons(slot,now,e,q)
            self.skills.uncertain=self.uncertain
            if self.meter and self.roster[slot-1]=='1501':
                in_burst=(getattr(r,'burst_end',0)>now or
                          (isinstance(r,AdaptiveRotation) and r.in_burst(slot,now)))
                if not in_burst and self.meter[0]<FIRE_MIN_PERCENT and e:e=None
            # A policy veto is not a dark icon. In particular it must not
            # rearm an ultimate or count towards an empty visit.
            if e and not self.skills.ready(slot,'E',now):e=None
            if q and not self.skills.ready(slot,'Q',now):q=None
        if self.uncertain:
            if self.uncertain_at is None or not 0<now-self.uncertain_at<=.35:
                self.uncertain_dim.clear()
            self.uncertain_at=now
            if (not slot or getattr(r,'target',None)
                    or now<getattr(r,'resume',0.)
                    or slot!=getattr(r,'candidate',slot)):
                self.uncertain_dim.clear()
            else:
                dark={(slot,k) for k,lit in (('E',raw_e),('Q',raw_q))
                      if lit is False or k in cooldowns}
                self.uncertain-=self.uncertain_dim & dark
                self.uncertain.difference_update((slot,k) for k in cooldowns)
                self.uncertain_dim=dark & self.uncertain
            if e and (slot,'E') in self.uncertain:e=None
            if q and (slot,'Q') in self.uncertain:q=None
        self.last_lit=(raw_e,raw_q)
        if self.hold_review:
            self._review_short_hold(now,slot,rid,e)
            if self.hold_review:
                self.execution.interrupt()
                return 'idle'
        cfg=getattr(self,'_tick_cfg',None) or {}
        execution=self._execution_signal(img,now,r,direct_slot,rid,cfg)
        axis_execute=isinstance(r,ComboAxis) and getattr(r,'uses_execute',False)
        if isinstance(r,ComboAxis):
            r.execution_ready=bool(execution.ready and axis_execute)
        elif self.automatic and isinstance(r,AdaptiveRotation) and r.cycle:
            available=(not self.party.missing and not self.party.pending and self._execute_combat
                       and not self._execute_blocked and self._auto_execute_enabled(cfg)
                       and self._execution_security_ok(cfg))
            if not available:r.execution_arrival_until=0.
            checking=(execution.prompt is not None and self.execution.streak==1
                      and not self.execution.fired
                      and (self.execution.fired_at is None or now-self.execution.fired_at>=1.))
            r.offer_execution(now,slot,ready=available and execution.ready,
                              checking=available and checking)
        before=r.switches
        previous_slot=r.slot
        route=getattr(r,'gravity',None)
        key=r.observe(now,slot,e,q)
        if route and route.finished and getattr(r,'gravity',None) is not route:
            self.trace('四人绝技与四发扣弹已核实' if route.complete else '重力队部分动作未核实',
                       verified_ultimates=sorted(i for i,k in route.acknowledged if k=='Q'),
                       rounds_verified=route.rounds_verified)
        if self.roster_mode and not key and (not r.slot or not r.candidate or r.count<2):
            # The first portrait is a proposal, not a request to start the
            # simplified mode's continuous normal attack.
            key='idle'
        if (self.automatic and not key and
                (previous_slot!=slot or r.slot!=slot or r.candidate!=slot or r.count<2)):
            # A filler tap during the handoff can consume the first hit of
            # the incoming actor's normal chain before we start counting.
            key='idle'
            self.execution.interrupt()
        if (isinstance(r,AdaptiveRotation) and (key in ('E','Q') or key in HOLDS or
                self.automatic and key and key.isdigit()) and self.verified!=now):
            # A cached team can bridge cooldown numbers over the other
            # portraits. The active caster must still be visible on this frame.
            if (not self.match(img,now,fresh=True) or
                    self.verified!=now and (key.isdigit() or read_portrait(img,slot)!=rid)):
                if key.isdigit():
                    r.target=r.named_target=None
                    r.interrupt(now)
                self.clear_sample(now)
                r.lit=None
                self.trace('等待确认施放角色')
                return 'idle'
            # A fresh partial roster can cancel the switch during match().
            # Never dispatch the key selected before that cancellation.
            if key.isdigit() and (r.target!=int(key) or int(key) in r.exhausted
                                  or int(key) in r.missed_switches):
                self.clear_sample(now)
                self.trace('已跳过力竭角色')
                return 'idle'
        if isinstance(r,ComboAxis):
            if r.pending_release or key and key.isdigit():self.release_holds()
            if not key and 'L' in r.held:key='idle'
            # Cached portraits bridge a short animation. They cannot authorize
            # a new input after a lineup change or an unreadable portrait.
            if (key and key!='idle' and not key.startswith(('trial_up:','trial_mup','trial_rup'))
                    and self.verified!=now and not self.match(img,now,fresh=True)):
                r.rejected()
                self.execution.interrupt()
                return 'idle'
        # An independent prompt may use its own fresh pair after a defense
        # when no script is pending. Never steal the axis's recovery tick.
        free_execute=(not getattr(r,'resume_pending',False) and now>=getattr(r,'resume',0.) or
                      isinstance(r,ComboAxis) and self.defense_resume and now>=self.defense_until
                      and r.slot==slot and r.entry_done and not r.fallback_steps
                      and not r.combos.get(rid))
        if key=='execute' or (not axis_execute and not (self.automatic and isinstance(r,AdaptiveRotation))
                                and execution.ready and self._auto_execute_enabled(cfg)
                                and free_execute and (not key or key=='idle')
                                and not self.feedback and now>=self.defense_until
                                and previous_slot==r.slot==r.candidate==slot and r.count>=2
                                and not (self.automatic and r.lit)):
            if (not execution.ready or (self.verified!=now and
                    (not self.match(img,now,fresh=True) or self.verified!=now))
                    or self.rotation is not r or self.automatic and isinstance(r,AdaptiveRotation)
                    and (r.slot!=slot or r.candidate!=slot or self.party.missing
                         or r.primary_slot(now)!=slot)):
                self.execution.interrupt()
                return 'idle'
            return 'execute'
        if self.defense_resume and hasattr(r,'position') and not r.resume_pending:
            self.defense_resume=False
            position=r.position(now)
            if self.resume_warning:position['warning_id']=self.resume_warning
            self.resume_warning=None
            self.trace('防御后已续轴',**position)
        if r.switches>before:
            op,self.switch_op=self.switch_op,None
            if op:op.finish('slot_verified' if self.expected_slot==slot else 'character_changed')
            self.trace('切人已确认',confirmed_switches=r.switches,**(op.link() if op else {}))
        elif self.switch_op and (r.fallback or r.target!=self.expected_slot):
            self.switch_op.finish('timeout' if r.fallback else 'unconfirmed')
            self.switch_op=None
        if key=='idle' or not key:
            self.trace(r.reason or ('复核技能' if key else '普攻衔接'),e=e,q=q)
        return key

    def control(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape,guard,move,*,recheck=None,during_press=None):
        # The caller owns HUD verification and the actual defensive input.
        if self.automatic and hasattr(guard,'hold_check'):
            guard.hold_check=self.hold_active
            self._bound_guard=guard
        warning=getattr(guard,'warning_number',None)
        if move in ('guard','dodge') and cfg.get(move):
            number=warning() if callable(warning) else None
            self.interrupt(stamp,defense=move,warning_id=number)
            self.held_defense=move
            self.held_warning=(move,number) if type(number) is int else None
            self.defense_until=stamp+.12
            return False
        if guard.pending and cfg.get('dodge'):
            self.interrupt(stamp,defense='pending',warning_id=warning(True) if callable(warning) else None)
            attack.release()
            return True
        decision=getattr(guard,'details',None)
        decision=decision.get('decision') if isinstance(decision,dict) else ''
        # A one-shot response consumes the input, not the visible prompt.
        # Keep the rotation suspended while the *same* verified warning is
        # on screen. Do not resurrect a denied or disabled character assist.
        visible=(getattr(guard,'prompt','') if decision=='latched'
                 else getattr(guard,'visible_ray',''))
        if self.held_warning:
            # Only Guard can distinguish a brief gap from another hit of the
            # same colour. A refused decision must never inherit ownership.
            if not cfg.get(self.held_warning[0]) or decision in ('first','repeat','ray'):
                self.held_warning=None
                self.held_defense=''
            elif visible and decision in ('latched','ray_latched'):
                number=warning() if callable(warning) else None
                if self.held_warning!=(visible,number):
                    self.held_warning=None
                    self.held_defense=''
                elif not self.held_defense:
                    # A hold may have started on the intervening clean HUD.
                    self.interrupt(stamp,defense='latched',warning_id=number)
                    self.held_defense=visible
        if self.held_defense and visible==self.held_defense and cfg.get(self.held_defense):
            attack.release()
            return True
        self.held_defense=''
        blocked=bool(move in ('guard','dodge') or getattr(guard,'pending',None)
                     or decision in ('first','repeat','latched'))
        self._execute_combat=getattr(guard,'in_combat',False) is True
        self._execute_blocked=blocked
        self._weak_hold=bool(getattr(guard,'hold_confirmed',False) and not self._execute_combat)
        try:
            return self.tick(img,stamp,reader,attack,dispatch,h,cfg,valid,shape,
                             recheck=recheck,during_press=during_press)
        finally:
            # A bare tick must never inherit battle evidence from control().
            self._execute_combat=False
            self._execute_blocked=False
            self._weak_hold=False

    def _other_focus(self,h,cfg):
        if self.background is True and background_combat(cfg):
            return other_app_focus(h)

    def combo_edge(self,key,h,cfg,dispatch,valid,shape,gate=None,*,focus=None):
        """One bounded, window-owned edge. Timed holds never sleep in the combat loop."""
        attempt=InputAttempt(before_press=gate.allowed,on_time=gate.on_time) if gate else InputAttempt()
        attempt.other_focus=focus
        r=self.rotation
        cycle=getattr(r,'cycle',None)
        opts=dict(cfg,attempt=attempt,verified_battle=True,combo_holds=self.holds,
                  combo_seconds=cycle.hold_span if cycle else r.hold_span)
        if cycle:
            opts['automatic_hold_actor']=cycle.rid
            if cycle.rid=='1509' and cycle.proposed=='load' and key=='trial_mdown':
                opts['automatic_loading']=True
                attempt.holder_at=gate.stamp if gate else time.monotonic()
        try:
            sent=dispatch(h,key,Seen('自动循环' if cycle else '本地打轴',key),opts,valid,shape)
        except Exception:
            if attempt.pressed:
                r.sent(time.monotonic(),key,uncertain=True)
                if cycle and key=='trial_down:E':self.uncertain.add((r.slot,'E'))
            self.release_holds()
            raise
        now=time.monotonic()
        if not sent and not attempt.pressed and gate and gate.reason:
            return self._preempt(key,gate)
        if sent or attempt.pressed:
            r.sent(now,key,uncertain=not sent)
            if cycle and sent:self.auto_edge=attempt
            if key in ('trial_down:E','trial_down:Q'):
                self.start_feedback(now,key[-1],sent,None,held=True)
        if not sent:
            if cycle:
                if attempt.pressed and key=='trial_down:E':self.uncertain.add((r.slot,'E'))
                elif not attempt.pressed:r.rejected(key)
            self.interrupt(now)
            self.blocked_until=now+.18
        # Keep review keys stable in both the live journal and the masked
        # export. A held E is one E cast, never a missing or second tap.
        display=key
        if cycle:
            display='holdE' if key=='trial_down:E' else 'attack'
        self.trace(r.reason if sent else '输入未确认',display,pressed=attempt.pressed,
                   sent=bool(sent),**({'held_skill':True,'hold_limit_ms':round(cycle.hold_span*1000)}
                                     if cycle else {}),**refusal(attempt))
        return True

    def execute_edge(self,h,cfg,dispatch,valid,shape,stamp,gate=None,*,focus=None):
        """Dispatch one guarded interaction press for a confirmed prompt."""
        r=self.rotation
        axis_owned=isinstance(r,ComboAxis) and getattr(r,'uses_execute',False)
        if isinstance(r,ComboAxis):
            r.execution_ready=False
        if resolve_interaction_key() is None:
            self.execution.consume(stamp)
            if axis_owned:
                r.executed(stamp,False)
            self.trace('交互键位无法确认，跳过处决','F',pressed=False,sent=False)
            return True
        vk=VIRTUAL.get('F')
        if type(vk) is int and down(vk) and not (focus:=focus or self._other_focus(h,cfg)):
            self.execution.consume(stamp)
            if axis_owned:
                r.executed(stamp,False)
            self.trace('交互键被占用，跳过处决','F',pressed=False,sent=False)
            return True
        attempt=InputAttempt(before_press=gate.allowed,on_time=gate.on_time) if gate else InputAttempt()
        attempt.other_focus=focus
        opts=dict(cfg,attempt=attempt,verified_battle=True)
        try:
            sent=dispatch(h,'F',Seen('处决提示','F',()),opts,valid,shape)
        except Exception:
            self.execution.consume(stamp)
            if axis_owned:
                r.executed(stamp,False)
            self.trace('处决输入异常，停止复核','F',pressed=attempt.pressed,sent=False)
            self.release_holds()
            raise
        now=time.monotonic()
        delivered=bool(sent or attempt.pressed)
        if not delivered and gate and gate.reason:
            return self._preempt('execute',gate)
        if delivered or axis_owned:
            self.execution.consume(stamp)
        else:
            # No down edge occurred. Only a new pair can justify one retry.
            self.execution.refused()
        if axis_owned:
            r.executed(now,delivered)
        elif delivered and self.automatic and isinstance(r,AdaptiveRotation) and r.cycle:
            # A confirmed execution commits the actor even if its portrait
            # stays lit. Never burn all three swap requests in that animation.
            r.next_cast=max(r.next_cast,now+1.05)
            r.execution_again=now+2.10
            if sent:
                self.execution_pause=ExecutionPause(r.slot,now,r.cycle.stable.get('ammo'))
            r.cycle.swap_after=max(r.cycle.swap_after,r.execution_again)
            r.lit=None
        if not sent:
            self.blocked_until=now+.18
        self.trace('处决提示已确认' if sent else '处决输入未确认','F',
                   pressed=attempt.pressed,sent=bool(sent),execution_intent=True,
                   **refusal(attempt))
        return True

    def _preempt(self,key,gate):
        if gate.allowed():
            return False
        now=time.monotonic()
        r=self.rotation
        position=r.position(gate.stamp) if hasattr(r,'position') else {}
        if isinstance(r,AdaptiveRotation):
            if key.isdigit() and not r.retries:
                r.target=r.named_target=None
            r.lit=None
        elif hasattr(r,'rejected'):
            r.rejected()
        elif r and key.isdigit() and not r.retries:
            r.target=None
        self.interrupt(now,lost=True)
        self.journal.add('rotation_recheck',key=key,reason=gate.reason,
                         **self.action_fields(key),**position)
        return True

    def tick(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape,*,recheck=None,during_press=None):
        """Return True if this tick owns input. False yields to normal attacks."""
        self._tick_cfg=cfg
        if self.roster_mode or self.automatic:
            if self.last_window and self.last_window!=h:self.reset()
            self.last_window=h
        if stamp<self.blocked_until or not self.holds.retry_release():
            attack.release()
            return True
        gate=OffenseGate(stamp,time.monotonic,recheck,valid)
        expired=not gate.on_time() or not valid()
        if not expired:
            self.visual.observe(img,stamp)
            key=self.decide(img,stamp,reader)
        if expired or not gate.on_time() or not valid():
            if not expired and isinstance(self.rotation,ComboAxis):self.rotation.rejected()
            attack.release()
            self.interrupt(time.monotonic())
            self.trace('画面过期，重新核对')
            return True
        # A False return delegates to the game's long-press helper. Only
        # explicit holds and simplified combat should depend on that path.
        filler=self.automatic and not key
        delegated=not key and not filler
        if delegated:
            if getattr(self.rotation,'resume_pending',False):
                attack.release()
                return True
            scripted=self.roster_mode and getattr(self.rotation,'attack_until',0.)>stamp
            if scripted and self._preempt('attack',gate):
                attack.release()
                return True
            if not scripted or self.background is not False:return False
        elif attack.release() is False or not self.holds.retry_release():
            # A release inside decide() can also fail. Never switch or start
            # another offensive action on top of an unreleased input.
            self.interrupt(time.monotonic())
            self.trace('等待松开上一按键')
            return True
        if filler and (stamp<max(self.pulse_at,self.defense_until) or
                       self.rotation and (stamp<self.rotation.resume or
                       self.rotation.target and not self.rotation.fallback)):
            return True
        # Only BasicAttack's foreground SendInput hold owns a physical left
        # button. Posted axis edges never mask the player's own input.
        manual=(2,16,17,18,49,50,51,52,81,91,92)
        if not delegated or not getattr(attack,'held',None):manual=(1,*manual)
        if self.roster_mode:manual+=(53,54)
        if self.background is False:
            manual+=(4,9,27,*(VIRTUAL[k] for k in ('walk','left','back','right','Space','dodge')))
            if key!='execute':manual+=(VIRTUAL['F'],)
        focus=None
        if (any(down(k) for k in (*manual,69) if k!=69 or not self.charge.worker)
                and not (focus:=self._other_focus(h,cfg))):
            if delegated:
                # Undo only a new offer. An earlier handoff keeps its deadline.
                self.rotation.rejected()
                attack.release()
            self.interrupt(stamp)
            if self.feedback:self.finish_feedback(stamp,'手动操作，停止复核')
            self.trace('手动操作，暂停打轴')
            return True
        if delegated:return False
        if key=='idle':return True
        # A short flash can start during portrait/skill recognition. Never
        # delay key-up. A higher-priority frame goes through the caller's
        # ordinary HUD, character policy, focus and dispatch checks.
        release=bool(key and key.startswith(('trial_up:','trial_mup','trial_rup')))
        if not release and self._preempt(key or 'tap',gate):
            return True
        if filler:
            attempt=InputAttempt(before_press=gate.allowed,on_time=gate.on_time,during_press=during_press,
                                 other_focus=focus)
            opts=dict(cfg,attempt=attempt,verified_battle=True,quest=True,quest_fight=True,
                      rotation_tap=True)
            sent=dispatch(h,'attack',Seen('自动循环','attack'),opts,valid,shape)
            if not sent and not attempt.pressed and gate.reason:
                return self._preempt('tap',gate)
            self.pulse_at=stamp+.28
            self.journal.add('rotation_tap',background=self.background,pressed=attempt.pressed,
                             sent=bool(sent),slot=getattr(self.rotation,'slot',None),**refusal(attempt))
            return True
        if key=='execute':
            return self.execute_edge(h,cfg,dispatch,valid,shape,stamp,gate,focus=focus)
        if (isinstance(self.rotation,ComboAxis) and key.startswith('trial_')
                or self.automatic and key in HOLDS):
            return self.combo_edge(key,h,cfg,dispatch,valid,shape,None if release else gate,focus=focus)
        action='attack' if key=='tap' else 'trial_'+key
        attempt=InputAttempt(before_press=None if key=='holdE' else gate.allowed,on_time=gate.on_time,
                             other_focus=focus)
        if self.automatic and key in ('tap','E','Q','1','2','3','4'):
            attempt.during_press=during_press
        opts=dict(cfg,attempt=attempt,verified_battle=True)
        if key=='tap':
            opts.update(quest=True,quest_fight=True,rotation_tap=self.automatic)
            self.pulse_at=stamp+.28
        if key=='holdE':
            op=self.visual.begin('charge',self.background,img,stamp)
            self.charge.begin(dispatch,h,opts,valid,shape)
            self.rotation.sent(time.monotonic(),key)
            self.trace('势能已满，开始蓄力',key,**op.link())
            return True
        label='本地打轴'
        if key.isdigit():
            retry=self.switch_op
            if retry:retry.finish('no_response' if self.expected_slot==int(key) else 'unconfirmed')
            self.switch_op=None
            op=UiOperation('combat','switch','target_selected',self.background,
                           retry_of=retry.op_id if retry and self.expected_slot==int(key) else None)
        elif key=='tap':
            op=self.visual.op
            if not op or op.closed or op.step!='tap':op=self.visual.begin('tap',self.background,img,stamp)
        else:op=UiOperation('combat','skill_e' if key=='E' else 'skill_q','skill_ready',self.background)
        try:
            sent=dispatch(h,action,Seen(label,action),opts,valid,shape)
        except Exception:
            if isinstance(self.rotation,ComboAxis):
                if attempt.pressed:self.rotation.sent(time.monotonic(),key,uncertain=True)
                else:self.rotation.rejected()
                self.release_holds()
            elif attempt.pressed:
                if isinstance(self.rotation,AdaptiveRotation):
                    self.rotation.sent(time.monotonic(),key,uncertain=True)
                else:self.rotation.sent(time.monotonic(),key)
                if key in ('E','Q') and getattr(self.rotation,'slot',None):
                    self.uncertain.add((self.rotation.slot,key))
            elif isinstance(self.rotation,AdaptiveRotation):
                self.rotation.rejected(key)
            elif hasattr(self.rotation,'rejected'):
                self.rotation.rejected()
            elif not key.isdigit() and hasattr(self.rotation,'lit'):
                self.rotation.lit=None
            if self.feedback:
                self.finish_feedback(time.monotonic(),'输入异常，停止复核')
            if attempt.pressed:op.dispatch('unknown')
            op.finish('error')
            raise
        if not sent and not attempt.pressed and gate.reason:
            if not op.dispatched:op.delivered(False,attempt)
            return self._preempt(key,gate)
        if op.dispatched:
            if sent:op.reposts+=1
            else:
                self.visual.finish('unconfirmed')
                op=self.visual.begin('tap',self.background,img,stamp)
        op.delivered(sent,attempt)
        if key in ('1','2','3','4') and sent:self.switch_op,self.expected_slot=op,int(key)
        if key in ('5','6') and sent:
            # The cycle keys are not slots 5/6. No fixed portrait is expected.
            op.finish('unconfirmed')
        # A focus change after key-down is not a reason to send a second Q.
        if sent or attempt.pressed:
            now=time.monotonic()
            if key in ('E','Q') and not isinstance(self.rotation,ComboAxis):
                owner=getattr(self.rotation,'slot',None)
                if owner:
                    if sent:self.uncertain.discard((owner,key))
                    else:self.uncertain.add((owner,key))
            if isinstance(self.rotation,(ComboAxis,AdaptiveRotation)):
                self.rotation.sent(now,key,uncertain=not sent)
            else:self.rotation.sent(now,key)
            if key in ('E','Q'):
                self.start_feedback(now,key,sent,op)
        else:
            # An input rejected before key-down is not a cast. Re-read the
            # HUD after a short pause. Defense still preempts via control().
            self.blocked_until=time.monotonic()+.18
            if isinstance(self.rotation,AdaptiveRotation):
                self.rotation.rejected(key)
            elif hasattr(self.rotation,'rejected'):
                self.rotation.rejected()
            if isinstance(self.rotation,ComboAxis):self.release_holds()
            if key.isdigit():
                self.rotation.retry_at=self.blocked_until
            else:
                self.rotation.lit=None
        reason=self.rotation.reason or ('目标切换' if key.isdigit() else '技能或连击')
        e,q=self.last_lit if self.last_lit is not None else (False,False)
        extra=({'switch_retry':int(getattr(self.rotation,'retries',0))}
               if key.isdigit() else {})
        self.trace(reason if sent else '输入未确认',key,pressed=attempt.pressed,sent=bool(sent),
                   e=e,q=q,**extra,**op.link(),**refusal(attempt))
        return True
