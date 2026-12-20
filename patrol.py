"""Record and replay open-world patrol routes with only WASD movement."""
from pathlib import Path
import json
import os
import re
import tempfile
import threading
import time
import numpy as np

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLineEdit

from qfluentwidgets import ComboBox, FluentIcon as Icon
from panel_kit import Button, caption, label, layout, scroll, surface

import win32api
import win32con as wc
from screen import Capture, StaleFrame, is_game, locate, w, win32process
from actions import down, send
from viewport import Viewport, task_frame
from daily_vision import navigation
from combat import active

KEYS=('W','A','S','D')
VK={'W':0x57,'A':0x41,'S':0x53,'D':0x44}
MOVE={'W':'walk','A':'left','S':'back','D':'right'}
MAX_STEP_MS=5000
MAX_TOTAL_MS=180000
MAX_STEPS=3000
MAX_FILE_BYTES=384*1024
FRAME_INTERVAL=.18
FRAME_MAX_AGE=1.0
STALE_LIMIT=1.6
TICK=.018
START_TIMEOUT=12.
NAME_RE=re.compile(r'^[0-9A-Za-z_\-\u4e00-\u9fff ]{1,32}$')
RESERVED={'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),
          *(f'LPT{i}' for i in range(1,10))}


def scenery_moved(before,after):
    # Ignore the HUD and character animations. Compare both flanks against
    # the last moving frame so slow motion can accumulate across samples.
    delta=np.abs(after.astype(np.int16)-before)
    return np.mean(np.max(delta,axis=2)>12)>.08


class _Stop(Exception):
    pass


def clean_name(name):
    text=str(name or '').strip()
    if not NAME_RE.fullmatch(text) or text.upper() in RESERVED:
        raise ValueError('路线名称只能包含中文、字母、数字、空格、- 和 _，最多 32 个字符')
    return text


def clean_steps(raw):
    if not isinstance(raw,(list,tuple)) or not raw or len(raw)>MAX_STEPS:
        raise ValueError('路线步骤为空或过多')
    steps=[]
    total=0
    for item in raw:
        if not isinstance(item,dict) or set(item)!={'keys','ms'}:
            raise ValueError('路线步骤格式不正确')
        keys,ms=item['keys'],item['ms']
        if type(ms) is not int or not 1<=ms<=MAX_STEP_MS:
            raise ValueError('路线单步时长必须在 1 至 5000 毫秒之间')
        if (not isinstance(keys,(list,tuple)) or not 1<=len(keys)<=len(KEYS)
                or any(not isinstance(k,str) or k not in KEYS for k in keys)
                or len(set(keys))!=len(keys)):
            raise ValueError('路线只允许 W、A、S、D 四个移动键')
        total+=ms
        if total>MAX_TOTAL_MS:
            raise ValueError('路线总时长不能超过 180 秒')
        steps.append({'keys':tuple(k for k in KEYS if k in keys),'ms':ms})
    return steps


def route_document(name, steps):
    name=clean_name(name)
    steps=clean_steps(steps)
    return {'version':1,'name':name,'duration_ms':sum(s['ms'] for s in steps),
            'steps':[{'keys':list(s['keys']),'ms':s['ms']} for s in steps]}


def write_route(folder, name, steps):
    folder=Path(folder)
    data=route_document(name,steps)
    folder.mkdir(parents=True,exist_ok=True)
    path=(folder/(data['name']+'.json')).resolve()
    if path.parent!=folder.resolve():
        raise ValueError('路线文件路径无效')
    text=json.dumps(data,ensure_ascii=False,separators=(',',':'))
    if len(text.encode('utf-8'))>MAX_FILE_BYTES:
        raise ValueError('路线数据过大')
    temporary=None
    try:
        with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=folder,
                                         prefix='.patrol-',suffix='.tmp',delete=False) as handle:
            temporary=Path(handle.name)
            handle.write(text)
        os.replace(temporary,path)
    finally:
        if temporary is not None and temporary.exists():
            try: temporary.unlink()
            except OSError: pass
    return path


def load_route(path, folder=None):
    path=Path(path)
    if folder is not None and path.resolve().parent!=Path(folder).resolve():
        raise ValueError('路线文件不在指定目录')
    if not path.is_file() or path.stat().st_size>MAX_FILE_BYTES:
        raise ValueError('路线文件不存在或过大')
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,UnicodeError,ValueError) as exc:
        raise ValueError('路线文件无法读取') from exc
    if not isinstance(data,dict) or set(data)!={'version','name','duration_ms','steps'}:
        raise ValueError('路线文件格式不正确')
    if data['version']!=1 or data['name']!=path.stem:
        raise ValueError('路线版本或名称不匹配')
    steps=clean_steps(data['steps'])
    duration=sum(s['ms'] for s in steps)
    if type(data['duration_ms']) is not int or data['duration_ms']!=duration:
        raise ValueError('路线总时长不一致')
    return {'name':data['name'],'duration_ms':duration,'steps':steps}


def list_routes(folder):
    folder=Path(folder)
    if not folder.is_dir():
        return []
    routes=[]
    try: entries=sorted(folder.iterdir(),key=lambda p:p.name)
    except OSError: return []
    for path in entries:
        if path.suffix.lower()!='.json' or not NAME_RE.fullmatch(path.stem):
            continue
        try: routes.append(load_route(path,folder))
        except (ValueError,OSError): continue
    return routes


def background_enabled(panel):
    buttons=getattr(panel,'buttons',None)
    if isinstance(buttons,dict):
        widget=buttons.get('background')
        if widget is not None and hasattr(widget,'isChecked'):
            try: return bool(widget.isChecked())
            except Exception: pass
    value=getattr(panel,'background',None)
    if isinstance(value,bool):
        return value
    cfg=getattr(getattr(panel,'worker',None),'cfg',None)
    if isinstance(cfg,dict) and isinstance(cfg.get('background'),bool):
        return cfg['background']
    return True


def panel_busy(panel):
    if getattr(getattr(panel,'suite',None),'running',False) or getattr(getattr(panel,'worker',None),'preparing',False):
        return 'running'
    for name in ('running','entering','brewing','hotel_active'):
        if bool(getattr(panel,name,False)):
            return name
    return ''


class _Job:
    def __init__(self,kind):
        self.kind=kind
        self.stop=threading.Event()
        self.abort=threading.Event()
        self.lock=threading.Lock()
        self.reason=''
        self.ready=False
        self.h=0
        self.owner=0
        self.size=(0,0)
        self.healthy_until=0.
        self.armed=False
        self.arm_time=0.

    def target(self,h,owner,size):
        with self.lock:
            self.h,self.owner,self.size=h,owner,size

    def info(self):
        with self.lock:
            return self.h,self.owner,self.size

    def mark_frame(self,now):
        with self.lock:
            self.ready=True
            self.healthy_until=now+FRAME_MAX_AGE

    def fail(self,reason):
        with self.lock:
            if not self.reason:
                self.reason=str(reason or '安全检查未通过')
        self.abort.set()

    def failure(self):
        with self.lock:
            return self.reason

    def healthy(self,now):
        with self.lock:
            return not self.abort.is_set() and self.ready and now<=self.healthy_until

    def arm(self,now):
        with self.lock:
            self.armed=True
            self.arm_time=now

    def armed_since(self):
        with self.lock:
            return self.arm_time if self.armed else None


class Patrol(QObject):
    updated=Signal()
    noted=Signal(str)

    def __init__(self,panel,folder:Path):
        super().__init__()
        self.panel=panel
        self.folder=Path(folder)
        self._state=threading.RLock()
        self._input_lock=threading.RLock()
        self._active=False
        self._job=None
        self._thread=None
        self._recorded=[]
        self._routes={}
        self._input=None
        self.page=self._build()
        self.noted.connect(self.status.setText)
        self.updated.connect(self._refresh)
        self._reload_routes()

    @property
    def active(self):
        with self._state:
            return bool(self._active)

    def _build(self):
        area=scroll()
        body=layout(area.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('巡游路线',24,True))
        body.addWidget(caption(
            '录制需游戏窗口在前台并处于大世界；只记录 W、A、S、D 的按下状态和时长，'
            '不记录其他按键，也不记录其他窗口。停止录制后输入名称保存。'))
        guide=surface()
        box=layout(guide,margins=(18,15,18,15),gap=9)
        box.addWidget(label('使用说明',14,True))
        box.addWidget(caption(
            '1. 点击「开始录制」后切回游戏大世界，用 WASD 行走，停止录制后命名保存。\n'
            '2. 回放只对开始时的同一个游戏窗口。开启「后台运行」时只向该窗口投递按键消息；'
            '关闭时仅在游戏前台发送。\n'
            '3. 回放持续检查仍在大世界、没有战斗且画面有变化；失焦（前台模式）、卡住、'
            '按 F8 或点击「停止」都会立即松开按键。\n'
            '4. 全程只发送 WASD 移动键，不点击鼠标，也不触发 F、交互或其他操作。'))
        body.addWidget(guide)

        recording=surface()
        box=layout(recording,margins=(18,15,18,15),gap=10)
        box.addWidget(label('录制与保存',14,True))
        row=layout(None,horizontal=True,gap=10)
        box.addLayout(row)
        self.name_edit=QLineEdit()
        self.name_edit.setPlaceholderText('路线名称（必填）')
        self.name_edit.setMaxLength(32)
        self.name_edit.setFixedWidth(230)
        self.name_edit.returnPressed.connect(self.save_recorded)
        row.addWidget(self.name_edit)
        self.record_button=Button('go','开始录制',Icon.CAMERA,self.start_record,36)
        self.save_button=Button('secondary','保存路线',Icon.ACCEPT,self.save_recorded,36)
        self.stop_button=Button('secondary','停止',Icon.PAUSE,self.stop,36)
        row.addWidget(self.record_button)
        row.addWidget(self.save_button)
        row.addWidget(self.stop_button)
        row.addStretch()
        body.addWidget(recording)

        playback=surface()
        box=layout(playback,margins=(18,15,18,15),gap=10)
        box.addWidget(label('选择与回放',14,True))
        row=layout(None,horizontal=True,gap=10)
        box.addLayout(row)
        self.route_combo=ComboBox()
        self.route_combo.setFixedWidth(260)
        row.addWidget(self.route_combo)
        self.play_button=Button('go','回放路线',Icon.PLAY_SOLID,self.start_playback,36)
        row.addWidget(self.play_button)
        row.addStretch()
        body.addWidget(playback)

        self.status=label('等待操作',13,True,wrap=True)
        body.addWidget(self.status)
        return area

    def _notify(self,text):
        try: self.noted.emit(str(text))
        except Exception: pass

    def _reload_routes(self,select=None):
        with self._state:
            current=select or self.route_combo.currentData()
        routes=list_routes(self.folder)
        with self._state:
            self._routes={route['name']:route for route in routes}
        self.route_combo.blockSignals(True)
        self.route_combo.clear()
        names=list(self._routes)
        if not names:
            self.route_combo.addItem('暂无已保存路线',userData='')
        else:
            for name in names:
                seconds=self._routes[name]['duration_ms']/1000
                self.route_combo.addItem(f'{name}  ·  {seconds:.1f} 秒',userData=name)
            index=self.route_combo.findData(current) if current in self._routes else 0
            self.route_combo.setCurrentIndex(max(0,index))
        self.route_combo.blockSignals(False)
        self._refresh()

    def _refresh(self):
        active=self.active
        with self._state:
            has_steps=bool(self._recorded)
            has_routes=bool(self._routes)
        self.record_button.setEnabled(not active)
        self.save_button.setEnabled(not active and has_steps)
        self.stop_button.setEnabled(active)
        self.play_button.setEnabled(not active and has_routes)
        self.name_edit.setEnabled(not active)
        self.route_combo.setEnabled(not active)

    def save_recorded(self):
        if self.active:
            self._notify('请先停止录制或回放')
            return
        with self._state:
            steps=[{'keys':list(step['keys']),'ms':step['ms']} for step in self._recorded]
        if not steps:
            self._notify('没有可保存的移动记录')
            return
        try:
            path=write_route(self.folder,self.name_edit.text(),steps)
        except (ValueError,OSError) as exc:
            self._notify('保存失败：'+str(exc))
            return
        self._reload_routes(select=path.stem)
        self._notify('已保存路线：'+path.stem)

    def start_record(self):
        if self.active:
            self._notify('已有巡游操作进行中')
            return
        if panel_busy(self.panel):
            self._notify('当前任务正在运行，请先停止后再开始录制')
            return
        self._begin('record',None)

    def start_playback(self):
        if self.active:
            self._notify('已有巡游操作进行中')
            return
        if panel_busy(self.panel):
            self._notify('当前任务正在运行，请先停止后再开始回放')
            return
        name=self.route_combo.currentData()
        with self._state:
            route=self._routes.get(name) if name else None
        if not route:
            self._notify('请先选择已保存的巡游路线')
            return
        self._begin('play',route)

    def _begin(self,kind,route):
        with self._state:
            if self._active or (self._thread is not None and self._thread.is_alive()):
                self._notify('上一项巡游操作正在结束，请稍候')
                return False
            job=_Job(kind)
            self._job=job
            self._active=True
            if kind=='record':
                self._recorded=[]
            job.background=background_enabled(self.panel)
            thread=threading.Thread(target=self._control,args=(job,kind,route),
                                    name='Patrol',daemon=True)
            self._thread=thread
        self._notify('正在确认游戏窗口和大世界…')
        self.updated.emit()
        thread.start()
        return True

    def stop(self):
        with self._state:
            job=self._job
            was=self._active
            self._active=False
        if job is not None:
            job.stop.set()
        self._release_all()
        if was:
            self._notify('已停止')
            self.updated.emit()

    def _control(self,job,kind,route):
        monitor=None
        message=''
        try:
            monitor=threading.Thread(target=self._monitor,args=(job,),name='PatrolFrames',daemon=True)
            monitor.start()
            if kind=='record':
                h,owner,size=self._wait_ready(job,True)
                job.arm(time.monotonic())
                self._notify('录制中 · 仅采集 WASD 移动')
                steps,total,reason=self._record_loop(job,h,owner,size)
                with self._state:
                    self._recorded=steps
                message=reason or f'录制完成 · 共 {total/1000:.1f} 秒 · 可命名保存'
            else:
                background=job.background
                h,owner,size=self._wait_ready(job,not background)
                job.arm(time.monotonic())
                self._notify(('后台' if background else '前台')+f'回放 · {route["name"]}')
                self._play_loop(job,h,owner,size,route,background)
                message=f'回放完成 · {route["name"]}'
        except _Stop as exc:
            message=str(exc)
        except Exception as exc:
            message=('录制' if kind=='record' else '回放')+'已中止：'+str(exc)[:80]
        finally:
            job.stop.set()
            self._release_all()
            with self._state:
                if self._job is job:
                    self._job=None
                    self._active=False
                if self._thread is threading.current_thread():
                    self._thread=None
            if not message:
                message='已停止录制' if kind=='record' else '已停止回放'
            self._notify(message)
            self.updated.emit()
            if monitor is not None and monitor.is_alive():
                monitor.join(.12)

    def _wait_ready(self,job,need_foreground):
        deadline=time.monotonic()+START_TIMEOUT
        waiting_focus=False
        while True:
            now=time.monotonic()
            if job.stop.is_set():
                raise _Stop('已停止')
            if down(wc.VK_F8):
                raise _Stop('已停止 · F8')
            if job.abort.is_set():
                raise _Stop(job.failure() or '未确认大世界')
            if job.ready and job.healthy(now):
                h,owner,size=job.info()
                if not self._target_ok(h,owner,size):
                    raise _Stop('游戏窗口已改变')
                if not need_foreground or w.GetForegroundWindow()==h:
                    return h,owner,size
                if not waiting_focus:
                    waiting_focus=True
                    self._notify('请切换到游戏窗口，确认后自动开始')
            if now>deadline:
                raise _Stop('等待游戏窗口或大世界超时')
            time.sleep(TICK)

    def _same_target(self,h,owner):
        try:
            return bool(h) and w.IsWindow(h) and win32process.GetWindowThreadProcessId(h)[1]==owner
        except Exception:
            return False

    def _target_ok(self,h,owner,size):
        if not self._same_target(h,owner):
            return False
        try:
            if w.IsIconic(h):
                return False
            _,_,width,height=w.GetClientRect(h)
            return (width,height)==tuple(size)
        except Exception:
            return False

    def _monitor(self,job):
        import pythoncom
        pythoncom.CoInitialize()
        try:self._capture(job)
        finally:pythoncom.CoUninitialize()

    def _capture(self,job):
        cam=Capture()
        h=0
        owner=0
        size=None
        previous=None
        changed_at=0.
        try:
            while not job.stop.is_set():
                if not h:
                    h=locate()
                    if not h:
                        job.fail('未找到游戏窗口')
                        return
                    owner=win32process.GetWindowThreadProcessId(h)[1]
                    _,_,width,height=w.GetClientRect(h)
                    if width<=0 or height<=0:
                        job.fail('游戏窗口尺寸无效')
                        return
                    size=(width,height)
                    job.target(h,owner,size)
                if not self._target_ok(h,owner,size) or not is_game(h):
                    job.fail('游戏窗口已关闭、最小化或改变')
                    return
                try:
                    raw=cam.grab(h)
                except StaleFrame:
                    if job.stop.is_set():
                        return
                    job.fail('画面停滞，已松开按键')
                    return
                except Exception as exc:
                    if job.stop.is_set():
                        return
                    job.fail('画面不可用：'+str(exc)[:60])
                    return
                if raw is None:
                    job.fail('未获取到游戏画面')
                    return
                try:
                    layout=Viewport.detect(raw)
                    small=task_frame(layout.frame(raw))
                except Exception:
                    job.fail('游戏画面尺寸异常')
                    return
                if navigation(small)!='world':
                    job.fail('已离开大世界')
                    return
                if active(small):
                    job.fail('检测到战斗')
                    return
                now=time.monotonic()
                with self._input_lock:
                    moving=bool(self._input and self._input['keys'])
                thumb=np.concatenate((small[180:545:12,125:355:12,:3],small[180:545:12,825:1055:12,:3]),axis=1)
                if not moving or previous is None or scenery_moved(previous,thumb):
                    changed_at=now
                    previous=thumb
                armed_at=job.armed_since()
                if moving and armed_at is not None and now-max(changed_at,armed_at)>STALE_LIMIT:
                    job.fail('持续移动时场景无进展，已停止回放')
                    return
                job.mark_frame(now)
                if job.stop.wait(FRAME_INTERVAL):
                    return
        finally:
            try: cam.close()
            except Exception: pass

    def _append_step(self,steps,keys,ms):
        keys=tuple(k for k in KEYS if k in keys)
        while ms>0 and len(steps)<MAX_STEPS:
            chunk=min(ms,MAX_STEP_MS)
            if (steps and steps[-1]['keys']==keys
                    and steps[-1]['ms']+chunk<=MAX_STEP_MS):
                steps[-1]['ms']+=chunk
            else:
                steps.append({'keys':keys,'ms':chunk})
            ms-=chunk
        return sum(step['ms'] for step in steps)

    def _record_loop(self,job,h,owner,size):
        steps=[]
        total=0
        held=()
        segment_start=0.
        reason=''
        last_status=0.
        try:
            while True:
                now=time.monotonic()
                if job.stop.is_set():
                    reason='已停止录制'
                    break
                if down(wc.VK_F8):
                    reason='已停止录制 · F8'
                    break
                if job.abort.is_set():
                    reason='录制已中止：'+(job.failure() or '安全检查未通过')
                    break
                if not self._target_ok(h,owner,size):
                    reason='录制已停止 · 游戏窗口已改变'
                    break
                if w.GetForegroundWindow()!=h:
                    reason='录制已停止 · 游戏失去前台焦点'
                    break
                if not job.healthy(now):
                    reason='录制已停止 · 未确认大世界'
                    break
                pressed=tuple(k for k in KEYS if down(VK[k]))
                if pressed!=held:
                    if held and segment_start:
                        ms=round((now-segment_start)*1000)
                        if ms>0:
                            total=self._append_step(steps,held,ms)
                    held=pressed
                    segment_start=now if held else 0.
                    if total>=MAX_TOTAL_MS:
                        reason='已达到录制时长上限'
                        held=()
                        segment_start=0.
                        break
                elif held and segment_start:
                    elapsed=round((now-segment_start)*1000)
                    if total+elapsed>=MAX_TOTAL_MS:
                        remaining=max(0,MAX_TOTAL_MS-total)
                        if remaining:
                            total=self._append_step(steps,held,remaining)
                        reason='已达到录制时长上限'
                        held=()
                        segment_start=0.
                        break
                if len(steps)>=MAX_STEPS:
                    reason='已达到录制步数上限'
                    held=()
                    segment_start=0.
                    break
                if now-last_status>=.35:
                    last_status=now
                    movement='按住 '+'+'.join(held) if held else '等待移动'
                    self._notify(f'录制中 · 已记录 {total/1000:.1f} 秒 · {movement}')
                time.sleep(TICK)
        finally:
            if held and segment_start:
                now=time.monotonic()
                ms=round((now-segment_start)*1000)
                ms=min(ms,max(0,MAX_TOTAL_MS-total))
                if ms>0:
                    total=self._append_step(steps,held,ms)
        return steps,total,reason

    def _post_key(self,h,key,up):
        vk=VK[key]
        flags=(win32api.MapVirtualKey(vk,0)<<16)|1
        if up:
            flags|=0xC0000000
        w.PostMessage(h,wc.WM_KEYUP if up else wc.WM_KEYDOWN,vk,flags)

    def _press(self,key,h,owner,background,job=None):
        if key not in KEYS:
            raise ValueError('只允许 WASD 移动键')
        with self._input_lock:
            if job is not None and (job.stop.is_set() or job.abort.is_set()):
                raise _Stop('已停止回放')
            info=self._input
            if info is not None and (info['h'],info['owner'],info['bg'])!=(h,owner,bool(background)):
                raise RuntimeError('输入目标已改变')
            if info is not None and key in info['keys']:
                return
            if not self._same_target(h,owner):
                raise RuntimeError('游戏窗口已改变')
            if w.IsIconic(h):
                raise RuntimeError('游戏窗口已最小化')
            if background:
                self._post_key(h,key,False)
            else:
                if w.GetForegroundWindow()!=h:
                    raise RuntimeError('游戏不在前台')
                send(MOVE[key],False)
            if info is None:
                info={'h':h,'owner':owner,'bg':bool(background),'keys':[]}
                self._input=info
            info['keys'].append(key)

    def _release_key_locked(self,key):
        info=self._input
        if not info or key not in info['keys']:
            return
        h,owner,background=info['h'],info['owner'],info['bg']
        try:
            if self._same_target(h,owner):
                if background:
                    self._post_key(h,key,True)
                elif w.GetForegroundWindow()==h and not w.IsIconic(h):
                    send(MOVE[key],True)
                else:
                    # The game lost focus: never send the key-up to another window.
                    self._post_key(h,key,True)
        except Exception:
            pass
        finally:
            info['keys'].remove(key)
            if not info['keys']:
                self._input=None

    def _release_key(self,key):
        with self._input_lock:
            self._release_key_locked(key)

    def _release_all(self):
        with self._input_lock:
            info=self._input
            if not info:
                return
            for key in reversed(list(info['keys'])):
                self._release_key_locked(key)
            self._input=None

    def _play_ok(self,job,h,owner,size,background,now=None):
        now=time.monotonic() if now is None else now
        if job.stop.is_set():
            raise _Stop('已停止回放')
        if down(wc.VK_F8):
            raise _Stop('已停止回放 · F8')
        if job.abort.is_set():
            raise _Stop('回放已停止：'+(job.failure() or '安全检查未通过'))
        if not self._target_ok(h,owner,size):
            raise _Stop('回放已停止 · 游戏窗口已改变')
        if not background and w.GetForegroundWindow()!=h:
            raise _Stop('回放已停止 · 游戏失去前台焦点')
        if not job.healthy(now):
            raise _Stop('回放已停止：'+(job.failure() or '画面检查超时'))

    def _play_loop(self,job,h,owner,size,route,background):
        total=route['duration_ms']
        held=set()
        last_status=0.
        for step in route['steps']:
            target=set(step['keys'])
            for key in list(held-target):
                self._release_key(key)
                held.discard(key)
            self._play_ok(job,h,owner,size,background)
            for key in KEYS:
                if key in target and key not in held:
                    self._play_ok(job,h,owner,size,background)
                    self._press(key,h,owner,background,job)
                    held.add(key)
            deadline=time.monotonic()+step['ms']/1000
            while True:
                now=time.monotonic()
                self._play_ok(job,h,owner,size,background,now)
                if now>=deadline:
                    break
                if now-last_status>=.3:
                    last_status=now
                    self._notify(f'回放中 · {route["name"]} · 共 {total/1000:.1f} 秒')
                time.sleep(min(TICK,max(.001,deadline-now)))
            for key in list(held-target):
                self._release_key(key)
                held.discard(key)
        self._release_all()
        return total
