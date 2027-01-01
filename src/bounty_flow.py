"""Verified bounty investigation controls on the 1280 × 720 task frame.

A challenge banner can precede the button by several frames. Discovery leads
back to tracking. Only the separate completed order card finishes an order.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import cv2
import numpy as np
import vision
from daily_extras import _gift_page_redline, normalize_words


# Letter centre in each poster's upper left corner on a 1280 × 720 card wall.
# With the full-frame detector, the decorative letter is often part of the artwork.
POSTER_BADGES = ((262, 210), (583, 195), (874, 202))


def poster_rank(reader, img, index=None):
    """Read a board badge or the enlarged one in the confirmed detail panel."""
    ocr = getattr(getattr(reader, 'ocr', None), 'ocr', None)
    if (not callable(ocr) or not isinstance(img, np.ndarray)
            or img.shape != (720, 1280, 3) or img.dtype != np.uint8):
        return ''
    if index is None:
        x, y = 286, 197
        windows = ((42, 59), (45, 62))
    elif 0 <= index < len(POSTER_BADGES):
        x, y = POSTER_BADGES[index]
        windows = ((40, 54), (41, 62))
    else:
        return ''
    result = ''
    for dx, dy in windows:
        patch = np.ascontiguousarray(img[y-dy:y+dy, x-dx:x+dx])
        groups = ocr(patch, det=False, cls=False)
        if not groups or not groups[0] or len(groups[0]) != 1:
            return ''
        text, confidence = groups[0][0]
        letter = text.strip().upper()
        if not (confidence >= .90 and re.fullmatch('[SABCD]', letter)):
            return ''
        if result and letter != result:
            return ''
        result = letter
    return result


@dataclass(frozen=True)
class Cue:
    kind: str
    point: tuple[int, int] | None = None


WAIT = Cue('wait')
_DISCOVERY = re.compile(r'^(?:悬赏[目日]标已发[现現]|追踪结论已归纳)$')
_COMPLETED = re.compile(r'^悬赏[目日]标已达成$')
_TALK = re.compile(r'^(?:对话|交谈|搭话|询问|谈话|愁眉苦脸的警员|与[\u4e00-\u9fff·]{2,12}对话|talk)$', re.I)
_RISK = re.compile(r'放弃|确认领取|领取奖励|扣款|消耗|花费|重置|购买|支付|付费|前往充值|消費|使用道具')
LABELS = {'talk': '到达悬赏目标，按交互键对话', 'skip': '点击右上角跳过对话',
          'summary': '跳过剧情梗概', 'confirm': '确认跳过对话', 'observe': '结束观察',
          'step': '已发现目标，点击「前往」继续追踪', 'done': '目标已达成，查看其他悬赏'}


def _pixels(img):
    return getattr(img, 'ndim', None) == 3 and img.shape[:2] == (720, 1280)


def _result_label(rows):
    # A lower toast also says “已达成”. It is not a clickable result.
    fragments = sorted((x, y, t) for t, x, y in rows if 435 <= x <= 845 and 174 <= y <= 244)
    labels = [t for _, _, t in fragments]
    if 1 < len(fragments) <= 4 and max(y for _, y, _ in fragments)-min(y for _, y, _ in fragments) <= 12:
        labels.append(''.join(labels))
    step = any(_DISCOVERY.fullmatch(t) for t in labels)
    done = any(_COMPLETED.fullmatch(t) for t in labels)
    if step != done:
        return 'step' if step else 'done'
    return ''


def result(rows, img=None, reader=None):
    """No fallback click on a header, toast, campaign progress or a bare 前往."""
    kind = _result_label(rows)
    success = any(t in ('挑战成功', '挑战成坊') and 520 < x < 760 and 127 <= y <= 184 for t, x, y in rows)
    notice = any((_DISCOVERY.fullmatch(t) or _COMPLETED.fullmatch(t))
                 and 455 <= x <= 825 and 166 <= y <= 490 for t, x, y in rows)
    footer = any((t == '前往' and abs(x-640) < 70 or t == '查看其他悬赏' and abs(x-808) < 95)
                 and 625 <= y <= 690 for t, x, y in rows)
    if not (kind or success or notice or footer):
        return None
    if _RISK.search(''.join(t for t, _, _ in rows)) or any(
            t in ('取消', '确认', '确定', '挑战失败', '复苏') for t, _, _ in rows):
        return WAIT
    can_crop = _pixels(img) and reader is not None
    if not kind and can_crop:
        kind = _result_label(reader.words(img, 432, 131, 850, 243, .78, 1.6))
    if not kind and footer and notice:
        # On some layouts the completed notice is lower. A matching
        # on-screen button is still mandatory.
        if any(_COMPLETED.fullmatch(t) and 455 <= x <= 825 and 400 <= y <= 490 for t, x, y in rows):
            kind = 'done'
    if not kind:
        return WAIT if success or notice else None

    bottom = [t for t, x, y in rows if 320 <= x < 995 and 628 <= y <= 686]
    if (kind == 'step' and ('查看其他悬赏' in bottom or '返回' in bottom)
            or kind == 'done' and '前往' in bottom):
        return WAIT

    def button(words):
        controls = [(t, x, y) for t, x, y in words if 320 <= x < 995 and 628 <= y <= 686]
        if kind == 'step':
            hits = [(x, y) for t, x, y in controls if t == '前往' and abs(x-640) < 66]
            # The cursor can occlude the last glyph. Only tolerate the
            # observed OCR variant on a fully rendered single-button card.
            if not hits and _pixels(img) and success and len(controls) == 1:
                hits = [(x, y) for t, x, y in controls
                        if t == '前径' and abs(x-640) <= 12 and abs(y-658) <= 6]
            if any(t in ('返回', '查看其他悬赏') for t, _, _ in controls):
                return None
        else:
            hits = [(x, y) for t, x, y in controls if t == '查看其他悬赏' and abs(x-808) < 90]
            if any(t == '前往' for t, _, _ in controls):
                return None
        return hits[0] if len(hits) == 1 else None

    point = button(rows)
    if not point and can_crop and not footer:
        point = button(reader.words(img, 318, 616, 998, 700, .80, 1.7))
    if not point and kind == 'step' and can_crop and not footer:
        point = button(reader.words(img, 510, 627, 771, 692, .82, 2.5))
    if point and _pixels(img):
        # Text slides up from below even before the control becomes opaque.
        cx = 640 if kind == 'step' else 808
        text = img[649:669, cx-20:cx+20, 1]
        if abs(point[1]-658) > 10 or np.percentile(text, 96)-np.median(text) < 68:
            return WAIT
    return Cue(kind, point) if point else WAIT


def skip_icon(img):
    if getattr(img, 'ndim', None) != 3:
        return None
    # The play triangle is not the skip button. Match the two chevrons.
    a = vision.normalized(img)
    g = cv2.cvtColor(a[30:180, 2230:2540, :3], cv2.COLOR_BGR2GRAY)
    arrows, (sx, sy) = vision.match(g[:, 130:], 'arrows')
    pause, _ = vision.match(g[:, :140], 'pause')
    if arrows < .68 and (arrows < .55 or pause < .65):
        return None
    ah, aw = vision.ANCHORS['arrows'].shape
    return round((2360 + sx + aw//2)/2), round((30 + sy + ah//2)/2)


def _talk_badge(img, reader, rows):
    key = vision.interaction_label().upper()
    if not key:
        return False
    seen = [vision.keycap_text(t) for t, x, y in rows if abs(x-632) <= 12 and abs(y-375) <= 12]
    if seen:
        return seen == [key]
    if not _pixels(img):
        return False
    if key == 'F':
        crop = cv2.resize(cv2.cvtColor(img[346:405, 588:664], cv2.COLOR_BGR2GRAY), (152, 118))
        score, (dx, dy) = vision.match(crop, 'f')
        h, w = vision.ANCHORS['f'].shape
        if score > .76 and abs(588+(dx+w/2)/2-632) <= 12 and abs(346+(dy+h/2)/2-375) <= 12:
            return True
    return reader is not None and vision.interaction_badge(img, reader, rows)


def has_modal(rows):
    return any(t in ('确认', '确定', '取消', '确认跳过') for t, _, _ in rows)


def _options(rows):
    return [t for t, x, y in rows if 665 <= x <= 925 and abs(y-375) < 21]


def interaction_visible(rows):
    return bool(_options(rows) and any(
        abs(x-632) <= 12 and abs(y-375) <= 12 and vision.keycap_text(t) == vision.interaction_label().upper()
        for t, x, y in rows))


def _talk_row(options):
    if len(options) != 1:
        return False
    # Some OCR passes include the prompt icon and separator with the text.
    label = re.sub(r'^(?:[画窗面回口囗][|｜丨]?|[|｜丨])', '', options[0].strip())
    return bool(_TALK.fullmatch(label))


def dialogue(img, rows, reader=None, *, pending=False, approaching=False):
    """Bind a talk label to its keycap. Dialogue advancement is never blind F."""
    if has_modal(rows):
        if not pending:
            return None
        if _RISK.search(''.join(t for t, _, _ in rows)):
            return WAIT
        wide = [(t, x*2, y*2) for t, x, y in rows]
        if _pixels(img) and reader is not None:
            inside = reader.words(img, 250, 195, 1030, 555, .78, 1.65)
            if _gift_page_redline(inside) or _RISK.search(''.join(t for t, _, _ in inside)):
                return WAIT
            mid = [(t, x*2, y*2) for t, x, y in inside]
        else:
            mid = [row for row in wide if 500 <= row[1] < 2060 and 390 <= row[2] < 1110]
        action = vision.story(wide, [], mid, {'skip': True, 'talk': True}, True)
        if action.action == 'confirm':
            return Cue('confirm', tuple(n//2 for n in action.point))
        return WAIT
    if _RISK.search(''.join(t for t, _, _ in rows)):
        return None
    if any(t in ('剧情梗概', '继续观看', '跳过剧情') and y > 120 for t, _, y in rows):
        pt = vision.story_summary([(t, x*2, y*2) for t, x, y in rows], {'skip': True})
        return Cue('summary', tuple(n//2 for n in pt)) if pt else WAIT
    finish = [(x, y) for t, x, y in rows if t == '结束观察' and x >= 880 and y >= 590]
    if len(finish) == 1:
        return Cue('observe', finish[0])
    pt = skip_icon(img)
    if not pt:
        buttons = [(x, y) for t, x, y in rows
                   if t in ('跳过', '跳过剧情', '跳过对话') and x >= 1000 and y <= 115]
        pt = buttons[0] if len(buttons) == 1 else None
    if pt:
        return Cue('skip', pt)
    # Small labels sometimes disappear in a full-frame OCR pass. Only read
    # the row beside the interaction badge, never the objective on the left.
    options = _options(rows)
    if options:
        # A crop may omit a competing action. Never override explicit text.
        if _talk_row(options):
            return Cue('talk') if _talk_badge(img, reader, rows) else WAIT
        return None
    if approaching and _pixels(img) and reader is not None and _talk_badge(img, reader, rows):
        labels = reader.words(img, 665, 349, 930, 401, .82, 2.6)
        if _talk_row(_options(labels)) and not _gift_page_redline(labels):
            return Cue('talk')
    return None


def detect(img, rows, reader=None, *, pending=False, approaching=False):
    if _gift_page_redline(rows):
        return None
    return result(rows, img, reader) or dialogue(img, rows, reader, pending=pending, approaching=approaching)


def press(route, kind, point, label, verify):
    """Let Route re-evaluate a fresh frame, also after a busy cursor."""
    if getattr(route, 'stop', None) and route.stop.is_set():
        raise RuntimeError('已停止日常')
    try:
        if kind in ('talk', 'attack'):
            move = 'F' if kind == 'talk' else 'attack'
            sent = route.send(move, page_check=verify) if hasattr(route, 'stamp') else route.send(move)
        elif hasattr(route, 'stamp'):
            sent = route.click(*point, page_check=verify, nav_check=verify, nav_label=label, wait_cursor=True)
        else:
            sent = route.click(*point)
    except RuntimeError as exc:
        if not any(reason in str(exc) for reason in ('页面或按钮已变化', '未能复核原目标')):
            raise
        return False
    return sent is not False


class Investigation:
    """Own the current transition until the next page is verified."""

    def __init__(self):
        self.sent = ''
        self.attempts = self.waits = 0
        self.confirmed = 0
        self.cancelled = 0
        self.error = ''

    def read(self, route, img, rows, *, approaching=False):
        return detect(img, rows, route.reader, pending=self.sent in ('skip', 'summary'),
                      approaching=approaching)

    def advance(self, route, cue, *, arrived):
        """Return True while input or a page transition belongs to this flow."""
        if self.sent == 'done' and cue is not None and cue.kind != 'done':
            # A different prompt alone is not a receipt for this order.
            cue = WAIT
        if not cue and arrived:
            if self.sent == 'done':
                self.confirmed += 1
            self.sent = ''
            self.attempts = self.waits = self.cancelled = 0
            return False
        if not cue and not (self.sent or self.waits or self.cancelled):
            return False
        if cue is None or cue == WAIT:
            self.waits += 1
            if self.waits >= 16:
                self.error = '悬赏缉录 · 等待对话或结算切页超时，已保留当前画面'
            else:
                route.wait(.24)
            return True

        # Never repeat a confirmation or count an unacknowledged click.
        if self.sent != cue.kind:
            self.attempts = self.waits = 0
        elif self.waits < (5 if cue.kind in ('step', 'done') else 2):
            # The card may stay visible for several seconds after success.
            # Wait again after the last attempt, without sending a third click.
            self.waits += 1
            route.wait(.32)
            return True
        elif self.attempts >= (1 if cue.kind == 'confirm' else 2):
            self.error = '悬赏缉录 · ' + LABELS[cue.kind] + '后页面未变化，已停止重复操作'
            return True

        label = '悬赏缉录 · ' + LABELS[cue.kind]
        if hasattr(route, 'note'):
            route.note(label + ('，重新核实后补试' if self.sent == cue.kind else ''))

        def verify(fresh):
            if fresh is None:
                return None
            words = normalize_words(route.reader.words(fresh, 0, 0, 1280, 720))
            observed = self.read(route, fresh, words, approaching=cue.kind == 'talk')
            if not observed or observed.kind != cue.kind:
                return None
            if cue.kind == 'talk':
                return ()  # Route.send verifies a key with an empty point.
            if all(abs(a-b) <= 16 for a, b in zip(cue.point, observed.point)):
                return cue.point
            return None

        if not press(route, cue.kind, cue.point, label, verify):
            # The final guard cancelled before input. Read the new page
            # instead of retrying the previous coordinates or going home.
            self.cancelled += 1
            if self.cancelled >= 5:
                self.error = '悬赏缉录 · 页面持续变化，未发出操作'
            route.wait(.18)
            return True
        self.cancelled = 0
        self.sent = cue.kind
        self.attempts += 1
        self.waits = 0
        route.wait(.75)
        return True
