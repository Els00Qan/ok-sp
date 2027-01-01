"""A slow same-session OCR pass loses evidence, never a pending debit guard."""
import unittest

from tests import test_hotel_transactions79 as fixtures


class ReceiptGap(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HotelTransactions()
        self.f.setUp()
        self.f.deliver(fixtures.shelf(), 'buy')

    def test_gap_before_payment_preserves_no_debit_permission(self):
        self.f.h.interrupt(slow_frame=True)
        self.assertEqual(self.f.h.shop_deadline, 0)
        self.assertFalse(self.f.sample(fixtures.shelf()).action)
        self.assertTrue(self.f.h.checkout.halted)

    def test_slow_receipt_needs_two_fresh_frames_before_original_expiry(self):
        f = self.f
        f.deliver(fixtures.shelf(), 'confirm')
        end = f.h.shop_deadline
        page = fixtures.shelf(balance=120, sold=True)
        self.assertFalse(f.sample(page).action)
        f.h.interrupt(slow_frame=True)
        self.assertEqual(f.h.shop_deadline, end)
        self.assertFalse(f.sample(page).action)
        self.assertEqual(f.h.shop_buys, 0)
        self.assertFalse(f.sample(page).action)
        self.assertEqual(f.h.shop_buys, 1)

    def test_real_interruption_cannot_resume_or_debit_again(self):
        f = self.f
        f.deliver(fixtures.shelf(), 'confirm')
        f.h.interrupt()
        self.assertFalse(f.sample(fixtures.shelf()).action)
        self.assertTrue(f.h.checkout.halted)
        self.assertEqual(f.h.shop_buys, 0)

    def proposal(self):
        f = self.f
        self.assertFalse(f.sample(fixtures.shelf()).action)
        seen = f.sample(fixtures.shelf())
        self.assertEqual(f.h.shop_ready[0].kind, 'confirm')
        return seen

    def test_refused_press_requires_two_new_reviews_inside_original_window(self):
        from types import SimpleNamespace
        f = self.f
        seen = self.proposal()
        end = f.h.shop_deadline
        f.now += 1.45
        self.assertTrue(f.h.shop_unsent(seen, SimpleNamespace(pressed=False, switched=False), f.now))
        self.assertEqual(f.h.shop_deadline, end)
        self.assertIsNone(f.h.shop_ready)
        self.assertFalse(f.h.shop_still_valid(*fixtures.shelf(), seen, fixtures.CFG, f.now))
        f.deliver(fixtures.shelf(), 'confirm')
        self.assertTrue(f.h.shop_confirmed)
        self.assertFalse(f.sample(fixtures.shelf()).action)

    def test_no_retry_on_uncertain_charge_focus_change_or_expiry(self):
        from types import SimpleNamespace
        f = self.f
        seen = self.proposal()
        for pressed, switched, now in ((True, False, f.now), (None, False, f.now),
                                       (False, True, f.now), (False, False, f.h.shop_deadline)):
            self.assertFalse(f.h.shop_unsent(seen, SimpleNamespace(pressed=pressed, switched=switched), now))
        f.h.interrupt()
        self.assertFalse(f.h.shop_unsent(seen, SimpleNamespace(pressed=False, switched=False), f.now))
        self.assertFalse(f.sample(fixtures.shelf()).action)

    def test_unsent_never_relaxes_amount_balance_or_expiry(self):
        from types import SimpleNamespace
        f = self.f
        seen = self.proposal()
        end = f.h.shop_deadline
        self.assertTrue(f.h.shop_unsent(seen, SimpleNamespace(pressed=False, switched=False), f.now))
        for change in (dict(balance=400), dict(detail=200), dict(price=119), dict(sold=True)):
            self.assertFalse(f.sample(fixtures.shelf(**change)).action)
        self.assertEqual(f.h.shop_deadline, end)
        f.now = end
        self.assertFalse(f.sample(fixtures.shelf()).action)
        self.assertTrue(f.h.checkout.halted)
