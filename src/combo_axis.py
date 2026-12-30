"""Resumable executor for combo scripts.

Upstream ok-nte runs a combo to completion inside ``do_perform``. oksp decides
one frame per tick, so the same script is compiled to a flat step list and
resumed by a program counter: every call to ``decide`` advances at most one
step and returns a single key, or ``None`` to keep holding the attack.

``if_(spend(n), ...)`` is the resource-spend trigger. The frame freezes the bar
as it read just before our own cast, waits at most n seconds for it to fall,
and runs the branch only when that fall was observed.
"""
from combo_engine import DEFAULT_DROP, WALK_KEYS, compile_combo

# A script loops from its first step once the last one is done.
POST_CAST=.55      # settle before the next key, as the adaptive policy does
BASELINE_AGE=1.5   # a pre-cast reading is trusted this long
MAX_LOOP=8         # synchronous steps per frame, so a script cannot spin
REPEAT_EVERY=.40   # until() resends its key on this cadence
REPEAT_LIMIT=40    # and gives up after this many presses, so a script ends
KEY_WAIT=1.5       # a plain key step waits this long for its icon, then gives up
SWITCH_SETTLE=.7   # a switch animation washes the icons out this long
EXECUTE_WAIT=2.5   # an execute step waits this long for a confirmed prompt, then skips

KEEP=object()      # the step finished at once; read the next one

# 雾宁 (1001) and 海基 (1002) share the same skill and meter layout.
ROLE_ALIASES={'1001':'1002','1002':'1001'}


def _script_alias(rid,roster):
    # If both portraits are on screen, the other script belongs to its own slot.
    alias=ROLE_ALIASES.get(rid)
    return alias if alias not in roster else None


def role_script(rows,rid,roster=()):
    # Both detective portraits can have their own script. Consult the other
    # row only when this one is empty, without rewriting either saved ID.
    own=rows.get(rid,{}).get('script','')
    alias=_script_alias(rid,roster)
    return own or (rows.get(alias,{}).get('script','') if alias else '')


def _uses_execute(steps):
    for step in steps or ():
        if step[0]=='execute':
            return True
        if step[0] in ('if','until') and _uses_execute(step[2]):
            return True
    return False


class _Frame:
    """One if_ activation. ``phase`` is 'spend' while the trigger is armed."""
    __slots__=('branch','index','phase','window','drop','baseline','armed_at','slot','condition')

    def __init__(self,branch,window=0.,drop=DEFAULT_DROP,baseline=None,slot=None,*,condition=None):
        self.branch=branch
        self.index=0
        # Recheck a predicate after a defense only until the branch has
        # actually pressed a key. A cast can itself consume that predicate.
        self.condition=condition
        self.phase='run' if not window else 'spend'
        self.window=window
        self.drop=drop
        self.baseline=baseline
        # Which bar this trigger watches, by name, or None for the primary one.
        self.slot=slot
        self.armed_at=None


class ComboAxis:
    """Drive one role's script. Unreadable input keeps the current step."""

    def __init__(self,roster,scripts,entry='',opener=0,fallback=''):
        self.roster=tuple(roster)
        self.combos={}
        self.errors={}
        for rid,text in (scripts or {}).items():
            steps,error=compile_combo(text,rid=rid)
            if error:
                # A broken script must never stop the fight. That role is left
                # without one, so it just holds the attack.
                self.errors[rid]=error
            elif steps:
                self.combos[rid]=steps
        # The entry script runs once, before any role script, which is how a
        # fixed opener such as "switch to slot 4" is expressed.
        entry_steps,entry_error=compile_combo(entry)
        if entry_error:self.errors['entry']=entry_error
        self.entry=tuple(entry_steps) if entry_error is None else ()
        # A starting slot chosen in the settings page. It runs before the entry
        # script and works even when no role has a script, so the party always
        # opens from the slot the player picked. It is a synthetic switch step.
        self.opener=int(opener) if type(opener) is int and 1<=opener<=4 else 0
        if self.opener:
            self.entry=(('switch',self.opener),)+self.entry
        # Optional shared fallback script. Kept separate from ``self.fallback``,
        # which is the existing switch-failure flag. Empty means no fallback.
        fallback_steps,error=compile_combo(fallback)
        if error:self.errors['fallback']=error
        self.fallback_steps=tuple(fallback_steps)
        # Any executable execute step owns the prompt; the driver must not
        # also fire the separate global execution option for this axis.
        self.uses_execute=(any(_uses_execute(steps) for steps in self.combos.values())
                           or _uses_execute(self.entry)
                           or _uses_execute(self.fallback_steps))
        self.entry_done=not self.entry
        self.entry_step=0
        self.timeline=None
        self.entry_due=self.entry_clock=0.
        self.entry_owner=self.opener
        self._entry_actor=None
        self.slot=self.candidate=self.target=None
        self.count=self.switches=0
        self.entered=0.
        self.resume=0.
        self.resume_pending=False
        self.retry_at=0.
        self.retries=0
        self.fallback=False
        self.defended_at=-100.
        self.grace=.6
        self.fast_support=False
        self.reason=''
        self.lit=None
        self.tried=set()
        self.uncertain=set()
        self.dim=set()
        self._casts={}
        self._dim_stamp=None
        self._presses=self._clicks=0
        self._proposal=None
        self._attack_offer=None
        self.step=0
        self.rounds=0
        self._acted=False
        self._empty_pass=False
        self.stack=[]
        self.sent_at=-10.
        self.pre_cast=None
        self.pre_cast_rid=None
        self.wait_until=0.
        self.attack_until=0.
        self._until_round=-1.
        self._loops=self._until_waits=0
        self.resource=None
        self.resource_full=None
        self.resource_level=None
        # The on-field character's own resource bar, and whose bar it is.
        self.slot_meter=None
        self.slot_rid=None
        self.slots={}
        self.timed=None
        self.hold_span=10.
        self.until_watch=None
        self._ack=None
        # Keys this script is holding right now. Each entry is a move name that
        # releases it, so a failed frame can undo them without guessing.
        self.held={}
        self.release_at_end=False
        # Moves the driver still has to send to release a hold. Set when a step
        # ends or the party changes, read and cleared on the next frame.
        self.pending_release=()
        # A switch animation washes the skill icons out and they fade back in.
        # Until this moment the icons are not trustworthy, so a condition that
        # reads "not lit" keeps waiting instead of skipping its branch.
        self.settle_until=0.
        # Deadline for a plain key step whose icon is dark. A script must never
        # stall on one unreadable icon, or everything behind it never runs.
        self.key_wait=0.
        # Time limit for recovering a temporarily unreadable predicate.
        self.if_watch=None
        self.failures=0
        # Set by the driver only after the execution prompt gate confirms two
        # stable frames in confirmed combat. Cleared as soon as it is used.
        self.execution_ready=False
        self.execution_wait=0.
        # True while the optional fallback, not the role's own script, runs.
        self._fb_pass=False
        # Whether an if_ branch hit during the current pass of the script.
        self._branch_hit=False
        # A proposal cannot commit a script step. The driver acknowledges it
        # only after a key-down. A cycle key has no numbered portrait to verify.
        self.pending_exec=0
        self.exec_deadline=0.
        self._exec_key=self._cycle_pending=0
        self._cycle_until=0.
        self._cycle_origin=None

    def position(self,now=None):
        """Snapshot the resumable cursor without advancing or reading the HUD."""
        if self.timeline:stage='complete' if self.entry_done else 'timeline'
        elif not self.entry_done:stage='entry'
        elif self._fb_pass or not self._own_script() and self.fallback_steps:stage='fallback'
        else:stage='role'
        index=self.step if self.entry_done and not self.timeline else self.entry_step
        steps=self._steps() or ()
        current=steps[index] if index<len(steps) else ()
        for frame in self.stack:
            current=frame.branch[frame.index] if frame.phase=='run' else ('spend',)
        label=current[0] if current else ''
        if label in ('key','tap','press','hold','mousehold'):
            label=current[1]
        elif label=='keyhold':
            label=current[1]+'('+current[2]+')'
        deadline=(self.timed[0] if self.timed else self.wait_until or self.attack_until or
                  self.key_wait or self.if_watch or self.execution_wait or self.exec_deadline or
                  (self.retry_at if self.target else 0.) or
                  (self.entry_due if not self.entry_done else 0.) or max(0.,self._until_round))
        target=self.target or self._entry_actor
        if not target and self._proposal in ('1','2','3','4'):target=int(self._proposal)
        if not target and stage=='timeline':target=self.entry_owner
        return dict(axis_stage=stage,axis_index=index,axis_step=label,
                    axis_actor=self.roster[self.slot-1] if self.slot else None,
                    axis_branch=[f.index for f in self.stack],axis_target=target,
                    axis_presses=self._presses,axis_clicks=self._clicks,
                    axis_hold=list(self.held),axis_proposal='attack' if self._attack_offer else self._proposal,
                    axis_cycle_from=self._cycle_origin,
                    axis_unconfirmed=sorted(self._casts),
                    axis_resume=self.resume_pending,axis_repeats=self._loops,
                    axis_left_ms=max(0,round((deadline-now)*1000)) if now is not None and deadline else None)

    # --- the interface the driver already calls on every policy ---
    def configure(self,roster,plan):
        self.timeline=plan.get('timeline')
        if self.timeline:
            self.fallback_steps=()
            self.uses_execute=_uses_execute(self.entry)
        self.grace=plan.get('grace_ms',600)/1000
        self.fast_support=bool(plan.get('fast_support',False))
        return self

    def _resolve_target(self,target):
        if target in (5,6):return target
        if 1<=target<=4:
            return target if target<=len(self.roster) and self.roster[target-1] else 0
        rid=str(target)
        for candidate in (rid,ROLE_ALIASES.get(rid)):
            if candidate:
                for slot,member in enumerate(self.roster,1):
                    if str(member)==candidate:return slot
        return 0

    def _switch_step(self,step):
        for target in step[1:]:
            slot=self._resolve_target(target)
            if not slot:continue
            if slot==self.slot:break
            if slot in (5,6):
                self._cycle_pending=slot
                self.reason='切至下一位' if slot==5 else '切至上一位'
            else:
                self.reason=f'切至 {slot} 号位'
            return str(slot)
        self._advance()
        return KEEP

    def _execute_step(self,step,now):
        slot=self._resolve_target(step[1]) if len(step)>1 else self.slot
        if not slot or slot>4:
            self.reason='处决目标不在队中，跳过'
            self._advance()
            return KEEP
        if self.execution_ready:
            self.execution_ready=False
            if slot!=self.slot:
                self._exec_key=slot
                self.reason=f'处决，先切至 {slot} 号位'
                return str(slot)
            self.execution_wait=0.
            self.reason='处决提示已确认'
            return 'execute'
        if not self.execution_wait:self.execution_wait=now+EXECUTE_WAIT
        if now<self.execution_wait:
            self.reason='等待处决提示'
            return 'idle'
        self.reason='处决提示超时，跳过'
        self._advance()
        return KEEP

    def _cancel_execute(self):
        if self.pending_exec and self.target==self.pending_exec:
            self.target=None
        self._exec_key=self.pending_exec=0
        self.exec_deadline=self.execution_wait=0.
        self.execution_ready=False

    def _finish_execute(self,now,delivered=False):
        switched=self.pending_exec
        self._cancel_execute()
        if delivered:self.sent_at=now
        # A targeted switch already advanced the old step at key-down.
        if not switched:self._advance()

    def release_held(self):
        """Ask for every key this script still holds to come up.

        The moves are returned rather than sent, because only the driver owns
        the dispatcher. ``interrupt`` and the end of a script both call this,
        so a hold can never outlive the step that started it.
        """
        # Releasing a hold before switching must preserve this frame's switch proposal.
        self._ack=None
        moves=tuple(self.held.values())
        self.held.clear()
        self.timed=None
        self.release_at_end=False
        return moves

    def _queue_release(self,moves):
        """Keep every release move until the driver can dispatch it."""
        if moves:
            self.pending_release=tuple(self.pending_release)+tuple(moves)

    def _finish_sequence(self):
        # The last timed step must finish before releasing other script holds.
        # In the middle of a sequence, keydown(A) stays held through holdE.
        if self.timed:
            self.release_at_end=True
        elif self.held:
            self._queue_release(self.release_held())

    def _clear_readings(self):
        """Forget every meter reading; a missing reading is never zero."""
        self.resource=None
        self.resource_full=None
        self.resource_level=None
        self.slot_rid=None
        self.slot_meter=None
        self.slots={}

    def _require_actor(self):
        """Invalidate the current sample and release inputs without restarting the step."""
        if (not self.entry_done and not self.timeline and self.slot and
                not self._cycle_origin and not self._entry_actor and
                self._current()[0]!='switch'):
            # An unnumbered opener is bound to the actor we actually saw.
            # F(target) consumes the old step on switch-down, even if the
            # prompt is then canceled. Its tail still expects that target.
            self._entry_actor=self.pending_exec or self.slot
        self.candidate=None
        self.count=0
        self.resume_pending=not self.fallback
        self.execution_ready=False
        self.lit=None
        self.dim.clear()
        self._dim_stamp=None
        self.uncertain.update(self._casts)
        self._clear_readings()
        # An explicit rejection before handoff has already rolled the offer
        # back. A later interruption must keep the delegated attack's clock.
        self._attack_offer=None
        self.rejected()

    def interrupt(self,now):
        self._require_actor()
        self.resume=max(self.resume,now+.35)
        # Wait and delegated attack steps run against the original clock.
        # Never replay elapsed time or add the same red warning's delay twice.
        watching_spend=self.until_watch and (self._loops or self.attack_until)
        self.pre_cast=self.until_watch=None
        self.pre_cast_rid=None
        self.key_wait=0.
        self.if_watch=None
        self._cancel_execute()
        # The spend baseline is no longer attributable to the action. Discard
        # only that watcher, preserving the rest of an enclosing if_ branch.
        if self.stack and self.stack[-1].phase=='spend':
            self.stack.pop()
            self._advance()
        elif watching_spend:
            self._advance()
        if self.entry_done:self._entry_actor=None

    def defend(self,now):
        self.defended_at=now
        self.interrupt(now)

    def recovery(self,start,end):
        age=self.defended_at-self.entered
        return self.grace if age>=0 and start-.35<=age<=end+self.grace else 0.

    def _timed(self,key,seconds,*,advance=True):
        # The driver posts just one edge and returns immediately, so defense
        # can preempt any duration (including E on a non-first party slot).
        if key in self.held or (self.slot,key) in self.uncertain:
            if advance:self._advance()
            return 'idle'
        press,release={'L':('trial_mdown','trial_mup'),'R':('trial_rdown','trial_rup')}.get(
            key,('trial_down:'+key,'trial_up:'+key))
        self.hold_span=max(.01,seconds)
        self._ack=(key,press,release,advance)
        return press

    def rejected(self):
        if self._attack_offer:
            self._acted,self._until_round,self._until_waits=self._attack_offer
            self._attack_offer=None
            self.attack_until=0.
        # A refused key-down owns nothing. Existing holds, including a timed
        # key whose release lost the race to an interrupt, still need lifting.
        if self._proposal and self._proposal.startswith(('trial_up:','trial_mup','trial_rup')):
            if self._proposal not in self.held.values():
                self._queue_release((self._proposal,))
        self._proposal=None
        self._cycle_pending=self._exec_key=0
        self._queue_release(self.release_held())

    def confirm(self,now,owner,key,start,*,resource=False):
        """Accept only evidence for the matching cast on its original slot."""
        marker=(owner,key)
        if self._casts.get(marker)==start and now>start:
            self._casts.pop(marker,None)
            self.dim.discard(marker)
            self.uncertain.discard(marker)

    def sent(self,now,key,*,uncertain=False):
        if not key or key!=self._proposal:return
        self._proposal=None
        if not key.startswith(('trial_up:','trial_mup','trial_rup')):
            self._presses+=1
            if key=='trial_mdown':
                step=self._current()
                if step[0]=='until':step=step[2][0]
                if step[:2]==('tap','l_click'):self._clicks+=1
            for frame in self.stack:frame.condition=None
        self.entry_clock=now
        # A timed Lab dodge has its own tick. Neither edge is a skill cast.
        # Keep any existing cast delay without adding another one on release.
        if not self.timeline or key not in ('trial_down:SHIFT','trial_up:SHIFT'):
            self.sent_at=now
        if self.entry_done:self._acted=True
        if key.isdigit():
            if key in ('5','6'):
                if self._cycle_pending==int(key):
                    self._cycle_until=now+SWITCH_SETTLE
                    self._cycle_origin=self.slot
                    if uncertain:self.resume_pending=True
                    self._advance()
                self._cycle_pending=0
                return
            if self._exec_key==int(key):
                self.pending_exec=self._exec_key
                self._exec_key=0
                self.exec_deadline=now+EXECUTE_WAIT
                self._advance()
            # A proposed switch can still lose to a guard or stale capture.
            # Only an actual key-down starts the slot verification window.
            self.retries=self.retries+1 if self.target==int(key) else 0
            self.target=int(key)
            self.retry_at=now+1.7
            return
        if key=='execute':
            self._finish_execute(now)
            return
        if self._ack and key==self._ack[1]:
            name,_,release,advance=self._ack
            self._ack=None
            if advance is None:
                if release:self.held[name]=release
                else:self.held.pop(name,None)
                self._advance()
                if not release:return
            else:
                if release:
                    self.timed=(now+self.hold_span,name,release)
                    self.held[name]=release
                if advance:self._advance()
                else:
                    self._loops+=1
                    self._until_round=now+REPEAT_EVERY
            key=name
        if key in ('E','Q'):
            self._casts[self.slot,key]=now
            self.dim.discard((self.slot,key))
            if uncertain:self.uncertain.add((self.slot,key))
            self.tried.add(key)
            # Freeze every bar as it read before this cast, so the spend
            # trigger still sees the fall even though the next frame is 0.55 s
            # later. It is the slot meters: those are what a cast drains.
            self.pre_cast=(now,{**self.slots,None:self.slot_meter})
            self.pre_cast_rid=self.slot_rid

    def executed(self,now,delivered=False):
        """Finish an execute step after its single dispatch attempt.

        Even an unconfirmed attempt consumes the step: the same prompt must
        never be replayed, and the script must not stall behind it.
        """
        if self._proposal!='execute':return
        self._proposal=None
        if delivered:
            self._presses+=1
            for frame in self.stack:frame.condition=None
            if self.entry_done:self._acted=True
        self._finish_execute(now,delivered)

    def sample_resource(self,img,slot,now):
        """Read the meters for the role whose script is running.

        The reactor is the shared party charge; the slot meters are the bars the
        on-field character carries. A role may have more than one, as 雾宁 does
        with ammo marks above and a charge bar below, so every calibrated bar is
        read and kept by name. ``self.slot_meter`` stays the role's primary bar,
        which is what a script without an explicit slot name sees.
        """
        from combat_resources import (reactor, reactor_state, slot_meter,
                                      slot_names)
        rid=self.roster[slot-1] if slot and 0<slot<=len(self.roster) else None
        if rid is None:
            self._clear_readings()
            return
        reading=reactor(img)
        if reading is None:
            self.resource=None
            self.resource_full=None
            self.resource_level=None
        else:
            self.resource,self.resource_full=reading
            self.resource_level=reactor_state(reading)
        self.slot_rid=rid
        names=slot_names(rid)
        self.slots={name:slot_meter(img,rid,name) for name in names}
        self.slot_meter=self.slots[names[0]] if names else None

    def slot_reading(self,name=None):
        """The percent of one bar, by name, or the role's primary bar.

        A script that names a bar on a role that has only one of a different
        name gets None, which reads as "condition not met" rather than a guess.
        """
        if name is None:
            return self.slot_meter
        return self.slots.get(name)

    def cycling(self,now):
        return now<self._cycle_until

    def observe(self,now,slot,e_visible,q_visible):
        # Delivery belongs to exactly one proposal on this frame. A switch,
        # a loop action and an explicit up edge follow the same rule.
        self._ack=self._proposal=self._attack_offer=None
        self._cycle_pending=self._exec_key=0
        self.reason=''
        self.hold_span=10.
        if not slot:
            # The driver also releases the physical edges on a missing
            # portrait. Keep its outer attack paused until the actor is back.
            self._require_actor()
            return
        if self.pending_release:
            self.reason='等待释放旧按键'
            return 'idle'
        move=self._observe(now,slot,e_visible,q_visible)
        if move and move!='idle':self._proposal=move
        return move

    def _observe(self,now,slot,e_visible,q_visible):
        # Losing focus after key-down does not prove a miss. A later loop
        # must see this slot's icon go dark twice before it can cast again.
        if self._casts:
            if (slot!=self.slot or slot!=self.candidate or self.target
                    or now<max(self.resume,self.settle_until)):
                self.dim.clear()
            else:
                if self._dim_stamp is None or not 0<now-self._dim_stamp<=.35:
                    self.dim.clear()
                dark={(slot,k) for k,lit in (('E',e_visible),('Q',q_visible)) if lit is False}
                for owner,key in self.dim & dark:
                    self.confirm(now,owner,key,self._casts[owner,key])
                self.dim=dark.intersection(self._casts)
                self._dim_stamp=now
        if self.uncertain:
            if e_visible and (slot,'E') in self.uncertain:e_visible=None
            if q_visible and (slot,'Q') in self.uncertain:q_visible=None
        if self.fallback:
            return
        if slot!=self.candidate:
            self.candidate=slot
            self.count=1
            return
        self.count+=1
        if now<self.resume:
            self.reason='中断后复核主控'
            return
        if self.pending_exec:
            # Never repost a switch for a vanished prompt. Wait for the actor
            # originally requested, or give up on an unrelated manual switch.
            if now>=self.exec_deadline or slot not in (self.slot,self.pending_exec):
                self._cancel_execute()
                self.reason='处决未确认，跳过'
                return
            if slot!=self.pending_exec:
                self.reason='等待处决角色上场'
                return 'idle'
        if self._entry_actor and slot!=self._entry_actor:
            self.reason='等待原入场角色恢复主控'
            return 'idle'
        if self.target:
            if slot==self.target:
                self.switches+=1
                self.target=None
            elif slot==self.slot:
                if now<self.retry_at:
                    return
                if self.retries>=2:
                    self.fallback=True
                    self.resume_pending=False
                    return
                return str(self.target)
            else:
                # An unplanned handoff rebases without counting a switch.
                self.target=None
        if slot!=self.slot:
            self.slot=slot
            self.entered=now
            self.pre_cast=self.until_watch=None
            self.pre_cast_rid=None
            self.tried.clear()
            # A new character starts from its own script, not mid-fallback.
            self._fb_pass=False
            self._acted=False
            self._branch_hit=False
            self._cycle_pending=0
            # Switching away gives no evidence that the old icon went dark.
            self.dim.clear()
            self.lit=None
            self._loops=self._until_waits=0
            self._until_round=-1.
            self._clear_readings()
            self._ack=None
            # The party changed, so the skill icons are about to be washed out
            # white by the switch animation and fade back in. Until then a dark
            # icon is not evidence that the skill is unavailable.
            self.settle_until=now+SWITCH_SETTLE
            self.key_wait=0.
            self.execution_ready=False
            self.execution_wait=0.
            # The entry script keeps its place across the switch it performs.
            if self.entry_done:
                self.step=0
                self.stack.clear()
            elif (self.stack and not (self._cycle_origin or self.pending_exec or self._entry_actor)
                  and self._current()[0]!='switch'):
                self.stack.clear()
            self._cycle_origin=None
            self._entry_actor=None
            self.wait_until=self.attack_until=0.
            # A hold belongs to the step that started it. A switch ends it.
            self._queue_release(self.release_held())
            return
        self._entry_actor=None
        if self.timed:
            deadline,name,move=self.timed
            if now<deadline:return 'idle'
            self.timed=None
            self.held.pop(name,None)
            if self.release_at_end:self._queue_release(self.release_held())
            return move
        if self.cycling(now):
            self.reason='等待切人动画'
            return 'idle'
        if self._cycle_origin:
            # The timer alone cannot confirm which portrait took over after
            # a preemption. Never repeat a relative switch to find out.
            if self.resume_pending:
                self.reason='轮换键已发，等待主控切换'
                return 'idle'
            self._cycle_origin=None
        if self.pending_exec:
            if self.execution_ready:
                self.resume_pending=False
                self.execution_ready=False
                self.reason='处决提示已确认'
                return 'execute'
            self.reason='等待处决提示'
            return 'idle'
        return self.decide(now,slot,e_visible,q_visible)

    # --- program counter ---
    def _own_script(self):
        if not self.slot:return
        rid=self.roster[self.slot-1]
        if rid in self.errors:return
        return self.combos.get(rid) or self.combos.get(_script_alias(rid,self.roster))

    def _role_steps(self):
        if not self.slot or self.roster[self.slot-1] in self.errors:return
        if self._fb_pass:return self.fallback_steps
        return self._own_script() or self.fallback_steps or None

    def _steps(self):
        if not self.entry_done:
            return self.entry
        return self._role_steps()

    def _advance(self):
        """Move past the current step, unwinding finished branches."""
        self._loops=self._until_waits=0
        self.until_watch=None
        self._until_round=-1.
        self.key_wait=0.
        self.if_watch=None
        self.execution_wait=0.
        self.wait_until=0.
        self.attack_until=0.
        if self.stack:
            frame=self.stack[-1]
            frame.index+=1
            if frame.index<len(frame.branch):
                return
            self.stack.pop()
            self._advance()
            return
        if not self.entry_done:
            # A shared timeline uses the existing entry counter: it survives
            # each switch, including repeat visits to the same character.
            if self.timeline:
                step=self.entry[self.entry_step]
                if step[0]=='switch':self.entry_owner=step[1]
                ticks=self.timeline['ticks']
                if self.entry_step+1<len(ticks):
                    # Keep the relative gap after a late cast. Never rush to
                    # catch up with ticks missed during a cutscene or parry.
                    gap=ticks[self.entry_step+1]-ticks[self.entry_step]
                    self.entry_due=self.entry_clock+gap/10
                elif self.timeline['repeat']:
                    self.entry_step=0
                    self.entry_due=self.entry_clock+POST_CAST
                    self.tried.clear()
                    self.rounds+=1
                    self._finish_sequence()
                    return
            self.entry_step+=1
            if self.entry_step>=len(self.entry):
                self.entry_done=True
                self._branch_hit=False
                self.step=0
                self.tried.clear()
                self.reason='入场动作完成'
                self._finish_sequence()
            return
        steps=self._role_steps()
        if not steps:
            return
        self.step+=1
        if self.step>=len(steps):
            self.step=0
            if self._acted:self.rounds+=1
            self.tried.clear()
            # No implicit else after an unconditional action. A fallback
            # cannot trigger itself, even when it only contains conditions.
            self._fb_pass=bool(self.fallback_steps and not self._fb_pass
                               and self._own_script() and not self._branch_hit
                               and all(step[0]=='if' for step in steps))
            # Give the explicit fallback one pass before yielding to normal
            # attacks. An all-skipped pass must not immediately start again.
            self._empty_pass=not self._acted and not self._fb_pass
            self._acted=False
            self._branch_hit=False
            self._finish_sequence()

    def _current(self):
        """The step to run now, or None when there is nothing to do."""
        if self.stack:
            frame=self.stack[-1]
            if frame.index<len(frame.branch):
                return frame.branch[frame.index]
        if not self.entry_done:
            if self.entry_step<len(self.entry):
                return self.entry[self.entry_step]
            self.entry_done=True
            self.step=0
        steps=self._role_steps()
        if not steps or self.step>=len(steps):
            return None
        return steps[self.step]

    def _baseline(self,now,name=None):
        # The pre-cast reading is the only reliable "before" value: the frame
        # that carries the fall arrives one settle later.
        if (self.pre_cast and self.pre_cast_rid==self.slot_rid
                and 0<=now-self.pre_cast[0]<=BASELINE_AGE):
            base=self.pre_cast[1]
            return base.get(name) if isinstance(base,dict) else base
        return self.slot_reading(name)

    def _spent(self,frame,name=None):
        """True when the character's bar has fallen far enough.

        This reads the slot meter, not the reactor. The reactor is a party-wide
        charge that only ever fills and empties, so a fall threshold means
        nothing on it; the per-character bar is what a cast actually drains.
        """
        value=self.slot_reading(name)
        if value is None:
            return False
        base=frame.baseline
        if base is None:
            base=self._baseline(frame.armed_at or 0.,name)
        if base is None:
            return False
        return base-value>=frame.drop

    # --- one frame ---
    def _check_branch(self,now,e_visible,q_visible):
        """Revalidate only predicates whose action never left the dispatcher."""
        for index,frame in enumerate(self.stack):
            condition=frame.condition
            if condition is None:continue
            if self._satisfied(condition,now,e_visible,q_visible):continue
            if condition[0]=='key':
                reading=e_visible if condition[1]=='E' else q_visible
            elif condition[0]=='level':
                reading=self.resource_level
            else:
                reading=self.slot_reading(condition[2])
            if reading is None:
                if self.if_watch is None:self.if_watch=now+KEY_WAIT
                if now<self.if_watch:
                    self.reason='中断后复核分支条件'
                    return False
            # This if_ has not committed. Skip just its body, leaving the
            # parent's next instruction (and any prior presses) intact.
            del self.stack[index:]
            if not self.stack and not self._acted:self._branch_hit=False
            self._advance()
            break
        self.if_watch=None
        return True

    def decide(self,now,slot,e_visible,q_visible):
        self.entry_clock=now
        if not self.roster or slot is None:
            self.reason='等待主控头像'
            return
        self._empty_pass=False
        if self.resume_pending:
            if not self._check_branch(now,e_visible,q_visible):return 'idle'
            if not self.timeline or self.entry_done:self.resume_pending=False
            if self._empty_pass:return None
        # The entry script runs even for a party nobody configured, because it
        # is what puts the intended opener on field in the first place.
        if self.entry_done and not self._role_steps():
            self.reason='无出招表，留场普攻'
            return
        # The settle delay only gates new keys. A spend watcher must keep
        # running through it, because that is exactly when the bar falls.
        settled=now-self.sent_at>=POST_CAST
        for _ in range(MAX_LOOP):
            if self.pending_release:
                self.reason='等待释放旧按键'
                return 'idle'
            frame=self.stack[-1] if self.stack else None
            if frame is not None and frame.phase=='spend':
                if frame.armed_at is None:
                    frame.armed_at=now
                if now-frame.armed_at>=frame.window:
                    self.stack.pop()
                    self._advance()
                    self.reason='资源未下降，跳过分支'
                    if self._empty_pass:return None
                    continue
                if self._spent(frame,frame.slot):
                    frame.phase='run'
                    frame.index=0
                    self._branch_hit=True
                    self.reason='资源已消耗，执行分支'
                    continue
                self.reason=f'等待资源条下降（{now-frame.armed_at:.1f}/{frame.window:g}s）'
                return 'idle'
            step=self._current()
            if step is None:
                self.reason='无出招表，留场普攻'
                return
            if self.timeline and not self.entry_done:
                if now<self.entry_due:
                    self.reason='等待下一个排轴动作'
                    return 'idle'
                if step[0]!='switch' and slot!=self.entry_owner:
                    self.reason='复核排轴角色'
                    return str(self.entry_owner)
                self.resume_pending=False
            if not settled and step[0] in ('key','hold'):
                self.reason='技能后摇，等待'
                return 'idle'
            out=self._run(step,now,e_visible,q_visible)
            if self._empty_pass:
                self.reason='本轮无可执行指令，留场普攻'
                return None
            if out is KEEP:
                continue
            return out
        self.reason='出招表空转，等待'
        return 'idle'

    def _offer_attack(self,now,duration):
        # None hands control to the outer attack helper. A final priority
        # check can still veto the first handoff on this frame.
        self._attack_offer=(self._acted,self._until_round,self._until_waits)
        if self.entry_done:self._acted=True
        self.attack_until=now+duration

    def _run(self,step,now,e_visible,q_visible):
        kind=step[0]
        # Raw E/Q edges deliberately bypass icon brightness in recorded axes,
        # but even a raw edge must not replay an unresolved cast on recovery.
        if (kind=='hold' or kind=='press' and step[1]=='E' or
                kind=='keyhold' and step[1]=='keydown' and step[2] in ('E','Q')):
            key=step[2] if kind=='keyhold' else 'E'
            if (self.slot,key) in self.uncertain:
                if not self.key_wait:self.key_wait=now+KEY_WAIT
                if now<self.key_wait:
                    self.reason=f'等待上次 {key} 复核'
                    return 'idle'
                self._advance()
                return KEEP
        if kind in ('if','until') and step[1][0]=='key':
            name=step[1][1]
            if (e_visible if name=='E' else q_visible) is None:
                if self.if_watch is None:self.if_watch=now+KEY_WAIT
                if now<self.if_watch:
                    self.reason=f'等待 {name} 图标可读'
                    return 'idle'
                self._advance()
                return KEEP
            self.if_watch=None
        if kind=='until':
            return self._until(step,now,e_visible,q_visible)
        if kind=='if':
            condition=step[1]
            if condition[0]=='spend':
                # condition: ('spend', window, drop, slot name or None)
                name=condition[3] if len(condition)>3 else None
                watch=_Frame(step[2],condition[1],condition[2],self._baseline(now,name),name)
                watch.armed_at=now
                self.stack.append(watch)
                self.reason='等待资源条下降' if name is None else f'等待 {name} 下降'
                return 'idle'
            if condition[0]=='level':
                # full / empty read the meter as it stands, no waiting. Half is
                # its own state: it must satisfy neither condition.
                want='full' if condition[1] else 'empty'
                have=self.resource_level
                if have==want:
                    self.stack.append(_Frame(step[2],condition=condition))
                    self._branch_hit=True
                    self.reason=f'条件 {want}，执行分支'
                    return 'idle'
                self.reason=(f'条件 {want} 未满足，跳过' if have is not None
                             else '反应釜读不到，跳过')
                self._advance()
                return KEEP
            if condition[0]=='slot':
                # condition: ('slot', limit, slot name or None)
                limit=condition[1]
                which=condition[2] if len(condition)>2 else None
                have=self.slot_reading(which)
                label=which or '资源槽'
                if have is not None and have<=limit:
                    self.stack.append(_Frame(step[2],condition=condition))
                    self._branch_hit=True
                    self.reason=f'{label} {have:.0f}% ≤ {limit:g}%，执行分支'
                    return 'idle'
                if have is None:
                    self.reason=f'{self.slot_rid or "该角色"}无 {label} 读数，跳过'
                else:
                    self.reason=f'{label} {have:.0f}% > {limit:g}%，跳过'
                self._advance()
                return KEEP
            lit_name=condition[1]
            lit=e_visible if lit_name=='E' else q_visible
            if lit:
                self.stack.append(_Frame(step[2],condition=condition))
                self._branch_hit=True
                self.reason=f'条件 {lit_name} 已亮，执行分支'
                return 'idle'
            # Right after a switch the icons are washed out white and fade back
            # in, so "not lit" means nothing yet. Waiting costs a fraction of a
            # second; skipping would throw the whole branch away.
            if self.settle_until and now<self.settle_until:
                self.reason=f'切人动画，等待 {lit_name} 判据恢复'
                return 'idle'
            self.reason=f'条件 {lit_name} 未亮，跳过'
            self._advance()
            return KEEP
        if kind=='execute':
            return self._execute_step(step,now)
        if kind=='wait':
            if self.wait_until==0.:
                if self.entry_done:self._acted=True
                self.wait_until=now+step[1]
                self.reason=f'等待 {step[1]:g}s'
                return 'idle'
            if now<self.wait_until:
                self.reason=f'等待 {step[1]:g}s'
                return 'idle'
            self.wait_until=0.
            self._advance()
            return KEEP
        if kind=='switch':
            return self._switch_step(step)
        if kind=='attack':
            if self.attack_until==0.:
                self._offer_attack(now,step[1])
                self.reason='长按普攻'
                return None
            if now<self.attack_until:
                self.reason='长按普攻'
                return None
            self.attack_until=0.
            self._advance()
            return KEEP
        if kind=='hold':
            self.reason='长按 E'
            return self._timed('E',step[2])
        if kind=='keyhold':
            return self._keyhold(step,now)
        if kind=='mousehold':
            return self._mousehold(step,now)
        if kind=='tap':
            self.reason=step[1]
            return self._timed(step[1][0].upper(),step[2])
        if kind=='press':
            self.reason=step[1]
            key={'jump':'SPACE','dodge':'SHIFT'}.get(step[1],step[1])
            return self._timed(key,.06)
        if kind=='walk':
            key=next(k for k,v in WALK_KEYS.items() if v==step[1])
            self.reason='移动'
            return self._timed(key,step[2])
        if kind=='key':
            name=step[1]
            # A Lab sequence can intentionally use the same skill at distinct
            # ticks, even when both the last and first slots are identical.
            if name in self.tried and not (self.timeline and not self.entry_done):
                self._advance()
                return KEEP
            lit=e_visible if name=='E' else q_visible
            if not lit:
                # A switch animation washes the icon out. That is not a "no".
                if self.settle_until and now<self.settle_until:
                    self.reason=f'切人动画，等待 {name} 判据恢复'
                    return 'idle'
                # One unreadable icon must not stall the script: the steps
                # behind it, such as the switch that rotates the party, would
                # never run. Wait a bounded time, then skip it.
                if not self.key_wait:
                    self.key_wait=now+KEY_WAIT
                    self.reason=f'等待 {name} 亮起'
                    return
                if now<self.key_wait:
                    self.reason=f'等待 {name} 亮起'
                    return
                self.key_wait=0.
                self.reason=f'{name} 一直未亮，跳过'
                self._advance()
                return KEEP
            self.reason='技能图标可用'
            if step[2]:return self._timed(name,step[2])
            # Unlike a timed edge the dispatcher owns both down and up.
            # Keep the current branch until it reports a press.
            self._ack=(name,name,None,True)
            return name
        self.reason='未知步骤'
        self._advance()
        return KEEP

    def _manual(self,key,down,press,release):
        # Arm no release until the guard confirms that a press left the app.
        if down==(key in self.held):
            self._advance()
            return KEEP
        move=press if down else release
        self.reason=('按住 ' if down else '松开 ')+('左键' if key=='L' else key)
        self._ack=(key,move,release if down else None,None)
        return move

    def _keyhold(self,step,now):
        _,name,key=step
        return self._manual(key,name=='keydown',f'trial_down:{key}',f'trial_up:{key}')

    def _mousehold(self,step,now):
        return self._manual('L',step[1]=='mousedown','trial_mdown','trial_mup')

    def _until(self,step,now,e_visible,q_visible):
        """Repeat a key until the condition holds, or the loop budget runs out.

        The condition is re-read every frame. The key is resent on a short
        cadence, because one press rarely empties a full bar. The inner command
        is sent directly: going through the step machine would let its
        two-frame icon check advance the outer program counter.
        """
        condition,branch=step[1],step[2]
        if ((condition[0] in ('slot','spend') and self.slot_reading(condition[-1]) is None)
                or (condition[0]=='level' and self.resource_level is None)):
            self.reason='资源不可读，跳过循环'
            self._advance()
            return 'idle'
        if condition[0]=='spend':
            if self.until_watch is None:
                name=condition[3]
                self.until_watch=_Frame((),condition[1],condition[2],self._baseline(now,name),name)
                self.until_watch.armed_at=now
            if now-self.until_watch.armed_at>=self.until_watch.window:
                self.reason='资源未下降，结束循环'
                self._advance()
                return KEEP
        if self._satisfied(condition,now,e_visible,q_visible):
            self.reason='条件已满足，结束循环'
            self._until_round=-1.
            self._advance()
            return KEEP
        if self.attack_until and now<self.attack_until:return None
        self.attack_until=0.
        if now<self._until_round:
            self.reason='循环等待下一次按键'
            return 'idle'
        if self._loops+self._until_waits>=REPEAT_LIMIT:
            self.reason='循环次数用完，继续下一步'
            self._advance()
            return KEEP
        inner=branch[0]
        # Only sent() consumes a press. A dark icon or an externally owned
        # attack uses a bounded observation interval, never a fictitious tap.
        move=None
        if inner[0]=='key':
            name=inner[1]
            lit=e_visible if name=='E' else q_visible
            if not lit:
                self.reason=f'循环等待 {name} 亮起'
                move='idle'
            else:
                self.reason=f'循环第 {self._loops+1} 次'
                if inner[2]:move=self._timed(name,inner[2],advance=False)
                else:
                    self._ack=(name,name,None,False)
                    move=name
        elif inner[0]=='hold':
            self.reason='循环内长按'
            move=self._timed('E',inner[2],advance=False)
        elif inner[0]=='tap':
            move=self._timed(inner[1][0].upper(),inner[2],advance=False)
        else:
            self.reason='循环内长按普攻'
            self._offer_attack(now,inner[1])
        if not move or move=='idle':
            self._until_waits+=1
            self._until_round=now+REPEAT_EVERY
        return move

    def _satisfied(self,condition,now,e_visible,q_visible):
        if condition[0]=='level':
            want='full' if condition[1] else 'empty'
            return self.resource_level==want
        if condition[0]=='slot':
            # An unreadable bar never satisfies the loop, so a missing reading
            # ends on the press budget rather than spinning forever.
            which=condition[2] if len(condition)>2 else None
            have=self.slot_reading(which)
            return have is not None and have<=condition[1]
        if condition[0]=='key':
            return e_visible if condition[1]=='E' else q_visible
        if condition[0]=='spend':
            frame=self.until_watch
            return bool(frame is not None and self._spent(frame,frame.slot))
        return False
