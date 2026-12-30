"""User-initiated combat recording. Only poll the foreground game's three
combat buttons, and only after two consecutive validated battle observations.
No hooks, desktop images, input dispatch or persistence in this module.
"""
from key_catalog import hotkey_vk
from bisect import insort_right
from dataclasses import dataclass
from threading import Event, Thread
import time

from combo_engine import MAX_ARG
from silver_match import valid_party

MAX_WAIT=30.
MAX_RECORD=120.
MAX_AGE=.25
LOST_LIMIT=1.5


@dataclass(frozen=True)
class Observation:
    stamp:float
    slot:int|None=None
    roster:tuple=()
    actor:str|None=None


class Take:
    """Pure action edge handling. Never turn a partial keypress into a tap."""
    def __init__(self):
        self.team=()
        self.slot=self.opener=None
        self.started=None
        self.events=[]
        self.discarded=0
        self._pending={}
        self._previous=None
        self._last=None
        self._candidate=None
        self._confirmed=False
        self._good_at=None
        self.reason=''

    def _release(self):
        self.discarded+=len(self._pending)
        self._pending.clear()
        self._previous=None

    def stop(self,reason):
        if not self.reason:self.reason=reason
        self._release()
        self._confirmed=False

    def _append(self,seconds,name,value):
        # A hold is observed on release, possibly after later taps. Keep
        # equal start times stable and validate the full take at preview.
        event=(round(seconds,3),name,value)
        if self.events and self.events[-1][0]>event[0]:
            insort_right(self.events,event,key=lambda row:row[0])
        else:
            self.events.append(event)

    def observe(self,view,now):
        if self.reason:return False
        if self.started is not None:
            if now-self.started>=MAX_RECORD:self.stop('录制时间已到')
            elif now-self._good_at>LOST_LIMIT:self.stop('已离开战斗画面或无法确认角色')
            if self.reason:return False
        if view is None or not 0<=now-view.stamp<=MAX_AGE:
            self._release()
            self._confirmed=False
            self._candidate=None
            return False
        if self._last is not None and view.stamp<=self._last:
            return view.stamp==self._last and self._confirmed
        if self._last is not None and view.stamp-self._last>MAX_AGE:
            self._release()
            self._confirmed=False
            self._candidate=None
        self._last=view.stamp
        roster=tuple(view.roster or ())
        if roster and not valid_party(roster):
            # A contradictory lineup cannot borrow a previously confirmed
            # team, even if the active portrait alone still matches.
            self._release()
            self._candidate=None
            self._confirmed=False
            return False
        if self.team and roster and roster!=self.team:
            self.stop('编队已变化，录制结束')
            return False
        party=self.team or roster
        slot=view.slot
        if (not party or type(slot)!=int or not 1<=slot<=4 or view.actor!=party[slot-1]):
            self._release()
            self._candidate=None
            self._confirmed=False
            return False
        if self._candidate!=(party,slot):
            self._release()
            self._candidate=(party,slot)
            self._confirmed=False
            return False
        self._confirmed=True
        self._good_at=now
        if not self.team:
            self.team=party
            self.started=now
            self.opener=slot
        elif slot!=self.slot:
            self._append(now-self.started,'switch',slot)
        self.slot=slot
        return not self.reason

    def buttons(self,now,held):
        if not self._confirmed or self.reason:return
        held=set(held).intersection(('attack','E','Q'))
        # Ignore keys already held at focus acquisition or through a cut.
        if self._previous is not None:
            for key in sorted(held-self._previous):self._pending[key]=now
            for key in sorted(self._previous-held):
                start=self._pending.pop(key,None)
                if start is None:continue
                duration=round(now-start,3)
                limit=MAX_ARG[{'E':'holdE','Q':'Q','attack':'l_hold'}[key]]
                if not 0<duration<=limit:
                    self.discarded+=1
                    continue
                self._append(start-self.started,key,duration)
                if self.reason:break
        self._previous=held


def _frame_reader(window,identity,stop,publish):
    """Run blocking frame acquisition off the GUI thread. Publish no pixels."""
    import screen
    from combat import active
    from rotation_trial import active_slot,read_team,read_portrait
    from viewport import game_frame,task_frame

    def valid(h):
        return (not stop.is_set() and h==window and screen.w.GetForegroundWindow()==h
                and not screen.w.IsIconic(h) and screen.game_identity(h)==identity)
    cap=screen.Capture(validator=valid,health=screen.CaptureHealth())
    try:
        while valid(window):
            start=time.monotonic()
            try:
                frame=task_frame(game_frame(cap.grab(window)))
                stamp=time.monotonic()
                view=Observation(stamp)
                if active(frame):
                    slot=active_slot(frame)
                    if slot:
                        team=read_team(frame)
                        actor=team[slot-1] if team else read_portrait(frame,slot)
                        view=Observation(stamp,slot,team or (),actor)
                if not valid(window):break
                publish(view)
            except (screen.CaptureUnavailable,screen.StaleFrame,ValueError):
                publish(Observation(time.monotonic()))
            if stop.wait(max(.015,.075-(time.monotonic()-start))):break
    finally:
        cap.close()


class LiveRecording:
    """The recording dialog drives poll() only after its Start button."""
    def __init__(self,window,identity):
        self.window=window
        self.identity=identity
        self.armed_at=time.monotonic()
        self.take=Take()
        self.stop_event=Event()
        self.view=None
        self.thread=None

    @classmethod
    def arm(cls):
        import screen
        h=screen.locate()
        identity=screen.game_identity(h) if h else None
        if not identity:raise ValueError('请先打开唯一的白银之城游戏窗口')
        return cls(h,identity)

    def _focused(self):
        import screen
        try:
            return (screen.w.GetForegroundWindow()==self.window and not screen.w.IsIconic(self.window)
                    and screen.win32process.GetWindowThreadProcessId(self.window)[1]==self.identity[1])
        except (screen.w.error,OSError):return False

    def _read(self):
        def publish(view):
            if not self.stop_event.is_set():self.view=view
        try:
            _frame_reader(self.window,self.identity,self.stop_event,publish)
        except Exception:
            self.stop_event.set()

    def close(self,reason='已停止录制'):
        self.stop_event.set()
        self.take.stop(reason)
        self.view=None

    def poll(self):
        import actions
        now=time.monotonic()
        if self.take.reason:return
        if self.take.started is None and now-self.armed_at>=MAX_WAIT:
            return self.close('未及时确认前台战斗画面和四人编队')
        if not self._focused():
            if self.thread:self.close('已切出游戏，录制结束')
            return
        if self.thread is None:
            self.thread=Thread(target=self._read,daemon=True,name='axis-preview')
            self.thread.start()
        if self.stop_event.is_set() or not self.thread.is_alive():
            return self.close('游戏窗口或采集状态已变化，录制结束')
        if actions.down(hotkey_vk()):return self.close('已停止录制')
        ready=self.take.observe(self.view,now)
        if ready and self._focused():
            keys=(('E',actions.VIRTUAL['trial_E']),('Q',actions.VIRTUAL['trial_Q']),('attack',1))
            held={name for name,key in keys if actions.down(key)}
            if not self._focused():return self.close('已切出游戏，录制结束')
            self.take.buttons(now,held)
        if self.take.reason:self.close(self.take.reason)
