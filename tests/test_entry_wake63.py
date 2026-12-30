"""Offline title wake regression tests. No game, physical input or live session."""
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np

import entry
from server_profile import ServerProfile
from tests import test_entry
from tests.test_entry_asia63 import BADGE,LOGO,MENU,START


GLOBAL=ServerProfile('global','Asia')
HINT=entry.classify(MENU+BADGE,international=True)
LOGO_HINT=entry.classify(MENU+BADGE+LOGO,international=True)
CAPTION=entry.classify(MENU+BADGE+START,international=True)


class TestChildWake(TestCase):
    def replay(self,cues,*,child=True,channel=entry.GLOBAL_LAUNCHER,background=True,
               profile=GLOBAL,first_success=True,retry_success=True,delay=None,disturb=None,**options):
        moves=[]
        def post(client,layout,stop,*,foreground=False,until=None,retry_input=None):
            self.assertEqual(client,(10,10,100.))
            moves.append((entry.time.monotonic(),foreground,retry_input))
            self.assertLess(moves[-1][0],until)
            return first_success if retry_input is None else retry_success
        def detect(task,img,launcher,reader):
            cue=entry.recognize(img,launcher,reader)
            if disturb:disturb(entry.time.monotonic())
            if delay:
                lag=delay.get(entry.time.monotonic(),0.)
                if lag:
                    before=entry.time.monotonic
                    entry.time.monotonic=lambda:before()+lag
            return cue
        with (patch('managed_session.active_child_session',return_value=child),
              patch('entry.win32api.GetLastInputInfo',return_value=123),
              patch.object(entry.Entry,'detect',detect),
              patch('entry.wake_background_title',side_effect=post),
              patch('entry.wake_login_cursor',return_value=False) as physical,
              patch('entry._retry_background') as probe):
            result,clicks,starts=test_entry.TestEntry().replay(
                [(10,cue) for cue in cues],profile=profile,background=background,
                channel=channel,step=1.,**options)
            probe.assert_not_called()
            if background:physical.assert_not_called()
            self.assertEqual(starts,0)
        return moves,clicks,result

    def test_at_most_one_delayed_local_retry_and_two_new_reads_required(self):
        for success in (False,True):
            for count in range(3):
                with self.subTest(posted=success,caption_frames=count):
                    moves,clicks,_=self.replay([HINT,LOGO_HINT]*12+[CAPTION]*count,retry_success=success)
                    self.assertEqual(moves,[(101.,False,None),(104.,False,123)])
                    self.assertEqual(clicks,[(10,entry.TITLE_POINT)] if count==2 else [])

    def test_never_repeat_on_main_desktop_foreground_unknown_client_or_cn(self):
        for options in (dict(child=False),dict(channel=None),dict(background=None),
                        dict(profile=entry.DEFAULT_SERVER,channel=entry.LAUNCHER)):
            with self.subTest(opts=options):
                moves,clicks,_=self.replay([HINT]*16,**options)
                self.assertEqual(len(moves),1)
                self.assertIsNone(moves[0][2])
                self.assertFalse(clicks)

    def test_first_wake_is_not_authorization_to_retry_after_a_frame_change(self):
        for cue in (entry.Cue('idle'),entry.Cue('server'),entry.Cue('auth'),CAPTION,
                    entry.classify(MENU+BADGE+[('关闭',651,583)],international=True)):
            with self.subTest(cue=cue):
                moves,clicks,_=self.replay([HINT]*4+[cue]+[HINT]*18)
                self.assertEqual(moves,[(101.,False,None)])
                self.assertFalse(clicks)
        for opts in (dict(launch=False),dict(f8_after=4),dict(retry_game=(10,10,100.))):
            with self.subTest(opts=opts):
                moves,clicks,_=self.replay([HINT]*10,**opts)
                self.assertEqual(len(moves),int('f8_after' in opts))
                self.assertFalse(clicks)

    def test_first_stale_read_or_deadline_crossing_never_supplies_confirmation(self):
        for cue in (HINT,CAPTION):
            with self.subTest(cue=cue):
                self.assertEqual(self.replay([cue]*2,delay={100:2.})[:2],([],[]))
                cues=[entry.Cue('idle')]*297+[cue]*2
                self.assertEqual(self.replay(cues,delay={398:1.2})[:2],([],[]))
        moves,clicks,_=self.replay([HINT]*18,delay={104:2.})
        self.assertEqual(moves,[(101.,False,None)])
        self.assertFalse(clicks)

    def test_failed_first_message_is_bounded_and_backed_off(self):
        moves,clicks,result=self.replay([HINT]*360,first_success=False)
        self.assertEqual(moves,[(101.,False,None),(104.,False,None)])
        self.assertEqual(result,entry.TITLE_TIMEOUT)
        self.assertFalse(clicks)

    def test_cancel_on_a_single_intervening_frame_even_if_the_window_recovers(self):
        for event in ('input','disabled','reused'):
            def disturb(now):
                if event=='disabled':
                    entry.w.IsWindowEnabled.return_value=now!=102
                elif event=='input':
                    entry.win32api.GetLastInputInfo.return_value=456 if now==102 else 123
                elif event=='reused' and now==102:
                    entry.game_identity.side_effect=lambda h:(h,h,999.)
            with self.subTest(event=event):
                moves,clicks,_=self.replay([HINT]*16,disturb=disturb)
                self.assertEqual(moves,[(101.,False,None)])
                self.assertFalse(clicks)

    @patch('entry.reward_label',return_value=((),0))
    def test_center_crop_may_veto_a_global_title_but_cannot_supply_a_missing_caption(self,_):
        img=np.zeros((720,1280,3),np.uint8)
        for label in ('关闭','提示','返回','CLOSE','CLICK'):
            with self.subTest(label=label):
                reader=Mock()
                reader.words.side_effect=[[(label,643,506)],MENU+BADGE+START]
                result=entry.recognize(img,False,reader,True)
                self.assertEqual(result,CAPTION if label=='CLICK' else entry.Cue('idle'))
                reader.words.side_effect=[[(label,643,506)],MENU+BADGE,[],[],[]]
                self.assertEqual(entry.recognize(img,False,reader,True),entry.Cue('idle'))

    def test_bounded_timeout_with_no_caption_is_read_only(self):
        moves,clicks,result=self.replay([HINT]*310+[CAPTION]*150)
        self.assertEqual(result,entry.TITLE_TIMEOUT)
        self.assertEqual(len(moves),2)
        self.assertFalse(clicks)


class TestLocalMove(TestCase):
    def simulate(self,*,retry=True,change='',foreground=False):
        client=(10,11,123.)
        viewport=entry.Viewport(720,1280)
        with ExitStack() as stack:
            def mock(name,**opts):return stack.enter_context(patch(name,**opts))
            win=mock('entry.w',error=OSError)
            api=mock('entry.win32api',error=OSError)
            session=mock('managed_session.active_child_session',return_value=True)
            api.GetLastInputInfo.return_value=44
            mock('entry.is_game',return_value=True)
            mock('entry.locate',return_value=10)
            owner=mock('entry.game_identity',return_value=client)
            mock('entry.win32process.GetWindowThreadProcessId',return_value=(90,11))
            mock('entry.pressed',return_value=False)
            mock('entry.read_only',return_value=False)
            hotkey=mock('entry.down',return_value=False)
            timer=mock('entry.time',monotonic=Mock(return_value=123.))
            activate=mock('entry._attack_app_state',return_value=True)
            if change=='cleanup':activate.side_effect=[True,OSError('restore')]
            win.GetForegroundWindow.return_value=10 if foreground else 99
            win.GetClientRect.return_value=(0,0,1280,720)
            win.IsIconic.return_value=False
            win.IsWindowEnabled.return_value=True
            win.GetCursorInfo.return_value=(1,0,(0,0))
            if change=='before':api.GetLastInputInfo.return_value=45
            def wait(seconds):
                if seconds==.12:
                    if change=='input':api.GetLastInputInfo.return_value=45
                    if change=='sid':session.return_value=False
                    if change=='resized':win.GetClientRect.return_value=(0,0,1600,900)
                    if change=='focus':win.GetForegroundWindow.return_value=10
                    if change=='owner':owner.return_value=(10,11,456.)
                    if change=='expired':timer.monotonic.return_value=124.
                    if change=='hotkey':hotkey.return_value=True
                    if change=='stop':return True
                return False
            stop=Mock(is_set=lambda:False,wait=wait)
            sent=entry.wake_background_title(client,viewport,stop,foreground=foreground,
                                             until=124.,retry_input=44 if retry else None)
            win.SetForegroundWindow.assert_not_called()
            api.mouse_event.assert_not_called()
            api.SetCursorPos.assert_not_called()
            self.assertEqual(win.PostMessage.call_count,int(sent))
            if activate.called:
                self.assertEqual([call.args[-1] for call in activate.call_args_list],[True,False])
            if sent:
                h,kind,flags,point=win.PostMessage.call_args.args
                self.assertEqual((h,kind,flags),(10,entry.wc.WM_MOUSEMOVE,0))
                return point & 0xffff,point>>16

    def test_distinct_window_coordinates_and_no_replay_on_restore_error(self):
        self.assertEqual(self.simulate(retry=False),(643,509))
        self.assertEqual(self.simulate(),(647,509))
        self.assertEqual(self.simulate(change='cleanup',retry=False),(643,509))

    def test_recheck_before_and_after_window_notification(self):
        self.assertIsNone(self.simulate(foreground=True))
        for change in ('before','input','sid','owner','resized','focus','expired','stop','hotkey'):
            with self.subTest(change=change):
                self.assertIsNone(self.simulate(change=change))
