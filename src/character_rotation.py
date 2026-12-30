"""Role-specific action rules for the built-in automatic rotation only.

A visit starts when the HUD confirms the actor. Taps count delivered commands,
not hits. No timer, table entry, or bench prediction can authorize E or Q.
The driver still checks the actor, battle, focus and defense before dispatch.
"""
from dataclasses import dataclass

from combat_resources import DETECTIVES
from silver_match import ROLES


@dataclass(frozen=True)
class Sequence:
    order: str             # priority among simultaneously available skills
    build: int             # paced taps before leaving an empty visit
    after_e: int = 0       # ordinary attack follow-up on a delivered E
    after_q: int = 0       # after an observed Q receipt
    parts: int = 1         # max E chain, needs a new receipt and live glyph
    recovery: float = .38  # earliest follow-up after an observed short cast


# The roster is indexed by character ID, never position, outfit or party name.
# Extra phases (charging, firearm, stance, flower, etc.) are handled below.
_DETECTIVE = Sequence('EQ', 2, parts=3, recovery=.31)
SEQUENCES = {
    '1001': _DETECTIVE,                                     # 雾宁
    '1002': _DETECTIVE,                                     # 海基
    '1003': Sequence('QE', 2, after_e=1),                   # 法索 · 不使用耗血长按
    '1004': Sequence('QE', 3, after_e=3),                   # 阿芙 · 补弹、滑铲、射击
    '1005': Sequence('EQ', 2, after_e=1, parts=2),          # 格林 · 电池、追踪
    '1006': Sequence('EQ', 2, after_e=1, recovery=.44),     # 劳伦 · 本能重击
    '1007': Sequence('QE', 3, recovery=.34),                # 尔阁 · 醉意后消耗泡沫
    '1008': Sequence('EQ', 2, after_e=1, parts=2, recovery=.34),  # 边沁 · 接第三段
    '1009': Sequence('EQ', 4, after_e=1, recovery=.46),     # 咯噔队长 · 气泵与压力
    '1010': Sequence('QE', 2, parts=3, recovery=.32),       # 蓝舌 · 增伤、短镖
    '1011': Sequence('QE', 2, after_e=2, after_q=1),        # 考狄莱 · 收车，再接第三段
    '1013': Sequence('EQ', 1, after_e=1, recovery=.33),     # 梭闪 · 送递后接第五段
    '1014': Sequence('EQ', 2, after_e=3, recovery=.33),     # 菲斯 · 投雷后点射
    '1016': Sequence('Q', 3, after_q=1),                    # 古科 · 只有蓄力 E
    '1501': Sequence('QE', 3, recovery=.65),                # 厄什栗 · 保护淬火
    '1502': Sequence('EQ', 2, recovery=.45),                # 库拉蒂 · 先盾再增伤
    '1503': Sequence('EQ', 3, after_e=3, parts=3),          # 雷可司 · 棍击接三段普攻
    '1504': Sequence('EQ', 3, recovery=.46),                # 红蔷薇 · 明快节律
    '1505': Sequence('QE', 2, recovery=.52),                # 馨西亚二世 · 糖分和跃击独立
    '1507': Sequence('EQ', 2, recovery=.92),                # 摩戈 · 引导结束再交接
    '1509': Sequence('EQ', 2, recovery=.36),                # 汀思黎 · 开镜后按余弹射击
}

HOLD_E = 'trial_down:E'
HOLD_A = 'trial_mdown'
HOLDS = (HOLD_E, HOLD_A)


class RoleCycle:
    """One bounded follow-up at a time. Interruptions never replay an edge."""
    def __init__(self, roster):
        self.roster = tuple(roster)
        self.full_reactor = False
        self.reactor_sample = None
        self.held_until = 0.
        self.held = ''
        self.reset_visit(None)

    def reset_visit(self, slot):
        self.actor = slot
        self.job = ''
        self.switched_in = False
        self.jump_until = self.jump_end = 0.
        self.jump_latched = self.jump_full = False
        self.rid = self.roster[slot-1] if slot else None
        self.rule = SEQUENCES.get(self.rid)
        self.count = self.taps = self.remaining = 0
        self.next_tap = self.deadline = self.restart_until = 0.
        self.recover_until = 0.
        self.reload_at = None
        self.reload_from = self.gravity_start = None
        self.arrival_reload = self.impact_until = 0.
        self.second_volley = self.gravity_spent = False
        self.execution_refill = None
        self.cancelled = False
        self.pending_q = None
        self.next_charge = None
        self.held = ''
        self.held_until = 0.
        self.charge_attempted = False
        self.quench_spent = False
        self.letter_attempted = self.letter_spent = False
        self.quench_settle_until = 0.
        self.joint_until = self.release_until = self.swap_after = 0.
        self.finish_until = None
        self.loading_hold = False
        self.load_sample = None
        self.load_retry_until = 0.
        self.load_retried = self.load_after_gap = False
        self.hold_rechecked = False
        self.fire_started = self.fire_until = 0.
        self.scope_check = None
        self.cannon_spent = False
        self.fired = self.initial_rounds = self.shot_tries = self.rounds_verified = 0
        self.steel_at_shot = None
        self.sighted_at = self.sight_seen = self.last_shot = 0.
        self.proposed = ''
        self.renew = False
        self.clear_samples()

    def clear_samples(self):
        self.reactor_sample = self.pay_sample = self.last_lit = None
        self.dial_sample = self.dial_blank = None
        self.jump_ready = False
        self.dim_count = 0
        self.rising = self.chain_dark = None
        self.full_reactor = self.reactor_visible = False
        self.stable = {}
        self.bars = {}

    def interrupt(self, *, movie=False, keep_taps=False, keep_jump=False,
                  keep_charge=False, pending_q=None):
        self.clear_samples()
        # A Q movie may hide the HUD before the first receipt. Only fresh
        # post-movie evidence can start a continuation. A guard cancels it.
        if not movie and not keep_jump and not keep_taps and not keep_charge:
            self.cancelled = True
        self.pending_q = pending_q
        # A waiting third attack can no longer be attributed to the two
        # taps before a guard, dodge, manual input or a hidden HUD.
        self.taps = 0
        self.loading_hold = False
        self.load_sample = None
        self.load_retry_until = 0.
        self.load_after_gap = False
        self.quench_settle_until = 0.
        self.joint_until = self.release_until = 0.
        if not keep_taps:
            self.fire_until = 0.
        self.finish_until = None
        self.recover_until = 0.
        self.reload_at = None
        self.reload_from = self.gravity_start = None
        self.arrival_reload = self.impact_until = 0.
        self.second_volley = False
        self.execution_refill = None
        if not movie:
            self.gravity_spent = False
        if not keep_taps:
            self.remaining = 0
        if not keep_charge:
            self.next_charge = None
        self.proposed = ''
        self.held = ''
        self.held_until = self.restart_until = 0.
        if not keep_jump:
            self.jump_until = self.jump_end = 0.
            self.jump_full = False
        self.renew = False

    def sample(self, now, slot, bars, reactor):
        if slot != self.actor or not self.rule or bars is None:
            self.clear_samples()
            return
        prev = self.pay_sample
        self.pay_sample = now, dict(bars)
        self.bars = self.pay_sample[1]
        self.stable = {}
        if prev and 0 < now-prev[0] <= .35:
            self.stable = {k: v for k, v in self.bars.items()
                           if v is not None and v == prev[1].get(k)}
            if (self.rid in DETECTIVES and self.switched_in and not self.count and not self.taps
                    and prev[1].get('ammo') is not None
                    and (self.bars.get('ammo') or 0) > prev[1]['ammo']):
                # During entry, the last refill led the landing by 1.1-1.3 s.
                # Only a visible rise on this incoming actor reserves time.
                self.arrival_reload = now+1.30
            if self.count == 3 and self.impact_until and self.gravity_start is not None:
                # The bar often alternates between 62/63, 72/73 or 92/93.
                # Require two readings with a verified E3 gain; a hold still
                # needs the original exact full pair, even at 99.
                a, b = prev[1].get('charge'), self.bars.get('charge')
                if (a is not None and b is not None and abs(a-b) <= 1
                        and self.gravity_start+28 <= min(a, b) and max(a, b) < 100):
                    self.second_volley = True
        # Latch the first possible finisher even while E is recovering.
        # Only a fresh matching pair can cast it. A flickering indicator
        # must never continually extend the check or strand the rotation.
        if (self.rid == '1501' and self.quench_spent
                and not self.held and now >= self.quench_settle_until):
            if (self.stable.get('sword') == 0
                    or (self.stable.get('gauge') is not None and self.stable.get('gauge') < 100)):
                self.quench_spent = False
        if self.rid == '1013':
            # Only this released arrow can own a fresh pair of unlit crests.
            # A rejected press, interruption or expired check owns no receipt.
            if self.letter_attempted and self.release_until and not self.held:
                if now >= self.release_until:
                    self.release_until = 0.
                elif self.stable.get('joint') == 0:
                    self.letter_spent = True
                    self.release_until = 0.
            if not self.letter_attempted and not self.joint_until and self.bars.get('joint') == 100:
                self.joint_until = now+.48
        elif (self.rid in DETECTIVES and not self.charge_attempted
              and self.finish_until is None and self.bars.get('charge') == 100):
            # E3 can fill gravity before its glyph has recovered. Keep
            # this one check alive through the remainder of the animation.
            self.finish_until = now+(1.20 if self.count in (3, 6) else .72)
        self.reactor_visible = reactor is not None
        self.full_reactor = (reactor is True and self.reactor_sample is not None
                             and 0 < now-self.reactor_sample <= .35)
        self.reactor_sample = now if reactor is True else None

    @property
    def name(self):
        return ROLES[self.rid]['name']

    def order(self):
        # An uncalibrated second bar cannot establish a gravity combo.
        if self.rid in DETECTIVES and self.bars.get('charge') is None:
            return 'QE'
        if self.rid == '1505' and self.stable.get('fluff') == 100:
            return 'EQ'
        return self.rule.order

    def sent(self, now, key, uncertain=False):
        kind, self.proposed = self.proposed, ''
        if key in HOLDS:
            if self.rid == '1013' and key == HOLD_A:
                self.letter_attempted = True
            elif self.rid == '1501' and key == HOLD_A:
                self.quench_spent = True
            else:
                self.charge_attempted = True
            self.next_charge = None
            self.remaining = 0
            if key == HOLD_E:
                self.count = self.rule.parts
            if not uncertain:
                self.held = key
                self.held_until = now+self.hold_span
                if kind != 'load':
                    self.swap_after = max(self.swap_after, self.held_until+.16)
                self.next_tap = self.held_until+.10
                self.pay_sample = None
                self.stable = {}
                if kind == 'load':
                    self.loading_hold = True
                    self.load_start = self.load_progress = self.load_seen = now
                    self.loaded = self.bars.get('lance') or 0
                    self.load_sample = None
                    self.load_edge = None
                if self.rid == '1013' and key == HOLD_E:
                    # A fresh transformation can grant another letter, but
                    # cannot re-spend an unchanged seal from the prior hit.
                    if self.letter_spent:
                        self.letter_attempted = self.letter_spent = False
                    # The seal can appear during the slash after release.
                    self.joint_until = self.held_until+1.40
                elif self.rid == '1013' and key == HOLD_A:
                    self.joint_until = 0.
                    # The flip and draw continue after button-up. A queued
                    # arrow was still drawing .86 s after release. Bound the
                    # review once and leave immediately on a verified spend.
                    self.release_until = self.held_until+1.70
                elif self.rid in DETECTIVES and key == HOLD_E:
                    self.release_until = now+1.38
                elif self.rid == '1501' and key == HOLD_A:
                    self.quench_settle_until = self.held_until+.55
                    self.swap_after = max(self.swap_after, self.quench_settle_until)
            return
        if key == 'tap':
            self.next_tap = now+.28
            self.swap_after = max(self.swap_after, now+.27)
            if uncertain and self.rid in DETECTIVES and kind == 'follow':
                self.cancelled = True
                self.remaining = 0
            if not uncertain:
                if kind in ('follow', 'build'):
                    self.recover_until = now+.16
                if kind == 'fire':
                    self.fired += 1
                    self.shot_tries += 1
                    self.steel_at_shot = self.stable.get('lance')
                    self.last_shot = now
                    self.next_tap = now+.84
                    self.swap_after = max(self.swap_after, now+.65)
                if kind == 'follow':
                    if self.rid in DETECTIVES:
                        self.reload_at = now
                        self.reload_from = self.bars.get('ammo')
                        self.recover_until = now+.28
                    self.remaining = max(0, self.remaining-1)
                elif kind == 'build':
                    self.taps += 1
            return
        if key not in ('E','Q'):
            return
        self.next_charge = None
        self.remaining = 0
        self.renew = False
        self.chain_dark = None
        self.cancelled = False
        if key == 'E':
            self.reload_at = None
            if self.rid in DETECTIVES and not self.count:
                self.gravity_start = self.bars.get('charge')
            self.count += 1
        if uncertain:
            self.jump_until = self.jump_end = 0.
            return
        if key == 'E':
            if self.rid == '1505':
                if kind == 'bounce':
                    self.jump_latched = True
                    self.jump_ready = False
                    if self.jump_full:
                        self.jump_full = False
                        self.jump_until = self.jump_end = 0.
                    else:
                        self.jump_until = min(self.jump_end, now+1.36) if self.count < 3 else 0.
                elif (self.reactor_visible and self.bars.get('fluff') != 100
                      and self.bars.get('dial') is None):
                    self.jump_end = now+3.8
                    self.jump_until = now+1.58
                    self.jump_latched = False
                    self.dial_sample = self.dial_blank = None
            # A firearm is armed before the icon dims. A short tap is
            # needed to fire, but is not evidence that a cartridge was spent.
            if self.rid == '1509':
                self.begin_cannon(now)
            elif self.job in ('letter', 'delivery'):
                # Leave room for the transformed E instead of inserting A.
                self.follow(now, 0)
            else:
                self.follow(now, self.rule.after_e, max(.43, self.rule.recovery))

    def follow(self, now, count, delay=0.):
        self.remaining = count
        self.next_tap = now+delay
        self.deadline = self.next_tap+.36*count+.40

    def receipt(self, now, key, start, resource):
        follow_limit = None
        if self.cancelled:
            if (key != 'Q' or self.pending_q != start
                    or self.rid not in ('1011', '1505') or self.charge_attempted):
                self.pending_q = None
                return
            self.pending_q = None
            late_limit = start + (1.90 if self.rid == '1011' else 1.35)
            if now >= late_limit:
                return
            follow_limit = start + (2.35 if self.rid == '1011' else 1.75)
            self.cancelled = False
        else:
            self.pending_q = None
        if key == 'Q':
            if self.rule.after_q:
                self.follow(now, self.rule.after_q, .08)
                if follow_limit is not None:
                    self.deadline = min(self.deadline, follow_limit)
            if self.rid == '1505':
                until = now+.88 if follow_limit is None else min(now+.88, follow_limit)
                self.next_charge = ('sugar', until) if now < until else None
            if self.rid == '1011':
                until = now+1.46 if follow_limit is None else min(now+1.46, follow_limit)
                self.next_charge = ('rpm', until) if now < until else None
            if self.rid == '1503':
                # A replenishment doesn't itself prove a new E. Require a
                # new bright pair after the ultimate and cap the sequence.
                self.renew = self.count < self.rule.parts
                self.restart_until = now+2.4
        elif self.rid in DETECTIVES:
            ammo = self.bars.get('ammo')
            charge = self.bars.get('charge')
            if not resource or charge == 100:
                return
            # E2 -> A5 -> E3 for an on-field dealer. Keep the two short
            # preparation visits distinct. A5 restores rounds only on hit.
            sustain = self.job in ('', 'field') and self.gravity_start is not None
            if sustain and (self.count in (3, 6) or (charge or 0) >= 90):
                self.impact_until = now+.55
            bridge = sustain and (self.gravity_start < 40 or (ammo or 0) < 33)
            if (ammo == 0 or self.count in (2, 5) and (ammo == 17 or bridge)
                    or self.count == 3 and self.job != 'volley'
                    and (not sustain or ammo == 17 or charge == self.gravity_start)):
                self.follow(now, 1, max(.20, start+.45-now) if self.count in (2, 5) else .20)
        elif self.rid == '1504':
            self.next_charge = 'petals', min(start+10., now+1.15)
        elif self.rid == '1505' and not resource:
            if not self.jump_until and self.job != 'bounce' and self.count == 1:
                self.next_charge = 'sugar', now+.90
        elif self.job == 'spray' and self.rid == '1014' and self.remaining == 3:
            self.next_charge = 'shoot', now+.75
        elif self.count < self.rule.parts:
            # Only a visible new window after an attributed E can arm E2.
            self.renew = True
            self.restart_until = now+(2.6 if self.rid in ('1503','1005') else 1.55)

    def reload_failed(self, now):
        # A after E2 can land as A5, replenishing the final round. Do not
        # spend the rest of the entire chain window tapping at a confirmed
        # empty HUD. An unreadable bar or pending gravity hold is not empty.
        return (self.reload_at is not None and now-self.reload_at >= .55
                and self.stable.get('ammo') == 0 and self.stable.get('charge', 100) < 100)

    def repeat(self, now):
        return self.renew and self.count < self.rule.parts and now < self.restart_until

    def charge(self, now, key, why, seconds):
        self.proposed = 'charge'
        self.hold_span = seconds
        return key, self.name+'，'+why

    def shots_left(self):
        steel = self.bars.get('lance')
        return {33: 1, 67: 2, 100: 3}.get(steel, 0) + int(self.bars.get('heavy') == 100)

    def begin_cannon(self, now):
        """E changes stance. Only the scoped normal attack spends a round."""
        self.fired = self.shot_tries = self.rounds_verified = 0
        self.sighted_at = self.sight_seen = self.last_shot = 0.
        self.initial_rounds = self.remaining = self.shots_left()
        self.cannon_spent = False
        self.fire_started = now
        # E can enter the sight in half a second, or spend over 1.5 s
        # in the preceding slash. No observation can renew this deadline.
        self.fire_until = self.deadline = now+2.5+1.55*self.initial_rounds
        self.next_tap = now+.20

    def cannon_follow(self, now):
        """Only fire inside the gun sight. A mouse tap is not a paid round."""
        if not self.fire_until:
            return None
        sight = self.stable.get('sight')
        if sight == 100:
            if not self.sighted_at:
                self.sighted_at = now
            self.sight_seen = now
        # Spent cartridges briefly flare, and the neighbouring round can
        # disappear for several frames. Let recoil settle before counting.
        steel, heavy = self.stable.get('lance'), self.stable.get('heavy')
        count = self.shots_left() if steel in (0, 33, 67, 100) and heavy in (0, 100) else None
        # A late heavy tip or a queued attack can change the magazine
        # before the first scoped click. Neither is our receipt. Keep the
        # original deadline and ignore a whole-magazine flash to zero.
        if (not self.fired and sight == 100 and count is not None
                and (count or self.remaining == 1)):
            self.initial_rounds = self.remaining = count
        if (self.last_shot and now-self.last_shot >= .65 and count is not None
                and now < self.fire_until):
            # Steel 3 -> 2 plus a late heavy 0 -> 1 leaves the total
            # unchanged. Only the first scoped click with that exact
            # transition can establish the fourth round.
            if (self.fired == 1 and self.initial_rounds == 3 and self.steel_at_shot == 100
                    and sight == 100 and steel == 67 and heavy == 100):
                self.initial_rounds = self.remaining = 4
            # While the camera is still up, a zero can be recoil glare.
            # The normal final receipt can settle sooner after scope exit.
            if (count == self.remaining-1 and (count or sight == 0)
                    or count == 0 and now-self.last_shot >= 1.15):
                # A single click followed by a four-to-zero jump is a
                # reason to stop, never proof that four shots were fired.
                if count == self.remaining-1:
                    self.rounds_verified += 1
                self.remaining = count
                self.shot_tries = 0
                self.last_shot = 0.
        if not self.remaining:
            self.fire_until = 0.
            self.cannon_spent = True
            return 'idle', '汀思黎，弹仓已清空'
        # The camera may exit before the last debit settles. The grace
        # only permits observation; a click still needs a live scope.
        settling = self.remaining == 1 and self.last_shot and now-self.last_shot < 1.60
        if (now >= self.fire_until or
                not self.sighted_at and now-self.fire_started >= 2.5 or
                self.sighted_at and now-self.sight_seen >= 1.15 and not settling):
            self.remaining = 0
            self.fire_until = 0.
            return 'idle', '汀思黎，未确认开镜或余弹，结束本次射击'
        if sight != 100:
            return 'idle', '汀思黎，等待开镜'
        if count is None or count != self.remaining:
            return 'idle', '汀思黎，复核弹仓'
        if self.last_shot:
            if now-self.last_shot < 1.24:
                return 'idle', '汀思黎，等待扣弹'
            # One retry only for a still-armed shot after a full recoil
            # interval. Never renew the visit or fire on a stale picture.
            if self.shot_tries >= 2 or self.fired >= self.initial_rounds+2:
                self.remaining = 0
                self.fire_until = 0.
                return 'idle', '汀思黎，未确认开镜或余弹，结束本次射击'
        if now < self.next_tap:
            return 'idle', '汀思黎，等待枪炮后摇'
        self.proposed = 'fire'
        return 'tap', '汀思黎，枪炮开火'

    def follow_up(self, now):
        """Return an action and explanation, or None to release the scheduler."""
        if now < self.recover_until:
            return 'idle', self.name+'，等待普攻衔接'
        reload_wait = 1.16 if self.reload_from and self.count in (2, 5) else .55
        if (self.reload_at is not None and now-self.reload_at < reload_wait
                and self.reload_from is not None
                and (self.stable.get('ammo') or 0) <= self.reload_from):
            return 'idle', '复核弹药和下一段技能'
        if self.rid == '1509' and self.fire_until:
            return self.cannon_follow(now)
        if self.remaining and now >= self.deadline:
            self.remaining = 0
        if self.remaining:
            if now < self.next_tap:
                return 'idle', self.name+'，等待普攻衔接'
            if (self.next_charge and self.next_charge[0] == 'shoot'
                    and now < self.next_charge[1] and not self.charge_attempted):
                return self.charge(now, HOLD_A, '投雷已确认，持续射击', .48)
            self.proposed = 'follow'
            return 'tap', self.name+'，衔接普攻'
        if self.next_charge and not self.charge_attempted:
            kind, until = self.next_charge
            if now < until:
                if kind == 'petals':
                    return self.charge(now, HOLD_A, '战技已确认，衔接深红烂漫', .56)
                if kind == 'rpm' and (self.stable.get('rpm') or 0) >= 34:
                    return self.charge(now, HOLD_A, '链锯转速足够，衔接切割', .55)
                if (kind == 'sugar' and self.job == 'gather' and 'sugar' not in self.stable
                        and until-now > .55):
                    return 'idle', self.name+'，复核糖分'
                if kind == 'sugar' and self.stable.get('sugar') == 100:
                    return self.charge(now, HOLD_A, '糖分已满，投糖果炸弹', .55)
            self.next_charge = None
        return None

    def full_dial(self, now):
        # The second highlighted jump can fill the bar near the end of
        # the ordinary sequence. Only a measured gain buys one final cue.
        if not self.cancelled and self.jump_end and self.count in (2, 3):
            self.jump_full = True
            self.dial_sample = None
            self.jump_until = self.jump_end = now+1.55

    def dial_pair(self, now, visible):
        return (visible and self.bars.get('dial') is not None
                and self.dial_sample is not None and 0 < now-self.dial_sample <= .25)

    def observe_dial(self, now, visible):
        """One follow-up per distinct jump. Never estimate a pointer from time."""
        self.jump_ready = False
        dial = self.bars.get('dial')
        if dial is None:
            self.dial_sample = None
            if self.dial_blank is not None and 0 < now-self.dial_blank <= .35:
                self.jump_latched = False
            self.dial_blank = now
            return
        self.dial_blank = None
        if self.count >= 3 and not self.jump_full:
            return
        if not self.jump_latched:
            self.jump_until = min(self.jump_end, max(self.jump_until, now+.50))
        # Confirm the dial and E twice. The pointer may cross the safe
        # arc in only one sampled frame. Latching prevents a duplicate.
        if (not self.jump_latched and dial is True and self.dial_pair(now, visible)
                and (not self.jump_full or self.stable.get('fluff') == 100)):
            self.jump_ready = True
        self.dial_sample = now if visible else None

    def observe_skill_icon(self, now, visible):
        if self.rid == '1505' and now < self.jump_end:
            self.observe_dial(now, visible)
            return
        # A refill from Rex's Q can reopen E. Once the old sequence has
        # ended, sustained dim E is evidence against waiting for all 2.4 s.
        # Unknown images and separated frames can't end the window early.
        if self.rid == '1503' and self.renew and not self.remaining:
            if visible is not False:
                self.chain_dark = None
            else:
                prev = self.chain_dark
                start = prev[0] if prev and 0 < now-prev[1] <= .35 else now
                self.chain_dark = start, now
                if now-start >= .58:
                    self.renew = False
            return
        # Guko has only a hold on this glyph. A new charge window requires
        # a real dim pair, then a sustained ready glyph. This is an icon
        # transition, not an estimated numerical reading of academic fervour.
        if self.rid != '1016':
            return
        if (visible is None or self.last_lit is None
                or not 0 < now-self.last_lit <= .35):
            self.dim_count = 0
            self.rising = None
        self.last_lit = now
        if visible is False:
            if self.rising is not None:
                self.dim_count = 0
            self.rising = None
            self.dim_count += 1
        elif visible and self.dim_count >= 2 and self.rising is None:
            self.rising = now

    def charged_skill(self, now):
        if self.charge_attempted:
            return None
        if self.rid == '1016' and self.rising is not None and now-self.rising >= .12:
            return self.charge(now, HOLD_E, '飞萤技能由暗转亮，蓄力释放', .58)
        if self.rid in DETECTIVES and self.stable.get('charge') == 100:
            return self.charge(now, HOLD_E, '势能已满，蓄力释放', .52)
        if self.rid == '1006' and self.stable.get('instinct') == 100:
            return self.charge(now, HOLD_E, '两点战斗本能，银拳重击', .55)
        return None

    def loading(self):
        # Ambush entry and a dedicated setup visit can build on a partial
        # magazine. Do not delay an already armed on-field E to top it off.
        entry = self.job in ('prime', 'load') or self.switched_in and not self.job
        return (self.rid == '1509' and not self.charge_attempted and not self.fire_started
                and self.stable.get('heavy') == 0
                and self.stable.get('lance') in ((0, 33, 67) if entry else (0,)))

    def start_loading(self):
        self.load_retry_until = 0.
        self.load_after_gap = False
        self.proposed = 'load'
        self.hold_span = 4.80
        return HOLD_A, '汀思黎，持续蓄力装填'

    def load_status(self, now, steel, heavy):
        """Read live rounds during a single uninterrupted down/up pair.

        The first valid increase buys time for another stage. Flicker, repeated
        or stale observations can never prolong the original hard deadline.
        """
        if self.load_edge is not None and now-self.load_edge >= .24:
            return '装填进度未变化'
        prev = self.load_sample
        self.load_sample = now, steel, heavy
        if prev and 0 < now-prev[0] <= .35:
            if heavy == prev[2] == 100:
                return '重弹已装填'
            if steel is not None and steel == prev[1]:
                self.load_seen = now
                if steel > self.loaded:
                    self.loaded = steel
                    self.load_progress = now
                    self.load_edge = None
                # The heavy tip may light a few frames after the third
                # round. Give it a separate settling window, once only.
                if steel == 100 and now-self.load_progress >= .80:
                    return '钢弹已满'
        if now-self.load_seen > .65:
            return '弹仓读数中断'
        timeout = 2.15 if self.load_progress == self.load_start else 1.75
        if now-self.load_progress >= timeout:
            # A round may light on the very frame that would time out.
            # Allow one short confirmation at this level, never credit a
            # flash as progress and never move the physical hold deadline.
            if self.load_edge is None and ((steel is not None and steel > self.loaded) or heavy == 100):
                self.load_edge = now
            if self.load_edge is not None:
                return None
            return '装填进度未变化'
        return None

    def pending_hold(self, now):
        """Wait for the result of a charge without ever replaying that edge."""
        if now < self.release_until:
            if self.rid == '1013':
                return '梭闪，复核强化重击'
            elif self.stable.get('charge') != 0:
                return self.name+'，复核势能消耗'
            else:
                self.gravity_spent = True
        self.release_until = 0.
        return None

    def build(self, now, age):
        """Spend a short empty visit building *this* actor's own resource."""
        if self.loading() and age < 1.80:
            return self.start_loading()
        if (self.rid == '1509' and not self.charge_attempted and age < .25
                and self.bars.get('lance') == self.bars.get('heavy') == 0):
            return 'idle', '汀思黎，复核弹仓'
        if self.taps < self.rule.build and age < self.rule.build*.34+.18:
            if now < self.next_tap:
                return 'idle', self.name+'，等待下一段普攻'
            self.proposed = 'build'
            return 'tap', self.name+'，普攻积累资源'
        return None
