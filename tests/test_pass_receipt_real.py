"""Offline regressions for the real 1280x720 侦探行令 free receipt and capped 行录.

No game window, input, payment or network access is used.
"""
from unittest import TestCase
from unittest.mock import ANY, Mock, call

import daily_roam as roam
import daily_vision as dv
from daily import Ledger, Route
from daily_vision import Plan


HEADER=[('获得道具',641,156)]
BODY=[('25000',640,357),('6',736,358),
      ('解锁「真相的通途」可额外获取',638,398),
      ('680',363,510),('5',746,509),('6',843,509),('6',939,510),
      ('解锁「真理的信标」',523,650),('确认',754,651)]
BUTTONS=[('解锁「真理的信标」',523,650),('确认',753,650)]
NUMBERS=(('25000',640,357),('6',736,358),('680',363,510),
         ('5',746,509),('6',843,509),('6',939,510))


def read(header=None,body=None,buttons=None):
    reader=Mock()
    rows=[list(HEADER if header is None else header),
          list(BODY if body is None else body),
          list(BUTTONS if buttons is None else buttons)]
    reader.words.side_effect=rows
    return dv.pass_reward_dialog(None,reader)


def without(rows,*removed):
    return [r for r in rows if r not in removed]


class RealFreeReceipt(TestCase):
    def test_exact_real_layout_returns_the_right_confirm_point(self):
        self.assertEqual(read(),(753,650))

    def test_reward_counts_vary_but_prices_must_not_be_confused_with_counts(self):
        self.assertEqual(read(body=[('128' if r in NUMBERS else r[0],*r[1:]) for r in BODY]),(753,650))
        for bad in ('-10','0','18元','￥30','6.00','消耗30','解锁','?',''):
            self.assertEqual(read(body=[(bad,*r[1:]) if r==NUMBERS[0] else r for r in BODY]),())

    def test_extra_item_cells_visible_at_other_scales_still_require_exact_layout(self):
        extra=[('2',544,357),('3',460,509),('2',555,508),('1',651,510)]
        for mask in range(16):
            rows=[r for i,r in enumerate(extra) if mask & (1<<i)]
            with self.subTest(mask=mask):
                self.assertEqual(read(body=BODY+rows),(753,650))
        for bad in [('3',460,509),('15元',460,509),('3',460,540),('20',460,650)]:
            self.assertEqual(read(body=BODY+extra+[bad]),())
        self.assertEqual(read(body=without(BODY,NUMBERS[0])+extra),())
        self.assertEqual(read(body=BODY+[('￥30',460,509)]),())

    def test_missing_or_misplaced_title_and_note_are_rejected(self):
        self.assertFalse(read(header=[('获得道具',641,176)]))
        bad=without(BODY,('解锁「真相的通途」可额外获取',638,398))
        self.assertEqual(read(body=bad),())
        moved=[r if r[0]!='解锁「真相的通途」可额外获取' else (r[0],638,430)
               for r in BODY]
        self.assertEqual(read(body=moved),())
        shifted=[r if r[0]!='解锁「真相的通途」可额外获取' else (r[0],700,398)
                 for r in BODY]
        self.assertEqual(read(body=shifted),())
        changed=[r if r[0]!='解锁「真相的通途」可额外获取'
                 else ('解锁「真理的通途」可额外获取',638,398) for r in BODY]
        self.assertEqual(read(body=changed),())
        duplicate=BODY+[('解锁「真相的通途」可额外获取',638,398)]
        self.assertEqual(read(body=duplicate),())

    def test_missing_misplaced_or_extra_numbers_are_rejected(self):
        for row in NUMBERS:
            with self.subTest(missing=row):
                self.assertEqual(read(body=without(BODY,row)),())
            for moved in ((row[0],row[1]+30,row[2]),(row[0],row[1],row[2]+20)):
                with self.subTest(moved=moved):
                    body=[moved if r==row else r for r in BODY]
                    self.assertEqual(read(body=body),())
        for row in NUMBERS:
            with self.subTest(duplicate=row):
                self.assertEqual(read(body=BODY+[row]),())
        self.assertEqual(read(body=BODY+[('9',600,400)]),())

    def test_dual_buttons_and_two_ocr_reads_must_agree(self):
        no_banner=without(BODY,('解锁「真理的信标」',523,650))
        self.assertEqual(read(body=no_banner),())
        no_button_banner=without(BUTTONS,('解锁「真理的信标」',523,650))
        self.assertEqual(read(buttons=no_button_banner),())
        moved_banners=[r if r[0]!='解锁「真理的信标」' else (r[0],470,650)
                       for r in BODY]
        self.assertEqual(read(body=moved_banners),())
        moved_buttons=[r if r[0]!='解锁「真理的信标」' else (r[0],470,650)
                       for r in BUTTONS]
        self.assertEqual(read(buttons=moved_buttons),())
        no_body_confirm=without(BODY,('确认',754,651))
        self.assertEqual(read(body=no_body_confirm),())
        no_button_confirm=without(BUTTONS,('确认',753,650))
        self.assertEqual(read(buttons=no_button_confirm),())
        far=[r if r[0]!='确认' else ('确认',753,600) for r in BUTTONS]
        self.assertEqual(read(buttons=far),())
        mismatch=[r if r[0]!='确认' else ('确认',720,651) for r in BODY]
        self.assertEqual(read(body=mismatch),())
        left=BODY[:7]+[('确认',480,650)]
        left_buttons=[('解锁「真理的信标」',523,650),('确认',490,650)]
        self.assertEqual(read(body=left,buttons=left_buttons),())
        extra_buttons=BUTTONS+[('取消',800,650)]
        self.assertEqual(read(buttons=extra_buttons),())
        self.assertEqual(read(body=BODY+[('领取',600,450)]),())

    def test_generic_unlock_and_price_rules_are_not_relaxed(self):
        for extra in (('购买',620,460),('解锁「其他奖励」',600,460),
                      ('支付30',600,460),('消耗50',600,460)):
            with self.subTest(extra=extra):
                self.assertEqual(read(body=BODY+[extra]),())
        # Exact note without the rest of the verified layout is still unsafe.
        partial=[('解锁「真相的通途」可额外获取',638,398),
                 ('解锁「真理的信标」',523,650),('确认',754,651)]
        self.assertEqual(read(body=partial),())
        changed_note=[r if r[0]!='解锁「真相的通途」可额外获取'
                      else ('解锁「真理的通途」可额外获取',638,398) for r in BODY]
        self.assertEqual(read(body=changed_note),())
        # A normal free receipt with the unlock banner but no bonus note still works.
        normal_body=[('体力 ×30',620,395),
                     ('解锁「真理的信标」',524,650),('确认',751,651)]
        normal_buttons=[('解锁「真理的信标」',524,650),('确认',751,651)]
        self.assertEqual(read(body=normal_body,buttons=normal_buttons),(751,651))


class CappedPassTrack(TestCase):
    def route(self):
        r=Route.__new__(Route)
        r.plan=Plan()
        r.book=Ledger(r.plan)
        r.free=0
        r.h=1
        r.identity='window-owner'
        r.run_identity=None
        r.stop=Mock(is_set=lambda:False)
        r.reader=Mock()
        r.shape=(1280,720)
        r.epoch=0
        for name in ('note','menu','page','home','click','wait','frame',
                     'attack','cam','pass_page','pass_finish'):
            setattr(r,name,Mock())
        r.stable=Mock()
        return r

    def test_cap_skips_tasks_claim_checks_track_and_exits_without_loop(self):
        r=self.route()
        r.pass_page.side_effect=[dv.PASS_CAPPED,()]
        r.battle_pass()
        self.assertEqual(r.pass_page.call_args_list,[call('pass_tasks'),call('pass_track')])
        r.click.assert_not_called()
        r.pass_finish.assert_not_called()
        r.home.assert_called_once()
        self.assertTrue(r.book.pass_capped)
        self.assertEqual(r.free,0)
        r.menu.reset_mock()
        r.pass_page.reset_mock()
        r.home.reset_mock()
        r.battle_pass()
        r.menu.assert_not_called()
        r.pass_page.assert_not_called()
        r.home.assert_not_called()

    def test_cap_still_claims_an_unlocked_track_red_dot_once(self):
        r=self.route()
        r.pass_page.side_effect=[dv.PASS_CAPPED,(936,659)]
        r.battle_pass()
        self.assertEqual(r.pass_page.call_args_list,[call('pass_tasks'),call('pass_track')])
        self.assertEqual(r.click.call_args_list,[call(936,659,page_check=ANY)])
        r.pass_finish.assert_called_once_with('pass_track')
        r.home.assert_called_once()
        self.assertTrue(r.book.pass_capped)

    def test_cap_after_claim_result_still_checks_track_once(self):
        r=self.route()
        r.pass_page.side_effect=[(936,659),(950,659)]
        r.pass_finish.side_effect=[dv.PASS_CAPPED,None]
        r.battle_pass()
        self.assertEqual(r.click.call_args_list,[call(936,659,page_check=ANY),call(950,659,page_check=ANY)])
        self.assertEqual(r.pass_finish.call_args_list,[call('pass_tasks'),call('pass_track')])
        r.home.assert_called_once()
        self.assertTrue(r.book.pass_capped)

    def test_track_without_red_dot_or_unverified_state_never_clicks(self):
        r=self.route()
        r.pass_page.side_effect=[dv.PASS_CAPPED,()]
        r.battle_pass()
        r.click.assert_not_called()
        r.pass_page.reset_mock()
        r.home.reset_mock()
        r.book=Ledger(r.plan)
        r.pass_page.side_effect=[dv.PASS_CAPPED,None]
        with self.assertRaises(roam.ReviewRequired) as caught:
            r.battle_pass()
        self.assertTrue(caught.exception.final)
        r.click.assert_not_called()
        r.home.assert_not_called()

    def test_takeover_cap_checks_track_without_reopening_tasks_or_menu(self):
        r=self.route()
        r.plan=Plan(rewards=True)
        r.book=Ledger(r.plan)
        r.stable.return_value=True
        r.pass_page.side_effect=[(936,659)]
        r.takeover('pass_tasks')
        self.assertEqual(r.pass_page.call_args_list,[call('pass_track')])
        self.assertEqual(r.click.call_args_list,[call(936,659,page_check=ANY)])
        r.menu.assert_not_called()
        r.home.assert_called_once()
        self.assertTrue(r.book.pass_capped)
