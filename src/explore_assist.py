"""Real-time open-world exploration assist: auto-grapple, auto-F interact, and map fast-travel.

Strictly pure-visual (OCR + existing vision helpers), opt-in (all toggles default False),
and guarded by shared spending/auth/dialogue redlines.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

import cv2
import numpy as np

import daily_vision
import game_text
import simple_combat
import vision
from daily_extras import has_redline, normalize_words

_GRAPPLE_PROMPTS = ('钩索', '抓钩', '飞索', '使用钩索', '使用抓钩', '使用飞索', 'grapple', 'hook', 'usegrapple')
_SAFE_INTERACT = re.compile(
    r'拾取|采集|调查点?|开启|打开|收集|触碰|激活|'
    r'(?:开启|打开)?(?:普通|精致|稀有|珍贵|华丽|神秘)?宝箱|'
    r'(?:拾取|收集)?碎片|(?:激活|触碰|点亮)?(?:传送点|思维图钉|锚点)|'
    r'pickup|collect|open|gather|investigate|(?:open)?chest|(?:activate)?waypoint'
)
_UNSAFE = re.compile(
    r'无法|不可(?:用|以|快速|传送|移动|操作)|不能|禁止|未开启|未开放|未激活|未发现|条件不足|已失效|'
    r'道具|物品|背包|钥匙|门票|出售|售卖|使用券|精力|体力|扣除|费用|价格|'
    r'跳过|对话|交谈|聊天|谈话|交互选项|询问|交涉|搭话|剧情|'
    r'是否|确定|确认|取消|退出|离开|重置|删除|交付|提交|上交|交出|放弃|分解|'
    r'领取|领奖|挑战|宣战|'
    r'unavailable|disabled|cannot|notavailable|locked|item|inventory|ticket|'
    r'dialog|talk|speak|skip|exit|leave|reset|delete|discard|confirm|cancel|claim'
)
_PRICE = re.compile(r'(?:\d+)?(?:银币|金币|currency|coins?|(?:travel)?fee)[:：]?\d*')
_FAST_TRAVEL_BTN = ('快速移动', '快速传送', '传送', 'fasttravel', 'teleport')


@dataclass(frozen=True)
class AssistAction:
    kind: str  # 'grapple' | 'interact' | 'fast_travel'
    key: str = ''
    point: tuple[int, int] | None = None
    detail: str = ''


def is_safe_interact_row(text: str) -> bool:
    """Positive labels must stand alone. 'Open' inside a longer command is ambiguous."""
    return bool(_SAFE_INTERACT.fullmatch(game_text.token(text)))


def _unsafe(rows):
    # 召唤马匹 is a permanent world shortcut in the lower-right HUD. Keep the
    # shared summon/spending guard everywhere else, including adjacent prompts.
    rows = [(s, x, y) for s, x, y in rows if not (
        1160 <= x <= 1265 and 568 <= y <= 589 and game_text.token(s) in ('召唤马匹', '召唤马匹v'))]
    return (has_redline(rows) or _UNSAFE.search(game_text.warning_text(rows))
            or any(_PRICE.fullmatch(game_text.token(s)) for s, _, _ in rows))


def _interaction(rows, frame, reader):
    # The active row is centred at y=375. Never fall through from an unknown
    # selected row to a safe word above or below it in the same list.
    captions = [(s, x, y) for s, x, y in rows if 657 <= x <= 978 and 314 <= y <= 436]
    if len(captions) != 1 or not is_safe_interact_row(captions[0][0]):
        return None
    text, x, y = captions[0]
    key = vision.interaction_label().upper()
    caps = [(s, u, v) for s, u, v in rows if 600 <= u <= 656 and 314 <= v <= 436]
    if not key or len(caps) > 1 or (caps and not vision.interaction_badge(frame, None, caps)):
        return None
    gray = daily_vision.gray(frame)
    if key == 'F':
        point = daily_vision._keycap(gray, threshold=.72)
        if not point:
            return None
        u, v = point
    else:
        # A remapped key cannot be inferred from the default F template.
        if not vision.interaction_badge(frame, reader, caps):
            return None
        u, v = 632, 375
    badge = gray[v-8:v+9, u-8:u+9]
    if (abs(u-631) <= 10 and abs(v-375) <= 8 and 50 <= x-u <= 285 and abs(y-v) <= 9
            and badge.max() >= 145 and badge.std() >= 23):
        return text
    return None


def _map_header(frame):
    """Check for a selected map pin and the side-panel close control independently of the button."""
    gray = daily_vision.gray(frame)
    if not simple_combat.find(gray, 'close', 1231, 44, dx=14, dy=8, threshold=.80, contrast=.70):
        return None
    # Normalized 720p maps keep the selected pin centred, including when
    # neither the title nor any other text contains the word 'map'.
    b, g, r = cv2.split(frame[326:395, 606:675, :3].astype(np.int16))
    y, x = np.ogrid[-34:35, -34:35]
    radius = x*x + y*y
    ring = (radius >= 20**2) & (radius <= 27**2)
    gold = (r > 178) & (g > 155) & (r-b > 24) & (g-b > 12)
    # Reject a broad patch of warm scenery behind a non-map menu.
    if gold[ring].mean() < gold[(radius >= 29**2) & (radius <= 34**2)].mean() + .09:
        return None
    arc = ring & gold
    if any(np.count_nonzero(arc & side) < 16 for side in (x < -13, x > 13, y < -13, y > 13)):
        return None
    title = gray[24:62, 910:1190]
    return title if title[3:-3, 8:-8].std() >= 26 else None


def _travel_button(rows, frame):
    # Include adjacent fee/qualifier boxes even if OCR split “无法” from
    # “快速移动”. Two-button layouts require a manual choice.
    buttons = [(s, x, y) for s, x, y in rows if x >= 885 and y >= 575]
    if len(buttons) != 1:
        return None
    text, x, y = buttons[0]
    if game_text.token(text) not in _FAST_TRAVEL_BTN or not (1000 <= x <= 1150 and 610 <= y <= 680):
        return None
    # Active variants are black with two fine bright rims or pale gold
    # with dark lettering. A label alone remains readable through fades.
    button = frame[y-26:y+27, x-110:x+110]
    patch = daily_vision.gray(button)
    ink = patch[15:38, 68:152]
    if ink.std() < 29:
        return None
    left, right = np.median(patch[18:35, :47]), np.median(patch[18:35, -47:])
    top, bottom = patch[:15].mean(axis=1), patch[-15:].mean(axis=1)
    # A disabled, desaturated button can retain both its text and outline.
    for edge in (button[:15], button[-15:]):
        blue, _, red = cv2.split(edge[:, :, :3].astype(np.int16))
        if np.count_nonzero((red > 108) & (red-blue >= 8), axis=1).max() < 75:
            return None
    if max(left, right) <= 42:
        enabled = min(top.max(), bottom.max()) >= 108 and ink.max() >= 178
    else:
        enabled = (min(left, right) >= 166 and ink.min() <= 130
                   and min(np.ptp(top), np.ptp(bottom)) >= 96)
    return buttons[0] if enabled else None


class ExploreAssist:
    """Keep per-action cooldowns and a cropped map title for the pre-press recheck."""

    def __init__(self, *, grapple_key: str = 't', interact_key: str = 'f',
                 grapple_cd: float = 1.2, interact_cd: float = 0.65, travel_cd: float = 1.8):
        self.grapple_key = grapple_key
        self.interact_key = interact_key
        self.grapple_cd = grapple_cd
        self.interact_cd = interact_cd
        self.travel_cd = travel_cd
        self._last_at: dict[str, float] = {}
        self._title = None

    def _ready(self, kind: str, cd: float, now: float) -> bool:
        return (now - self._last_at.get(kind, 0.0)) >= cd

    @staticmethod
    def same_seen(seen, other):
        """Compare worker observations at 1440p, allowing only small OCR jitter."""
        if not seen or not other or seen.action != other.action or seen.label != other.label:
            return False
        if seen.action == 'click':
            return (len(seen.point) == len(other.point) == 2
                    and all(abs(a-b) <= 16 for a, b in zip(seen.point, other.point)))
        return seen.action in ('F', 'grapple') and not seen.point and not other.point

    def evaluate(self, rows, *, in_combat: bool = False,
                 auto_grapple: bool = False, auto_interact: bool = False,
                 fast_travel: bool = False, interact_badge_ok: bool = True,
                 frame=None, reader=None, recheck=False,
                 now: float | None = None) -> AssistAction | None:
        """Inspect normalized 720p OCR rows and return at most one safe AssistAction."""
        if in_combat:
            return None
        norm = normalize_words(rows)
        if not norm or _unsafe(norm):
            return None
        ts = time.monotonic() if now is None else now
        valid_frame = (isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and frame.ndim == 3
                       and frame.shape[:2] == (720, 1280) and frame.shape[2] in (3, 4))

        def propose(action):
            if not recheck:
                self._last_at[action.kind] = ts
            return action

        # A new destination can reuse exactly the same button and coordinates.
        if fast_travel and valid_frame and (recheck or self._ready('fast_travel', self.travel_cd, ts)):
            btn = _travel_button(norm, frame)
            if btn:
                title = _map_header(frame)
                if title is None:
                    return None
                if recheck:
                    if (self._title is None or cv2.matchTemplate(
                            title, self._title, cv2.TM_CCOEFF_NORMED).max() < .85):
                        return None
                else:
                    self._title = title[3:-3, 8:-8].copy()
                return propose(AssistAction('fast_travel', point=(btn[1], btn[2]),
                                            detail=f'地图快传 · {btn[0]}'))

        if auto_grapple and (recheck or self._ready('grapple', self.grapple_cd, ts)):
            for text, x, y in norm:
                if 420 <= x <= 880 and 240 <= y <= 560 and game_text.token(text) in _GRAPPLE_PROMPTS:
                    return propose(AssistAction('grapple', key=self.grapple_key,
                                                detail=f'自动钩索 · {text}'))

        if (auto_interact and interact_badge_ok and valid_frame
                and (recheck or self._ready('interact', self.interact_cd, ts))):
            text = _interaction(norm, frame, reader)
            if text:
                return propose(AssistAction('interact', key=self.interact_key,
                                            detail=f'自动交互 · {text}'))
        return None
