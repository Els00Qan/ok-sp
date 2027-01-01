"""Red Vine 2x speed-play control and full 6-role Difficulty I-VIII campaign progression."""
from __future__ import annotations

from dataclasses import dataclass
import re

import game_text
from daily_extras import has_redline, normalize_words
from vine_roles import ROLE_POLICIES

DIFFICULTY_ROMAN = ('I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII')
MAX_DIFFICULTY = len(DIFFICULTY_ROMAN)  # 8
ALL_ROLES = tuple(sorted(ROLE_POLICIES.keys()))  # (1, 2, 3, 4, 5, 6)

_SPEED_1X = ('1x', 'x1', '1倍速', '一倍速', '1.0x')
_SPEED_2X = ('2x', 'x2', '2倍速', '二倍速', '两倍速', '2.0x')
_ROMAN_MAP = {r: idx + 1 for idx, r in enumerate(DIFFICULTY_ROMAN)}


def parse_difficulty(text: str) -> int | None:
    """Parse difficulty tier 1..8 from Roman numerals (I..VIII) or Arabic digits."""
    if not isinstance(text, str):
        return None
    clean = game_text.token(text).upper()
    if not clean:
        return None
    # Match longest Roman numeral first (VIII before VII/VI/V/I).
    for roman in reversed(DIFFICULTY_ROMAN):
        if re.search(rf'(?<![A-Z]){roman}(?![A-Z])', clean):
            return _ROMAN_MAP[roman]
    m = re.search(r'(?:难度|tier|stage|level)?([1-8])(?![0-9])', clean, re.I)
    if m:
        return int(m.group(1))
    return None


def difficulty_label(tier: int) -> str:
    if 1 <= tier <= MAX_DIFFICULTY:
        return DIFFICULTY_ROMAN[tier - 1]
    raise ValueError(f'红藤难度应为 1..{MAX_DIFFICULTY}，收到 {tier!r}')


def detect_speed_state(rows) -> tuple[str, tuple[int, int] | None]:
    """Detect whether the Red Vine table speed toggle is currently 1x or 2x."""
    norm = normalize_words(rows)
    if not norm or has_redline(norm):
        return '', None
    # Multipliers and scores elsewhere on the table can contain "2x".
    # Never turn a substring such as 12x or multiple buttons into a toggle.
    hits = []
    for label, x, y in norm:
        if not (0 <= y <= 120 and 0 <= x < 1280):
            continue
        text = game_text.token(label).replace('×', 'x')
        if text in _SPEED_1X:
            hits.append(('1x', (x, y)))
        elif text in _SPEED_2X:
            hits.append(('2x', (x, y)))
    return hits[0] if len(hits) == 1 else ('', None)


def ensure_double_speed(rows, click_fn) -> tuple[bool, bool]:
    """Return observed 2x and whether a toggle was attempted, never infer one from the other."""
    state, point = detect_speed_state(rows)
    if state == '2x':
        return True, False
    if state != '1x' or not callable(click_fn):
        return False, False
    return False, click_fn(*point) is not False


def scaled_pause(seconds: float, *, speed_2x: bool = False, floor: float = 0.08) -> float:
    """Scale table animation wait intervals cleanly when 2x play speed is active."""
    if seconds <= 0:
        return 0.0
    if not speed_2x:
        return float(seconds)
    return max(floor, round(seconds * 0.55, 3))


@dataclass(frozen=True)
class CampaignTarget:
    role: int
    role_name: str
    difficulty: int
    roman: str


class VineCampaignPlanner:
    """Plans continuous highest-unlocked-difficulty push across all 6 roles (I..VIII)."""

    def __init__(self, *, roles: tuple[int, ...] = ALL_ROLES, max_tier: int = MAX_DIFFICULTY):
        if (not roles or any(type(r) is not int or r not in ROLE_POLICIES for r in roles)
                or len(set(roles)) != len(roles)):
            raise ValueError(f'无效的角色列表: {roles!r}')
        if type(max_tier) is not int or not (1 <= max_tier <= MAX_DIFFICULTY):
            raise ValueError(f'难度上限应为 1..{MAX_DIFFICULTY}')
        self.roles = tuple(roles)
        self.max_tier = max_tier

    def highest_unlocked(self, cleared: int) -> int:
        """Highest unlocked difficulty for a role given its cleared count (0..8)."""
        return max(1, min(int(cleared) + 1, self.max_tier))

    def next_target(self, cleared_by_role: dict[int, int],
                    unlocked_roles: tuple[int, ...] | set[int] | None = None, *,
                    totals: dict[int, int] | None = None) -> CampaignTarget | None:
        """Pick the next (role, highest_unlocked_difficulty) that has not cleared max_tier yet."""
        allowed = set(self.roles) if unlocked_roles is None else (set(self.roles) & set(unlocked_roles))
        for role in self.roles:
            if role not in allowed:
                continue
            cleared = cleared_by_role.get(role, 0)
            total = (totals or {}).get(role, self.max_tier)
            if (type(cleared) is not int or type(total) is not int
                    or not 1 <= total <= self.max_tier or not 0 <= cleared <= total):
                raise ValueError('红藤角色进度无效')
            if cleared == total:
                continue
            tier = self.highest_unlocked(cleared)
            return CampaignTarget(
                role=role,
                role_name=ROLE_POLICIES[role].name,
                difficulty=tier,
                roman=difficulty_label(tier),
            )
        return None

    def record_clear(self, cleared_by_role: dict[int, int], role: int, tier: int) -> dict[int, int]:
        """Return updated progress map after clearing ``(role, tier)``."""
        if (type(role) is not int or role not in self.roles or type(tier) is not int
                or not 0 <= tier <= self.max_tier):
            raise ValueError('红藤角色进度无效')
        updated = dict(cleared_by_role)
        previous = updated.get(role, 0)
        if type(previous) is not int or not 0 <= previous <= self.max_tier:
            raise ValueError('红藤角色进度无效')
        updated[role] = max(previous, tier)
        return updated

    def verified_complete(self, cleared_by_role: dict[int, int], totals: dict[int, int]) -> bool:
        # A missing role or denominator cannot stand in for an observed clear.
        return all(type(totals.get(role)) is int and 1 <= totals[role] <= self.max_tier
                   and type(cleared_by_role.get(role)) is int and cleared_by_role[role] == totals[role]
                   for role in self.roles)
