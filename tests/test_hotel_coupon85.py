"""QA85 narrow souvenir-coupon shelf whitelist tests (offline, no dispatch)."""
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


def paste(img, key, xy):
    x, y = xy
    tile = shop.T[key]
    h, w = tile.shape
    img[y:y+h, x:x+w] = tile[:, :, None]


def screen(*, title='促销优惠券', pos=(80, 599), price='180', price_pos=(90, 631),
           coin=True, coin_xy=(61, 620), wallet=True, layout=True, purchase=True, section=True,
           extra=(), gift=False):
    img = np.zeros((720, 1280, 3), np.uint8)
    if wallet:
        paste(img, 'wallet', (1066, 28))
    if purchase:
        paste(img, 'purchase', (1090, 647))
    if coin:
        paste(img, 'coin', coin_xy)
    rows = []
    if layout:
        rows += [('商店', 87, 43), ('查看礼宾卡', 1010, 41), ('购买', 1109, 659)]
    if wallet:
        rows.append(('695', 1122, 40))
    if section:
        rows.append(('纪念品', 54, 464))
    if title is not None:
        rows.append((title, *pos))
    if price is not None:
        rows.append((str(price), *price_pos))
    if gift:
        paste(img, 'coin', (61, 436))
        rows += [('午后秘话', 81, 415), ('120', 81, 441)]
    rows.extend(extra)
    return img, Reader(rows)


class HotelCoupon85(unittest.TestCase):
    def test_verified_coupon_shelf_never_allows_coupon_or_side_flows(self):
        img, reader = screen()
        self.assertFalse(shop._has_shop_redline(reader.rows, img[:, :, 0]))
        action = shop.plan_shop_action(reader.rows, g=img[:, :, 0])
        self.assertNotIn(action.kind, ('buy', 'confirm', 'receipt', 'notice'))
        self.assertEqual(action.item_key, '')
        # A normal gift purchase still works while the coupon shelf is visible,
        # but the coupon title itself is never a candidate.
        gift_img, gift_reader = screen(gift=True)
        buy = shop.plan_shop_action(gift_reader.rows, g=gift_img[:, :, 0])
        self.assertEqual((buy.kind, buy.item_key), ('buy', '午后秘话'))
        # Forged coupon orders cannot reach confirm or receipt.
        pending = shop.ShopAction('buy', (81, 599), '补给商店 · 购买 促销优惠券',
                                  '促销优惠券', 180, 695)
        for confirmed in (False, True):
            blocked = shop.plan_shop_action(reader.rows, pending=pending,
                                            confirmed=confirmed, g=img[:, :, 0])
            self.assertEqual(blocked.kind, 'wait')
        self.assertIsNone(shop._purchase(reader.rows, img[:, :, 0], pending))
        # Receipt/notice with coupon text is still rejected.
        order = shop.ShopAction('confirm', (81, 415), 'x', '午后秘话', 120, 240)
        notice_rows = [('获得礼宾卡', 641, 39), ('促销优惠券', 640, 270),
                       ('点击空白处关闭', 640, 592)]
        self.assertIsNone(shop.shop_notice(Reader(notice_rows), img, order))
        # Free refresh cannot pass while coupon text is in its scan area.
        self.assertIsNone(shop.find_free_refresh(
            Reader([('免费刷新', 260, 650), ('促销优惠券', 600, 650)]), img))

    def test_whitelist_requires_position_section_coin_layout_and_price(self):
        cases = (
            ('wrong-position', screen(pos=(300, 300))),
            ('detail-pane', screen(pos=(987, 113))),
            ('wrong-section', screen(pos=(80, 415), price_pos=(90, 447),
                                     coin_xy=(61, 436))),
            ('missing-section', screen(section=False)),
            ('missing-coin', screen(coin=False)),
            ('missing-price', screen(price=None)),
            ('neighbor-price', screen(price_pos=(197, 631))),
            ('missing-wallet', screen(wallet=False)),
            ('missing-layout', screen(layout=False, purchase=False)),
            ('unknown-coupon-title', screen(title='优惠券')),
        )
        for name, (img, reader) in cases:
            with self.subTest(name=name):
                self.assertTrue(shop._has_shop_redline(reader.rows, img[:, :, 0]))
        img, reader = screen()
        self.assertTrue(shop._has_shop_redline(reader.rows, None))
        for row in (('使用优惠券', 760, 480), ('点券', 300, 300),
                    ('促销优惠券', 300, 300)):
            with self.subTest(row=row):
                self.assertTrue(shop._has_shop_redline(
                    reader.rows + [row], img[:, :, 0]))


if __name__ == '__main__':
    unittest.main()
