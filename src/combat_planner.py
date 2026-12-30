"""Local HUD measurements and optional free-order combat policy."""
from functools import lru_cache

import numpy as np

from combat_resources import DETECTIVES, FIRE_MIN_PERCENT
from character_rotation import HOLD_A, HOLD_E, HOLDS, RoleCycle
from project_paths import ASSETS
from gravity_route import entry_age, gravity_route
from rotation_trial import CINDERELLA, ObservedRotation, burst_taps
from team_tactics import Action, Burst, ENTRY_BENEFIT, HOLD_ONLY, SUPPORT_Q, TeamTactics


@lru_cache(maxsize=1)
def _digits():
    with np.load(ASSETS / 'skill_cd.npz', allow_pickle=False) as bank:
        return bank['digits'], bank['features']


def _read_number(mask, starts, *, precise=False):
    labels, bank = _digits()
    total = 0
    for x in starts:
        v = mask[3:14, x:x+8].flatten()
        if v.max() < 175 or np.ptp(v) < 70:
            return None
        v -= v.mean()
        scores = bank @ v / np.linalg.norm(v)
        best = scores.argmax()
        digit = int(labels[best])
        if (scores[best] < (.83 if precise else .76)
                or scores[best] - scores[labels != digit].max() < (.12 if precise else .04)):
            return None
        total = total * 10 + digit
    if 0 < total <= 600 and (len(starts) == 2 or total >= 100):
        return total / 10


def read_seconds(patch):
    """Read the complete HUD countdown, retaining the leading digit."""
    if patch.shape != (18, 36, 3):
        return None
    mask = patch.min(axis=2).astype(np.float32)
    # During the ultimate animation the three digits shift 3 px left.
    # Try the full label first: its last two digits alone also match 8.0.
    for dot, starts in ((21, (5, 12, 24)), (18, (2, 9, 21)), (17, (9, 20))):
        peak = mask[11:14, dot:dot+2].max()
        if peak < 160:
            continue
        contrast = mask[12, dot:dot+2].mean() - mask[5:10, dot:dot+2].mean()
        if contrast >= 55:
            amount = _read_number(mask, starts)
            if amount is not None:
                return amount
        # A returning Q can draw its tenths one pixel to the right and
        # compress the dot against a bright background. Accept that variant
        # only with a brilliant dot and unusually distinct *three* digits.
        if len(starts) == 3 and peak >= 220 and contrast >= 35:
            amounts = {_read_number(mask, (*starts[:2], x), precise=True)
                       for x in (starts[2], starts[2]+1)}
            amounts.discard(None)
            if len(amounts) == 1:
                return amounts.pop()
    return None


class SkillState:
    """Keep observed cooldowns separate from estimated Q buff windows."""
    def __init__(self, roster, buffs):
        self.reconfigure(roster, buffs)

    def reconfigure(self, roster, buffs):
        """Cooldowns and buffs belong to a particular roster and run."""
        self.roster = tuple(roster)
        self.duration = {i: buffs.get(rid, 0) for i, rid in enumerate(self.roster, 1)}
        self.pending = {}
        self.ends = {}
        self.buffs = {}
        self.icons = {}
        self.uncertain = set()

    def record_icons(self, slot, now, e, q):
        for key, lit in (('E', e), ('Q', q)):
            pair = slot, key
            if lit is not None:
                self.icons[pair] = now, bool(lit)
            elif self.icons.get(pair, (-1., None))[0] < self.ends.get(pair, -1.) <= now:
                # A forecast buys one inspection. Otherwise an unreadable
                # frame neither erases nor renews the last observed glyph.
                self.icons[pair] = now, None

    def icon(self, slot, key, now):
        when, lit = self.icons.get((slot, key), (-10., None))
        return lit if 0 <= now - when <= 4. else None

    def observe(self, img, slot, now, *, bright=()):
        """Return only countdowns corroborated on this frame and this actor."""
        confirmed = set()
        if img is None:
            self.pending.clear()
            return confirmed
        for pair in list(self.pending):
            if pair[0] != slot:
                del self.pending[pair]
        for key, x, y in (('E', 1202, 589), ('Q', 1130, 651)):
            sec = read_seconds(img[y-9:y+9, x-18:x+18])
            pair = slot, key
            last = self.pending.pop(pair, None)
            # A positively recognized lit glyph contradicts a numeric mask.
            # Neither reading can be part of a corroborated countdown pair.
            if sec is None or key in bright:
                continue
            if last and 0 < now-last[0] <= .35 and abs(last[1] - now - sec) <= .25:
                self.ends[pair] = now + sec
                confirmed.add(key)
            self.pending[pair] = now, now + sec
        return confirmed

    def confirm_q(self, slot, stamp):
        if self.duration.get(slot):
            self.buffs[slot] = stamp + self.duration[slot]

    def ready(self, slot, key, now):
        pair = slot, key
        end = self.ends.get(pair, 0)
        if end > now:
            return False
        # Off-field unknowns can be inspected, never cast without a live icon.
        when, lit = self.icons.get(pair, (-10., None))
        return (end > 0 and when < end) or self.icon(slot, key, now) is not False

    def summary(self, slot, now):
        def remaining(key):
            end = self.ends.get((slot, key), 0)
            return round(end-now, 1) if end > now else None
        return dict(cd_e=remaining('E'), cd_q=remaining('Q'),
                    buff={i: round(t-now, 1) for i,t in self.buffs.items() if t > now})


class AdaptiveRotation(ObservedRotation):
    """Rank each role by its best action. Always confirm the active skill again."""
    def __init__(self, state, *, automatic=False):
        self.automatic = automatic
        self.state = state
        self.roster = None
        self._reset_run()

    def _reset_run(self):
        super().__init__()
        self.resource_slot = None
        self.resource_bars = None
        self.resource_at = self.incoming_refill = None
        self.step = self.rounds = 0
        self.visited = set()
        self.exhausted = set()
        self.missed_switches = set()
        self.missed_from = None
        self.free_team = False
        self.cycle = self.gravity = None
        self.gravity_repeat = False
        self.field_link_until = 0.
        self.opening_input = False
        self.execution_order = self.prompt_start = self.execution_target = None
        self.redirect_after = self.execution_arrival_until = self.execution_again = 0.
        self.recheck_skills = False
        self.entry_resume = 0.
        self.after_movie = self.movie_return = 0.
        self.tactics = self.last_sample = self.named_target = None
        self.failed_skills = {}
        self.delivered_at = {}
        self.assisting = False
        self.empty_at = {}
        self.last_empty = None
        self.dispatched = None
        self.dark_window = None
        self.quiet_visits = {}
        self.inspect_after = {}
        self.probe_after = 0.
        self.confirmed = set()
        self.gravity_resume = False
        self.next_cast = 0.
        self.carry = None
        self.support = {}
        self.knight = None
        self.burst_start = self.blackout = self.cast_at = None
        self.taps = 0
        self.next_tap = 0.
        self.last_switch = -10.
        self.last_visit = {}
        self.probes = 0
        self.dark_slot = None
        self.dark_taps = 0
        self.opening_setup = False

    def configure(self, roster, plan):
        roster = tuple(roster)
        if self.roster is not None or self.state.roster != roster:
            self.state.reconfigure(roster, plan.get('buffs', {}))
            self._reset_run()
        self.roster = roster
        self.free_team = plan.get('team') == 'free'
        if self.automatic:
            self.cycle = RoleCycle(roster)
            self.gravity = gravity_route(roster)
            self.retry_delay = .66
        if self.free_team or self.automatic:
            self.tactics = TeamTactics(roster, sequences=self.automatic)
        if sorted(roster) == sorted(CINDERELLA):
            self.carry = roster.index(CINDERELLA[0]) + 1
            self.knight = roster.index(CINDERELLA[3]) + 1
            self.support = {i: int(rid != CINDERELLA[0])
                            for i, rid in enumerate(roster, 1)}
        else:
            self.carry = None
            self.support = {i: 0 for i in range(1, len(roster) + 1)}
        return super().configure(roster, plan)

    def hud_lost(self, now):
        if (self.cast_at is not None and self.blackout is None
                and 0 <= now-self.cast_at <= 1.2):
            self.blackout = now

    def hud_returned(self, now):
        if self.blackout is not None:
            self.burst_start += min(4., max(0., now-max(self.blackout, self.burst_start+.4)))
            self.blackout = self.cast_at = None

    def defend(self, now):
        if not self.automatic:
            return super().defend(now)
        c = self.cycle
        if (c and self.slot and not self.target and not self.tried and not c.cancelled
                and not c.taps and not c.charge_attempted and not c.letter_attempted
                and not c.fire_started and now-self.entered < .74):
            self.entry_resume = None
        self.defended_at = now
        self.interrupt(now, recovery=.12)

    def interrupt(self, now, *, movie=False, recovery=None, brief_hud=False):
        prior = self.resume
        self.execution_order = self.prompt_start = None
        self.execution_arrival_until = self.field_link_until = 0.
        super().interrupt(now)
        # Require two new actor samples and discard any armed skill.
        # A HUD blink cannot downgrade the original manual/focus deadline.
        self.recheck_skills = self.automatic and recovery is not None and not movie
        if self.automatic and recovery is not None:
            self.resume = max(prior, now+recovery)
        self.dark_window = self.last_empty = None
        if self.cycle:
            c = self.cycle
            same_visit = (recovery is not None and self.automatic and not movie
                          and c.actor == self.slot and self.slot and not self.target
                          and not c.cancelled and not c.held and not c.job)
            q_sent = self.delivered_at.get('Q')
            # Only a confirmed Q can carry its unattempted follow-up across defense.
            keep_charge = bool(same_visit and not brief_hud and c.rid in ('1011', '1505')
                               and 'Q' in self.delivered_at and 'E' not in self.delivered_at
                               and not c.charge_attempted and c.next_charge
                               and self.resume < c.next_charge[1])
            pending_q = (q_sent if (same_visit and not brief_hud and not keep_charge
                                    and c.rid in ('1011', '1505') and q_sent is not None
                                    and 'Q' not in self.confirmed and 'E' not in self.delivered_at
                                    and self.dispatched == (self.slot, 'Q', q_sent)
                                    and not c.charge_attempted and not c.remaining
                                    and not c.next_charge and not c.pending_q)
                         else None)
            keep_e_taps = (same_visit and c.remaining and c.rule and c.rule.after_e
                           and 'E' in self.delivered_at and 'Q' not in self.delivered_at
                           and not c.charge_attempted and not c.next_charge
                           and self.resume < c.deadline)
            keep_q_taps = (keep_charge and c.remaining and c.rule and c.rule.after_q
                           and self.resume < c.deadline)
            keep = bool(keep_e_taps or keep_q_taps)
            # Defense never replays a mouse press. Only the original visit
            # can re-acquire the scope with two live samples after the guard.
            if c.rid == '1509' and c.fire_started:
                keep = (recovery is not None and self.automatic and not movie
                        and c.actor == self.slot and not self.target
                        and c.remaining and self.resume < c.fire_until)
            # A battle HUD blink between jumps can keep the old deadline
            # and latch. Never retain the needle, E or portrait samples.
            jump = (brief_hud and not movie and c.rid == '1505' and c.actor == self.slot
                    and not self.target and not c.cancelled and now < c.jump_end)
            c.interrupt(movie=movie, keep_taps=bool(keep), keep_jump=jump,
                        keep_charge=keep_charge, pending_q=pending_q)
        # A resource bar shown for one character must be read again after a
        # defense or focus interruption. Never reuse the pre-interrupt sample.
        self.observe_resource(now, None, None)

    def observe_resource(self, now, slot, bars, *, reactor=None):
        """Keep only the live resource bars of the character on field.

        ``bars`` keeps every calibrated name, including ``None`` for a bar that
        could not be read. A missing reading therefore blocks a skill that
        needs it instead of looking like a full or empty bar.
        """
        if self.cycle:
            # A refill can finish between the two portraits that establish
            # the handoff. This evidence can delay an opener, never arm it.
            if (self.slot and slot in self.skills and slot != self.slot and self.resource_slot == slot
                    and self.resource_at is not None and 0 < now-self.resource_at <= .35
                    and self.roster[slot-1] in DETECTIVES and bars and self.resource_bars
                    and self.resource_bars.get('ammo') is not None and bars.get('ammo') is not None):
                if bars['ammo'] > self.resource_bars['ammo']:
                    self.incoming_refill = now
            else:
                self.incoming_refill = None
            self.cycle.sample(now, slot, bars, reactor)
        self.resource_at = now
        self.resource_slot = slot if bars is not None else None
        self.resource_bars = dict(bars) if slot and bars is not None else None
        if not self.tactics or not self.resource_slot:
            self.last_empty = None
            return
        # A recent observed shortage can lower the incentive to switch in.
        # It never grants an off-field cast or substitutes for a fresh meter.
        if self._resource_ok(slot, 'E', now):
            self.empty_at.pop(slot, None)
            self.last_empty = None
        elif all(bars.get(k) is not None for k in self.tactics.cost_fields(slot)):
            if self.last_empty and self.last_empty[0] == slot and 0 < now-self.last_empty[1] <= .35:
                self.empty_at[slot] = now
            self.last_empty = slot, now
        else:
            self.last_empty = None

    def primary_slot(self, now):
        """Keep an active damage dealer. Otherwise prefer the team's damage role."""
        damage = [i for i in self.skills if self.tactics.damage_rank(i, '') == 2]
        if not damage or self.slot in damage:
            return self.slot
        return next((i for i in damage if i not in self.exhausted and i not in self.missed_switches
                     and self.tactics.reserve_until.get(i, 0.) <= now), None)

    def offer_execution(self, now, slot, *, ready, checking):
        """One frame only. Never carry permission to press F through a switch."""
        self.execution_order = None
        # observe() has not yet counted the current portrait. The first
        # proposal after a gap cannot start the two-frame prompt deadline.
        if (self.slot != slot or self.candidate != slot or not self.count
                or self.target or self.fallback or now < self.resume):
            self.prompt_start = None
            return
        if ready:
            self.execution_arrival_until = 0.
        elif now < self.execution_arrival_until:
            # On a targeted return only, let a one-frame camera cut pass.
            # This reserves time, never permission to press F.
            self.execution_order = now, 'idle'
            return
        if not (ready or checking):
            self.prompt_start = None
            return
        if self.prompt_start is None:
            self.prompt_start = now
        if not ready:
            # Reserve a second frame before starting a new action. A moving
            # or unconfirmed prompt must not idle the whole rotation.
            if now-self.prompt_start < .14:
                self.execution_order = now, 'idle'
            return
        target = self.primary_slot(now)
        if not target:
            return
        if target == slot:
            # A second verified prompt can reserve the next action, but the
            # first execution's animation still owns the field. Re-evaluate
            # each frame so a vanished prompt is never queued for playback.
            self.execution_order = now, ('execute' if now >= self.execution_again else 'idle')
        elif now >= self.redirect_after:
            self.execution_order = now, ('idle' if now-self.last_switch < .55 else str(target))

    def in_burst(self, slot, now):
        if self.tactics:
            b = self.tactics.burst
            return bool(b and b.kind == 'stance' and b.slot == slot and now < b.until)
        return (self.burst_start is not None and slot == self.carry
                and 0 <= now - self.burst_start < 12.5)

    def _resource_ok(self, slot, key, now):
        # Only the active character has a fresh reading; off-field candidates
        # keep their existing cooldown/icon check and are verified on arrival.
        if (key != 'E' or not self.roster or self.resource_at is None
                or slot not in (self.resource_slot, self.slot)
                or not 0 < slot <= len(self.roster)):
            return True
        rid = self.roster[slot - 1]
        # The driver samples once, with the same timestamp as decide().
        # Do not authorize an on-field cast using the previous frame.
        bars = self.resource_bars if self.resource_slot == slot and self.resource_at == now else {}
        if self.cycle and rid == '1502':
            return (bars.get('gauge') or 0) > 0
        if self.tactics and rid == '1006':
            return bars.get('experience') == 100
        if rid in DETECTIVES:
            return (bars.get('ammo') or 0) > 0
        if rid == '1509':
            return (bars.get('lance') or 0) > 0 or bars.get('heavy') == 100
        if rid == '1501':
            if self.in_burst(slot, now):
                return True
            fire = bars.get('gauge')
            return fire is not None and fire >= FIRE_MIN_PERCENT
        return True

    def score(self, slot, key, now):
        if key not in self.skills[slot] or not self.state.ready(slot, key, now):
            return 0
        if not self._resource_ok(slot, key, now):
            return 0
        if self.tactics:
            if (slot, key) in self.state.uncertain:
                return 0
            if slot != self.slot and self.tactics.reserve_until.get(slot, -1.) > now:
                return 0
            if key == 'E':
                # Stance prevents a second E, but it is not an ammo shortage.
                if (self.cycle and self.cycle.rid == '1509' and slot == self.cycle.actor
                        and (self.cycle.fire_started or self.cycle.bars.get('sight') == 100)):
                    return 0
                # Only issue short presses here, never guess a charge duration.
                if self.roster[slot-1] in HOLD_ONLY:
                    return 0
                if slot != self.slot and now-self.empty_at.get(slot, -10.) < 5.:
                    return 0
            if key == 'Q' and self.in_burst(slot, now):
                return 0
        if key == 'Q':
            if (slot, key) in self.spent:
                end = self.state.ends.get((slot, key))
                if not (end and now >= end):
                    return 0
            if self.state.buffs.get(slot, 0) > now + .5:
                return 0
            return 4 if self.state.duration[slot] else 3
        return 2

    def _sample_ready(self, now, slot, e_visible, q_visible):
        # Cache observations, never a command. decide() still chooses the
        # action from scratch and checks the second sample on this actor.
        self.lit = frozenset(
            (slot, k) for k, bright in (('E', e_visible), ('Q', q_visible))
            if bright and k in self.skills[slot] and (slot, k) not in self.state.uncertain
            and self.state.ready(slot, k, now) and self._resource_ok(slot, k, now)
            and not (k == 'E' and self.cycle.bars.get('delivery')))

    def _take_over_scope(self, now, slot):
        """An active sight can outlive the E event when control starts mid-fight."""
        c = self.cycle
        if (not c or c.rid != '1509' or c.cancelled or c.fire_started or c.held
                or self.fallback or now < max(self.resume, self.next_cast)
                or not slot or slot != self.slot or slot != self.candidate or slot != c.actor
                or self.resource_at != now or c.bars.get('sight') != 100
                or 'E' not in self.skills[slot] or 'E' in self.tried):
            return False
        # One sight frame can be glare. Give two fresh observations a short
        # chance to agree before any opener, E or stale switch retry.
        if c.scope_check is None:
            c.scope_check = now
        if (c.stable.get('sight') != 100 or c.stable.get('lance') not in (0, 33, 67, 100)
                or c.stable.get('heavy') not in (0, 100) or not c.shots_left()):
            return now-c.scope_check < .40
        # A request to swap never proves that a new holder arrived. Retire
        # that request and the old opener, without inventing any E receipt.
        if self.target:
            self.cancel_request()
        self.stop_route()
        self.lit = self.execution_order = None
        c.begin_cannon(now)
        return True

    def observe(self, now, slot, e_visible, q_visible):
        if self.tactics:
            if self.last_sample is not None and not 0 < now-self.last_sample <= .35:
                # Two frames across a pause are not a consecutive observation.
                self.lit = self.dark_window = None
                self.dim.clear()
                if self.candidate != self.slot or self.cycle and (self.target or self.count < 2):
                    self.candidate = None
                    self.count = 0
                if now <= self.last_sample:
                    return 'idle'
            self.last_sample = now
            self.expire_request(now)
            if self._take_over_scope(now, slot):
                self.reason = '汀思黎，复核弹仓'
                self.lit = None
                return 'idle'
            if self.execution_target and self.target != self.execution_target:
                self.execution_target = None
            if self.execution_target and now >= self.retry_at and slot == self.slot:
                # Never post a second switch for a disappearing F prompt.
                self.execution_target = self.target = self.lit = None
            if self.cycle and slot == self.slot and not self.target:
                self.cycle.observe_skill_icon(now, e_visible)
        previous, requested, unused = self.slot, self.target, not self.tried
        key = super().observe(now, slot, e_visible, q_visible)
        if self.recheck_skills and self.cycle:
            # Reconfirm the holder and the icons in parallel after a flash.
            # Before the deadline or on the first portrait this frame cannot
            # send input. Never keep samples from a movie or a manual pause.
            if self.count >= 2 and now >= self.resume:
                self.recheck_skills = False
            elif (slot and slot == self.slot == self.candidate and not self.target
                  # Fixed entry jobs need their own resource / stance pair
                  # after the new holder is confirmed (e.g. a paid volley).
                  and not self.cycle.job and not self.fallback
                  and self.resource_slot == slot and self.resource_at == now
                  and now >= self.next_cast and not self.cycle.held):
                self._sample_ready(now, slot, e_visible, q_visible)
        if self.cycle and key in HOLDS and now-self.defended_at < .35:
            # A long press commits the character. Short skills can resume
            # earlier but never use the same fast path to restart a charge.
            self.lit = None
            self.cycle.proposed = ''
            self.reason = '中断后复核主控'
            return 'idle'
        if not self.tactics:
            return key
        # Count only a confirmed departure from a slot with sustained dark
        # icons. A missing portrait or repeated switch request isn't a visit.
        if self.slot != previous:
            # Only acknowledge an actual handoff. Proposing a switch cannot
            # advance a round, consume a probe or count as a successful entry.
            expected = self.slot == requested
            if previous:
                # Moge can vanish before any Q icon is visible again. A
                # confirmed handoff is reason to avoid a premature return,
                # never a skill receipt, damage credit or a successful retry.
                if (self.cycle and self.roster[previous-1] == '1507'
                        and not requested and 'Q' in self.delivered_at
                        and 0 < now-self.delivered_at['Q'] <= 5.):
                    self.tactics.reserve_until[previous] = self.delivered_at['Q']+15.
                if self.cycle:
                    if (expected and self.slot in self.tactics.seen
                            and not self.named_target and self.slot != self.primary_slot(now)):
                        self.probe_after = now + 8.
                    # Only a confirmed handoff closes a visit. An unreadable Q
                    # is not a reason to do the same round trip a second later.
                    self.inspect_after[previous] = now + (8. if not unused else 14.)
                self._leave(now, previous)
                self.probes = self.probes+1 if expected else 0
                self.last_switch = now
            self.tactics.arrive(now, self.slot, expected)
            if self.cycle:
                self.execution_arrival_until = 0.
                if self.execution_target:
                    if expected and self.slot == self.execution_target:
                        self.execution_arrival_until = now + .28
                        # This detour consumed the old handoff. Only a fresh
                        # support receipt may set up a subsequent rotation.
                        if self.gravity:
                            self.stop_route()
                            self.gravity_resume = True
                        self.tactics.relay = None
                    self.execution_target = None
                elif self.gravity and previous:
                    if not self.gravity.arrive(self.slot, expected):
                        self.gravity = None
                self.cycle.reset_visit(self.slot)
                self.entry_resume = 0.
                self.cycle.switched_in = bool(previous and (expected or self.cycle.rid in DETECTIVES))
                if not (previous and expected and self.roster[previous-1] == '1013'
                        and self.cycle.rid in DETECTIVES):
                    self.field_link_until = 0.
                if (previous and self.cycle.rid in DETECTIVES and self.resource_slot == slot
                        and self.incoming_refill is not None and 0 <= now-self.incoming_refill <= .35):
                    self.cycle.arrival_reload = self.incoming_refill+1.30
                self.incoming_refill = None
                if self.gravity:
                    self.cycle.job = self.gravity.job
                # The frame confirming the new actor can be the FIRST
                # bright sample. No command is sent until the next match.
                if expected and self.resource_slot == slot and self.resource_at == now:
                    self.cycle.sample(now, slot, self.resource_bars, None)
                    if not self.execution_arrival_until:
                        self._sample_ready(now, slot, e_visible, q_visible)
                self.after_movie = self.movie_return = 0.
                self.next_cast = 0.
            self.named_target = self.dispatched = None
            self.failed_skills.clear()
            self.delivered_at.clear()
            self.confirmed.clear()
            self.assisting = False
            if unused and previous and self.dark_window:
                start, last = self.dark_window
                if last-start >= .40 and 0 <= now-last <= 1.:
                    n = min(3, self.quiet_visits.get(previous, (0, 0))[0]+1)
                    self.quiet_visits[previous] = n, now
            self.dark_window = None
        # Include the decision frame, never later frames waiting for a swap.
        if self.slot and slot == self.slot and (not self.target or not requested) and now >= self.resume:
            if self.cycle and e_visible and not q_visible:
                if self.cycle.rid in HOLD_ONLY and self.cycle.rising is None:
                    e_visible = False
                elif not self._resource_ok(slot, 'E', now):
                    e_visible = False if self._confirmed_shortage(slot, now) else None
            if e_visible or q_visible or self.tried:
                self.quiet_visits.pop(slot, None)
                self.dark_window = None
            elif e_visible is None or q_visible is None:
                self.dark_window = None
            else:
                start, last = self.dark_window or (now, now)
                self.dark_window = (start if 0 <= now-last <= .35 else now, now)
        return key

    def _quiet_until(self, slot, now):
        if self.tactics and slot != self.slot and slot in self.quiet_visits:
            visits, left = self.quiet_visits[slot]
            # A fresh positive reading or the end of a known cooldown beats
            # the temporary backoff after an empty visit.
            until = left + (8., 16., 20.)[visits-1]
            if until > now and not any(
                    self.state.icon(slot, k, now) and self.score(slot, k, now)
                    or left < self.state.ends.get((slot,k),0) <= now
                    for k in self.skills.get(slot, '')):
                return until
        return 0.

    def best_action(self, slot, now):
        if self._quiet_until(slot, now):
            return 0
        return max((self.score(slot, k, now)
                    for k in self.skills.get(slot, '')), default=0)

    def _best_offer(self, options):
        # Entry priority is independent of the actor's own E/Q order.
        return max(options, key=lambda a: (a.evidence, a.score, a.key)
                   if self.cycle else (a.score, a.evidence, a.key), default=None)

    def _entry_offer(self, slot, now):
        if self._quiet_until(slot, now):
            return None
        return self._best_offer(self._action(slot, key, now, score)
                                for key in self.skills[slot]
                                if (score := self.score(slot, key, now)))

    def _entry_choices(self, others, now):
        """Only compare actors with a job. Exploration has its own budget."""
        offers = {i: a for i in others if (a := self._entry_offer(i, now))}
        ready = {i for i, a in offers.items() if a.evidence}
        if ready:
            return ready, 'ready'
        probes = {i for i in offers if now >= self.inspect_after.get(i, 0.)}
        first = probes - self.tactics.seen
        if first:
            return first, 'inspect'
        primary = self.primary_slot(now)
        if (primary in others and set(self.skills) - self.exhausted <= self.tactics.seen
                and not self.dispatched and now-self.last_switch >= .9):
            # Finish an empty sweep on a damage dealer. This requests field
            # time only. No off-field guess may authorize a skill.
            return {primary}, 'return'
        if now < self.probe_after or self.probes >= 2 and now-self.last_switch < 3.5:
            return set(), 'wait'
        return probes, 'inspect'

    def _standby(self, slot, now):
        """Explain the same constraints used to rank the bench, without side effects."""
        t = self.tactics
        if slot in self.exhausted:
            return '已力竭'
        if slot in self.missed_switches:
            return '切人未响应，换人后重看'
        until = t.reserve_until.get(slot, 0.)
        if until > now:
            return f'巨花留场，{until-now:.1f} 秒后重看'
        quiet = self._quiet_until(slot, now)
        if quiet:
            return f'上次技能全暗，{quiet-now:.1f} 秒后重看'
        options, waits = [], []
        for k in self.skills[slot]:
            weight = self.score(slot, k, now)
            if weight:
                options.append(self._action(slot, k, now, weight))
                continue
            cd = self.state.ends.get((slot,k), 0.)
            if cd > now:
                why = f'冷却 {cd-now:.1f} 秒'
            elif (slot,k) in self.state.uncertain or (slot,k) in self.spent:
                why = '等待复核'
            elif k == 'E' and self.roster[slot-1] in HOLD_ONLY:
                why = '需长按'
            elif k == 'E' and now-self.empty_at.get(slot, -10.) < 5.:
                why = f'资源不足，{5.+self.empty_at[slot]-now:.1f} 秒后重看'
            else:
                why = '暂不可用'
            waits.append(k+' '+why)
        if not options:
            return '、'.join(waits)
        best = self._best_offer(options)
        if self.cycle and not best.evidence and now < self.inspect_after.get(slot, 0.):
            return '暂不重复试探'
        evidence = ('切入后核对', '冷却预计结束', '近期亮起')[best.evidence]
        if t.relay and t.relay.setup == slot:
            return '组合技辅助，核对 Q'
        weight = self.priority(slot, now, self.slot)[0]
        return f'{best.key} {evidence}，评分 {weight}'

    def bench(self, now):
        if not self.tactics or not self.slot:
            return []
        return [f'{i}号{self.tactics.name(i)} · {self._standby(i, now)}'
                for i in self.skills if i != self.slot]

    def priority(self, slot, now, origin):
        # A fresh lit action is stronger evidence than an unobserved icon.
        def value(key):
            score = self.score(slot, key, now)
            if not score:
                return 0
            if self.tactics:
                return self._action(slot, key, now, score).score
            return score + int(bool(self.state.icon(slot, key, now)))
        offer = self._entry_offer(slot, now) if self.cycle else None
        weight = (offer.score if offer else 0) if self.cycle else max(map(value, self.skills[slot]), default=0)
        if not weight:
            return 0, 0, 0, 0
        available = set(self.skills) - self.exhausted
        if self.carry in available:
            last_carry = self.last_visit.get(self.carry, -1.)
            setup = {i for i in available if self.last_visit.get(i, -1.) > last_carry}
            if slot == self.carry:
                # Bring the carry back after setup, not between two unvisited supports.
                remaining = available - setup - {self.carry}
                ready_support = any(self.best_action(i, now) for i in remaining)
                weight += -2 if ready_support else 3
            elif slot == self.knight and origin == self.carry and self.opening_setup:
                weight += 2
        if slot in self.visited:
            weight -= 2
        # Never let an entry bonus outweigh a recently lit skill. Applying
        # the tie-break to the actor also works when Q outranks their E.
        entry = bool(self.cycle and self.cycle.full_reactor and slot != origin
                     and self.roster[slot-1] in ENTRY_BENEFIT)
        if offer:
            # Evidence tiers are disjoint even after a visit penalty or
            # support bonus. A bright E always beats an unseen ultimate.
            weight = offer.evidence*10 + min(9, max(1, weight))
        return max(1, weight), -self.last_visit.get(slot, -1.), int(entry), -((slot-origin) % 4)

    def sent(self, now, key, *, uncertain=False):
        self.opening_input = True
        if key == 'Q' or self.tactics and key in ('E', HOLD_E):
            # Even an uncertain down edge invalidates pre-press evidence.
            pair = self.slot, 'E' if key == HOLD_E else key
            self.state.pending.pop(pair, None)
            self.state.ends.pop(pair, None)
            self.state.icons.pop(pair, None)
        if self.execution_target and key == str(self.execution_target):
            self.retry_at = now+1.10
            self.redirect_after = now+2.60
        if self.cycle:
            self.cycle.sent(now, key, uncertain)
            if key in HOLDS:
                self.lit = None
                self.next_cast = max(now+.26, self.cycle.held_until+.10)
                if key == HOLD_E:
                    self.tried.add('E')
                    self.dispatched = None
                    self.probes = 0
                    self.tactics.follow_until = 0.
                return
        if key == 'tap':
            self.taps += 1
            self.next_tap = now + .28
            if (self.cycle and not uncertain and self.cycle.reload_at == now
                    and self.cycle.count in (2, 5)
                    and self.tactics and self.tactics.follow_until > now):
                self.tactics.follow_until = max(self.tactics.follow_until, now + 1.85)
        if key in ('E', 'Q'):
            if self.tactics:
                self.delivered_at.pop(key, None)
                self.assisting = False
                if uncertain:
                    self.dispatched = None
                    if key == 'E' and self.roster[self.slot-1] in DETECTIVES:
                        self.tactics.follow_until = 0.
                    if key == 'Q':
                        self.tactics.skip(self.slot)
                else:
                    self.dispatched = self.slot, key, now
                    self.delivered_at[key] = now
                    if self.cycle:
                        # An early dim icon may mean the animation just began.
                        # Do not penalise a valid next skill or a defense.
                        self.cycle.swap_after = max(self.cycle.swap_after, now+(
                            .72 if key == 'Q' else max(.62, self.cycle.rule.recovery)))
                    self.failed_skills.pop(key, None)
                    route = self.tactics.relay
                    self.assisting = bool(route and route.setup == self.slot and key == 'Q')
                    self.tactics.sent(now, self.slot, key)
            self.probes = 0
            self.dark_slot = None
            self.dark_taps = 0
            if key == 'Q':
                # Only a countdown observed after this Q can rearm it.
                self.spent.add((self.slot, key))
                if self.slot == self.carry and not self.cycle:
                    self.burst_start = self.cast_at = now
                    self.blackout = None
                    self.taps = 0
                    self.next_tap = now
            self.tried.add(key)
            # A receipt can shorten this interval. An armed skill which
            # requires A must be allowed to fire before it can be confirmed.
            self.next_cast = now + .85
            if self.cycle and key == 'E':
                self.next_cast = now+max(.85, self.cycle.rule.recovery)
                if self.cycle.jump_until or self.cycle.job in ('letter', 'delivery'):
                    self.next_cast = now+max(.40, self.cycle.rule.recovery)
            if self.cycle and not uncertain and key == 'E' and self.cycle.remaining:
                self.next_cast = self.cycle.next_tap
            self.lit = None

    def skip_exhausted(self, now):
        if not self.target:
            return
        self.stop_route()
        self.exhausted.add(self.target)
        if self.tactics:
            self.tactics.skip(self.target)
            self.named_target = None
        else:
            self.step += 1
        self.target = None
        self.reason = '跳过力竭角色'
        self.interrupt(now)

    def defer_switch(self, now):
        """Try the other teammates once before waiting for a real handoff."""
        self.stop_route()
        self.missed_from = self.slot
        self.missed_switches.add(self.target)
        if self.tactics:
            self.tactics.skip(self.target)
            self.named_target = None
        self.target = None
        self.fallback = False
        self.probes = 0
        self.interrupt(now)

    def _action(self, slot, key, now, score):
        when, _ = self.state.icons.get((slot, key), (-10., None))
        end = self.state.ends.get((slot, key), -10.)
        if when >= end and self.state.icon(slot, key, now) and (slot, key) not in self.spent:
            evidence = 2
        elif when < end <= now:
            evidence = 1
        else:
            evidence = 0
        # Don't make an unseen support displace the ordinary first sweep.
        if evidence:
            score += evidence + self.tactics.bonus(now, slot, key)
        return Action(slot, key, score, evidence)

    def _offers(self, now):
        for slot in self.skills:
            if (slot == self.slot or slot in self.exhausted or slot in self.missed_switches
                    or not self.best_action(slot, now)):
                continue
            for key in self.skills[slot]:
                score = self.score(slot, key, now)
                if score:
                    yield self._action(slot, key, now, score)

    def confirm(self, now, owner, key, start, *, resource=False):
        if (not self.tactics or self.dispatched != (owner, key, start)
                or owner != self.slot or now <= start):
            return
        self.dispatched = None
        self.tactics.expire(now)
        window_start = start
        had_movie = bool(self.after_movie)
        movie_return = self.movie_return
        self.after_movie = self.movie_return = 0.
        if self.target:
            self.assisting = False
            if self.cycle:
                self.confirmed.add(key)
                if self.gravity:
                    self.gravity.acknowledged.add((owner, key))
                if key == 'Q' and self.cycle.rid == '1501':
                    self.burst_start = start
                    self.taps = 0
                    self.next_tap = now
                    if start + 12. > now:
                        self.tactics.burst = Burst('淬火', owner, start + 12., 'stance', personal=True)
                if key == 'Q' and self.cycle.rid == '1507':
                    self.tactics.reserve_until[owner] = start + 15.
                if key == 'Q' and self.cycle.rid == '1013':
                    self.field_link_until = now+3.60
                if key == 'Q' and self.cycle.rid in SUPPORT_Q:
                    effect = SUPPORT_Q[self.cycle.rid]
                    self.tactics.effects[owner] = effect, start + effect.seconds
            return
        if self.assisting:
            # A late receipt can never turn an expired assist into a new opener.
            self.assisting = False
            if not self.tactics.relay or self.tactics.relay.setup != owner:
                return
        if self.cycle:
            self.confirmed.add(key)
            if self.gravity:
                self.gravity.acknowledged.add((owner, key))
            if key == 'Q' and self.cycle.rid == '1501':
                # Any position, even outside the fixed Cinderella party.
                self.burst_start = start
                self.taps = 0
                self.next_tap = now
            self.cycle.receipt(now, key, start, resource)
            if key == 'Q' and self.cycle.rid == '1013':
                # Match the existing handoff budget. This is an opener
                # preference only, never a reason to request a switch.
                self.field_link_until = now+3.60
            recovery = .42 if key == 'Q' else self.cycle.rule.recovery
            self.next_cast = min(self.next_cast, max(now+.06, start+recovery))
            if key == 'Q' and self.cycle.rid in DETECTIVES:
                self.cycle.swap_after = max(self.cycle.swap_after,
                                            now+(.65 if had_movie else .38))
                if had_movie and self.state.ends.get((owner, key), 0.) > now:
                    # Budget the field from the returning HUD. A Q movie can
                    # outlast the entire three seconds. Keep the real cast time
                    # in delivered_at and the separate cooldown ledger.
                    window_start = min(now, max(start, movie_return))
                if window_start + 3. > now:
                    c = self.cycle
                    # The field can start after E3 with ammunition still in
                    # the magazine. A fully paid volley or a verified discharge
                    # closes the prior sequence. Neither supplies a new bullet.
                    paid = (not c.charge_attempted and c.count in (3, 6)
                            and self.tactics.shots == c.count and c.job in ('', 'field')
                            and 'E' in self.confirmed and 'E' in self.tried
                            and self.delivered_at.get('E', start) < start)
                    spent = c.gravity_spent and not c.bars.get('charge')
                    if ((paid or spent) and not c.cancelled and c.actor == owner
                            and 'E' not in self.failed_skills and (owner, 'E') not in self.state.uncertain):
                        c.count = self.tactics.shots = 0
                        self.tactics.follow_until = 0.
                        c.charge_attempted = c.gravity_spent = False
                        c.finish_until = None
                        self.tried.discard('E')
                        self.delivered_at.pop('E', None)
        self.tactics.confirm(now, owner, key, window_start, list(self._offers(now)), resource=resource)
        if ((self.gravity_repeat or self.gravity_resume) and key == 'Q' and not self.gravity and not self.exhausted
                and not self.missed_switches and self.cycle and not self.cycle.cancelled):
            route = gravity_route(self.roster)
            if route and route.resume_after_q(now, owner):
                self.gravity = route
                self.cycle.job = route.job
                self.tactics.relay = None
                self.gravity_repeat = self.gravity_resume = False

    def end_feedback(self, owner, key, start):
        if self.dispatched == (owner, key, start):
            self.after_movie = self.movie_return = 0.
            self.dispatched = None
            self.assisting = False

    def _rearm(self, now, slot):
        # A solo carry or an unresponsive bench must not lock out E/Q forever.
        # Executions can replenish a detective's gun without a numeric
        # cooldown. Renew only an already paid sequence on a higher fresh
        # ammo pair. Never retry a failed, held or uncertain E this way.
        c = self.cycle
        if c and c.execution_refill:
            resumed, before = c.execution_refill
            if (not 0 <= now-resumed <= 1.35 or c.rid not in DETECTIVES or c.actor != slot
                    or c.job not in ('', 'field') or c.charge_attempted or c.cancelled
                    or self.dispatched or 'E' in self.failed_skills or (slot, 'E') in self.state.uncertain
                    or 'E' not in self.tried or 'E' not in self.confirmed or not self.tactics.shots
                    or before is None or self.delivered_at.get('E', now) >= resumed):
                c.execution_refill = None
            elif (c.stable.get('ammo') or 0) > before:
                c.execution_refill = c.reload_at = c.reload_from = c.gravity_start = None
                c.impact_until = self.tactics.follow_until = 0.
                c.second_volley = False
                c.count = self.tactics.shots = 0
                self.tried.remove('E')
                del self.delivered_at['E']
        # Otherwise only a corroborated cooldown after the press can reset
        # a visit. Resource, icon-pair and uncertainty gates still apply.
        for key in self.tried.copy():
            stamp = self.delivered_at.get(key)
            end = self.state.ends.get((slot, key))
            if stamp is not None and end is not None and stamp < end <= now:
                self.tried.remove(key)
                del self.delivered_at[key]
                if key == 'E':
                    self.tactics.shots = 0
                    if self.cycle:
                        self.cycle.count = 0
                        self.cycle.renew = False

    def _leave(self, now, slot):
        self.visited.add(slot)
        self.last_visit[slot] = now
        if not set(self.skills) - self.exhausted - self.visited:
            self.visited = {slot}
            self.rounds += 1
        self.step = len(self.visited)

    def expire_request(self, now):
        """Drop even a switch retry if the reason to switch has expired."""
        self.tactics.expire(now)
        route = self.tactics.relay
        if self.named_target and (not route or self.named_target != route.next_slot):
            if self.target == self.named_target:
                self.target = None
                self.fallback = False
                self.lit = None
            self.named_target = None

    def stop_route(self, *, complete=False):
        self.gravity_repeat = complete
        self.gravity_resume = False
        self.gravity = None
        if self.cycle:
            self.cycle.job = ''

    def cancel_request(self):
        # At the challenge entrance the user is often still holding a
        # movement key. No edge has gone out yet. Discard the proposal, then
        # allow a fresh opener only after a new HUD / actor confirmation.
        unstarted = (self.gravity is not None and not self.opening_input and not self.visited
                     and not self.exhausted and not self.missed_switches)
        self.stop_route()
        self.field_link_until = 0.
        self.execution_target = None
        if unstarted:
            self.gravity = gravity_route(self.roster)
        if self.tactics:
            self.tactics.cancel()
            self.dispatched = self.target = self.named_target = None
            self.assisting = False
            self.fallback = False

    def rejected(self, key):
        """Pre-press failure only. Don't spin on an unresponsive skill."""
        self.lit = None
        if self.cycle and key in HOLDS:
            if self.cycle.rid == '1013' and key == HOLD_A:
                self.cycle.letter_attempted = True
            elif self.cycle.rid == '1501' and key == HOLD_A:
                self.cycle.quench_spent = True
            else:
                self.cycle.charge_attempted = True
            self.cycle.next_charge = None
        if not self.tactics or key not in ('E', 'Q'):
            return
        n = self.failed_skills.get(key, 0) + 1
        self.failed_skills[key] = n
        if n >= 2:
            self.tried.add(key)
            if key == 'Q':
                self.tactics.skip(self.slot)

    def _directive(self, now, slot, q_visible, previous):
        """Return a bound command, or let the normal per-action policy run."""
        t = self.tactics
        r = t.relay
        if not r:
            return None
        if not self.best_action(r.receiver, now):
            t.skip(r.receiver)
            return None
        if r.setup == slot:
            if r.setup_cast:
                if self.dispatched and now < r.setup_until:
                    self.reason = '等待辅助技能反馈'
                    return 'idle'
            elif q_visible and self.score(slot, 'Q', now) and 'Q' not in self.tried:
                return self._verify(slot, 'Q', '组合技，补充辅助', previous)
            elif now-self.entered < .5:
                self.reason = '组合技，核对辅助技能'
                return 'idle'
            t.skip(slot)
        elif r.setup and not self.score(r.setup, 'Q', now):
            t.skip(r.setup)
        if self.swap_blocked(now):
            return 'idle'
        if now-self.last_switch < (.54 if self.cycle else .85):
            self.reason = '组合技，等待切人间隔'
            return 'idle'
        self.named_target = r.next_slot
        self.lit = None
        self.reason = r.name + ('，先切辅助' if r.setup else '，输出接力')
        return str(self.named_target)

    def _setup_for(self, slot, now):
        """A single first visit to a compatible, untried support before a carry Q."""
        t = self.tactics
        if (not self.cycle or not t or t.burst or t.relay or self.rounds
                or self.roster[slot-1] in DETECTIVES and self.cycle.bars.get('charge') is None
                or t.damage_rank(slot, '') != 2):
            return None
        choices = []
        for i, rid in enumerate(self.roster, 1):
            effect = SUPPORT_Q.get(rid)
            if not effect or not t.damage_rank(slot, effect.element):
                continue
            if t.effects.get(i, (None, 0))[1] > now:
                return None
            if (i == slot or i in self.exhausted or i in self.missed_switches
                    or i in t.seen or not self.score(i, 'Q', now)):
                continue
            if not self._action(i, 'Q', now, self.score(i, 'Q', now)).evidence:
                continue
            choices.append((bool(effect.element), effect.seconds, -((i-slot)%4), i))
        return max(choices)[-1] if choices else None

    def _verify(self, slot, key, reason, previous):
        self.lit = slot, key
        self.reason = reason
        armed = self.lit in previous if isinstance(previous, frozenset) else self.lit == previous
        if (armed and key == 'E' and self.cycle and self.cycle.rid in DETECTIVES
                and not self.cycle.stable.get('ammo')):
            self.reason = '复核弹药和下一段技能'
            return 'idle'
        return key if armed else 'idle'

    def volley_open(self, now):
        # Execution detection may run on the first candidate portrait,
        # before the planner has a confirmed slot to own a volley.
        if not self.tactics or self.slot not in self.skills:
            return False
        c, t = self.cycle, self.tactics
        if (self.roster[self.slot-1] not in DETECTIVES or now >= t.follow_until
                or 'E' in self.failed_skills or c and (c.cancelled or c.reload_failed(now))):
            return False
        if not c or t.shots < 3:
            return 0 < t.shots < 3
        # One fresh volley at most, only after E3 was paid AND the gravity
        # meter advanced. Guard, manual input and short prep jobs disarm it.
        return (t.shots < 6 and c.gravity_start is not None and
                (now < c.impact_until or c.second_volley
                 and (c.bars.get('charge') or 0) >= c.gravity_start+28))

    def execution_between_shots(self, now, slot):
        """The dealer can take a live F after A5, before committing to E3."""
        c = self.cycle
        if not c or not self.tactics:
            return False
        charge = c.bars.get('charge')
        return (slot == self.slot and slot == self.primary_slot(now) and c.actor == slot
                and c.rid in DETECTIVES and c.job in ('', 'field') and not c.cancelled
                and c.count in (2, 5) and self.tactics.shots == c.count
                and not self.dispatched and 'E' in self.confirmed and not c.charge_attempted
                and c.reload_at is not None and c.reload_at > self.delivered_at.get('E', now)
                and c.recover_until <= now < c.reload_at+1.10
                and c.stable.get('ammo') is not None and charge is not None and charge < 100)

    def _empty_receiver(self, now, slot, e_visible, q_visible):
        if q_visible is not False:
            return False
        if e_visible is False:
            return bool(self.dark_window and now-self.dark_window[0] >= .45
                        and now-self.dark_window[1] <= .35)
        # A ready E glyph is not itself a usable action. For example, a
        # cannon may still have no rounds after a loading attempt. Confirm
        # the shortage again after the hold and exclude a possible long E.
        return (e_visible is True and now-self.entered >= .74
                and self._confirmed_shortage(slot, now))

    def _confirmed_shortage(self, slot, now):
        if self.empty_at.get(slot) != now:
            return False
        stable = self.cycle.stable
        if self.cycle.rid in DETECTIVES:
            return stable.get('ammo') == 0 and stable.get('charge', 100) < 100
        if self.cycle.rid == '1006':
            return stable.get('experience', 100) < 100 and stable.get('instinct', 100) < 100
        fields = self.tactics.cost_fields(slot)
        return bool(fields and all(stable.get(k) == 0 for k in fields))

    def _stay(self, now, slot, reason):
        if slot != self.dark_slot:
            self.dark_slot = slot
            self.dark_taps = 0
        self.reason = reason
        if self.dark_taps < 2 and now >= self.next_tap:
            self.dark_taps += 1
            self.next_tap = now + .28
            return 'tap'
        return

    def _dispatch_limit(self):
        if not self.dispatched:
            return 0.
        if self.dispatched[1] == 'Q':
            if self.after_movie:
                return 5.50
            if (self.cycle and self.cycle.rid == '1011'
                    and self.cycle.pending_q == self.dispatched[2]):
                return 1.90
        return 1.50

    def swap_blocked(self, now):
        """Gate only a departure. The owner can still follow up or defend."""
        if not self.cycle:
            return False
        if self.dispatched and now-self.dispatched[2] <= self._dispatch_limit():
            self.reason = '等待技能反馈'
            return True
        if now < self.cycle.swap_after:
            self.reason = '等待当前动作结束'
            return True
        return False

    def _finish_special(self, now, slot, e, previous):
        """Resolve observed transformations before a route, relay or filler."""
        c = self.cycle
        wait = c.pending_hold(now)
        if wait:
            self.reason = wait
            return 'idle'
        # A full reactor and full fluff can light E while Cynthia is still
        # performing the entry attack. Reacquire E after that landing.
        if (c.rid == '1505' and self.visited and not self.tried and now-self.entered < .88
                and c.bars.get('fluff') == 100 and c.reactor_sample is not None):
            self.reason = '刚切入，等待技能'
            return 'idle'
        if c.rid == '1509' and now < c.load_retry_until and not self.tried:
            if c.bars.get('sight') == 100:
                c.load_retry_until = 0.
                c.load_after_gap = False
                return None
            # Replan once, exclusively on a newly confirmed empty magazine.
            # A partial load can already be put to use after the defense.
            if c.stable.get('lance') == c.stable.get('heavy') == 0:
                if now-self.defended_at < .35:
                    self.reason = '汀思黎，复核弹仓'
                    return 'idle'
                # A lost first HUD and a later real dodge can both happen
                # during one load. Each has its own one-use allowance.
                if not c.load_after_gap:
                    c.load_retried = True
                key, self.reason = c.start_loading()
                return key
            if (now-self.defended_at < .45 and
                    ('lance' not in c.stable or 'heavy' not in c.stable)):
                self.reason = '汀思黎，复核弹仓'
                return 'idle'
            c.load_retry_until = 0.
            c.load_after_gap = False
        if c.rid == '1013' and not c.letter_attempted:
            if c.stable.get('joint') == 100:
                # An active seal is also valid on a later entry with E dark.
                key, self.reason = c.charge(now, HOLD_A, '联合送递，强化重击', .68)
                return key
            if now < c.joint_until:
                self.reason = '梭闪，复核联合送递'
                return 'idle'
        if c.rid not in DETECTIVES or c.charge_attempted or 'E' not in self.skills[slot]:
            return None
        # Gravity can fill on the impact after E3. Wait briefly through
        # bloom, but only a current full pair and a live E can spend it.
        if (c.stable.get('charge') == 100 and e and (slot, 'E') not in self.state.uncertain
                and 'E' not in self.failed_skills and self.state.ready(slot, 'E', now)):
            key, reason = c.charged_skill(now)
            return self._verify(slot, key, reason, previous)
        if c.finish_until is not None:
            if c.stable.get('charge', 100) < 100:
                c.finish_until = None
            elif now < c.finish_until:
                self.reason = c.name+'，复核满势能'
                return 'idle'
        return None

    def decide(self, now, slot, e_visible, q_visible):
        if self.entry_resume is None:
            self.entry_resume = now
        # Only _verify may arm the next frame. Every early return, including
        # an optional support's wait, consumes the preceding bright sample.
        previous, self.lit = self.lit, None
        if self.missed_switches and slot != self.missed_from:
            self.missed_switches.clear()
        t = self.tactics
        if t:
            self.expire_request(now)
        if now < self.next_cast:
            self.reason = '技能后摇，等待'
            return 'idle'
        cycle = self.cycle
        if cycle:
            cycle.proposed = ''
            if self.execution_order and self.execution_order[0] == now:
                _, action = self.execution_order
                if action.isdigit():
                    self.execution_target = int(action)
                    self.named_target = None
                    self.reason = '处决提示已确认，切回主输出'
                elif action == 'idle':
                    self.reason = '处决提示复核中'
                return action
            # A confirmed refill started on entry. Landing gates *all*
            # opener inputs, even when E is briefly dark or already full.
            if (cycle.rid in DETECTIVES and not cycle.count
                    and now < min(cycle.arrival_reload, self.entered+1.50)):
                self.reason = '复核弹药和下一段技能'
                return 'idle'
            special = self._finish_special(now, slot, e_visible, previous)
            if special:
                return special
            if now < cycle.jump_until:
                if (cycle.jump_ready and e_visible and 'E' in self.skills[slot]
                        and self.score(slot, 'E', now) and 'E' not in self.failed_skills):
                    cycle.proposed = 'bounce'
                    self.reason = ('馨西亚二世，强化跃击' if cycle.jump_full
                                   else '馨西亚二世，转盘命中高亮区')
                    return 'E'
                self.reason = '馨西亚二世，等待跃击转盘'
                return 'idle'
            # The second feather can light up while an ordinary A is
            # queued. Only this distinct crest can replace that follow-up.
            if cycle.rid == '1013' and cycle.bars.get('delivery') == 100:
                if (not cycle.charge_attempted and e_visible and 'E' in self.skills[slot]
                        and (slot, 'E') not in self.state.uncertain
                        and 'E' not in self.failed_skills and self.state.ready(slot, 'E', now)):
                    if cycle.stable.get('delivery') != 100:
                        self.reason = '梭闪，复核双翼和技能图标'
                        return 'idle'
                    key, self.reason = cycle.charge(now, HOLD_E, '多线送递已满，蓄力释放', .56)
                    return self._verify(slot, key, self.reason, previous)
                e_visible = False
            follow = cycle.follow_up(now)
            if follow:
                key, self.reason = follow
                return key
            if cycle.rid in DETECTIVES:
                if now < cycle.impact_until:
                    self.reason = '复核弹药和下一段技能'
                    return 'idle'
                if (cycle.bars.get('ammo') and not cycle.stable.get('ammo')
                        and now-self.entered >= 1.50):
                    e_visible = False
            if self.dispatched and now < self.after_movie:
                self.reason = '绝技动画结束，复核技能状态'
                return 'idle'
        if t:
            self._rearm(now, slot)
            if cycle and cycle.execution_refill and now-cycle.execution_refill[0] < .95:
                # The bullets can appear several frames after the clock
                # restarts. Keep the slot briefly, without replaying E.
                self.reason = '复核弹药和下一段技能'
                return 'idle'
            if self.gravity:
                order = self.gravity.plan(self, now, e_visible, q_visible, previous)
                if order:
                    return order
                route = self.gravity
                self.stop_route(complete=route.complete)
                self.gravity_resume = route.finisher_confirmed and not route.complete
            # Never consume a live volley window with an assist switch.
            order = (None if cycle and self.volley_open(now)
                     else self._directive(now, slot, q_visible, previous))
            if order:
                return order
            if t.burst and t.burst.kind == 'handoff':
                self.lit = None
                self.reason = '等待自动交接'
                return 'idle'
            if now < t.basic_until:
                self.lit = None
                self.reason = '组合技，点按普攻衔接'
                return  # Automatic mode has a rate-limited tap path.
        protected = (self.in_burst(slot, now) if cycle else
                     self.burst_start is not None and slot == self.carry
                     and now-self.burst_start < 12.5)
        self.opening_setup = (slot == self.carry and self.burst_start is None
                              and not self.visited and now-self.entered < 3.
                              and any(self.best_action(i,now) for i in self.support
                                      if i != slot and i not in self.exhausted))
        if self.opening_setup:
            # Start with the short E, leaving the one-shot Q for the return.
            q_visible = False
        if protected:
            elapsed = now-(self.burst_start if self.burst_start is not None else t.burst.until-12.)
            if (cycle and cycle.rid == '1501' and not cycle.quench_spent
                    and now >= cycle.quench_settle_until
                    and cycle.stable.get('gauge') == 100
                    and cycle.stable.get('sword') == 100):
                key, self.reason = cycle.charge(now, HOLD_A, '淬火热能已满，强化重击', .62)
                return key
            self.taps, target = burst_taps(elapsed, self.taps)
            if self.taps < target:
                self.reason = '灰姑娘爆发连击'
                return 'tap' if now >= self.next_tap else 'idle'
            e_visible = e_visible and elapsed >= 5.
            q_visible = False
        if (cycle and self.dispatched and self.dispatched[0] == slot
                and now-self.dispatched[2] <= self._dispatch_limit()):
            d_lit = e_visible if self.dispatched[1] == 'E' else q_visible
            if d_lit is not True:
                self.lit = None
                self.reason = '等待技能反馈'
                return 'idle'
        if cycle and cycle.rule and e_visible and 'E' in self.skills[slot]:
            # Gravity was checked ahead of all routes in _finish_special.
            meter = 'instinct' if cycle.rid == '1006' else ''
            if (meter and now-self.entered < .20 and not cycle.charge_attempted
                    and cycle.bars.get(meter) == 100 and cycle.stable.get(meter) != 100):
                self.reason = '刚切入，等待技能'
                return 'idle'
            charge = None if cycle.rid in DETECTIVES else cycle.charged_skill(now)
            if (charge and (slot,'E') not in self.state.uncertain
                    and 'E' not in self.failed_skills and self.state.ready(slot, 'E', now)):
                key, reason = charge
                return self._verify(slot, key, reason, previous)
        if e_visible or q_visible:
            self.probes = 0
            self.dark_slot = None
            self.dark_taps = 0
        rid = self.roster[slot-1]
        repeat = self.volley_open(now)
        if cycle and repeat:
            # A paid detective volley must not lose E2/E3 to a lit Q,
            # speculative attack or swap in the brief dim interval.
            if not e_visible or not cycle.stable.get('ammo') or not self.score(slot, 'E', now):
                self.reason = '复核弹药和下一段技能'
                return 'idle'
            q_visible = False
        if cycle and cycle.repeat(now) and 'E' not in self.failed_skills:
            repeat = True
        setup = self._setup_for(slot, now) if q_visible and 'Q' not in self.tried else None
        if (cycle and rid == '1509' and not self.tried and not self.failed_skills
                and not self.dispatched and cycle.loading()):
            build = cycle.build(now, entry_age(self, now))
            if build:
                key, self.reason = build
                return key
        if setup:
            q_visible = False
        usable = [(self.score(slot, k, now), k) for k, lit in (('E', e_visible), ('Q', q_visible))
                  if lit and (k not in self.tried or k == 'E' and repeat)]
        if t and rid == '1509' and (2, 'E') in usable:
            # Real ammunition and two bright E frames before cannon fire.
            return self._verify(slot, 'E', '汀思黎，先切换枪炮形态', previous)
        if cycle and cycle.rule:
            options = {k: w for w, k in usable if w}
            # A confirmed Swiftflash Q can land just after the scripted
            # visits end. Only a direct, fresh handoff keeps Q first.
            field = (rid in DETECTIVES and now < self.field_link_until
                     and not self.tried and not cycle.count and not cycle.cancelled
                     and not cycle.charge_attempted and 'Q' not in self.failed_skills)
            choice = next((k for k in ('QE' if field else cycle.order()) if k in options), None)
            weight = options.get(choice, 0)
        else:
            weight, choice = max(usable, default=(0, None))
        if weight:
            reason = '技能就绪，优先级 ' + str(weight)
            if cycle:
                reason = f'{cycle.name}，{choice} 已就绪'
            if choice == 'E' and repeat:
                if rid in DETECTIVES:
                    reason = f'已核对弹药消耗，衔接第 {t.shots%3+1} 段'
                else:
                    reason = f'{cycle.name}，技能再次就绪，衔接第 {cycle.count+1} 段'
            elif t and t.burst:
                reason = t.burst.name + '，优先出招'
            return self._verify(slot, choice, reason, previous)
        self.lit = None
        if (cycle and (not self.tried or 'E' in self.tried and not cycle.count)
                and not self.failed_skills and not setup and cycle.rule and not protected):
            build = cycle.build(now, entry_age(self, now))
            if build:
                key, self.reason = build
                return key
        if (cycle and t.burst and t.burst.kind == 'attack'
                and not repeat and not self.dispatched and not cycle.remaining):
            # An assist offers a window, not a mandatory 3.6-second stay.
            # End it after the sequence or sustained dark icons, preserving
            # timed stances, genuine follow-ups and uncertain animations.
            if self.tried:
                # Personal Q windows belong to the actor. An assist recipient
                # may yield early, but do not abandon a late E or spend their
                # own buff probing an unknown Q on the bench.
                if (not self.delivered_at and cycle.charge_attempted and 'E' in self.tried
                        and 'Q' not in self.tried and q_visible is None
                        and now < cycle.swap_after+.35):
                    self.reason = '技能后摇，等待'
                    return 'idle'
                unfired_ammo = (rid in DETECTIVES and 'E' not in self.tried
                                and 'E' in self.skills[slot] and 'E' not in self.failed_skills
                                and (slot, 'E') not in self.state.uncertain
                                and not cycle.charge_attempted and (cycle.bars.get('ammo') or 0) > 0)
                finishing = unfired_ammo or (t.burst.personal and ('E' not in self.tried or
                              rid in DETECTIVES and not cycle.charge_attempted
                              and not (cycle.stable.get('ammo') == 0
                                       and cycle.stable.get('charge', 100) < 100)))
                done = not finishing and (not self.delivered_at or
                                           now >= max(self.delivered_at.values())+.80)
            else:
                done = self._empty_receiver(now, slot, e_visible, q_visible)
            if done:
                t.burst = None
        if t and (t.burst or repeat and (not cycle or rid in DETECTIVES)):
            self.reason = (t.burst.name if t.burst else '弹药连击') + '，留场普攻'
            return
        if protected:
            return
        available = set(self.skills) - self.exhausted
        others = available - {slot} - self.missed_switches
        if not others:
            return self._stay(now, slot, '等待切人恢复，留场普攻' if self.missed_switches else '仅剩当前角色，留场普攻')
        if cycle:
            candidates, entry = self._entry_choices(others, now)
        else:
            candidates = {i for i in others if self.best_action(i, now)}
            entry = 'ready'
        if not candidates:
            return self._stay(now, slot, '技能全暗，留场普攻')
        dwell = 1.25 if self.fast_support or self.opening_setup else 2.4
        if cycle:
            # Skill recovery and paid follow-ups have their own gates.
            # Don't idle for a fixed 2.4 s after a completed visit.
            dwell = .55 if self.tried or setup else .74
        if entry_age(self, now) < dwell:
            self.reason = '刚切入，等待技能'
            return 'idle' if cycle else None
        if now - self.last_switch < (.54 if cycle else .85):
            self.reason = '切人防抖等待'
            return 'idle'
        if self.probes >= 2 and (not cycle or entry == 'inspect' and candidates <= t.seen):
            if now - self.last_switch < (1.55 if cycle else 4.):
                return self._stay(now, slot, '暂未见亮，留场普攻')
            self.probes = 0
        if not self.tactics:
            self._leave(now, slot)
            self.probes += 1
            self.last_switch = now
        if self.swap_blocked(now):
            return 'idle'
        if setup in candidates:
            self.reason = f'{self.tactics.name(setup)}先铺垫，保留{cycle.name}绝技'
            return str(setup)
        target = max(candidates, key=lambda i:self.priority(i,now,slot))
        kind = '辅助铺垫' if self.support.get(target) else '主输出接回' if self.carry else '切换角色'
        if entry == 'inspect':
            self.reason = '首次核对队友技能' if target not in t.seen else '复查队友技能'
        elif entry == 'return':
            self.reason = '队友暂无技能，切回主输出'
        else:
            self.reason = f'{kind}，最佳动作评分 {self.priority(target, now, slot)[0]}'
        return str(target)
