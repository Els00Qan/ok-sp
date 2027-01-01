"""Conservative event choices shared by the offline reviewer and live hotel reader."""
from __future__ import annotations

from dataclasses import dataclass
import re

import hotel_events as events

# Single source of truth for the 5 preserved locally verified free-choice groups.
MEALS: tuple[str, ...] = ('食肉者狂欢', '减脂沙拉')
LUGGAGE: tuple[str, ...] = ('华贵行李箱', '破旧行李箱')
GUEST: tuple[str, ...] = ('无能为力', '建议住下')
QUIZ: tuple[str, ...] = ('参与竞答', '反向竞答')
FRIEND: tuple[str, ...] = ('低风险的债券', '中风险的指数', '高风险的期货')
FREE_CHOICE_GROUPS: tuple[tuple[str, ...], ...] = (MEALS, LUGGAGE, GUEST, QUIZ, FRIEND)
ALL_FREE_CHOICES: tuple[str, ...] = MEALS + LUGGAGE + GUEST + QUIZ + FRIEND

FRIEND_LINE = '很显然，你并不认识这位“老朋友”，他的投资建议，自然也要慎重看待。'
GUEST_LINE = '求求你帮帮我，带我出去吧，我要出去！快！'
QUIZ_INTRO = '只要您能连续答对题目，丰厚的奖励将不断送到您的房间！'
MENU_LINE = (
    '第一种是肉香四溢，能让您的灵魂都颤抖的“食肉者狂欢”套餐！'
    '第二种是清爽利落，能让头脑保持清醒的“减脂沙拉”套餐。您的选择是？'
)
LUGGAGE_LINE_RE = re.compile(
    r'[一-]?件是镶嵌着家徽浮雕的华贵行李箱，[一-]?件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件[？?]'
)
LUGGAGE_NORMALIZED_LINE = '华贵行李箱和破旧行李箱'

# Explicit spend, currency, loss, combat, gamble, checkout, and shop/modal risk terms.
RISK_LINE_TERMS: tuple[str, ...] = (
    '付费', '付钱', '扣费', '扣除', '充值', '商城', '下注', '赌注', '损失', '失去',
    '银币', '金币', '代币', '体力', '精力', '生命值', '血量', '战斗',
    '退房', '结算', '惩罚', '投降', '有代价', '可能失败', '触发战斗',
)

# Non-event UI / shop / selection headers that must never be mistaken for an event speaker.
REJECT_SPEAKER_TERMS: tuple[str, ...] = (
    '商店', '补给商店', '商城', '退房', '结算',
    '纪念品选择', '礼宾卡选择', '催化剂选择', '确认购买',
)

# Signed numeric deltas, currency prefixes, or explicit cost/stat/percentage quantities.
COST_NUMBER_RE = re.compile(
    r'(?:[-+¥￥$−＋－]\s*\d+|\d+\s*(?:银币|金币|代币|元|点|%|％|精力|体力|生命|血量))'
)


@dataclass(frozen=True)
class VerifiedChoiceMatch:
    """Result of matching one of the 5 locally verified free-choice events."""
    index: int
    choice_label: str
    normalized_line: str
    group: tuple[str, ...]


@dataclass(frozen=True)
class EventSafetyReport:
    """Read-only safety classification for a hotel random event frame."""
    decision: str          # 'allow_verified_free' | 'allow_indexed' | 'manual_risk' | 'manual_unverified'
    choice_index: int | None
    label: str
    reasons: tuple[str, ...] = ()


def choice_group_for(choice_text: str | None) -> tuple[str, ...]:
    """Return the verified free-choice tuple containing ``choice_text``, or ``()``."""
    if not choice_text:
        return ()
    for group in FREE_CHOICE_GROUPS:
        if choice_text in group:
            return group
    return ()


def match_verified_free_choice(
    speaker: str | None,
    line: str | None,
    choices: tuple[str, ...],
    *,
    guest: bool | None = None,
) -> VerifiedChoiceMatch | None:
    """Shared exact matcher for the 5 preserved verified free-choice events.

    When ``guest`` is ``True`` or ``False`` (runtime PhoneEvent), enforces the
    in-person guest vs. phone-call routing split; when ``None`` (offline read-only
    classification), checks all 5 verified rules identically.
    """
    sp = (speaker or '').strip()
    ln = (line or '').strip()
    opts = tuple(choices)

    if guest is not False:
        if sp == '主持人' and ln == QUIZ_INTRO and opts == QUIZ:
            return VerifiedChoiceMatch(1, '竞答方式', ln, QUIZ)
        if sp == '迷路的客人' and ln == GUEST_LINE and opts == GUEST:
            return VerifiedChoiceMatch(1, '客人去向', ln, GUEST)
        if guest is True:
            return None

    if sp == '希尔伯特旅馆' and ln in (FRIEND_LINE, FRIEND_LINE[:-1]) and opts == FRIEND:
        return VerifiedChoiceMatch(0, '老朋友的建议', FRIEND_LINE, FRIEND)
    if sp == '地狱厨神' and ln == MENU_LINE and opts == MEALS:
        return VerifiedChoiceMatch(0, '免费套餐', ln, MEALS)
    if sp == '行李寄存处' and opts == LUGGAGE and LUGGAGE_LINE_RE.fullmatch(ln):
        return VerifiedChoiceMatch(0, '行李箱', LUGGAGE_NORMALIZED_LINE, LUGGAGE)
    return None


def is_rejected_speaker(speaker: str | None) -> bool:
    """Return True if speaker matches a non-event shop, checkout, or card-selection UI title."""
    if not speaker:
        return False
    text = str(speaker).strip()
    return any(term in text for term in REJECT_SPEAKER_TERMS)


def has_risk_text(text: str | None) -> bool:
    """Return True if dialogue or option text contains explicit cost, spend, loss, or combat risk."""
    if not text:
        return False
    s = str(text)
    if COST_NUMBER_RE.search(s):
        return True
    return any(term in s for term in RISK_LINE_TERMS)


def classify_event_safety(
    speaker: str | None,
    line: str | None,
    options: tuple[str, ...] | list[str] = (),
) -> EventSafetyReport:
    """Read-only offline classifier reusing ``match_verified_free_choice``.

    - Never returns a guessed option index for unverified or risky events.
    - Never chooses randomly, never defaults to index 0, never accepts loss/cost/combat.
    """
    sp = (speaker or '').strip()
    ln = (line or '').strip()
    opts = tuple(str(o).strip() for o in options if str(o).strip())

    if len(opts) != len(options):
        return EventSafetyReport('manual_unverified', None, '选项不完整')
    if is_rejected_speaker(sp):
        return EventSafetyReport('manual_risk', None, '非事件界面标题', (f'说话人命中拦截词: {sp}',))

    matched = match_verified_free_choice(sp, ln, opts, guest=None)
    if matched is not None:
        return EventSafetyReport('allow_verified_free', matched.index, matched.choice_label, ('命中已核实免费选项',))

    # Matching the entire row sequence and prompt is mandatory. Do not let
    # an unrecognised variant of a legacy menu bypass its local checks.
    event = events.identify(sp, ln, opts)
    if event is not None and opts not in FREE_CHOICE_GROUPS:
        if event.preferred is None:
            return EventSafetyReport('manual_risk', None, event.caption, (event.reason,))
        # The question of 204 mentions *not* checking out. This exception
        # applies only to the exact known prompt. A changed word is rejected.
        checked = ln.replace('不退房', '') if event.id == 204 else ln
        if not has_risk_text(checked):
            return EventSafetyReport('allow_indexed', event.preferred, event.caption,
                                     ('已核对事件、全部选项及分支限制',))

    reasons: list[str] = []
    if has_risk_text(ln):
        reasons.append('对白含费用/损失/战斗或数值风险')
    for opt in opts:
        if has_risk_text(opt) or opt.isdigit():
            reasons.append(f'选项含风险或数值: {opt}')
    if reasons:
        return EventSafetyReport('manual_risk', None, '高风险或含代价事件', tuple(reasons))

    return EventSafetyReport(
        'manual_unverified',
        None,
        '未核实事件（仅只读观察，不自动点选）',
        ('缺少本机实录核验，禁止猜测或盲点首项',),
    )
