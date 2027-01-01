"""QA85: second same-name Bonus 3/3 upgrade notice after a shop purchase.

Offline contract tests only. They replay the real Hotel observe_shop two-frame
debounce, shop_still_valid recheck and record transitions with tiny templates
and OCR rows; no game window, input dispatch or network access is used.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from actions import DEFAULTS
import hotel
import hotel_shop as shop


CFG = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True, hotel_auto_shop=True)

# Live OCR of the second card in the QA85 猛火油 reproduction.
BONUS_ROWS = (
    ('获得催化剂', 641, 39),
    ('3/3', 561, 166),
    ('Bonus', 648, 196),
    ('Lv3', 645, 328),
    ('猛火油', 639, 353),
    ('说明文字', 639, 399),
    ('协战', 591, 473),
    ('增益', 689, 473),
    ('点击空白处关闭', 639, 592),
)


class Reader:
    def __init__(self, rows):
        self.rows = rows

    def words(self, img, x, y, r, b, *args):
        return [(t, u, v) for t, u, v in self.rows if x <= u < r and y <= v < b]


def paste(img, source, key, xy=None):
    x, y = xy if xy is not None else source['xy_' + key]
    tile = source[key]
    h, w = tile.shape
    img[y:y+h, x:x+w] = tile[:, :, None]


def shelf(*, balance=215, price=180, detail=180, name='猛火油',
          sold=False, selected=True):
    """First catalyst shelf row (81,229), price 180, balance 215."""
    img = np.zeros((720, 1280, 3), np.uint8)
    paste(img, hotel.T, 'shop')
    paste(img, shop.T, 'wallet', (1066, 28))
    paste(img, shop.T, 'coin', (61, 250))
    rows = [('商店', 87, 43), ('查看催化剂', 1010, 41),
            (str(balance), 1122, 40), ('+', 1158, 41),
            (name, 81, 229), (str(price), 81, 255),
            (name, 987, 113), ('购买', 1109, 659)]
    if selected:
        img[125:255, 28:30] = img[264:266, 36:126] = 221
    if sold:
        paste(img, shop.T, 'sold', (54, 173))
        img[250:264, 61:74] //= 2
        rows.extend([('已售罄', 81, 181), ('已售罄', 1092, 608)])
    else:
        paste(img, shop.T, 'price', (1070, 601))
        paste(img, shop.T, 'purchase', (1090, 647))
        img[649:668, 1036:1074] = 210
        rows.append((str(detail), 1093, 607))
    return img, Reader(rows)


def first_notice():
    return np.zeros((720, 1280, 3), np.uint8), Reader([
        ('获得催化剂', 641, 39),
        ('1/3', 561, 166),
        ('Lv1', 645, 240),
        ('猛火油', 639, 270),
        ('点击空白处关闭', 639, 592),
    ])


def bonus_notice(rows=None):
    return (np.zeros((720, 1280, 3), np.uint8),
            Reader(list(BONUS_ROWS if rows is None else rows)))


class ShopNoticeBonus85(unittest.TestCase):
    def setUp(self):
        self.img = np.zeros((720, 1280, 3), np.uint8)
        self.order = shop.ShopAction(
            'buy', (81, 229), '补给商店 · 购买 猛火油', '猛火油', 180, 215)

    def notice(self, rows, *, order=None, bonus=True):
        return shop.shop_notice(
            Reader(rows), self.img, self.order if order is None else order,
            bonus=bonus)

    def test_bonus_only_returns_bonus_and_default_unchanged(self):
        bonus = self.notice(BONUS_ROWS)
        self.assertIsNotNone(bonus)
        self.assertEqual(bonus.kind, 'bonus')
        self.assertEqual(bonus.item_key, '猛火油')
        self.assertEqual(bonus.price, 180)
        self.assertEqual(bonus.balance, 215)
        self.assertLessEqual(abs(bonus.point[0] - 640), 4)
        self.assertLessEqual(abs(bonus.point[1] - 593), 4)

        first_rows = first_notice()[1].rows
        # bonus=True must never fall back to a normal notice or another kind.
        self.assertIsNone(self.notice(first_rows))
        # Default logic is unchanged: Bonus card is not a normal notice.
        self.assertIsNone(self.notice(BONUS_ROWS, bonus=False))
        normal = self.notice(first_rows, bonus=False)
        self.assertIsNotNone(normal)
        self.assertEqual(normal.kind, 'notice')
        self.assertEqual(normal.item_key, '猛火油')

    def test_bonus_requires_same_order_and_exact_name(self):
        other = shop.ShopAction(
            'buy', (81, 229), 'x', '奇袭的回声', 180, 215)
        self.assertIsNone(self.notice(BONUS_ROWS, order=other))
        gift = shop.ShopAction(
            'buy', (81, 415), 'x', '午后秘话', 120, 240)
        self.assertIsNone(self.notice(BONUS_ROWS, order=gift))
        for name in ('奇袭的回声', '猛火由', '猛火油·改'):
            rows = [(name if t == '猛火油' else t, x, y)
                    for t, x, y in BONUS_ROWS]
            self.assertIsNone(self.notice(rows), name)
        rows = [row for row in BONUS_ROWS if row[0] != '猛火油']
        self.assertIsNone(self.notice(rows), 'missing-name')

    def test_bonus_requires_full_unique_markers(self):
        for token in ('3/3', 'Bonus', 'Lv3', '说明文字', '协战', '增益',
                      '获得催化剂', '点击空白处关闭'):
            rows = [row for row in BONUS_ROWS if row[0] != token]
            self.assertIsNone(self.notice(rows), token)

    def test_fake_bonus_high_risk_and_price_never_clicked(self):
        for extra in (('购买', 1109, 659), ('确认', 760, 480),
                      ('取消', 430, 480), ('兑换', 760, 480),
                      ('充值', 760, 400), ('120旅馆币', 640, 450),
                      ('¥120', 640, 450), ('商店', 87, 43)):
            rows = list(BONUS_ROWS) + [extra]
            self.assertIsNone(self.notice(rows), extra)


class HotelBonus85(unittest.TestCase):
    def setUp(self):
        self.h = hotel.Hotel()
        self.now = 10.

    def sample(self, screen, cfg=CFG):
        self.now += .95
        return self.h.observe(screen[0], None, screen[1], cfg, self.now)

    def deliver(self, screen, kind, cfg=CFG):
        first = self.sample(screen, cfg)
        self.assertFalse(first.action, first.label)
        seen = self.sample(screen, cfg)
        self.assertTrue(seen.action, seen.label)
        self.assertIsNotNone(self.h.shop_ready, seen.label)
        self.assertEqual(self.h.shop_ready[0].kind, kind)
        self.assertTrue(self.h.shop_still_valid(*screen, seen, cfg, self.now))
        self.h.record(seen, self.now)
        return seen

    def start_fourth_order(self):
        self.h.shop_buys = 3
        self.h.shop_bought_keys = ('生水银', '奇袭的回声', '午后秘话')
        buy = self.deliver(shelf(), 'buy')
        self.assertEqual(buy.point, (162, 458))
        confirm = self.deliver(shelf(), 'confirm')
        self.assertEqual(confirm.point, (2218, 1318))
        self.assertEqual(self.h.shop_pending_key, '猛火油')
        self.assertTrue(self.h.shop_confirmed)
        self.assertEqual(self.h.shop_buys, 3)

    def test_second_bonus_once_then_receipt_books_fourth_order(self):
        self.start_fourth_order()
        keys_before = self.h.shop_bought_keys
        self.assertFalse(self.h.shop_notice_sent)
        self.assertFalse(self.h.shop_bonus_sent)

        # Re-showing the still-unsold shelf must never authorize a second debit.
        for _ in range(2):
            self.assertFalse(self.sample(shelf()).action)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_pending_key, '猛火油')

        # The Bonus card cannot replace the still-missing first notice.
        for _ in range(2):
            self.assertFalse(self.sample(bonus_notice()).action)
        self.assertFalse(self.h.shop_notice_sent)
        self.assertFalse(self.h.shop_bonus_sent)
        self.assertEqual(self.h.shop_buys, 3)

        first = self.deliver(first_notice(), 'notice')
        self.assertEqual(first.point, (1280, 1186))
        self.assertTrue(self.h.shop_notice_sent)
        self.assertFalse(self.h.shop_bonus_sent)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_bought_keys, keys_before)

        bonus = self.deliver(bonus_notice(), 'bonus')
        self.assertEqual(bonus.action, 'click')
        self.assertLessEqual(abs(bonus.point[0] - 1280), 4)
        self.assertLessEqual(abs(bonus.point[1] - 1186), 6)
        self.assertTrue(self.h.shop_notice_sent)
        self.assertTrue(self.h.shop_bonus_sent)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_bought_keys, keys_before)

        # A third identical presentation is not dismissible again.
        for _ in range(2):
            self.assertFalse(self.sample(bonus_notice()).action)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_pending_key, '猛火油')

        # Sold-out receipt must match this order and balance delta; a changed
        # price is neither a receipt nor a new charge.
        changed = shelf(balance=35, price=120, detail=120, sold=True)
        for _ in range(2):
            self.assertFalse(self.sample(changed).action)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_bought_keys, keys_before)

        receipt = shelf(balance=35, sold=True)
        self.assertFalse(self.sample(receipt).action)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_bought_keys, keys_before)
        done = self.sample(receipt)
        self.assertFalse(done.action)
        self.assertIn('已核对购买结果', done.label)
        self.assertEqual(self.h.shop_buys, 4)
        self.assertEqual(self.h.shop_bought_keys.count('猛火油'), 1)
        self.assertIsNone(self.h.shop_order)
        self.assertEqual(self.h.shop_pending_key, '')

    def test_bonus_precondition_and_fake_popups_never_clicked(self):
        self.start_fourth_order()

        for _ in range(2):
            self.assertFalse(self.sample(bonus_notice()).action)
        self.assertFalse(self.h.shop_notice_sent)
        self.assertFalse(self.h.shop_bonus_sent)

        changed = shelf(price=120, detail=120, balance=215)
        for _ in range(2):
            self.assertFalse(self.sample(changed).action)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_pending_key, '猛火油')

        self.deliver(first_notice(), 'notice')
        self.assertTrue(self.h.shop_notice_sent)
        self.assertFalse(self.h.shop_bonus_sent)

        wrong_name = [
            ('奇袭的回声' if t == '猛火油' else t, x, y)
            for t, x, y in BONUS_ROWS
        ]
        fake_risk = list(BONUS_ROWS) + [
            ('120旅馆币', 640, 450),
            ('购买', 1109, 659),
            ('取消', 430, 480),
        ]
        for rows in (wrong_name, fake_risk):
            for _ in range(2):
                self.assertFalse(self.sample(bonus_notice(rows)).action)
        self.assertFalse(self.h.shop_bonus_sent)
        self.assertTrue(self.h.shop_notice_sent)
        self.assertEqual(self.h.shop_buys, 3)
        self.assertEqual(self.h.shop_pending_key, '猛火油')
        self.assertEqual(self.h.shop_order.item_key, '猛火油')

        # Rejected fakes must not consume the one allowed Bonus dismissal.
        self.deliver(bonus_notice(), 'bonus')
        self.assertTrue(self.h.shop_bonus_sent)
        self.assertEqual(self.h.shop_buys, 3)

    def recast(self, *, amount='35', source='猛火油', target='橘火石',
               missing='', extra=()):
        from tests.test_hotel_recast import page
        img = page(missing)
        paste(img, shop.T, 'wallet', (1104, 28))
        rows = [
            ('催化剂重塑', 112, 43), ('请选择1个催化剂进行重塑', 642, 41),
            (amount, 1159, 41), ('+', 1197, 41),
            ('Lv3', 497, 287), ('Lv1', 774, 287),
            (source, 501, 311), (target, 778, 311), ('确认', 1145, 659),
        ]
        return img, Reader(rows + list(extra))

    def test_recast_follows_paid_bonus_but_books_only_original_order(self):
        self.start_fourth_order()
        for _ in range(2):
            self.assertFalse(self.sample(self.recast()).action)
        self.deliver(first_notice(), 'notice')
        for _ in range(2):
            self.assertFalse(self.sample(self.recast()).action)
        self.deliver(bonus_notice(), 'bonus')
        seen = self.deliver(self.recast(), 'recast')
        self.assertEqual(seen.point, (2290, 1318))
        self.assertEqual(self.h.shop_recast_key, '橘火石')
        self.assertEqual(self.h.shop_buys, 3)
        # A stale confirm or a second card for the original item is not the result.
        for screen in (self.recast(), first_notice()):
            for _ in range(2):
                self.assertFalse(self.sample(screen).action)
        result, reader = first_notice()
        reader.rows = [('橘火石' if t == '猛火油' else t, x, y) for t, x, y in reader.rows]
        self.deliver((result, reader), 'recast_notice')
        self.assertTrue(self.h.shop_recast_notice)
        for _ in range(2):
            self.assertFalse(self.sample((result, reader)).action)
        self.assertEqual(self.h.shop_buys, 3)
        for _ in range(2):
            self.assertFalse(self.sample(shelf(balance=35, sold=True)).action)
        self.assertEqual(self.h.shop_buys, 4)
        self.assertEqual(self.h.shop_bought_keys[-1], '猛火油')
        self.assertFalse(self.h.shop_recast_key)
        self.assertFalse(self.h.shop_recast_notice)
        self.assertIsNone(self.h.shop_order)

    def test_recast_needs_matching_card_balance_and_free_button_on_fresh_frame(self):
        self.start_fourth_order()
        self.deliver(first_notice(), 'notice')
        self.deliver(bonus_notice(), 'bonus')
        self.assertFalse(self.sample(self.recast()).action)
        seen = self.sample(self.recast())
        self.assertEqual(seen.action, 'click')
        self.assertTrue(self.h.shop_still_valid(*self.recast(), seen, CFG, self.now))
        for changes in [
                {'source': '橘火石'}, {'target': '猛火油'}, {'target': '未知'},
                {'amount': '34'}, {'amount': '215'}, {'missing': 'recast_arrow'},
                {'missing': 'light'}, {'missing': 'recast_ok'},
                {'extra': [('35', 1159, 41)]}, {'extra': [('确认', 1137, 620)]},
                {'extra': [('花费20', 712, 500)]}, {'extra': [('20', 1090, 507)]},
                {'extra': [('是否购买', 700, 500)]}, {'extra': [('使用券', 500, 180)]},
                {'extra': [('取消', 780, 659)]}, {'extra': [('领取', 610, 392)]}]:
            with self.subTest(changes=changes):
                self.assertFalse(self.h.shop_still_valid(
                    *self.recast(**changes), seen, CFG, self.now))
        self.assertFalse(self.h.shop_recast_key)
        self.assertEqual(self.h.shop_buys, 3)


if __name__ == '__main__':
    unittest.main()
