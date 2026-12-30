"""Recognize one downed teammate without inferring identity from an empty slot."""

from collections import deque

import cv2
import numpy as np

from rotation_trial import CENTERS, active_slot, read_portrait


_RADIUS = np.hypot(*np.ogrid[-26:27, -26:27])
_CORE = _RADIUS <= 14
_EDGE = (_RADIUS >= 18) & (_RADIUS <= 24)


def _image(img):
    return isinstance(img, np.ndarray) and img.shape == (720,1280,3) and img.dtype == np.uint8


def _crop(img, slot):
    x, y = CENTERS[slot - 1]
    return img[y-26:y+27, x-26:x+27]


def _downed(crop, references):
    # A pale backdrop, an ordinary cooldown and a low-HP red arc are not
    # sufficient. The image inside the arc must itself have gone greyscale.
    core = crop[_CORE]
    if (np.ptp(core, axis=1) < 10).mean() < .86 or core.std() < 12:
        return False
    b, g, r = crop[_EDGE].astype(np.int16).T
    if ((r > 80) & (r-b > 40) & (r-g > 25)).mean() < .09:
        return False
    grey = cv2.cvtColor(crop[9:44,9:44], cv2.COLOR_BGR2GRAY)
    return any(cv2.minMaxLoc(cv2.matchTemplate(grey, ref, cv2.TM_CCOEFF_NORMED))[1] >= .76
               for ref in references)


class PartyRecovery:
    """Cache tiny bench portraits for one verified lineup, in memory only."""
    def __init__(self):
        self.refs = {i: deque(maxlen=2) for i in range(1,5)}
        self.pending = None
        self.missing = None
        self.restoring = None

    def full(self, img, now):
        self.pending = None
        if not _image(img):
            return
        if self.missing:
            if self.restoring is None or not 0 < now-self.restoring <= .40:
                self.restoring = now
                return
            self.missing = self.restoring = None
        active = active_slot(img)
        if active:
            for i, group in self.refs.items():
                if i != active:
                    crop = _crop(img, i)[13:40,13:40]
                    group.append(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))

    def partial(self, img, now, roster):
        """Require two separated samples and recheck the three other IDs."""
        self.restoring = None
        prev, self.pending = self.pending, None
        if not _image(img) or not roster:
            return False
        missing = [i for i, refs in self.refs.items() if refs and _downed(_crop(img, i), refs)]
        if len(missing) != 1:
            return False
        slot = missing[0]
        if self.missing and slot != self.missing:
            return False
        if any(read_portrait(img, i) != rid for i, rid in enumerate(roster, 1) if i != slot):
            return False
        if not active_slot(img, unavailable=slot):
            return False
        if self.missing != slot:
            if not prev or prev[0] != slot or not .04 <= now-prev[1] <= .40:
                self.pending = slot, now
                return False
            self.missing = slot
        return True
