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
_GOT_OVERLAY = ('恭喜获得', '获得道具', '获得奖励', '领取成功', 'obtained', 'itemsobtained')
_CLAIM_RECEIPT = ('已领取', '今日已签', '已签到', '已收取', '今日已签到', 'claimed', 'collected')
_EMPTY_REWARDS = ('邮件列表为空', '无更多奖励', '无可领奖励', '暂无可领取奖励', '声望已满')
_MODAL = ('取消', '放弃', '是否', '无法撤销', 'cancel', 'abandon', 'discard')
_MENU_MAIL = ('雀鸟邮件', '邮件', '邮箱', '信箱', 'mail', 'mailbox')
_MENU_REWARDS = (
    ('reputation', ('声望', '城市声望', 'reputation')),
    ('achievement', ('成就', '侦探成就', 'achievement')),
    ('exploration', ('城区探索', '探索', '探索度', '区域探索', 'exploration')),
)
# Calibrated from live 16:9 Esc Menu (1280x720): right '>' arrow to Page 2 and Page 1 landmarks.
MENU_NEXT_PAGE_XY = (1120, 343)
MENU_PREV_PAGE_XY = (160, 343)
_MENU_PAGE1_MARKERS = ('商城', '破幕', '侦探行令', '待办事项', '城中大事', '阶段计划', '脱离卡死', '能力映现', '银河商港')
_EVENT_TABS = (
    ('opening_checkin', ('开幕签到', '开服签到', '每日签到', '登录奖励', '签到')),
    ('fourteen_day', ('十四日推演', '14日推演', '推演')),
)
_TELEGRAPH_ENTRY = ('每日发报', '发报', '电报', '报社', 'telegraph')
_TELEGRAPH_PAGE = ('待选讯息', '收益预估', '未完成版面选稿', '交付印版', '阅览往期', '顺利发行', '完成工作')
_TELEGRAPH_UNFILLED = ('未完成版面选稿',)
_TELEGRAPH_FILL = ('自动填版', '一键填版', '填入', '选择词条', '填版', '排版')
_TELEGRAPH_SEND = ('交付印版', '确认发报', '发布', '发报', '发送', '提交', '领取银币', '领取')
_TELEGRAPH_FINISH = ('完成工作',)
_TELEGRAPH_DONE = ('今日已发报', '已发报', '每日发报已完成')

# Calibrated from live 16:9 发报 layout screen (1280x720 logical coordinates).
TELEGRAPH_SLOTS = ((580, 224), (458, 505), (708, 414), (709, 598))
TELEGRAPH_CARDS = ((1114, 140), (1114, 256), (1114, 371), (1114, 486))
TELEGRAPH_SUBMIT_XY = (1107, 664)

_GIFT_ENTRY = ('赠送礼物', '同谋', '伙伴', '赠礼', '送礼', '好感', 'companion')
_GIFT_PAGE_TITLE = ('赠送礼物', '今日可赠送', '今日可接受', '请选择要赠送的礼物')
_GIFT_TAB = ('赠送礼物', '赠礼', '送礼', '礼物', 'gift')
_GIFT_PREF = ('喜欢', '偏好', '心仪', '红心', '最爱', 'favorite', 'liked')
_GIFT_SEND = ('赠送礼物', '赠送', '赠礼', '确认赠送', '送出', 'give', 'sendgift')
_GIFT_DONE = ('今日已达上限', '赠礼次数已满', '好感已满', '暂无礼物', '库存不足', '已满级')

# Calibrated from live 16:9 同谋侧写 page and Xicheng-Z/ok-sp gift_ui.py (1280x720 logical coordinates).
GIFT_TOP_AVATARS = (
    (326, 41), (406, 41), (487, 41), (568, 41),
    (650, 41), (729, 41), (817, 41), (887, 41),
)
GIFT_NEXT_E_XY = (932, 41)
GIFT_ROSTER_XY = (1073, 41)
GIFT_ROSTER_BACK_XY = (1231, 41)
GIFT_ROSTER_CELLS = tuple(
    (68 + 96 * col, 125 + 110 * row) for row in range(5) for col in range(4)
)
GIFT_INVITE_XY = (544, 196)
GIFT_PROGRESS_X_RANGE = (380, 520)
GIFT_PROGRESS_Y_RANGE = (265, 325)
GIFT_CONFIRM_X_RANGE = (620, 880)
GIFT_CONFIRM_Y_RANGE = (380, 480)
GIFT_OPTIONS_X_RANGE = (640, 880)
GIFT_OPTIONS_Y_RANGE = (280, 520)
GIFT_TALK_X_RANGE = (880, 1150)
GIFT_TALK_Y_RANGE = (320, 520)
GIFT_BLANK_XY = (640, 661)

# Calibrated from live 16:9 赠送礼物 screen (12 bottom-left gift slots, coral-pink heart badge RGB~[255,111,111]).
_GIFT_SLOT_COUNT = 12
_GIFT_SLOT_STEP_X = 0.0492
_GIFT_BADGE_X0 = 0.041
_GIFT_BADGE_W = 0.018
_GIFT_BADGE_Y1 = 0.796
_GIFT_BADGE_Y2 = 0.822
_GIFT_BAR_X0 = 0.044
_GIFT_BAR_W = 0.028
_GIFT_BAR_Y1 = 0.858
_GIFT_BAR_Y2 = 0.864
_GIFT_SLOT_CENTER_X0 = 0.058
_GIFT_SLOT_CENTER_Y = 0.824
_GIFT_HEART_RATIO_MIN = 0.12


def detect_heart_gifts(img, *, bgr: bool = True, _hdr_retry: bool = False) -> list[tuple[int, int]]:
    """Detect usable heart-marked preferred gift slots on the 赠送礼物 bar.

    Returns 1280x720 logical ``(x, y)`` slot centers in left-to-right order.
    Skips dim/unusable slots whose bottom rarity bar is greyed out (matching ok-sp gift_ui.cards).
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
        if not (mask.size and float(mask.mean()) >= _GIFT_HEART_RATIO_MIN):
            continue
        # Check bottom rarity bar brightness on real frames: dim bars mean unusable/out-of-stock.
        rx1 = int(w * (_GIFT_BAR_X0 + slot * _GIFT_SLOT_STEP_X))
        rx2 = int(w * (_GIFT_BAR_X0 + _GIFT_BAR_W + slot * _GIFT_SLOT_STEP_X))
        ry1 = int(h * _GIFT_BAR_Y1)
        ry2 = int(h * _GIFT_BAR_Y2)
        if rx2 > rx1 and ry2 > ry1 and rx2 <= w and ry2 <= h:
            bar = img[ry1:ry2, rx1:rx2, :3].astype(np.float32).mean(axis=(0, 1))
            light = float(bar.max())
            colour = float(bar.max() - bar.min())
            if light >= 20.0 and not (light > 130.0 and colour > 35.0):
                continue
        cx = int(1280 * (_GIFT_SLOT_CENTER_X0 + slot * _GIFT_SLOT_STEP_X))
        cy = int(720 * _GIFT_SLOT_CENTER_Y)
        hits.append((cx, cy))
    if not hits and not _hdr_retry:
        from hdr_compat import analyze_frame_tone, normalize_hdr_bgr
        if analyze_frame_tone(img).needs_hdr_fix:
            norm = normalize_hdr_bgr(img if bgr else img[:, :, ::-1])
            return detect_heart_gifts(norm, bgr=True, _hdr_retry=True)
    return hits


def detect_heart_gift(img, *, bgr: bool = True) -> tuple[int, int] | None:
    """Return the first usable heart-marked gift slot center ``(x, y)`` in 1280x720 coords, or ``None``."""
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


_GIFT_PAGE_REDLINE = re.compile(
    r'[购購][买買]|支付|付款|[付花支扣耗收][费費]|扣[除款减減]|消[费費]|[续續][费費]|[订訂][阅閱购購]|'
    r'充值|内幕交换|银河商港|确认兑换|破幕|抽[取卡]|十连|单抽|寻访|召唤(?!马匹)|祈愿|'
    r'哲人石|首充|累充|直购|特惠礼包|月卡购买|购买礼包|前往充值|商城|商店|补给站|'
    r'付费刷新|购买次数|消耗.{0,6}(?:石|钻|币|券)|花费|'
    r'验证码|实名认证|账号安全|请输入密码|切换账号|'
    r'[¥￥$€£]\d|'
    r'purchase|buy|pay|spend|charge|recharge|topup|top-up|gacha|summon|banner|store|shop|paidpack'
)


def has_redline(rows) -> str:
    """Return a non-empty reason if OCR rows contain any spending, gacha, or auth redline."""
    norm = normalize_words(rows)
    if not norm:
        return ''
    ident = game_text.identity_prompt(norm)
    if ident:
        return f'identity:{ident}'
    warn = game_text.warning_text(norm)
    m = re.search(game_text._SPEND, warn) if game_text._SPEND else None
    if m:
        return f'spend:{m.group(0)}'
    m2 = _EXTRA_REDLINE.search(warn)
    if m2:
        return f'redline:{m2.group(0)}'
    return ''


def _gift_page_redline(rows) -> str:
    """Redline check tailored for the 赠送礼物 page (avoids false positives on 解锁/消耗/item lore)."""
    norm = normalize_words(rows)
    if not norm:
        return ''
    ident = game_text.identity_prompt(norm)
    if ident:
        return f'identity:{ident}'
    warn = game_text.warning_text(norm)
    m = _GIFT_PAGE_REDLINE.search(warn)
    if m:
        return f'spend:{m.group(0)}'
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


def _check_stop(route):
    if getattr(route, 'stop', None) and route.stop.is_set():
        raise RuntimeError('已停止日常')


def _read_words(route, region: tuple[int, int, int, int] = (0, 0, 1280, 720)) -> list[tuple[str, int, int]]:
    _check_stop(route)
    img = route.frame()
    if img is None:
        return []
    return normalize_words(route.reader.words(img, *region))


def _read_page(route):
    # Do not treat a short transition as an empty mailbox or an absent menu.
    rows = _read_words(route)
    for _ in range(3):
        if rows:
            break
        route.wait(.25)
        rows = _read_words(route)
    return rows


def _refresh_frame_if_stale(route, max_age_s: float = 0.6) -> None:
    _check_stop(route)
    if hasattr(route, 'stamp') and hasattr(route, 'frame'):
        if time.monotonic() - getattr(route, 'stamp', 0.0) > max_age_s:
            route.frame()


def _supports(fn, param: str) -> bool:
    import inspect
    try:
        params = inspect.signature(fn).parameters
        return param in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return False


def _same_button(rows, button, tolerance=12):
    label, x, y = button
    return any(game_text.token(t) == game_text.token(label)
               and abs(x-u) <= tolerance and abs(y-v) <= tolerance for t, u, v in rows)


def _click_point(route, x: int, y: int, *, wait_s: float = 0.6, text='', check=None,
                 redline=has_redline) -> None:
    """Only renew an old OCR decision if a fresh image still authorizes that target."""
    def verify(img):
        if img is None or not hasattr(route, 'reader') or not (text or check):
            return None
        rows = normalize_words(route.reader.words(img, 0, 0, 1280, 720))
        if not rows or redline(rows) or (text and not _same_button(rows, (text, x, y))):
            return None
        if check and not check(img, rows):
            return None
        return x, y

    click = getattr(route, 'click', None)
    opts = {}
    if _supports(click, 'nav_check'):
        opts['nav_check'] = verify
        if _supports(click, 'nav_label'):
            opts['nav_label'] = f'日常扩展 · {text or "页面控件"}'
        if _supports(click, 'wait_cursor'):
            opts['wait_cursor'] = True
    if _supports(click, 'page_check'):
        # Route forces this check even when the previous capture is under 1.1s old.
        opts['page_check'] = verify
    for attempt in range(2):
        _check_stop(route)
        if 'page_check' not in opts and hasattr(route, 'stamp'):
            img = route.frame()
            if (text or check) and verify(img) is None:
                raise RuntimeError('日常 · 页面或按钮已变化，已取消点击')
        try:
            sent = click(x, y, **opts) if click else route.send('click', (x, y))
            if sent is False:
                raise RuntimeError('日常 · 按钮输入未确认')
            break
        except RuntimeError as exc:
            if attempt or getattr(exc, 'final', False) or '未按下' not in str(exc) or '已按下' in str(exc):
                raise
            route.wait(.35)
    if wait_s > 0:
        route.wait(wait_s)


def _click_button(route, button, **kwargs):
    _click_point(route, *button[1:], text=button[0], **kwargs)


def _drag_point(route, x1: int, y1: int, x2: int, y2: int, *, wait_s: float = 0.45) -> None:
    _check_stop(route)
    if hasattr(route, 'stamp'):
        rows = _read_words(route)
        if (has_redline(rows) or find_first(rows, _MODAL)
                or not find_first(rows, _TELEGRAPH_UNFILLED + ('待选讯息',))):
            raise RuntimeError('发报版面已变化，已取消拖动')
    route.drag(x1, y1, x2, y2)
    if wait_s > 0:
        route.wait(wait_s)


def _close_to_home(route) -> None:
    _refresh_frame_if_stale(route)
    if hasattr(route, 'home'):
        route.home()
    elif hasattr(route, 'send'):
        route.send('esc')


def _prompt(rows):
    return find_first(rows, _MODAL) or any(game_text.token(t) in ('确认', '确定', 'confirm', 'ok')
                                            for t, _, _ in rows)


def _reward_popup(rows):
    # Generic “确认” / “继续” controls also occur on unrelated transactions.
    return (not has_redline(rows) and not _prompt(rows)
            and any(game_text.token(t) in _GOT_OVERLAY and 280 <= x <= 1000 and 50 <= y <= 420
                    for t, x, y in rows))


def _dismiss_reward(route):
    _click_point(route, 640, 661, wait_s=.5, check=lambda _, rows: _reward_popup(rows))


def dismiss_got(route, max_taps: int = 3) -> int:
    """Dismiss identified reward overlays only. Repeated frames are one receipt."""
    taps = 0
    previous = None
    for _ in range(max_taps):
        rows = _read_words(route)
        if not _reward_popup(rows) or rows == previous:
            break
        _dismiss_reward(route)
        taps += 1
        previous = rows
    return taps


def _menu_redline(rows):
    # The first menu page contains static shop and gacha tiles beside 同谋.
    other = [row for row in rows if row[0] not in ('商城', '破幕', '商店', 'Store', 'Shop')]
    return has_redline(other) or _prompt(other)


def _read_menu(route):
    rows = _read_page(route)
    if not rows or _menu_redline(rows):
        from daily_roam import ReviewRequired
        raise ReviewRequired('日常 · 菜单不可读或有未核实的确认提示，已暂停')
    return rows


def _open_menu_entry(route, labels: tuple[str, ...]) -> bool:
    """Open Esc menu, flip to Page 2 if needed, and verify the chosen tile on re-capture."""
    if hasattr(route, 'send'):
        _refresh_frame_if_stale(route, max_age_s=0.4)
        route.send('menu')
        route.wait(0.6)
    rows = _read_menu(route)
    hit = find_first(rows, labels)
    if not hit and find_first(rows, _MENU_PAGE1_MARKERS, allow_redline_row=True):
        _click_point(route, *MENU_NEXT_PAGE_XY, wait_s=.5, redline=_menu_redline,
                     check=lambda _, r: find_first(r, _MENU_PAGE1_MARKERS, allow_redline_row=True))
        rows = _read_menu(route)
        hit = find_first(rows, labels)
    if not hit:
        return False
    _click_button(route, hit, wait_s=.8, redline=_menu_redline)
    return True


def _claim_button(rows):
    if _prompt(rows) or _reward_popup(rows):
        return None
    for labels in (_CLAIM_ALL, _CLAIM_ONE):
        for t, x, y in rows:
            if game_text.token(t) in labels and x >= 420 and y >= 110:
                return t, x, y


def _headings(rows):
    return [row for row in rows if row[1] < 420 and row[2] <= 100]


def _claim_receipt(route, before, btn):
    """A missing button, a page change or an unrelated already-claimed row proves nothing."""
    previous = []
    titles = _headings(before)
    for _ in range(7):
        rows = _read_words(route)
        if has_redline(rows) or _prompt(rows):
            return None, '领取回执有冲突，未重复领取'
        if titles and _headings(rows) and not any(_same_button(rows, title) for title in titles):
            return None, '领取页面已变化，未重复领取'
        if _reward_popup(rows):
            _dismiss_reward(route)
            return None, ''
        if rows and not _same_button(rows, btn):
            for row in rows:
                t, x, y = row
                if _same_button(before, row):
                    continue
                label = game_text.token(t)
                if ((label in _EMPTY_REWARDS and _same_button(previous, row))
                        or (label in _CLAIM_RECEIPT and abs(x-btn[1]) <= 36 and abs(y-btn[2]) <= 24)):
                    return rows, ''
        previous = rows
        route.wait(.24)
    return None, '未核实领取回执，已暂停，未重复领取'


def _claim_visible_rewards(route, max_clicks: int = 6) -> tuple[int, str]:
    """Count each free claim only after an affirmative game receipt."""
    claimed = 0
    issued = []
    rows = None
    for _ in range(max_clicks):
        if rows is None:
            rows = _read_page(route)
        if not rows:
            return claimed, '未能核实奖励页面，已暂停'
        if has_redline(rows) or _prompt(rows):
            return claimed, '页面有交易、确认或身份提示，已暂停'
        btn = _claim_button(rows)
        if not btn or _same_button(issued, btn):
            break
        headings = _headings(rows)

        def same_claim(_, fresh):
            if headings and not any(_same_button(fresh, row) for row in headings):
                return False
            current = _claim_button(fresh)
            return current and _same_button([current], btn)

        _click_button(route, btn, wait_s=.7, check=same_claim)
        issued.append(btn)
        rows, err = _claim_receipt(route, rows, btn)
        if err:
            return claimed, err
        claimed += 1
    return claimed, ''


def claim_mail(route) -> StepOutcome:
    """Claim free rewards from in-game mailbox."""
    if not _open_menu_entry(route, _MENU_MAIL):
        _close_to_home(route)
        return StepOutcome('mail', True, 0, skipped=True, detail='未找到邮件入口，已跳过')
    claimed, err = _claim_visible_rewards(route, max_clicks=4)
    if err:
        return StepOutcome('mail', False, claimed, detail=f'邮件 · {err}')
    _close_to_home(route)
    return StepOutcome('mail', True, claimed, skipped=(claimed == 0),
                       detail=f'邮件领取 {claimed} 次' if claimed else '邮件无可领奖励')


def claim_menu_rewards(route) -> list[StepOutcome]:
    """Claim free rewards from Reputation, Achievement, and Exploration pages."""
    outcomes: list[StepOutcome] = []
    for key, labels in _MENU_REWARDS:
        _check_stop(route)
        if not _open_menu_entry(route, labels):
            _close_to_home(route)
            outcomes.append(StepOutcome(key, True, 0, skipped=True, detail=f'未找到{labels[0]}入口，已跳过'))
            continue
        claimed, err = _claim_visible_rewards(route, max_clicks=5)
        if err:
            outcomes.append(StepOutcome(key, False, claimed, detail=f'{labels[0]} · {err}'))
            break
        _close_to_home(route)
        outcomes.append(StepOutcome(key, True, claimed, skipped=(claimed == 0),
                                        detail=f'{labels[0]}领取 {claimed} 次' if claimed else f'{labels[0]}无可领奖励'))
    return outcomes


def claim_event_checkins(route) -> StepOutcome:
    """Claim free check-in rewards (开幕签到 / 十四日推演) from 城中大事."""
    # Route.menu returns None on success and raises on failure. Never toggle
    # the menu a second time or swallow a pending review from the first call.
    opened = hasattr(route, 'menu') and route.menu('events') is not False
    if not opened:
        opened = _open_menu_entry(route, ('城中大事', '活动', 'cityevents'))
    if not opened:
        _close_to_home(route)
        return StepOutcome('event_checkin', True, 0, skipped=True, detail='未找到活动签到入口，已跳过')

    total_claimed = 0
    for _, tab_labels in _EVENT_TABS:
        rows = _read_page(route)
        if not rows or has_redline(rows) or _prompt(rows):
            return StepOutcome('event_checkin', False, total_claimed, detail='未能核实活动页或有确认提示，已暂停')
        tab = find_first(rows, tab_labels, x_range=(0, 419))
        if not tab:
            continue
        _click_button(route, tab, wait_s=.7, check=lambda _, r: not _prompt(r))
        claimed, err = _claim_visible_rewards(route, max_clicks=3)
        total_claimed += claimed
        if err:
            return StepOutcome('event_checkin', False, total_claimed, detail=f'活动签到 · {err}')
    _close_to_home(route)
    return StepOutcome('event_checkin', True, total_claimed, skipped=(total_claimed == 0),
                       detail=f'活动签到领取 {total_claimed} 次' if total_claimed else '活动签到无可领奖励')


def run_extra_rewards(route) -> list[StepOutcome]:
    """Run the full Item-1 daily reward bundle (mail + reputation/achievement/exploration + event check-ins)."""
    _check_stop(route)
    results = [claim_mail(route)]
    if results[-1].ok:
        _check_stop(route)
        results.extend(claim_menu_rewards(route))
    if all(outcome.ok for outcome in results):
        _check_stop(route)
        results.append(claim_event_checkins(route))
    return results


def _fill_telegraph_layout(route, *, use_indexed_cards: bool = False) -> None:
    """Drag 待选讯息 article cards onto the 4 calibrated newspaper '+' slots."""
    for idx, slot_xy in enumerate(TELEGRAPH_SLOTS):
        card_xy = TELEGRAPH_CARDS[idx] if use_indexed_cards and idx < len(TELEGRAPH_CARDS) else TELEGRAPH_CARDS[0]
        _drag_point(route, card_xy[0], card_xy[1], slot_xy[0], slot_xy[1], wait_s=0.45)


def _print_prompt(rows):
    request = any(game_text.token(t).rstrip('?!。') in ('是否确认交付印版', '是否交付印版')
                  and 400 <= x <= 870 and 275 <= y <= 395 for t, x, y in rows)
    if request and find_first(rows, ('取消',), x_range=(380, 605), y_range=(360, 500)):
        return next(((t, x, y) for t, x, y in rows if t in ('确定', '确认')
                     and 620 <= x <= 880 and 360 <= y <= 500), None)


def _telegraph_title(rows):
    return any(game_text.token(t) in _TELEGRAPH_ENTRY and x <= 270 and y <= 100 for t, x, y in rows)


def run_telegraph(route, max_steps: int = 7) -> StepOutcome:
    """Submit at most once, then wait for issuance rather than counting a click."""
    rows = _read_page(route)
    if not rows or has_redline(rows) or (_prompt(rows) and not _print_prompt(rows)):
        return StepOutcome('telegraph', False, detail='未能核实发报起点或有确认提示，已暂停')
    if not _telegraph_title(rows) and not find_first(rows, _TELEGRAPH_PAGE + _TELEGRAPH_DONE):
        if not _open_menu_entry(route, _TELEGRAPH_ENTRY):
            _close_to_home(route)
            return StepOutcome('telegraph', True, 0, skipped=True, detail='未找到每日发报入口，已跳过')

    fill_attempts = 0
    submitted = confirmed = False
    receipt_polls = 0
    for _ in range(max_steps + 10):
        rows = _read_words(route)
        reason = has_redline(rows)
        if reason:
            return StepOutcome('telegraph', False, detail=f'发报页触发安全红线 ({reason})，已停止')
        confirm = _print_prompt(rows)
        if confirm and not confirmed:
            _click_button(route, confirm, wait_s=1.2, check=lambda _, r: _print_prompt(r))
            submitted = confirmed = True
            continue
        if _prompt(rows) and not confirm:
            return StepOutcome('telegraph', False, detail='发报确认内容不明，已暂停')
        done = any(game_text.token(t) in _TELEGRAPH_DONE for t, _, _ in rows)
        if not submitted and _telegraph_title(rows):
            done = done or any(game_text.token(t) in ('已完成', '明日再来', '今日次数已用完') for t, _, _ in rows)
        if not confirm and done:
            _close_to_home(route)
            return StepOutcome('telegraph', True, int(submitted), skipped=not submitted,
                               detail='每日发报完成' if submitted else '今日已发报或无可领')
        finish = find_first(rows, _TELEGRAPH_FINISH, y_range=(520, 720))
        if finish and not confirm and find_first(rows, ('顺利发行',)):
            _click_button(route, finish, wait_s=.9, check=lambda _, r: not _prompt(r) and find_first(r, ('顺利发行',)))
            dismiss_got(route)
            break
        if submitted:
            if _reward_popup(rows):
                _dismiss_reward(route)
                break
            receipt_polls += 1
            if receipt_polls >= 10:
                return StepOutcome('telegraph', False, detail='发报后未核实发行回执，未重复提交')
            route.wait(.65)
            continue
        if fill_attempts < 2 and find_first(rows, _TELEGRAPH_UNFILLED):
            _fill_telegraph_layout(route, use_indexed_cards=(fill_attempts > 0))
            fill_attempts += 1
            continue
        fill = next(((t, x, y) for t, x, y in rows if t in _TELEGRAPH_FILL), None)
        if fill and fill_attempts < 2:
            _click_button(route, fill, check=lambda _, r: not _prompt(r))
            fill_attempts = 2
            continue
        send = next(((t, x, y) for t, x, y in rows if t in _TELEGRAPH_SEND and y >= 520), None)
        if send:
            def same_page(_, fresh):
                # “提交” / “领取” also appear on unrelated screens.
                return not _prompt(fresh) and (
                    send[0] in ('发报', '交付印版', '确认发报')
                    or find_first(fresh, _TELEGRAPH_PAGE + _TELEGRAPH_ENTRY))

            if not same_page(None, rows):
                return StepOutcome('telegraph', False, detail='提交按钮缺少发报页面依据，已暂停')
            _click_button(route, send, wait_s=.8, check=same_page)
            submitted = True
            continue
        route.wait(.4)
    else:
        return StepOutcome('telegraph', False, detail='未核实发报状态，已暂停')

    _close_to_home(route)
    return StepOutcome('telegraph', True, 1, detail='每日发报完成')


def _press_interact(route, *, wait_s: float = 0.8, check=None) -> None:
    _check_stop(route)
    def verify(img):
        if img is None or check is None:
            return None
        rows = normalize_words(route.reader.words(img, 0, 0, 1280, 720))
        if rows and not _gift_page_redline(rows) and not find_first(rows, _MODAL) and check(img, rows):
            return ()
        return None
    options = {'page_check': verify} if _supports(route.send, 'page_check') else {}
    if route.send('F', **options) is False:
        raise RuntimeError('交互按键未发出')
    if wait_s > 0:
        route.wait(wait_s)


def _on_gift_page(rows) -> bool:
    if find_first(rows, ('侧写', '密会', '银城漫步', '唤至身旁')):
        return False
    return bool(
        find_first(rows, ('赠送礼物',), x_range=(0, 260), y_range=(0, 120))
        or find_first(rows, ('今日可赠送', '今日可接受', '请选择要赠送的礼物'))
    )


def _on_companion_profile_page(rows) -> bool:
    if _on_gift_page(rows):
        return False
    return bool(
        find_first(rows, ('侧写', '密会', '银城漫步', '唤至身旁'))
        or (find_first(rows, ('默契等级',)) and find_first(rows, _GIFT_TAB))
    )


def _option_row_selected(img, y_720: int, x_range: tuple[int, int] = GIFT_OPTIONS_X_RANGE) -> bool:
    """Check gold top/bottom highlight lines around an interact row (ported from ok-sp gift_ui.row_selected)."""
    if not hasattr(img, 'shape') or len(getattr(img, 'shape', ())) != 3 or img.shape[2] < 3:
        return True
    import numpy as np
    h, w = img.shape[:2]
    if h < 120 or w < 200:
        return True
    sx, sy = w / 1280.0, h / 720.0
    x1, x2 = max(0, int(x_range[0] * sx)), min(w, int(x_range[1] * sx))
    if x2 <= x1:
        return True

    def _gold_line(y_off_720: int) -> float:
        y0 = max(0, int((y_720 + y_off_720) * sy))
        y1 = min(h, max(y0 + 1, int((y_720 + y_off_720 + 10) * sy)))
        strip = img[y0:y1, x1:x2, :3].astype(np.int16)
        if strip.size == 0:
            return 0.0
        # BGR: gold has high R (channel 2) and R - B > 35
        gold = (strip[..., 2] - strip[..., 0] > 35) & (strip[..., 2] > 150)
        return float(gold.mean(axis=1).max())

    top_g, bot_g = _gold_line(-23), _gold_line(13)
    # If the options strip itself is blank (e.g. synthetic test frame), assume default selected.
    sy0, sy1 = max(0, int((y_720 - 25) * sy)), min(h, int((y_720 + 25) * sy))
    if max(top_g, bot_g) < 0.05 and (sy1 <= sy0 or int(img[sy0:sy1, x1:x2, :3].max()) == 0):
        return True
    return min(top_g, bot_g) > 0.55


def _companion_appears_maxed(rows) -> bool:
    """Check whether the current companion profile is maxed (已满级 or missing X/Y under 默契等级)."""
    for text, x, y in rows:
        if 330 <= x <= 570 and 220 <= y <= 360:
            if '已满级' in text or '满级' in text:
                return True
            if re.search(r'\d+/\d+', text):
                return False
    if find_first(rows, ('侧写', '记录', '角色列表')) and find_first(rows, ('默契等级',)):
        return True
    return False


def _companion_profile_name(rows) -> str:
    """Extract current companion name from top-left 侧写 header when visible."""
    skip = {'侧写', '记录', '角色列表', '默契等级', '已满级', '赠礼', '密会', '回忆录'}
    for text, x, y in rows:
        if 50 <= x <= 260 and 38 <= y <= 95:
            clean = text.strip()
            if clean and clean not in skip and not clean.isdigit():
                return clean
    return ''


def _next_companion(route, *, index: int = 1, prev_name: str = '', wait_s: float = 0.65) -> list[tuple[str, int, int]]:
    """Switch to the next companion via E key, falling back to clicking the top avatar icon if E is ignored."""
    _refresh_frame_if_stale(route, max_age_s=0.4)
    avatar_xy = GIFT_TOP_AVATARS[index] if 0 <= index < len(GIFT_TOP_AVATARS) else GIFT_NEXT_E_XY

    def profile(_, words):
        return (_on_companion_profile_page(words) and not find_first(words, _MODAL)
                and (not prev_name or _companion_profile_name(words) == prev_name))

    if hasattr(route, 'send'):
        route.send('settings_next')
        if wait_s > 0:
            route.wait(wait_s)
        rows = _read_words(route)
        if prev_name and _companion_profile_name(rows) == prev_name:
            _click_point(route, *avatar_xy, wait_s=wait_s, check=profile)
            rows = _read_words(route)
        return rows
    _click_point(route, *avatar_xy, wait_s=wait_s, check=profile)
    return _read_words(route)


def _pick_roster_companion(route, cell_index: int) -> list[tuple[str, int, int]]:
    """Switch companion via 角色列表 (ROSTER -> CELLS[i] -> BACK) following ok-sp gift.py."""
    if not (0 <= cell_index < len(GIFT_ROSTER_CELLS)):
        return []
    def roster(_, words):
        return find_first(words, ('角色列表',)) and not find_first(words, _MODAL)
    _click_point(route, *GIFT_ROSTER_XY, wait_s=.8, check=lambda _, r: _on_companion_profile_page(r))
    _click_point(route, *GIFT_ROSTER_CELLS[cell_index], wait_s=.8, check=roster)
    _click_point(route, *GIFT_ROSTER_BACK_XY, wait_s=1., check=roster)
    return _read_words(route)


def _parse_gift_today_left(rows) -> tuple[int | None, int | None]:
    """Parse (today_remaining, companion_left) from 赠送礼物 page if present."""
    today = None
    left = None
    for text, _, _ in rows:
        m_today = re.search(r'可赠送:(\d+)', game_text.token(text))
        if m_today:
            today = int(m_today.group(1))
        m_left = re.search(r'(?<!\d)([0-3])/3(?!\d)', game_text.token(text))
        if m_left:
            left = int(m_left.group(1))
    return today, left


def _visit_companion_to_gift_page(route, rows) -> tuple[bool, str, list[tuple[str, int, int]] | None]:
    """Follow Xicheng-Z/ok-sp's companion visit flow: 同谋页 → 赠礼 → 确认传送 → 对话(F) → 赠送礼物."""
    gift_tab = find_first(rows, _GIFT_TAB)
    on_profile = _on_companion_profile_page(rows)
    if not gift_tab and not on_profile:
        return True, '', None
    if on_profile or (gift_tab and 460 <= gift_tab[1] <= 640 and 120 <= gift_tab[2] <= 240):
        invite_xy = GIFT_INVITE_XY
    else:
        invite_xy = (gift_tab[1], gift_tab[2])

    confirm_btn = None
    has_visit_prompt = False
    for invite_try in range(3):
        if hasattr(route, 'note') and invite_try == 0:
            route.note(f'同谋赠礼 · 点击赠礼图标 ({invite_xy[0]}, {invite_xy[1]})')
        def still_invited(_, fresh):
            return (not find_first(fresh, _MODAL) and not _companion_appears_maxed(fresh)
                    and (_same_button(fresh, gift_tab) if gift_tab else _on_companion_profile_page(fresh)))
        _click_point(route, *invite_xy, wait_s=.9, check=still_invited)
        rows = _read_words(route)
        if has_redline(rows):
            return False, '同谋赠礼弹窗触发安全红线，已停止', None
        if any('已被任务占用' in t for t, _, _ in rows):
            return False, 'occupied', None
        confirm_btn = find_first(rows, ('确认',), x_range=GIFT_CONFIRM_X_RANGE, y_range=GIFT_CONFIRM_Y_RANGE)
        has_visit_prompt = next((row for row in rows if '是否前往' in row[0] and '赠送礼物' in row[0]), None)
        if confirm_btn and confirm_btn[0] == '确认' and has_visit_prompt:
            break
        if _prompt(rows):
            return False, '未核实赠礼传送提示，已暂停', None
        # Only treat as already transitioned if we left the companion profile page or reached the gift page.
        if _on_gift_page(rows) or (not _on_companion_profile_page(rows) and not find_first(rows, _GIFT_TAB)):
            return True, '', rows
        route.wait(0.4)
    if not (confirm_btn and has_visit_prompt):
        if _on_companion_profile_page(rows):
            return False, '点击赠礼图标后未弹出确认框，已跳过', None
        return True, '', rows

    if hasattr(route, 'note'):
        route.note('同谋赠礼 · 点击确认前往赠送礼物')
    _click_button(route, confirm_btn, wait_s=1.2, check=lambda _, r: _same_button(r, has_visit_prompt))

    # Wait after teleport for world '对话' interact option (loading can take several seconds).
    talk_hit = None
    for _ in range(24):
        rows = _read_words(route)
        if has_redline(rows):
            return False, '同谋传送后触发安全红线，已停止', None
        if _on_gift_page(rows):
            return True, '', rows
        talk_hit = find_first(rows, ('对话',), x_range=GIFT_OPTIONS_X_RANGE, y_range=GIFT_OPTIONS_Y_RANGE)
        if talk_hit:
            break
        route.wait(0.8)
    if not talk_hit:
        return False, '传送后未看到同谋「对话」选项，已跳过', None

    # Ensure '对话' is the highlighted interact row (scroll down if '互动' or other prompts are above it).
    selected = False
    for scroll_try in range(6):
        img = route.frame() if hasattr(route, 'frame') else None
        if _option_row_selected(img, talk_hit[2]):
            selected = True
            break
        if hasattr(route, 'note') and scroll_try == 0:
            route.note('同谋赠礼 · 检测到「对话」未选中，滚轮下滚切换')
        if hasattr(route, 'send'):
            _refresh_frame_if_stale(route, max_age_s=0.4)
            route.send('scroll_down', (talk_hit[1], talk_hit[2]))
            route.wait(0.4)
        rows = _read_words(route)
        new_hit = find_first(rows, ('对话',), x_range=GIFT_OPTIONS_X_RANGE, y_range=GIFT_OPTIONS_Y_RANGE)
        if new_hit:
            talk_hit = new_hit
    if not selected:
        return False, '滚轮未能选中「对话」选项，避免误触其他交互，已跳过', None

    if hasattr(route, 'note'):
        route.note('同谋赠礼 · 已选中「对话」，按 F 进入对话')
    _press_interact(route, wait_s=.9, check=lambda img, r: (
        _same_button(r, talk_hit) and _option_row_selected(img, talk_hit[2])))

    # In dialogue, select '赠送礼物' (default first option -> press F or click).
    for _ in range(10):
        rows = _read_words(route)
        if has_redline(rows):
            return False, '同谋对话页触发安全红线，已停止', None
        if _on_gift_page(rows):
            return True, '', rows
        offer = find_first(rows, ('赠送礼物',), x_range=GIFT_TALK_X_RANGE, y_range=GIFT_TALK_Y_RANGE)
        if offer:
            _press_interact(route, wait_s=.9, check=lambda _, r: _same_button(r, offer))
            rows = _read_words(route)
            if _on_gift_page(rows):
                return True, '', rows
            _click_button(route, offer, wait_s=.9, check=lambda _, r: not find_first(r, _MODAL))
            return True, '', None
        route.wait(0.7)
    return False, '对话中未看到「赠送礼物」选项，已跳过', None


def run_companion_gifts(route, *, max_gifts: int = 5, heart_detector=detect_heart_gift) -> StepOutcome:
    """Item-2b: Give liked/heart-marked in-stock gifts to companions without buying anything."""
    from daily_roam import resource_ledger
    from queue_ledger import GIFT_PENDING, GIFT_REVIEW, GIFT_SKIPPED

    ledger = resource_ledger(route)
    if ledger is not None:
        if ledger.completed(GIFT_PENDING):
            return StepOutcome('companion_gift', False, detail=GIFT_REVIEW)
        if ledger.completed(GIFT_SKIPPED) or ledger.completed('companion_gift'):
            return StepOutcome('companion_gift', True, skipped=True, detail='本轮不再赠礼')
        max_gifts -= ledger.confirmed_gifts
        if max_gifts <= 0:
            return StepOutcome('companion_gift', True, skipped=True, detail='本轮不再赠礼')

    rows = _read_page(route)
    if not rows or _gift_page_redline(rows) or _prompt(rows):
        return StepOutcome('companion_gift', False, detail='未能核实同谋赠礼起点或有确认提示，已暂停')
    already_on_gift_page = _on_gift_page(rows)
    already_on_profile = _on_companion_profile_page(rows)
    if not already_on_gift_page and not already_on_profile:
        if not _open_menu_entry(route, _GIFT_ENTRY):
            _close_to_home(route)
            return StepOutcome('companion_gift', True, 0, skipped=True, detail='未找到同谋赠礼入口，已跳过')
        # Wait for companion profile (or gift page) to finish loading after clicking 同谋
        # (during fade/load transition, only UID text may be visible).
        rows = _read_words(route)
        for _ in range(14):
            if (_on_companion_profile_page(rows) or _on_gift_page(rows)
                    or find_first(rows, _GIFT_TAB) or has_redline(rows)):
                break
            route.wait(0.6)
            rows = _read_words(route)

    reason = has_redline(rows)
    if reason:
        return StepOutcome('companion_gift', False, 0, detail=f'同谋页触发安全红线 ({reason})，已停止')

    prefetched_rows = None
    if not already_on_gift_page:
        # Skip maxed (已满级) or quest-occupied companions by pressing E / clicking top avatars.
        visit_ok = False
        visit_note = ''
        seen_names: set[str] = set()
        last_name = ''
        for roster_idx in range(min(12, len(GIFT_ROSTER_CELLS))):
            if roster_idx > 0:
                rows = _next_companion(route, index=roster_idx, prev_name=last_name)
                if has_redline(rows):
                    return StepOutcome('companion_gift', False, 0, detail='同谋切换页触发安全红线，已停止')
                if not rows:
                    break
            comp_name = _companion_profile_name(rows)
            if comp_name and comp_name in seen_names:
                break
            if comp_name:
                seen_names.add(comp_name)
                last_name = comp_name
            if _companion_appears_maxed(rows):
                if hasattr(route, 'note'):
                    route.note(f'同谋赠礼 · {comp_name or "当前同谋"} 默契已满级，切换下一个')
                visit_note = '当前同谋默契已满级，已跳过'
                continue
            if hasattr(route, 'note') and _on_companion_profile_page(rows):
                route.note(f'同谋赠礼 · 选择未满级同谋 {comp_name or "当前同谋"}，前往赠礼')
            visit_ok, visit_note, prefetched_rows = _visit_companion_to_gift_page(route, rows)
            if visit_ok:
                break
            if visit_note != 'occupied':
                return StepOutcome('companion_gift', False, detail=visit_note)
            visit_note = '当前同谋已被任务占用，已跳过'
        if not visit_ok:
            _close_to_home(route)
            return StepOutcome('companion_gift', True, skipped=True, detail=visit_note)

    sent = 0
    for _ in range(max_gifts):
        rows = prefetched_rows or _read_page(route)
        prefetched_rows = None
        if not rows or _prompt(rows):
            return StepOutcome('companion_gift', False, sent, detail='未能核实赠礼页面，已暂停')
        reason = _gift_page_redline(rows)
        if reason:
            return StepOutcome('companion_gift', False, sent, detail=f'赠礼页触发安全红线 ({reason})，已停止')
        today_rem, comp_left = _parse_gift_today_left(rows)
        if find_first(rows, _GIFT_DONE) or today_rem == 0 or comp_left == 0:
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
        if target_xy is None:
            break
        if hasattr(route, 'note'):
            route.note(f'同谋赠礼 · 选中红心礼物 ({int(target_xy[0])}, {int(target_xy[1])})')
        def gift_ready(_, fresh):
            remaining = _parse_gift_today_left(fresh)
            return (_on_gift_page(fresh) and not find_first(fresh, _GIFT_DONE)
                    and not _prompt(fresh) and 0 not in remaining
                    and all(old is None or new is None or old == new
                            for old, new in zip((today_rem, comp_left), remaining)))

        def same_gift(img, fresh):
            if not gift_ready(img, fresh):
                return False
            slot = heart_detector(img) if callable(heart_detector) else None
            if slot is None:
                pref = find_first(fresh, _GIFT_PREF)
                slot = pref and pref[1:]
            return slot and all(abs(u-v) <= 6 for u, v in zip(slot, target_xy))

        _click_point(route, int(target_xy[0]), int(target_xy[1]), wait_s=.5,
                     check=same_gift, redline=_gift_page_redline)
        rows = _read_words(route)
        reason = _gift_page_redline(rows)
        if reason:
            return StepOutcome('companion_gift', False, sent, detail=f'选礼后触发安全红线 ({reason})，已停止')

        send_btn = next(((t, x, y) for t, x, y in rows if game_text.token(t) in _GIFT_SEND
                         and 800 <= x <= 1270 and 360 <= y <= 715), None)
        if not send_btn or _prompt(rows) or find_first(rows, _GIFT_DONE):
            return StepOutcome('companion_gift', False, sent, detail='未核实赠送按钮，已暂停')
        if hasattr(route, 'note'):
            route.note(f'同谋赠礼 · 点击赠送 ({send_btn[1]}, {send_btn[2]})')
        _check_stop(route)
        # Persist before dispatch. A crash after the click cannot safely be
        # distinguished from a dropped input without a new receipt.
        if ledger is not None:
            ledger.begin_gift()
        _click_button(route, send_btn, wait_s=.9, check=gift_ready, redline=_gift_page_redline)
        # Animation and affinity upgrades can hide the counter for several seconds.
        # A visible “赠送” button on the original page is not evidence of a gift.
        dismissed = False
        zero_seen = False
        for _ in range(24):
            post_rows = _read_words(route)
            if _gift_page_redline(post_rows) or _prompt(post_rows):
                return StepOutcome('companion_gift', False, sent, detail='赠礼回执有冲突，已停止')
            if _reward_popup(post_rows) and not dismissed:
                _dismiss_reward(route)
                dismissed = True
                zero_seen = False
                continue
            today, left = _parse_gift_today_left(post_rows)
            # The two counters may repaint on different frames. Do not let a
            # still-unchanged or increased allowance corroborate a decrement.
            today_change = today_rem - today if today_rem is not None and today is not None else None
            left_change = comp_left - left if comp_left is not None and left is not None else None
            consistent = today_change in (None, 1) and (left_change in (None, 1) or left == 0)
            exhausted = find_first(post_rows, ('今日已达上限', '赠礼次数已满'))
            # Affinity can max out before the last slot. With no daily
            # decrement to confirm it, require two consecutive exhausted views.
            gift_page = _on_gift_page(post_rows)
            zero = consistent and gift_page and left == 0 and left_change is not None
            changed = 1 in (today_change, left_change) or (zero and zero_seen)
            zero_seen = zero
            if consistent and (exhausted or (gift_page and changed)):
                if ledger is not None:
                    ledger.confirm_gift()
                sent += 1
                prefetched_rows = post_rows
                break
            route.wait(.75)
        else:
            return StepOutcome('companion_gift', False, sent, detail='未核实赠礼次数变化，未重复赠送')

    _close_to_home(route)
    return StepOutcome('companion_gift', True, sent, skipped=(sent == 0),
                       detail=f'同谋赠礼 {sent} 次' if sent else '同谋无可赠送红心礼物或已达上限')


def summarize_outcomes(outcomes: list[StepOutcome]) -> str:
    """Format a compact Chinese summary string for UI/log reporting."""
    parts = [o.detail for o in outcomes if o.detail]
    return ' · '.join(parts) if parts else '无额外步骤'
