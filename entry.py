"""One-shot Silver Palace startup. Never type, authenticate or dismiss generic dialogs."""
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import threading
import time

import pythoncom
from win32com.shell import shell, shellcon
from PySide6.QtCore import QObject, Signal
from screen import (Capture, cv2, is_game, locate, psutil,
                    read_only, w, win32api, win32process)
from actions import down, send
from simple_combat import page
from vision import Vision

GAME='silverpalaceclient-win64-shipping.exe'
LAUNCHER='silverpalacelaunchercn.exe'
BUTTONS={'start','enter','confirm'}
AUTH='需要手动登录 · 请在游戏里完成账号或验证操作'
PERMISSION='仅可识别 · 游戏或启动器权限较高，请以相同权限运行 OK-SP'
STOP='已停止进入游戏'
READY='已进入大世界 · 任务完成'
WAIT='等待游戏加载或可识别的入口'
ENTRY=re.compile(r'(?:请)?(?:点击|轻触)?(?:屏幕|任意位置|任意处)?(?:进入游戏|开始游戏|进入白银之城|进入|开始|继续)')
ACCOUNT=re.compile('密码|验证码|扫码|二维码|登录账号|账号登录|帐号登录|手机登录|手机号|短信登录|实名|人脸验证|扫码登陆|通行证登录|切换登录方式|[+]86')
REVIEW=re.compile('隐私政策|用户协议|同意并|服务条款|年龄确认|更新失败|网络错误|切换服务器|重新下载|卸载游戏')


def official(path):
    if not path:return False
    root=Path(path).parent
    return (Path(path).name.lower()=='launcher.exe' and root.name.lower()=='silverpalacelaunchercn'
            and Path(path).is_file() and (root/'Silver Palace'/'SilverPalaceClient.exe').is_file()
            and any(root.glob('*/SilverPalaceLauncherCN.exe')))


def discover():
    """Read the launcher target, never run shortcut arguments."""
    for folder in (shellcon.CSIDL_DESKTOPDIRECTORY,shellcon.CSIDL_COMMON_DESKTOPDIRECTORY):
        try:
            link=Path(shell.SHGetFolderPath(0,folder,None,0))/'白银之城.lnk'
            if not link.is_file():continue
            shortcut=pythoncom.CoCreateInstance(shell.CLSID_ShellLink,None,pythoncom.CLSCTX_INPROC_SERVER,shell.IID_IShellLink)
            shortcut.QueryInterface(pythoncom.IID_IPersistFile).Load(str(link))
            path=shortcut.GetPath(0)[0]
            if official(path):return path
        except (OSError,pythoncom.com_error):
            continue
    return ''


@dataclass(frozen=True)
class Cue:
    kind:str
    point:tuple=()


def classify(rows,launcher=False):
    """OCR centres use 1280 x 720 coordinates. Only positive matches can click."""
    rows=[(re.sub(r'\s+','',s),x,y) for s,x,y in rows]
    words=''.join(s for s,_,_ in rows)
    if ACCOUNT.search(words) or any(s in ('登录','登陆','立即登录','一键登录','注册') for s,_,_ in rows):
        return Cue('auth')
    if REVIEW.search(words):return Cue('review')
    def one(pattern,x1,y1,x2,y2):
        pts=[(x,y) for s,x,y in rows if x1<=x<=x2 and y1<=y<=y2 and re.fullmatch(pattern,s)]
        return pts[0] if len(pts)==1 else ()
    if launcher:
        if re.search('游戏运行中|正在启动|下载中|更新中|正在更新|校验中',words):return Cue('busy')
        btn=one('启动游戏|开始游戏|进入游戏',955,510,1240,654)
        return Cue('start',btn) if btn else Cue('idle')
    if one('提示',565,224,717,297) and one('更新已完成[，,]?请重新启动游戏[。!！]?',433,325,849,390):
        btn=one('确认',583,448,705,498)
        if btn:return Cue('confirm',btn)
    if re.search('提示|确认|取消|是否|退出游戏[？?]|选择角色|创建角色|切换账号登录|重试|删除角色',words):
        return Cue('idle')
    if re.search(r'正在加载|载入中|加载中|资源校验中|正在检查更新|检查资源更新|正在更新资源|正在编译着色器',words):
        return Cue('loading')
    btn=one(ENTRY,275,414,1205,693)
    if btn:
        # A plain start button inside an event is not sufficient.
        text=next(s for s,x,y in rows if (x,y)==btn)
        if text in ('继续','进入','开始'):return Cue('idle')
        if '白银之城' in words or re.search('服务器|区服|切换账号|切换帐号|选择大区|版本号|健康游戏忠告',words) or (
                440<=btn[0]<=840 and btn[1]>505 and text in ('点击进入游戏','点击屏幕进入游戏','点击任意位置进入游戏','点击任意处进入游戏','点击屏幕进入','点击任意位置进入','点击任意处进入')):
            return Cue('enter',btn)
    return Cue('idle')


def recognize(img,launcher,reader):
    if img is None:return Cue('idle')
    h,width=img.shape[:2]
    if width<900 or h<500 or abs(width/h-16/9)>(.09 if launcher else .018):
        return Cue('idle')
    small=cv2.resize(img,(1280,720),interpolation=cv2.INTER_AREA)
    if not launcher and page(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY))=='world':
        return Cue('world')
    if not launcher:
        center=reader.words(small,350,200,930,513,.82,1.75)
        decision=classify(center)
        if decision.kind in ('confirm','auth','review'):return decision
    return classify(reader.words(small,0,0,1280,720,.79),launcher)


class Flow:
    """Each input needs two matching frames and is issued at most once per transition."""
    def __init__(self):
        self.previous=None
        self.used=set()
        self.restarted=False
        self.wait_exit=None
        self.wait_spawn=0.
        self.exited_at=None

    def stable(self,identity,cue):
        previous=self.previous
        self.previous=(identity,cue)
        if not previous or previous[0]!=identity:return False
        prev=previous[1]
        return (prev.kind==cue.kind and len(prev.point)==len(cue.point)
                and all(abs(a-b)<=8 for a,b in zip(prev.point,cue.point)))

    def mark(self,identity,action,now):
        self.previous=None
        self.used.add((identity,action))
        if action=='confirm':
            self.restarted=True
            self.wait_exit=identity[1],now
        if action=='start':self.wait_spawn=now+70

    def can_send(self,identity,cue):
        return (cue.kind in BUTTONS and (identity,cue.kind) not in self.used
                and not (cue.kind=='confirm' and self.restarted))


def game_pids():
    return {p.pid for p in psutil.process_iter(['name']) if (p.info.get('name') or '').lower()==GAME}


def is_launcher(hwnd,path):
    try:
        if not (path and w.IsWindowVisible(hwnd) and w.GetWindowText(hwnd).strip()=='白银之城'):return False
        proc=psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
        return proc.name().lower()==LAUNCHER and Path(proc.exe()).resolve().parent.parent==Path(path).resolve().parent
    except (psutil.Error,w.error,OSError):return False


def launcher_window(path):
    found=[]
    w.EnumWindows(lambda h,_:found.append(h) if is_launcher(h,path) else None,None)
    if len(found)>1:raise RuntimeError('发现多个启动器窗口，请只保留一个')
    return found[0] if found else 0


def owner(h):
    return h,win32process.GetWindowThreadProcessId(h)[1]


def focus(h):
    if w.IsIconic(h):w.ShowWindow(h,9)
    if w.GetForegroundWindow()!=h:
        try:w.SetForegroundWindow(h)
        except w.error:pass
    return w.GetForegroundWindow()==h


def pressed():
    return any(down(k) for k in (1,2,4,16,17,18,91,92,0x77))


def click(identity,point,shape,stop,valid):
    h=identity[0]
    height,width=shape[:2]
    def safe():
        return (not stop.is_set() and valid(h) and owner(h)==identity and not read_only(h)
                and w.GetForegroundWindow()==h and not w.IsIconic(h) and not pressed()
                and w.GetClientRect(h)==(0,0,width,height))
    if not safe():return False
    pos=w.ClientToScreen(h,(round(point[0]*width/1280),round(point[1]*height/720)))
    if w.WindowFromPoint(pos)!=h:return False
    old=w.GetCursorPos()
    try:
        win32api.SetCursorPos(pos)
        if stop.wait(.07) or not safe() or w.GetCursorPos()!=pos or w.WindowFromPoint(pos)!=h:return False
        send('click',False)
        try:stop.wait(.065)
        finally:send('click',True)
        return True
    finally:
        if w.GetCursorPos()==pos:win32api.SetCursorPos(old)


class Entry(QObject):
    progress=Signal(str)
    finished=Signal(str)

    def __init__(self):
        super().__init__()
        self.stop=threading.Event()
        self.thread=None

    def start(self,path,folder):
        if self.thread and self.thread.is_alive():return
        self.stop.clear()
        self.thread=threading.Thread(target=self.run,args=(path,folder),name='SP-entry',daemon=True)
        self.thread.start()

    def stopped(self):return STOP

    def detect(self,img,launcher,reader):
        return recognize(img,launcher,reader)

    def run(self,path,folder):
        pythoncom.CoInitialize()
        try:
            result=self.loop(path,folder)
        except (w.error,psutil.Error,PermissionError):
            result='窗口已变化或权限不足，请核对游戏与助手的权限'
        except RuntimeError as exc:
            result=str(exc)[:90]
        except Exception as exc:
            result='进入游戏中止 · '+type(exc).__name__
        finally:
            pythoncom.CoUninitialize()
        self.finished.emit(self.stopped() if self.stop.is_set() else result)

    def loop(self,path,folder):
        valid_path=path if official(path) else discover()
        valid_launcher=lambda h:is_launcher(h,valid_path)
        cams=(Capture(),Capture(validator=valid_launcher))
        flow=Flow()
        last=''
        def show(text):
            nonlocal last
            if text!=last:
                last=text
                self.progress.emit(text)
        show('正在检查游戏和官方启动器')
        reader=None
        opened=False
        started=time.monotonic()
        deadline=started+300
        focus_tried=set()
        watch=None
        snapshots=set()
        def save(stage,img):
            # Only the known update and loading screens, never login or the desktop.
            if not folder or stage in snapshots:return
            try:
                folder.mkdir(exist_ok=True,parents=True)
                small=cv2.resize(img,(1280,720),interpolation=cv2.INTER_AREA)
                if stage=='confirm':
                    small=small[210:525,340:940]
                else:
                    small[:70]=0
                    small[660:]=0
                ok,data=cv2.imencode('.jpg',small,[cv2.IMWRITE_JPEG_QUALITY,89])
                if ok:
                    data.tofile(folder/(stage+'.jpg'))
                    snapshots.add(stage)
            except OSError:
                show('未能保存加载样本，继续识别')
        try:
            while not self.stop.wait(.23):
                now=time.monotonic()
                if now>=deadline:return '等待进入游戏超时 · 已停止'
                if down(0x77):return STOP
                pids=game_pids()
                if len(pids)>1:return '发现多个游戏进程，已停止'
                if flow.wait_exit:
                    pid,when=flow.wait_exit
                    if pid in pids:
                        if now-when>40:return '已点击更新确认，但旧客户端没有退出'
                        show('已确认更新 · 等待旧客户端退出')
                        continue
                    cams[0].close()
                    flow.wait_exit=None
                    flow.exited_at=now
                    flow.wait_spawn=0
                    flow.used.clear()
                    focus_tried.clear()
                    opened=False
                if watch and now>watch[0]:return watch[1]
                h=locate()
                launcher=not h
                if h:
                    flow.wait_spawn=0
                    if watch and watch[2]=='start':watch=None
                elif pids or now<flow.wait_spawn:
                    flow.previous=None
                    show('等待游戏窗口出现或还原')
                    continue
                elif flow.exited_at and now-flow.exited_at<10:
                    show('等待游戏自行重启')
                    continue
                else:
                    if watch and watch[2]=='enter':return '进入游戏时客户端已关闭，已停止'
                    if not valid_path:return '未找到官方启动器，请在任务中选择 Launcher.exe'
                    h=launcher_window(valid_path)
                    if not h:
                        flow.previous=None
                        if not opened:
                            if not official(valid_path):return '官方启动器路径已改变'
                            if self.stop.is_set():return STOP
                            show('打开白银之城官方启动器')
                            try:
                                subprocess.Popen([valid_path,'--from-shortcut'],cwd=str(Path(valid_path).parent))
                            except OSError as exc:
                                if getattr(exc,'winerror',0)==740:return PERMISSION
                                return '启动器未能打开，请核对安装路径'
                            opened=True
                        else:show('等待官方启动器')
                        continue
                valid=valid_launcher if launcher else is_game
                identity=owner(h)
                if read_only(h):return PERMISSION
                if identity not in focus_tried:
                    focus_tried.add(identity)
                    focus(h)
                    flow.previous=None
                    continue
                if not valid(h) or w.GetForegroundWindow()!=h or w.IsIconic(h):
                    flow.previous=None
                    show('切回官方启动器后继续' if launcher else '切回游戏后继续')
                    continue
                if reader is None:reader=Vision()
                try:
                    img=cams[launcher].grab(h)
                except RuntimeError:
                    flow.previous=None
                    show('等待有效窗口画面')
                    continue
                captured=time.monotonic()
                cue=self.detect(img,launcher,reader)
                if self.stop.is_set():return STOP
                if not valid(h) or w.GetForegroundWindow()!=h or owner(h)!=identity:
                    flow.previous=None
                    continue
                if cue.kind=='auth':return AUTH
                if cue.kind=='review':return '需要手动确认协议、验证或异常提示，已停止'
                if not flow.stable(identity,cue):continue
                now=time.monotonic()
                if cue.kind=='world':return READY
                if cue.kind=='loading':
                    save('loading',img)
                    show('游戏正在加载')
                    continue
                if cue.kind=='confirm' and flow.restarted:return '重启后再次出现更新提示，已停止重复重启'
                if not flow.can_send(identity,cue):
                    if watch:show('等待游戏启动' if watch[2]=='start' else '等待进入大世界')
                    else:show('等待官方启动器就绪' if launcher else WAIT)
                    continue
                if now-captured>1.3 or pressed():continue
                if cue.kind=='confirm':save('confirm',img)
                if not click(identity,cue.point,img.shape,self.stop,valid):
                    flow.previous=None
                    show('请保持目标窗口在前台，等待鼠标空闲')
                    continue
                now=time.monotonic()
                flow.mark(identity,cue.kind,now)
                if cue.kind=='confirm':
                    watch=None
                    deadline=now+300
                elif cue.kind=='start':
                    watch=now+72,'已点击启动，但游戏窗口未出现','start'
                    show('已点击官方启动器 · 等待游戏窗口')
                else:
                    watch=now+150,'已点进入，尚未确认大世界','enter'
                    show('已点击进入游戏 · 等待大世界')
            return STOP
        finally:
            for cam in cams:cam.close()
