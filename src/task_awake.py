"""Temporary Windows keep-awake state for the duration of a running task.

The execution state is per-thread, so acquire and release must happen on the
same thread.  Only SetThreadExecutionState is used: power plans, input and
the lock screen are never touched.  Failures are reported to logging and never
stop the task.
"""
import ctypes
import logging
import threading


ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
AWAKE_FLAGS = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
RESET_FLAGS = ES_CONTINUOUS


def set_thread_execution_state(flags):
    """Call the Windows API, returning 0 on failure instead of raising."""
    try:
        return int(ctypes.windll.kernel32.SetThreadExecutionState(int(flags)))
    except Exception:
        logging.warning('无法调用 SetThreadExecutionState',exc_info=True)
        return 0


# Keep both spellings patchable in offline tests and by callers.
SetThreadExecutionState = set_thread_execution_state
_DEFAULT_SET_STATE = set_thread_execution_state


def _call_api(flags):
    if SetThreadExecutionState is not _DEFAULT_SET_STATE:
        return SetThreadExecutionState(flags)
    if set_thread_execution_state is not _DEFAULT_SET_STATE:
        return set_thread_execution_state(flags)
    return _DEFAULT_SET_STATE(flags)


class TaskAwake:
    """One thread's temporary keep-awake state.

    acquire() and release() are idempotent.  A release from a different thread
    is refused because it could not reset the owning thread's Windows state;
    the owner can still release it later on the correct thread.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._held = False
        self._retry_reset = False
        self._owner = None
        self._owner_thread = None
        self._failure_noted = False

    @property
    def active(self):
        with self._lock:
            return self._held

    def _warn_failure(self,message):
        if not self._failure_noted:
            self._failure_noted = True
            logging.warning(message)

    def acquire(self):
        current = threading.current_thread()
        thread = current.ident
        with self._lock:
            if self._held or self._retry_reset:
                if self._owner_thread is current and self._owner == thread:
                    if self._held:return True
                elif self._owner_thread is not None and not self._owner_thread.is_alive():
                    # Windows clears a thread's execution state when it exits.
                    self._held = False
                    self._retry_reset = False
                    self._owner = None
                    self._owner_thread = None
                else:
                    self._warn_failure('防熄屏状态属于其他线程，无法在本线程重复启用')
                    return False
            if self._owner is not None and self._owner != thread:
                self._warn_failure('防熄屏状态属于其他线程，无法在本线程重复启用')
                return False
            try:
                result = _call_api(AWAKE_FLAGS)
            except Exception:
                result = 0
                logging.warning('启用临时防熄屏失败',exc_info=True)
            if not result:
                self._warn_failure('启用临时防熄屏失败，任务将继续执行')
                return False
            self._held = True
            self._retry_reset = False
            self._owner = thread
            self._owner_thread = current
            self._failure_noted = False
            return True

    def release(self):
        current = threading.current_thread()
        thread = current.ident
        with self._lock:
            if not self._held and not self._retry_reset:
                return False
            if self._owner_thread is not current or self._owner != thread:
                if self._owner_thread is not None and not self._owner_thread.is_alive():
                    # The OS already reset state for the dead owner thread.
                    self._held = False
                    self._retry_reset = False
                    self._owner = None
                    self._owner_thread = None
                    return True
                self._warn_failure('防熄屏状态属于其他线程，必须由原线程恢复重置')
                return False
            try:
                result = _call_api(RESET_FLAGS)
            except Exception:
                result = 0
                logging.warning('恢复线程执行状态失败',exc_info=True)
            self._held = False
            # Retry a transient reset failure on the next idle tick, once,
            # on the same thread. A new task supersedes the pending reset.
            self._retry_reset = not result and not self._retry_reset
            if not self._retry_reset:
                self._owner = None
                self._owner_thread = None
            if not result:
                self._warn_failure('恢复线程执行状态失败，任务状态不受影响')
                return False
            self._failure_noted = False
            return True

    def update(self, active):
        if active:
            return self.acquire()
        return self.release()

    sync = update
    start = acquire
    stop = release
    reset = release

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self,kind,error,traceback):
        self.release()
        return False


_default = None
_default_lock = threading.Lock()


def default():
    global _default
    with _default_lock:
        if _default is None:
            _default = TaskAwake()
        return _default


def acquire():
    return default().acquire()


def release():
    return default().release()


def reset():
    return release()


def update(active):
    return default().update(active)


sync = update


def is_active():
    return default().active


def active():
    return is_active()
