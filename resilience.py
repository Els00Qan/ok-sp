"""Shared retry-after-error policy for OK-SP automation loops.

Ordinary runtime errors are reported, then the task continues after five
seconds. Intentional stops (F8 / stop Event / explicit cancel) are never
retried; callers decide what message to emit for them.
"""
import logging
import time

RETRY_DELAY=5.0
RETRY_HINT='5 秒后自动继续'


def should_retry(exc,stop=None):
    if isinstance(exc,(KeyboardInterrupt,SystemExit)):return False
    if stop is not None:
        try:
            if stop.is_set():return False
        except Exception:pass
    if type(exc).__name__=='AbortRequested':
        text=str(exc)
        # Explicit stop signals are final. Bridge click-pause / focus / input
        # aborts are runtime hiccups and should be retried after the delay.
        if any(word in text for word in ('已停止','事务已停止','F8','用户取消','已取消','停止任务')):
            return False
    return True


def retry_message(exc,label='任务',delay=RETRY_DELAY):
    text=str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return f'{label}出错 · {text[:90]} · {delay:g} 秒后自动继续'


def wait_for_retry(stop,delay=RETRY_DELAY):
    """Wait before another attempt; False means a stop was requested."""
    if stop is None:
        time.sleep(delay)
        return True
    return not stop.wait(delay)


def run_with_retry(task,*,stop=None,label='任务',delay=RETRY_DELAY,notify=None,on_retry=None):
    """Run task() until it returns normally.

    On a retryable exception notify the user, wait `delay` seconds (interruptible
    by stop) and run the task again. Non-retryable errors and a stop request are
    re-raised to the caller so intentional cancellation stays immediate.
    """
    while True:
        try:
            return task()
        except BaseException as exc:
            if not should_retry(exc,stop):raise
            logging.exception('%s出错，%.0f 秒后自动继续',label,delay)
            if notify:notify(retry_message(exc,label,delay))
            if not wait_for_retry(stop,delay):raise
            if on_retry:on_retry()
