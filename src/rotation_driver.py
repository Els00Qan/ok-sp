"""Normal combat only. All input still goes through the worker's guarded dispatcher."""
import logging
import threading
import time

import cv2
import numpy as np

import detail_log
from actions import InputAttempt, down
from rotation_trial import (CINDERELLA, CinderellaRotation, DetectiveRotation,
                            active_slot, detective_resources, exhausted_slot, lit_skill, read_team)
from team_workshop import TEAMS, validate
from combat_resources import gauge
from combat_planner import SkillState, AdaptiveRotation
from local_axis import parse_axis
from role_policy import TEAM_NAME, parse_plan
from combo_axis import ComboAxis
from vision import Seen


def portrait_scores(img):
    """Verbose-mode only: what each of the four portrait slots looks like.

    ``read_team`` returns None the moment one slot fails, which hides whether
    the frame is not a battle or whether one portrait is simply unknown. This
    reports every slot instead: the best match, its score, and the runner-up,
    so the threshold and the margin can both be judged from the log.
    """
    try:
        from rotation_trial import CENTERS
        from silver_match import ROLES, _heads, portrait_hint
        heads=_heads()
    except Exception as exc:
        return f'读取模板失败 {exc}'
    if not isinstance(img,np.ndarray) or img.shape[:2]!=(720,1280):
        return f'画面尺寸不符 {getattr(img,"shape","None")}'
    parts=[]
    for index,(x,y) in enumerate(CENTERS,1):
        line=f'槽{index}'
        if not (0<=y<720 and 0<=x<1280):
            parts.append(f'{line}=越界({x},{y})')
            continue
        best=None
        for radius in (21,17,15):
            crop=img[y-radius:y+radius+1,x-radius:x+radius]
            if crop.shape[:2]!=(2*radius+1,2*radius+1):
                continue
            try:
                hint=portrait_hint(cv2.resize(crop,(42,43),interpolation=cv2.INTER_CUBIC),
                                   runtime=True)
            except Exception as exc:
                parts.append(f'{line}=识别异常{exc}')
                best='skip'
                break
            if hint:
                parts.append(f'{line}=认得{hint[0]}@r{radius}')
                best='skip'
                break
        if best=='skip':
            continue
        # Nothing matched: report the raw scores so the gap is visible.
        crop=img[y-21:y+22,x-21:x+22]
        if crop.shape[:2]!=(43,42) or crop.std()<10:
            parts.append(f'{line}=无头像 std={crop.std():.1f}')
            continue
        variants=[cv2.resize(crop,(w,w+1),interpolation=cv2.INTER_AREA) for w in (21,23)]
        scores=[]
        for rid,row in ROLES.items():
            for sid in row['skins']:
                ref=heads.get(sid)
                if ref is None or ref.shape!=(15,15,3):
                    continue
                top=-2.
                for small in variants:
                    _,corr,_,(u,v)=cv2.minMaxLoc(
                        cv2.matchTemplate(small,ref,cv2.TM_CCOEFF_NORMED))
                    top=max(top,corr-cv2.absdiff(small[v:v+15,u:u+15],ref).mean()/255)
                scores.append((top,rid))
        if not scores:
            parts.append(f'{line}=无模板')
            continue
        scores.sort(reverse=True)
        first,second=scores[0],scores[1] if len(scores)>1 else (-2,'-')
        parts.append(f'{line}=最高{first[1]} {first[0]:.2f} 次{second[1]} {second[0]:.2f} '
                     f'差{first[0]-second[0]:.2f}')
    return ' '.join(parts)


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
        self.use_sound=plan.get('sound') is True
        self.round_base=max((v.get('round',0) for v in journal.snapshot()
                             if v.get('kind')=='rotation' and type(v.get('round')) is int),default=0)
        self.journal=journal
        self.emit=emit
        self.charge=Charge()
        self.previous=None
        self.reset()

    # Moves a combo script may ask for by their full name. Everything else is
    # a bare key, and the dispatcher knows it as trial_<key>.
    FULL_MOVES=('trial_down','trial_up','trial_mdown','trial_mup',
                'l_click','r_click','l_hold','r_hold','jump','walk','arc',
                'back','left','right')

    def rotation_move(self,key):
        """The dispatcher move for one policy request."""
        if key=='tap':return 'attack'
        base=key.split(':',1)[0]
        if base in self.FULL_MOVES:return key
        return 'trial_'+key

    def dispatch_hold(self,move):
        """Send one hold move outside the normal decision, used for releases."""
        dispatch=getattr(self,'last_dispatch',None)
        h=getattr(self,'last_window',None)
        cfg=getattr(self,'last_cfg',None)
        shape=getattr(self,'last_shape',None)
        if dispatch is None or h is None or cfg is None:
            return False
        return dispatch(h,move,Seen('出招表',move),cfg,lambda:True,shape)

    def release_holds(self):
        """Lift every key a combo script still holds.

        Two layers: the policy's own record, which names the moves that undo
        each hold, and ``actions.HELD``, which catches a press that was sent but
        never recorded because the frame failed between the two.
        """
        r=getattr(self,'rotation',None)
        moves=getattr(r,'pending_release',()) if r is not None else ()
        if r is not None:
            r.pending_release=()
        for move in moves:
            try:self.dispatch_hold(move)
            except Exception:logging.exception('松键失败 %s',move)
        # The window is not always known, so the registry is drained too. It
        # holds a press that was sent but never recorded by the policy.
        from actions import release_held
        try:release_held(getattr(self,'last_window',None))
        except Exception:logging.exception('强制松键失败')

    def audio(self,assists,h,stamp):
        if not self.use_sound or not assists:return None
        audio=getattr(assists,'audio',None)
        if not audio or audio.stop.is_set():return None
        import win32process
        try:
            if win32process.GetWindowThreadProcessId(h)[1]!=audio.observer.pid:return None
        except Exception:return None
        return audio.observer.hint(stamp)

    def reset(self):
        self.charge.release()
        # A combo script may be holding a key when the fight ends or the frame
        # fails. Release it here so nothing can stay pressed across a reset.
        self.release_holds()
        if getattr(self,'rotation',None):
            self.round_base+=getattr(self.rotation,'rounds',0)+1
        self.blocked_until=0.
        self.rotation=None
        self.skills=None
        self.previous=None
        self.retry_after=None
        self.candidate=None
        self.roster=None
        self.check_at=0.
        self.verified=None
        self.recheck_until=None
        self.feedback=None
        self.meter=self.last_meter=self.meter_at_cast=None
        self.drop_frames=0
        self.q_animation=False
        self.last_seen=None

    def trace(self,reason,key='',**data):
        r=self.rotation
        state=(reason,key,r.slot if r else None,r.step if r else None)
        if self.previous==state and (not key or key=='pending'):return
        self.previous=state
        if self.meter and self.last_meter and r and r.slot==self.last_meter[0]:
            data.update(resource=self.meter[0],sword=self.meter[1])
        if self.skills and r:
            data.update(self.skills.summary(r.slot,time.monotonic()))
        self.journal.add('rotation',team=self.plan['team'],reason=reason,key=key,
                         round=self.round_base+getattr(r,'rounds',0)+1,
                         slot=state[2],step=state[3],**data)
        if (key and key not in ('tap','pending')) or reason in ('编队不符，暂停打轴','已确认编队','切人未确认，改用普攻','已跳过力竭角色'):
            self.emit('本地打轴 · '+self.name+' · '+reason+(' · '+key if key else ''))

    def interrupt(self,now,*,lost=False,defense=''):
        self.charge.release()
        r=self.rotation
        if lost and self.last_seen is not None and now-self.last_seen>5:
            self.reset()
            return
        if defense:self.last_seen=now
        self.meter=self.last_meter=None
        self.drop_frames=0
        self.retry_after=None
        if self.skills:self.skills.pending.clear()
        if self.feedback:
            self.feedback=(*self.feedback[:3],0)
            if lost and self.feedback[1]=='Q' and now-self.feedback[2]<=1.2:
                self.q_animation=True
        if not r:
            if not defense:self.candidate=None
            return
        if lost and hasattr(r,'hud_lost'):r.hud_lost(now)
        if defense:
            r.defend(now)
            self.trace('等待红光闪避' if defense=='pending' else '防御优先',defense)
        else:
            r.interrupt(now)
            if not lost:
                self.check_at=0.
                self.verified=None

    def match(self,img,now):
        if self.recheck_until is not None and now>self.recheck_until:
            self.reset()
        if now<self.check_at:return self.rotation is not None and self.verified is not None
        found=read_team(img)
        self.check_at=now+.25
        # Verbose mode only: the four portrait scores, so a roster that never
        # matches can be told apart from a frame that is not a battle at all.
        detail_log.snapshot('认队伍',found=found or '无',
                            verified=self.verified is not None,
                            have_rotation=self.rotation is not None)
        if not found:
            detail_log.log('头像明细 %s',portrait_scores(img))
            self.candidate=None
            if self.verified is not None and now-self.verified<4:return True
            if self.verified is not None:
                # A Q animation may outlast the cached portrait check. Stop
                # skills now, but keep the step briefly for the same roster.
                self.verified=None
                self.recheck_until=now+1.
                self.interrupt(now,lost=True)
            self.trace('等待四人头像')
            return False
        def matches(team):
            expected=TEAMS[team][1]
            return sorted(found)==sorted(expected) if expected==CINDERELLA else found==expected
        if self.roster_mode:
            # Any four catalogued roles are acceptable here.
            team='roster'
        else:
            plans=self.plans or {self.plan['team']:self.plan}
            team=next((k for k in plans if matches(k)),None)
        if not team:
            self.reset()
            self.check_at=now+.6
            self.trace('编队不符，暂停打轴')
            return False
        if self.roster!=found:
            if self.candidate!=found:
                self.reset()
                self.check_at=now+.20
                self.candidate=found
                return False
            self.roster=found
            if self.roster_mode:
                self.plan=parse_plan(self.plan)
                scripts={rid:(row.get('script') or '')
                         for rid,row in self.plan['policies'].items()}
                policy=ComboAxis(found,scripts,self.plan.get('entry') or '',
                                 self.plan.get('opener') or 0)
            else:
                self.plan=plans[team]
                self.name,self.expected=TEAMS[team]
                self.skills=SkillState(found,self.plan.get('buffs',{}))
                if 'axis' in self.plan:
                    policy=parse_axis(self.plan['axis'],found)
                elif self.plan.get('adaptive'):
                    policy=AdaptiveRotation(self.skills)
                else:
                    cls=CinderellaRotation if self.expected==CINDERELLA else DetectiveRotation
                    policy=cls(found)
            self.rotation=policy.configure(found,self.plan)
            self.trace('已确认编队')
        self.recheck_until=None
        self.verified=now
        self.check_at=now+2
        return True

    def read_meter(self,img,slot,now):
        reading=gauge(img,self.roster[slot-1])
        last=self.last_meter
        self.last_meter=(slot,now,reading) if reading is not None else None
        self.meter=None
        if (last and reading and last[0]==slot and 0<now-last[1]<=.35
                and abs(reading[0]-last[2][0])<=15):
            self.meter=(reading[0],reading[1] and last[2][1])

    def skill_feedback(self,now,slot,e,q):
        # Observe the icon on the original character only. A dim icon alone
        # does not prove a hit, and a still-lit Q must never trigger a replay.
        if self.feedback is None:return
        owner,key,start,dim=self.feedback
        limit=5. if key=='Q' and self.q_animation else 1.5
        if (key=='E' and self.meter_at_cast and self.meter
                and self.meter_at_cast[0]-self.meter[0]>=15):
            self.drop_frames+=1
        else:
            self.drop_frames=0
        if owner!=slot or now-start>limit:
            reason='切人，停止复核' if owner!=slot else '未确认图标变化'
        elif self.drop_frames>=2:
            reason='资源条连续下降'
        elif (e if key=='E' else q):
            self.feedback=(owner,key,start,0)
            return
        elif not dim:
            self.feedback=(owner,key,start,1)
            return
        else:
            reason='图标已连续两帧变暗'
            if self.skills and key=='Q':self.skills.confirm_q(owner,start)
        self.finish_feedback(now,reason)

    def finish_feedback(self,now,reason):
        owner,key,start,_=self.feedback
        self.journal.add('skill_feedback',slot=owner,key=key,reason=reason,team=self.plan['team'],
                         before=self.meter_at_cast[0] if self.meter_at_cast else None,
                         after=self.meter[0] if self.meter and self.last_meter and self.last_meter[0]==owner else None,
                         round=self.round_base+getattr(self.rotation,'rounds',0)+1,
                         elapsed_ms=round((now-start)*1000))
        self.feedback=self.meter_at_cast=None
        self.drop_frames=0

    def decide(self,img,now,reader):
        if self.last_seen is not None and now-self.last_seen>5:self.reset()
        self.last_seen=now
        if not self.match(img,now):
            self.charge.release()
            return None
        r=self.rotation
        slot=active_slot(img)
        # A step that ended while holding a key leaves the release owed.
        if isinstance(r,ComboAxis) and r.pending_release:
            for move in r.pending_release:
                try:self.dispatch_hold(move)
                except Exception:logging.exception('松键失败 %s',move)
            r.pending_release=()
        if not slot:
            self.meter=self.last_meter=None
            self.drop_frames=0
        if (hasattr(r,'skip_exhausted') and r.target and slot!=r.target
                and exhausted_slot(reader,img,r.target)):
            self.retry_after=None
            r.fallback=False
            r.skip_exhausted(now)
            self.trace('已跳过力竭角色')
            return 'idle'
        if r.fallback:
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
            # A combo hold is released on its own schedule. The policy is not
            # consulted while the charge owns E, so advance it here.
            if (isinstance(r,ComboAxis) and self.charge.worker.is_alive()
                    and r.hold_expired(now)):
                self.charge.release()
                self.trace(r.hold_done(now))
                return True
            if self.charge.worker.is_alive() and slot in (None,1):
                if slot is None:
                    r.resources=None
                    r.observe(now,None,False,False)
                return 'idle'
            if slot and slot!=1:r.hold_until=0.
            self.charge.release()
            if not self.charge.sent and not getattr(self.charge.attempt,'pressed',False):
                r.hold_until=0.
                r.failures+=1
                self.trace('蓄力未按下，重新核对')
            else:
                self.trace('长 E 已松开，复核势能','holdE',sent=self.charge.sent,
                           pressed=getattr(self.charge.attempt,'pressed',False))
        if not slot:
            if isinstance(r,DetectiveRotation):r.resources=None
            if self.skills:self.skills.pending.clear()
            if self.feedback:self.feedback=(*self.feedback[:3],0)
            r.observe(now,None,False,False)
            self.trace('等待主控头像')
            return None
        if isinstance(r,DetectiveRotation):
            r.resources=detective_resources(img) if slot==1 else None
        if isinstance(r,ComboAxis):
            # Sample before the policy decides, so a spend on this frame counts.
            r.sample_resource(img,slot,now)
        e,q=(lit_skill(img,self.roster[slot-1],k) for k in 'EQ')
        self.read_meter(img,slot,now)
        self.skill_feedback(now,slot,e,q)
        if self.skills:
            self.skills.observe(img,slot,now)
            if self.meter and self.roster[slot-1]=='1501':
                in_burst=(getattr(r,'burst_end',0)>now or
                          (isinstance(r,AdaptiveRotation) and r.burst_start is not None
                           and now-r.burst_start<12.5))
                if not in_burst and self.meter[0]<25:e=False
            self.skills.record_icons(slot,now,e,q)
            e=e and self.skills.ready(slot,'E',now)
            q=q and self.skills.ready(slot,'Q',now)
        before=r.switches
        key=r.observe(now,slot,e,q)
        if isinstance(r,ComboAxis):
            # Verbose mode only: the frame-by-frame decision, which is the only
            # way to see why a script does not fire on a real fight.
            detail_log.snapshot('出招',slot=slot,key=key or '普攻',
                                reason=r.reason or '',
                                step=r.step,entry_done=r.entry_done,
                                rounds=r.rounds,
                                e=int(bool(e)),q=int(bool(q)),
                                reactor=r.resource,slot_meter=r.slot_meter,
                                held=','.join(r.held) or '-')
        if r.switches>before:self.trace('切人已确认')
        if key=='idle' or not key:
            self.trace(r.reason or ('复核技能' if key else '普攻衔接'),e=e,q=q)
        return key

    def control(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape,guard,move):
        # The caller owns HUD verification and the actual defensive input.
        if move in ('guard','dodge') and cfg.get(move):
            self.interrupt(stamp,defense=move)
            return False
        if guard.pending and cfg.get('dodge'):
            self.interrupt(stamp,defense='pending')
            attack.release()
            return True
        return self.tick(img,stamp,reader,attack,dispatch,h,cfg,valid,shape)

    def tick(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape):
        """Return True if this tick owns input. False yields to normal attacks."""
        # Kept so reset() can lift a held key without a live frame.
        self.last_dispatch,self.last_window=dispatch,h
        self.last_cfg,self.last_shape=cfg,shape
        if stamp<self.blocked_until:
            attack.release()
            return True
        key=self.decide(img,stamp,reader)
        if time.monotonic()-stamp>=.16 or not valid():
            attack.release()
            self.interrupt(time.monotonic())
            self.trace('画面过期，重新核对')
            return True
        if not key:return False
        attack.release()
        # The active charge itself owns E. Do not cancel it on its own key-down.
        manual=(1,2,16,17,18,49,50,51,52,81,91,92)
        if key=='idle' and not self.charge.worker:return True
        if any(down(k) for k in manual) or (not self.charge.worker and down(69)):
            self.interrupt(stamp)
            self.trace('手动操作，暂停打轴')
            return True
        if key=='idle':return True
        # Hold moves, clicks, jumps and walks are already full move names.
        # Only a bare key such as E or Q needs the trial_ prefix.
        action=self.rotation_move(key)
        attempt=InputAttempt()
        opts=dict(cfg,attempt=attempt,verified_battle=True)
        if key=='tap':opts.update(quest=True,quest_fight=True)
        if key=='holdE':
            self.charge.begin(dispatch,h,opts,valid,shape)
            self.rotation.sent(time.monotonic(),key)
            self.trace('势能已满，开始蓄力',key)
            return True
        label='本地打轴'
        sent=dispatch(h,action,Seen(label,action),opts,valid,shape)
        # A focus change after key-down is not a reason to send a second Q.
        if sent or attempt.pressed:
            now=time.monotonic()
            self.rotation.sent(now,key)
            if key in ('E','Q'):
                if self.feedback:self.finish_feedback(now,'下一技能已输入，结束复核')
                self.q_animation=False
                self.meter_at_cast=self.meter
                self.feedback=(self.rotation.slot,key,now,0)
        else:
            # An input rejected before key-down is not a cast. Re-read the
            # HUD after a short pause. Defense still preempts via control().
            self.blocked_until=time.monotonic()+.18
            if key.isdigit():
                self.rotation.retry_at=self.blocked_until
            else:
                self.rotation.lit=None
        reason=self.rotation.reason or ('目标切换' if key.isdigit() else '技能或连击')
        self.trace(reason if sent else '输入未确认',key,pressed=attempt.pressed,sent=bool(sent))
        return True
