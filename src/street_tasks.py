"""Pure-visual state machines for Bounty Board (悬赏缉录) and Street Hunt (街头狩猎/刷狼人).

Uses OCR text anchors, strict spending/gacha/auth redline checks from ``daily_extras``,
Xicheng-Z/ok-sp calibrated 1280x720 coordinates for 悬赏缉录 / 万事公契栏,
straight-line back-and-forth patrol, and clue-based passerby exclusion before engaging werewolf targets.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import hypot
from pathlib import Path
import re
import time

import bounty_board
from bounty_board import accept_rows as _bounty_accept_rows
import bounty_flow
import game_text
import street_hunt_guard as hunt_guard
import vision
from daily_extras import (StepOutcome, _click_button, _click_point, _gift_page_redline, _same_button,
                          _open_menu_entry, _press_interact, _refresh_frame_if_stale,
                          dismiss_got, find_first, normalize_words)

# --- Bounty Board (悬赏缉录) OCR phrases & calibrated 1280x720 coordinates (from Xicheng-Z/ok-sp bounty_ui.py) ---
_BOUNTY_ENTRY = ('悬赏缉录', '公契栏', '万事公契栏', '悬赏', '委托悬赏', 'bounty')
_BOUNTY_VACANT = ('前往万事公契栏',)
_BOUNTY_BOARD_TITLE = ('万事公契栏',)
_BOUNTY_CASE_TITLE = ('悬赏缉录',)
_BOUNTY_ACCEPT = bounty_board.ACCEPT
_BOUNTY_TRACK = ('追踪调查', '前往追踪', '追踪')
_BOUNTY_TRAVEL = ('快速移动', '前往')
_BOUNTY_LOCKED = ('未发现悬赏目标',)
_BOUNTY_CLUE = ('结束观察', '观察', '调查', '查验线索', '确认线索', '提交线索', '线索', 'inspect')
_BOUNTY_FIGHT = ('开始悬赏', '大悬赏', '迎战', '进入战斗', '挑战', '讨伐', '宣战', 'start')
_BOUNTY_CLAIM = ('领取奖励', '一键领取', '领取悬赏', '领取', '结算确认', '完成委托', 'claim')
_BOUNTY_RESULT_DONE = ('悬赏目标已达成', '悬赏日标已达成')
_BOUNTY_RESULT_STEP = ('悬赏目标已发现', '追踪结论已归纳')
_BOUNTY_FAILED = ('战斗失败', '挑战失败', '复苏')
_BOUNTY_OPEN_CASE = ('打开悬赏辑录', '打开悬赏缉录', '打开悬赏组录')
_BOUNTY_DONE = ('今日悬赏已完成', '暂无悬赏', '已全部完成', '剩余次数0')
_BOUNTY_COMBAT = ('剩余敌人', '击败目标', '消灭敌人', '击败所有敌人')

BOUNTY_BIG_XY = (644, 300)                      # 缉录页正中的悬赏目标 (1920x1080: 966, 450)
BOUNTY_PANEL_BACK_XY = (1231, 41)               # 详情栏/悬赏令右上角返回 (1920x1080: 1846, 61)
BOUNTY_CASE_BTN_XY = (109, 631)                 # 告示板左下角的「悬赏缉录」(1920x1080: 163, 946)
BOUNTY_POSTERS = bounty_board.POSTERS
BOUNTY_BTN_X_RANGE = (880, 1250)
BOUNTY_BTN_Y_RANGE = (590, 705)
BOUNTY_CONFIRM_X_RANGE = (660, 860)
BOUNTY_CONFIRM_Y_RANGE = (380, 480)
BOUNTY_PROMPT_X_RANGE = (400, 880)
BOUNTY_PROMPT_Y_RANGE = (310, 410)
BOUNTY_ACCEPT_X_RANGE = (620, 860)
BOUNTY_ACCEPT_Y_RANGE = (430, 520)
BOUNTY_KEY_X_RANGE = (620, 900)
BOUNTY_KEY_Y_RANGE = (330, 420)

# --- Street Hunt (街头狩猎 / 刷狼人) OCR phrases (single source of truth in street_hunt_guard) ---
_HUNT_INTERACT = hunt_guard.INTERACT_LABELS
_HUNT_EXCLUDE = hunt_guard.EXCLUDE_LABELS
_HUNT_ENGAGE = hunt_guard.EXPOSE_LABELS
_HUNT_SETTLE = hunt_guard.SETTLE_LABELS
_HUNT_PROGRESS = hunt_guard.PROGRESS_RE

WEREWOLF_CLUES = hunt_guard.LEGACY_WEREWOLF_CLUES
PASSERBY_CLUES = hunt_guard.PASSERBY_CLUES


@dataclass(frozen=True)
class ClueVerdict:
    kind: str  # 'werewolf' | 'passerby' | 'unknown'
    matched: tuple[str, ...] = ()


def classify_clue_lines(texts: list[str] | tuple[str, ...]) -> ClueVerdict:
    """Classify OCR clue dialogue lines into werewolf, passerby, or unknown.

    Delegates to ``street_hunt_guard.classify_clue_safe`` so negated anomaly phrases
    (e.g. '未发现狼人异常') are treated as harmless passersby rather than false werewolves.
    """
    kind, matched, negated = hunt_guard.classify_clue_safe(texts)
    return ClueVerdict(kind, matched or negated)


def _street_redline(rows) -> str:
    """Redline check for bounty & street hunt (blocks paid refresh/shop/gacha/auth without false positives on lone ¥/解锁)."""
    return _gift_page_redline(rows)


def _read_words(route, region: tuple[int, int, int, int] = (0, 0, 1280, 720)) -> list[tuple[str, int, int]]:
    img = route.frame()
    if img is None:
        return []
    x1, y1, x2, y2 = region
    return normalize_words(route.reader.words(img, x1, y1, x2, y2))


def _click(route, point, check, wait_s=.6):
    def verify(img, rows):
        return not bounty_flow.has_modal(rows) and not bounty_flow.result(rows) and check(img, rows)
    _click_point(route, *point, wait_s=wait_s, check=verify, redline=_street_redline)


def _caption(route, button, wait_s=.6):
    _click(route, button[1:], lambda _, rows: _same_button(rows, button), wait_s)


def _panel_back(route, wait_s=.6):
    _click(route, BOUNTY_PANEL_BACK_XY, lambda _, r: (
        _is_bounty_case_page(r) or _is_bounty_board_page(r) or _bounty_button(r, _BOUNTY_LOCKED + _BOUNTY_TRACK)),
        wait_s)


def _home(route) -> None:
    _refresh_frame_if_stale(route)
    if hasattr(route, 'home'):
        route.home()
    elif hasattr(route, 'send'):
        route.send('esc')


def _note(route, text: str) -> None:
    if hasattr(route, 'note'):
        route.note(text)


def _is_bounty_case_page(rows) -> bool:
    return find_first(rows, _BOUNTY_CASE_TITLE, x_range=(0, 320), y_range=(0, 120)) is not None


def _is_bounty_board_page(rows) -> bool:
    return find_first(rows, _BOUNTY_BOARD_TITLE, x_range=(0, 320), y_range=(0, 120)) is not None


def _case_target(rows):
    # A heading alone is visible during the fade back from “前往”.
    if (_is_bounty_case_page(rows) and not _street_redline(rows) and not bounty_flow.has_modal(rows)
            and find_first(rows, ('追踪进度', '悬赏目标', '悬赏奖励'), x_range=(0, 280), y_range=(60, 290))
            and not find_first(rows, _BOUNTY_VACANT + _BOUNTY_FAILED)
            and not find_first(rows, _BOUNTY_TRACK + _BOUNTY_LOCKED + _BOUNTY_TRAVEL,
                               x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE)
            and not bounty_flow.result(rows)):
        return BOUNTY_BIG_XY
    return None


def _is_overworld_hud_hint(x: int, y: int) -> bool:
    return x >= 1150 and 480 <= y <= 620


def _find_bounty_fight(rows) -> tuple[str, int, int] | None:
    # Overworld attacks go through _can_challenge and its fresh-frame guard.
    filtered = [
        (t, x, y) for t, x, y in normalize_words(rows)
        if '挑战成' not in t and '挑战失' not in t and not _is_overworld_hud_hint(x, y)
    ]
    return find_first(filtered, _BOUNTY_FIGHT)


def _find_bounty_clue(rows) -> tuple[str, int, int] | None:
    finish = find_first(rows, ('结束观察',), x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE)
    if finish:
        return finish
    filtered = [
        (t, x, y) for t, x, y in normalize_words(rows)
        if len(t) <= 10 and '追踪调查' not in t and '线索板' not in t and not _is_overworld_hud_hint(x, y)
    ]
    return find_first(filtered, _BOUNTY_CLUE)


def _find_bounty_accept(rows) -> tuple[str, int, int] | None:
    hits = _bounty_accept_rows(rows)
    return hits[0] if len(hits) == 1 else None


def _detect_lead_portraits(img, rows) -> list[tuple[int, int]]:
    """Detect uncompleted circular lead portraits around the central bounty target (1280x720)."""
    if not hasattr(img, 'shape') or len(getattr(img, 'shape', ())) != 3:
        return []
    try:
        import cv2
    except Exception:
        return []
    h, w = img.shape[:2]
    if h < 360 or w < 640:
        return []
    sx, sy = w / 1280.0, h / 720.0
    x0, y0, x1, y1 = int(200 * sx), int(320 * sy), int(1080 * sx), int(655 * sy)
    if x1 <= x0 or y1 <= y0 or x1 > w or y1 > h:
        return []
    gray = cv2.GaussianBlur(cv2.cvtColor(img[y0:y1, x0:x1, :3], cv2.COLOR_BGR2GRAY), (5, 5), 0)
    circles = cv2.HoughCircles(
        gray, cv2.HOUGH_GRADIENT, 1.5, max(40, int(60 * sx)),
        param1=140, param2=48, minRadius=max(20, int(46 * sx)), maxRadius=max(30, int(62 * sx)),
    )
    if circles is None:
        return []
    done_pts = [(x, y) for text, x, y in rows if re.search(r'omplet|已完成', text)]
    points: list[tuple[int, int]] = []
    for cx, cy, _ in circles[0]:
        lx = int(round((float(cx) + x0) / sx))
        ly = int(round((float(cy) + y0) / sy))
        dist = hypot(lx - BOUNTY_BIG_XY[0], ly - BOUNTY_BIG_XY[1])
        if not (210 < dist < 325):
            continue
        if any(abs(lx - dx) < 80 and abs(ly - dy) < 40 for dx, dy in done_pts):
            continue
        points.append((lx, ly))
    return sorted(points)


@lru_cache(maxsize=1)
def _load_waypoint_template():
    path = Path(__file__).resolve().parent.parent / 'assets' / 'bounty_waypoint.png'
    if not path.is_file():
        return None
    try:
        import cv2
        import numpy as np
        data = np.fromfile(str(path), dtype=np.uint8)
        tpl = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if tpl is None or tpl.ndim != 3:
            return None
        return tpl
    except Exception:
        return None


def _find_map_waypoint(img, *, threshold: float = 0.78, centered=False) -> tuple[int, int] | None:
    """Locate the nearest map teleport waypoint icon (思维图钉) in 1280x720 coords using diamond-masked matching."""
    if not hasattr(img, 'shape') or len(getattr(img, 'shape', ())) != 3:
        return None
    tpl = _load_waypoint_template()
    if tpl is None:
        return None
    try:
        import cv2
        import numpy as np
    except Exception:
        return None
    h, w = img.shape[:2]
    if h < 360 or w < 640:
        return None
    m1280 = img[:, :, :3] if (w == 1280 and h == 720) else cv2.resize(img[:, :, :3], (1280, 720), interpolation=cv2.INTER_AREA)
    # On a newly opened target panel the selected marker is at map centre.
    x0, y0, x1, y1 = (617, 337, 663, 383) if centered else (80, 70, 1200, 650)
    roi = m1280[y0:y1, x0:x1]
    best_pt: tuple[int, int] | None = None
    best_key = (-1.0, -1e9)
    for sz in (22, 24, 26):
        t_s = tpl if tpl.shape[:2] == (sz, sz) else cv2.resize(tpl, (sz, sz), interpolation=cv2.INTER_AREA)
        yy, xx = np.mgrid[0:sz, 0:sz]
        c = (sz - 1) / 2.0
        mask = ((np.abs(xx - c) / (sz / 2.0) + np.abs(yy - c) / (sz / 2.0)) <= 0.95).astype(np.uint8) * 255
        res = cv2.matchTemplate(roi, t_s, cv2.TM_CCOEFF_NORMED, mask=mask)
        res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
        _, mx, _, loc = cv2.minMaxLoc(res)
        score = float(mx)
        if score < threshold:
            continue
        cx = int(loc[0] + x0 + sz // 2)
        cy = int(loc[1] + y0 + sz // 2)
        dist_center = hypot(cx - 640, cy - 360)
        # Prefer strong matches closest to map center (where tracked bounty target is centered).
        key = (round(score, 2), -dist_center)
        if key > best_key:
            best_key = key
            best_pt = (cx, cy)
    return best_pt


_TARGET_DIST_RE = re.compile(r'^(\d{1,3})m$', re.IGNORECASE)


def _find_target_marker(rows) -> tuple[int, int, int] | None:
    """Find the on-screen 3D bounty distance marker (e.g. '11m') in the viewport, excluding left quest tracker."""
    best: tuple[int, int, int] | None = None
    best_dist = 1e9
    for text, x, y in normalize_words(rows):
        if not (220 <= x <= 1120 and 120 <= y <= 580):
            continue
        m = _TARGET_DIST_RE.match(text)
        if not m:
            continue
        meters = int(m.group(1))
        # After fast travel a distant story objective (e.g. 655m) can be
        # closer to screen centre than the bounty. Do not turn towards it.
        if meters > 35:
            continue
        d = abs(x - 640)
        if d < best_dist:
            best_dist = d
            best = (meters, x, y)
    return best


def _detect_red_lockon(img, marker: tuple[int, int, int] | None = None) -> tuple[int, int] | None:
    """Detect the glowing red combat lock-on dot (红点) in the center viewport or above the Xm target marker."""
    if not hasattr(img, 'shape') or len(getattr(img, 'shape', ())) != 3:
        return None
    try:
        import cv2
        import numpy as np
    except Exception:
        return None
    h, w = img.shape[:2]
    if h < 360 or w < 640:
        return None
    m1280 = img[:, :, :3] if (w == 1280 and h == 720) else cv2.resize(img[:, :, :3], (1280, 720), interpolation=cv2.INTER_AREA)
    if marker is not None:
        _, mx, my = marker
        x1, x2 = max(360, mx - 110), min(920, mx + 110)
        y1, y2 = max(180, my - 130), min(560, my + 20)
    else:
        x1, x2, y1, y2 = 460, 820, 240, 500
    if x2 <= x1 or y2 <= y1:
        return None
    roi = m1280[y1:y2, x1:x2]
    b = roi[:, :, 0].astype(np.int16)
    g = roi[:, :, 1].astype(np.int16)
    r = roi[:, :, 2].astype(np.int16)
    mask = (r >= 165) & ((r - b) >= 85) & ((r - g) >= 60)
    num, _, stats, centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    best: tuple[int, int, int] | None = None
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if not (20 <= area <= 600 and 0.45 <= (bw / max(1, bh)) <= 2.2):
            continue
        cx = int(round(centroids[i][0])) + x1
        cy = int(round(centroids[i][1])) + y1
        if best is None or area > best[0]:
            best = (area, cx, cy)
    return (best[1], best[2]) if best else None


def _can_challenge(img, rows, reader, marker=None) -> bool:
    """A red light may be a street lamp. Require the actual 宣战 control."""
    hud = [t for t, x, y in rows if 1150 <= x <= 1275 and 498 <= y <= 540]
    if any('抓取' in t or '对话' in t for t in hud):
        return False
    if '宣战' in hud:
        return True
    if marker and marker[0] > 8:
        return False
    observation = any(t == '观察' and 1150 <= x <= 1275 and 540 <= y <= 565 for t, x, y in rows)
    if not observation and _detect_red_lockon(img, marker) is None:
        return False
    if reader is None or getattr(img, 'ndim', None) != 3:
        return False
    # At 06:20 in the recording full-frame OCR only picked up “战”.
    nearby = reader.words(img, 1140, 491, 1278, 541, .70, 3.8)
    return [t for t, x, y in nearby if 1150 <= x <= 1275 and abs(y-522) < 16] == ['宣战']


def bounty_combat_settled(route, img) -> str | None:
    """Exit predicate for Route.battle() during overworld bounty fights (avoids dungeon RewardApproach)."""
    reader = getattr(route, 'reader', None)
    if img is None or reader is None:
        return None
    rows = normalize_words(reader.words(img, 0, 0, 1280, 720))
    if _street_redline(rows):
        return 'redline'
    card = bounty_flow.result(rows, img, reader)
    if card and card.kind in ('done', 'step'):
        return card.kind
    if find_first(rows, _BOUNTY_RESULT_DONE):
        return 'done'
    if find_first(rows, _BOUNTY_RESULT_STEP):
        return 'step'
    dialogue = bounty_flow.dialogue(img, rows, reader)
    if dialogue and dialogue != bounty_flow.WAIT:
        return 'dialogue'
    if find_first(rows, _BOUNTY_FAILED):
        return 'failed'
    if find_first(rows, ('挑战成功',)):
        return 'victory'
    if _is_bounty_case_page(rows) or _is_bounty_board_page(rows):
        return 'ui'
    return None


def _hunt_counter(rows):
    counts = []
    for text, x, y in rows:
        match = _HUNT_PROGRESS.fullmatch(game_text.token(text))
        if match and x <= 420 and y <= 480:
            count, target = map(int, match.groups())
            if 0 <= count <= target and target > 0:
                counts.append((count, target))
    return counts[0] if len(counts) == 1 else None


def _hunt_control(rows, labels):
    matches = [(t, x, y) for t, x, y in rows if game_text.token(t) in labels
               and 315 <= x <= 1240 and 370 <= y <= 695]
    return matches[0] if len(matches) == 1 else None


def _hunt_verdict(rows):
    # Delegates to strict runtime inspection so helper & guard share one criterion.
    ev = hunt_guard.inspect_clue_rows(rows)
    return ClueVerdict(ev.verdict, ev.matched or ev.negated)


def _hunt_result_present(rows) -> bool:
    """Independent check for ANY result banner or bounty subtitle (never suppressed by veto)."""
    return bool(
        hunt_guard.has_result_banner(rows)
        or bounty_flow.result(rows)
        or find_first(rows, _BOUNTY_RESULT_DONE + _BOUNTY_RESULT_STEP)
        or find_first(rows, _BOUNTY_FAILED)
    )


def _hunt_settlement_veto(rows) -> bool:
    return bool(
        find_first(rows, _BOUNTY_RESULT_DONE + _BOUNTY_RESULT_STEP)
        or bounty_flow.has_modal(rows)
        or hunt_guard.has_settlement_veto(rows)
    )


def _hunt_settlement(rows):
    if _street_redline(rows):
        return 'redline'
    if find_first(rows, _BOUNTY_FAILED):
        return 'failed'
    if _hunt_settlement_veto(rows):
        return None
    if any(game_text.token(t) in _HUNT_SETTLE and 320 <= x <= 960 and 55 <= y <= 450
           for t, x, y in rows):
        return 'victory'


def street_hunt_combat_settled(route, img) -> str | None:
    """An isolated Continue/Confirm or a loot toast cannot prove a kill."""
    if img is not None and getattr(route, 'reader', None) is not None:
        return _hunt_settlement(normalize_words(route.reader.words(img, 0, 0, 1280, 720)))
    return None


def _bounty_frame(route):
    # Use a single image for text, keycaps, combat dots and dialogue arrows.
    img = route.frame()
    rows = normalize_words(route.reader.words(img, 0, 0, 1280, 720)) if img is not None else []
    return img, rows


def _bounty_button(rows, labels, *, x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE):
    # A case description may contain “调查” or “前往” outside the actual button.
    hits = [(t, x, y) for t, x, y in rows if t in labels
            and x_range[0] <= x <= x_range[1] and y_range[0] <= y <= y_range[1]]
    return hits[0] if len(hits) == 1 else None


def _travel_confirmation(rows):
    # The same button position is also used by purchase and abandon prompts.
    if (_street_redline(rows) or any(re.search('消耗|放弃|领取|付费|重置|跳过|使用道具', t) for t, _, _ in rows)
            or sum(t in ('确认', '确定', '取消') for t, _, _ in rows) != 2):
        return None
    prompt = find_first(rows, ('快速移动', '追踪目标', '更接近目标'),
                        x_range=BOUNTY_PROMPT_X_RANGE, y_range=BOUNTY_PROMPT_Y_RANGE)
    yes = _bounty_button(rows, ('确认', '确定'), x_range=BOUNTY_CONFIRM_X_RANGE, y_range=BOUNTY_CONFIRM_Y_RANGE)
    no = _bounty_button(rows, ('取消',), x_range=(420, 610), y_range=BOUNTY_CONFIRM_Y_RANGE)
    if prompt and yes and no and abs(yes[2] - no[2]) <= 14 and prompt[2] < yes[2]:
        return prompt[0], yes[1:]


# Track and claim controls are shared by unrelated activities. A sole
# action or a task list mentioning a bounty does not identify the active page.
_FOREIGN_PAGE = re.compile(r'消耗|精力|体力|空闲行程|历练|旅馆|邮件|邮箱|日常任务|活跃奖励|购买|放弃|门票|stamina|energy|mail')


def _other_activity(rows):
    return any(_FOREIGN_PAGE.search(game_text.token(t)) for t, _, _ in rows)


def _bounty_map(img, rows, *, from_case=False):
    # A verified Track / Go click can lead to a map with only the travel
    # control. Cold takeover needs the actual board or tracked enemy panel.
    if _other_activity(rows):
        return False
    if from_case or _is_bounty_case_page(rows):
        return True
    if find_first(rows, ('万事公契栏', '悬赏目标', '悬赏地点'), x_range=(890, 1200), y_range=(20, 70)):
        return True
    if find_first(rows, ('敌人预览',), x_range=(910, 1050), y_range=(140, 460)):
        return _find_map_waypoint(img, centered=True) is not None
    return False


def _bounty_track(rows):
    return not _other_activity(rows) and (_is_bounty_case_page(rows) or _bounty_button(rows, _BOUNTY_TRACK[:2]))


def _claim_control(rows):
    return _bounty_button(rows, _BOUNTY_CLAIM, x_range=(355, 1230), y_range=(480, 700))


def _claim_button(rows):
    hit = _claim_control(rows)
    if hit and not _other_activity(rows) and (hit[0] == '领取悬赏' or _is_bounty_case_page(rows)):
        return hit


def _board_prompt(rows):
    return find_first(rows, _BOUNTY_BOARD_TITLE, x_range=BOUNTY_KEY_X_RANGE, y_range=BOUNTY_KEY_Y_RANGE)


def _bounty_done(rows):
    # A bare 0/3 does not prove all three posters are cooling.
    if _is_bounty_board_page(rows) or find_first(rows, _BOUNTY_VACANT):
        return False
    return not _other_activity(rows) and any(
        game_text.token(t) in _BOUNTY_DONE and ('悬赏' in t or _is_bounty_case_page(rows))
        for t, _, _ in rows)


class BountyRunner:
    """State machine for 悬赏缉录: open -> board/accept -> track/travel -> prereq/clue -> fight -> claim."""

    def __init__(self, route, *, max_orders: int = 10, max_steps: int = 160,
                 step_timeout_s: float = 1200.0, combat_hook=None):
        self.route = route
        self.max_orders = max_orders
        self.max_steps = max_steps
        self.step_timeout_s = step_timeout_s
        self.combat_hook = combat_hook
        self._prefetched = None
        self.flow = bounty_flow.Investigation()

    def _is_mid_bounty_stage(self, img, rows) -> bool:
        """Return True when the game is already in any active bounty stage (settlement/dialogue/map/combat/target/UI)."""
        if (_street_redline(rows) or bounty_flow.has_modal(rows)
                or _is_bounty_case_page(rows) or _is_bounty_board_page(rows) or _bounty_done(rows)
                or find_first(rows, _BOUNTY_VACANT) or find_first(rows, _BOUNTY_ACCEPT)
                or find_first(rows, _BOUNTY_OPEN_CASE)
                or find_first(rows, _BOUNTY_RESULT_DONE) or find_first(rows, _BOUNTY_RESULT_STEP)
                or find_first(rows, ('挑战成功',)) or find_first(rows, _BOUNTY_FAILED)
                or _claim_control(rows) or bounty_flow.interaction_visible(rows)
                or _bounty_button(rows, _BOUNTY_TRAVEL + _BOUNTY_TRACK)
                or self.flow.read(self.route, img, rows, approaching=True)
                or find_first(rows, _BOUNTY_COMBAT)
                or find_first(rows, ('宣战',), x_range=(1150, 1275), y_range=(480, 570))
                or find_first(rows, ('对话',), x_range=BOUNTY_KEY_X_RANGE, y_range=BOUNTY_KEY_Y_RANGE)
                or _board_prompt(rows)
                or _can_challenge(img, rows, self.route.reader)):
            return True
        marker = _find_target_marker(rows)
        return marker is not None

    def _open_board(self) -> bool:
        self._prefetched = None
        # Mock routes in unit tests feed one OCR frame per call; avoid extra pre-reads.
        if not hasattr(self.route, 'plan'):
            return _open_menu_entry(self.route, _BOUNTY_ENTRY)
        img, rows = _bounty_frame(self.route)
        if self._is_mid_bounty_stage(img, rows):
            _note(self.route, '悬赏缉录 · 识别到进行中的悬赏阶段，直接接管')
            self._prefetched = (img, rows)
            return True
        if not _open_menu_entry(self.route, _BOUNTY_ENTRY):
            return False
        # Wait for 悬赏缉录 page to finish loading after clicking menu tile.
        for _ in range(10):
            rows = _read_words(self.route)
            if (_is_bounty_case_page(rows) or _is_bounty_board_page(rows)
                    or find_first(rows, _BOUNTY_VACANT) or find_first(rows, _BOUNTY_ACCEPT)
                    or find_first(rows, _BOUNTY_CLAIM) or find_first(rows, _BOUNTY_FIGHT)
                    or find_first(rows, _BOUNTY_CLUE) or find_first(rows, _BOUNTY_DONE)
                    or _street_redline(rows)):
                # Let the 悬赏缉录 fade-in transition finish so the first UMG button click is not swallowed.
                self.route.wait(0.45)
                self._prefetched = _bounty_frame(self.route)
                return True
            self.route.wait(0.5)
        return True

    def _verified_click(self, point, label, locate, delay=.8, *, check=None):
        def verify(fresh):
            if fresh is None:
                return None
            rows = normalize_words(self.route.reader.words(fresh, 0, 0, 1280, 720))
            if _street_redline(rows) or bounty_flow.has_modal(rows) or bounty_flow.result(rows):
                return None
            if check and not check(fresh, rows):
                return None
            xy = locate(rows)
            if xy and all(abs(a - b) <= 16 for a, b in zip(point, xy)):
                return point
            return None

        _note(self.route, label)
        sent = bounty_flow.press(self.route, 'navigation', point, label, verify)
        self.route.wait(delay if sent else .18)
        return sent

    def _click_caption(self, button, labels, *, check=None):
        def locate(rows):
            fresh = _bounty_button(rows, labels)
            if fresh and fresh[0] == button[0]:
                return fresh[1:]
        return self._verified_click(button[1:], f'悬赏缉录 · 点击「{button[0]}」', locate, .9, check=check)

    def _click_go_to_board(self, vacant_btn: tuple[str, int, int]) -> bool:
        """Click 「前往万事公契栏」 with up to 3 verified retries (UMG/fade-in can swallow the first click)."""
        if not hasattr(self.route, 'plan'):
            _caption(self.route, vacant_btn, wait_s=1.0)
            return True
        bx, by = vacant_btn[1], vacant_btn[2]
        for attempt in range(3):
            if attempt > 0:
                rows = _read_words(self.route)
                if not find_first(rows, _BOUNTY_VACANT):
                    return True
                live = find_first(rows, _BOUNTY_VACANT)
                if live:
                    bx, by = live[1], live[2]
            tx = bx if attempt != 2 else min(bx + 18, 700)
            _note(self.route, f'悬赏缉录 · 点击「前往万事公契栏」({tx}, {by})（第 {attempt + 1}/3 次）')
            _click(self.route, (tx, by), lambda _, r: _same_button(r, (vacant_btn[0], bx, by)), .9)
            for _ in range(4):
                after = _read_words(self.route)
                if (_is_bounty_board_page(after)
                        or find_first(after, _BOUNTY_TRAVEL, x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE)
                        or find_first(after, _BOUNTY_ACCEPT, x_range=BOUNTY_ACCEPT_X_RANGE, y_range=BOUNTY_ACCEPT_Y_RANGE)
                        or not find_first(after, _BOUNTY_VACANT)):
                    return True
                self.route.wait(0.35)
            if attempt < 2:
                _note(self.route, '悬赏缉录 · 「前往万事公契栏」未响应，补点重试')
        _note(self.route, '悬赏缉录 · 连续 3 次点击「前往万事公契栏」均未切页')
        return False

    def _confirm_travel_and_wait(self, initial=None, *, image=None) -> bool:
        """Click 快速移动 / 前往 on the map (clicking the waypoint icon first if needed), confirm dialog, and wait."""
        waypoint_clicks = 0
        for step in range(12):
            rows = initial if step == 0 and initial is not None else _read_words(self.route)
            if _street_redline(rows) or bounty_flow.has_modal(rows):
                self.flow.error = '悬赏缉录 · 传送页面有其他操作，已暂停'
                return False
            if _is_bounty_board_page(rows) or find_first(rows, _BOUNTY_ACCEPT, x_range=BOUNTY_ACCEPT_X_RANGE, y_range=BOUNTY_ACCEPT_Y_RANGE):
                return True
            travel_btn = _bounty_button(rows, _BOUNTY_TRAVEL)
            if travel_btn:
                def same_map(fresh, words):
                    return _bounty_map(fresh, words, from_case=initial is None)

                if not same_map(image, rows) or not self._click_caption(travel_btn, _BOUNTY_TRAVEL, check=same_map):
                    self.flow.error = '悬赏缉录 · 未确认悬赏地图或传送按钮已变化，已暂停'
                    return False
                confirmed = set()
                for _ in range(6):
                    c_rows = _read_words(self.route)
                    if not _street_redline(c_rows) and not bounty_flow.has_modal(c_rows):
                        break
                    decision = _travel_confirmation(c_rows)
                    if not decision or decision[0] in confirmed or len(confirmed) >= 2:
                        self.flow.error = '悬赏缉录 · 传送确认未通过复核，已保留当前画面'
                        return False
                    intent, point = decision

                    def verify(fresh):
                        if fresh is None:
                            return None
                        words = normalize_words(self.route.reader.words(fresh, 0, 0, 1280, 720))
                        seen = _travel_confirmation(words)
                        if seen and seen[0] == intent and all(abs(a-b) <= 12 for a, b in zip(point, seen[1])):
                            return point
                        return None

                    label = '悬赏缉录 · 点击确认传送'
                    _note(self.route, label)
                    if bounty_flow.press(self.route, 'navigation', point, label, verify):
                        confirmed.add(intent)
                    self.route.wait(.65)
                else:
                    self.flow.error = '悬赏缉录 · 等待地图传送超时，已暂停'
                    return False
                # Wait briefly for map fade / world arrival.
                self.route.wait(2.5)
                return True
            if step >= 1 and waypoint_clicks < 2 and hasattr(self.route, 'plan'):
                wp = _find_map_waypoint(self.route.frame())
                if wp:
                    waypoint_clicks += 1
                    _note(self.route, f'悬赏缉录 · 补点地图传送点图标 ({wp[0]}, {wp[1]})')
                    _click(self.route, wp, lambda fresh, _: _find_map_waypoint(fresh) == wp, .9)
                    continue
            self.route.wait(0.6)
        _note(self.route, '悬赏缉录 · 地图上未识别到「快速移动」或「前往」')
        return False

    def _walk_to_board_and_open(self) -> bool:
        """After teleporting near 万事公契栏, walk forward if needed and press F to open the board."""
        for _ in range(14):
            rows = _read_words(self.route)
            if _is_bounty_board_page(rows):
                return True
            if find_first(rows, _BOUNTY_BOARD_TITLE, x_range=BOUNTY_KEY_X_RANGE, y_range=BOUNTY_KEY_Y_RANGE):
                _note(self.route, '悬赏缉录 · 到达万事公契栏，按 F 打开')
                _press_interact(self.route, wait_s=1., check=lambda _, fresh: _board_prompt(fresh))
                if _is_bounty_board_page(_read_words(self.route)):
                    return True
                continue
            if hasattr(self.route, 'send') and hasattr(self.route, 'plan'):
                self.route.send('walk', delay=.28)
            self.route.wait(0.5)
        return _is_bounty_board_page(_read_words(self.route))

    def _open_case_after_accept(self) -> bool:
        """Do not press Accept again while waiting for its acknowledgement."""
        for _ in range(5):
            img, after = _bounty_frame(self.route)
            if _street_redline(after) or bounty_flow.has_modal(after):
                return False
            if _is_bounty_case_page(after) or _bounty_done(after):
                self._prefetched = (img, after)
                return True
            open_btn = find_first(after, _BOUNTY_OPEN_CASE)
            if open_btn:
                _caption(self.route, open_btn, wait_s=.9)
                return True
            if _is_bounty_board_page(after) and not _bounty_accept_rows(after):
                # A receipt can auto-dismiss. Only switch tabs when the case
                # control is visible, never click a poster to retry acceptance.
                def case_link(rows):
                    if _is_bounty_board_page(rows) and find_first(
                            rows, _BOUNTY_CASE_TITLE + ('悬赏组录', '悬赏辑录'),
                            x_range=(40, 202), y_range=(596, 677)):
                        return BOUNTY_CASE_BTN_XY
                if case_link(after):
                    return self._verified_click(BOUNTY_CASE_BTN_XY, '悬赏缉录 · 打开缉录', case_link, .9)
            self.route.wait(.25)
        return False

    def _board_target(self, img, rows):
        return bounty_board.select(rows, self.route.reader, img, board=_is_bounty_board_page(rows))

    def _press_board(self, target):
        def verify(fresh):
            if fresh is None:
                return None
            words = normalize_words(self.route.reader.words(fresh, 0, 0, 1280, 720))
            if target.matches(self._board_target(fresh, words)):
                return target.point

        if target.kind == 'poster':
            label = '悬赏缉录 · 优先查看 S 级海报' if target.rank == 'S' else '悬赏缉录 · 查看悬赏海报'
        else:
            label = '悬赏缉录 · 优先接取 S 级悬赏' if target.rank == 'S' else '悬赏缉录 · 接取悬赏令'
        _note(self.route, label)
        sent = bounty_flow.press(self.route, 'navigation', target.point, label, verify)
        self.route.wait(.9 if sent else .18)
        return sent

    def _take_from_board(self, *, expect_board=False) -> bool:
        self._board_state = 'uncertain'
        for _ in range(4):
            img, rows = _bounty_frame(self.route)
            if expect_board and not _is_bounty_board_page(rows):
                return False
            if not bounty_board.can_read(rows):
                return False
            target = self._board_target(img, rows)
            if target is not None or not expect_board:
                break
            self.route.wait(.25)
        if target is bounty_board.EMPTY:
            self.route.wait(.2)
            if self._board_target(*_bounty_frame(self.route)) is bounty_board.EMPTY:
                self._board_state = 'empty'
            return False
        if target is None:
            return False
        if target.kind == 'poster':
            if not self._press_board(target):
                return False
            # A new frame before the first click is still the board. The
            # corresponding detail must appear AFTER it, before Accept.
            for _ in range(4):
                img, rows = _bounty_frame(self.route)
                if rows and not bounty_board.can_read(rows):
                    return False
                detail = self._board_target(img, rows)
                if detail and detail.kind == 'detail':
                    break
                self.route.wait(.25)
            else:
                return False
            if target.title != detail.title or (target.rank and detail.rank and target.rank != detail.rank):
                return False
            target = detail
        if not self._press_board(target) or not self._open_case_after_accept():
            return False
        self._board_state = 'accepted'
        return True

    def _challenge_guard(self, fresh):
        if fresh is None:
            return None
        rows = normalize_words(self.route.reader.words(fresh, 0, 0, 1280, 720))
        if self._handoff(fresh, rows) or find_first(rows, _BOUNTY_FAILED + _BOUNTY_COMBAT):
            return None
        if _can_challenge(fresh, rows, self.route.reader, _find_target_marker(rows)):
            return ()

    def _handoff(self, img, rows):
        return (_street_redline(rows) or _is_bounty_case_page(rows) or _is_bounty_board_page(rows)
                or bounty_flow.has_modal(rows) or _bounty_done(rows) or _board_prompt(rows)
                or bounty_flow.interaction_visible(rows) or self.flow.read(self.route, img, rows, approaching=True))

    def _engage_tracked_target(self, first=None) -> None:
        """Approach the local marker and yield to the investigation on the same frame."""
        engaged = False
        post_wait = 0
        waves = 0
        walked_logged = False
        previous = None
        stagnant = 0
        for step in range(28):
            if getattr(self.route, 'stop', None) and self.route.stop.is_set():
                return
            img, rows = first if step == 0 and first is not None else _bounty_frame(self.route)
            if self._handoff(img, rows):
                self._prefetched = (img, rows)
                return
            if find_first(rows, _BOUNTY_FAILED):
                revive = find_first(rows, ('复苏',))
                if revive:
                    _note(self.route, '悬赏缉录 · 战斗失败，点击「复苏」')
                    _caption(self.route, revive, wait_s=2.5)
                return
            if engaged:
                if find_first(rows, ('挑战成功',)):
                    self.route.wait(0.7)
                    continue
                if waves < 2 and find_first(rows, _BOUNTY_COMBAT) and callable(self.combat_hook):
                    waves += 1
                    _note(self.route, '悬赏缉录 · 仍有剩余敌人，继续战斗')
                    self.combat_hook(self.route, 'bounty_fight')
                    post_wait = 0
                    continue
                post_wait += 1
                if post_wait >= 8:
                    return
                self.route.wait(0.7)
                continue
            marker = _find_target_marker(rows)
            # Do not initiate a second overworld attack once combat has begun.
            if find_first(rows, _BOUNTY_COMBAT):
                if callable(self.combat_hook):
                    _note(self.route, '悬赏缉录 · 已进入战斗区域，开始战斗')
                    waves += 1
                    self.combat_hook(self.route, 'bounty_fight')
                engaged = True
                continue
            if _can_challenge(img, rows, self.route.reader, marker):
                label = '悬赏缉录 · 已核实宣战提示，左键开战'
                _note(self.route, label)
                for _ in range(3):
                    if not bounty_flow.press(self.route, 'attack', None, label, self._challenge_guard):
                        self.route.wait(.18)
                        break
                    self.route.wait(.55)
                    current, chk = _bounty_frame(self.route)
                    if self._handoff(current, chk) or find_first(chk, _BOUNTY_FAILED):
                        self._prefetched = (current, chk)
                        return
                    if not _can_challenge(current, chk, self.route.reader, _find_target_marker(chk)):
                        if callable(self.combat_hook):
                            waves += 1
                            self.combat_hook(self.route, 'bounty_fight')
                        engaged = True
                        break
                else:
                    self.flow.error = '悬赏缉录 · 宣战后仍停在原画面，已暂停'
                    return
                continue
            # A turn invalidates the old position. Re-read before walking.
            # Never drift through a fade, an unrelated F prompt or a modal.
            if marker:
                meters, mx, my = marker
                # Bound unresponsive turns and close-range movement. Leave
                # the target visible instead of circling or returning home.
                if previous and meters == previous[0] and abs(mx - previous[1]) <= 12:
                    stagnant += 1
                    if stagnant >= 6:
                        self.flow.error = '悬赏缉录 · 接近后距离未变化，未识别到对话或宣战，已暂停'
                        return
                else:
                    stagnant = 0
                    previous = marker
                if not walked_logged:
                    _note(self.route, f'悬赏缉录 · 走向悬赏目标（距离 {meters}m）')
                    walked_logged = True
                if abs(mx - 640) > 110:
                    self.route.send('turn_left' if mx < 640 else 'turn_right', (mx, my), 0.12)
                elif meters > 1:
                    self.route.send('walk' if meters > 6 else 'near', delay=0.25)
            elif (find_first(rows, ('缓行', '冲刺', '召唤马匹'), x_range=(1100, 1280), y_range=(475, 700))
                  and not any(610 <= x <= 910 and 350 <= y <= 400 for _, x, y in rows)):
                self.route.send('near', delay=0.25)
            self.route.wait(0.35)

    def run(self) -> StepOutcome:
        if not self._open_board():
            _home(self.route)
            return StepOutcome('bounty', False, 0, detail='未找到悬赏缉录入口，已暂停')

        started = time.monotonic()
        completed_orders = 0
        recoveries = 0
        max_recoveries = 2
        case_attempts = case_waits = 0

        def _pause(reason: str):
            return StepOutcome('bounty', False, completed_orders, detail=self.flow.error or f'悬赏缉录 · {reason}，已暂停')

        def _try_recover(reason: str) -> bool:
            nonlocal recoveries
            if self.flow.error or not hasattr(self.route, 'plan') or recoveries >= max_recoveries:
                return False
            if hasattr(self.route, 'stop') and self.route.stop.is_set():
                return False
            recoveries += 1
            _note(self.route, f'悬赏缉录 · {reason}，返回大世界重新接续（第 {recoveries}/{max_recoveries} 次）')
            _home(self.route)
            self.route.wait(0.8)
            return self._open_board()

        for _ in range(self.max_steps):
            if self.flow.error:
                return StepOutcome('bounty', False, completed_orders, detail=self.flow.error)
            if time.monotonic() - started > self.step_timeout_s:
                return StepOutcome('bounty', False, completed_orders,
                                   detail=f'悬赏缉录超时，已完成 {completed_orders} 单')
            if completed_orders >= self.max_orders:
                break
            if getattr(self.route, 'stop', None) and self.route.stop.is_set():
                return StepOutcome('bounty', False, completed_orders, detail='已停止日常')

            takeover = self._prefetched is not None
            img, rows = self._prefetched if takeover else _bounty_frame(self.route)
            self._prefetched = None
            reason = _street_redline(rows)
            if reason:
                return StepOutcome('bounty', False, completed_orders,
                                   detail=f'悬赏页触发安全红线 ({reason})，已停止')

            # Read together, so a skip, a combat dot and a distance can never
            # refer to three different frames. An animation is not a receipt.
            live_marker = _find_target_marker(rows)
            case = _is_bounty_case_page(rows)
            board = _is_bounty_board_page(rows)
            finished = _bounty_done(rows)
            fight = find_first(rows, _BOUNTY_COMBAT) or _bounty_button(
                rows, ('宣战',), x_range=(1150, 1275), y_range=(498, 540))
            cue = self.flow.read(self.route, img, rows, approaching=bool(takeover or live_marker or self.flow.sent == 'talk'))
            if not cue and (bounty_flow.has_modal(rows)
                            or (bounty_flow.interaction_visible(rows) and not _board_prompt(rows))):
                cue = bounty_flow.WAIT
            arrived = case or board or finished or _claim_button(rows) or find_first(rows, _BOUNTY_VACANT)
            if self.flow.sent != 'done':
                arrived = (arrived or _board_prompt(rows) or _bounty_button(rows, _BOUNTY_TRAVEL + _BOUNTY_TRACK)
                           or fight or live_marker or find_first(rows, _BOUNTY_FAILED))
            if self.flow.advance(self.route, cue, arrived=arrived):
                if self.flow.error:
                    return StepOutcome('bounty', False, completed_orders, detail=self.flow.error)
                continue
            claim_btn = _claim_button(rows)
            if _claim_control(rows) and not claim_btn:
                return _pause('无法确认当前奖励属于悬赏')
            if self.flow.confirmed:
                # One completed poster, one count. When a separate claim is
                # offered, wait for its receipt even at the final order limit.
                if not claim_btn:
                    completed_orders += self.flow.confirmed
                self.flow.confirmed = 0
                recoveries = 0
                if completed_orders >= self.max_orders:
                    break
            if finished and not claim_btn:
                break
            if not case or _bounty_button(rows, _BOUNTY_TRACK + _BOUNTY_LOCKED):
                case_attempts = case_waits = 0

            # 1. Reward claim / defeat screens.
            if find_first(rows, _BOUNTY_FAILED):
                revive = find_first(rows, ('复苏',))
                if revive:
                    _note(self.route, '悬赏缉录 · 战斗失败，点击「复苏」')
                    _caption(self.route, revive, wait_s=2.5)
                if _try_recover('战斗失败后重新接续'):
                    continue
                return _pause('战斗失败，无法接续')
            if find_first(rows, _BOUNTY_OPEN_CASE):
                open_btn = find_first(rows, _BOUNTY_OPEN_CASE)
                _note(self.route, f'悬赏缉录 · 点击「{open_btn[0]}」')
                _caption(self.route, open_btn, wait_s=0.9)
                continue
            if _bounty_button(rows, _BOUNTY_TRAVEL):
                if not self._confirm_travel_and_wait(rows, image=img):
                    return _pause('传送未完成')
                if hasattr(self.route, 'plan'):
                    self._engage_tracked_target()
                continue
            if hasattr(self.route, 'plan'):
                if _board_prompt(rows):
                    self._walk_to_board_and_open()
                    continue
                if not (case or board) and (fight or live_marker or _can_challenge(img, rows, self.route.reader)):
                    self._engage_tracked_target((img, rows))
                    continue

            if claim_btn:
                def same_claim(words):
                    hit = _claim_button(words)
                    if hit and hit[0] == claim_btn[0]:
                        return hit[1:]

                if not self._verified_click(claim_btn[1:], '悬赏缉录 · 领取悬赏', same_claim):
                    return _pause('奖励或悬赏页面已变化，未领取')
                if not dismiss_got(self.route):
                    return StepOutcome('bounty', False, completed_orders, detail='悬赏缉录 · 未核实领取回执，已暂停')
                completed_orders += 1
                recoveries = 0
                continue

            # 2. Empty 悬赏缉录 -> 前往万事公契栏 -> 传送/走到告示板 -> 接单.
            vacant_btn = find_first(rows, _BOUNTY_VACANT)
            if vacant_btn:
                _note(self.route, '悬赏缉录 · 当前无追踪目标，前往万事公契栏')
                if not self._click_go_to_board(vacant_btn):
                    if _try_recover('前往万事公契栏未响应'):
                        continue
                    return _pause('前往万事公契栏未响应')
                if not self._confirm_travel_and_wait():
                    if _try_recover('前往公契栏地图传送中断'):
                        continue
                    return _pause('前往公契栏地图传送中断')
                if not self._walk_to_board_and_open():
                    if _try_recover('传送后未打开万事公契栏'):
                        continue
                    _note(self.route, '悬赏缉录 · 传送后未打开万事公契栏，请靠近告示板后重试')
                    return _pause('传送后未打开万事公契栏')
                continue

            # 3. On 万事公契栏 -> pick & accept a poster.
            if _is_bounty_board_page(rows):
                if not self._take_from_board(expect_board=True):
                    if self._board_state != 'empty':
                        return _pause('未确认海报或接取结果')
                    _note(self.route, '悬赏缉录 · 万事公契栏暂无可接悬赏')
                    break
                continue

            # 4. Track / combat / clue / accept buttons (check track_btn before clue_btn so 追踪调查 is never misread as 调查).
            track_btn = _bounty_button(rows, _BOUNTY_TRACK)
            if track_btn:
                if not _bounty_track(rows):
                    return _pause('未确认悬赏追踪页面')
                if not self._click_caption(track_btn, _BOUNTY_TRACK, check=lambda _, words: _bounty_track(words)):
                    continue
                if self._confirm_travel_and_wait():
                    if hasattr(self.route, 'plan'):
                        self._engage_tracked_target()
                    continue
                if _try_recover('追踪目标传送中断'):
                    continue
                return _pause('追踪目标传送中断')

            fight_btn = _find_bounty_fight(rows)
            if fight_btn:
                _caption(self.route, fight_btn, wait_s=0.8)
                if callable(self.combat_hook):
                    self.combat_hook(self.route, 'bounty_fight')
                continue

            clue_btn = _find_bounty_clue(rows)
            if clue_btn:
                _caption(self.route, clue_btn, wait_s=0.6)
                continue

            accept_btn = _find_bounty_accept(rows)
            if accept_btn:
                target = self._board_target(img, rows)
                if target is None or target.kind != 'detail' or not self._press_board(target):
                    return _pause('未确认悬赏令详情')
                if not self._open_case_after_accept():
                    return _pause('未核实悬赏令回执，未重复接取')
                continue

            # 5. On 悬赏缉录 with active bounty but side panel closed -> click main target or lead portrait.
            if _is_bounty_case_page(rows):
                if find_first(rows, _BOUNTY_LOCKED, x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE):
                    _panel_back(self.route, wait_s=0.6)
                    img, lead_rows = _bounty_frame(self.route)
                    leads = _detect_lead_portraits(img, lead_rows)
                    opened = False
                    for lx, ly in leads:
                        _note(self.route, f'悬赏缉录 · 查看前置目标 ({lx}, {ly})')
                        def same_portrait(fresh, words):
                            return _is_bounty_case_page(words) and any(
                                hypot(x-lx, y-ly) <= 12 for x, y in _detect_lead_portraits(fresh, words))
                        _click(self.route, (lx, ly), same_portrait, .7)
                        p_rows = _read_words(self.route)
                        if find_first(p_rows, _BOUNTY_TRACK, x_range=BOUNTY_BTN_X_RANGE, y_range=BOUNTY_BTN_Y_RANGE):
                            opened = True
                            break
                        _panel_back(self.route, wait_s=0.5)
                    if opened:
                        continue
                    return _pause('未能确认前置目标')
                target = _case_target(rows)
                case_waits += 1
                if case_waits > 10:
                    return StepOutcome('bounty', False, completed_orders, detail='悬赏缉录 · 目标详情未打开，已暂停')
                if not target or case_attempts >= 2 or (case_attempts and case_waits <= 4):
                    self.route.wait(.28)
                    continue
                if self._verified_click(target, '悬赏缉录 · 查看当前悬赏目标', _case_target):
                    case_attempts += 1
                continue

            if _try_recover('当前画面未识别到悬赏控件'):
                continue
            return StepOutcome('bounty', False, completed_orders, detail='悬赏缉录 · 未能确认当前阶段，已暂停')
        else:
            return StepOutcome('bounty', False, completed_orders, detail='悬赏缉录 · 未核实结束页，已暂停')

        _home(self.route)
        return StepOutcome(
            'bounty', True, completed_orders, skipped=(completed_orders == 0),
            detail=f'悬赏缉录完成 {completed_orders} 单' if completed_orders else '悬赏缉录无可执行委托'
        )


class StreetHuntRunner:
    """State machine for 街头狩猎 (自动刷狼人) with straight-line patrol & passerby exclusion."""

    def __init__(self, route, *, target_kills: int = 3, max_cycles: int = 20,
                 timeout_s: float = 240.0, patrol_leg_s: float = .7, combat_hook=None,
                 max_stalled_legs: int = 6, max_idle_cycles: int = 6):
        self.route = route
        self.target_kills = target_kills
        self.max_cycles = max_cycles
        self.timeout_s = timeout_s
        self.patrol_leg_s = patrol_leg_s
        self.combat_hook = combat_hook
        self.excluded_passers = 0
        self.guard = hunt_guard.StreetHuntGuard(
            max_stalled_legs=max_stalled_legs,
            max_idle_cycles=max_idle_cycles,
        )

    def _patrol_step(self, cycle_idx: int) -> None:
        # Route.send takes a 720p point and a post-input delay. “hold” is a
        # mouse action, and “near” is another forward pulse.
        self.route.send('walk' if cycle_idx % 2 == 0 else 'back', (), self.patrol_leg_s)

    def _battle(self, before, deadline):
        previous = sample = None
        blocked = False
        weak_seen = False

        def exit_check(img):
            nonlocal previous, sample, blocked, weak_seen
            if time.monotonic() >= deadline:
                return 'timeout'
            # Route.battle can ask twice about one frame as it returns to the
            # world. Only independent observations can confirm a counter.
            if img is None or img is sample:
                return None
            sample = img
            rows = normalize_words(self.route.reader.words(img, 0, 0, 1280, 720))
            result = _hunt_settlement(rows)
            if result:
                return result
            is_weak = hunt_guard.has_weak_settlement(rows) or bool(
                find_first(rows, _BOUNTY_RESULT_DONE + _BOUNTY_RESULT_STEP))
            if is_weak:
                weak_seen = True
            blocked = _hunt_settlement_veto(rows) or is_weak or bool(_street_redline(rows))
            current = None if blocked else _hunt_counter(rows)
            if before and current and previous == current == (before[0] + 1, before[1]):
                return 'progress'
            previous = current

        if callable(self.combat_hook):
            result = self.combat_hook(self.route, 'street_hunt')
        elif callable(getattr(self.route, 'battle', None)):
            # Route.battle also observes manual combat. Its “world” result
            # requires a confirmed combat HUD followed by a return to the world.
            result = self.route.battle(exit_check=exit_check)
        else:
            return False
        if result == 'world':
            if not before:
                return sample is not None and not blocked and not weak_seen
            # With a known objective, an unchanged count contradicts a kill.
            for _ in range(4):
                self.route.wait(.3)
                result = exit_check(self.route.frame())
                if result:
                    break
        return result in ('victory', 'progress')

    def _interact(self, img, rows):
        options = [(t, x, y) for t, x, y in rows if 665 <= x <= 925 and abs(y-375) < 21]
        if len(options) != 1 or game_text.token(options[0][0]) not in _HUNT_INTERACT:
            return None
        reader = self.route.reader if getattr(img, 'ndim', None) == 3 else None
        return options[0] if vision.interaction_badge(img, reader, rows) else None

    def run(self) -> StepOutcome:
        deadline = time.monotonic() + self.timeout_s
        kills = legs = 0
        pending_result = dismissed = False
        # A persisting interaction or dismissal is still the same NPC.
        last_interaction = None

        def paused(reason):
            return StepOutcome('street_hunt', False, kills,
                               detail=f'街头狩猎 · {reason}，已核实击杀 {kills} 只（排除路人 {self.excluded_passers} 名）')

        for _ in range(self.max_cycles):
            if getattr(self.route, 'stop', None) and self.route.stop.is_set():
                return paused('已停止')
            if time.monotonic() >= deadline:
                return paused('超时')

            img, rows = _bounty_frame(self.route)
            result = _hunt_settlement(rows)
            if result == 'redline':
                return paused('触发安全红线')
            if result == 'failed':
                return paused('战斗失败')
            if result == 'victory':
                # Only clear a victory screen belonging to our previous fight.
                self.guard.clear_active_identity()
                close = _hunt_control(rows, ('确认', '继续'))
                if pending_result and close and not dismissed and not find_first(rows, ('取消', '放弃')):
                    _click_button(self.route, close, check=lambda _, r: (
                        _hunt_settlement(r) == 'victory' and not find_first(r, ('取消', '放弃'))))
                    dismissed = True
                else:
                    self.route.wait(.3)
                continue
            if (not rows or bounty_flow.has_modal(rows)
                    or _hunt_result_present(rows)
                    or any(isinstance(t, str) and game_text.token(t) in ('继续', '放弃') for t, _, _ in rows)):
                self.guard.clear_active_identity()
                stop_dec = self.guard.note_wait()
                if stop_dec:
                    return paused(stop_dec.reason)
                self.route.wait(.3)
                continue

            clue_dec = self.guard.evaluate_clue(rows, pending_result=pending_result, last_interaction=last_interaction)
            if clue_dec is not None:
                if clue_dec.action == 'stop':
                    return paused(clue_dec.reason)
                if clue_dec.action == 'exclude' and clue_dec.control:
                    _click_button(
                        self.route, clue_dec.control, wait_s=.5, redline=_street_redline,
                        check=lambda fresh, r: self.guard.confirm_action(
                            'exclude', clue_dec.control, r,
                            expected_fingerprint=clue_dec.fingerprint,
                            fresh_img=fresh, stale_img=img,
                            pending_result=pending_result, last_interaction=last_interaction,
                            has_modal=bool(bounty_flow.has_modal(r)
                                           or any(isinstance(t, str) and game_text.token(t) in ('继续', '放弃') for t, _, _ in r)),
                            has_redline=bool(_street_redline(r)),
                            has_result=_hunt_result_present(r),
                        ),
                    )
                    self.excluded_passers += 1
                    self.guard.record_excluded(
                        clue_dec.fingerprint, from_active_inspect=(last_interaction == 'inspect'))
                    last_interaction = 'exclude'
                    continue
                if clue_dec.action == 'engage' and clue_dec.control:
                    _click_button(
                        self.route, clue_dec.control, wait_s=.7, redline=_street_redline,
                        check=lambda fresh, r: self.guard.confirm_action(
                            'engage', clue_dec.control, r,
                            expected_fingerprint=clue_dec.fingerprint,
                            fresh_img=fresh, stale_img=img,
                            pending_result=pending_result, last_interaction=last_interaction,
                            has_modal=bool(bounty_flow.has_modal(r)
                                           or any(isinstance(t, str) and game_text.token(t) in ('继续', '放弃', '取消') for t, _, _ in r)),
                            has_redline=bool(_street_redline(r)),
                            has_result=_hunt_result_present(r),
                        ),
                    )
                    self.guard.clear_active_identity()
                    if not self._battle(_hunt_counter(rows), deadline):
                        return paused('未核实战斗结果')
                    kills += 1
                    self.guard.note_progress()
                    pending_result, dismissed = True, False
                    last_interaction = None
                    if kills >= self.target_kills:
                        break
                    continue
                stop_dec = self.guard.note_wait()
                if stop_dec:
                    return paused(stop_dec.reason)
                self.route.wait(.3)
                continue

            interact = self._interact(img, rows)
            if interact:
                i_dec = self.guard.evaluate_interact(interact, rows, last_interaction=last_interaction)
                if i_dec.action == 'interact':
                    _press_interact(self.route, wait_s=.7, check=lambda new, r: (
                        not _street_redline(r)
                        and not bounty_flow.has_modal(r)
                        and not _hunt_result_present(r)
                        and not any(isinstance(t, str) and game_text.token(t) in ('继续', '放弃', '取消') for t, _, _ in r)
                        and not hunt_guard.has_settlement_veto(r)
                        and self._interact(new, r) and _same_button(r, interact)
                        and self.guard.confirm_interact_target(
                            interact, r, expected_fingerprint=i_dec.fingerprint,
                            fresh_img=new, stale_img=img)))
                    self.guard.note_progress()
                    last_interaction = 'inspect'
                    pending_result = False
                    continue
                if i_dec.action == 'wait':
                    stop_dec = self.guard.note_wait()
                    if stop_dec:
                        return paused(stop_dec.reason)
                    self.route.wait(.3)
                    continue
                # i_dec.action == 'patrol': suppressed revisit -> fall through to patrol step
            if getattr(img, 'ndim', None) == 3:
                from daily_vision import navigation
                if navigation(img) != 'world':
                    stop_dec = self.guard.note_wait()
                    if stop_dec:
                        return paused(stop_dec.reason)
                    self.route.wait(.3)
                    continue
            pending_result = False
            last_interaction = None
            stall_dec = self.guard.note_patrol_leg(img)
            if stall_dec:
                return paused(stall_dec.reason)
            self._patrol_step(legs)
            legs += 1
        else:
            return paused('巡逻次数已用完，未达到目标')

        return StepOutcome('street_hunt', True, kills,
                           detail=f'街头狩猎击杀 {kills} 只（排除路人 {self.excluded_passers} 名）')


def run_bounty(route, **kwargs) -> StepOutcome:
    return BountyRunner(route, **kwargs).run()


def run_street_hunt(route, **kwargs) -> StepOutcome:
    return StreetHuntRunner(route, **kwargs).run()
