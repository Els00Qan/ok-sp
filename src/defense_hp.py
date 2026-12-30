"""Read the player's health bar after defense. Never authorize or retry input."""
from dataclasses import dataclass
import math

import cv2
import numpy as np

from combat import ANCHORS
from rotation_trial import active_slot, read_portrait


# The numeric HP text covers the middle of the bar. Reject a boundary
# hidden there instead of interpolating the fill through the numbers.
_SIDES = np.r_[8:83, 157:233]


def _bar_colors(img):
    """Validate the numeric overlay, frame and outline before reading either side."""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    patch = img[660:682, 516:764]
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(
        gray[:, :50], ANCHORS['hp'], cv2.TM_CCOEFF_NORMED))
    if score < .68 or gray[y+4:y+13, x+92:x+148].std() < 34:
        return None
    # Require a continuous decorated border on both sides. A dark rectangle
    # pasted over the tail must not be read as a shorter bar.
    sides = x + _SIDES
    rim = gray[y:y+16, sides].astype(np.int16)
    border = (rim[4]-rim[3] > 12) & (rim[13]-rim[14] > 12)
    if border.mean() < .90:
        return None
    return patch[y+6:y+12, sides].mean(axis=0), border


def _red_trail(img):
    """Optional context only. A trail does not identify the cause of a hit."""
    region = _bar_colors(img)
    if region is None:
        return False
    colors, border = region
    b, g, r = colors.T
    red = np.flatnonzero((r >= 145) & (r-g >= 48) & (r-b >= 48) & (np.abs(g-b) <= 28))
    if not 3 <= len(red) <= 56:
        return False
    i, j = red[0], red[-1]
    # Only accept a single run on the visible right side with an intact
    # white prefix and a dark suffix. Allow one blended pixel on each side.
    if _SIDES[i] < 163 or _SIDES[j]-_SIDES[i]+1 != len(red) or border[i:j+1].mean() < .75:
        return False
    left, right = colors[:i-1], colors[j+2:]
    if np.any(np.ptp(left, axis=1) > 44) or np.any(left.mean(axis=1) < 188):
        return False
    if len(right) and (np.any(np.ptp(right, axis=1) > 44) or np.any(right.mean(axis=1) > 150)):
        return False
    return True


def estimate_hp(img):
    """Estimate the visible white fill at 720p, in percent. Unknown is None."""
    region = _bar_colors(img)
    if region is None:
        return None
    colors, border = region
    level = colors.mean(axis=1)
    # Reject shields, coloured damage trails and other overlays. A transition
    # may have one blended column. A split or reversed fill is not a reading.
    if np.count_nonzero(np.ptp(colors, axis=1) > 44) > 1:
        return None
    if np.count_nonzero((level > 150) & (level < 188)) > 1:
        return None
    bright = level >= 170
    if not bright[0] or np.any(bright[1:] & ~bright[:-1]):
        return None
    if bright[-1]:
        return 100
    edge = int(np.argmax(~bright))
    if _SIDES[edge] - _SIDES[edge-1] != 1 or border[edge:].mean() < .85:
        return None
    return round(100 * (int(_SIDES[edge]) - 4) / 232)


@dataclass
class _Sample:
    warning_id: int
    slot: int = None
    role: str = None
    before: int = None
    invalid: str = ''
    previous: int = None
    previous_at: float = None
    rose: bool = False
    fell: bool = False
    red_tail: str = ''

    def obscured(self, img, before):
        self.invalid = 'bar_unknown'
        if _red_trail(img):
            self.red_tail = 'before' if before else 'after'

    def track(self, value):
        # Healing or a temporary overlay can mask damage. A reversal during
        # the same observation cannot be attributed to this defense.
        if self.previous is not None:
            self.rose |= value - self.previous >= 3
            self.fell |= self.previous - value >= 3
        self.rose |= value - self.before >= 3
        self.fell |= self.before - value >= 3
        if self.rose and self.fell:
            self.invalid = 'mixed'

    def read(self, img, *, initial=False, before=False):
        if self.invalid:
            return None
        slot = active_slot(img)
        if not slot:
            self.invalid = 'slot_unknown'
        elif not initial and slot != self.slot:
            self.invalid = 'switched'
        else:
            role = read_portrait(img, slot)
            if not role:
                self.invalid = 'role_unknown'
            elif not initial and role != self.role:
                self.invalid = 'switched'
            else:
                self.slot, self.role = slot, role
                value = estimate_hp(img)
                if value is not None:
                    if initial:
                        self.before = value
                    else:
                        self.track(value)
                    return value
                self.obscured(img, initial or before)
        return None


class DefenseHP:
    """One before/after comparison per warning, independent of QTE retries."""
    def __init__(self, journal):
        self.journal = journal
        self.waiting = self.after = self.action = None

    def pause(self, reason='interrupted'):
        self.waiting = self.action = None
        if self.after:
            self._finish(reason)

    def observe(self, img, stamp, evidence):
        event = evidence or {}
        number = event.get('warning_id')
        decision = event.get('decision')
        if self.action and self.waiting and self.action['warning_id'] == self.waiting.warning_id:
            # The role filter or a time gate refused the prior decision.
            self.waiting = None
        self.action = None
        if decision == 'ray_cancelled' or event.get('replaces'):
            self.waiting = None
        if number and decision in ('first', 'ray'):
            # Until delivery is known the original frame stays with the
            # caller. No portrait matching or extra capture on the input path.
            self.action = event
            return
        if number and decision == 'ray_pending':
            self.waiting = _Sample(number)
            self.waiting.read(img, initial=True)
        elif self.waiting and not self.waiting.invalid:
            self._check_slot(self.waiting, img, before=True)
        if not self.after:
            return
        sample = self.after
        sent = self.fields['sent_at']
        if sent is None:
            self._finish('time_unknown', stamp)
            return
        age = stamp - sent
        if not 0 < age <= .80:
            self._finish('expired', stamp)
            return
        if age < .14 or (sample.previous_at is not None and stamp-sample.previous_at < .055):
            self._check_slot(sample, img)
        else:
            value = sample.read(img)
            if value is not None and not sample.invalid:
                # Use two distinct, stable readings, including one at least
                # 350 ms after the first press. A single flash is insufficient.
                if age >= .35 and sample.previous is not None and abs(value-sample.previous) <= 1:
                    self._finish('measured', stamp, value)
                    return
                sample.previous, sample.previous_at = value, stamp
        if sample.invalid:
            self._finish(sample.invalid, stamp)

    @staticmethod
    def _check_slot(sample, img, *, before=False):
        if sample.invalid:
            return
        slot = active_slot(img)
        if not slot or slot != sample.slot:
            sample.invalid = 'switched' if slot else 'slot_unknown'
        else:
            value = estimate_hp(img)
            if value is None:
                sample.obscured(img, before)
            else:
                sample.track(value)

    def dispatched(self, row, stamp, sent_at, frame):
        event, self.action = self.action, None
        if not event or event.get('move') != row['move']:
            return
        number = event['warning_id']
        sample = None
        if self.waiting and self.waiting.warning_id == number:
            sample, self.waiting = self.waiting, None
        if row['result'] != 'sent':
            return
        if self.waiting:
            self.waiting.invalid = 'overlap'
        if self.after:
            # Two inputs sharing the same observation window cannot each
            # be credited with a change. Start again from the new warning.
            self._finish('overlap')
        seen = event.get('seen_at', stamp)
        if sample is None:
            sample = _Sample(number)
            if seen != stamp:
                sample.invalid = 'baseline_missing'
            else:
                sample.read(frame, initial=True)
        else:
            # Never rebase an armed red cue on the later dispatch frame.
            sample.read(frame, before=True)
        if (not isinstance(sent_at, (float, int)) or isinstance(sent_at, bool)
                or not math.isfinite(sent_at) or sent_at < stamp):
            sent_at = None
        self.after = sample
        self.fields = dict(warning_id=number, source=event.get('source'), move=row['move'],
                           input_seq=row['seq'], background=row['background'], slot=sample.slot,
                           seen_at=seen, decided_at=event.get('decided_at'), sent_at=sent_at,
                           hp_before=sample.before)

    def _finish(self, reason, stamp=None, value=None):
        sample, self.after = self.after, None
        sent = self.fields['sent_at']
        elapsed = round(1000 * (stamp-sent)) if stamp is not None and sent is not None and stamp >= sent else None
        direction = 'unknown'
        if reason == 'measured':
            delta = value - sample.before
            direction = 'down' if delta <= -3 else 'up' if delta >= 3 else 'steady'
        if sample.red_tail and reason == 'bar_unknown':
            self.fields['hp_red_tail'] = sample.red_tail
        self.journal.add('defense_hp', **self.fields, observed_at=stamp, elapsed_ms=elapsed,
                         hp_after=value, direction=direction, reason=reason,
                         injury='possible' if direction == 'down' else 'unknown')
