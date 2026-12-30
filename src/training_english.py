"""Context-limited English labels for training reward interaction and results.

Only exact phrases that are already part of the supported English training
flow are accepted: the post-fight Claim/Collect Rewards prompt, the result
page Retry/Play Again and Exit/Return buttons, the result cost line, the
single-tier weekly Confirm button, and the Abandon/Claim weekly choice.

Every helper is deliberately strict.  Callers must still verify the page,
the F keycap and the control position; a bare Claim, Retry, Confirm or Exit
word is never enough.  Unmeasured English dialogs or claim-tier copy are not
invented here, so callers pause instead of guessing a purchase or cost.
"""
import math
from numbers import Real
import re
import unicodedata

import game_text


def _word(text):
    return game_text.token(text).rstrip('.!?。！？')


TAKE_LABELS = frozenset(('claimrewards', 'collectrewards'))
RESULT_RETRY = frozenset(('playagain', 'retry', 'again'))
RESULT_EXIT = frozenset(('exit', 'return'))
ABANDON_REWARD = 'abandonreward'
CLAIM_REWARDS = 'claimrewards'
CONFIRM = 'confirm'

_TAKE_BOX = (678, 345, 822, 405)
_RETRY_BOX = (740, 640, 880, 682)
_EXIT_BOX = (410, 640, 540, 682)
_COST_BOX = (720, 604, 950, 640)
_CONFIRM_BOX = (450, 550, 830, 690)

_CONFLICT = re.compile(
    r'购买|支付|充值|扣除|兑换|付费|领取|确认|取消|'
    r'purchase|buy|price|pay|spend|consume|deduct|charge|recharge|topup|refill|'
    r'redeem|exchange|unlock|confirm|cancel|select|choose|abandon|giveup')
_RESULT_EXTRA = re.compile(
    r'购买|支付|充值|扣除|兑换|付费|领取|确认|取消|'
    r'purchase|buy|price|pay|spend|consume|deduct|charge|recharge|topup|refill|'
    r'redeem|exchange|unlock|confirm|cancel|select|choose|abandon|giveup|'
    r'claim|collect')
_MONEY = re.compile(r'[¥￥$€£]|usd|cny|rmb|eur|gbp|jpy|krw|hkd|twd|元|円|coin|gem')
_RESULT_COST = re.compile(r'(?:vitality)?cost:(30|60)')


def _valid_rows(rows):
    return (isinstance(rows, (tuple, list)) and bool(rows)
            and all(isinstance(row, (tuple, list)) and len(row) == 3
                    and isinstance(row[0], str)
                    and all(isinstance(p, Real) and math.isfinite(p) for p in row[1:])
                    for row in rows))


def _inside(point, box):
    x, y = point
    x1, y1, x2, y2 = box
    return x1 <= x <= x2 and y1 <= y <= y2


def _money_or_signed(text):
    token = game_text.token(text)
    return bool(_MONEY.search(token) or re.search(r'[-−–—]\d', token)
                or any(unicodedata.category(c) == 'Sc' for c in token))


def take_prompt(rows, key=None):
    """Return the localized Claim/Collect Rewards caption centre, or None."""
    if not _valid_rows(rows) or len(rows) > 3 or game_text.risk(rows):
        return None
    if key is not None and (not isinstance(key, tuple) or len(key) != 2):
        return None
    rows = list(rows)
    parsed = []
    for text, x, y in rows:
        token = _word(text)
        if not token or not _inside((x, y), _TAKE_BOX):
            return None
        if _CONFLICT.search(token) or _money_or_signed(text):
            return None
        parsed.append((x, y, token))
    parsed.sort()
    if max(y for _, y, _ in parsed) - min(y for _, y, _ in parsed) > 6:
        return None
    for (x, _, _), (u, _, _) in zip(parsed, parsed[1:]):
        if not 2 <= u - x <= 70:
            return None
    if ''.join(token for _, _, token in parsed) not in TAKE_LABELS:
        return None
    point = (round(sum(x for x, _, _ in parsed) / len(parsed)),
             round(sum(y for _, y, _ in parsed) / len(parsed)))
    if key is not None and abs(point[1] - key[1]) > 10:
        return None
    return point


def _scan_result(rows):
    """Validate the result layout and return (retries, exits, costs)."""
    if not _valid_rows(rows):
        return None
    retries, exits, costs = [], [], []
    for row in rows:
        text, x, y = row
        token = _word(text)
        if not token:
            return None
        if _inside((x, y), _RETRY_BOX) and token in RESULT_RETRY:
            retries.append(row)
            continue
        if _inside((x, y), _EXIT_BOX) and token in RESULT_EXIT:
            exits.append(row)
            continue
        if token in RESULT_RETRY or token in RESULT_EXIT:
            return None
        if _inside((x, y), _COST_BOX) or 'cost' in token:
            match = _RESULT_COST.fullmatch(token)
            if (not _inside((x, y), _COST_BOX) or not match
                    or _money_or_signed(text)):
                return None
            costs.append((int(match[1]), row))
            continue
        if y >= min(_RETRY_BOX[1], _EXIT_BOX[1]):
            return None
        if (game_text.risk([row]) or _RESULT_EXTRA.search(token)
                or _money_or_signed(text)):
            return None
    return retries, exits, costs


def result_page(rows):
    """True only for one retry and one exit/return at their result slots."""
    scan = _scan_result(rows)
    if scan is None:
        return False
    retries, exits, costs = scan
    if len(retries) != 1 or len(exits) != 1 or len(costs) > 1:
        return False
    return abs(retries[0][2] - exits[0][2]) <= 8


def result_charge(rows):
    """Read one exact cost line above an unambiguous retry control."""
    scan = _scan_result(rows)
    if scan is None:
        return None
    retries, exits, costs = scan
    if len(retries) != 1 or len(exits) > 1 or len(costs) != 1:
        return None
    return costs[0][0]


def result_receipt(rows):
    """Combined validation for a normal result page and its printed cost."""
    if not result_page(rows):
        return None
    return result_charge(rows)


def confirm_button(rows):
    """Single centred English confirm label on the single-tier weekly receipt."""
    if not _valid_rows(rows) or len(rows) != 1 or game_text.risk(rows):
        return None
    text, x, y = rows[0]
    if _word(text) != CONFIRM or not _inside((x, y), _CONFIRM_BOX):
        return None
    if _money_or_signed(text):
        return None
    return x, y


def weekly_choice(rows):
    """Left opt-out and right Claim Rewards on a verified single-tier bill."""
    if not _valid_rows(rows) or len(rows) != 2 or game_text.risk(rows):
        return None
    (left, x, y), (right, u, v) = rows
    if _word(left) != ABANDON_REWARD or _word(right) != CLAIM_REWARDS:
        return None
    if _money_or_signed(left) or _money_or_signed(right):
        return None
    if abs(y - 509) > 9 or abs(v - 509) > 9 or abs(y - v) > 8:
        return None
    if abs(x - 525) > 12 or abs(u - 755) > 12:
        return None
    return 525, 509
