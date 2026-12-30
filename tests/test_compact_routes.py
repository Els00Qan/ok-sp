"""The compact English cue is shared. Each caller still checks its own page."""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

import affairs
import daily_vision as dv
import entry
import vine_entry
from viewport import task_frame


def folded(*keys):
    img = np.full((720, 1280, 3), 60, np.uint8)
    for key in keys or ('mini_alt', 'mini_h', 'en_wheel_key', 'en_jump_key'):
        x, y = dv.T['xy_' + key]
        h, w = dv.T[key].shape
        img[y:y+h, x:x+w] = dv.T[key][..., None]
    return img


class CompactRoutes(unittest.TestCase):
    def setUp(self):
        self.frame = task_frame(cv2.resize(folded(), (1920, 1080)))
        self.g = dv.gray(self.frame)
        self.assertFalse(dv.world_key(self.g, 'mini_tab'))
        self.assertTrue(dv.compact_hud(self.g))
        self.reader = Mock()
        self.reader.words.return_value = []

    def test_entry_requires_a_clear_page_without_reward(self):
        self.assertEqual(entry.recognize(self.frame, False, self.reader).kind, 'world')
        self.reader.words.assert_not_called()
        with patch.object(entry, 'page', return_value='menu'):
            self.assertNotEqual(entry.recognize(self.frame, False, self.reader).kind, 'world')
        with patch.object(entry, 'reward_label', return_value=((633, 504), .90)):
            self.assertNotEqual(entry.recognize(self.frame, False, self.reader).kind, 'world')

    def test_original_alt_ocr_still_requires_h_and_tab(self):
        self.reader.words.return_value = [('Alt', 1225, 69)]
        for keys in (('mini_h',), ('mini_tab',), ('mini_h', 'mini_tab')):
            with self.subTest(keys=keys):
                cue = entry.recognize(folded(*keys), False, self.reader)
                self.assertEqual(cue.kind == 'world', len(keys) == 2)

    def test_vine_blocks_active_combat_and_other_pages(self):
        self.assertTrue(vine_entry.world(self.g))
        with patch.object(vine_entry, 'active', return_value=True):
            self.assertFalse(vine_entry.world(self.g))
        for page in ('combat', 'menu', 'settings'):
            with self.subTest(page=page), patch.object(vine_entry, 'page', return_value=page):
                self.assertFalse(vine_entry.world(self.g))

    def coffee(self, *frames):
        bridge = Mock()
        bridge.stop.wait.return_value = False
        bridge.grab.side_effect = frames
        task = affairs.Affairs(bridge, None, None, None, None)
        try:
            return task.wait({'world'}, 3, 'offline')[0]
        except StopIteration:
            return None
        finally:
            bridge.interact.assert_not_called()
            bridge.click.assert_not_called()

    def test_coffee_needs_two_clear_frames_and_no_counter(self):
        self.assertIsNone(self.coffee(self.frame))
        self.assertEqual(self.coffee(self.frame, self.frame), 'world')
        counter = self.frame.copy()
        x, y = affairs.T['xy_counter']
        t = affairs.T['counter']
        counter[y:y+t.shape[0], x:x+t.shape[1]] = t[..., None]
        self.assertIsNone(self.coffee(counter, counter))
        with patch.object(vine_entry, 'world', return_value=False):
            with patch.object(affairs, 'active', return_value=True):
                self.assertIsNone(self.coffee(self.frame, self.frame))
            with patch('simple_combat.page', return_value='menu'):
                self.assertIsNone(self.coffee(self.frame, self.frame))
