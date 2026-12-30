"""Preemption shared by independent combat, Gauntlets and simplified attack."""
from combat import combat_frame_limit


def refusal(attempt):
    """Only a verified reason may explain why an input wasn't sent."""
    reason = getattr(attempt, 'refused_by', None)
    return {'refused_by': reason} if isinstance(reason, str) and reason else {}


class OffenseGate:
    """A single decision's priority check, shared across both down checks.

    The camera stays on the main loop. Input callbacks may veto an edge,
    but never advance the axis, synthesize a defense or consume a prompt.
    The original decision's deadline is absolute, even after a clean check.
    """
    def __init__(self, stamp, clock, recheck, valid=None):
        self.stamp, self.clock = stamp, clock
        self.checked = stamp
        self.recheck, self.valid = recheck, valid
        self.reason = ''

    def on_time(self):
        # Also safe on a charge worker. Never capture or touch the director.
        if not 0 <= self.clock() - self.stamp < combat_frame_limit('attack'):
            self.reason = self.reason or 'stale_frame'
        return not self.reason

    def allowed(self):
        if self.reason:
            return False
        if not self.on_time():
            self.reason = 'stale_frame'
        elif self.recheck and self.clock() - self.checked >= .016:
            if self.recheck():
                self.reason = 'new_frame'
            self.checked = self.clock()
        if not self.reason and ((self.valid and not self.valid()) or not self.on_time()):
            self.reason = 'stale_frame'
        return not self.reason


def attack_options(cfg, guard, stamp, clock, recheck, *, reacting=False,
                   waiting=False, retry=False):
    """Build a per-frame attack policy; never cache the recheck in settings.

    A left-down can follow a slow lock-on or activation. Re-sample just before
    it, using the same guard as the caller. The retained frame is consumed by
    the ordinary defense path on the next tick, never inside an input callback.
    """
    # Repeats can be delivered in either input mode. Do not put a left-down
    # between the first defense and its still-live retry opportunity.
    prompt = getattr(guard, 'prompt', '')
    latched = (prompt and cfg.get(prompt) and guard.details.get('decision') == 'latched'
               and guard.repeat_until > stamp)
    waiting = bool(not reacting and (waiting or latched or guard.pending and cfg.get('dodge')))
    options = dict(cfg, wait_repeat=waiting, recover_hold=retry)
    if not reacting and not waiting:
        gate = OffenseGate(stamp, clock, recheck)
        options['attack_recheck'] = lambda: not gate.allowed()
        options['attack_on_time'] = gate.on_time
    return options
