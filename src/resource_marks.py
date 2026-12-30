"""Verify the meter's own frame before interpreting any fill level."""
from functools import lru_cache
from zipfile import BadZipFile

import cv2
import numpy as np

from project_paths import ASSETS


# Small static landmarks, normalized to 720p. The portrait and meters are
# animated independently, so the active portrait alone cannot identify a bar.
BOUNDS = {
    '1001': (525, 637, 610, 661),
    '1006': (698, 642, 759, 663),
    '1011': (508, 630, 573, 664),
    '1501': (515, 642, 575, 664),
    '1502': (521, 643, 559, 665),
    '1505': (748, 642, 794, 667),
    '1509': (518, 638, 650, 658),
    '1509_loaded': (662, 626, 763, 664),
    '1509_empty': (662, 626, 763, 664),
}


def edges(img, rid):
    x, y, right, bottom = BOUNDS[rid]
    crop = img[y-4:bottom+4, x-4:right+4]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # Suppress illumination changes and bright or dark scenery behind the HUD.
    high = gray.astype(np.int16) - cv2.GaussianBlur(gray, (7,7), 1.5)
    return np.clip(high, -64, 64).astype(np.int8)


@lru_cache(maxsize=1)
def _marks():
    try:
        with np.load(ASSETS/'silver_resource_marks.npz', allow_pickle=False) as src:
            result = {}
            for rid, (x, y, right, bottom) in BOUNDS.items():
                if rid not in src.files:
                    continue
                group = src[rid]
                if (group.dtype == np.int8 and group.ndim == 3
                        and group.shape[1:] == (bottom-y, right-x)):
                    result[rid] = tuple(t.astype(np.float32) for t in group if int(t.max()) - int(t.min()) > 8)
            return result
    except (OSError, ValueError, BadZipFile, EOFError):
        return {}


def _match(img, rid):
    if rid == '1002':
        rid = '1001'
    if not isinstance(img,np.ndarray) or img.shape != (720,1280,3) or img.dtype != np.uint8:
        return 0.
    group = _marks().get(rid)
    if not group:
        return 0.
    patch = edges(img, rid)[3:-3,3:-3].astype(np.float32)
    if np.ptp(patch) < 15:
        return 0.
    return max(cv2.minMaxLoc(cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED))[1]
               for ref in group)


def magazine_rounds(img):
    """Return 1..6 only when every slanted glyph has a consistent polarity.

    On pale ground the spent slots are dark slashes, not blank pixels.
    Require a contiguous bright prefix and the *opposite* silhouette in
    every trailing slot. Glare or a missing tip is not a spent cartridge.
    The caller must still verify the separate gravity track.
    """
    if not isinstance(img, np.ndarray) or img.shape != (720,1280,3) or img.dtype != np.uint8:
        return None
    marks = img[639:649,533:605].min(axis=2).reshape(10,6,12)
    tip = marks[1:4,:,8:11].mean((0,2))
    left = marks[:4,:,:3].mean((0,2))
    right = marks[7:,:,9:12].mean((0,2))
    tail = marks[6:9,:,3:6].mean((0,2))
    lit = (tip >= 226) & (tip-left >= 18) & (tip-right >= 18) & (tail >= 178)
    if lit.all():
        return 6 if np.count_nonzero(tail-right >= 8) >= 5 else None
    n = int(lit.sum())
    if not n or not lit[:n].all() or (tail[:n]-right[:n] < 8).any():
        return None
    spent = ((tip <= 88) & (tail <= 120) & (left-tip >= 35)
             & (right-tip >= 35) & (right-tail >= 18))
    return n if spent[n:].all() else None


def cannon_sight(img):
    """Tinsley's gun HUD has a cyan pair of horizontal rules around the next round."""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return False
    b, g, r = img[282:355, 748:932].astype(np.int16).transpose(2, 0, 1)
    cyan = (b > 130) & (g > 110) & (b-r > 6) & (b >= g)
    line = cyan[2:-2] & (g[2:-2]-np.minimum(g[4:], g[:-4]) > 22)
    ys = np.flatnonzero(line.sum(axis=1) >= 65)
    for i, top in enumerate(ys):
        for bottom in ys[i+1:]:
            if bottom-top > 26:
                break
            if bottom-top < 17 or np.count_nonzero(line[top] & line[bottom]) < 46:
                continue
            mid = cyan[top+5:bottom-1, 42:142]
            white = g[top+5:bottom-1, 42:142] > 153
            if np.count_nonzero(mid & white) >= 95:
                return True
    return False


def joint_delivery(img):
    """100 for Susan's pink centre, 0 for a recognisable unlit crest.

    Both full wings and an ordinary skill can flash white. Read the dark
    chevron around the white diamond and the halo on BOTH cheeks instead.
    The transition frame with neither silhouette has no usable reading.
    """
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    roi = img[627:647, 626:653].astype(np.int16)
    light = roi.min(axis=2)
    core = light[15:18, 12:15].mean()
    tip = light[10:13, 13:14].mean()
    cheeks = max(light[14:17, 9:11].mean(), light[14:17, 16:18].mean())
    if core < 145 or tip > 130 or core-max(cheeks, tip) < 65:
        return None
    blue, green, red = roi.transpose(2, 0, 1)
    pink = (blue > 175) & (red > 150) & (np.minimum(blue, red)-green > 16)
    both = min(pink[4:17, 3:11].mean(), pink[4:17, 16:24].mean())
    if both >= .22 and core >= 185:
        return 100
    if pink.mean() < .08 and light[4:10, 12:14].mean() < 120:
        return 0
    return None


def delivery_wings(img):
    """Verify Susan's dual illuminated wings and dark central needle at 720p."""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return False
    crest = img[629:649, 546:733].min(axis=2)
    needle = crest[:12, 92:95].mean()
    if needle > 112 or min(crest[:12, 80:88].mean(), crest[:12, 99:107].mean()) < needle+30:
        return False
    for wing in (crest[10:, :81], crest[10:, -81:]):
        if wing.max(axis=0).mean() < 207 or np.count_nonzero(wing >= 205) < 85:
            return False
    return True


def delivery_ready(img):
    """Susan's charged skill replaces E with a wider, three-pronged crest.

    At 720p two illuminated wings flank a dark needle above the delivery
    track. The track itself can flash white on *either* short cast. Never
    use that bar, a button rim or the colour of the floor as a second wing.
    """
    if not delivery_wings(img):
        return False
    # The central point reaches above the short glyph. The other two
    # tips are much farther apart. Require contrast inside the same button.
    glyph = img[574:599, 1189:1216].min(axis=2)
    field = max(glyph[1:6, 6:9].mean(), glyph[1:6, 19:22].mean())
    tips = (glyph[3:8, 12:15], glyph[14:19, :3], glyph[14:19, -3:])
    return all(tip.mean() >= max(154, field+32) and tip.max() >= 204 for tip in tips)


def full_magazine(img):
    return magazine_rounds(img) == 6


def track_visible(img, rid):
    threshold = .38 if rid == '1505' else .44
    return (_match(img, rid) >= threshold or
            rid in ('1001', '1002') and magazine_rounds(img) is not None)


# Cynthia's rotating prompt. 4° samples leave room for a white needle over
# the arc. Examine *both* sides of it, so its own glow cannot pass as gold.
_ANGLES = np.arange(90) * (np.pi/45.)
_RADII = np.arange(37, 62)[:, None]
_DIAL_X = np.rint(799.5 + _RADII*np.cos(_ANGLES)).astype(np.intp)
_DIAL_Y = np.rint(344.5 + _RADII*np.sin(_ANGLES)).astype(np.intp)


def bounce_prompt(img, *, full=False):
    """None if no dial, False if not safely inside the arc, True for a tap."""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    # Require the prompt's keycap and central gold pivot. A fire effect
    # or enemy warning may cover most of the rim with the same colours.
    cap = np.count_nonzero(img[417:433, 792:808].max(axis=2) < 96)
    if not 90 <= cap <= 225:
        return None
    b, g, r = img[338:352, 793:807].astype(np.int16).transpose(2, 0, 1)
    if not 24 <= np.count_nonzero((r > 187) & (g > 167) & (g-b > 42)) <= (170 if full else 115):
        return None
    b, g, r = img[_DIAL_Y, _DIAL_X].astype(np.int16).transpose(2, 0, 1)
    rim = (r-b > 27) & (r-g > 24) & (r > 109)
    if rim[9:13].mean() < .74 or rim[19:24].mean() < .6:
        return None
    gold = ((r > 214) & (g > 171) & (g-b > 30))[12:18].sum(0) >= 3
    # A full fluff bar replaces the small arc with a bright gold circle.
    # An ordinary impact can flash gold as well. Never pool the two masks.
    if not (gold.sum() >= 80 if full else 9 <= gold.sum() <= 39):
        return None
    white = ((b > 169) & (g > 212) & (r > 217)).sum(0)
    i = white.argmax()
    if white[i] < 17:
        return False
    # A white enemy health bar across the dial can mimic a second needle.
    if (np.roll(white, -int(i))[3:-2] >= 12).any():
        return False
    if full:
        return True
    arc = np.roll(gold, -int(i))
    return bool(arc[-6:-2].sum() >= 3 and arc[3:10].sum() >= 6)


def heavy_round(img, rid):
    """The extended spear tip indicates a stored heavy round after the third shot."""
    if rid != '1509':
        return None
    loaded, empty = _match(img, '1509_loaded'), _match(img, '1509_empty')
    if max(loaded, empty) < .43 or abs(loaded-empty) < .15:
        return None
    return 100 if loaded > empty else 0
