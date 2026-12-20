"""Optional local tools. Only the panel thread changes the queue or launches tasks."""
from datetime import datetime
import threading
import time

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import QApplication, QDateTimeEdit, QLineEdit
from qfluentwidgets import ComboBox, FluentIcon as Icon

from game_mute import GameMute
from key_bindings import KeyBindings
from panel_kit import Button, label, layout, scroll, surface, toggle
from patrol import Patrol
from screen import is_game, win32process, w
from sound_observer import SoundObserver
from task_plan import TASKS, MODES, Journal, success
from training_goals import TrainingGoals
from combat_profiles import CombatProfiles
from sessions import Sessions
from notifications import Notifications
from dev_tools import DeveloperTools


def page(title):
    area=scroll()
    body=layout(area.widget(),margins=(24,20,24,24),gap=14)
    body.setAlignment(Qt.AlignTop)
    body.addWidget(label(title,24,True))
    return area,body


def card(body,title,hint):
    panel=surface()
    body.addWidget(panel)
    rows=layout(panel,margins=(18,16,18,16),gap=12)
    rows.addWidget(label(title,16,True))
    rows.addWidget(label(hint,13,ink='dim',wrap=True))
    return rows


def row(parent,*widgets):
    box=surface('clear')
    bar=layout(box,True,gap=10)
    for item in widgets:bar.addWidget(item)
    bar.addStretch()
    parent.addWidget(box)


class Audio:
    def __init__(self):
        self.page,body=page('游戏声音')
        self.mute=GameMute()
        self.observer=SoundObserver()
        self.thread=None
        self.error=''
        self.stop=threading.Event()
        self.silent=toggle(False,'后台静音')
        box=card(body,'后台静音','本次打开助手期间，只处理游戏进程。回到前台或退出助手时恢复游戏原有静音状态。')
        row(box,self.silent,label('切到其他窗口时静音'))
        box=card(body,'声音与战斗提示','仅在本机比对游戏音频峰值与画面提示，不保存录音、不按键。关闭静音后再观察。')
        self.observe=toggle(False,'观察声音')
        row(box,self.observe,label('观察化解和闪避提示'))
        self.details=label('',14,wrap=True)
        box.addWidget(self.details)

    def capture(self,pid):
        try:
            from game_loopback import capture
            capture(pid,self.stop,self.observer.feed)
        except Exception as exc:
            self.error='游戏音频不可用 · '+str(exc)
        finally:self.observer.stop()

    def tick(self,h):
        pid=0
        if (self.silent.isChecked() or self.observe.isChecked()) and h and is_game(h):
            try:pid=win32process.GetWindowThreadProcessId(h)[1]
            except Exception:pass
        self.mute.tick(pid,self.silent.isChecked() and w.GetForegroundWindow()!=h)
        wanted=self.observe.isChecked() and not self.silent.isChecked()
        if not wanted or not pid or self.observer.pid!=pid:
            self.stop.set()
        if self.thread and not self.thread.is_alive():
            self.thread=None
            if self.error:self.observe.setChecked(False)
        if pid and wanted and self.observe.isChecked() and self.thread is None:
            self.stop.clear()
            self.error=''
            self.observer.start(pid)
            self.thread=threading.Thread(target=self.capture,args=(pid,),daemon=True)
            self.thread.start()
        hint='请先关闭后台静音' if self.observe.isChecked() and not wanted else '等待游戏窗口' if wanted and not pid else self.error
        self.details.setText(hint or self.observer.summary())

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(1)
        self.mute.close()


class Suite:
    def __init__(self,p):
        self.p=p
        folder=p.cfgpath.parent/'runtime'/'automation'
        self.j=Journal(folder)
        self.sessions=Sessions(p)
        self.notices=Notifications(p,folder)
        self.tools=DeveloperTools(p,None)
        p.worker.template_frame.connect(self.tools.inspect)
        self.running=False
        self.awaiting=0
        self.launching=False
        self.cli=None
        self.pause_after=False
        self.spending=False
        self.goals=TrainingGoals(p,folder)
        self.bindings=KeyBindings(p,folder)
        self.profiles=CombatProfiles(p,folder)
        self.patrol=Patrol(p,folder/'routes')
        self.audio=Audio()
        p.worker.assists=p.daily.assists=self
        p.worker.portrait.connect(self.profiles.preview)
        p.worker.safe_world.connect(self.world)
        entries=[
            ('schedule','计划任务',Icon.CALENDAR,self.schedule()),
            ('sessions','子会话',Icon.FULL_SCREEN,self.sessions.page),
            ('notifications','通知',Icon.MESSAGE,self.notices.page),
            ('training','培养目标',Icon.FLAG,self.goals.page),
            ('bindings','游戏按键',Icon.SETTING,self.bindings.page),
            ('profiles','角色方案',Icon.PEOPLE,self.profiles.page),
            ('audio','游戏声音',Icon.VOLUME,self.audio.page),
            ('patrol','巡游路线',Icon.FLAG,self.patrol.page),
            ('scripts','脚本',Icon.CODE,self.tools.scripts),
            ('templates','模板',Icon.PHOTO,self.tools.templates),
            ('diagnostics','诊断',Icon.HEART,self.tools.diagnostics)]
        for key,title,icon,area in entries:
            for field in area.findChildren(QLineEdit):
                if type(field) is QLineEdit and not isinstance(field.parent(),QDateTimeEdit):
                    field.setProperty('automation',True)
            p.pages[key]=area
            p.content.addWidget(area)
        links=[(key,title,icon) for key,title,icon,_ in entries]
        self.links=[('自动化',links[:-3]),('开发',links[-3:])]

    def allow(self,img,move,guard,dodge):
        if self.audio.observer.running:self.audio.observer.mark(move)
        options=self.profiles.filter(img,guard,dodge)
        return options[move=='dodge']

    def schedule(self):
        area,body=page('计划任务')
        j=self.j
        box=card(body,'任务队列','按顺序执行，任务之间须识别到大世界。每项最多排一次。修改后请保存，未保存的编辑不会生效。')
        self.editor=surface('clear')
        fields=layout(self.editor,gap=12)
        self.order=ComboBox()
        for key in j.order:self.order.addItem(TASKS[key],userData=key)
        self.choice=ComboBox()
        for key,title in TASKS.items():self.choice.addItem(title,userData=key)
        def btn(text,fn):return Button('go' if fn==self.start else 'secondary',text,None,fn)
        row(box,self.choice,btn('加入队列',lambda:self.change('add')),btn('优先执行待办项',self.prioritize))
        box.addWidget(self.editor)
        row(fields,self.order,btn('上移',lambda:self.change(-1)),btn('下移',lambda:self.change(1)),btn('移除',lambda:self.change('remove')))
        self.mode=ComboBox()
        self.mode.addItems(list(MODES))
        self.mode.setCurrentIndex(MODES.index(j.mode))
        self.when=QDateTimeEdit(QDateTime(j.anchor))
        self.when.setProperty('automation',True)
        self.when.setDisplayFormat('yyyy-MM-dd ddd HH:mm')
        self.when.setCalendarPopup(True)
        self.when.setMinimumHeight(32)
        row(fields,self.mode,self.when)
        fields.addWidget(label('本地时间，从所选日期开始。每周按所选星期执行。需保持助手运行，错过或忙碌时跳过。',13,ink='dim',wrap=True))
        self.paid=toggle(j.paid,'允许按任务设置消费')
        row(fields,self.paid,label('允许按各任务设置消耗体力及补活跃物品'),btn('保存计划',self.save))
        box=card(body,'运行与恢复','默认不消费。F8 立即停止。异常中断后先核对游戏账单，再跳过该项或按不消费模式重试。')
        self.saved=label('',14,wrap=True)
        self.state=label('',14,wrap=True)
        box.addWidget(self.saved)
        box.addWidget(self.state)
        row(box,btn('运行已保存队列',self.start),btn('本项结束后暂停',self.pause),btn('继续队列',self.resume))
        row(box,btn('核对后跳过当前项',self.skip),btn('清空待执行项',self.clear))
        self.show_plan()
        return area

    def change(self,action):
        if self.j.pending or self.running or self.j.blocked:return
        combo=self.order
        index=combo.currentIndex()
        if action=='add':
            key=self.choice.currentData()
            if combo.findData(key)<0:combo.addItem(TASKS[key],userData=key)
            combo.setCurrentIndex(combo.findData(key))
        elif action=='remove':
            if combo.count()>1:combo.removeItem(index)
        elif 0<=index+action<combo.count():
            key=combo.currentData()
            combo.removeItem(index)
            combo.insertItem(index+action,TASKS[key],userData=key)
            combo.setCurrentIndex(index+action)

    def show_plan(self,msg=''):
        j=self.j
        def names(keys):return ' → '.join(TASKS[key] for key in keys)
        self.saved.setText('已保存 · '+names(j.order)+' · '+j.mode+(' · 允许按设置消费' if j.paid else ' · 不消费'))
        if j.blocked:msg='计划记录异常，已停用。请核对 runtime/automation/queue.json'
        elif j.pending:msg+='\n'+('执行中' if self.running else '待核对' if j.active else '已暂停')+' · '+names(j.pending)
        self.state.setText(msg.strip() or '等待启动')
        self.editor.setEnabled(not (j.pending or j.blocked or self.running))
        self.choice.setEnabled(not j.blocked)

    def prioritize(self):
        j=self.j
        key=self.choice.currentData()
        if not j.pending or j.blocked or key==j.active:return
        if key not in j.pending:
            self.show_plan('只能调整本轮尚未运行的任务')
            return
        j.pending.remove(key)
        j.pending.insert(int(bool(j.active)),key)
        if self.store(j.save):self.show_plan('已调整下一项，等待大世界确认')

    def store(self,action):
        try:action()
        except (OSError,ValueError) as exc:
            self.j.blocked=True
            self.running=False
            self.p.note('队列暂停 · '+str(exc))
            self.show_plan()
            return False
        return True

    def save(self):
        if self.j.pending or self.running:return
        self.j.order=[self.order.itemData(i) for i in range(self.order.count())]
        self.j.mode=self.mode.currentText()
        self.j.anchor=self.when.dateTime().toPython().replace(second=0,microsecond=0,tzinfo=None)
        self.j.paid=self.paid.isChecked()
        if self.store(self.j.save):self.show_plan('计划已保存')

    def busy(self):
        p=self.p
        return p.running or p.entering or p.brewing or p.worker.preparing or self.patrol.active or getattr(getattr(p,'updates',None),'installing',False)

    def start(self,*,cli=None):
        if self.busy() or self.running or self.j.pending or self.j.blocked:
            self.show_plan('已有任务或未完成的队列')
            return False
        self.cli=cli
        if cli is not None and cli.task!='queue':
            self.j.pending=[cli.task]
            if not self.store(self.j.save):return False
        elif not self.store(self.j.begin):return False
        self.spending=self.j.paid and cli is None
        self.running=True
        self.pause_after=False
        self.show_plan()
        self.launch()
        return True

    def limit(self,task,configured):
        if not self.running:return configured
        if self.cli:return self.cli.budget
        return configured if self.spending else 0

    def unresolved(self,task):
        if self.j.active!=task or self.running:return False
        self.show_plan('上次任务未完成，请核对后继续或跳过')
        self.p.switchTo(self.p.pages['schedule'])
        return True

    def command(self,args):
        if self.p.config_warning or not self.start(cli=args):
            self.p.note('命令行任务未启动，请先检查配置和待处理的队列')

    def resume(self):
        if self.running or self.busy() or not self.j.pending or self.j.blocked:return
        self.spending=False
        self.pause_after=False
        self.cli=None
        self.running=True
        if self.j.active:
            self.j.active=''
            self.launch()
        else:self.request_world()

    def skip(self):
        if self.running or self.busy() or not self.j.active:return
        if self.store(self.j.advance):self.show_plan('已跳过，请确认游戏画面再继续')

    def clear(self):
        if self.running or self.busy() or self.j.blocked:return
        self.j.pending=[]
        self.j.active=''
        if self.store(self.j.save):self.show_plan('已清空待执行项')

    def pause(self):
        if self.running:
            self.pause_after=True
            if not self.j.active:self.interrupt()
            else:self.show_plan('本项结束后暂停')

    def interrupt(self):
        self.running=False
        self.awaiting=0
        self.show_plan('队列已暂停')

    def request_world(self):
        self.awaiting=time.monotonic()+30
        self.probe_at=0
        self.show_plan('请返回大世界，确认后继续下一项')

    def world(self,ok):
        if ok and self.running and self.awaiting>time.monotonic() and not self.busy():
            self.awaiting=0
            self.launch()

    def launch(self):
        if self.busy() or not self.store(self.j.dispatch):
            self.interrupt()
            return
        key=self.j.active
        self.show_plan('开始 · '+TASKS[key])
        self.launching=True
        try:
            p=self.p
            if key=='vine' and self.spending and p.vine_claim.isChecked() and not p.vine_rounds.value():
                raise ValueError('队列不支持无限领奖，请指定红藤开局次数')
            {'daily':p.start_daily,'coffee':p.toggle_coffee,'vine':p.start_vine,'hotel':p.toggle_hotel}[key]()
        except ValueError as exc:self.p.note(str(exc))
        finally:self.launching=False
        if self.running and not self.busy():self.interrupt()

    def finish(self,key,text,stopped=False):
        if not self.running or self.j.active!=key:return
        if stopped or not success(key,text):
            self.interrupt()
            self.show_plan('已停止 · '+text)
            return
        if not self.store(self.j.advance):return
        if not self.j.pending:
            self.running=False
            self.show_plan('队列已完成')
            self.p.note('队列已完成')
        elif self.pause_after:self.interrupt()
        else:self.request_world()

    def tick(self,h):
        self.audio.tick(h)
        idle=not self.busy() and not self.running
        for key in ('training','bindings','profiles','patrol'):
            self.p.pages[key].setEnabled(idle or (key=='patrol' and self.patrol.active))
        if not getattr(self,'ready',False):return
        now=datetime.now()
        if not self.j.blocked and not self.p.config_warning and not getattr(self.p,'pending_command',False):
            try:scheduled=self.j.scheduled(now)
            except OSError:
                self.j.blocked=True
                self.show_plan()
                return
            if scheduled:
                if not idle or self.j.pending or self.p.updates.busy() or QApplication.activeModalWidget():
                    self.p.note('计划任务 · 当前忙碌，本次跳过')
                else:self.start()
        if self.running and self.awaiting:
            stamp=time.monotonic()
            if stamp>=self.awaiting:self.interrupt()
            elif stamp>=self.probe_at and not self.busy() and not self.p.worker.probe:
                self.probe_at=stamp+1.5
                self.p.worker.probe='queue_world'

    def close(self):
        self.running=False
        self.patrol.stop()
        self.audio.close()
