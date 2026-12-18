"""Worker must remember a press even when the hold is interrupted."""
import threading
import unittest
from unittest.mock import patch

import numpy as np

from actions import DEFAULTS
from vision import Seen
from worker import Worker


class WorkerPressed(unittest.TestCase):
    def test_pressed_false_result_still_records_cooldown(self):
        w=Worker()
        w.configure(dict(DEFAULTS,background=False,auto_combat=False),True)
        sent=threading.Event()
        attempts=[]
        def perform(h,move,seen,cfg,allowed,layout):
            attempts.append(cfg.get('attempt'))
            cfg['attempt'].pressed=True
            sent.set()
            return False
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),
              patch('worker.Guard.observe',return_value=None),
              patch('worker.perform',side_effect=perform) as send,
              patch('worker.Gate.record') as record,
              patch.object(w.exit,'wait',side_effect=lambda _:sent.is_set())):
            win.GetForegroundWindow.return_value=1
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            vis.return_value.scan.return_value=Seen('测试跳过','skip',(640,360))
            w.loop()
        self.assertEqual(send.call_count,1)
        self.assertTrue(attempts and attempts[0] is not None and attempts[0].pressed)
        record.assert_called_once()
        journal=w.journal.snapshot()
        self.assertEqual([r['kind'] for r in journal],['configure','state','input'])
        self.assertEqual(journal[-1]['result'],'unknown')


if __name__=='__main__':
    unittest.main()
