"""Offline checks for compact English HUD recovery after resampling."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import daily_vision as dv
from viewport import task_frame


class CompactEnglishWorld(unittest.TestCase):
    KEYS = ('mini_alt', 'mini_h', 'en_wheel_key', 'en_jump_key')

    def folded(self, width=1920, omit=None, keys=None):
        img = np.full((720, 1280, 3), 60, np.uint8)
        for key in keys or self.KEYS:
            if key == omit:
                continue
            x, y = dv.T['xy_' + key]
            h, w = dv.T[key].shape
            img[y:y+h, x:x+w] = dv.T[key][..., None]
        return task_frame(cv2.resize(img, (width, width * 9 // 16)))

    def test_resampled_english_requires_independent_cues(self):
        for width in (1366, 1600, 1920, 2560, 3840):
            with self.subTest(width=width):
                img = self.folded(width)
                self.assertFalse(dv.world_key(dv.gray(img), 'mini_tab'))
                self.assertEqual(dv.navigation(img), 'world')
                for key in self.KEYS:
                    self.assertFalse(dv.compact(self.folded(width, omit=key)), key)

    def test_dimmed_corner_rejected_even_when_shapes_match(self):
        img = self.folded(1600)
        img[550:, 1100:] = (img[550:, 1100:] * .90).astype(np.uint8)
        g = dv.gray(img)
        self.assertTrue(dv.has(g, 'en_wheel_key', .92))
        self.assertTrue(dv.has(g, 'en_jump_key', .92))
        self.assertFalse(dv.compact(img))

    def test_dimmed_screen_and_unrelated_controls_rejected(self):
        img = self.folded()
        self.assertFalse(dv.compact(img // 2))
        for key in ('en_wheel_key', 'en_jump_key'):
            with self.subTest(key=key):
                changed = img.copy()
                x, y = dv.T['xy_' + key]
                h, w = dv.T[key].shape
                changed[y:y+h, x:x+w] = changed[y:y+h, x:x+w][::-1, ::-1].copy()
                self.assertFalse(dv.compact(changed))

    def test_existing_chinese_route_survives_missing_supplement(self):
        en = self.folded()
        cn = self.folded(1280, keys=('mini_alt', 'mini_h', 'mini_tab'))
        with patch.dict(dv.T):
            del dv.T['en_jump_key']
            self.assertFalse(dv.compact(en))
            self.assertTrue(dv.compact(cn))

    def test_scene_priority_over_recognizable_shortcuts(self):
        img = self.folded()
        self.assertTrue(dv.compact(img))
        for scene in ('claim', 'menu', 'combat', 'training'):
            with self.subTest(scene=scene), patch.object(dv, 'scene', return_value=scene):
                self.assertEqual(dv.navigation(img), scene)
