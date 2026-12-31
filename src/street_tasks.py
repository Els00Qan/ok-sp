"""Pure-visual state machines for Bounty Board (悬赏缉录) and Street Hunt (街头狩猎/刷狼人).

Uses OCR text anchors, strict spending/auth redline checks from ``daily_extras``,
straight-line back-and-forth patrol (avoiding circular wall-stuck loops), and
clue-based passerby exclusion before engaging werewolf targets.
"""
from __future__ import annotations

from dataclasses import dataclass
import time

import game_text
from daily_extras import StepOutcome, dismiss_got, find_first, has_redline, normalize_words

# --- Bounty Board (悬赏缉录) OCR phrases ---
_BOUNTY_ENTRY = ('悬赏缉录', '公契栏', '悬赏', '委托悬赏', 'bounty')
_BOUNTY_ACCEPT = ('接取悬赏', '接受委托', '接取', '接受', '前往追踪', '追踪', 'accept')
_BOUNTY_CLUE = ('观察', '调查', '查验线索', '确认线索', '提交线索', '线索', 'inspect')
_BOUNTY_FIGHT = ('开始悬赏', '大悬赏', '迎战', '进入战斗', '挑战', '讨伐', 'start')
_BOUNTY_CLAIM = ('领取奖励', '一键领取', '领取悬赏', '领取', '结算确认', '完成委托', 'claim')
_BOUNTY_DONE = ('今日悬赏已完成', '暂无悬赏', '已全部完成', '剩余次数0', '0/3')

# --- Street Hunt (街头狩猎 / 刷狼人) OCR phrases ---
_HUNT_INTERACT = ('盘问', '查验', '调查', '交谈', '对话', '观察', '交互', 'interact')
_HUNT_EXCLUDE = ('排除', '放行', '取消', '离开', '告辞', '不是目标', '继续搜寻', 'leave')
_HUNT_ENGAGE = ('揭发', '揭穿', '逮捕', '攻击', '讨伐', '进入战斗', '击杀', '暴露', 'attack')
_HUNT_SETTLE = ('狩猎完成', '战斗胜利', '确认', '继续', 'victory')
HUNT_EXPOSE_XY = (647, 602)

WEREWOLF_CLUES = (
    '狼人', '骨骼粗壮', '危险等级', '可能遭遇', 'warning', '疯狂', '敏锐',
    '獠牙', '利爪', '兽毛', '血腥', '银器反应', '银光灼伤',
    '瞳孔异常', '夜行异常', '伪装破绽', '破绽', '异常体征', '怪物', '狼嚎',
)
PASSERBY_CLUES = (
    '普通市民', '无异常', '体征正常', '表情自然', '普通路人', '路人', '清白', '并非目标', '正常居民',
)


@dataclass(frozen=True)
class ClueVerdict:
    kind: str  # 'werewolf' | 'passerby' | 'unknown'
    matched: tuple[str, ...] = ()


def classify_clue_lines(texts: list[str] | tuple[str, ...]) -> ClueVerdict:
    """Classify OCR clue dialogue lines into werewolf, passerby, or unknown.

    Werewolf/anomaly indicators take priority over generic passerby phrases when
    both appear (e.g. '看似普通市民，但袖口有血腥与兽毛').
    """
    joined = ''.join(game_text.token(t) for t in texts if isinstance(t, str))
    if not joined:
        return ClueVerdict('unknown')

    wolf_hits = tuple(k for k in WEREWOLF_CLUES if game_text.token(k) in joined)
    if wolf_hits:
        return ClueVerdict('werewolf', wolf_hits)

    passer_hits = tuple(k for k in PASSERBY_CLUES if game_text.token(k) in joined)
    if passer_hits:
        return ClueVerdict('passerby', passer_hits)

    return ClueVerdict('unknown')


def _read_words(route, region: tuple[int, int, int, int] = (0, 0, 1280, 720)) -> list[tuple[str, int, int]]:
    img = route.frame()
    if img is None:
        return []
    x1, y1, x2, y2 = region
    return normalize_words(route.reader.words(img, x1, y1, x2, y2))


def _click(route, x: int, y: int, wait_s: float = 0.6) -> None:
    if hasattr(route, 'click'):
        route.click(x, y)
    else:
        route.send('click', x, y)
    if wait_s > 0:
        route.wait(wait_s)


def _home(route) -> None:
    if hasattr(route, 'home'):
        route.home()
    elif hasattr(route, 'send'):
        route.send('esc')


class BountyRunner:
    """State machine for 悬赏缉录: accept -> prereq/clue -> major bounty combat -> claim."""

    def __init__(self, route, *, max_orders: int = 3, max_steps: int = 24,
                 step_timeout_s: float = 180.0, combat_hook=None):
        self.route = route
        self.max_orders = max_orders
        self.max_steps = max_steps
        self.step_timeout_s = step_timeout_s
        self.combat_hook = combat_hook

    def _open_board(self) -> bool:
        if hasattr(self.route, 'send'):
            self.route.send('menu')
            self.route.wait(0.6)
        rows = _read_words(self.route)
        if has_redline(rows):
            return False
        hit = find_first(rows, _BOUNTY_ENTRY)
        if not hit:
            return False
        _click(self.route, hit[1], hit[2], wait_s=0.8)
        return True

    def run(self) -> StepOutcome:
        if not self._open_board():
            _home(self.route)
            return StepOutcome('bounty', True, 0, skipped=True, detail='未找到悬赏缉录入口，已跳过')

        started = time.monotonic()
        completed_orders = 0
        for _ in range(self.max_steps):
            if time.monotonic() - started > self.step_timeout_s:
                _home(self.route)
                return StepOutcome('bounty', False, completed_orders,
                                   detail=f'悬赏缉录超时，已完成 {completed_orders} 单')
            if completed_orders >= self.max_orders:
                break

            rows = _read_words(self.route)
            reason = has_redline(rows)
            if reason:
                _home(self.route)
                return StepOutcome('bounty', False, completed_orders,
                                   detail=f'悬赏页触发安全红线 ({reason})，已停止')

            if find_first(rows, _BOUNTY_DONE):
                break

            claim_btn = find_first(rows, _BOUNTY_CLAIM)
            if claim_btn:
                _click(self.route, claim_btn[1], claim_btn[2], wait_s=0.7)
                dismiss_got(self.route)
                completed_orders += 1
                continue

            fight_btn = find_first(rows, _BOUNTY_FIGHT)
            if fight_btn:
                _click(self.route, fight_btn[1], fight_btn[2], wait_s=0.8)
                if callable(self.combat_hook):
                    self.combat_hook(self.route, 'bounty_fight')
                continue

            clue_btn = find_first(rows, _BOUNTY_CLUE)
            if clue_btn:
                _click(self.route, clue_btn[1], clue_btn[2], wait_s=0.6)
                continue

            accept_btn = find_first(rows, _BOUNTY_ACCEPT)
            if accept_btn:
                _click(self.route, accept_btn[1], accept_btn[2], wait_s=0.8)
                continue

            break

        _home(self.route)
        return StepOutcome(
            'bounty', True, completed_orders, skipped=(completed_orders == 0),
            detail=f'悬赏缉录完成 {completed_orders} 单' if completed_orders else '悬赏缉录无可执行委托'
        )


class StreetHuntRunner:
    """State machine for 街头狩猎 (自动刷狼人) with straight-line patrol & passerby exclusion."""

    def __init__(self, route, *, target_kills: int = 3, max_cycles: int = 20,
                 timeout_s: float = 240.0, patrol_leg_s: float = 1.6, combat_hook=None):
        self.route = route
        self.target_kills = target_kills
        self.max_cycles = max_cycles
        self.timeout_s = timeout_s
        self.patrol_leg_s = patrol_leg_s
        self.combat_hook = combat_hook
        self.excluded_passers = 0

    def _patrol_step(self, cycle_idx: int) -> None:
        """Move in alternating straight-line legs (W / S) instead of circular loops."""
        key = 'w' if (cycle_idx % 2 == 0) else 's'
        if hasattr(self.route, 'send'):
            self.route.send('hold', key, self.patrol_leg_s)
        self.route.wait(0.35)

    def run(self) -> StepOutcome:
        started = time.monotonic()
        kills = 0
        for idx in range(self.max_cycles):
            if time.monotonic() - started > self.timeout_s:
                return StepOutcome('street_hunt', False, kills,
                                   detail=f'街头狩猎超时，已击杀 {kills} 只（排除路人 {self.excluded_passers} 名）')
            if kills >= self.target_kills:
                break

            rows = _read_words(self.route)
            reason = has_redline(rows)
            if reason:
                return StepOutcome('street_hunt', False, kills,
                                   detail=f'街头狩猎触发安全红线 ({reason})，已停止')

            # 1. If already in a clue dialogue/inspection panel, classify immediately.
            verdict = classify_clue_lines([t for t, _, _ in rows])
            if verdict.kind == 'passerby':
                self.excluded_passers += 1
                leave_btn = find_first(rows, _HUNT_EXCLUDE)
                if leave_btn:
                    _click(self.route, leave_btn[1], leave_btn[2], wait_s=0.5)
                elif hasattr(self.route, 'send'):
                    self.route.send('esc')
                    self.route.wait(0.4)
                continue

            if verdict.kind == 'werewolf':
                engage_btn = find_first(rows, _HUNT_ENGAGE)
                if engage_btn:
                    _click(self.route, engage_btn[1], engage_btn[2], wait_s=0.7)
                else:
                    # Fallback to calibrated bottom-center left-click '揭发' circle.
                    _click(self.route, HUNT_EXPOSE_XY[0], HUNT_EXPOSE_XY[1], wait_s=0.7)
                if callable(self.combat_hook):
                    won = self.combat_hook(self.route, 'street_hunt')
                    if won is False:
                        return StepOutcome('street_hunt', False, kills,
                                           detail=f'街头狩猎战斗中断，已击杀 {kills} 只')
                kills += 1
                dismiss_got(self.route)
                continue

            # 2. Check settlement toast if a fight just ended.
            settle_btn = find_first(rows, _HUNT_SETTLE)
            if settle_btn:
                _click(self.route, settle_btn[1], settle_btn[2], wait_s=0.5)
                continue

            # 3. If near an NPC with interaction prompt, trigger inspection.
            interact_btn = find_first(rows, _HUNT_INTERACT)
            if interact_btn:
                _click(self.route, interact_btn[1], interact_btn[2], wait_s=0.6)
                continue

            # 4. Otherwise advance one straight-line patrol leg.
            self._patrol_step(idx)

        return StepOutcome(
            'street_hunt', True, kills, skipped=(kills == 0),
            detail=(f'街头狩猎击杀 {kills} 只（排除路人 {self.excluded_passers} 名）'
                    if kills else f'街头狩猎未发现狼人目标（排除路人 {self.excluded_passers} 名）')
        )


def run_bounty(route, **kwargs) -> StepOutcome:
    return BountyRunner(route, **kwargs).run()


def run_street_hunt(route, **kwargs) -> StepOutcome:
    return StreetHuntRunner(route, **kwargs).run()
