"""Post-debit shortfall in the right detail pane. No game or network."""
import unittest
from dataclasses import replace

from tests.test_hotel_dim_receipt85 import coupon_screen, paste
import hotel_shop as shop


class Shortfall(unittest.TestCase):
    order=shop.ShopAction('buy',(81,415),'补给商店 · 购买 炼金药·攻击','炼金药·攻击',360,515)
    footer=('180入住招待券不足',1091,607)

    def check(self,*,title='炼金药·攻击',rows=None,coin=True,balance=155,sold=True,after=False,
              bright=False,expected_order=None,cheaper=False):
        img,reader=coupon_screen(balance=balance,coupon=False,purchase='none',
            shelves=(dict(name=title,row=415,price=360,sold=sold),
                     dict(name='处刑之王',column=197,row=415,price=120 if cheaper else 720)))
        if coin:paste(img,'price',(1016,601))
        if bright:paste(img,'purchase',(1090,647))
        data=[r for r in reader.rows if not (r[1]==1092 and r[2]==608)]
        data.extend([self.footer] if rows is None else rows)
        kwargs=(dict(bought=2,bought_keys=('奖励小圆饼',self.order.item_key)) if after else
                dict(bought=1,bought_keys=('奖励小圆饼',),pending=expected_order or self.order,confirmed=True))
        return shop.plan_shop_action(data,g=img[:,:,0],**kwargs).kind

    def test_merged_and_split_footer_can_only_receipt_and_exit(self):
        for rows in ([self.footer],[('180',1047,608),('入住招待券不足',1111,608)]):
            self.assertEqual(self.check(rows=rows),'receipt')
            self.assertEqual(self.check(rows=rows,title='炼金药攻击'),'receipt')
            self.assertEqual(self.check(rows=rows,after=True),'exit')
            self.assertEqual(self.check(rows=rows,after=True,cheaper=True),'wait')

    def test_requires_sold_balance_and_unique_item(self):
        for kwargs in (dict(coin=False),dict(sold=False),dict(bright=True),dict(balance=156),
                       dict(title='炼金药防御'),dict(title='炼金药+攻击'),
                       dict(expected_order=replace(self.order,point=(197,415)))):
            with self.subTest(**kwargs):
                self.assertEqual(self.check(**kwargs),'wait')

    def test_other_costs_or_conflicting_shortfall_are_still_rejected(self):
        for extra in ([self.footer,self.footer], [('155入住招待券不足',1091,607)],
                      [('180入住招待券不足',811,607)], [('180入住招待券不足',1091,507)],
                      [('180入住招待券不足，请充值',1091,607)], [self.footer,('10',1089,610)],
                      [self.footer,('支付3元',451,428)], [self.footer,('兑换',762,522)]):
            for after in (False,True):
                with self.subTest(rows=extra,after=after):
                    self.assertEqual(self.check(rows=extra,after=after),'wait')
