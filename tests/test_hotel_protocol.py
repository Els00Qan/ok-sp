"""Shared hotel label protocol and OCR helpers used by handoff/recovery."""
import unittest
from unittest.mock import Mock

from actions import DEFAULTS, hotel_pause
from hotel_protocol import (BASE_PAUSE_LABELS, CHECKOUT_RESET_LABEL,
                            GLASS_RESET_LABEL, PAUSE_CLOSE_LABEL,
                            PAUSE_LABEL, PAUSE_SPRINT, PREFIX,
                            is_pause_label)
from hotel_resume import pause_page, room_fraction
from vision import Seen


class Protocol(unittest.TestCase):
    def test_all_full_run_pause_labels_share_one_protocol(self):
        self.assertEqual(BASE_PAUSE_LABELS,
                         (PAUSE_LABEL, GLASS_RESET_LABEL, PAUSE_CLOSE_LABEL,
                          CHECKOUT_RESET_LABEL))
        for label in BASE_PAUSE_LABELS:
            self.assertTrue(label.startswith(PREFIX))
            self.assertTrue(is_pause_label(label))
        self.assertFalse(is_pause_label(PAUSE_SPRINT))
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        for label in BASE_PAUSE_LABELS:
            self.assertTrue(hotel_pause('menu', Seen(label, 'menu'), cfg))
        self.assertFalse(hotel_pause('menu', Seen(PAUSE_SPRINT, 'menu'), cfg))
        sprint = dict(cfg, hotel_mode='weekly', sprint_verified=True,
                      hotel_claim=False)
        self.assertTrue(hotel_pause('menu', Seen(PAUSE_SPRINT, 'menu'), sprint))
        self.assertFalse(hotel_pause('menu', Seen(PAUSE_LABEL, 'click'), cfg))


class OcrHelpers(unittest.TestCase):
    def test_room_fraction_and_pause_page(self):
        v = Mock()
        v.words.side_effect = lambda img, x, *a: (
            [('4/12', 55, 111)] if x == 19 else
            [('暂停中', 117, 63), ('进度', 55, 125)] if x == 18 else [])
        img = object()
        self.assertEqual(room_fraction(v, img), '4/12')
        self.assertTrue(pause_page(v, img))
        self.assertEqual(room_fraction(None, img), '')
        self.assertFalse(pause_page(None, img))

    def test_pause_page_rejects_missing_heading_and_bad_ocr(self):
        v = Mock()
        v.words.side_effect = lambda img, x, *a: [('暂停中', 117, 63)]
        self.assertFalse(pause_page(v, object()))
        v.words.side_effect = TypeError('ocr failed')
        self.assertFalse(pause_page(v, object()))
