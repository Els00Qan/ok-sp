"""QA85 offline tests: dimmed purchase button on the coupon shelf.

A sold-out or unaffordable selection dims the bottom-right purchase button.
The verified souvenir coupon row must still allow only read-only receipt or
insufficient-balance exit when the exact order/shelf/balance proof holds, and
must keep blocking the rest of the redline surface.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import hotel_shop as shop


class Reader:
    def __init__(self, rows):
        self.rows = rows

    def words(self, img, x, y, r, b, *args):
        return [(t, u, v) for t, u, v in self.rows if x <= u < r and y <= v < b]


def paste(img, key, xy, *, scale=1.0):
    x, y = xy
    tile = shop.T[key]
    h, w = tile.shape
    if scale != 1.0:
        tile = (tile.astype(np.float32) * scale).astype(np.uint8)
    img[y:y+h, x:x+w] = tile[:, :, None]


def add_shelf(img, rows, *, name, row, price, column=81, sold=False,
              detail=None, selected=False):
    coin_xy = (column-20, row+21)
    paste(img, 'coin', coin_xy, scale=.5 if sold else 1.0)
    rows.extend([(name, column, row), (str(price), column, row+27)])
    if sold:
        sold_y = 374 if row == 415 else 181
        paste(img, 'sold', (column-27, sold_y-8))
        rows.extend([('已售罄', column, sold_y), ('已售罄', 1092, 608)])
    else:
        if detail is not None:
            paste(img, 'price', (1070, 601))
            rows.append((str(detail), 1093, 607))
        if selected:
            img[row-104:row+26, column-53:column-51] = 221
            img[row+35:row+37, column-45:column+45] = 221
            img[649:668, 1036:1074] = 210


def coupon_screen(*, balance=35, purchase='dim', layout=True, section=True,
                  wallet=True, tab='查看催化剂', coupon=True,
                  coupon_title='促销优惠券', coupon_pos=(81, 597),
                  coupon_price='180', coupon_price_pos=(82, 627),
                  coupon_coin=True, coupon_coin_xy=(61, 620),
                  shelves=(), extra=()):
    img = np.zeros((720, 1280, 3), np.uint8)
    rows = []
    if layout:
        rows.extend([('商店', 87, 43), (tab, 1010, 41), ('购买', 1109, 659)])
    if wallet:
        paste(img, 'wallet', (1066, 28))
        rows.extend([(str(balance), 1122, 40), ('+', 1158, 41)])
    if purchase == 'lit':
        paste(img, 'purchase', (1090, 647))
    elif purchase == 'dim':
        # Disabled controls are about half contrast, like the sold coin slots.
        paste(img, 'purchase', (1090, 647), scale=.5)
    if section:
        rows.append(('纪念品', 54, 464))
    if coupon:
        rows.append((coupon_title, *coupon_pos))
        if coupon_price is not None:
            rows.append((str(coupon_price), *coupon_price_pos))
        if coupon_coin:
            paste(img, 'coin', coupon_coin_xy)
    for shelf in shelves:
        add_shelf(img, rows, **shelf)
    rows.extend(extra)
    return img, Reader(rows)


def sold_oil_screen(**kwargs):
    shelves = kwargs.pop('shelves', ())
    return coupon_screen(
        shelves=(dict(name='猛火油', row=229, price=180, sold=True), *shelves),
        **kwargs)


PENDING_OIL = shop.ShopAction(
    'buy', (81, 229), '补给商店 · 购买 猛火油', '猛火油', 180, 215)


class HotelDimReceipt85(unittest.TestCase):
    def test_dim_coupon_requires_proof_and_default_redline_stays_strict(self):
        img, reader = coupon_screen(balance=35, purchase='dim')
        g = img[:, :, 0]
        self.assertFalse(shop._verified_coupon_shelf(
            reader.rows, g, '促销优惠券', 81, 597))
        self.assertTrue(shop._verified_coupon_shelf(
            reader.rows, g, '促销优惠券', 81, 597, allow_dim=True))
        self.assertTrue(shop._has_shop_redline(reader.rows, g))
        action = shop.plan_shop_action(reader.rows, g=g)
        self.assertEqual(action.kind, 'wait')
        self.assertEqual(action.item_key, '')

        lit_img, lit_reader = coupon_screen(balance=35, purchase='lit')
        self.assertFalse(shop._has_shop_redline(lit_reader.rows, lit_img[:, :, 0]))

    def test_confirmed_sold_order_gets_readonly_receipt_for_exact_delta(self):
        img, reader = sold_oil_screen(balance=35, purchase='dim')
        g = img[:, :, 0]
        action = shop.plan_shop_action(
            reader.rows, bought=3, pending=PENDING_OIL, confirmed=True, g=g)
        self.assertEqual(action.kind, 'receipt')
        self.assertEqual(action.item_key, '猛火油')
        self.assertEqual(action.price, 180)
        self.assertEqual(action.balance, 215)
        self.assertEqual(action.point, (81, 229))

        lit_img, lit_reader = sold_oil_screen(balance=35, purchase='lit')
        self.assertEqual(shop.plan_shop_action(
            lit_reader.rows, bought=3, pending=PENDING_OIL,
            confirmed=True, g=lit_img[:, :, 0]).kind, 'receipt')

    def test_receipt_proof_rejects_wrong_delta_item_price_and_forged_coupon(self):
        bad_screens = (
            ('balance-high', sold_oil_screen(balance=36, purchase='dim')),
            ('balance-unchanged', sold_oil_screen(balance=215, purchase='dim')),
            ('wrong-price', coupon_screen(balance=35, purchase='dim', shelves=(
                dict(name='猛火油', row=229, price=120, sold=True),))),
            ('wrong-item', coupon_screen(balance=35, purchase='dim', shelves=(
                dict(name='生水银', row=229, price=180, sold=True),))),
            ('wrong-slot', coupon_screen(balance=35, purchase='dim', shelves=(
                dict(name='猛火油', row=229, price=180, column=197, sold=True),))),
            ('not-sold', coupon_screen(balance=35, purchase='dim', shelves=(
                dict(name='猛火油', row=229, price=180, sold=False),))),
        )
        for name, (img, reader) in bad_screens:
            with self.subTest(name=name):
                action = shop.plan_shop_action(
                    reader.rows, bought=3, pending=PENDING_OIL,
                    confirmed=True, g=img[:, :, 0])
                self.assertEqual(action.kind, 'wait')
                self.assertEqual(action.item_key, '')

        img, reader = sold_oil_screen(balance=35, purchase='dim')
        coupon_pending = shop.ShopAction(
            'buy', (81, 597), '补给商店 · 购买 促销优惠券',
            '促销优惠券', 180, 215)
        for confirmed in (False, True):
            action = shop.plan_shop_action(
                reader.rows, bought=3, pending=coupon_pending,
                confirmed=confirmed, g=img[:, :, 0])
            self.assertEqual(action.kind, 'wait')

    def test_receipt_proof_requires_coupon_anchors_and_other_redlines_blocked(self):
        bad_coupons = (
            ('missing-section', sold_oil_screen(balance=35, section=False)),
            ('wrong-section', sold_oil_screen(
                balance=35, section=False, extra=(('纪念品', 300, 300),))),
            ('missing-wallet', sold_oil_screen(balance=35, wallet=False)),
            ('wrong-coupon-position', sold_oil_screen(
                balance=35, coupon_pos=(300, 597))),
            ('missing-coupon-coin', sold_oil_screen(
                balance=35, coupon_coin=False)),
            ('missing-coupon-price', sold_oil_screen(
                balance=35, coupon_price=None)),
            ('unknown-coupon-title', sold_oil_screen(
                balance=35, coupon_title='优惠券')),
        )
        for name, (img, reader) in bad_coupons:
            with self.subTest(name=name):
                action = shop.plan_shop_action(
                    reader.rows, bought=3, pending=PENDING_OIL,
                    confirmed=True, g=img[:, :, 0])
                self.assertEqual(action.kind, 'wait')

        for extra in (('使用优惠券', 760, 480), ('点券', 300, 300),
                      ('确认', 760, 480), ('充值', 760, 400),
                      ('余额不足', 300, 300), ('钻石', 300, 300)):
            with self.subTest(extra=extra):
                img, reader = sold_oil_screen(balance=35, extra=(extra,))
                action = shop.plan_shop_action(
                    reader.rows, bought=3, pending=PENDING_OIL,
                    confirmed=True, g=img[:, :, 0])
                self.assertEqual(action.kind, 'wait')

    def test_dim_button_never_confirms_debit(self):
        img, reader = coupon_screen(
            balance=215, purchase='dim', shelves=(
                dict(name='猛火油', row=229, price=180, sold=False,
                     detail=180, selected=True),),
            extra=(('猛火油', 987, 113),))
        g = img[:, :, 0]
        self.assertIsNone(shop._purchase(reader.rows, g, PENDING_OIL))
        action = shop.plan_shop_action(
            reader.rows, bought=3, pending=PENDING_OIL,
            confirmed=False, g=g)
        self.assertEqual(action.kind, 'wait')
        self.assertNotIn(action.kind, ('buy', 'confirm', 'receipt'))

    def test_insufficient_balance_gets_readonly_exit_without_skipping_candidates(self):
        # Exact measured state after the fourth purchase: balance 35, sold oil 180.
        img, reader = sold_oil_screen(balance=35, purchase='dim')
        g = img[:, :, 0]
        action = shop.plan_shop_action(
            reader.rows, bought=4,
            bought_keys=('生水银', '奇袭的回声', '午后秘话', '猛火油'), g=g)
        self.assertEqual(action.kind, 'exit')
        self.assertEqual(action.item_key, '')

        action = shop.plan_shop_action(reader.rows, bought=0, g=g)
        self.assertEqual(action.kind, 'exit')

        # Not clearly insufficient: a price at or below the balance cannot
        # justify treating the dimmed button as an insufficient-balance exit.
        high, high_reader = sold_oil_screen(balance=200, purchase='dim')
        self.assertEqual(shop.plan_shop_action(
            high_reader.rows, bought=0, g=high[:, :, 0]).kind, 'wait')

        # Another affordable item must not be skipped by an early exit.
        affordable, affordable_reader = sold_oil_screen(
            balance=35, purchase='dim', shelves=(
                dict(name='午后秘话', row=415, price=30, sold=False),))
        action = shop.plan_shop_action(
            affordable_reader.rows, bought=0, g=affordable[:, :, 0])
        self.assertEqual(action.kind, 'wait')
        self.assertNotEqual(action.kind, 'exit')

        # The purchase cap keeps its existing behavior even with a dim coupon.
        cap, cap_reader = sold_oil_screen(balance=35, purchase='dim')
        self.assertEqual(shop.plan_shop_action(
            cap_reader.rows, bought=6, g=cap[:, :, 0]).kind, 'wait')

        # Forged or unverified coupon order never becomes a selection.
        high_with_coupon, high_reader = coupon_screen(balance=900, purchase='dim')
        action = shop.plan_shop_action(
            high_reader.rows, bought=0, g=high_with_coupon[:, :, 0])
        self.assertEqual(action.kind, 'wait')


if __name__ == '__main__':
    unittest.main()
