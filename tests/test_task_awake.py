"""Offline tests for temporary Windows keep-awake and task stdout timestamps."""
import threading
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

import app
import task_awake


class FakeExecutionState:
    def __init__(self, results=None, error=None):
        self.calls=[]
        self.error=error
        self.results=list(results) if results is not None else None

    def __call__(self, flags):
        self.calls.append((flags,threading.get_ident()))
        if self.error is not None:
            raise self.error
        if self.results:
            return self.results.pop(0)
        return 0x80000000


class AwakeTests(unittest.TestCase):
    def setUp(self):
        self.api=FakeExecutionState()
        fake_ctypes=SimpleNamespace(
            windll=SimpleNamespace(kernel32=SimpleNamespace(
                SetThreadExecutionState=lambda flags:self.api(flags))))
        self.enterContext(patch.object(task_awake,'ctypes',fake_ctypes))
        self.enterContext(patch.object(task_awake,'_default',None))
        self.enterContext(patch.object(task_awake.logging,'warning'))

    def test_acquire_and_release_use_expected_flags_on_same_thread(self):
        guard=task_awake.TaskAwake()
        self.assertEqual(self.api.calls,[])
        self.assertFalse(guard.release())
        self.assertEqual(self.api.calls,[])
        self.assertTrue(guard.acquire())
        self.assertTrue(guard.active)
        self.assertTrue(guard.acquire())
        self.assertEqual([flags for flags,_ in self.api.calls],
                         [task_awake.AWAKE_FLAGS])
        self.assertEqual(task_awake.AWAKE_FLAGS,
                         task_awake.ES_CONTINUOUS|task_awake.ES_SYSTEM_REQUIRED|
                         task_awake.ES_DISPLAY_REQUIRED)
        self.assertTrue(guard.release())
        self.assertFalse(guard.active)
        self.assertEqual([flags for flags,_ in self.api.calls],
                         [task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS])
        self.assertEqual(task_awake.RESET_FLAGS,task_awake.ES_CONTINUOUS)
        self.assertEqual({thread for _,thread in self.api.calls},
                         {threading.get_ident()})
        self.assertFalse(guard.release())
        self.assertEqual(len(self.api.calls),2)

    def test_zero_return_and_exceptions_never_block_the_task(self):
        guard=task_awake.TaskAwake()
        self.api.results=[0,0x80000000]
        self.assertFalse(guard.acquire())
        self.assertFalse(guard.active)
        self.assertTrue(guard.acquire())
        self.assertTrue(guard.release())
        broken=task_awake.TaskAwake()
        self.api.error=OSError('denied')
        self.assertFalse(broken.acquire())
        self.assertFalse(broken.active)
        self.assertFalse(broken.release())

    def test_failed_reset_still_clears_local_state(self):
        guard=task_awake.TaskAwake()
        self.api.results=[0x80000000,0]
        self.assertTrue(guard.acquire())
        self.assertFalse(guard.release())
        self.assertFalse(guard.active)
        self.api.results=[0x80000000]
        self.assertTrue(guard.acquire())
        self.assertTrue(guard.release())
        self.assertEqual([flags for flags,_ in self.api.calls],
                         [task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS,
                          task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS])

    def test_failed_reset_is_retried_once_when_idle(self):
        guard=task_awake.TaskAwake()
        for result in (0,0x80000000):
            self.api.calls.clear()
            self.api.results=[0x80000000,0,result]
            self.assertTrue(guard.acquire())
            self.assertFalse(guard.release())
            guard.update(False)
            guard.update(False)
            self.assertEqual([flags for flags,_ in self.api.calls],
                             [task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS,task_awake.RESET_FLAGS])

    def test_cross_thread_release_is_refused_until_owner_releases(self):
        guard=task_awake.TaskAwake()
        self.assertTrue(guard.acquire())
        self.api.calls.clear()
        result=[]
        def other_thread():
            result.append(guard.release())
        worker=threading.Thread(target=other_thread)
        worker.start()
        worker.join()
        self.assertEqual(result,[False])
        self.assertTrue(guard.active)
        self.assertEqual(self.api.calls,[])
        self.assertTrue(guard.release())
        self.assertEqual(self.api.calls,
                         [(task_awake.RESET_FLAGS,threading.get_ident())])
        self.assertFalse(guard.active)

    def test_context_manager_releases_on_exception(self):
        guard=task_awake.TaskAwake()
        with self.assertRaises(RuntimeError):
            with guard:
                self.assertTrue(guard.active)
                raise RuntimeError('task failed')
        self.assertFalse(guard.active)
        self.assertEqual([flags for flags,_ in self.api.calls],
                         [task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS])

    def test_dead_owner_thread_does_not_leak_awake_state(self):
        guard=task_awake.TaskAwake()
        result=[]
        worker=threading.Thread(target=lambda:result.append(guard.acquire()))
        worker.start()
        worker.join()
        self.assertEqual(result,[True])
        self.assertTrue(guard.acquire())
        self.assertEqual(self.api.calls[-1],
                         (task_awake.AWAKE_FLAGS,threading.get_ident()))
        self.assertTrue(guard.release())

    def test_module_singleton_only_toggles_when_state_changes(self):
        self.assertFalse(task_awake.update(False))
        self.assertEqual(self.api.calls,[])
        self.assertTrue(task_awake.update(True))
        self.assertTrue(task_awake.update(True))
        self.assertTrue(task_awake.is_active())
        self.assertEqual(len(self.api.calls),1)
        self.assertTrue(task_awake.update(False))
        self.assertFalse(task_awake.update(False))
        self.assertFalse(task_awake.is_active())
        self.assertEqual([flags for flags,_ in self.api.calls],
                         [task_awake.AWAKE_FLAGS,task_awake.RESET_FLAGS])

    def test_both_public_api_names_are_patchable(self):
        for name in ('set_thread_execution_state','SetThreadExecutionState'):
            with self.subTest(name=name):
                task_awake._default=None
                mock=Mock(return_value=1)
                with patch.object(task_awake,name,mock):
                    guard=task_awake.TaskAwake()
                    self.assertTrue(guard.acquire())
                    self.assertTrue(guard.release())
                self.assertEqual(mock.call_args_list[0].args,(task_awake.AWAKE_FLAGS,))
                self.assertEqual(mock.call_args_list[1].args,(task_awake.RESET_FLAGS,))


class PanelAwakeTests(unittest.TestCase):
    def setUp(self):
        self.update=Mock(return_value=True)
        self.enterContext(patch.object(app.task_awake,'update',self.update))
        self.enterContext(patch.object(app.logging,'warning'))

    def panel(self,**values):
        state=SimpleNamespace(
            running=False,entering=False,brewing=False,hotel_active=False,
            _game_boot=None,child_control=SimpleNamespace(active=False),
            suite=SimpleNamespace(running=False,
                                  patrol=SimpleNamespace(active=False)),
            worker=SimpleNamespace(preparing=False,live=False,
                                   inventory_scanning=False))
        state.task_running=MethodType(app.Panel.task_running,state)
        for key,value in values.items():
            if key in ('child_active','suite_running','patrol_active'):
                continue
            setattr(state,key,value)
        if values.get('child_active'):state.child_control.active=True
        if values.get('suite_running'):state.suite.running=True
        if values.get('patrol_active'):state.suite.patrol.active=True
        return state

    def test_awake_stays_off_when_no_task_is_active(self):
        state=self.panel()
        self.assertFalse(app.Panel.task_running(state))
        self.assertTrue(app.Panel.sync_task_awake(state))
        self.update.assert_called_once_with(False)
        launch_only=self.panel(entering=True,
                               _game_boot=SimpleNamespace(window_only=True))
        self.assertFalse(app.Panel.task_running(launch_only))

    def test_awake_covers_daily_manager_and_existing_tasks(self):
        for values in (
                dict(running=True),dict(entering=True),dict(brewing=True),
                dict(hotel_active=True),dict(_game_boot=object()),
                dict(child_active=True),dict(suite_running=True),
                dict(patrol_active=True),dict(worker=SimpleNamespace(
                    preparing=False,live=False,inventory_scanning=True)),
                dict(worker=SimpleNamespace(
                    preparing=True,live=False,inventory_scanning=False))):
            with self.subTest(values=values):
                state=self.panel(**values)
                self.assertTrue(app.Panel.task_running(state))
                app.Panel.sync_task_awake(state)
                self.assertEqual(self.update.call_args.args,(True,))

    def test_sync_failure_never_breaks_the_task(self):
        self.update.side_effect=OSError('power api failed')
        state=self.panel(entering=True)
        self.assertFalse(app.Panel.sync_task_awake(state))


class StdoutLogTests(unittest.TestCase):
    def test_ignored_close_does_not_drop_active_keep_awake(self):
        event=Mock()
        panel=SimpleNamespace(updates=SimpleNamespace(installing=True))
        with patch.object(task_awake,'release') as release:
            app.Panel.closeEvent(panel,event)
        event.ignore.assert_called_once()
        release.assert_not_called()

    def test_log_stamp_is_local_time_with_milliseconds(self):
        now=1766911117.625
        expected=(time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(now))
                  + ',625')
        self.assertEqual(app.log_stamp(now),expected)
        self.assertRegex(app.log_stamp(),
                         r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}$')

    def test_daily_stdout_line_has_milliseconds_and_keeps_label(self):
        state=SimpleNamespace(set_daily_status=Mock(),set_status=Mock(),
                              _note_prefixed=Mock())
        out=StringIO()
        with redirect_stdout(out):
            app.Panel.entry_note(state,'任务文本')
        self.assertRegex(out.getvalue(),
                         r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} '
                         r'每日任务 任务文本\n$')
        state.set_daily_status.assert_called_once_with('任务文本')
        state.set_status.assert_called_once_with('任务文本')
        state._note_prefixed.assert_called_once_with('日常 · ','任务文本')

    def test_ok_sp_command_protocol_is_unchanged(self):
        out=StringIO()
        with patch.object(app,'COMMAND_OUTPUT',None),redirect_stdout(out):
            app.command_log('任务已完成')
        self.assertEqual(out.getvalue(),'OK-SP · 任务已完成\n')


if __name__=='__main__':
    unittest.main()
