"""The two supply shops have an animated detail pane. Protect prices and charge."""
from dataclasses import replace
import unittest

import hotel_shop as shop
from tests.test_hotel_transactions79 import shelf


class AnimatedRecheck(unittest.TestCase):
    def setUp(self):
        self.old, self.reader = shelf()
        self.fresh = self.old.copy()
        self.fresh[110:125, 1161:1180] = 205
        self.fresh[652:656, 980:991] = 132
        self.fresh[27, 1220] = 50
        self.offer = shop.ShopAction('confirm', (1109, 659), '购买', '午后秘话', 120, 240)

    def proof(self, action=None, current=None, reader=None):
        return shop.same_shop_offer(self.old, self.fresh if current is None else current,
                                    reader or self.reader, action or self.offer)

    def test_only_known_shop_actions_can_renew(self):
        self.assertFalse(shop.same_offer_frame(self.old, self.fresh))
        self.assertTrue(self.proof())
        for kind in ('notice', 'bonus', 'recast', 'recast_notice', 'enter', 'refresh', 'wait'):
            self.assertFalse(self.proof(replace(self.offer, kind=kind)))
        self.assertTrue(self.proof(replace(self.offer, kind='buy', point=(81, 415))))
        self.assertTrue(self.proof(replace(self.offer, kind='exit', point=None)))

    def test_fresh_wallet_shelf_price_modal_or_description_changes_block(self):
        for x, y in ((1128, 40), (80, 414), (65, 441), (1100, 606), (542, 240), (986, 260),
                     (1010, 40), (29, 385), (915, 650), (601, 375)):
            with self.subTest(x=x, y=y):
                frame = self.fresh.copy()
                frame[y, x, 0] ^= 1
                self.assertFalse(self.proof(current=frame))
        self.assertFalse(self.proof(current=self.fresh[1:]))
        self.assertFalse(self.proof(current=self.fresh.astype('float32')))

    def test_fresh_charge_must_reprove_values_and_title(self):
        for value in (dict(balance=220), dict(detail=100), dict(name='促销优惠券')):
            with self.subTest(value=value):
                self.assertFalse(self.proof(reader=shelf(**value)[1]))
        for change in (dict(point=(661, 415)), dict(balance=None), dict(price=-1), dict(item_key='')):
            self.assertFalse(self.proof(replace(self.offer, **change)))
        for x, y, r, b in ((1064, 24, 1094, 58), (965, 638, 1253, 681)):
            frame = self.fresh.copy()
            frame[y:b, x:r] = 0
            self.assertFalse(self.proof(current=frame))


class HarpTooltip(unittest.TestCase):
    # Room 4, 455 coins left after two confirmed 120-coin purchases.
    lines = [('谐振暴击高于100%时，超出的部分将以', 1061, 255),
             ('100%比例转化为谐振暴击倍率。同时拥有纪', 1075, 277),
             ('念品[双币灼烧]时，谐振暴击倍率再提升', 1063, 297),
             ('100%', 962, 318)]
    offer = shop.ShopAction('buy', (81, 415), '购买', '弹奏竖琴', 360, 455)

    def plan(self, extra=(), *, lines=None, confirmed=False, balance=None, **kw):
        frame, reader = shelf(name='弹奏竖琴', price=360, detail=360, sold=confirmed,
                              balance=(95 if confirmed else 455) if balance is None else balance, **kw)
        rows = [('弹奏竖琴' if t == '午后秘话' else t, x, y) for t, x, y in reader.rows]
        rows.extend(self.lines if lines is None else lines)
        rows.extend(extra)
        return shop.plan_shop_action(rows, pending=self.offer, confirmed=confirmed,
                                     bought=2, g=frame[:, :, 0]).kind

    def test_description_in_stat_pane_only(self):
        self.assertEqual(self.plan(), 'confirm')
        self.assertEqual(self.plan(confirmed=True), 'receipt')
        self.assertEqual(self.plan(confirmed=True, balance=96), 'wait')
        self.assertEqual(self.plan(balance=454), 'wait')
        self.assertEqual(self.plan(selected=False), 'wait')
        for extra in [('使用钻石', 710, 305), ('双币灼烧', 950, 327),
                      ('购买', 1070, 356), ('体力', 185, 122), ('优惠券', 374, 613),
                      ('双币灼烧', 600, 230), ('弹奏竖琴', 1122, 128)]:
            with self.subTest(extra=extra):
                self.assertEqual(self.plan([extra]), 'wait')
                self.assertEqual(self.plan([extra], confirmed=True), 'wait')

    def test_incomplete_modified_or_moved_paragraph_is_not_exempt(self):
        for lines in (self.lines[1:], self.lines[:-1], self.lines * 2,
                      [(t, x - 300, y) for t, x, y in self.lines],
                      [(t.replace('灼烧', '支付'), x, y) for t, x, y in self.lines]):
            self.assertEqual(self.plan(lines=lines), 'wait')

    def test_item_notice_can_only_dismiss_matching_card(self):
        from tests.test_hotel_transactions79 import notice
        img, reader = notice('弹奏竖琴')
        reader.rows.extend((t, 640, 310 + n * 20) for n, (t, _, _) in enumerate(self.lines))
        result = shop.shop_notice(reader, img, self.offer)
        self.assertEqual(result.kind, 'notice')
        self.assertIsNone(shop.shop_notice(reader, img, replace(self.offer, item_key='午后秘话')))
        reader.rows.append(('消耗旅馆券', 231, 578))
        self.assertIsNone(shop.shop_notice(reader, img, self.offer))
