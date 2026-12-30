"""Local records and opt-in delivery of fixed task results, with shared alert limits."""
from pathlib import Path
import json
import re
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QWidget
from qfluentwidgets import ComboBox
import shiboken6

from config_store import atomic_write_text
from diagnostics import redact_delivery
from task_plan import success
from notification_push import CHANNELS, CHOICES, DEFAULTS as FIELD_DEFAULTS, DESKTOP, FIELD_LABELS, FIELDS, PushChannels
from panel_kit import Button, caption, label, layout, rule, scroll, surface, toggle
import i18n

FILE='notifications.json'
KINDS=('success','failure','manual')
LABELS={'success':'任务完成','failure':'任务失败','manual':'需要用户接管'}
HINTS={
    'success':'任务正常完成时提醒。',
    'failure':'任务失败或连续重试暂停时提醒。',
    'manual':'登录、协议确认或需要手动处理时提醒。',
}
DEFAULTS={kind:True for kind in KINDS}
DEDUPE_SECONDS=300
RATE_SECONDS=30
MAX_RECORDS=50

_EMAIL=re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PHONE=re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)')
_IDCARD=re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')
_LABELED=re.compile(
    r'(账号|帐号|用户名|通行证|手机号|手机|邮箱|验证码|密码|QQ号|微信号|account|uid)'
    r'\s*(?:[:：=]|是|为)?\s*([A-Za-z0-9_.@+-]{3,})', re.IGNORECASE)


def redact(text):
    """Remove account names, phone numbers, emails and similar private values."""
    value=redact_delivery(text or '')
    value=_EMAIL.sub('***',value)
    value=_PHONE.sub('***',value)
    value=_IDCARD.sub('***',value)
    return _LABELED.sub(r'\1：***',value)


def read_notifications(path):
    """Read settings and recent records; missing or corrupt files use defaults."""
    settings=dict(DEFAULTS)
    records=[]
    try:
        path=Path(path) if path is not None else None
        if path is None or not path.is_file():
            return settings,records
        data=json.loads(path.read_text(encoding='utf8'))
    except (OSError,TypeError,ValueError,UnicodeError):
        return settings,records
    if not isinstance(data,dict):
        return settings,records
    raw_settings=data.get('settings',data.get('switches'))
    if isinstance(raw_settings,dict):
        for kind in KINDS:
            if type(raw_settings.get(kind)) is bool:
                settings[kind]=raw_settings[kind]
    raw_records=data.get('records',data.get('recent',[]))
    if not isinstance(raw_records,list):
        return settings,records
    now=time.time()
    for raw in raw_records:
        if not isinstance(raw,dict) or raw.get('kind') not in KINDS:
            continue
        stamp=raw.get('stamp')
        # Reject NaN, infinities, unrepresentable integers and future dates
        # before localtime() or deduplication can use a damaged record.
        if type(stamp) not in (int,float) or not 0<stamp<=now:
            stamp=0.0
        count=raw.get('count',1)
        if type(count) is not int or count<1:
            count=1
        shown=raw.get('time')
        if not isinstance(shown,str) or not re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d',shown):
            try:shown=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(stamp)) if stamp else ''
            except (OSError,OverflowError,ValueError):shown=''
        records.append(dict(kind=raw['kind'],title=redact(raw.get('title','')),
                            text=redact(raw.get('text','')),time=shown,
                            stamp=float(stamp),count=count))
    return settings,records[-MAX_RECORDS:]


def write_notifications(path,settings,records):
    """Validate and atomically write notification settings and records."""
    data={'settings':{kind:bool(settings.get(kind,DEFAULTS[kind])) for kind in KINDS},
          'records':list(records)}
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))


class PushRow(QWidget):
    """A blank editor. Saved addresses and tokens are never put back on screen."""
    def __init__(self,push,channel,title):
        super().__init__()
        self.push=push
        self.channel=channel
        self.fields={}
        box=layout(self,margins=(0,3,0,3),gap=6)
        controls=layout(None,True,gap=8)
        controls.addWidget(label(title,14,True,wrap=True))
        self.status=caption('',tr=False)
        controls.addWidget(self.status,1)
        self.edit=Button('secondary','配置',slot=self.configure)
        self.remove=Button('secondary','停用并删除',slot=self.disable)
        controls.addWidget(self.edit)
        controls.addWidget(self.remove)
        box.addLayout(controls)
        self.editor=QWidget()
        editor=layout(self.editor,gap=6)
        self.consent=None
        if channel=='onebot':
            editor.addWidget(caption('仅连接 127.0.0.1。请填写本机 OneBot 11 正向 HTTP 服务的实际端口。'))
        if channel=='smtp':
            editor.addWidget(caption('如需登录，请同时填写用户名和密码并开启 TLS。端口 465 使用隐式 TLS。'))
        if channel in DESKTOP:
            editor.addWidget(caption('会切换聊天窗口、使用剪贴板并可能清空未发送的草稿。请使用唯一昵称，避免同名误发。'))
            line=layout(None,True,gap=8)
            self.consent=toggle(False,'允许操作聊天窗口')
            line.addWidget(self.consent)
            line.addWidget(label('允许操作聊天窗口',13,True),1)
            editor.addLayout(line)
        for key in FIELDS[channel]:
            self.field(editor,key)
        controls=layout(None,True,gap=8)
        controls.addStretch(1)
        controls.addWidget(Button('go','保存并启用',slot=self.enable))
        editor.addLayout(controls)
        self.editor.hide()
        box.addWidget(self.editor)
        self.refresh()
        push.finished.connect(self.result)

    def field(self,editor,key):
        hint=FIELD_LABELS[key]
        default=FIELD_DEFAULTS[key]
        choices=CHOICES.get(key)
        line=layout(None,True,gap=8)
        line.addWidget(label(hint,13,wrap=True),2)
        if choices:
            field=ComboBox()
            i18n.bind_combo(field,choices)
            field.setCurrentIndex(field.findData(default))
        else:
            field=QLineEdit()
            field.setMaxLength(1024)
            if default:
                field.setText(str(default))
            else:
                field.setEchoMode(QLineEdit.Password)
            i18n.bind_attr(field,'setPlaceholderText',hint)
        field.setMinimumHeight(32)
        i18n.bind_attr(field,'setAccessibleName',hint)
        self.fields[key]=field
        line.addWidget(field,3)
        editor.addLayout(line)

    def refresh(self,hint=''):
        active=self.push.enabled(self.channel)
        self.remove.setEnabled(active)
        i18n.bind_attr(self.status,'setText',hint or ('已启用' if active else '未启用'))

    def finish(self):
        for key,field in self.fields.items():
            default=FIELD_DEFAULTS[key]
            if isinstance(field,ComboBox):
                field.setCurrentIndex(field.findData(default))
            else:
                field.setText(str(default))
        if self.consent is not None:
            self.consent.setChecked(False)
        self.editor.hide()
        i18n.bind_attr(self.edit,'setText','配置')
        self.refresh()

    def configure(self):
        if self.editor.isHidden():
            self.editor.show()
            i18n.bind_attr(self.edit,'setText','取消')
        else:self.finish()

    def enable(self):
        consent=self.consent is not None and self.consent.isChecked()
        if self.consent is not None and not consent:
            self.refresh('请先确认允许操作聊天窗口。')
            return
        values={key:field.currentData() if isinstance(field,ComboBox) else field.text()
                for key,field in self.fields.items()}
        try:
            self.push.save(self.channel,values,desktop_confirmed=consent)
        except ValueError:
            self.refresh('格式有误，原配置未更改。')
        except Exception:
            self.refresh('保存失败，原配置未更改。')
        else:self.finish()

    def disable(self):
        try:self.push.save(self.channel,None)
        except OSError:self.refresh('删除失败，请检查文件权限。')
        else:self.finish()

    def result(self,channel,revision,ok):
        if channel==self.channel and revision==self.push.revision[channel]:
            self.refresh('最近一次推送成功' if ok else '推送失败，请检查配置或网络。')


class Notifications:
    """Notification switches and recent records backed by folder/notifications.json."""
    def __init__(self,panel,folder:Path):
        self.panel=panel
        self.folder=Path(folder) if folder is not None else None
        self.push=PushChannels(self.folder)
        self.settings=dict(DEFAULTS)
        self.records=[]
        self.toggles={}
        self.status_label=None
        self.records_box=None
        self._last_alert={}
        self._page=None
        self._i18n_cb=self._on_language_change
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def recent(self):
        return self.records

    @property
    def page(self):
        if self._page is None:
            self._build()
        return self._page

    @staticmethod
    def classify(text):
        """Classify real task-end text as success, failure, manual or empty."""
        text=str(text or '').strip()
        if not text:
            return ''
        # Intentional stops from F8 or the stop button never notify.
        if text.startswith(('日常已停止','已停止进入游戏','已停止咖啡工坊','已停止红藤秘弈',
                            '已停止日常','事务已停止','事务停止 · 已停止',
                            '事务停止 · 事务已停止','希尔伯特旅馆已停止')):
            return ''
        if text.startswith(('正在','等待游戏','等待官方启动器','等待有效','等待旧游戏',
                            '已启动','已暂停','已等待','已确认更新','已点击','已发送',
                            '日常暂停 ·','请保持目标窗口')):
            return ''
        # Retry exhaustion is a failure even if the last reason mentions manual action.
        if '连续重试' in text and ('仍失败' in text or '已暂停' in text):
            return 'failure'
        if text.startswith(('培养目标需核对','首通推进 · 余额或预算不足')) or '手动' in text:
            return 'manual'
        if text.endswith('，已保留助手'):
            return 'failure'
        if text.startswith(('日常结束 ·','已进入大世界 · 任务完成','队列已完成')):
            return 'success'
        if '已退房并返回大世界' in text:
            return 'success'
        if success('coffee',text):
            return 'success'
        if text.startswith(('已达到开局次数','没有后续已解锁角色',
                            '已用完体力预算','空闲行程剩余')) and '失败' not in text:
            return 'success'
        if any(token in text for token in (
                '失败','出错','错误','异常','超时','中止','权限','仅可识别','已停止',
                '未确认','未找到','未出现','未进入','未解锁','未返回','未核实','未完成',
                '未开局','未退出','未继续','未点击','未识别','未能','无法','冲突','不符',
                '不一致','未通过','未开启','未勾选','未选择','未保存','多个游戏','窗口已变化',
                '没有退出','旧客户端','请先','请核对','请检查')):
            return 'failure'
        return ''

    def load(self):
        self.settings,self.records=read_notifications(self.path)
        self._last_alert={}
        for record in self.records:
            kind=record['kind']
            self._last_alert[kind]=max(self._last_alert.get(kind,0.0),record['stamp'])
        if self._page is not None:
            self._sync()
            self._refresh()
            self._message('已读取本地通知设置和记录。')
        return self.settings,self.records

    def save(self):
        return self._write(self.settings,self.records)

    def set_enabled(self,kind,enabled):
        if kind not in KINDS:
            return False
        candidate=dict(self.settings)
        candidate[kind]=bool(enabled)
        if not self._write(candidate,self.records):
            return False
        self.settings=candidate
        if self._page is not None:
            self._sync()
            self._message('通知开关已保存。')
        return True

    def publish(self,kind,title,text):
        """Record one notification; return True only when a real alert should fire."""
        kind=str(kind or '').strip().lower()
        if kind not in KINDS or not self.settings.get(kind,True):
            return False
        clean_title=redact(title)
        clean_text=redact(text)
        if not clean_title and not clean_text:
            return False
        now=time.time()
        shown=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(now))
        candidate=[dict(record) for record in self.records]
        for record in reversed(candidate):
            if (record['kind']==kind and record['title']==clean_title
                    and record['text']==clean_text):
                if record['stamp'] and 0<=now-record['stamp']<DEDUPE_SECONDS:
                    record['count']=record.get('count',1)+1
                    record['stamp']=now
                    record['time']=shown
                    if not self._write(self.settings,candidate):
                        return False
                    self.records=candidate
                    self._refresh()
                    return False
                break
        last=self._last_alert.get(kind)
        if last and 0<=now-last<RATE_SECONDS:
            return False
        candidate.append(dict(kind=kind,title=clean_title,text=clean_text,
                              time=shown,stamp=now,count=1))
        candidate=candidate[-MAX_RECORDS:]
        if not self._write(self.settings,candidate):
            return False
        self.records=candidate
        self._last_alert[kind]=now
        self._refresh()
        self.push.publish(kind,clean_title)
        return True

    def _write(self,settings,records):
        path=self.path
        if path is None:
            return True
        try:
            write_notifications(path,settings,records)
        except (OSError,TypeError,ValueError):
            return False
        return True

    def _toggle_changed(self,kind,checked):
        if self.settings.get(kind)==bool(checked):
            return
        if not self.set_enabled(kind,checked):
            self._sync()
            self._message('保存失败，通知开关未更改。')

    def _sync(self):
        for kind,widget in self.toggles.items():
            widget.blockSignals(True)
            widget.setChecked(bool(self.settings.get(kind,True)))
            widget.blockSignals(False)

    def _message(self,text):
        if self.status_label is not None and shiboken6.isValid(self.status_label):
            i18n.bind_attr(self.status_label,'setText',text)

    def _on_language_change(self):
        if self._page is None or not shiboken6.isValid(self._page):
            return
        if self.records_box is None or not shiboken6.isValid(self.records_box):
            return
        self._refresh()

    def _refresh(self):
        if self.records_box is None or not shiboken6.isValid(self.records_box):
            return
        while self.records_box.count():
            item=self.records_box.takeAt(0)
            widget=item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if not self.records:
            self.records_box.addWidget(caption('暂无通知记录。'))
            return
        for index,record in enumerate(reversed(self.records)):
            if index:
                rule(self.records_box)
            holder=QWidget()
            box=layout(holder,gap=3)
            line=layout(None,True,gap=8)
            line.addWidget(label(LABELS.get(record['kind'],record['kind']),12,ink='chip'))
            line.addWidget(label(i18n.translate_event(record.get('title','')),14,True,elide=True,tr=False),1)
            if record.get('count',1)>1:
                line.addWidget(label(f"×{record['count']}",12,ink='count',tr=False))
            line.addWidget(label(record.get('time',''),12,ink='dim',tr=False))
            box.addLayout(line)
            if record.get('text'):
                box.addWidget(label(i18n.translate_event(record['text']),13,ink='dim',wrap=True,tr=False))
            self.records_box.addWidget(holder)

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('通知',22,True))
        notice=surface('inset')
        body.addWidget(notice)
        notice_box=layout(notice,margins=(14,12,14,12),gap=8)
        notice_box.addWidget(label('分类开关同时控制本机提醒和已启用的推送。',13,True,wrap=True))
        notice_box.addWidget(caption('最近通知保存在本机。相同通知在五分钟内合并，同类提醒至少间隔 30 秒。'))
        body.addWidget(label('分类提醒',15,True))
        rows=surface('inset')
        body.addWidget(rows)
        rows_box=layout(rows,margins=(12,6,12,6),gap=0)
        self.toggles={}
        for index,kind in enumerate(KINDS):
            if index:
                rule(rows_box)
            holder=QWidget()
            line=layout(holder,True,(2,8,2,8),12)
            texts=layout(None,gap=1)
            texts.addWidget(label(LABELS[kind],14,True))
            texts.addWidget(caption(HINTS[kind]))
            line.addLayout(texts,1)
            switch=toggle(self.settings[kind],LABELS[kind])
            switch.checkedChanged.connect(lambda checked,k=kind:self._toggle_changed(k,checked))
            self.toggles[kind]=switch
            line.addWidget(switch,0,Qt.AlignVCenter)
            rows_box.addWidget(holder)
        body.addWidget(label('任务推送（默认关闭）',15,True))
        push_panel=surface('inset')
        body.addWidget(push_panel)
        channels=layout(push_panel,margins=(14,12,14,12),gap=8)
        channels.addWidget(caption('仅推送任务名和结果。配置由当前 Windows 用户加密保存，保存时不发送消息。'))
        for key,(_,_,title) in CHANNELS.items():
            rule(channels)
            channels.addWidget(PushRow(self.push,key,title))
        self.hint_label=label('最近通知',15,True)
        body.addWidget(self.hint_label)
        records_panel=surface('inset')
        body.addWidget(records_panel)
        self.records_box=layout(records_panel,margins=(12,6,12,6),gap=0)
        self.status_label=caption('通知记录仅保存在本机。')
        body.addWidget(self.status_label)
        i18n.on_change(self._i18n_cb)
        self._refresh()
