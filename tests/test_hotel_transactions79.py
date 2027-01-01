"""Offline transaction tests. Only tiny UI anchors, no game windows or dispatch."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from actions import DEFAULTS
import hotel
import hotel_route as route
import hotel_shop as shop
from silver_match import DATA, Offer


CFG = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True, hotel_auto_shop=True)


class Reader:
    def __init__(self, rows):
        self.rows = rows

    def words(self, img, x, y, r, b, *args):
        return [(t,u,v) for t,u,v in self.rows if x <= u < r and y <= v < b]


def paste(img, source, key, xy=None):
    x, y = xy if xy is not None else source['xy_'+key]
    tile = source[key]
    h, w = tile.shape
    img[y:y+h, x:x+w] = tile[:, :, None]


def shelf(*, balance=240, price=120, detail=120, name='午后秘话', sold=False, selected=True):
    img = np.zeros((720, 1280, 3), np.uint8)
    paste(img, hotel.T, 'shop')
    paste(img, shop.T, 'wallet', (1066,28))
    paste(img, shop.T, 'coin', (61,436))
    rows = [('商店',87,43), ('查看礼宾卡',1010,41), (str(balance),1122,40), ('+',1158,41),
            ('午后秘话',81,414), (str(price),83,441), (name,987,113), ('购买',1109,659)]
    if selected:
        img[311:441,28:30] = img[450:452,36:126] = 221
    if sold:
        paste(img, shop.T, 'sold', (54,366))
        img[436:450,61:74] //= 2
        rows.extend([('已售馨',81,374), ('已售馨',1092,608)])
    else:
        paste(img, shop.T, 'price', (1070,601))
        paste(img, shop.T, 'purchase', (1090,647))
        img[649:668,1036:1074] = 210
        rows.append((str(detail),1093,607))
    return img, Reader(rows)


def notice(name='午后秘话'):
    return np.zeros((720,1280,3),np.uint8), Reader([
        ('获得礼宾卡',641,39), (name,640,270), ('点击空白处关闭',640,592)])


class HotelTransactions(unittest.TestCase):
    def setUp(self):
        self.h = hotel.Hotel()
        self.now = 10.

    def sample(self, screen, cfg=CFG):
        self.now += .95
        return self.h.observe(screen[0], None, screen[1], cfg, self.now)

    def deliver(self, screen, kind):
        self.assertFalse(self.sample(screen).action)
        seen = self.sample(screen)
        self.assertTrue(seen.action, seen.label)
        self.assertEqual(self.h.shop_ready[0].kind, kind)
        self.assertTrue(self.h.shop_still_valid(*screen, seen, CFG, self.now))
        self.h.record(seen, self.now)
        return seen

    def test_default_off_and_no_unowned_confirmation(self):
        self.assertIs(DEFAULTS['hotel_auto_shop'], False)
        self.assertIs(DEFAULTS['hotel_free_refresh'], False)
        for switch in (False, 'false', 1, None):
            for _ in range(3):
                self.assertFalse(self.sample(shelf(), dict(CFG,hotel_auto_shop=switch)).action)
        for bought, control in ((0,'确定'), (0,'确认购买'), (6,'确认购买'), (0,'兑换')):
            self.h = hotel.Hotel()
            self.h.shop_buys = bought
            page = shelf()
            page[1].rows.append((control,760,480))
            for _ in range(3):
                self.assertFalse(self.sample(page).action)
            self.assertFalse(self.h.shop_pending_key)
            self.assertEqual(self.h.shop_buys, bought)

    def test_vendor_has_own_hud_crest_and_key_and_only_opens_once(self):
        img = np.zeros((720,1280,3),np.uint8)
        for key in ('key','buy','progress','level','exit','doors'):
            paste(img, hotel.T, key)
        merchant = img, Reader([('购买',720,375)])
        for _ in range(2):
            self.assertFalse(self.sample(merchant).action)
        paste(img, shop.T, 'vendor', (675,366))
        self.assertEqual(self.deliver(merchant,'enter').action, 'F')
        self.assertEqual(self.deliver(shelf(balance=10),'exit').action, 'menu')
        for _ in range(3):
            self.assertNotEqual(self.sample(merchant).action, 'F')

    def test_authorized_path_requires_exact_debit_and_same_sold_slot_twice(self):
        self.assertEqual(self.deliver(shelf(),'buy').point, (162,830))
        self.assertEqual(self.h.shop_pending_key, '午后秘话')
        self.assertEqual(self.deliver(shelf(),'confirm').point, (2218,1318))
        self.assertFalse(self.sample(notice('奇袭的回声')).action)
        self.assertEqual(self.deliver(notice(),'notice').point, (1280,1186))
        self.assertFalse(self.sample(notice()).action)
        self.assertFalse(self.sample(notice()).action)
        receipt = shelf(balance=120,sold=True)
        self.assertFalse(self.sample(receipt).action)
        self.assertEqual(self.h.shop_buys, 0)
        self.assertFalse(self.sample(receipt).action)
        self.assertEqual(self.h.shop_buys, 1)
        self.assertEqual(self.h.shop_bought_keys, ('午后秘话',))
        self.assertFalse(self.h.shop_pending_key)
        self.assertEqual(self.deliver(receipt,'exit').action, 'menu')
        self.assertFalse(self.sample(receipt).action)

    def test_delivery_without_receipt_never_repeats_or_claims_success(self):
        self.deliver(shelf(),'buy')
        self.deliver(shelf(),'confirm')
        wrong_slot = shelf(balance=120,sold=True)
        wrong_slot[0][366:385,54:108] = 0
        paste(wrong_slot[0],shop.T,'sold',(170,366))
        for page in (shelf(), shelf(balance=120), shelf(balance=240,sold=True),
                     shelf(balance=110,sold=True), wrong_slot):
            self.assertFalse(self.sample(page).action)
        for _ in range(5):
            self.assertFalse(self.sample(shelf()).action)
        self.assertTrue(self.h.checkout.halted)
        self.assertEqual(self.h.shop_buys, 0)
        self.assertTrue(self.h.shop_pending_key)

    def test_recheck_binds_order_slot_balance_detail_button_and_authorization(self):
        self.deliver(shelf(),'buy')
        self.assertFalse(self.sample(shelf()).action)
        seen = self.sample(shelf())
        self.assertEqual(seen.point,(2218,1318))
        def valid(page, cfg=CFG):
            return self.h.shop_still_valid(*page,seen,cfg,self.now)
        for page in (shelf(balance=180), shelf(price=121), shelf(detail=121), shelf(selected=False),
                     shelf(name='奇袭的回声'), shelf(sold=True), notice()):
            self.assertFalse(valid(page))
        for x,y,key in ((1066,28,'wallet'), (61,436,'coin'), (1070,601,'price'), (1090,647,'purchase')):
            page = shelf()
            h,w = shop.T[key].shape
            page[0][y:y+h,x:x+w] = 0
            self.assertFalse(valid(page),key)
        for row in (('999',98,441), ('+',1107,607), ('钻石',300,300), ('充值',760,400),
                    ('确定',760,480), ('取消',430,480), ('午后秘话',197,415)):
            page = shelf()
            page[1].rows.append(row)
            self.assertFalse(valid(page),row)
        self.assertFalse(valid(shelf(),dict(CFG,hotel_auto_shop=False)))
        self.assertTrue(valid(shelf()))
        self.h.shop_buys = 6
        self.assertFalse(valid(shelf()))
        self.h.shop_buys = 0
        self.h.interrupt()
        self.assertFalse(valid(shelf()))
        self.assertFalse(self.sample(shelf()).action)
        self.assertTrue(self.h.checkout.halted)

    def test_independent_reread_and_expired_order_block_debit(self):
        self.deliver(shelf(),'buy')
        self.assertFalse(self.sample(shelf()).action)
        seen = self.sample(shelf())
        image, reader = shelf()
        words = reader.words
        def reread(img, *args):
            if args[-1] == 2.5:
                return [('999',1120,40)]
            return words(img,*args)
        self.assertTrue(self.h.shop_still_valid(image,reader,seen,CFG,self.now))
        reader.words = reread
        self.assertFalse(self.h.shop_still_valid(image,reader,seen,CFG,self.now))
        self.assertFalse(self.h.shop_still_valid(*shelf(),seen,CFG,self.h.shop_deadline))

    def test_real_shelf_geometry_prefers_gift_then_charges_only_selected_catalyst(self):
        img, reader = shelf(balance=300)
        paste(img,shop.T,'coin',(61,250))
        reader.rows.extend([('生水银',80,229),('180',81,255)])
        self.assertEqual(self.h.shop_plan(img,img[:,:,0],reader,CFG).item_key,'午后秘话')
        self.h.shop_bought_keys = ('午后秘话',)
        self.assertEqual(self.deliver((img,reader),'buy').point,(162,458))
        for _ in range(2):
            self.assertFalse(self.sample((img,reader)).action)
        img[125:255,28:30] = img[264:266,36:126] = 220
        reader.rows = [({'查看礼宾卡':'查看催化剂','午后秘话':'生水银','120':'180'}.get(t,t)
                        if x>930 else t,x,y) for t,x,y in reader.rows]
        self.assertEqual(self.deliver((img,reader),'confirm').point,(2218,1318))

    def test_cap_and_insufficient_balance_do_not_purchase(self):
        for bought,balance in ((6,240),(0,10)):
            self.h = hotel.Hotel()
            self.h.shop_buys = bought
            self.assertEqual(self.deliver(shelf(balance=balance),'exit').action,'menu')
            self.assertEqual(self.h.shop_buys,bought)
            self.assertFalse(self.h.shop_pending_key)

    def test_slow_check_cannot_renew_changed_pixels(self):
        img = shelf()[0]
        self.assertTrue(shop.same_offer_frame(img,img.copy()))
        changed = img.copy()
        changed[607,1093] = 255
        self.assertFalse(shop.same_offer_frame(img,changed))
        self.assertFalse(shop.same_offer_frame(img,None))


class HotelFreeRefresh(unittest.TestCase):
    def test_explicit_remaining_or_zero_not_exhausted_or_paid(self):
        img = np.zeros((720,1280,3),np.uint8)
        def check(*words):
            return shop.find_free_refresh(Reader([(t,260+40*i,650) for i,t in enumerate(words)]),img)
        for words in (('免费刷新',), ('免费刷新（1/2）',), ('免费刷新','1/1'), ('刷新','0')):
            self.assertEqual(check(*words),(260,650),words)
        for words in (('免费刷新次数已用完',), ('非免费刷新',), ('免费刷新 0/1',),
                      ('免费刷新 0/1','30'), ('免费刷新','0/1'), ('免费刷新','30'),
                      ('免费刷新2/1',), ('免费刷新(1/2',), ('刷新','20'), ('刷新','0','30'),
                      ('免费刷新','充值')):
            self.assertIsNone(check(*words),words)
        for text in ('免费刷新次数已用完','0/1'):
            blocked = Reader([('免费刷新',260,650),(text,465,650)])
            self.assertIsNone(shop.find_free_refresh(blocked,img))

    def test_refresh_rechecks_then_only_picks_from_changed_row(self):
        img = np.zeros((720,1280,3),np.uint8)
        for key in ('one','two','three'):
            paste(img,route.T,key)
        reader = Reader([('免费刷新',260,650)])
        c = route.Route()
        c.free_refresh_enabled = True
        offers = tuple(Offer('cards',cid,DATA['cards'][cid][0],4,level=1)
                       for cid in list(DATA['hotel_effects']['cards'])[:3])
        def choose(*args, **kwargs):
            c.build.offers = offers
            return route.CENTRES['cards'][0],offers[0].title
        def observe(now):
            return c.observe(img,img[:,:,0],'cards',now,reader)
        with patch.object(route,'card_choice',side_effect=choose):
            self.assertFalse(observe(20.).action)
            seen = observe(20.2)
            self.assertEqual(c.pending,'card_refresh')
            self.assertTrue(c.refresh_still_valid(img,img,reader,seen))
            self.assertFalse(c.refresh_still_valid(img,img,Reader([('免费刷新 0/1',260,650)]),seen))
            self.assertFalse(c.refresh_still_valid(img,img,Reader([('刷新',260,650),('30',300,650)]),seen))
            replaced = img.copy()
            replaced[264:325] = 255
            self.assertFalse(c.refresh_still_valid(img,replaced,reader,seen))
            self.assertTrue(c.record(seen.action,20.2))
            offers = offers[::-1]
            self.assertFalse(observe(21.3).action)
            self.assertEqual(observe(21.6).action,'hotel_card')
            self.assertEqual(c.pending,'card_pick')
