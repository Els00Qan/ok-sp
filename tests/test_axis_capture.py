"""No game, keyboard or network. Check timing, foreground gates and preview."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch,Mock

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication,QDialog
from axis_capture import Take, Observation, LiveRecording
from axis_page import AxisPage,AxisImportDialog
from axis_record import build_recording
from role_policy import Policies

TEAM=('1004','1011','1003','1507')


def view(t,slot=1,team=TEAM):
    return Observation(t,slot,team,team[slot-1])


def ready():
    take=Take()
    for t in (0.,.07):
        if take.observe(view(t),t):take.buttons(t,set())
    return take


def finished():
    take=ready()
    for t,keys in ((.12,{'E'}),(.18,()),(.4,{'attack'}),(.57,{'attack'}),(.75,())):
        if take.observe(view(t),t):take.buttons(t,keys)
    for t,keys in ((.9,()),(1.,()),(1.08,{'Q'}),(1.12,())):
        if take.observe(view(t,3),t):take.buttons(t,keys)
    take.stop('已停止录制')
    return take


class RecordingSafety(TestCase):
    def test_two_fresh_observations_then_bounded_actions(self):
        take=finished()
        self.assertEqual(take.team,TEAM)
        self.assertEqual(take.opener,1)
        self.assertEqual(take.events,[(.05,'E',.06),(.33,'attack',.35),(.93,'switch',3),(1.01,'Q',.04)])
        preview=build_recording(take.team,take.events,opener=take.opener)
        self.assertEqual(preview.axis['entry'],'E,l_hold(0.35),switch(3),Q')
        self.assertEqual(preview.axis['timeline']['ticks'],[0,0,3,9,10])

    def test_frozen_view_or_incomplete_roster_cannot_arm(self):
        take=Take()
        self.assertFalse(take.observe(view(.01),.01))
        self.assertFalse(take.observe(view(.01),.08))
        self.assertFalse(take.observe(view(.01),.45))
        self.assertFalse(take.observe(view(.5,team=TEAM[:2]*2),.5))
        self.assertFalse(take.observe(Observation(.6,1,(),TEAM[0]),.6))
        take.buttons(.61,{'E','attack'})
        self.assertFalse(take.team or take.events)

    def test_ignore_held_at_entry_cancel_partial_on_cut_and_stop_on_team_change(self):
        take=Take()
        take.observe(view(0),0)
        self.assertTrue(take.observe(view(.1),.1))
        take.buttons(.1,{'E'})
        take.buttons(.13,{'attack','other'})
        self.assertFalse(take.observe(Observation(.16),.16))
        self.assertEqual(take.discarded,1)
        take.observe(view(.23),.23)
        self.assertTrue(take.observe(view(.3),.3))
        take.buttons(.31,())
        self.assertFalse(take.observe(view(.32,team=TEAM[::-1]),.32))
        self.assertTrue(take.reason)
        self.assertEqual(take.events,[])

    def test_short_slot_flicker_and_stale_frame_never_record_switch(self):
        take=ready()
        self.assertFalse(take.observe(view(.1,2),.1))
        self.assertFalse(take.observe(view(.2),.2))
        self.assertTrue(take.observe(view(.27),.27))
        self.assertFalse(take.observe(view(.27),.57))
        self.assertFalse(take.observe(None,2.))
        self.assertTrue(take.reason)
        self.assertFalse(take.events)

    def test_only_foreground_can_poll_after_arming_and_losing_focus_stops(self):
        rec=LiveRecording(41,(41,55,66))
        with (patch.object(rec,'_focused',return_value=False) as focused,
              patch('actions.down') as down,patch('axis_capture.Thread') as thread):
            rec.poll()
            thread.assert_not_called()
            down.assert_not_called()
            focused.return_value=True
            down.return_value=False
            rec.poll()
            thread.return_value.start.assert_called_once()
            self.assertEqual([c.args[0] for c in down.call_args_list],[0x77])
            with patch('axis_capture.time.monotonic',return_value=rec.armed_at+.20):
                rec.view=view(rec.armed_at+.14)
                rec.poll()
                rec.view=view(rec.armed_at+.17)
                rec.poll()
                self.assertTrue(rec.take.team)
            self.assertEqual({c.args[0] for c in down.call_args_list},{0x77,1,ord('E'),ord('Q')})
            focused.return_value=False
            down.reset_mock()
            rec.poll()
            down.assert_not_called()
            self.assertTrue(rec.stop_event.is_set())
            self.assertIsNone(rec.view)

    def test_f8_and_timeout_stop_before_sampling_actions(self):
        rec=LiveRecording(41,(41,55,66))
        with (patch.object(rec,'_focused',return_value=True),
              patch('actions.down',return_value=True) as down,patch('axis_capture.Thread')):
            rec.poll()
            down.assert_called_once_with(0x77)
            self.assertTrue(rec.stop_event.is_set())
        rec=LiveRecording(41,(41,55,66))
        with patch('axis_capture.time.monotonic',return_value=rec.armed_at+31),patch('actions.down') as down:
            rec.poll()
            down.assert_not_called()
            self.assertTrue(rec.take.reason)

    def test_late_release_restores_the_original_press_order(self):
        take=ready()
        for t,held in ((.10,{'attack'}),(.18,{'attack','Q','E'}),(.24,{'attack'}),(.36,set())):
            self.assertTrue(take.observe(view(t),t))
            take.buttons(t,held)
        self.assertEqual(take.events,[(.03,'attack',.26),(.11,'E',.06),(.11,'Q',.06)])
        self.assertTrue(build_recording(TEAM,take.events).notes)

    def test_long_take_keeps_every_complete_press(self):
        take=ready()
        for i in range(800):
            start=.1+i*.12
            self.assertTrue(take.observe(view(start),start))
            take.buttons(start,{'attack'})
            take.buttons(start+.04,())
        self.assertFalse(take.reason)
        axis=build_recording(take.team,take.events).axis
        self.assertEqual(axis['entry'],','.join(['l_click']*800))
        self.assertEqual(len(axis['timeline']['ticks']),801)


class RecordingWidgets(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=self.enterContext(TemporaryDirectory())
        self.page=AxisPage(Policies(self.root))
        self.page.policy_watch.stop()
        self.addCleanup(self.dispose,self.page)

    @staticmethod
    def dispose(widget):
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(widget,QEvent.DeferredDelete)

    def test_busy_or_dirty_never_opens_recorder(self):
        with patch.object(AxisImportDialog,'exec') as shown:
            self.page._record_axis()
            self.page.recording_allowed=lambda:True
            self.page.policies._dirty=True
            self.page._record_axis()
            shown.assert_not_called()

    def test_cancel_while_recording_does_not_save(self):
        self.page.recording_allowed=lambda:True
        dlg=AxisImportDialog(self.page,record=True)
        self.addCleanup(self.dispose,dlg)
        session=Mock()
        with patch('axis_capture.LiveRecording.arm',return_value=session):
            dlg._toggle_recording()
            self.assertTrue(dlg.poller.isActive())
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.reject()
            session.close.assert_called_once()
            self.assertFalse(dlg.poller.isActive())
            self.assertFalse(self.page.policies.axis_names())

    def test_preview_and_reject_save_nothing_then_confirm_creates_new_axis(self):
        self.page.recording_allowed=lambda:True
        def fake(dlg):
            dlg.take=finished()
            dlg._record_preview()
            dlg.name.setText('Test 123')
            self.assertTrue(dlg.confirm.isEnabled())
            self.assertFalse(dlg.repeat.isChecked())
            self.assertIn('switch(3)',dlg.details.toPlainText())
            dlg.repeat.setChecked(True)
            self.assertEqual(dlg.name.text(),'Test 123')
            self.assertTrue(dlg.preview.axis['timeline']['repeat'])
            self.assertFalse(self.page.policies.axis_names())
            return result
        with patch.object(AxisImportDialog,'exec',fake):
            result=QDialog.Rejected
            self.page._record_axis()
            self.assertFalse(self.page.policies.axis_names())
            result=QDialog.Accepted
            self.page._record_axis()
        self.assertEqual(self.page.policies.name,'Test 123')
        self.assertTrue(Policies(self.root).timeline['repeat'])
        dlg=AxisImportDialog(self.page,record=True)
        self.addCleanup(self.dispose,dlg)
        dlg.take=finished()
        dlg._record_preview()
        dlg.name.setText('Test 123')
        self.assertFalse(dlg.confirm.isEnabled())
