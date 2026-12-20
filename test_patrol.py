"""Offline patrol route storage, UI guards and scoped key replay tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PySide6.QtWidgets import QApplication, QWidget
import win32con as wc

import patrol


class FakeToggle:
    def __init__(self, value=True):
        self.value=value

    def isChecked(self):
        return self.value


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def make_panel(self,background=False):
        return SimpleNamespace(running=False,entering=False,brewing=False,hotel_active=False,
                               buttons={'background':FakeToggle(background)})

    def make_patrol(self,root,panel=None):
        p=patrol.Patrol(panel or self.make_panel(),Path(root))
        self.qt.processEvents()
        return p

    def target_mocks(self,foreground=10):
        win=Mock()
        win.IsWindow.return_value=True
        win.IsIconic.return_value=False
        win.GetForegroundWindow.return_value=foreground
        win.GetClientRect.return_value=(0,0,1280,720)
        process=Mock()
        process.GetWindowThreadProcessId.return_value=(1,2)
        user=Mock()
        user.MapVirtualKey.return_value=0x11
        return win,process,user


class Routes(Base):
    def test_roundtrip_whitelist_and_limits(self):
        with TemporaryDirectory() as root:
            folder=Path(root)/'routes'
            steps=[{'keys':['D','W'],'ms':120},{'keys':['S'],'ms':80}]
            path=patrol.write_route(folder,'巡游 1',steps)
            self.assertEqual(path.name,'巡游 1.json')
            loaded=patrol.load_route(path,folder)
            self.assertEqual(loaded['duration_ms'],200)
            self.assertEqual(loaded['steps'][0]['keys'],('W','D'))
            self.assertEqual([r['name'] for r in patrol.list_routes(folder)],['巡游 1'])
            data=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(set(data),{'version','name','duration_ms','steps'})
            self.assertEqual(set(data['steps'][0]),{'keys','ms'})

    def test_rejects_names_keys_and_bad_files(self):
        with TemporaryDirectory() as root:
            folder=Path(root)/'routes'
            folder.mkdir()
            for name in ('','../x','a/b','CON','x'*33,'路线.'):
                with self.assertRaises(ValueError):patrol.write_route(folder,name,[{'keys':['W'],'ms':10}])
            for steps in ([], [{'keys':['F'],'ms':10}], [{'keys':['W'],'ms':0}],
                          [{'keys':['W'],'ms':patrol.MAX_STEP_MS+1}],
                          [{'keys':['W'],'ms':True}],
                          [{'keys':['W'],'ms':5000} for _ in range(37)],
                          [{'keys':['W'],'ms':10,'extra':1}]):
                with self.assertRaises(ValueError):patrol.write_route(folder,'ok',steps)
            good=patrol.write_route(folder,'good',[{'keys':['W'],'ms':10}])
            (folder/'bad.json').write_text('{"version":1,"name":"bad","duration_ms":10,'
                                           '"steps":[{"keys":["F"],"ms":10}]}',encoding='utf-8')
            (folder/'other.json').write_text('{"version":1}',encoding='utf-8')
            outside=Path(root)/'outside.json'
            outside.write_text(good.read_text(encoding='utf-8'),encoding='utf-8')
            with self.assertRaises(ValueError):patrol.load_route(outside,folder)
            self.assertEqual([r['name'] for r in patrol.list_routes(folder)],['good'])
            self.assertEqual(patrol.list_routes(Path(root)/'missing'),[])

    def test_page_controls_and_busy_guard(self):
        with TemporaryDirectory() as root:
            panel=self.make_panel()
            p=self.make_patrol(root,panel)
            self.assertIsInstance(p.page,QWidget)
            texts=[]
            for child in p.page.findChildren(QWidget):
                if hasattr(child,'text') and callable(child.text):
                    try: texts.append(child.text())
                    except Exception: pass
            joined=' '.join(texts)
            for word in ('使用说明','开始录制','保存路线','回放路线','停止','W、A、S、D'):
                self.assertIn(word,joined)
            self.assertFalse(p.active)
            for name in ('running','entering','brewing','hotel_active'):
                setattr(panel,name,True)
                p.start_record()
                self.qt.processEvents()
                self.assertFalse(p.active)
                self.assertIn('当前任务',p.status.text())
                setattr(panel,name,False)
            p.start_playback()
            self.qt.processEvents()
            self.assertFalse(p.active)
            self.assertIn('请先选择',p.status.text())
            p.stop()


class Input(Base):
    def test_background_messages_are_scoped_to_original_game_window(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=99)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical):
                p._press('W',10,2,True)
                p._press('A',10,2,True)
                physical.assert_not_called()
                self.assertEqual(user.MapVirtualKey.call_count,2)
                down_calls=[c.args for c in win.PostMessage.call_args_list]
                self.assertEqual(down_calls,[(10,wc.WM_KEYDOWN,0x57,0x11<<16|1),
                                             (10,wc.WM_KEYDOWN,0x41,0x11<<16|1)])
                with self.assertRaises(ValueError):p._press('F',10,2,True)
                self.assertEqual(win.PostMessage.call_count,2)
                p.stop()
                self.assertFalse(p.active)
                ups=[c.args[:3] for c in win.PostMessage.call_args_list[2:]]
                self.assertEqual(ups,[(10,wc.WM_KEYUP,0x41),(10,wc.WM_KEYUP,0x57)])
                self.assertTrue(all(c.args[3]&0xC0000000 for c in win.PostMessage.call_args_list[2:]))
                with self.assertRaises(RuntimeError):
                    process.GetWindowThreadProcessId.return_value=(1,3)
                    p._press('W',10,2,True)

    def test_foreground_release_never_reaches_another_window(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=10)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical):
                p._press('W',10,2,False)
                physical.assert_called_once_with('walk',False)
                win.GetForegroundWindow.return_value=20
                p._release_all()
                self.assertEqual(physical.call_args_list,[call('walk',False)])
                win.PostMessage.assert_called_once_with(10,wc.WM_KEYUP,0x57,0x11<<16|1|0xC0000000)
                win.GetForegroundWindow.return_value=30
                with self.assertRaises(RuntimeError):
                    p._press('D',10,2,False)
                self.assertEqual(physical.call_args_list,[call('walk',False)])

    def test_f8_and_focus_stop_playback_and_release(self):
        route={'name':'r','duration_ms':60,'steps':[{'keys':('W',),'ms':60}]}
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=10)
            job=patrol._Job('play')
            job.target(10,2,(1280,720))
            job.mark_frame(time.monotonic()+10)
            job.arm(time.monotonic())
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical,
                  patch('patrol.down',return_value=False)):
                p._play_loop(job,10,2,(1280,720),route,False)
                self.assertEqual(physical.call_args_list,[call('walk',False),call('walk',True)])
                win.GetForegroundWindow.return_value=20
                with self.assertRaises(patrol._Stop):
                    p._play_loop(job,10,2,(1280,720),route,False)
                p._release_all()
                self.assertEqual(physical.call_args_list,[call('walk',False),call('walk',True)])
                win.GetForegroundWindow.return_value=10
                with patch('patrol.down',side_effect=lambda vk:vk==wc.VK_F8):
                    with self.assertRaises(patrol._Stop):
                        p._play_loop(job,10,2,(1280,720),route,False)
                self.assertIsNone(p._input)


class Monitor(Base):
    def test_small_animation_is_not_progress(self):
        import numpy as np
        a=np.zeros((20,40,3),dtype=np.uint8)
        b=a.copy()
        b[0]=245
        self.assertFalse(patrol.scenery_moved(a,b))
        b[2:10]=150
        self.assertTrue(patrol.scenery_moved(a,b))

    def run_monitor(self,state,combat):
        class FakeCapture:
            def __init__(self):self.closed=False
            def grab(self,h):
                import numpy as np
                return np.zeros((720,1280,3),dtype='uint8')
            def close(self):self.closed=True
        cam=FakeCapture()
        win,process,user=self.target_mocks()
        job=patrol._Job('play')
        with (patch('patrol.Capture',return_value=cam),patch('patrol.locate',return_value=10),
              patch('patrol.is_game',return_value=True),patch('patrol.w',win),
              patch('patrol.win32process',process),patch('patrol.win32api',user),
              patch('patrol.navigation',return_value=state),patch('patrol.active',return_value=combat)):
            p=self.make_patrol(Path(TemporaryDirectory().name))
            p._monitor(job)
        return job,cam

    def test_monitor_rejects_lost_world_and_combat(self):
        job,cam=self.run_monitor('menu',False)
        self.assertTrue(job.abort.is_set())
        self.assertIn('大世界',job.failure())
        self.assertTrue(cam.closed)
        job,cam=self.run_monitor('world',True)
        self.assertTrue(job.abort.is_set())
        self.assertIn('战斗',job.failure())
        self.assertTrue(cam.closed)


if __name__=='__main__':
    unittest.main()
