"""Optional Hilbert Hotel supply-shop automation and card-page free-refresh detection."""
from __future__ import annotations

from dataclasses import dataclass, replace
import re

import cv2
import numpy as np

import game_text
from daily_extras import has_redline, normalize_words
from project_paths import ASSETS
from silver_match import CARD_INDEX, DATA, HotelBuild, Offer, clean

MAX_SHOP_BUYS = 6
CATALYST_MIN_SCORE = 24

with np.load(ASSETS / 'hotel_shop.npz', allow_pickle=False) as _templates:
    T = dict(_templates)

_SOLD_OUT = ('已售', '售罄', '已购买', '已拥有', '已满')
_SHOP_TITLES = ('商店', '补给商店')
_REMAINING = re.compile(r'([1-9][0-9]?)/([1-9][0-9]?)')
_AMOUNT = r'(?:0|[1-9][0-9]{0,6}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})'
_COINS = re.compile(rf'(?:旅馆币(?:余额)?[:×x]?({_AMOUNT})|({_AMOUNT})旅馆币)')
_DAMAGE_HINTS = ('暴击', '攻击', '伤害', '破韧', '高频', '绝技', '谐振', '战技', '普攻')
_SAFE_HINTS = ('护盾', '治疗', '生命', '减伤', '生存', '恢复', '防御')
_OTHER_COST = re.compile(
    r'币|幣|券|钻|宝石|星石|月卡|礼包|实名|密码|账号|精力|体力|空闲行程|'
    r'余额不足|不足以|已用完|本周|领取|放弃|删除|离开|退出游戏|premium|coin|crystal', re.I)
# The checked-in 720p shop has a bottom souvenir row. Only these exact shelf
# titles may be treated as normal shop text, and never without every anchor.
_SOUVENIR_ROW = 599
_SOUVENIR_TITLES = ('促销优惠券',)


def _verified_coupon_shelf(rows, g, title, x, y, *, allow_dim=False) -> bool:
    """Prove a known souvenir title is a real shelf row, never a payment prompt."""
    if g is None or title not in _SOUVENIR_TITLES:
        return False
    row = _SOUVENIR_ROW
    column = 81 + round((x-81)/116) * 116
    if not (80 <= column <= 830 and abs(x-column) <= 10 and abs(y-row) <= 9):
        return False
    # Require the normal shop layout anchors: top-left title, both card tabs,
    # bottom-right purchase button, hotel-coin wallet and lit button pixels.
    # Only callers that already proved a read-only receipt or an insufficient
    # balance exit may pass allow_dim, because those states disable the button.
    if (not any(t in _SHOP_TITLES and ax <= 230 and 15 <= ay <= 92 for t,ax,ay in rows)
            or [t for t,ax,ay in rows if 970 <= ax <= 1240 and 639 <= ay <= 680] != ['购买']
            or not any(t in ('查看催化剂', '查看礼宾卡')
                       and abs(ax-1010) <= 24 and abs(ay-41) < 12 for t,ax,ay in rows)):
        return False
    if (not any(t == '纪念品' and abs(ax-54) <= 12 and abs(ay-464) <= 9 for t,ax,ay in rows)
            or parse_shop_balance(rows, g) is None
            or not (allow_dim or _matches(g, 'purchase', 1090, 647))):
        return False
    price = _coin_value([(t,ax,ay) for t,ax,ay in rows
                         if abs(ax-column) < 51 and 16 <= ay-row <= 40],
                        g, 'coin', column-20, row+21)
    return price is not None and price > 0


def _harp_description(rows, *, notice=False):
    """A souvenir name in the harp stat text is not a currency prompt.

    Match the complete paragraph in its own pane. Keep all other OCR tokens,
    even another copy of the souvenir name, in the normal payment checks.
    """
    if notice:
        name = [t for t, x, y in rows if 514 <= x <= 768 and 241 <= y <= 290]
        box = (523, 300, 760, 490)
    else:
        name = [t for t, x, y in rows if 930 <= x <= 1230 and 93 <= y <= 131]
        box = (930, 242, 1240, 336)
    if name != ['弹奏竖琴']:
        return rows
    x1, y1, x2, y2 = box
    lines = [row for row in rows if x1 <= row[1] <= x2 and y1 <= row[2] <= y2]
    paragraph = ''.join(clean(t) for t, _, _ in sorted(lines, key=lambda r: (r[2], r[1])))
    if not re.fullmatch(
            r'谐振暴击高于100%时,超出的部分将以100%比例转化为谐振暴击倍率。'
            r'同时拥有纪念品\[双币灼烧\]时,谐振暴击倍率再提升100%[。.]?', paragraph):
        return rows
    return [row for row in rows if row not in lines]


def _has_shop_redline(rows, g=None, *, allow_dim_coupon=False) -> bool:
    # Exempt only exact controls of this shop and one fully verified known
    # souvenir shelf title. Unknown spending/identity prompts (including split
    # OCR tokens, popups and any other 券/券类 payment) still use shared guards.
    other = []
    coupon_seen = False
    for t, x, y in rows:
        if t in (*_SHOP_TITLES, '已购买'):
            continue
        if t == '购买' and abs(x-1109) < 20 and abs(y-659) < 12:
            continue
        if not coupon_seen and _verified_coupon_shelf(
                rows, g, t, x, y, allow_dim=allow_dim_coupon):
            coupon_seen = True
            continue
        other.append((t.replace('旅馆币', ''), x, y))
    return bool(has_redline(other) or _OTHER_COST.search(game_text.warning_text(other)))


@dataclass(frozen=True)
class ShopAction:
    kind: str  # enter | buy (select shelf) | confirm (debit) | notice | bonus | recast | recast_notice | receipt | exit | wait
    point: tuple[int, int] | None
    label: str
    item_key: str = ''
    price: int | None = None
    balance: int | None = None
    recast_key: str = ''

    def matches(self, other) -> bool:
        """OCR centres may move a few pixels, but terms must never change."""
        if other is None or replace(self, point=other.point) != other:
            return False
        return self.point == other.point or bool(
            self.point and other.point and all(abs(x-y) <= 8 for x, y in zip(self.point, other.point)))


def find_free_refresh(reader, img) -> tuple[int, int] | None:
    """Detect a verified zero-cost free-refresh button on the hotel card page."""
    if reader is None or img is None:
        return None
    rows = normalize_words(reader.words(img, 120, 595, 1160, 705, .78, 1.8))
    if (not rows or has_redline(rows)
            or _OTHER_COST.search(game_text.warning_text(rows))
            or re.search(r'用完|用尽|耗尽|不足|已达上限|非免费|(?:^|[^0-9])0/[0-9]',
                         game_text.warning_text(rows))):
        return None
    refresh_hits = [(clean(t), x, y) for t, x, y in rows if '刷新' in clean(t)]
    if len(refresh_hits) != 1:
        return None
    label, rx, ry = refresh_hits[0]
    if not (120 <= rx < 1030 and 595 <= ry <= 705):
        return None
    nearby = [clean(t) for t, x, y in rows
              if abs(x-rx) <= 145 and abs(y-ry) <= 56 and '刷新' not in clean(t)]
    # Do not mistake "非免费刷新", "免费刷新 0/1", a sold-out counter
    # or a new price printed beside the old label for a free action.
    if label == '刷新':
        if nearby in (['免费'], ['0']) and any(
                clean(t) == nearby[0] and abs(x-rx) <= 90 and abs(y-ry) <= 18 for t,x,y in rows):
            return rx, ry
        return None
    if len(nearby) == 1 and re.fullmatch(r'\(?[0-9]+/[0-9]+\)?', nearby[0]):
        label += nearby.pop()
    if nearby or not label.startswith('免费刷新'):
        return None
    counter = label.removeprefix('免费刷新')
    if counter:
        if counter.startswith('(') and counter.endswith(')'):
            counter = counter[1:-1]
        match = _REMAINING.fullmatch(counter)
        if not match or int(match[1]) > int(match[2]):
            return None
    return rx, ry


def same_offer_frame(previous, current):
    """Only identical pixels can renew a slow OCR check without rereading."""
    return (previous is not None and current is not None
            and previous.shape == current.shape == (720, 1280, 3)
            and np.array_equal(previous[20:705], current[20:705]))


def same_shop_offer(previous, current, reader, action):
    """Revalidate a slow, fully read shop on a *fresh* frame.

    The wallet badge, close icon, detail art and lit purchase button shimmer.
    Keep the shelf, numeric counters, description, modals and selected border
    byte-identical. Never use this shortcut for refreshes, notices or recasts.
    """
    if (action is None or action.kind not in ('buy', 'confirm', 'exit')
            or previous is None or current is None or reader is None
            or previous.shape != (720, 1280, 3) or current.shape != previous.shape
            or not previous.dtype == current.dtype == np.uint8):
        return False
    diff = cv2.absdiff(previous, current)
    diff[22:60, 1210:1252] = 0   # close ornament
    diff[24:58, 1064:1094] = 0   # currency icon, not digits
    diff[84:231, 928:1251] = 0   # selected detail art and name
    diff[638:681, 965:1253] = 0  # animated gold button
    if np.any(diff[20:705]):
        return False
    g = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
    if not _matches(g, 'wallet', 1066, 28):
        return False
    # The only action that may spend coins must prove the item, price,
    # currency, enabled glyph and two separate numeric readings once more.
    if action.kind == 'confirm':
        names = [clean(t) for t, _, _ in reader.words(current, 930, 89, 1090, 137, .78, 1.6)]
        if (action.point != (1109, 659) or not action.item_key or names != [action.item_key]
                or type(action.price) is not int or type(action.balance) is not int
                or not 0 <= action.price <= action.balance
                or not _matches(g, 'price', 1070, 601)
                or not amounts_still_valid(reader, current, action)):
            return False
    if action.kind != 'exit' and (g[649:668, 1036:1074].mean() < 155
                                  or not _matches(g, 'purchase', 1090, 647)):
        return False
    return True


def _amount(rows, *, allow_free=False) -> int | None:
    """Exactly one amount with its currency. Never pick the nearest of two prices."""
    values = []
    labels = []
    for t, x, y in rows:
        m = _COINS.fullmatch(t)
        if m:
            values.append((int((m[1] or m[2]).replace(',', '')), x, y, True))
        elif t in ('旅馆币', '旅馆币:', '旅馆币余额', '旅馆币余额:'):
            labels.append((x, y))
        elif allow_free and t == '免费':
            values.append((0, x, y, True))
        elif re.fullmatch(_AMOUNT, t):
            values.append((int(t.replace(',', '')), x, y, False))
        elif re.search(r'[0-9]|币|免费', t):
            return None
    if len(values) != 1:
        return None
    value, x, y, tagged = values[0]
    if tagged:
        return value if not labels else None
    if len(labels) == 1 and abs(x-labels[0][0]) <= 125 and abs(y-labels[0][1]) <= 14:
        return value
    return None


def _matches(g, key, x, y, minimum=.82, contrast=.50):
    template = T[key]
    h, w = template.shape
    roi = g[y-4:y+h+4, x-4:x+w+4]
    if roi.shape[0] < h or roi.shape[1] < w:
        return False
    _, quality, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED))
    return quality >= minimum and roi[v:v+h, u:u+w].std() >= contrast * template.std()


def vendor_prompt(g, reader, img):
    """The F badge and hotel HUD are checked separately by the caller."""
    return _matches(g, 'vendor', 675, 366) and any(
        t == '购买' and abs(x-720) < 13 and abs(y-375) < 9
        for t, x, y in reader.words(img, 600, 346, 830, 407, .82, 2.))


def _coin_value(rows, g, key, x, y, *, sold=False):
    # The three coin symbols have different sizes. A bare price, zero or
    # counter is never a currency proof on its own.
    # Sold slots dim to ~40% contrast. They may prove a receipt only.
    if not _matches(g, key, x, y, contrast=.30 if sold else .50):
        return None
    amounts = [t for t, x, _ in rows if not (key == 'wallet' and t == '+' and abs(x-1158) <= 8)]
    if len(amounts) != 1 or not re.fullmatch(_AMOUNT, amounts[0]):
        return None
    return int(amounts[0].replace(',', ''))


def amounts_still_valid(reader, img, order):
    """Before charging, independently reread wallet and detail at a larger scale."""
    for area, expected in (((1094,24,1142,58),order.balance), ((1086,589,1155,624),order.price)):
        digits = [clean(t) for t,_,_ in reader.words(img,*area,.80,2.5)]
        if (len(digits) != 1 or not re.fullmatch(_AMOUNT, digits[0])
                or int(digits[0].replace(',', '')) != expected):
            return False
    return True


def parse_shop_balance(rows, g=None) -> int | None:
    """Read only an explicitly identified hotel-coin counter (720p header)."""
    if g is not None:
        return _coin_value([(t,x,y) for t,x,y in rows if 1094 <= x <= 1167 and 22 <= y <= 58],
                           g, 'wallet', 1066, 28)
    return _amount((clean(t), x, y) for t, x, y in normalize_words(rows)
                   if 760 <= x <= 1260 and 10 <= y <= 115)


def _catalyst_score(title: str, policy: str, build: HotelBuild | None) -> int:
    if title in CARD_INDEX['cards']:
        # Some names have multiple effects. Never assume the more lucrative
        # one or use an ambiguous ID to update the remembered build.
        b = build or HotelBuild()
        return min(b.evaluate((Offer('cards', cid, name, 24),), policy=policy)[1]
                   for cid, (name, _) in DATA['cards'].items() if clean(name) == title)
    score = 18
    if policy == 'damage':
        score += sum(8 for k in _DAMAGE_HINTS if k in title)
    elif policy == 'safe':
        score += sum(10 for k in _SAFE_HINTS if k in title)
    else:
        score += sum(5 for k in (_DAMAGE_HINTS + _SAFE_HINTS) if k in title)
    return score


def _shelf(rows, g, title, x, y):
    """Bind item, price and sold banner to one slot, not its neighbours."""
    if g is None:
        # Text-only planning supports labelled OCR exports. The live worker
        # always supplies pixels and cannot use this path to authorize a debit.
        if not (110 <= x <= 890 and 140 <= y <= 560):
            return None
        sold = any(t.startswith(_SOLD_OUT) and abs(x-u) <= 100 and abs(y-v) <= 125
                   for t, u, v in rows)
        price = _amount(((t, u, v) for t, u, v in rows if abs(x-u) <= 110 and 20 <= v-y <= 170),
                        allow_free=True)
        return (x, y), price, sold
    row = 415 if title in CARD_INDEX['gift'] else 229
    column = 81 + round((x-81)/116) * 116
    if not (80 <= column <= 830 and abs(x-column) <= 10 and abs(y-row) <= 9):
        return None
    # The gift icon is vertically centred lower than the catalyst icon.
    sold_y = 374 if row == 415 else 181
    sold = _matches(g, 'sold', column-27, sold_y-8, .78)
    if not sold and any(t.startswith(_SOLD_OUT) and abs(u-column) < 56 and abs(v-sold_y) < 60
                        for t, u, v in rows):
        return None
    price = _coin_value([(t,u,v) for t,u,v in rows if abs(u-column) < 51 and 16 <= v-row <= 36],
                        g, 'coin', column-20, row+21, sold=sold)
    return (column, row), price, sold


def _purchase(rows, g, order):
    """Only the lit right-hand button charges coins. Never click a modal."""
    if order.item_key in _SOUVENIR_TITLES:
        return None
    x, y = order.point
    if (not any(t == ('查看礼宾卡' if y == 415 else '查看催化剂')
                and abs(u-1010) <= 24 and abs(v-41) < 12 for t, u, v in rows)
            or [t for t, u, v in rows if 930 <= u <= 1230 and 93 <= v <= 131] != [order.item_key]
            or _coin_value([(t,u,v) for t,u,v in rows if 980 <= u <= 1210 and 590 <= v <= 625],
                           g, 'price', 1070, 601) != order.price):
        return None
    # Match the border of the selected shelf as well as the detail pane:
    # the two can briefly disagree during a hover/selection animation.
    if (g[y-104:y+26, x-55:x-49].mean(axis=0).max() < 155
            or g[y+30:y+40, x-45:x+45].mean(axis=1).max() < 155
            or g[649:668, 1036:1074].mean() < 155
            or not _matches(g, 'purchase', 1090, 647)):
        return None
    return replace(order, kind='confirm', point=(1109, 659), label='补给商店 · 确认购买')


def shop_notice(reader, img, order, *, bonus=False):
    """An item notice is dismissible, not a purchase receipt or another order."""
    kind = 'gift' if order.point[1] == 415 else 'cards'
    caption = '获得礼宾卡' if kind == 'gift' else '获得催化剂'
    rows = normalize_words(reader.words(img, 15, 25, 1268, 700, .75, 1.))
    if kind == 'gift' and not bonus and order.item_key == '弹奏竖琴':
        rows = _harp_description(rows, notice=True)
    if (has_redline(rows) or _OTHER_COST.search(game_text.warning_text(rows))
            or any(re.search('取消|确认|确定|领取|兑换', t) for t,_,_ in rows)
            or not any(t == caption and abs(x-640) < 25 and abs(y-40) < 12 for t,x,y in rows)
            or not any(t == '点击空白处关闭' and abs(x-640) < 20 and abs(y-593) < 10 for t,x,y in rows)):
        return None
    if bonus:
        # A purchased catalyst may immediately upgrade. This is a second
        # dismissal, never a second purchase or evidence of a debit.
        if (kind != 'cards' or order.kind != 'buy' or order.point[1] != 229
                or order.item_key not in CARD_INDEX['cards']
                or any(re.search('购买|消耗|支付|价格|重置|重试|放弃|退出|关闭商店', t) for t,_,_ in rows)):
            return None
        marks = (('3/3', 561, 166), ('Bonus', 648, 196),
                 ('Lv3', 645, 328), (order.item_key, 639, 353))
        for word, x, y in marks:
            if sum(t == word and abs(u-x) <= 13 and abs(v-y) <= 9 for t,u,v in rows) != 1:
                return None
        if (not any(535 <= x <= 745 and 383 <= y <= 450 and len(t) >= 2 for t,x,y in rows)
                or not all(any(abs(x-col) <= 16 and abs(y-473) <= 10 and re.fullmatch('[一-龥]{2,6}', t)
                               for t,x,y in rows) for col in (591,689))
                or [t for t,x,y in rows if 510 <= x <= 770 and 340 <= y <= 370] != [order.item_key]
                or [t for t,x,y in rows if y >= 528] != ['点击空白处关闭']):
            return None
        return replace(order, kind='bonus', point=(640,593), label='补给商店 · 关闭同名催化剂升级提示')
    if not any(clean(t) == order.item_key and abs(x-640) < 20 and 238 <= y <= 340 for t,x,y in rows):
        # White outlines on the gift animation often spoil one glyph. Only
        # for this blank-area dismissal accept a unique near match in the
        # catalogue. Prices, sales and purchase buttons remain exact.
        if (kind != 'gift' or len(order.item_key) < 4
                or any(clean(t) in CARD_INDEX[kind] and abs(x-640) < 20 and 238 <= y <= 340
                       for t,x,y in rows)):
            return None
        names = {name for t,x,y in reader.words(img,514,241,768,311,.75,2.)
                 if abs(x-640) < 18 and 247 <= y <= 292
                 for name in CARD_INDEX['gift'] if len(name) == len(clean(t))
                 and sum(a != b for a,b in zip(name, clean(t))) <= 1}
        if names != {order.item_key}:
            return None
    return replace(order, kind='notice', point=(640,593), label='补给商店 · 关闭物品提示')


def shop_recast(reader, img, g, order):
    """Bind a free post-Bonus recast to the already debited shelf item."""
    from hotel_route import recast_confirm_point

    if (order.kind != 'buy' or not order.point or order.point[1] != 229
            or order.item_key not in CARD_INDEX['cards']
            or order.balance is None or order.price is None or not 0 < order.price <= order.balance):
        return None
    point = recast_confirm_point(g, reader, img)
    if point is None:
        return None
    rows = normalize_words(reader.words(img, 15, 25, 1268, 700, .75, 1.))
    # A recast has its own shifted wallet. Only its expected remainder
    # may be numeric outside the two panels. Reject any extra prompt.
    if (has_redline(rows) or _OTHER_COST.search(game_text.warning_text(rows))
            or any(re.search('取消|购买|消耗|刷新|领取|兑换|扣除|支付|花费|确定|是否|放弃|付费|结算|价格', t)
                   for t,_,_ in rows)):
        return None
    anchors = [('催化剂重塑', 112, 43), ('请选择1个催化剂进行重塑', 642, 41),
               ('Lv3', 497, 287), ('Lv1', 774, 287), ('确认', *point)]
    if any(sum(t == label and abs(x-u) <= 18 and abs(y-v) <= 9 for t,x,y in rows) != 1
           for label,u,v in anchors):
        return None
    if ([t for t,x,y in rows if 412 <= x <= 592 and 300 <= y <= 324] != [order.item_key]
            or [t for t,x,y in rows if y >= 535] != ['确认']
            or sum('确认' in t for t,_,_ in rows) != 1):
        return None
    target = [t for t,x,y in rows if 687 <= x <= 867 and 300 <= y <= 324]
    if len(target) != 1 or target[0] == order.item_key or target[0] not in CARD_INDEX['cards']:
        return None
    expected = order.balance - order.price
    if any(re.search(r'[¥￥$]', t) or re.search(r'[0-9０-９]', t)
           and not (1134 <= x <= 1181 and 22 <= y <= 60)
           and not (405 <= x <= 870 and 330 <= y <= 490 and re.search(r"[一-龥%％]", t))
           and not any(t == label and abs(x-u) <= 18 and abs(y-v) <= 9
                       for label,u,v in anchors) for t,x,y in rows):
        return None
    if (not _matches(g, 'wallet', 1104, 28)
            or [t for t,x,y in rows if 1134 <= x <= 1181 and 22 <= y <= 60] != [str(expected)]
            or [t for t,_,_ in reader.words(img,1135,23,1182,60,.80,2.5)] != [str(expected)]):
        return None
    return replace(order,kind='recast',point=point,recast_key=target[0],
                   label=f'补给商店 · 确认免费重塑 {order.item_key} → {target[0]}')


def _without_shortfall(rows, g, balance):
    """Recognise only the disabled footer that replaces the normal price.

    After a debit the game can auto-select an unaffordable neighbour. Its
    red price and 入住招待券不足 are sometimes one OCR token. This exception
    is for a proved receipt or non-spending exit only, never a selection.
    """
    if (g is None or balance is None or not _matches(g, 'price', 1016, 601)
            or _matches(g, 'purchase', 1090, 647)
            or g[649:668, 1036:1074].mean() >= 90):
        return rows
    footer = [(t,x,y) for t,x,y in rows if 980 <= x <= 1210 and 590 <= y <= 625]
    if len(footer) == 1:
        t,x,y = footer[0]
        match = re.fullmatch(rf'({_AMOUNT})入住招待券不足', t)
        if not match or abs(x-1091) > 12 or abs(y-607) > 6:
            return rows
        price = match[1]
    elif len(footer) == 2:
        (price,u,v),(t,x,y) = sorted(footer, key=lambda r:r[1])
        if (not re.fullmatch(_AMOUNT, price) or abs(u-1047) > 12 or abs(v-607) > 6
                or t != '入住招待券不足' or abs(x-1111) > 12 or abs(y-607) > 6):
            return rows
    else:
        return rows
    if int(price.replace(',', '')) <= balance:
        return rows
    return [row for row in rows if row not in footer]


def _receipt_title(text, pending, confirmed):
    """Undo one missing middle dot only for a unique, already charged item."""
    if (not confirmed or pending is None or pending.kind != 'buy'
            or pending.item_key.count('·') != 1 or text != pending.item_key.replace('·','')):
        return text
    matches = [name for group in ('cards','gift') for name, card in CARD_INDEX[group].items()
               if name.replace('·','') == text and card is not None]
    return pending.item_key if matches == [pending.item_key] else text


def plan_shop_action(
    rows,
    *,
    bought: int = 0,
    max_buys: int = MAX_SHOP_BUYS,
    policy: str = 'balanced',
    bought_keys: set[str] | tuple[str, ...] = (),
    build: HotelBuild | None = None,
    pending: ShopAction | None = None,
    confirmed: bool = False,
    g=None,
) -> ShopAction:
    """Plan one step on a verified shop screen. Click delivery is not proof of purchase."""
    norm = [(clean(t), x, y) for t, x, y in normalize_words(rows)]
    wait = ShopAction('wait', None, '补给商店 · 等待核对商品和旅馆币')
    if not any(t in _SHOP_TITLES and x <= 230 and 15 <= y <= 92 for t,x,y in norm):
        return wait
    balance = parse_shop_balance(norm, g)
    if g is not None:
        if (balance is None or [t for t,x,y in norm if 970 <= x <= 1240 and 639 <= y <= 680] != ['购买']
                or not any(t in ('查看催化剂','查看礼宾卡') and abs(x-1010) <= 24 and abs(y-41) < 12
                           for t,x,y in norm)):
            return wait
    if g is not None and pending and confirmed:
        norm = [(_receipt_title(t, pending, confirmed), x, y) for t,x,y in norm]
    already = set(bought_keys)
    limit = min(max_buys, MAX_SHOP_BUYS)
    planned = None
    candidates = []
    known_shelf = False
    over_budget = False
    if pending is None and bought >= limit and not confirmed:
        planned = ShopAction('exit', None, f'补给商店 · 已采购 {bought} 件，返回房间')
    else:
        for t, x, y in norm:
            if not t or t in _SOUVENIR_TITLES:
                continue
            gift = CARD_INDEX['gift'].get(t) is not None
            catalyst = t in CARD_INDEX['cards']
            if g is None:
                gift = gift or re.fullmatch('礼宾卡·[\u4e00-\u9fff]{1,12}', t)
                catalyst = catalyst or re.fullmatch('催化剂·[\u4e00-\u9fff]{1,12}', t)
            if not (gift or catalyst) or sum(t == u and a < 890 for u,a,_ in norm) != 1:
                continue
            shelf = _shelf(norm, g, t, x, y)
            if shelf is None:
                continue
            point, price, sold = shelf
            if price is None:
                continue
            if balance is not None and price > balance:
                over_budget = True
            if t in already:
                continue
            known_shelf = True
            if pending is not None:
                if (pending.kind != 'buy' or bought >= limit or pending.point != point
                        or pending.item_key != t or pending.price != price or pending.balance is None
                        or price > pending.balance or g is None):
                    continue
                if confirmed:
                    if sold and balance == pending.balance - price:
                        planned = replace(pending, kind='receipt', label='补给商店 · 已核对购买结果')
                    else:
                        planned = wait
                elif not sold and balance == pending.balance:
                    planned = _purchase(norm, g, pending) or wait
                else:
                    planned = wait
                break

            if sold or (price and (balance is None or price > balance)):
                continue
            if gift:
                candidates.append((2, 100 - price * .01, point, t, price))
            elif catalyst:
                sc = _catalyst_score(t, policy, build)
                if sc >= CATALYST_MIN_SCORE:
                    candidates.append((1, sc - price * .01, point, t, price))
    if planned is None:
        if pending is not None or confirmed:
            planned = wait
        elif not candidates:
            if balance is None or not (known_shelf or already):
                planned = wait
            else:
                planned = ShopAction('exit', None, '补给商店 · 无可购目标或余额不足，返回房间')
        else:
            _, _, pt, title, price = max(candidates, key=lambda item: item[:2])
            planned = ShopAction('buy', pt, f'补给商店 · 购买 {title}', title, price, balance)

    # A dimmed purchase button may only be accepted for two read-only proofs:
    # the exact verified confirmed order is sold out with the exact balance
    # delta, or no candidate remains and a visible shelf price exceeds the
    # exact balance. Neither path can select, debit, or skip a purchasable item.
    receipt_proof = (
        planned.kind == 'receipt' and pending is not None and confirmed
        and pending.kind == 'buy' and pending.item_key not in _SOUVENIR_TITLES
        and planned.item_key == pending.item_key and planned.price == pending.price
        and planned.balance == pending.balance and pending.balance is not None
        and pending.price is not None and balance == pending.balance - pending.price)
    exit_proof = (
        planned.kind == 'exit' and pending is None and not confirmed
        and bought < limit and not candidates and balance is not None and over_budget)
    complete = (planned.kind == 'exit' and pending is None and not confirmed
                and bought == limit == MAX_SHOP_BUYS and len(already) == bought)
    allow_dim = g is not None and (receipt_proof or exit_proof or complete)
    checked = _without_shortfall(norm, g, balance) if allow_dim else norm
    if g is not None:
        checked = _harp_description(checked)
    if (_has_shop_redline(checked, g, allow_dim_coupon=allow_dim)
            or any(re.search('取消|确认|确定|是否|兑换', t) for t,_,_ in norm)):
        return ShopAction('wait', None, '补给商店 · 检测到敏感词，请手动核对')
    return planned
