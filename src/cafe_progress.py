"""Visual progress for the seven Standard Service lessons, in 720p HUD space."""
from dataclasses import dataclass, replace
import re

import cv2
import numpy as np


@dataclass(frozen=True)
class Lesson:
    number: int
    name: str
    cost: int
    goal: int

    @property
    def y(self):
        return round(165 + (self.number - 1) * 640 / 9)


LESSONS = (
    Lesson(1, '入门指南', 4, 250),
    Lesson(2, '小杯、中杯、大杯？', 4, 350),
    Lesson(3, '奶与咖的交织', 6, 450),
    Lesson(4, '苦中亦有甜', 6, 550),
    Lesson(5, '大胆的新尝试', 15, 600),
    Lesson(6, '一点小小的挑战', 15, 750),
    Lesson(7, '理论与实践', 20, 1000),
)


@dataclass(frozen=True)
class Board:
    # An unknown or transitioning row invalidates the whole observation. Only
    # a positively identified grey card with a padlock counts as locked.
    stars: tuple[int | None, ...]
    bounds: tuple[tuple[int, int], ...]
    click_y: int | None = None

    @property
    def next_number(self):
        """Eight is the terminal state. A locked frontier cannot start a game."""
        return next((i for i, n in enumerate(self.stars, 1) if not n), len(LESSONS) + 1)

    @property
    def complete(self):
        return self.next_number > len(LESSONS)

    @property
    def target(self):
        if not self.complete and self.stars[self.next_number - 1] == 0:
            return LESSONS[self.next_number - 1]

    @property
    def point(self):
        if self.target:
            top, bottom = self.bounds[self.next_number - 1]
            return 152, self.click_y if self.click_y is not None else (top + bottom) // 2


def _cards(img):
    """Find the seven paper bands between the tabs and the bottom margin."""
    # This column is clear of both the padlock and the longer Chinese titles.
    paper = img[112:-56, 210:235, 1].mean(axis=1) > 78
    edges = np.flatnonzero(np.diff(np.r_[False, paper, False])) + 112
    rows = tuple((int(a), int(b)) for a,b in edges.reshape(-1,2) if b-a>=15)
    if len(rows)!=len(LESSONS):
        return None
    for i, (top, bottom) in enumerate(rows):
        if not 51 <= bottom-top <= 73:
            return None
        if i and not 2 <= top-rows[i-1][1] <= 18:
            return None
    return rows


def menu_view(hud, native=None, layout=None):
    """Read the actual cards before the viewport compresses the middle bands.

    Only the list and the details panel share this anchor. Keep the original
    top bar, account strip and Start button on the regular HUD mapping.
    """
    if layout is None or len(layout.logical) != 6:
        return hud, read_board(hud)
    scale = layout.width / 1280 if layout.vertical else layout.height / 720
    raw = cv2.resize(native, (round(layout.width/scale), round(layout.height/scale)),
                     interpolation=cv2.INTER_AREA)
    rows = _cards(raw)
    if not rows:
        return hud, None
    offset = min(raw.shape[0]-720, max(0, rows[0][0]-135))
    # Ignore subpixel differences in the selected border.
    if offset <= 3:
        offset = 0
    img = hud.copy()
    img[115:647, 28:726] = raw[115+offset:647+offset, 28:726]
    board = read_board(img)
    if layout.vertical and board and board.point:
        # Bridge.click applies the viewport transformation once at send time.
        y = (board.point[1] + offset) * scale
        logical = np.interp(y, layout.physical, layout.logical) / scale
        board = replace(board, click_y=round(logical))
    return img, board


def result_view(layout, native, hud):
    """Read the centre panel and the horizontal button group at native scale."""
    if layout.tall_hud:
        # Keep the bottom-anchored buttons and top-anchored title untouched.
        return layout.centered_regions(native, hud, ((320, 188, 966, 554),))
    h, w = hud.shape[:2]
    offset = (layout.width - w) // 2
    left, right = round(w * 285 / 1280), round(w * 995 / 1280)
    # Preserve the regular mapping of the corners, including the balance.
    result = hud.copy()
    start = round(h * 215 / 720)
    result[start:, left:right] = native[start:, left+offset:right+offset]
    return result


def read_board(img):
    """Read all cards, including the faint, unearned leaves under each title.

    The lock in the *details* panel is also visible on completed lessons.
    Only the locks on the individual cards carry progress information.
    """
    if img is None or img.shape != (720, 1280, 3):
        return None
    bounds = _cards(img)
    if bounds is None:
        return None
    rows = []
    for lesson, (top, bottom) in zip(LESSONS, bounds):
        if abs((top + bottom)//2 - lesson.y) > 7:
            return None
        card = cv2.resize(img[top:bottom, :308], (308, 60), interpolation=cv2.INTER_LINEAR)
        # Sample the paper below the title, clear of the leaf icons and seal.
        paper = card[34:52, 163:238].mean(axis=(0, 1))
        blue, green, red = paper
        if 55 <= green <= 144 and np.ptp(paper) < 23:
            keyhole = card[16:44, 270:296]
            if (keyhole.min(axis=2) > 178).sum() < 65:
                return None
            rows.append(None)
            continue
        if not (green >= 166 and red - blue > 15) or None in rows:
            return None
        count = imprints = 0
        for x in (65, 88, 112):
            patch = card[35:54, x-9:x+9, 1]
            ink = int((patch < green * .48).sum())
            if ink >= 45:
                count += 1
            elif ink > 14:
                return None
            elif (patch < green * .94).sum() >= 12:
                imprints += 1
        # Bare paper while the icons are loading is not an unpassed lesson.
        if not count and imprints < 2:
            return None
        rows.append(count)
    if rows[0] is None:
        return None
    # Later unlocked lessons prove that earlier ones were passed. Disagreeing
    # leaves are usually a fading list, not a reason to start from level one.
    if any(n == 0 and following is not None for n, following in zip(rows, rows[1:])):
        return None
    return Board(tuple(rows), bounds)


def _titles(reader, img, box):
    left, top, right, bottom = box
    for text, x, y in reader.words(img, *box, .78, 2):
        if not (left <= x < right and top <= y < bottom):
            continue
        name = re.sub(r'[\s、,，?？。·]', '', text)
        for lesson in LESSONS:
            if name == re.sub(r'[、？]', '', lesson.name) or (
                    lesson.number == 5 and name == '大胆新尝试'):
                yield lesson


def listed(reader, img, lesson, board):
    top, bottom = board.bounds[lesson.number - 1]
    box = (38, top, 263, (top + bottom)//2 + 5)
    return list(_titles(reader, img, box)) == [lesson]


def selected(reader, img, lesson):
    """Require the live title, never trust the last click or a saved index."""
    if list(_titles(reader, img, (350, 133, 707, 200))) != [lesson]:
        return False
    # An observed objective conflicts with a stale title during transitions.
    # Not all OCR backends read punctuation or the first line reliably.
    for text, x, y in reader.words(img, 370, 292, 706, 324, .80, 2):
        if 370 <= x < 706 and 292 <= y < 324:
            match = re.search(r'达到([0-9,，]+)营收', text)
            if match and re.sub('[,，]', '', match[1]) != str(lesson.goal):
                return False
    return True


def tutorial_panel(gray):
    """Cheap screen test before reading an otherwise busy order screen."""
    from vine import guide_frame
    if not guide_frame(gray):
        return False
    # A single light button below the illustrated guide, with dark margins.
    footer = gray[575:702:3, 560:720:3]
    return ((footer > 155).mean(axis=1) > .78).sum() >= 4 and (
        gray[575:702:3, 388:490:3] > 155).mean() < .32


def tutorial_view(layout, native, hud):
    """A tutorial floats over the HUD and is centred on both axes."""
    h, w = hud.shape[:2]
    dx, dy = (layout.width - w) // 2, (layout.height - h) // 2
    center = native[dy:dy+h, dx:dx+w]
    # Look for the button first. Avoid resizing every full frame during brewing.
    button = center[round(h*575/720):round(h*702/720):3,
                    round(w*560/1280):round(w*720/1280):3, 1]
    if ((button > 145).mean(axis=1) > .70).sum() < 3:
        return hud
    from viewport import task_frame
    if not tutorial_panel(cv2.cvtColor(task_frame(center), cv2.COLOR_BGR2GRAY)):
        return hud
    result = hud.copy()
    left, right = round(w * .25), round(w * .75)
    result[:, left:right] = center[:, left:right]
    return result


def tutorial(reader, img):
    """Match only the two Coffeehouse lessons, never a generic OK dialog."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if not tutorial_panel(gray):
        return None
    titles = reader.words(img, 355, 85, 700, 188, .83, 2)
    if len(titles) != 1:
        return None
    title, x, y = titles[0]
    if not (385 <= x <= 560 and 100 <= y <= 175):
        return None
    title = re.sub(r'[\s·—－-]', '', title)
    if title == '咖啡工坊日常营业':
        kind, required = 'service', ('订单', '配料', '咖啡')
    elif title in ('特殊小游戏', '咖啡工坊特殊小游戏'):
        kind, required = 'minigame', ('限时', '操作', '营收')
    else:
        return None
    body = ''.join(t for t, _, _ in reader.words(img, 353, 437, 925, 565, .80, 1.65))
    if not all(k in body for k in required) or any(k in body for k in (
            '领取', '购买', '支付', '花费', '消耗', '放弃', '退出', '是否')):
        return None
    labels = reader.words(img, 390, 563, 890, 706, .83, 2)
    if len(labels) != 1:
        return None
    text, x, y = labels[0]
    if (text == '确定' and 628 <= x <= 652 and 586 <= y <= 688
            and (gray[y-12:y+13, x-77:x+77] > 155).mean() >= .75):
        return kind, (x, y)


def skip_button(reader, img):
    """The first-clear offer has Skip / Claim instead of three buttons."""
    words = reader.words(img, 359, 633, 582, 687, .82, 2.5)
    points = [(x, y) for text, x, y in words
              if text in ('跳过', '跳过并退出') and 430 <= x <= 510 and 648 <= y <= 671]
    return points[0] if len(points) == 1 else None


def receipt_amount(reader, img):
    """First-clear crystals can move the coin item right by 1–3 half slots."""
    values = []
    for text, x, y in reader.words(img, 430, 384, 853, 420, .84, 3):
        if not (430 <= x <= 850 and 390 <= y <= 413):
            continue
        if text in ('10', '20'):
            continue
        if not re.fullmatch('[1-9][0-9]{3,5}', text) or not any(
                abs(x - center) <= 15 for center in (640, 688, 736, 784)):
            return ''
        values.append(text)
    return values[0] if len(values) == 1 else ''
