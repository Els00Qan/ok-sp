"""Real-time open-world exploration assist: auto-grapple, auto-F interact, and map fast-travel.

Strictly pure-visual (OCR + existing vision helpers), opt-in (all toggles default False),
and guarded by shared spending/auth/dialogue redlines.
"""
from __future__ import annotations

from dataclasses import dataclass
import time

import game_text
from daily_extras import find_first, has_redline, normalize_words

_GRAPPLE_PROMPTS = ('钩索', '抓钩', '飞索', '使用钩索', 'grapple', 'hook')
_SAFE_INTERACT = (
    '拾取', '采集', '调查', '开启', '宝箱', '打开', '收集', '触碰', '激活',
    '传送点', '思维图钉', '锚点', '碎片', '调查点', 'pickup', 'collect', 'open', 'chest',
)
_BLOCKED_INTERACT = (
    '商店', '商城', '购买', '消耗', '充值', '破幕', '对话', '交谈', '聊天',
    '退出', '离开', '重置', '删除', '交付', '提交', '售卖', '出售', '放弃',
    'shop', 'store', 'buy', 'talk', 'speak', 'exit', 'leave', 'delete',
)
_FAST_TRAVEL_BTN = ('快速移动', '快速传送', '传送', 'fasttravel', 'teleport')
_MAP_ANCHORS = ('地图', '大地图', '区域', '筛选', '追踪', '快速移动', '快速传送', 'map')


@dataclass(frozen=True)
class AssistAction:
    kind: str  # 'grapple' | 'interact' | 'fast_travel'
    key: str = ''
    point: tuple[int, int] | None = None
    detail: str = ''


def is_safe_interact_row(text: str) -> bool:
    """Allow only benign open-world pickups/chests/waypoints; block shops, talks, and exits."""
    tok = game_text.token(text)
    if not tok:
        return False
    if has_redline([(text, 640, 360)]):
        return False
    if any(game_text.token(b) in tok for b in _BLOCKED_INTERACT):
        return False
    return any(game_text.token(s) in tok for s in _SAFE_INTERACT)


class ExploreAssist:
    """Stateless-per-frame real-time helper with per-action cooldowns."""

    def __init__(self, *, grapple_key: str = 't', interact_key: str = 'f',
                 grapple_cd: float = 1.2, interact_cd: float = 0.65, travel_cd: float = 1.8):
        self.grapple_key = grapple_key
        self.interact_key = interact_key
        self.grapple_cd = grapple_cd
        self.interact_cd = interact_cd
        self.travel_cd = travel_cd
        self._last_at: dict[str, float] = {}

    def _ready(self, kind: str, cd: float, now: float) -> bool:
        return (now - self._last_at.get(kind, 0.0)) >= cd

    def _mark(self, kind: str, now: float) -> None:
        self._last_at[kind] = now

    def evaluate(self, rows, *, in_combat: bool = False,
                 auto_grapple: bool = False, auto_interact: bool = False,
                 fast_travel: bool = False, interact_badge_ok: bool = True,
                 now: float | None = None) -> AssistAction | None:
        """Inspect normalized 720p OCR rows and return at most one safe AssistAction."""
        if in_combat:
            return None
        norm = normalize_words(rows)
        if not norm or has_redline(norm):
            return None
        ts = time.monotonic() if now is None else now

        # 1. Map fast travel (right-hand panel button when map is open).
        if fast_travel and self._ready('fast_travel', self.travel_cd, ts):
            if find_first(norm, _MAP_ANCHORS):
                btn = find_first(norm, _FAST_TRAVEL_BTN, x_range=(860, 1275), y_range=(480, 715))
                if btn:
                    self._mark('fast_travel', ts)
                    return AssistAction('fast_travel', point=(btn[1], btn[2]),
                                        detail=f'地图快传 · {btn[0]}')

        # 2. Auto grapple (center-screen grapple prompt).
        if auto_grapple and self._ready('grapple', self.grapple_cd, ts):
            hit = find_first(norm, _GRAPPLE_PROMPTS, x_range=(420, 880), y_range=(240, 560))
            if hit:
                self._mark('grapple', ts)
                return AssistAction('grapple', key=self.grapple_key,
                                    detail=f'自动钩索 · {hit[0]}')

        # 3. Auto F interact (safe exploration pickups/chests/waypoints beside F badge).
        if auto_interact and interact_badge_ok and self._ready('interact', self.interact_cd, ts):
            for text, x, y in norm:
                if 620 <= x <= 960 and 320 <= y <= 440 and is_safe_interact_row(text):
                    self._mark('interact', ts)
                    return AssistAction('interact', key=self.interact_key,
                                        detail=f'自动交互 · {text}')

        return None
