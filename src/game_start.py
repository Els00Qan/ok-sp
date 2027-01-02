"""Coordinate launch and window sizing without starting a queue prematurely."""
from key_catalog import hotkey_name
import logging

import screen
from game_window import WindowGuard


def running_only(panel):
    """Read the session preference on the UI thread, before constructing a job."""
    option=getattr(panel,'running_game_only',None)
    return option is not None and option.isChecked() is True


def missing_client(panel):
    # A client with no window yet is still a valid candidate. Entry must
    # verify its identity, ownership, channel and readiness before any input.
    return running_only(panel) and not (screen.locate() or screen.game_pids())


def _owns_window(panel):
    # Capture runs on worker threads, so this may only inspect plain state.
    if panel.child_mode:return False
    if panel.executor:return bool(getattr(panel,'_prepared_task',None))
    return not getattr(panel,'managed_task',False) or bool(panel.suite.running or panel._game_boot)


def install(panel):
    if panel.config_check or panel.config_warning:return
    guard=WindowGuard(panel.worker.event.emit,panel.auto_resize_game.isChecked(),
                      active=lambda:_owns_window(panel))
    panel.window_guard=screen.Capture.window_guard=guard
    panel.auto_resize_game.checkedChanged.connect(lambda checked:setattr(guard,'enabled',checked))


def check_window(panel,h):
    guard=panel.window_guard
    if not (guard and guard.enabled and h and _owns_window(panel)):return
    # A one-shot child owns the CLI size from request parsing, before the
    # launcher and queue are running. Its process exits with that request.
    if guard.requested and not (panel.executor or panel.suite.running or panel._game_boot):
        guard.requested=''
    try:
        if not screen.w.IsIconic(h):
            _,_,width,height=screen.w.GetClientRect(h)
            guard(h,width,height)
    except screen.w.error:
        pass  # the window closed between enumeration and sizing


def defer(p,callback=None,*,cli=None,window_only=False):
    """True if the request was stopped or deferred. Never navigate a warm client."""
    if getattr(p,'_game_boot',None):return True
    if (not getattr(p,'window_guard',None) or p.child_mode or p.executor or
            p.suite.running or p.suite.busy() or p.config_warning):return False
    only=callback is None
    existing=running_only(p)
    if only and existing:return False
    if missing_client(p):
        from entry import RUNNING_REQUIRED
        if cli is not None:p.suite.command_result=RUNNING_REQUIRED
        p.set_status(RUNNING_REQUIRED)
        p.note(RUNNING_REQUIRED)
        return True
    if not (p.launch_on_open if only else p.auto_start_game).isChecked():return False
    if screen.locate():return False
    if not existing and (not p.launcher_setup_done or not (p.launcher_path or p.launcher_candidate or screen.game_pids())):
        if not only:p.note('自动启动需要先在「设置 → 游戏启动器」确认官方启动器位置')
        return False
    from child_game import _GameEntry
    disabled=[item for item in (*p.shared_controls(),p.brew,p.vine_go,p.vine_tip,*p.vine_options)
              if item.isEnabled()]

    def finish(reason=''):
        if p._game_boot is not job:return
        p._game_boot=None
        p.entering=False
        for item in disabled:item.setEnabled(True)
        p.refresh_power()
        if reason:
            if cli is not None:p.suite.command_result=reason
            p.set_status(reason)
            p.note(reason)
        elif only:
            p.set_status('游戏窗口已就绪')
            p.note('游戏窗口已就绪')
        else:
            # Re-enter through the original task, including its budget,
            # pending-journal and account checks. Never start on a late signal.
            callback()

    job=_GameEntry(p,finish,finish,child=False,window_only=(only or window_only))
    p._game_boot=job
    p.entering=True
    for item in disabled:item.setEnabled(False)
    status='正在等待已有游戏窗口' if existing else f'正在启动白银之城，{hotkey_name()} 停止'
    p.set_status(status)
    p.note(status)
    p.refresh_power()
    try:job.start(p.launcher_path or p.launcher_candidate,None)
    except Exception:
        logging.exception('启动游戏失败')
        finish('启动游戏失败，请核对官方启动器位置和窗口权限')
    return True


def cancel(p,*,closing=False):
    job=getattr(p,'_game_boot',None)
    if not job:return False
    job.stop.set()
    if closing:
        p._game_boot=None
        if job.thread:job.thread.join(2)
    return True


def before_queue(suite,cli,spend):
    p=suite.p
    if not getattr(p,'window_guard',None):return False
    p.window_guard.requested=getattr(cli,'resolution',None) or ''
    first=cli.task if cli and cli.task!='queue' else next(iter(suite.j.order),'')
    if not first or first=='daily':return False
    # The scheduler restores manual controls while the launcher is busy.
    # Keep the validated frozen choices for this callback, including old
    # timers whose original empty snapshot grants no claim permissions.
    plans=getattr(suite,'plans',None)
    timed=plans.temporary() if not cli and plans and plans.before_timed is not None else None
    def ready():
        if cli:suite.command(cli)
        elif timed is not None:suite.start_timed(timed)
        elif not suite.start(spend=spend):p.note('游戏已启动，请检查任务队列')
    return defer(p,ready,cli=cli)
