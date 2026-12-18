"""Error recovery waits five seconds and continues; explicit stops do not."""
import threading
import unittest
from unittest import TestCase
from unittest.mock import patch

import resilience


class RetryPolicy(TestCase):
    def test_ordinary_errors_retry_after_five_seconds(self):
        calls=[]; notes=[]; waits=[]
        class Stop:
            def is_set(self):return False
            def wait(self,seconds):
                waits.append(seconds); return False
        def task():
            calls.append(1)
            if len(calls)<3:raise RuntimeError('画面暂时没有刷新')
            return 'done'
        with patch('resilience.logging.exception'):
            result=resilience.run_with_retry(task,stop=Stop(),label='助手',
                                             notify=notes.append,
                                             on_retry=lambda:notes.append('继续'))
        self.assertEqual(result,'done')
        self.assertEqual(len(calls),3)
        self.assertEqual(waits,[5.0,5.0])
        self.assertTrue(any('5 秒后自动继续' in text for text in notes))
        self.assertEqual(notes[-1],'继续')

    def test_explicit_stop_is_not_retried(self):
        class AbortRequested(Exception):pass
        calls=[]
        def task():
            calls.append(1); raise AbortRequested('已停止红藤秘弈')
        with self.assertRaises(AbortRequested):
            resilience.run_with_retry(task,stop=threading.Event())
        self.assertEqual(calls,[1])
        self.assertFalse(resilience.should_retry(AbortRequested('事务已停止')))
        self.assertTrue(resilience.should_retry(AbortRequested('后台点击暂停 · 选牌状态变化')))

    def test_stop_event_cancels_the_wait(self):
        stop=threading.Event(); calls=[]
        def task():
            calls.append(1); stop.set(); raise RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            resilience.run_with_retry(task,stop=stop)
        self.assertEqual(calls,[1])

    def test_stop_during_wait_stops_retry(self):
        class Stop:
            def __init__(self):self.set=False
            def is_set(self):return self.set
            def wait(self,seconds):self.set=True; return True
        stop=Stop(); calls=[]
        def task():
            calls.append(1); raise RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            resilience.run_with_retry(task,stop=stop)
        self.assertEqual(calls,[1])


class EntryRetry(TestCase):
    def test_entry_run_retries_the_task_then_finishes(self):
        from entry import Entry
        class Flaky(Entry):
            def __init__(self):
                super().__init__(); self.calls=0
            def loop(self,path,folder):
                self.calls+=1
                if self.calls==1:raise RuntimeError('临时识别失败')
                return 'OK'
        task=Flaky(); finished=[]; progress=[]; waits=[]
        task.finished.connect(finished.append)
        task.progress.connect(progress.append)
        with patch('entry.pythoncom.CoInitialize'),patch('entry.pythoncom.CoUninitialize'), \
             patch('entry.resilience.wait_for_retry',
                   side_effect=lambda stop,delay:(waits.append(delay) or True)):
            task.run('',None)
        self.assertEqual(task.calls,2)
        self.assertEqual(waits,[5.0])
        self.assertEqual(finished,['OK'])
        self.assertTrue(any('5 秒后自动继续' in text for text in progress))


if __name__=='__main__':unittest.main()
