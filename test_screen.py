"""Offline checks for static RenderFull frames and fail-closed permission checks."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from screen import WindowGDI, read_only


class StaticRenderFull(unittest.TestCase):
    def gdi(self):
        g=WindowGDI.__new__(WindowGDI)
        g.window=SimpleNamespace(height=80,width=120)
        g.validated=False
        return g

    def test_static_non_black_frame_is_accepted(self):
        frame=np.full((80,120,4),40,np.uint8)
        g=self.gdi()
        g.frame=Mock(return_value=frame)
        with patch('screen.time.sleep'):
            out=g.get_frame_for_probe(1.5)
        self.assertIs(out,frame)
        self.assertTrue(g.validated)
        self.assertEqual(g.frame.call_count,4)

    def test_static_black_frame_is_still_rejected(self):
        g=self.gdi()
        g.frame=Mock(return_value=np.zeros((80,120,4),np.uint8))
        with patch('screen.time.sleep'):
            self.assertIsNone(g.get_frame_for_probe(1.5))
        self.assertFalse(g.validated)


class PermissionFailClosed(unittest.TestCase):
    def test_permission_lookup_error_treats_game_as_read_only(self):
        with patch('screen.elevated',side_effect=OSError('denied')):
            self.assertTrue(read_only(123))
            self.assertFalse(read_only(0))

    def test_confirmed_non_elevated_game_is_not_read_only(self):
        with patch('screen.elevated',return_value=False):
            self.assertFalse(read_only(123))


if __name__=='__main__':
    unittest.main()
