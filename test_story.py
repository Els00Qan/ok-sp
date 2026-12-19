"""Offline story skip and auto-combat setup deferral tests."""
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from actions import DEFAULTS, normalize_story_settings
import vision
from vision import ANCHORS, Vision, Seen, story_summary
from worker import Worker


def story_frame():
    frame=np.random.default_rng(1).integers(0,50,(1440,2560,3),dtype=np.uint8)
    return frame


class StorySkip(unittest.TestCase):
    def test_arrows_alone_are_enough_for_skip(self):
        frame=story_frame()
        arrow=ANCHORS['arrows']
        h,w=arrow.shape
        x,y=2420,100
        frame[y:y+h,x:x+w]=arrow[:,:,None]
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        seen=v.scan(frame,dict(DEFAULTS,skip=True,talk=False))
        self.assertEqual(seen.action,'skip')
        self.assertEqual(seen.point,(x+w//2,y+h//2))

    def test_summary_requires_title_and_both_buttons(self):
        words=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)]
        for cfg in ({'skip':True},{'skip':False}):
            self.assertEqual(story_summary(words,cfg),(1670,1125) if cfg['skip'] else None)
        for bad in (words[:2],words[::2],words[:1]+words[2:],
                    [words[0],('继续观看',890,1125),('跳过剧情',1670,1200)],
                    [words[0],('继续观看',1250,1125),('跳过剧情',1670,1125)],
                    words+[('消耗',500,500)]):
            self.assertIsNone(story_summary(bad,{'skip':True}))

    def test_pending_skip_recovers_on_summary_page(self):
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)])
        seen=v.scan(story_frame(),dict(DEFAULTS,skip=True,talk=False),pending=True)
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))


class FastForwardTalk(unittest.TestCase):
    """跳过剧情 uses the top-right fast-forward arrow and confirms its skip prompt."""

    def arrow_frame(self):
        frame=story_frame()
        arrow=ANCHORS['arrows']
        h,w=arrow.shape
        x,y=2428,80
        frame[y:y+h,x:x+w]=arrow[:,:,None]
        return frame,(x+w//2,y+h//2)

    def test_talk_clicks_top_right_arrow_without_requiring_tip(self):
        frame,point=self.arrow_frame()
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',point))
        self.assertIn('跳过剧情',seen.label)

    def test_weaker_arrow_is_enough_when_pause_icon_corroborates(self):
        frame,point=self.arrow_frame()
        real=vision.match
        def weak(g,k):
            score,pos=real(g,k)
            if k=='arrows':return .64,pos
            if k=='pause':return .74,pos
            return score,pos
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        with patch('vision.match',side_effect=weak):
            seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',point))
        self.assertIn('跳过剧情',seen.label)

    def test_weak_arrow_without_corroboration_does_not_click(self):
        frame,point=self.arrow_frame()
        real=vision.match
        def weak(g,k):
            score,pos=real(g,k)
            if k=='arrows':return .64,pos
            if k=='pause':return .40,pos
            return score,pos
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        with patch('vision.match',side_effect=weak):
            seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertNotEqual(seen.action,'skip')

    def test_talk_arrow_can_confirm_and_finish_summary(self):
        summary=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)]
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[('是否跳过当前剧情',1200,600),('取消',1000,900),('确定',1500,900)])
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False),pending=True)
        self.assertEqual((seen.action,seen.point),('confirm',(1500,900)))

        def words(img,x,y,r,b,*a,**k):
            return summary if (x,y)==(380,250) else []
        v.words=Mock(side_effect=words)
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False),pending=True)
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))

    def test_talk_alone_clicks_a_top_skip_label_too(self):
        from vision import story
        cfg=dict(DEFAULTS,talk=True,skip=False)
        seen=story([('跳过剧情',100,100)],[],[],cfg,False)
        self.assertEqual((seen.action,seen.label),('skip','跳过剧情'))

    def test_legacy_skip_switch_merges_into_new_story_task(self):
        for before,after in [
            ({'talk':False,'skip':True},{'talk':True,'skip':False}),
            ({'talk':True,'skip':True},{'talk':True,'skip':False}),
            ({'talk':False,'skip':False},{'talk':False,'skip':False}),
            ({'talk':True,'skip':False},{'talk':True,'skip':False})]:
            cfg=dict(before)
            self.assertEqual(normalize_story_settings(cfg),after)


class SetupDeferral(unittest.TestCase):
    def setUp(self):
        self.session=patch('worker.verified_this_run',return_value=False)
        self.session.start()
        self.addCleanup(self.session.stop)

    def test_assume_current_combat_settings_skips_setup(self):
        self.assertFalse(DEFAULTS['assume_combat'])
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),
                    False,prepare=True)
        self.assertFalse(w.preparing)

        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
        counter=iter(range(4))
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch.object(w,'check_combat') as check,
              patch.object(w.exit,'wait',side_effect=lambda _:next(counter,4)==4)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            vis.return_value.scan.return_value=Seen('等待剧情控件')
            w.loop()
        check.assert_not_called()
        vis.return_value.scan.assert_called()

    def test_preparing_setup_does_not_block_story_skip(self):
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,skip=True,talk=True,background=True),
                    False,prepare=True)
        clicked=threading.Event()
        def finish(_):return clicked.is_set()
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch('worker.background_input') as send,patch.object(w.exit,'wait',side_effect=finish)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            setup.return_value.observe.return_value=None
            setup.return_value.propose.return_value=None
            setup.return_value.verified=False
            vis.return_value.scan.return_value=Seen('跳过剧情','skip',(2390,54))
            send.side_effect=lambda *a,**k:clicked.set() or True
            w.loop()
        self.assertEqual(send.call_args.args[1],'click')
        vis.return_value.scan.assert_called()

    def _setup_wait_worker(self, seen, threshold, stop_after):
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,background=True,talk=True,skip=True),True)
        halted=[]
        events=[]
        w.halted.connect(halted.append)
        w.event.connect(events.append)
        counter=iter(range(stop_after))
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch('worker.SETUP_WAIT',threshold),
              patch('worker.pythoncom.CoInitializeEx'),patch('worker.pythoncom.CoUninitialize'),
              patch.object(w.exit,'wait',side_effect=lambda _:next(counter,stop_after)>=stop_after-4)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            setup.return_value.verified=False
            setup.return_value.propose.return_value=None
            vis.return_value.scan.return_value=seen
            w.run()
        return w,halted,setup,vis,events

    def test_unknown_page_times_out_setup_check(self):
        w,halted,setup,vis,events=self._setup_wait_worker(Seen('无法识别的页面'),0.,24)
        # Five consecutive failures now pause the worker with a clear message.
        self.assertFalse(w.live)
        self.assertTrue(any('连续重试 5 次仍失败，已暂停' in text for text in halted))
        self.assertTrue(any('5 秒后自动继续' in text for text in events))
        self.assertTrue(any('未能识别简化模式设置页' in text for text in events))
        setup.return_value.preempt.assert_called()
        setup.return_value.observe.assert_not_called()

    def test_story_preempts_setup_timeout(self):
        w,halted,setup,vis,events=self._setup_wait_worker(Seen('等待剧情控件'),0.,20)
        self.assertTrue(w.live)
        self.assertFalse(halted)
        self.assertGreaterEqual(vis.return_value.scan.call_count,4)
        setup.return_value.preempt.assert_called()


if __name__=='__main__':
    unittest.main()
