"""Pure-visual daily reward extras, daily telegraph, and companion gifting.

All actions are strictly OCR-driven with shared spending/gacha/account redline guards
from ``game_text``. No memory hooks, DLLs, or fabricated template packs are used.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

import game_text

# Extra redline terms beyond game_text._SPEND to block gacha, paid packs, and shop purchases.
_EXTRA_REDLINE = re.compile(
    r'破幕|抽[取卡]|十连|单抽|寻访|召唤|祈愿|'
    r'哲人石|首充|累充|直购|特惠礼包|月卡购买|购买礼包|前往充值|商城|商店|补给站|'
    r'付费刷新|购买次数|消耗.{0,6}(?:石|钻|币|券)|花费|'
    r'验证码|实名认证|账号安全|请输入密码|切换账号|'
    r'gacha|summon|banner|topup|top-up|recharge|store|shop|paidpack'
)

_CLAIM_ALL = ('一键领取', '全部领取', '一键收取', '全部收取', 'claimall', 'collectall')
_CLAIM_ONE = ('领取奖励', '领取', '签到', '立即领取', '确认领取', '推演', 'claim', 'collect')
_GOT_OVERLAY = ('获得', '恭喜获得', '点击空白', '点击继续', '点击任意', '确认', 'obtained', 'tapanywhere')
_MENU_MAIL = ('邮件', '邮箱', '信箱', 'mail', 'mailbox')
_MENU_REWARDS = (
    ('reputation', ('声望', '城市声望', 'reputation')),
    ('achievement', ('成就', '侦探成就', 'achievement')),
    ('exploration', ('探索', '探索度', '区域探索', 'exploration')),
)
_EVENT_TABS = (
    ('opening_checkin', ('开幕签到', '开服签到', '每日签到', '登录奖励', '签到')),
    ('fourteen_day', ('十四日推演', '14日推演', '推演')),
)
_TELEGRAPH_ENTRY = ('每日发报', '发报', '电报', '报社', 'telegraph')
_TELEGRAPH_PAGE = ('待选讯息', '收益预估', '未完成版面选稿', '交付印版', '阅览往期')
_TELEGRAPH_UNFILLED = ('未完成版面选稿',)
_TELEGRAPH_FILL = ('自动填版', '一键填版', '填入', '选择词条', '填版', '排版')
_TELEGRAPH_SEND = ('交付印版', '确认发报', '发布', '发报', '发送', '提交', '领取银币', '领取')
_TELEGRAPH_DONE = ('今日已发报', '已发报', '已完成', '明日再来', '今日次数已用完')

# Calibrated from live 16:9 发报 layout screen (1280x720 logical coordinates).
TELEGRAPH_SLOTS = ((580, 224), (458, 505), (708, 414), (709, 598))
TELEGRAPH_CARDS = ((1114, 140), (1114, 256), (1114, 371), (1114, 486))
TELEGRAPH_SUBMIT_XY = (1107, 664)

_GIFT_ENTRY = ('赠送礼物', '同谋', '伙伴', '赠礼', '送礼', '好感', 'companion')
_GIFT_PAGE_TITLE = ('赠送礼物', '默契等级', '今日可接受', '请选择要赠送的礼物')
_GIFT_TAB = ('赠送礼物', '赠礼', '送礼', '礼物', 'gift')
_GIFT_PREF = ('喜欢', '偏好', '心仪', '红心', '最爱', 'favorite', 'liked')
_GIFT_SEND = ('赠送礼物', '赠送', '赠礼', '确认赠送', '送出', 'give', 'sendgift')
_GIFT_DONE = ('今日已达上限', '赠礼次数已满', '好感已满', '暂无礼物', '库存不足', '已满级',
              '0/3', '今日可赠送:0', '今日可赠送：0')

# Calibrated from live 16:9 赠送礼物 screen (12 bottom-left gift slots, coral-pink heart badge RGB~[255,111,111]).
_GIFT_SLOT_COUNT = 12
_GIFT_SLOT_STEP_X = 0.0492
_GIFT_BADGE_X0 = 0.041
_GIFT_BADGE_W = 0.018
_GIFT_BADGE_Y1 = 0.796
_GIFT_BADGE_Y2 = 0.822
_GIFT_SLOT_CENTER_X0 = 0.058
_GIFT_SLOT_CENTER_Y = 0.824
_GIFT_HEART_RATIO_MIN = 0.12


def detect_heart_gifts(img, *, bgr: bool = True) -> list[tuple[int, int]]:
    """Detect all heart-marked preferred gift slots on the 赠送礼物 bar.

    Returns 1280x720 logical ``(x, y)`` slot centers in left-to-right order.
    """
    if not hasattr(img, 'shape') or len(getattr(img, 'shape', ())) != 3 or img.shape[2] < 3:
        return []
    import numpy as np
    h, w = img.shape[:2]
    if h < 120 or w < 200:
        return []
    hits: list[tuple[int, int]] = []
    for slot in range(_GIFT_SLOT_COUNT):
        bx1 = int(w * (_GIFT_BADGE_X0 + slot * _GIFT_SLOT_STEP_X))
        bx2 = int(w * (_GIFT_BADGE_X0 + _GIFT_BADGE_W + slot * _GIFT_SLOT_STEP_X))
        by1 = int(h * _GIFT_BADGE_Y1)
        by2 = int(h * _GIFT_BADGE_Y2)
        if bx2 <= bx1 or by2 <= by1 or bx2 > w or by2 > h:
            continue
        patch = img[by1:by2, bx1:bx2]
        if bgr:
            b = patch[:, :, 0].astype(np.int16)
            g = patch[:, :, 1].astype(np.int16)
            r = patch[:, :, 2].astype(np.int16)
        else:
            r = patch[:, :, 0].astype(np.int16)
            g = patch[:, :, 1].astype(np.int16)
            b = patch[:, :, 2].astype(np.int16)
        mask = (
            (r >= 215) & (g >= 75) & (g <= 155) & (b >= 75) & (b <= 155)
            & (np.abs(g - b) <= 28) & ((r - g) >= 90)
        )
        if mask.size and float(mask.mean()) >= _GIFT_HEART_RATIO_MIN:
            cx = int(1280 * (_GIFT_SLOT_CENTER_X0 + slot * _GIFT_SLOT_STEP_X))
            cy = int(720 * _GIFT_SLOT_CENTER_Y)
            hits.append((cx, cy))
    return hits


def detect_heart_gift(img, *, bgr: bool = True) -> tuple[int, int] | None:
    """Return the first heart-marked gift slot center ``(x, y)`` in 1280x720 coords, or ``None``."""
    hits = detect_heart_gifts(img, bgr=bgr)
    return hits[0] if hits else None


@dataclass(frozen=True)
class StepOutcome:
    step: str
    ok: bool
    claimed: int = 0
    skipped: bool = False
    detail: str = ''


def normalize_words(rows) -> list[tuple[str, int, int]]:
    """Normalize OCR output rows into ``(text, x, y)`` tuples."""
    out: list[tuple[str, int, int]] = []
    for row in rows or ():
        if len(row) >= 3 and isinstance(row[0], str):
            out.append((row[0], int(row[1]), int(row[2])))
    return out


def has_redline(rows) -> str:
    """Return a non-empty reason if OCR rows contain any spending, gacha, or auth redline."""
    norm = normalize_words(rows)
    if not norm:
        return ''
    ident = game_text.identity_prompt(norm)
    if ident:
        return f'identity:{ident}'
    warn = game_text.warning_text(norm)
    if game_text._SPEND and re.search(game_text._SPEND, warn):
        return 'spend'
    if _EXTRA_REDLINE.search(warn):
        return 'redline'
    return ''


_ALREADY_DONE_PREFIX = ('已领', '已签', '已收', '已发', '已完', '已满', '已达', '不可领', '未达成', '未解锁', 'claimed', 'completed')


def _text_matches(raw_text: str, candidates: tuple[str, ...]) -> bool:
    tok = game_text.token(raw_text)
    if not tok:
        return False
    for cand in candidates:
        ctok = game_text.token(cand)
        if not ctok:
            continue
        if tok == ctok:
            return True
        if ctok in tok:
            # Never treat "已领取"/"已签到"/"已完成" as a match for "领取"/"签到" unless the candidate itself starts with it.
            if any(tok.startswith(p) and not ctok.startswith(p) for p in _ALREADY_DONE_PREFIX):
                continue
            return True
    return False


def find_first(rows, candidates: tuple[str, ...], *,
               x_range: tuple[int, int] | None = None,
               y_range: tuple[int, int] | None = None,
               allow_redline_row: bool = False) -> tuple[str, int, int] | None:
    """Find the first OCR box matching any candidate phrase within optional bounds."""
    for text, x, y in normalize_words(rows):
        if x_range and not (x_range[0] <= x <= x_range[1]):
            continue
        if y_range and not (y_range[0] <= y <= y_range[1]):
            continue
        if not allow_redline_row and has_redline([(text, x, y)]):
            continue
        if _text_matches(text, candidates):
            return (text, x, y)
    return None


def _read_words(route, region: tuple[int, int, int, int] = (0, 0, 1280, 720)) -> list[tuple[str, int, int]]:
    img = route.frame()
    if img is None:
        return []
    x1, y1, x2, y2 = region
    return normalize_words(route.reader.words(img, x1, y1, x2, y2))


def _click_point(route, x: int, y: int, *, wait_s: float = 0.6) -> None:
    if hasattr(route, 'click'):
        route.click(x, y)
    else:
        route.send('click', x, y)
    if wait_s > 0:
        route.wait(wait_s)


def _close_to_home(route) -> None:
    if hasattr(route, 'home'):
        route.home()
    elif hasattr(route, 'send'):
        route.send('esc')


def dismiss_got(route, max_taps: int = 3) -> int:
    """Dismiss reward-obtained overlays safely without clicking purchase prompts."""
    taps = 0
    for _ in range(max_taps):
        rows = _read_words(route)
        if not rows or has_redline(rows):
            break
        hit = find_first(rows, _GOT_OVERLAY)
        if not hit:
            break
        # Tap neutral upper-middle blank space to dismiss reward toast safely.
        _click_point(route, 640, 120, wait_s=0.45)
        taps += 1
    return taps


def _open_menu_entry(route, labels: tuple[str, ...]) -> bool:
    """Open Esc menu (if helper exists) and click the matching entry label."""
    if hasattr(route, 'send'):
        route.send('menu')
        route.wait(0.6)
    rows = _read_words(route)
    if has_redline(rows):
        return False
    hit = find_first(rows, labels)
    if not hit:
        return False
    _click_point(route, hit[1], hit[2], wait_s=0.8)
    return True


def _claim_visible_rewards(route, max_clicks: int = 6) -> tuple[int, str]:
    """Claim visible safe reward buttons on the current page."""
    claimed = 0
    for _ in range(max_clicks):
        rows = _read_words(route)
        reason = has_redline(rows)
        if reason:
            return claimed, f'blocked:{reason}'
        btn = find_first(rows, _CLAIM_ALL) or find_first(rows, _CLAIM_ONE)
        if not btn:
            break
        _click_point(route, btn[1], btn[2], wait_s=0.7)
        claimed += 1
        dismiss_got(route)
    return claimed, ''


def claim_mail(route) -> StepOutcome:
    """Claim free rewards from in-game mailbox."""
    if not _open_menu_entry(route, _MENU_MAIL):
        _close_to_home(route)
        return StepOutcome('mail', True, 0, skipped=True, detail='未找到邮件入口，已跳过')
    claimed, err = _claim_visible_rewards(route, max_clicks=4)
    _close_to_home(route)
    if err:
        return StepOutcome('mail', False, claimed, detail=f'邮件页触发安全红线 ({err})，已停止')
    return StepOutcome('mail', True, claimed, skipped=(claimed == 0),
                       detail=f'邮件领取 {claimed} 次' if claimed else '邮件无可领奖励')


def claim_menu_rewards(route) -> list[StepOutcome]:
    """Claim free rewards from Reputation, Achievement, and Exploration pages."""
    outcomes: list[StepOutcome] = []
    for key, labels in _MENU_REWARDS:
        if not _open_menu_entry(route, labels):
            _close_to_home(route)
            outcomes.append(StepOutcome(key, True, 0, skipped=True, detail=f'未找到{labels[0]}入口，已跳过'))
            continue
        claimed, err = _claim_visible_rewards(route, max_clicks=5)
        _close_to_home(route)
        if err:
            outcomes.append(StepOutcome(key, False, claimed, detail=f'{labels[0]}页触发安全红线 ({err})，已停止'))
        else:
            outcomes.append(StepOutcome(key, True, claimed, skipped=(claimed == 0),
                                        detail=f'{labels[0]}领取 {claimed} 次' if claimed else f'{labels[0]}无可领奖励'))
    return outcomes


def claim_event_checkins(route) -> StepOutcome:
    """Claim free check-in rewards (开幕签到 / 十四日推演) from 城中大事."""
    opened = False
    if hasattr(route, 'menu'):
        try:
            opened = bool(route.menu('events'))
        except Exception:
            opened = False
    if not opened:
        opened = _open_menu_entry(route, ('城中大事', '活动', 'cityevents'))
    if not opened:
        _close_to_home(route)
        return StepOutcome('event_checkin', True, 0, skipped=True, detail='未找到活动签到入口，已跳过')

    total_claimed = 0
    for _, tab_labels in _EVENT_TABS:
        rows = _read_words(route)
        reason = has_redline(rows)
        if reason:
            _close_to_home(route)
            return StepOutcome('event_checkin', False, total_claimed,
                               detail=f'活动页触发安全红线 ({reason})，已停止')
        tab = find_first(rows, tab_labels, x_range=(0, 420)) or find_first(rows, tab_labels)
        if not tab:
            continue
        _click_point(route, tab[1], tab[2], wait_s=0.7)
        claimed, err = _claim_visible_rewards(route, max_clicks=3)
        total_claimed += claimed
        if err:
            _close_to_home(route)
            return StepOutcome('event_checkin', False, total_claimed,
                               detail=f'活动签到页触发安全红线 ({err})，已停止')
    _close_to_home(route)
    return StepOutcome('event_checkin', True, total_claimed, skipped=(total_claimed == 0),
                       detail=f'活动签到领取 {total_claimed} 次' if total_claimed else '活动签到无可领奖励')


def run_extra_rewards(route) -> list[StepOutcome]:
    """Run the full Item-1 daily reward bundle (mail + reputation/achievement/exploration + event check-ins)."""
    results = [claim_mail(route)]
    results.extend(claim_menu_rewards(route))
    results.append(claim_event_checkins(route))
    return results


def _fill_telegraph_layout(route) -> None:
    """Place the top remaining 待选讯息 article into each of the 4 calibrated newspaper '+' slots."""
    top_card = TELEGRAPH_CARDS[0]
    for slot_xy in TELEGRAPH_SLOTS:
        _click_point(route, slot_xy[0], slot_xy[1], wait_s=0.35)
        _click_point(route, top_card[0], top_card[1], wait_s=0.4)


def run_telegraph(route, max_steps: int = 5) -> StepOutcome:
    """Item-2a: Auto-fill 4-slot newspaper layout and submit daily free telegraph."""
    rows = _read_words(route)
    already_on_page = bool(find_first(rows, _TELEGRAPH_PAGE))
    if not already_on_page:
        if not _open_menu_entry(route, _TELEGRAPH_ENTRY):
            _close_to_home(route)
            return StepOutcome('telegraph', True, 0, skipped=True, detail='未找到每日发报入口，已跳过')

    claimed = 0
    layout_filled = False
    for _ in range(max_steps):
        rows = _read_words(route)
        reason = has_redline(rows)
        if reason:
            _close_to_home(route)
            return StepOutcome('telegraph', False, claimed, detail=f'发报页触发安全红线 ({reason})，已停止')
        if find_first(rows, _TELEGRAPH_DONE):
            break
        if not layout_filled and find_first(rows, _TELEGRAPH_UNFILLED):
            _fill_telegraph_layout(route)
            layout_filled = True
            continue
        fill_btn = find_first(rows, _TELEGRAPH_FILL)
        if fill_btn:
            _click_point(route, fill_btn[1], fill_btn[2], wait_s=0.6)
            layout_filled = True
            continue
        # Restrict submit button search to lower half so top-left title '发报' is never clicked.
        send_btn = find_first(rows, _TELEGRAPH_SEND, y_range=(520, 720))
        if send_btn:
            _click_point(route, send_btn[1], send_btn[2], wait_s=0.8)
            claimed += 1
            dismiss_got(route)
            continue
        break

    _close_to_home(route)
    return StepOutcome('telegraph', True, claimed, skipped=(claimed == 0),
                       detail=f'每日发报完成 ({claimed} 次)' if claimed else '今日发报已完成或无可领')


def run_companion_gifts(route, *, max_gifts: int = 5, heart_detector=detect_heart_gift) -> StepOutcome:
    """Item-2b: Give liked/heart-marked in-stock gifts to companions without buying anything."""
    rows = _read_words(route)
    already_on_gift_page = bool(find_first(rows, _GIFT_PAGE_TITLE))
    if not already_on_gift_page:
        if not _open_menu_entry(route, _GIFT_ENTRY):
            _close_to_home(route)
            return StepOutcome('companion_gift', True, 0, skipped=True, detail='未找到同谋赠礼入口，已跳过')
        rows = _read_words(route)

    reason = has_redline(rows)
    if reason:
        _close_to_home(route)
        return StepOutcome('companion_gift', False, 0, detail=f'同谋页触发安全红线 ({reason})，已停止')

    if not already_on_gift_page:
        gift_tab = find_first(rows, _GIFT_TAB)
        if gift_tab:
            _click_point(route, gift_tab[1], gift_tab[2], wait_s=0.7)

    sent = 0
    for _ in range(max_gifts):
        rows = _read_words(route)
        reason = has_redline(rows)
        if reason:
            _close_to_home(route)
            return StepOutcome('companion_gift', False, sent, detail=f'赠礼页触发安全红线 ({reason})，已停止')
        if find_first(rows, _GIFT_DONE):
            break

        # Prefer calibrated visual heart-icon detector, else fall back to OCR preference labels.
        target_xy = None
        if callable(heart_detector):
            img = route.frame()
            if img is not None:
                target_xy = heart_detector(img)
        if target_xy is None:
            pref = find_first(rows, _GIFT_PREF)
            if pref:
                target_xy = (pref[1], pref[2])
        if target_xy is not None:
            _click_point(route, int(target_xy[0]), int(target_xy[1]), wait_s=0.5)
            rows = _read_words(route)
            if has_redline(rows):
                _close_to_home(route)
                return StepOutcome('companion_gift', False, sent, detail='选礼后触发安全红线，已停止')

        # Avoid clicking the top-left "赠送礼物" page title (y < 120) as a send button.
        send_btn = find_first(rows, _GIFT_SEND, y_range=(360, 720))
        if not send_btn:
            break
        _click_point(route, send_btn[1], send_btn[2], wait_s=0.7)
        sent += 1
        dismiss_got(route)

    _close_to_home(route)
    return StepOutcome('companion_gift', True, sent, skipped=(sent == 0),
                       detail=f'同谋赠礼 {sent} 次' if sent else '同谋无可赠送红心礼物或已达上限')


def summarize_outcomes(outcomes: list[StepOutcome]) -> str:
    """Format a compact Chinese summary string for UI/log reporting."""
    parts = [o.detail for o in outcomes if o.detail]
    return ' · '.join(parts) if parts else '无额外步骤'
