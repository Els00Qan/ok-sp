"""Short, evidence-driven follow-ups for automatic parties.

All clocks are absolute monotonic stamps. This module never dispatches input,
reads the screen, or assumes that a skill hit an enemy. Only the active actor's
normal two-sample gate can authorize an actual cast.
"""
from dataclasses import dataclass

from combat_resources import DETECTIVES
from silver_match import ROLES


@dataclass(frozen=True)
class Action:
    slot: int
    key: str
    score: int
    evidence: int  # 2 recently lit, 1 observed cooldown finished, 0 inspect only


@dataclass(frozen=True)
class Setup:
    name: str
    seconds: float
    element: str = ''


# Only effects attributable to this particular button. For example, a regular
# jump doesn't establish a full-stack bounce and a shot doesn't prove a hit.
# Guko needs a charged hold. Faso has a safe short E, never issue his HP-costing hold.
HOLD_ONLY = frozenset(('1016',))
# Entry attacks that grant a resource, grant a team effect or draw in foes.
# A full reactor only distinguishes otherwise comparable switch candidates.
ENTRY_BENEFIT = frozenset((*DETECTIVES, '1004', '1005', '1006', '1007',
                           '1009', '1010', '1013', '1014', '1016', '1503',
                           '1504', '1507', '1509'))
SUPPORT_Q = {
    '1005': Setup('全队增伤', 50.),
    '1013': Setup('重力增伤', 50., '重力'),
    '1010': Setup('辐射增伤', 50., '辐射'),
    '1016': Setup('全队增伤', 50.),
    '1502': Setup('全队增伤', 50.),
    '1504': Setup('暴击增伤', 50.),
    '1505': Setup('聚怪', 5.),
}

# These are short scheduling budgets, not assertions about damage or hits.
# The second Q would end Ashley's state early.
SELF_Q = {
    '1501': ('淬火', 12.),
    '1503': ('怒意衔接', 3.2),
    '1004': ('专属弹药', 3.2),
    '1007': ('香槟射击', 2.6),
    '1011': ('链锯衔接', 1.3),
    **{rid: ('重力场', 3.) for rid in DETECTIVES},
}


@dataclass
class Relay:
    name: str
    source: int
    receiver: int
    until: float
    setup: int = 0
    setup_until: float = 0.
    setup_cast: bool = False

    @property
    def next_slot(self):
        return self.setup or self.receiver


@dataclass(frozen=True)
class Burst:
    name: str
    slot: int
    until: float
    kind: str = 'attack'
    personal: bool = False


class TeamTactics:
    """One named handoff, with at most one optional assist before the carry."""

    def __init__(self, roster, *, sequences=False):
        self.sequences = sequences
        self.roles = dict(enumerate(roster, 1))
        self.relay = self.burst = None
        self.effects = {}
        self.reserve_until = {}
        self.seen = set()
        self.shots = 0
        self.basic_until = 0.
        self.follow_until = 0.

    def name(self, slot):
        rid = self.roles[slot]
        return ROLES.get(rid, {}).get('name', rid)

    def cost_fields(self, slot):
        """Unreadable secondary bars unrelated to the cost don't veto a shortage."""
        rid = self.roles[slot]
        if rid in DETECTIVES:
            return ('ammo',)
        return {'1006': ('experience',), '1509': ('lance', 'heavy'),
                '1501': ('gauge',), '1502': ('gauge',)}.get(rid, ())

    def cancel(self):
        """A manual, unexpected or stale handoff cannot resume an old route."""
        self.relay = self.burst = None
        self.basic_until = self.follow_until = 0.

    def expire(self, now):
        route = self.relay
        if route:
            if now >= route.until:
                self.relay = None
            elif route.setup and now >= route.setup_until:
                route.setup = 0
        if self.burst and now >= self.burst.until:
            self.burst = None

    def skip(self, slot):
        """A failed assist is skippable. Never fall through to a dead carry."""
        if self.relay and self.relay.receiver == slot:
            self.relay = None
        elif self.relay and self.relay.setup == slot:
            self.relay.setup = 0

    def arrive(self, now, slot, expected):
        self.seen.add(slot)
        self.shots = 0
        self.basic_until = self.follow_until = 0.
        self.burst = None
        if not expected:
            self.cancel()
        elif (self.sequences and self.relay and self.relay.setup == slot
              and not self.relay.setup_cast and now < self.relay.setup_until):
            # A slow but verified handoff still gets the normal on-field
            # confirmation interval. Keep the original receiver deadline.
            self.relay.setup_until = min(self.relay.until-1., max(self.relay.setup_until, now+.5))
        elif self.relay and self.relay.receiver == slot:
            self.burst = Burst(self.relay.name + '接力', slot, min(now+3.6, self.relay.until))
            self.relay = None

    def damage_rank(self, slot, element):
        role = ROLES.get(self.roles[slot], {})
        if element and role.get('element') != element:
            return 0
        job = role.get('role', '')
        return 2 if job.endswith('输出') else int(job.endswith('压制'))

    def bonus(self, now, slot, key):
        """Only change normal switch ranking in response to real evidence."""
        rid = self.roles[slot]
        score = 0
        if self.damage_rank(slot, ''):
            if any(now < end and self.damage_rank(slot, effect.element)
                   for effect, end in self.effects.values()):
                score += 1
        if key == 'Q' and rid in SUPPORT_Q and self.effects.get(slot, (None, 0))[1] <= now:
            if any(self.damage_rank(i, SUPPORT_Q[rid].element) for i in self.roles if i != slot):
                score += 1
        return score

    def _relay(self, now, source, effect, end, offers):
        self.effects[source] = effect, end
        self.burst = None
        # An optional assist must not start a new loop or retarget the carry.
        old = self.relay
        if old and old.setup == source:
            old.setup = 0
            old.name += '＋' + effect.name
            old.until = min(old.until, end)
            return
        self.relay = None
        until = min(end, now+8.)
        if until-now < .6:
            return
        attacks = [a for a in offers if self.damage_rank(a.slot, effect.element)]
        if not attacks:
            return
        # Per-action rank, never a sum of the two skill scores. A known
        # available finisher beats a blind probe on a nominal main DPS.
        best = max(attacks, key=lambda a: (a.evidence, self.damage_rank(a.slot, effect.element),
                                          a.score, -((a.slot-source) % 4)))
        route = self.relay = Relay(effect.name, source, best.slot, until)
        if until-now < 5. or self.roles[source] == '1505':
            return
        # Only one extra setup. A never-seen gatherer gets a single short
        # inspection, all other helpers must have recent positive evidence.
        assists = []
        for a in offers:
            rid = self.roles[a.slot]
            setup = SUPPORT_Q.get(rid)
            if (a.key != 'Q' or a.slot == best.slot or not setup
                    or not self.damage_rank(best.slot, setup.element)
                    or self.effects.get(a.slot, (None, 0))[1] > now):
                continue
            if a.evidence or (rid == '1505' and a.slot not in self.seen):
                assists.append(a)
        if assists:
            route.setup = max(assists, key=lambda a: (a.evidence, self.roles[a.slot] == '1505',
                                                       a.score, -a.slot)).slot
            route.setup_until = min(now+1.65, until-1.)

    def sent(self, now, slot, key):
        if self.relay and self.relay.setup == slot and key == 'Q':
            self.relay.setup_cast = True
            self.relay.setup_until = min(self.relay.until-.65, now+5.)
        # Parameter Adjustment arms a gun. E itself need not dim or spend
        # ammunition. Let the ordinary paced attack fire it before trying Q.
        # This is not skill confirmation and never starts a teammate's combo.
        if not self.sequences and key == 'E' and self.roles[slot] in ('1509', '1014', '1011', '1004', '1008'):
            self.basic_until = now + 1.32
        if key == 'E' and self.roles[slot] in DETECTIVES:
            self.follow_until = 0.

    def confirm(self, now, slot, key, start, offers, *, resource=False):
        """Called only for an attributed, delivered input with HUD evidence."""
        self.expire(now)
        rid = self.roles[slot]
        if key == 'Q':
            if rid in SUPPORT_Q:
                effect = SUPPORT_Q[rid]
                self._relay(now, slot, effect, start + effect.seconds, offers)
            elif rid in SELF_Q:
                name, length = SELF_Q[rid]
                # Personal multi-hit sequences only request a brief follow-up.
                # Absolute deadlines apply to the timed stances and the field.
                end = start+length if rid == '1501' or rid in DETECTIVES else now+length
                if end > now:
                    kind = 'stance' if rid == '1501' else 'attack'
                    self.burst = Burst(name, slot, end, kind, personal=True)
                if rid == '1007':
                    self.follow_until = start+10.
                if rid == '1011' and not self.sequences:
                    self.basic_until = max(now+.65, start+1.28)
            elif rid == '1507':
                # Re-entering early detonates the flower. Don't order another
                # switch while the game is handing control to the next actor.
                self.reserve_until[slot] = start+15.
                self.burst = Burst('等待自动交接', slot, now+1.15, 'handoff')
        elif rid == '1505' and resource:
            self._relay(now, slot, Setup('强化跃击', 50.), start+50., offers)
        elif rid == '1007' and now < self.follow_until:
            # No claim that the enemy was hit. Just prefer the same element.
            self.follow_until = 0.
            self._relay(now, slot, Setup('凝结衔接', 4., '凝结'), now+4., offers)
        elif rid == '1509' and not self.sequences:
            self.basic_until = max(self.basic_until, now+.82)
            self.burst = Burst('枪炮衔接', slot, now+2.2)
        elif rid in DETECTIVES and resource:
            self.shots += 1
            if self.shots < (6 if self.sequences else 3):
                self.follow_until = now+1.65

    def describe(self, now):
        r = self.relay
        if r and r.until > now:
            step = f'{r.setup}号位 Q → ' if r.setup else ''
            return dict(route=f'{r.name} · {step}{r.receiver}号位接力',
                        window_left=round(r.until-now, 2))
        b = self.burst
        if b and b.until > now:
            return dict(route=f'{b.slot}号位 · {b.name}', window_left=round(b.until-now, 2))
        return {}
