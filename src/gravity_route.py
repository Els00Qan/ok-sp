"""Short, evidence-driven visits for detective / Tinsley teams.

Only the automatic planner uses this. Each step gives a *job* to an actor,
not a timestamped list of keys. The current job changes on a verified arrival.
A failed switch, manual takeover, depleted party or expired route hands the
rest of the fight back to the normal character policies.
"""
from character_rotation import HOLD_A
from combat_resources import DETECTIVES


# Prepare a charged strike and gather before spending the detective's field.
# A job that has no available skill can be skipped; no inferred surprise
# attack, execution or automatic F is part of the route.
_CYNTHIA = (
    ('1509', 'prime'), ('1013', 'letter'), ('1505', 'gather'),
    ('1509', 'load'), ('1505', 'bounce'), ('detective', 'volley'),
    ('1509', 'fire'), ('detective', 'volley'), ('1509', 'ultimate'),
    ('1013', 'delivery'), ('detective', 'field'),
)
_FEYS = (
    ('1509', 'prime'), ('1014', 'spray'), ('1013', 'letter'),
    ('1509', 'load'), ('1013', 'delivery'), ('detective', 'reload'),
    ('1509', 'barrage'), ('detective', 'field'),
)
JOBS = {
    'prime': '起手蓄力', 'load': '蓄力备弹', 'letter': '积攒送递',
    'gather': '聚怪投糖', 'bounce': '跃击', 'volley': '分段射击',
    'fire': '枪炮开火', 'ultimate': '强化炮击', 'delivery': '送递增伤',
    'field': '重力场', 'spray': '投雷射击', 'barrage': '枪炮连击', 'reload': '射击补弹',
}


def entry_age(rotation, now):
    """Only the opening budget moves when defense interrupts an arrival."""
    return now - max(rotation.entered, getattr(rotation, 'entry_resume', None) or 0.)


def gravity_route(roster):
    if len(roster) != 4:
        return None
    detective = next((rid for rid in roster if rid in DETECTIVES), None)
    for path in (_CYNTHIA, _FEYS):
        roles = [(detective if rid == 'detective' else rid, job) for rid, job in path]
        if detective and set(roster) == {rid for rid, _ in roles}:
            return GravityRoute([(roster.index(rid)+1, job) for rid, job in roles])
    return None


class GravityRoute:
    def __init__(self, visits):
        self.visits = visits
        self.index = -1
        self.pending = None
        self.expires = None
        self.failures = 0
        self.loaded_until = 0.
        self.complete = self.finished = self.finisher_confirmed = False
        self.rounds_verified = 0
        self.acknowledged = set()
        self.field_check = None
        self.cannon_check = None

    def resume_after_q(self, now, slot):
        # Later cycles enter through a *new* support Q receipt. Never
        # replay the fight opener on a timer or reuse an expired switch.
        for i, (who, job) in enumerate(self.visits):
            if slot == who and job in ('gather', 'spray'):
                self.index = i
                self.expires = now+37.
                self.acknowledged.add((slot, 'Q'))
                return True
        return False

    def arrive(self, slot, expected):
        if not expected or self.pending is None or self.visits[self.pending][0] != slot:
            return False
        self.index, self.pending = self.pending, None
        return True

    @property
    def job(self):
        return self.visits[self.index][1] if self.index >= 0 else ''

    def available(self, r, now, slot, job):
        if (slot in r.exhausted or slot in r.missed_switches or r._quiet_until(slot, now)
                or r.tactics.reserve_until.get(slot, 0.) > now):
            return False
        if job == 'ultimate':
            # A late detour is worthwhile only with a new reason to use Q.
            return ((slot, 'Q') not in self.acknowledged and r.score(slot, 'Q', now)
                    and r._action(slot, 'Q', now, r.score(slot, 'Q', now)).evidence > 0)
        if job in ('letter', 'bounce'):
            return bool(r.score(slot, 'E', now))
        if job == 'load' and self.loaded_until > now:
            return False
        if job in ('prime', 'load', 'fire', 'barrage', 'volley', 'reload'):
            # An empty cartridge HUD is a reason to build, not to fire.
            return True
        return bool(r.best_action(slot, now))

    def next_visit(self, r, now):
        if r.swap_blocked(now):
            return 'idle'
        for i in range(self.index+1, len(self.visits)):
            slot, job = self.visits[i]
            if not self.available(r, now, slot, job):
                continue
            if slot == r.slot:
                # Optional setup on another actor may already be satisfied.
                # Change the assignment only. Keep the real entry, skills
                # already spent and all cooldown / confirmation guards.
                if self.job == job:
                    continue
                self.index, self.pending = i, None
                r.cycle.job = job
                r.lit = None
                return self.wait(r, r.tactics.name(slot)+'，'+JOBS[job])
            if now-r.last_switch < .54:
                return self.wait(r, '切人防抖等待')
            if self.pending is None and self.index >= 0:
                c = r.cycle
                # Sent is not the same as confirmed. Resource builders can
                # show progress before any E or Q can be acknowledged.
                acted = (r.confirmed or c.cannon_spent or c.taps or c.letter_spent or
                         c.rid == '1509' and (c.stable.get('lance') or c.stable.get('heavy')))
                self.failures = 0 if acted else self.failures+1
                if self.failures >= 2:
                    return None
            self.pending = i
            r.reason = r.tactics.name(slot)+'，'+JOBS[job]
            return str(slot)
        self.finish(r)
        return None

    def finish(self, r):
        # Optional actions may be skipped to avoid stalling. Reaching the
        # end is distinct from a verified sequence; no missing slot may be
        # credited for its ultimate, and an empty scope alone proves nothing.
        self.finished = self.index == len(self.visits)-1 and self.job == 'field'
        self.finisher_confirmed = self.finished and 'Q' in r.confirmed
        self.complete = (self.finisher_confirmed and self.rounds_verified == 4
                         and all((i, 'Q') in self.acknowledged for i in r.skills))

    @staticmethod
    def wait(r, reason):
        r.reason = reason
        return 'idle'

    @staticmethod
    def command(r, command):
        key, r.reason = command
        return key

    def plan(self, r, now, e, q, previous):
        c, s = r.cycle, r.slot
        if r.exhausted or r.missed_switches or self.failures >= 2:
            return None
        if self.expires is None:
            # Start only on a readable battle HUD, never from a roster
            # prediction alone or halfway through a generic visit.
            if not c.reactor_visible or r.tried or r.visited:
                return None
            self.expires = now+42.
            if self.visits[0][0] == s:
                self.index = 0
                c.job = self.job
        if now >= self.expires:
            # A switch requested on time can straddle expiry while the
            # second portrait is acquired. Finish only that last actor's
            # opener, never renew the route or propose another switch.
            if (self.index == len(self.visits)-1 and self.job == 'field'
                    and self.visits[-1][0] == s == c.actor and not r.target and not c.cancelled):
                if 'Q' in r.confirmed:
                    self.finish(r)
                elif (not r.tried and not c.count and not c.charge_attempted
                      and 0 <= now-r.entered <= .85 and now-self.expires < 1.25
                      and q and r.score(s, 'Q', now) and 'Q' not in r.failed_skills):
                    return r._verify(s, 'Q', c.name+'，'+JOBS['field'], previous)
            return None
        if self.index < 0:
            return self.next_visit(r, now)
        if s != self.visits[self.index][0]:
            return None
        # No generic assist is allowed to cut into a charged strike or
        # divide a paid volley. Real observed effects stay in the team state.
        r.tactics.relay = None
        action = self.act(r, now, e, q, previous)
        if action:
            return action
        return self.next_visit(r, now)

    def act(self, r, now, e, q, previous):
        c, s, job = r.cycle, r.slot, self.job
        age = entry_age(r, now)

        def ready(key):
            return (key not in r.tried and (e if key == 'E' else q)
                    and r.score(s, key, now) and r.failed_skills.get(key, 0) < 2)

        def cast(key):
            return r._verify(s, key, c.name+'，'+JOBS[job], previous)

        def build(count):
            if c.taps >= count or age >= count*.42+.45:
                return None
            if now < c.next_tap:
                return self.wait(r, c.name+'，等待下一段普攻')
            c.proposed = 'build'
            return self.command(r, ('tap', c.name+'，普攻积累资源'))

        if job in ('prime', 'load', 'fire', 'barrage'):
            if job in ('fire', 'barrage'):
                self.rounds_verified = c.rounds_verified
            loaded = (c.stable.get('lance') or 0) > 0 or c.stable.get('heavy') == 100
            if job in ('prime', 'load') and not r.tried and c.loading():
                return self.command(r, c.start_loading())
            if loaded:
                if job in ('prime', 'load'):
                    # Keep rounds for the gun visit. Bench memory can skip
                    # needless loading, never authorize firing off-field.
                    if c.stable.get('lance') == c.stable.get('heavy') == 100:
                        self.loaded_until = now+7.
                    return None
                if ready('E'):
                    return cast('E')
            if not r.tried and not c.charge_attempted:
                if c.loading():
                    action = c.build(now, age)
                    if action:
                        return self.command(r, action)
                if age < .32:
                    return self.wait(r, '刚切入，等待技能')
            # After a hold, even a lit E needs a fresh pair of paid bars.
            if (c.charge_attempted and not r.tried and now < c.next_tap+.22
                    and not c.cancelled):
                return self.wait(r, '汀思黎，复核弹仓')
            if job == 'barrage' or job == 'fire' and c.cannon_spent:
                if ready('Q'):
                    return cast('Q')
                if c.cannon_spent and 'Q' not in r.tried and q is None:
                    if self.cannon_check is None:
                        self.cannon_check = now
                    if now-self.cannon_check < .65:
                        return self.wait(r, '汀思黎，复核绝技')
        elif job == 'ultimate':
            if ready('Q'):
                return cast('Q')
        elif job == 'spray':
            if not r.tried and not c.cancelled:
                tap = build(4)
                if tap:
                    return tap
            if ready('Q'):
                return cast('Q')
            if ready('E'):
                return cast('E')
        elif job in ('letter', 'delivery'):
            if ready('E'):
                return cast('E')
            # A short E can dim before the two wings appear. Keep the
            # transformed E and seal checks ahead of Q or a handoff.
            if (job == 'delivery' and not c.charge_attempted and not c.cancelled
                    and 'E' in r.delivered_at and now-r.delivered_at['E'] < .85):
                return self.wait(r, '梭闪，复核双翼和技能图标')
            if job == 'delivery' and ready('Q'):
                return cast('Q')
        elif job in ('gather', 'bounce'):
            if job == 'gather' and ready('Q') and c.stable.get('fluff') != 100:
                return cast('Q')
            if ready('E') and (job == 'bounce' or 'Q' not in r.tried):
                # No timed follow-up until the jump dial itself is verified.
                return cast('E')
            if job == 'gather' and not r.tried and age >= .28:
                if c.stable.get('sugar') == 100 and not c.charge_attempted:
                    return self.command(r, c.charge(now, HOLD_A, '糖分已满，投糖果炸弹', .55))
                if not c.charge_attempted:
                    return build(4)
        elif job in ('volley', 'reload', 'field'):
            if job == 'field' and not c.count and ready('Q'):
                return cast('Q')
            repeat = r.volley_open(now)
            if ((ready('E') or repeat and e and r.score(s, 'E', now))
                    and (c.stable.get('ammo') or 0) > 0 and not c.charge_attempted):
                return cast('E')
            if repeat:
                return self.wait(r, '复核弹药和下一段技能')
            if job == 'field' and ready('Q'):
                return cast('Q')
            if job == 'field' and 'Q' not in r.tried and q is None:
                if self.field_check is None:
                    self.field_check = now
                if now-self.field_check < 1.05:
                    return self.wait(r, '重力场，复核绝技')
            if ('E' not in r.tried and not c.charge_attempted and (c.bars.get('ammo') or 0) > 0
                    and (age < .72 or job == 'field' and 'Q' in r.confirmed and now < c.swap_after)):
                return self.wait(r, '复核弹药和下一段技能')
            if not r.tried and c.stable.get('ammo') == 0 and age >= .20:
                return build(2)
        wait_limit = (5.50 if r.dispatched and r.dispatched[1] == 'Q' and r.after_movie
                      else (.62 if job == 'letter' else 1.05))
        if r.dispatched and now-r.dispatched[2] < wait_limit:
            return self.wait(r, '等待技能反馈')
        if not r.tried and not c.charge_attempted and age < .36:
            return self.wait(r, '刚切入，等待技能')
        return None
