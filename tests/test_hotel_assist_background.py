"""Background parity for the charged #2 assist key."""
import unittest
from unittest.mock import call, patch

from actions import DEFAULTS, tap_assist_key
from vision import Seen


def config(**changes):
    cfg=dict(DEFAULTS, background=True, auto_combat=True, combat_background=True,
             hotel=True, hotel_start=True, hotel_route=True, verified_battle=True)
    cfg.update(changes)
    return cfg


class AssistKeyBackground(unittest.TestCase):
    def background_patches(self, foreground=20):
        win=patch('actions.w').start()
        user=patch('actions.u').start()
        patch('actions.down',return_value=False).start()
        patch('actions.is_game',return_value=True).start()
        patch('actions.time.sleep').start()
        patch('actions.win32process.GetWindowThreadProcessId',return_value=(123,456)).start()
        patch('actions.win32api.MapVirtualKey',return_value=3).start()
        win.GetForegroundWindow.return_value=foreground
        win.IsIconic.return_value=False
        win.GetClientRect.return_value=(0,0,1280,720)
        self.addCleanup(patch.stopall)
        return win,user

    def test_background_uses_window_messages_for_key_2_only(self):
        win,user=self.background_patches()
        seen=Seen('希尔伯特旅馆 · 二号位助战技','assist',(1280,720))
        self.assertTrue(tap_assist_key(10,True,config(),lambda:True,(720,1280),seen))
        self.assertEqual([(c.args[1],c.args[2]) for c in win.PostMessage.call_args_list],
                         [(0x100,ord('2')),(0x101,ord('2'))])
        user.SendInput.assert_not_called()
        win.SetForegroundWindow.assert_not_called()

    def test_background_assist_requires_background_combat(self):
        win,user=self.background_patches()
        seen=Seen('希尔伯特旅馆 · 二号位助战技','assist',(1280,720))
        cfg=config(combat_background=False)
        self.assertFalse(tap_assist_key(10,True,cfg,lambda:True,(720,1280),seen))
        win.PostMessage.assert_not_called()
        user.SendInput.assert_not_called()

    def test_background_assist_refuses_if_game_became_foreground(self):
        win,user=self.background_patches(foreground=10)
        seen=Seen('希尔伯特旅馆 · 二号位助战技','assist',(1280,720))
        self.assertFalse(tap_assist_key(10,True,config(),lambda:True,(720,1280),seen))
        win.PostMessage.assert_not_called()

    def test_foreground_assist_keeps_sendinput_path(self):
        seen=Seen('希尔伯特旅馆 · 二号位助战技','assist',(1280,720))
        with (patch('actions.send') as send,patch('actions.down',return_value=False),
              patch('actions.time.sleep')):
            self.assertTrue(tap_assist_key(10,False,config(background=False),
                                           lambda:True,(720,1280),seen))
        self.assertEqual(send.call_args_list,
                         [call('F',False,vk=0x32),call('F',True,vk=0x32)])


if __name__=='__main__':
    unittest.main()
