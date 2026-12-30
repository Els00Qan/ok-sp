"""Capture Silver Palace with the ok-script backends installed by PyAppify."""
import ctypes as c
import os
import re
import sys
import threading
import time,logging
import importlib.metadata
from types import SimpleNamespace

u = c.windll.user32
u.SetProcessDpiAwarenessContext(c.c_void_p(-4))
import cv2
import numpy as np
import win32gui as w
import win32process
import win32ts
import pywintypes
import win32api, win32con, win32security
import psutil
from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
from ok.device.capture_methods.windows_graphics_hdr import WindowsGraphicsCaptureHDRMethod
from ok.device.capture_methods import bitblt

class CaptureUnavailable(RuntimeError):
    """All capture methods failed on this request."""


class StaleFrame(RuntimeError):
    """No safe new frame. Keep the session open, withhold actions."""


# Desktop window capture through GraphicsCaptureItemInterop needs Windows 10
# 1903 (build 18362) or newer.  On 1809 the WinRT type exists but activation
# and interop fail with E_NOINTERFACE, so retrying WGC can never recover.
WGC_MIN_BUILD=18362


def wgc_supported():
    try:return sys.getwindowsversion().build>=WGC_MIN_BUILD
    except Exception:return True


class CaptureHealth:
    """Operational capture health; never stores pixels or window text."""
    def __init__(self):
        self._lock=threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self.session=0
            self.opens=0
            self.reconnects=0
            self.backend=''
            self.preferred=''
            self.hwnd=0
            self.width=0
            self.height=0
            self.dpi=0
            self.frames=0
            self.changes=0
            self.static_frames=0
            self.last_success=0.
            self.last_change=0.
            self.last_frame_at=0.
            self.opened_at=0.
            self.last_session_ms=0.
            self.intervals=[]
            self.failures={}
            self.rejected={}
            self.events=[]

    def _event(self,kind,detail=''):
        self.events.append({'time':time.strftime('%H:%M:%S'),'kind':kind,'detail':str(detail)[:240]})
        if len(self.events)>50:del self.events[:-50]

    def target(self,h,width,height,preferred):
        try:dpi=int(u.GetDpiForWindow(h))
        except Exception:dpi=0
        with self._lock:
            self.hwnd=int(h or 0)
            self.width=int(width)
            self.height=int(height)
            self.preferred=str(preferred)
            self.dpi=dpi

    def opened(self,name):
        with self._lock:
            if self.session:self.reconnects+=1
            self.session+=1
            self.opens+=1
            self.backend=name
            self.opened_at=time.monotonic()
            self._event('open',name)

    def closed(self):
        with self._lock:
            if self.backend:
                if self.opened_at:
                    self.last_session_ms=round((time.monotonic()-self.opened_at)*1000,1)
                    self.opened_at=0.
                self._event('close',f'{self.backend} · {self.last_session_ms} ms')

    def note_stale(self,detail):
        with self._lock:
            self.rejected['stale']=self.rejected.get('stale',0)+1
            self._event('stale',detail)

    def reject(self,kind):
        with self._lock:
            self.rejected[kind]=self.rejected.get(kind,0)+1

    def failed(self,name,reason):
        with self._lock:
            self.failures[name]=self.failures.get(name,0)+1
            self._event('backend_fail',name+' · '+str(reason))

    def note_frame(self,now,changed):
        with self._lock:
            if self.last_frame_at:
                self.intervals.append(max(0.,now-self.last_frame_at))
                if len(self.intervals)>200:del self.intervals[:-200]
            self.last_frame_at=now
            self.frames+=1
            self.last_success=now
            if changed:
                self.changes+=1
                self.last_change=now
            else:
                self.static_frames+=1

    def snapshot(self,now=None):
        now=time.monotonic() if now is None else now
        with self._lock:
            def age(value):return round(max(0.,now-value),2) if value else None
            def percentile(values,p):
                if not values:return 0.
                ordered=sorted(values)
                return round(ordered[min(len(ordered)-1,max(0,int(len(ordered)*p+.999)-1))]*1000,1)
            try:ok_script=importlib.metadata.version('ok-script')
            except Exception:ok_script='unknown'
            return {'session':self.session,'opens':self.opens,'reconnects':self.reconnects,
                    'backend':self.backend,'preferred':self.preferred,'ok_script':ok_script,
                    'window':{'hwnd':self.hwnd,'width':self.width,'height':self.height,'dpi':self.dpi},
                    'frames':self.frames,'changed_frames':self.changes,'static_frames':self.static_frames,
                    'last_success_age_s':age(self.last_success),
                    'last_change_age_s':age(self.last_change),
                    'last_session_ms':self.last_session_ms,
                    'frame_interval_ms':{'p50':percentile(self.intervals,50),
                                         'p95':percentile(self.intervals,95),
                                         'max':percentile(self.intervals,100)},
                    'failures':dict(self.failures),'rejected':dict(self.rejected),
                    'events':list(self.events)}


CAPTURE_HEALTH=CaptureHealth()


_UID_PREVIEW=(0,337,139,360)  # left, top, right, bottom on the 640x360 preview
_UID_LABEL='UID 已隐藏'


def _preview_font(size):
    from PIL import ImageFont
    windir=os.environ.get('WINDIR',r'C:\Windows')
    for name in ('msyh.ttc','msyhbd.ttc','simhei.ttf','simsun.ttc'):
        try:
            return ImageFont.truetype(os.path.join(windir,'Fonts',name),size)
        except OSError:
            continue
    return ImageFont.load_default()


def redact_preview_uid(pic):
    """Pixelate the UID strip on a preview copy and mark it as hidden.

    This is intentionally limited to the 640x360 preview: recognition uses the
    untouched raw/task frames, so the redaction cannot change what OK-SP sees.
    """
    if pic is None or getattr(pic,'size',0)==0:return pic
    h,w=pic.shape[:2]
    if h<=0 or w<=0:return pic
    left=round(_UID_PREVIEW[2]*w/640)
    top=round(_UID_PREVIEW[1]*h/360)
    if left<=0 or top>=h:return pic
    left=min(left,w)
    block=max(4,min(10,round(w/80)))
    strip=pic[top:h,:left]
    small=cv2.resize(strip,(max(1,left//block),max(1,(h-top)//block)),
                     interpolation=cv2.INTER_AREA)
    pic[top:h,:left]=cv2.resize(small,(left,h-top),interpolation=cv2.INTER_NEAREST)
    try:
        from PIL import Image,ImageDraw
        font=_preview_font(max(9,round(12*w/640)))
        rgb=Image.fromarray(np.ascontiguousarray(pic[:,:,::-1])).convert('RGBA')
        draw=ImageDraw.Draw(rgb)
        box=draw.textbbox((0,0),_UID_LABEL,font=font)
        tw,th=box[2]-box[0],box[3]-box[1]
        pad_x=max(4,round(5*w/640)); pad_y=max(2,round(3*h/360))
        bw,bh=tw+pad_x*2,th+pad_y*2
        bx=max(2,round(4*w/640)); by=max(top+1,h-bh-1)
        if by+bh>h:by=h-bh
        draw.rounded_rectangle((bx,by,bx+bw-1,by+bh-1),radius=4,fill=(24,27,33,235))
        draw.text((bx+pad_x-box[0],by+pad_y-box[1]),_UID_LABEL,font=font,
                  fill=(232,237,242,255))
        pic[:]=np.asarray(rgb.convert('RGB'))[:,:,::-1]
    except Exception:
        # Pillow/font unavailable: keep the mosaic and use an ASCII label.
        try:
            cv2.putText(pic,'UID hidden',(4,max(top+10,h-5)),cv2.FONT_HERSHEY_SIMPLEX,
                        .35,(232,237,242),1,cv2.LINE_AA)
        except Exception:
            pass
    return pic


class WindowGDI:
    """Only render the requested HWND into our bitmap. Never read desktop pixels."""
    def __init__(self,window):
        self.window=window
        self.ctx=bitblt.BitBltCaptureMethod(window)
        self.validated=False

    def frame(self):
        import win32ui
        ctx=self.ctx
        h=self.window.hwnd
        width,height=self.window.width,self.window.height
        if not ctx.window_dc:
            ctx.last_hwnd=h
            ctx.window_dc=w.GetWindowDC(h)
            ctx.dc_object=win32ui.CreateDCFromHandle(ctx.window_dc)
            ctx.compatible_dc=ctx.dc_object.CreateCompatibleDC()
            ctx.bitmap=win32ui.CreateBitmap()
            ctx.bitmap.CreateCompatibleBitmap(ctx.dc_object,width,height)
            ctx.compatible_dc.SelectObject(ctx.bitmap)
        if not u.PrintWindow(h,ctx.compatible_dc.GetSafeHdc(),3):
            return None
        return np.frombuffer(ctx.bitmap.GetBitmapBits(True),dtype=np.uint8).reshape(height,width,4)

    def get_frame_for_probe(self,timeout):
        first=self.frame()
        if first is None or self.validated:return first
        for _ in range(3):
            time.sleep(.085)
            new=self.frame()
            if new is not None and np.any(first[::16,::16,:3]!=new[::16,::16,:3]):
                self.validated=True
                return new
        # Static menus and tables are valid captures. Requiring a pixel change
        # discarded the user's RenderFull backend whenever the scene paused.
        if (first.shape[:2]==(self.window.height,self.window.width)
                and np.max(first[::16,::16,:3])>=3):
            self.validated=True
            return first
        return None

    def close(self):
        self.ctx.close()

_binding=None

def bind_game(identity):
    global _binding
    _binding=identity

def binding():
    return _binding

GAME='silverpalaceclient-win64-shipping.exe'
GAME_TITLE=re.compile(r'(?:Silver\s*Palace|白银之城)(?:\s*Global)?(?:[\s(\[（【:：_–—-].*)?',re.I)


def _window_issue(h,*,include_minimized=False):
    if not w.IsWindowVisible(h):return '窗口尚未显示'
    if not include_minimized and w.IsIconic(h):return '窗口已最小化，请还原游戏'
    if w.GetClassName(h)!='UnrealWindow':return '窗口类不匹配，等待 UnrealWindow'
    if not GAME_TITLE.fullmatch(w.GetWindowText(h).strip()):return '游戏窗口标题不匹配，请反馈窗口标题'
    return ''


def _session_issue(pid):
    """A saved HWND can outlive a desktop. Never fall through to another session."""
    try:
        if win32ts.ProcessIdToSessionId(pid)!=win32ts.ProcessIdToSessionId(os.getpid()):
            return '目标窗口不在当前 Windows 会话，请在游戏所在桌面重新绑定'
    except (pywintypes.error,OSError,psutil.Error):
        return '无法核实游戏窗口所在的 Windows 会话，请检查权限或重新绑定'
    return ''


def game_identity(h,*,include_minimized=False):
    try:
        if _window_issue(h,include_minimized=include_minimized):return None
        pid=win32process.GetWindowThreadProcessId(h)[1]
        process=psutil.Process(pid)
        if process.name().lower()==GAME and not _session_issue(pid):return h,pid,process.create_time()
    except (psutil.Error,w.error,OSError):
        return None


def session_processes(names):
    # psutil spans Windows sessions, whereas the game windows and input do not.
    session=win32ts.ProcessIdToSessionId(os.getpid())
    for proc in psutil.process_iter(['name']):
        if (proc.info.get('name') or '').lower() not in names:continue
        try:
            if win32ts.ProcessIdToSessionId(proc.pid)==session:yield proc
        except (pywintypes.error,OSError,psutil.NoSuchProcess):
            continue


def game_pids():
    return {p.pid for p in session_processes((GAME,))}


def game_window_issue(pids=None):
    """Only diagnose known game PIDs on demand. Never include raw desktop titles."""
    try:
        if pids is None:pids=game_pids()
        if _binding is not None:
            h,pid,_=_binding
            if pid not in pids or not w.IsWindow(h) or win32process.GetWindowThreadProcessId(h)[1]!=pid:
                return '绑定窗口已关闭，请重新绑定'
            issue=_session_issue(pid) or _window_issue(h)
            if issue:return issue
            return '' if game_identity(h)==_binding else '绑定的进程已变化，请重新绑定'
        if not pids:return '未发现游戏进程'
        handles=[]
        w.EnumWindows(lambda h,_:handles.append(h),None)
        matches=0
        reasons={}
        for h in handles:
            try:
                pid=win32process.GetWindowThreadProcessId(h)[1]
                if pid not in pids:continue
                reason=_session_issue(pid) or _window_issue(h)
                if not reason:
                    matches+=1
                else:
                    priority=(w.GetClassName(h)=='UnrealWindow',bool(w.IsWindowVisible(h)))
                    reasons[priority]=reason
            except w.error:
                continue
        if matches>1:return '多个游戏窗口，请在子会话绑定目标窗口或只保留一个'
        if matches:return '无法核实游戏进程，请检查权限或重试'
        if reasons:return reasons[max(reasons)]
        return '游戏进程已启动，等待窗口出现'
    except (psutil.Error,w.error,OSError):
        return '无法检查游戏窗口，请核对运行权限'


def is_game(h,*,return_identity=False):
    """Optionally return the exact matching session in the same window check."""
    identity=game_identity(h)
    if _binding is not None and identity!=_binding:identity=None
    return identity if return_identity else identity is not None

def game_windows():
    handles=[]
    w.EnumWindows(lambda h,_:handles.append(h),None)
    return [(h,identity) for h in handles if (identity:=game_identity(h))]

def locate():
    if _binding is not None:return _binding[0] if is_game(_binding[0]) else 0
    hits = []
    w.EnumWindows(lambda h, _: hits.append(h) if is_game(h) else None, None)
    return hits[0] if len(hits) == 1 else 0


def audio_target(h=0):
    """Include minimized games for sound only. Never guess between two clients."""
    if _binding is not None:
        identity=game_identity(_binding[0],include_minimized=True)
        return identity if identity==_binding else None
    if h:return game_identity(h,include_minimized=True)
    handles=[]
    w.EnumWindows(lambda hwnd,_:handles.append(hwnd),None)
    hits=[target for hwnd in handles if (target:=game_identity(hwnd,include_minimized=True))]
    return hits[0] if len(hits)==1 else None

def elevated(pid):
    proc=win32api.OpenProcess(0x1000,False,pid)
    try:
        token=win32security.OpenProcessToken(proc,win32con.TOKEN_QUERY)
        try:
            return bool(win32security.GetTokenInformation(token,win32security.TokenElevation))
        finally:
            token.Close()
    finally:
        proc.Close()

def read_only(h):
    try:
        return bool(h and not elevated(win32api.GetCurrentProcessId()) and
                    elevated(win32process.GetWindowThreadProcessId(h)[1]))
    except Exception as exc:
        # An unknown privilege state is not permission to send input. Fail
        # closed so an elevated game stays read-only until access can be checked.
        logging.warning("权限查询失败，按只读处理: %s",type(exc).__name__)
        return True

class Capture:
    preferred='WGC'
    window_guard=None
    fallback_notice_interval=30.
    backends=(('WGC',WindowsGraphicsCaptureMethod),('WGC HDR',WindowsGraphicsCaptureHDRMethod),
              ('窗口 RenderFull',WindowGDI))
    def __init__(self, validator=None, health=None, sticky_fallback=False):
        from diagnostics import MemorySpan
        self.resources=MemorySpan('capture')
        self.validator=validator
        self.health=health or CAPTURE_HEALTH
        self.sticky_fallback=sticky_fallback
        self.failures={}
        self.backoff={}
        self.cam = self.sig = None
        self.method=''
        self.prev=None
        self.changed=0
        self.retry_after=0
        self.waiting_for_frame=False
        self._wgc_os_noted=False
        self._fallback_noticed_at=-float('inf')

    def close(self):
        if self.cam:
            self.cam.close()
            self.health.closed()
        self.cam = self.sig = self.prev = None
        self.waiting_for_frame=False
        self.method=''
        self.resources.close()

    def _fail_backend(self,name):
        tries=self.failures.get(name,0)+1
        self.failures[name]=tries
        self.backoff[name]=time.monotonic()+min(60.,2.**(tries-1))

    def defense_probe(self, h):
        """Bind a short read to the open WGC session. Never select a backend here."""
        backend, sig = self.cam, self.sig
        if (backend is None or self.method not in ('WGC','WGC HDR') or not sig
                or sig[0] != h or self.prev is None or self.validator is not None):
            return None

        def sample():
            # The backend serializes probe requests with lifecycle changes.
            # Only read from the captured instance. Do not modify health,
            # retry timers or the ordinary stream's last accepted frame.
            if self.cam is not backend or self.sig != sig:
                return None
            frame = backend.get_frame_for_probe(.024)
            _, width, height, pid = sig
            if (self.cam is not backend or self.sig != sig or frame is None
                    or frame.ndim != 3 or frame.shape[2] not in (3, 4)
                    or frame.shape[:2] != (height, width) or frame.dtype != np.uint8
                    or w.GetClientRect(h)[2:] != (width, height)
                    or win32process.GetWindowThreadProcessId(h)[1] != pid or not is_game(h)):
                return None
            thumb = frame[::13,::13,:3]
            if np.max(thumb)<3 or np.array_equal(thumb,self.prev):
                return None
            # Never retain a backend-owned buffer across a new capture.
            return (cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR) if frame.shape[2] == 4
                    else frame[:,:,:3].copy())
        return sample

    def grab(self, h):
        valid=self.validator or is_game
        if not valid(h):
            raise RuntimeError("未找到可见的白银之城窗口")
        _, _, width, height = w.GetClientRect(h)
        guard=type(self).window_guard
        if not self.validator and guard and guard(h,width,height):
            self.close()
            raise StaleFrame('正在调整游戏窗口，等待新画面')
        sig = h, width, height, win32process.GetWindowThreadProcessId(h)[1]
        preference=self.preferred if not self.validator else 'WGC'
        self.health.target(h,width,height,preference)
        # A healthy RenderFull fallback must not be torn down mid-hand
        # just to probe WGC again. A changed target gets a clean selection.
        keep_fallback=(self.sticky_fallback and self.method=='窗口 RenderFull'
                       and preference.startswith('WGC'))
        if self.sig!=sig or getattr(self,'requested',None)!=preference:
            if self.sticky_fallback and self.sig is not None:
                self.failures.clear()
                self.backoff.clear()
            self.close()
        elif self.method!=preference and not keep_fallback and time.monotonic()>self.retry_after:
            self.close()
        self.requested=preference
        choices=sorted(self.backends,key=lambda pair:pair[0]!=preference)
        if self.cam:
            choices.sort(key=lambda pair:pair[0]!=self.method)
        if not wgc_supported():
            skipped=[name for name,_ in choices if name.startswith('WGC')]
            choices=[pair for pair in choices if not pair[0].startswith('WGC')]
            if skipped and not self._wgc_os_noted:
                self._wgc_os_noted=True
                try:build=sys.getwindowsversion().build
                except Exception:build='unknown'
                logging.warning('Windows build %s 不支持 WGC（需要 18362+），直接使用「窗口 RenderFull」',build)
        wgc_choices=any(name.startswith('WGC') for name,_ in choices)
        for name,ctor in choices:
            if time.monotonic()<self.backoff.get(name,0):
                continue
            try:
                opened=not self.cam
                if opened:
                    self._open(h,width,height,sig,name,ctor)
                frame=self.cam.get_frame_for_probe(1.5)
                if frame is None:
                    self.health.reject('no_frame')
                    # A slow background frame can outlive one probe. Let the
                    # caller release held input before waiting on the same
                    # healthy session once more. Never replay a cached frame.
                    if (name.startswith('WGC') and self.prev is not None
                            and not self.waiting_for_frame):
                        self.waiting_for_frame=True
                        raise StaleFrame('等待窗口返回新帧')
                    raise ValueError("窗口未返回有效帧")
                self.waiting_for_frame=False
                if frame.shape[:2]!=(height,width):
                    self.health.reject('invalid_size')
                    raise ValueError("窗口未返回有效尺寸")
                if not valid(h) or win32process.GetWindowThreadProcessId(h)[1]!=sig[-1]:
                    self.health.note_stale('窗口已改变')
                    self.close()
                    raise StaleFrame("窗口已改变")
                thumb=frame[::13,::13,:3]
                now=time.monotonic()
                if np.max(thumb)<3:
                    self.health.reject('black')
                    raise ValueError("黑帧")
                changed=self.prev is None or not np.array_equal(thumb,self.prev)
                if changed:
                    self.changed=now
                    self.prev=thumb.copy()
                elif now-self.changed>1.6:
                    self.health.note_stale('连续静帧')
                    if now-self.changed>6:
                        raise ValueError("连续静帧，重连")
                    raise StaleFrame("等待游戏画面变化")
                self.health.note_frame(now,changed)
                self.resources.frame(thumb=self.prev)
                self.failures.pop(name,None)
                self.backoff.pop(name,None)
                if opened and name=='窗口 RenderFull' and preference!='窗口 RenderFull' and wgc_choices:
                    self._note_fallback(preference,name)
                return np.ascontiguousarray(frame[:, :, :3])
            except StaleFrame:
                raise
            except Exception as exc:
                logging.warning("%s Capture %s: %s",time.strftime('%Y-%m-%d %H:%M:%S'),name,exc)
                self.health.failed(name,exc)
                self._fail_backend(name)
                self.close()
        raise CaptureUnavailable("窗口画面不可用，等待游戏恢复")

    def _note_fallback(self,preferred,name):
        now=time.monotonic()
        if now-self._fallback_noticed_at<self.fallback_notice_interval:
            return
        self._fallback_noticed_at=now
        logging.warning('首选 %s 未返回有效帧，回退使用「%s」',preferred,name)

    def _open(self,h,width,height,sig,name,ctor):
            self.resources.begin(sticky=self.sticky_fallback,backend=name)
            window = SimpleNamespace(hwnd=h, width=width, height=height, exists=True,
                visible=True, capture_target_signature=sig, app_exit_event=threading.Event())
            self.cam = ctor(window)
            self.sig = sig
            self.method=name
            self.health.opened(name)
            # A one-off WGC drop during a loading screen can leave the
            # fallback HDR image too dim for the next menu. Retry the
            # preferred capture early, backing off on repeated failures.
            tries=self.failures.get(self.requested,0)
            self.retry_after=time.monotonic()+(min(45,4*2**min(tries-1,4)) if tries else 45)

if __name__ == "__main__":
    cam = Capture()
    try:
        h = locate()
        print(h)
        raw = cam.grab(h)
        print(raw.shape, raw.std())
        cv2.imwrite("runtime/probe.jpg", cv2.resize(raw, (1024,576)))
    finally:
        cam.close()
