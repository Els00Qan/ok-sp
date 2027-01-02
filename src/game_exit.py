"""Exit only the verified Silver Palace client and its matching launchers."""
from key_catalog import hotkey_vk
from pathlib import Path
import threading
from typing import NamedTuple

import psutil
import win32ts

from entry import GAME, LAUNCHER, GLOBAL_LAUNCHER, launcher_channel, launcher_entry, official, owner
from screen import w, game_identity, is_game, read_only

# Task Manager shows the UE bootstrap's FileDescription, not its file name.
BOOT='silverpalaceclient.exe'
MONITOR='silverpalacemonitorcn.exe'
HELPERS={BOOT,'launcher.exe',LAUNCHER,GLOBAL_LAUNCHER,MONITOR}
WEB='epicwebhelper.exe'
CANCELLED='已取消后续清理'
RESTARTED='游戏已重启，已保留共享进程'
# Wait ticks (0.1s each): UE clients can take >6s to flush after WM_CLOSE,
# and TerminateProcess on Windows is asynchronous during kernel/GPU teardown.
GAME_NATURAL_WAIT_TICKS=200
GAME_TERMINATE_WAIT_TICKS=50
HELPER_TERMINATE_WAIT_TICKS=30


def _proc_name(proc,default=GAME):
    info=getattr(proc,'info',None)
    if isinstance(info,dict):
        name=info.get('name')
        if isinstance(name,str) and name:return name
    try:
        name=proc.name()
        if isinstance(name,str) and name:return name
    except (psutil.Error,AttributeError):
        pass
    return default


def _session(proc):
    return win32ts.ProcessIdToSessionId(proc.pid)


def _clients(names,session):
    for proc in psutil.process_iter(['name']):
        if (proc.info['name'] or '').lower() not in names:continue
        try:
            if proc.is_running() and _session(proc)==session:yield proc
        except psutil.NoSuchProcess:
            continue
        except w.error:
            # A helper can finish between is_running and the session query.
            if proc.is_running():raise


def _launcher_root(game_root,path):
    # Prefer the installation containing this client over a stale preference.
    if game_root:
        stub=game_root.parent/'Launcher.exe'
        if official(stub):return stub.parent
    if path and official(path):return Path(launcher_entry(path)).resolve().parent
    return None


class _WebChildren:
    """Track only the two known web runtimes, even after their parents exit."""
    def __init__(self):
        self.parents={}
        self.client=[]
        self.launcher=[]

    def watch(self,proc,folder,group):
        self.parents[proc.pid]=(proc,folder/WEB,group)

    def collect(self,session):
        if not self.parents:return
        children={}
        for proc in _clients({WEB},session):
            if proc.pid in self.parents:continue
            try:
                children.setdefault(proc.ppid(),[]).append(proc)
            except psutil.Error:
                continue
        # Only inspect descendants of verified processes, in parent-first order.
        pending=list(self.parents)
        while pending:
            pid=pending.pop()
            if pid not in children:continue
            parent,expected,group=self.parents[pid]
            # Windows retains the PPID on orphans. Do not follow a reused PID.
            if not parent.is_running() and psutil.pid_exists(pid):continue
            for proc in children[pid]:
                try:
                    if proc.create_time()<parent.create_time():continue
                    if Path(proc.exe()).resolve()!=expected:continue
                except (psutil.Error,OSError):
                    continue
                self.watch(proc,expected.parent,group)
                group.append(proc)
                pending.append(proc.pid)


class ExitTargets(NamedTuple):
    game:psutil.Process
    session:int
    helpers:list
    web:_WebChildren|None=None


def snapshot(pid,path):
    game=psutil.Process(pid)
    exe=Path(game.exe()).resolve()
    if exe.name.lower()!=GAME:raise ValueError('游戏进程已变化')
    session=_session(game)
    root=exe.parents[3] if exe.parent.match('SilverPalace/Binaries/Win64') else None
    launcher=_launcher_root(root,path)
    # A manually selected version may share a folder with another channel.
    stub=launcher/'Launcher.exe' if launcher else None
    if not official(stub):stub=None
    channel=launcher_channel(stub or path) if launcher and (stub or path) else None
    allowed={channel,MONITOR} if channel==LAUNCHER else {channel}
    helpers=[]
    web=_WebChildren()
    if root:web.watch(game,root/'Engine/Binaries/Win64',web.client)
    for proc in _clients(HELPERS,session):
        try:
            binary=Path(proc.exe()).resolve()
        except psutil.NoSuchProcess:
            continue
        name=binary.name.lower()
        if name==BOOT and binary.parent==root:
            helpers.append(proc)
        elif launcher and (
                binary==stub or
                (name in allowed and
                 (binary.parent==launcher or binary.parent.parent==launcher))):
            helpers.append(proc)
            if name in ('launcher.exe',LAUNCHER,GLOBAL_LAUNCHER):
                web.watch(proc,binary.parent,web.launcher)
    web.collect(session)
    return ExitTargets(game,session,helpers,web)


def _windows(processes):
    by_pid={proc.pid:proc for proc in processes}
    handles=[]
    w.EnumWindows(lambda h,_:handles.append(h),None)
    for h in handles:
        try:
            if w.IsWindowVisible(h):
                proc=by_pid.get(owner(h)[1])
                if proc and proc.is_running():yield h
        except w.error:
            continue  # window disappeared during enumeration


def _wait(processes,ticks,cancel):
    for _ in range(ticks):
        if not any(p.is_running() for p in processes):break
        if cancel(.1):return True
    return cancel(0)


def _terminate(processes,cancel,shared_session=None):
    """Recheck each captured process, including when cancellation races shutdown."""
    failed=[]
    for proc in processes:
        if cancel(0):return CANCELLED
        try:
            if not proc.is_running():continue
            if shared_session is not None and any(_clients({GAME},shared_session)):return RESTARTED
            proc.terminate()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            name=_proc_name(proc,'关联进程')
            if name not in failed:failed.append(name)
    if failed:return '权限不足，未关闭 '+ '、'.join(failed)
    if _wait(processes,HELPER_TERMINATE_WAIT_TICKS,cancel):return CANCELLED
    if any(p.is_running() for p in processes):return '部分关联进程仍在运行'
    return ''


def _clean_web(web,session,cancel,*,shared=False):
    if not web:return ''
    web.collect(session)  # include children started while WM_CLOSE was pending
    processes=web.launcher if shared else web.client
    if not processes:return ''
    if _wait(processes,10,cancel):return CANCELLED
    guard=session if shared else None
    count=len(processes)
    result=_terminate(processes,cancel,guard)
    if result:return result
    # A browser can spawn its last renderer between our scan and its exit.
    web.collect(session)
    return _terminate(processes[count:],cancel,guard)


def cleanup(snapshot,cancel):
    """Called only once the original game window has disappeared."""
    game,session,helpers,web=ExitTargets(*snapshot)
    if _wait([game],GAME_NATURAL_WAIT_TICKS,cancel):return CANCELLED
    if game.is_running():
        if any(_windows([game])):return '游戏仍有窗口，未强制关闭'
        if cancel(0):return CANCELLED
        try:game.terminate()  # psutil checks PID reuse before termination
        except psutil.NoSuchProcess:pass
        except psutil.AccessDenied:
            return '权限不足，未关闭 '+_proc_name(game,GAME)
        if _wait([game],GAME_TERMINATE_WAIT_TICKS,cancel):return CANCELLED
        if game.is_running():return '游戏仍在退出，已保留启动器'

    # The client's browser is private even if another game uses this install.
    note=_clean_web(web,session,cancel)
    if note==CANCELLED or not helpers:return note
    if cancel(0):return CANCELLED
    if any(_clients({GAME},session)):return note or '还有其他游戏实例，已保留共享进程'
    for h in _windows(helpers):
        if cancel(0):return CANCELLED
        try:w.PostMessage(h,0x0010,0,0)
        except w.error:
            if w.IsWindow(h):raise
    if _wait(helpers,20,cancel):return CANCELLED
    if any(_clients({GAME},session)):return note or RESTARTED
    # Closing the launcher window can leave both tray and monitor alive.
    failure=_terminate(helpers,cancel,session)
    if failure in (CANCELLED,RESTARTED):return failure
    remaining=_clean_web(web,session,cancel,shared=True)
    return note or failure or remaining


def close_client(h,identity,expected,path,cancel,progress):
    """Return an empty string only after the client and its helpers have exited."""
    def same_window():
        return (is_game(h) and owner(h)==identity and not read_only(h)
                and (not expected or game_identity(h)==expected))
    try:
        for _ in range(30):
            if cancel(.1):return '已取消退出'
        if not same_window():return '游戏窗口变化或权限不足，未退出'
        targets=snapshot(identity[1],path)
        if not targets[0].is_running() or not same_window():return '游戏窗口变化，未退出'
        if cancel(0):return '已取消退出'
        w.PostMessage(h,0x0010,0,0)  # WM_CLOSE, never take focus
        for _ in range(120):
            if cancel(.1):return CANCELLED
            try:
                if w.IsWindow(h) and owner(h)==identity:continue
            except w.error:
                if w.IsWindow(h):continue  # handle may have vanished during owner()
            progress('游戏窗口已关闭 · 正在清理游戏与官方启动器进程')
            return cleanup(targets,cancel)
    except Exception as exc:
        # The task already finished. A shutdown error cannot authorize replay.
        return '退出未完成（'+type(exc).__name__+'）'
    return '需要手动确认退出游戏'


class ManagedExit(threading.Thread):
    """Keep the Qt loop and child-session heartbeats alive during shutdown."""
    def __init__(self,identity,launcher):
        super().__init__(name='SP-managed-exit',daemon=True)
        self.identity=identity
        self.launcher=launcher
        self.stop=threading.Event()
        self.result='退出未完成'

    def run(self):
        from actions import down
        def cancel(delay):
            return self.stop.wait(delay) or down(hotkey_vk())
        self.result=close_client(self.identity[0],self.identity[:2],self.identity,
                                 self.launcher,cancel,lambda _:None)
