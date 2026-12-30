"""Read character-specific gauges only from a verified 1280x720 battle HUD."""
import cv2
import numpy as np

from resource_slots import slot_names, slot_ready
from resource_marks import heavy_round, magazine_rounds, track_visible

# 15012 needs 25 units out of 80 in the normal stance. Round up when
# comparing with an integer percentage, so that 31 percent cannot authorize it.
FIRE_MIN_PERCENT=(25*100+80-1)//80

# The reactor meter is the disc between the four portraits. Its centre is the
# centroid of the portrait slots, so it stays put whatever the party order is.
PORTRAIT_CENTRES=((130,534),(78,606),(149,659),(196,589))
REACTOR_CENTRE=(round(sum(x for x,_ in PORTRAIT_CENTRES)/4),
                round(sum(y for _,y in PORTRAIT_CENTRES)/4))
# Measured inside the gold rim so the rim and its glow cannot count as fill.
REACTOR_RADIUS=.039      # 28 px at 720p
# Calibrated on empty / half / full captures: the gold share reads 0, 56, 99.
REACTOR_SAT=40
REACTOR_EMPTY=18         # below this the disc is empty
REACTOR_FULL=92          # above this the disc is full, with its extra glow


# All callers normalize to the 720p HUD. Sample only the 2,477 pixels in
# the disc, never allocate or convert a whole extra frame in a combat tick.
_R=REACTOR_RADIUS*720
_DISTANCE=np.arange(-int(_R),int(_R)+1)
_RY,_RX=np.nonzero(np.hypot(_DISTANCE[:,None],_DISTANCE)<=_R)
_RY+=REACTOR_CENTRE[1]-int(_R)
_RX+=REACTOR_CENTRE[0]-int(_R)


def reactor(img):
    """Approximate percent fill and a full flag for the reactor meter.

    Each character keeps its own charge and the HUD shows only the one on
    field, so this reads whoever is active. The value is deliberately rough:
    the charge surface is uneven and the full glow clips it. A frame that
    cannot be measured returns None rather than a guess.
    """
    if not _hud(img):
        return None
    hsv=cv2.cvtColor(img[_RY,_RX].reshape(1,-1,3),cv2.COLOR_BGR2HSV)
    # A covered or solid frame cannot establish either empty or full.
    if np.ptp(hsv[0,:,2])<8:return None
    sat=hsv[0,:,1]
    gold=float((sat>=REACTOR_SAT).mean())
    if gold<=REACTOR_EMPTY/100:
        return 0,False
    percent=min(100,round(100*gold))
    return percent,percent>=REACTOR_FULL


def reactor_level(img):
    """'full', 'empty' or 'partial', or None when the meter cannot be read.

    ``reactor`` returns a full flag, but half and empty both read as not full.
    A script that branches on ``empty`` needs the three states kept apart.
    """
    return reactor_state(reactor(img))


def reactor_state(reading):
    if reading is None:
        return None
    percent,full=reading
    if full:
        return 'full'
    return 'empty' if percent<=REACTOR_EMPTY else 'partial'


def _hud(img):
    return isinstance(img, np.ndarray) and img.shape == (720, 1280, 3) and img.dtype == np.uint8


def _prefix(lit, tolerance=5):
    """A bar fills from one end. Reject effects or disconnected highlights."""
    n = int(lit.sum())
    if len(lit) == 0 or np.count_nonzero(~lit[:n]) > tolerance:
        return None
    return round(100*n / len(lit))


def gauge(img, rid):
    """Percent fill and a lit centre sword. Missing evidence is not zero."""
    if not _hud(img):
        return None
    sword = False
    if rid == '1501':
        # The gold bar sits above HP. The central sword lights on the last stack.
        b, g, r = img[650:654, 566:747].mean(axis=0).T
        blue, green, red = img[648:650, 567:740].mean(axis=0).T
        rim = (red > 130) & (red-blue > 55) & (red-green > 22)
        if rim.mean() < .65:
            return None
        lit = (g > 145) & (r > 190) & (r - b > 50)
        blade = img[619:637, 644:649]
        sword = bool(((blade[:, :, 1] > 170) & (blade[:, :, 2] > 210)
                      & (blade[:, :, 0] < 160)).mean() > .60)
    elif rid == '1502':
        # A silver edge under the blue shield. A similarly bright red or
        # purple gauge from the preceding character cannot prove an empty bar.
        b, g, r = img[654:658, 554:738].mean(axis=0).T
        blue, green, red = img[659, 559:736].astype(np.int16).T
        silver = (blue > 92) & (blue >= red-12) & (green > 85) & (blue-green < 32)
        if silver.mean() < .63 or (r > b+14).mean() > .25:
            return None
        lit = (b > 137) & (g > 113) & (b - r > 13)
        # On character entry the shield briefly paints a full grey strip
        # before its actual blue fill. Never use that flash as a spend baseline.
        if lit.mean() > .75 and (b-r)[lit].mean() < 40:
            return None
    else:
        return None
    if ((b > 245) & (r > 245)).mean() > .95 or np.ptp(img[646:662, 559:735, 1]) < 12:
        return None
    value = _prefix(lit, 7)
    return None if value is None else (value, sword)


# Both detective variants have six bullets and 100 gravity units. Read the
# marks and the fill separately so one obscured bar never zeros the other.
DETECTIVES = ('1001', '1002')


def _gravity_track(img):
    # The purple stroke runs along the bottom and the fill sits just above it.
    b, g, r = img[659, 541:738].astype(np.int16).T
    blue_edge = (b > 52) & (b-g > 12) & (b-r > 9)
    if blue_edge.mean() < .66:
        # The full-state pulse washes the bottom border white. It must
        # still have an unbroken purple top rail, a white fill along its
        # entire length, and the six signed cartridge marks above it.
        rail = img[651:654, 541:738].mean(axis=0)
        bright = img[654:658, 533:747].min(axis=2).mean(axis=0)
        if (np.min(bright) < 170 or np.mean(bright) < 210
                or (rail[:, 0]-rail[:, 1] > 32).mean() < .75
                or (rail[:, 0]-rail[:, 2] > 20).mean() < .80
                or magazine_rounds(img) is None):
            return False
    top = img[652:654, 541:738].mean(axis=0)
    return bool((top[:, 0] > top[:, 1]+8).mean() >= .6 and
                np.ptp(img[651:661, 541:738, 0]) > 22)


def bullets(img, rid):
    """Read the six diagonal marks. Empty requires a visible track."""
    if rid not in DETECTIVES or not _hud(img):
        return None
    return ammo_marks(img) if _gravity_track(img) else None


def ammo_marks(img):
    """Low-level mark count for a previously located detective HUD."""
    count = magazine_rounds(img)
    if count is not None:
        return round(100 * count / 6)
    pips = img[639:650, 533:605].min(axis=2) > 185
    marks = pips.reshape(11, 6, 12).sum(axis=(0, 2)) > 13
    if np.any(marks[1:] & ~marks[:-1]) or pips.mean() > .61:
        return None
    return round(100*int(marks.sum()) / 6)


def charge(img, rid):
    """Gravity below the bullets, including both ends of the actual track."""
    if rid not in DETECTIVES or not _hud(img):
        return None
    return gravity_fill(img) if _gravity_track(img) else None


def gravity_fill(img):
    strip = img[654:658, 533:747]
    lit = strip.min(axis=2).mean(axis=0) > 121
    if (strip[:, :, 2].mean(axis=0) > strip[:, :, 0].mean(axis=0)+25).mean() > .2:
        return None
    return _prefix(lit, 8)


def lance(img, rid):
    """Three cartridges. The dark-blue track is required even at zero."""
    if rid != '1509' or not _hud(img):
        return None
    band = img[639:654, 520:662]
    b, g, r = band.astype(np.int16).transpose(2, 0, 1)
    blue = (b > 102) & (b-r > 26) & (b-g > 6)
    if blue.mean() < .47 or np.ptp(img[637:657, 517:664, 0]) < 26:
        return None
    # Cartridges discharge from the left. During firing the second can
    # remain loaded while the first is already empty. Ignore the blue flare.
    core = cv2.cvtColor(band[7:14], cv2.COLOR_BGR2GRAY) > 199
    marks = [core[:, x:x+31].mean() >= .21 for x in (13, 57, 101)]
    return round(100*sum(marks)/3)


def rpm(img, rid):
    """Chainsaw speed (120 units). Keep the two fixed diamonds out of fill."""
    if rid != '1011' or not _hud(img):
        return None
    for x in (631, 691):
        diamond = img[648:663, x-2:x+3].min(axis=2)
        if (diamond.max(axis=1) > 150).sum() < 9:
            return None
    # Before reaching 40, the prefix is silver. After that it turns pink.
    track = img[654:658, 577:750].mean(axis=0)
    lit = (track[:, 2] > 142) & (track[:, 1] > 75)
    for x in (631-577, 691-577):
        lit[x-4:x+4] = lit[x-5] and lit[x+4]
    if np.ptp(img[647:664, 615:710, 1]) < 34:
        return None
    return _prefix(lit)


def _candy_track(img):
    # Orange borders on both sides of the horizontal meter. These remain
    # visible at zero, well away from the moving glow and the separate jar.
    b, g, r = img[(652, 659), 532:746].astype(np.int16).transpose(2, 0, 1)
    return bool(((r > 117) & (r-b > 38) & (r > g+15)).mean(axis=1).min() >= .66
                and np.ptp(img[649:662, 526:750, 1]) > 23)


def fluff(img, rid):
    """Jump stacks, in quarters. Ignore the travelling highlight between steps."""
    if rid != '1505' or not _hud(img) or not _candy_track(img):
        return None
    b, g, r = img[654:658, 528:749].mean(axis=0).T
    value = _prefix((r > 166) & (g > 81) & (r >= b))
    if value is None:
        return None
    step = round(value/25)*25
    return step if abs(value-step) <= 6 else None


def sugar(img, rid):
    """The candy jar fills vertically and independently of the jump stacks."""
    if rid != '1505' or not _hud(img) or not _candy_track(img):
        return None
    cap = img[645:653, 768:789].mean(axis=1)
    if not ((cap[:, 2] > 105) & (cap[:, 2] > cap[:, 0]+35)).any():
        return None
    b, g, r = img[654:677, 773:784].mean(axis=1).T
    return _prefix(((r > 143) & (g > 80) & (r > b+12))[::-1], 1)


def _fist_track(img):
    # The fist's two circular markers are to the right of the gold bar.
    # Both must be either dark holes or highlighted gold, never plain scenery.
    out = []
    for x in (716, 729):
        b, g, r = img[650:655, x-2:x+3].mean(axis=(0, 1))
        if r > 184 and g > 152 and r-b > 17:
            out.append(True)
        elif max(r, g, b) < 148:
            out.append(False)
        else:
            return None
    if out[1] and not out[0]:
        return None
    rim = img[644:649, 696:742].max(axis=2)
    if (rim > 148).mean() < .5 or np.ptp(img[645:664, 697:748, 0]) < 27:
        return None
    return sum(out)


def experience(img, rid):
    """Street experience (60 units)."""
    if rid != '1006' or not _hud(img) or _fist_track(img) is None:
        return None
    b, g, r = img[651:656, 540:705].mean(axis=0).T
    if ((b > r+15) | (g > r+16)).mean() > .12:
        return None
    lit = (r > 115) & (g > 92) & (r > b+29)
    # Sparks from the gold dots cross an otherwise dark track. Count only
    # the prefix before the first clear gap. A long second band is ambiguous.
    gaps = np.flatnonzero(~lit[:-2] & ~lit[1:-1] & ~lit[2:])
    if gaps.size:
        if lit[gaps[0]:].sum() > 8:
            return None
        lit[gaps[0]:] = False
    return _prefix(lit)


def instinct(img, rid):
    """Combat instinct, two separate dots."""
    if rid != '1006' or not _hud(img):
        return None
    count = _fist_track(img)
    return None if count is None else 50*count


SLOT_NAMES = {'ammo': bullets, 'charge': charge, 'lance': lance, 'heavy': heavy_round, 'gauge': gauge,
              'rpm': rpm, 'fluff': fluff, 'sugar': sugar,
              'experience': experience, 'instinct': instinct}


def slot_meter(img, rid=None, name=None):
    """Return one named reading, defaulting to the first bar. None is unknown."""
    names = slot_names(rid)
    if not names:
        return None
    if name is None:
        name = names[0]
    if name not in names or not track_visible(img, rid):
        return None
    reading = SLOT_NAMES[name](img, rid)
    return reading[0] if isinstance(reading, tuple) else reading


def reactor_full(img):
    """The full flag alone, or None when the meter cannot be read."""
    reading=reactor(img)
    return None if reading is None else reading[1]
