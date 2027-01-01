"""Standalone 排轴 page: named combo scripts for 自动合轴（测试）.

Each axis is one ``<轴名>.json`` under ``runtime/automation/axes/``; the chosen
one is recorded in ``active.json`` and is what the fight reads. The editor
itself was moved here from ``combat_profiles.py`` so the 角色方案 page only
carries portrait templates and guard/dodge rules.
"""
import i18n
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QBoxLayout, QDialog, QFileDialog, QLineEdit,
                               QPlainTextEdit, QSizePolicy, QWidget)
from qfluentwidgets import CheckBox, ComboBox, FlowLayout, FluentIcon as Icon, isDarkTheme

from panel_kit import DARK, LIGHT, Button, caption, dialog_body, label, layout, rule, scroll, split_row, surface
from role_policy import (DEFAULT_AXIS, EXAMPLES, OPENERS,
                         clean_axis_name, clean_script)
from axis_import import LongSkillRequired, preview_axis, read_source, timeline_label
from combo_axis import ROLE_ALIASES
from resource_slots import slot_names


def _script_input():
    edit=QLineEdit()
    # Qt otherwise silently truncates pasted or reloaded scripts at 32,767.
    edit.setMaxLength(2**31-1)
    edit.setProperty('automation',True)
    return edit


def _validation_mark():
    mark=label('',15,True,ink='danger')
    mark.setFixedWidth(22)
    mark.setAlignment(Qt.AlignCenter)
    mark.setAttribute(Qt.WA_TransparentForMouseEvents,False)
    return mark


def _actions(gap=8,margins=(0,0,0,0)):
    # The English toolbar can exceed the page's viewport. Its scroll area
    # deliberately scrolls vertically only.
    row=FlowLayout()
    row.setContentsMargins(*margins)
    row.setHorizontalSpacing(gap)
    row.setVerticalSpacing(gap)
    return row


def _pair(first,second,gap=8):
    group=QWidget()
    row=layout(group,True,gap=gap)
    row.addWidget(first)
    row.addWidget(second)
    return group


class AxisImportDialog(QDialog):
    """Decode locally. No file is written until the page accepts this preview."""

    @staticmethod
    def glass_style(dark,enabled):
        if enabled:return ''
        return """
            QDialog {background:%(canvas)s; color:%(ink)s}
            QPlainTextEdit, QLineEdit {
                color:%(ink)s; background:%(inset)s; border:1px solid %(edge)s;
                border-radius:6px; padding:5px 8px}
            QPlainTextEdit:focus, QLineEdit:focus {border-color:%(blue)s}
            """ % (DARK if dark else LIGHT)

    def __init__(self,parent=None,*,record=False):
        super().__init__(parent)
        title='录制出招（测试）' if record else '导入排轴'
        self.setWindowTitle(i18n.t(title))
        self.session=None
        self.take=None
        self.setStyleSheet(self.glass_style(isDarkTheme(),False))
        available=self.screen().availableGeometry()
        # Keep the recording tools, name editor and confirmation row usable
        # even when the preview is empty and Qt would allow a tiny window.
        self.setMinimumWidth(min(560,available.width()-32))
        compact=available.height()<580
        # Wide, short desktops have room for the recording controls on one row.
        width=840 if record and compact else 740
        self.resize(min(width,available.width()-32),min(625,available.height()-64))
        self.preview=None
        shell=layout(self,margins=(16,10,16,10) if compact else (20,18,20,18),gap=6 if compact else 10)
        # On narrow displays the two import options wrap and leave less
        # vertical room for the preview. Keep both footer buttons pinned.
        needs_height=400 if record else (440 if available.width()<760 else 360)
        outer=dialog_body(self,shell,needs_height)
        outer.addWidget(label(title,20,True))
        if record:
            outer.addWidget(caption('点击开始后，30 秒内切回游戏并进入战斗。确认四人编队后只记录前台游戏的 E、Q、左键和切人，最长 120 秒。按 {hotkey} 或切出游戏即停。'))
            outer.addWidget(caption('仅在本机内存中处理。不会发送游戏输入或保存画面。请先预览，确认后才会保存为新轴。'))
            self.poller=QTimer(self)
            self.poller.setTimerType(Qt.PreciseTimer)
            self.poller.setInterval(12)
            self.poller.timeout.connect(self._record_tick)
            self.record_button=Button('secondary','开始录制',None,self._toggle_recording,32)
            tools,naming=split_row(outer,6)
            tools.addWidget(self.record_button)
            self.repeat=CheckBox()
            i18n.bind_attr(self.repeat,'setText','按顺序循环')
            self.repeat.toggled.connect(self._record_preview)
            tools.addWidget(self.repeat)
        else:
            outer.addWidget(caption('粘贴 B 站白银之城排轴分享链接、SP1 分享码，或选择排轴 JSON。只在本机解析，不访问网址。'))
            self.source=QPlainTextEdit()
            self.source.setPlaceholderText('https://www.bilibili.com/toy/silver-palace-lab/index.html?share=SP1-…')
            self.source.setFixedHeight(52 if compact else 74)
            self.source.textChanged.connect(self.invalidate)
            outer.addWidget(self.source)
            self.include_execution=CheckBox()
            i18n.bind_attr(self.include_execution,'setText','将 B 站处决标记转为 execute（测试）')
            self.include_execution.toggled.connect(self.invalidate)
            self.include_long_skill=CheckBox()
            i18n.bind_attr(self.include_long_skill,'setText','估算长按 E（最长 1.8 秒）')
            self.include_long_skill.toggled.connect(self.invalidate)
            execution,hold=split_row(outer,6)
            execution.addWidget(self.include_execution)
            hold.addWidget(self.include_long_skill)
            tools,naming=split_row(outer,6)
            tools.addWidget(Button('secondary','选择文件',None,self.choose_file,32))
            tools.addWidget(Button('secondary','解析预览',None,self.decode,32))
        tools.addStretch()
        naming.addWidget(label('新轴名称',13,True))
        self.name=QLineEdit()
        self.name.setMinimumWidth(120)
        self.name.setMaximumWidth(200 if compact else 265)
        self.name.textChanged.connect(self.name.setToolTip)
        self.name.textChanged.connect(self.validate)
        naming.addWidget(self.name,1)
        self.details=QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText(i18n.t('解析后可核对编队、出招顺序和需要手动确认的动作。'))
        # Notes appear only after decoding. On short work areas let them
        # share a row with the preview instead of pushing the actions down.
        preview=outer
        if compact:
            preview=layout(None,True,gap=8)
            outer.addLayout(preview,3)
            # The default 192 px editor hint can push a compact preview
            # beneath the pinned actions even with just a few rows.
            self.details.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Ignored)
            self.details.setMinimumHeight(76)
        preview.addWidget(self.details,3)
        self.notes=QPlainTextEdit()
        self.notes.setObjectName('notes')
        self.notes.setReadOnly(True)
        self.notes.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Ignored)
        self.notes.setMinimumHeight(62)
        if not compact:self.notes.setMaximumHeight(115)
        self.notes.hide()
        preview.addWidget(self.notes,2 if compact else 1)
        self.status=label('',13,ink='text' if record else 'danger',wrap=True)
        shell.addWidget(self.status)
        controls=layout(None,True,gap=10)
        shell.addLayout(controls)
        controls.addWidget(caption('将保存为新轴并选用，不覆盖同名文件。'),1)
        controls.addWidget(Button('secondary','取消',None,self.reject))
        self.confirm=Button('go','导入并使用',None,self.accept)
        controls.addWidget(self.confirm)
        self.confirm.setEnabled(False)
        for button in self.findChildren(Button):
            button.setAutoDefault(False)

    def invalidate(self):
        self.preview=None
        self.confirm.setEnabled(False)
        self.details.clear()
        self.notes.clear()
        self.notes.hide()
        self.status.clear()

    def choose_file(self):
        path,_=QFileDialog.getOpenFileName(self,i18n.t('导入排轴'),'','JSON / TXT (*.json *.txt)')
        if not path:return
        self.invalidate()
        try:self.source.setPlainText(read_source(path))
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.decode()

    def decode(self, *, source=None):
        self.invalidate()
        text=self.source.toPlainText() if source is None else source
        execution=self.include_execution.isChecked()
        try:
            preview=preview_axis(text,include_execution=execution,
                                 include_long_skill=self.include_long_skill.isChecked())
        except LongSkillRequired as exc:
            # A clipboard import must open the same opt-in, but never display
            # unrelated clipboard contents or enable an unconfirmed estimate.
            if source is not None:
                try:preview_axis(text,include_execution=execution,include_long_skill=True)
                except ValueError as invalid:
                    self.status.setText(i18n.translate_event(str(invalid)))
                    return
                self.source.setPlainText(text)
            self.status.setText(str(exc))
            return
        except ValueError as exc:
            self.status.setText(i18n.translate_event(str(exc)))
            return
        # Only show clipboard text after it has passed the same checks as a pasted axis.
        if source is not None:self.source.setPlainText(source)
        self.preview=preview
        self._show_preview()

    def _show_preview(self):
        self.name.setText(self.preview.axis['name'])
        self.details.setPlainText('\n'.join(self.preview.lines))
        self.notes.setPlainText('\n'.join('• '+n for n in self.preview.notes))
        self.notes.setVisible(bool(self.preview.notes))
        self.validate()

    def _toggle_recording(self):
        if self.session:
            self.session.close()
            return self._record_tick()
        if not self.parent().recording_allowed():
            self.status.setText(i18n.t('请先停止任务，并在游戏所在桌面录制'))
            return
        from axis_capture import LiveRecording
        try:self.session=LiveRecording.arm()
        except (ValueError,OSError,RuntimeError):
            self.status.setText(i18n.t('请先打开唯一的白银之城游戏窗口'))
            return
        self.invalidate()
        self.take=None
        self.status.setText(i18n.t('等待切回游戏并确认战斗画面和四人编队'))
        self.record_button.setText(i18n.t('停止录制'))
        self.poller.start()

    def _record_tick(self):
        if not self.session:return
        if not self.parent().recording_allowed():
            self.session.close('任务状态已变化，录制结束')
        try:self.session.poll()
        except Exception:self.session.close('游戏窗口或采集状态已变化，录制结束')
        take=self.session.take
        if not take.reason:
            if take.team:
                self.status.setText(i18n.t('录制中 · 已记录 {n} 个动作 · {hotkey} 停止',n=len(take.events)))
            return
        self.poller.stop()
        self.session.close()
        self.session=None
        self.record_button.setText(i18n.t('重新录制'))
        self.take=take
        self._record_preview()

    def _record_preview(self,*_):
        if not self.take or self.session:return
        from axis_record import build_recording
        self.invalidate()
        take=self.take
        reason=i18n.t(take.reason)
        if not take.events:
            self.status.setText(reason+' · '+i18n.t('没有录到完整动作'))
            return
        try:
            self.preview=build_recording(take.team,take.events,name=self.name.text(),
                                         repeat=self.repeat.isChecked(),opener=take.opener)
        except ValueError as exc:
            self.status.setText(reason+' · '+i18n.translate_event(str(exc)))
            return
        self._show_preview()
        self.notes.appendPlainText(reason)
        if take.discarded:
            self.notes.appendPlainText(i18n.t('已忽略 {n} 次不完整或超时的按键',n=take.discarded))
        self.notes.show()

    def done(self,result):
        if self.session:
            self.poller.stop()
            self.session.close()
            self.session=None
            result=QDialog.Rejected
        super().done(result)

    def validate(self):
        if self.preview is None:return
        name,error=clean_axis_name(self.name.text())
        if not error and self.parent() and self.parent().policies._exists(name):
            error='轴名已存在，请换一个名称'
        self.status.setText(i18n.t(error) if error else '')
        self.confirm.setEnabled(not error)


class AxisExamplesDialog(QDialog):
    """Standalone read-only reference of example combo scripts with one-click copy."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t('出招表示例'))
        self.setMinimumWidth(560)
        self.resize(640, 520)
        root=layout(self,margins=(18,16,18,14),gap=10)
        root.addWidget(label('出招表示例',16,True))
        root.addWidget(caption('点击右侧「复制」即可复制脚本，再粘贴到对应角色出招表或入场/兜底脚本中。'))
        area=scroll()
        root.addWidget(area,1)
        body=layout(area.widget(),margins=(2,2,6,2),gap=8)
        body.setAlignment(Qt.AlignTop)
        self.status=label('',12,ink='dim',wrap=True)
        for script,tip in EXAMPLES:
            card=surface('inset')
            cb=layout(card,margins=(12,10,12,10),gap=6)
            cb.addWidget(label(tip,13,True,wrap=True))
            row=layout(None,True,gap=8)
            edit=_script_input()
            edit.setReadOnly(True)
            edit.setText(script)
            edit.setCursorPosition(0)
            row.addWidget(edit,1)
            row.addWidget(Button('secondary','复制',Icon.COPY,lambda _,s=script:self._copy(s),30))
            cb.addLayout(row)
            body.addWidget(card)
        foot=layout(None,True,gap=10)
        foot.addWidget(self.status,1)
        foot.addWidget(Button('secondary','关闭窗口',None,self.accept,30))
        root.addLayout(foot)

    def _copy(self,script):
        QApplication.clipboard().setText(script)
        i18n.bind_attr(self.status,'setText','已复制：{script}',script=script)


class AxisPage(QWidget):
    """The 排轴 settings page, backed by ``role_policy.Policies``."""

    def __init__(self, policies):
        super().__init__()
        self.policies=policies
        self.recording_allowed=lambda:False
        self.policy_rows={}
        self.policy_lines={}
        self.script_rows=[]
        self.policy_show_all=True
        self._pending_axis=None
        self._build()
        self._poll_policy_file()
        i18n.on_change(self._retranslate)
        self._retranslate()

    def _script_row(self,parent,*labels):
        # Keep the error marker next to its input when the label moves above it.
        line=layout(None,True,gap=8)
        parent.addLayout(line)
        self.script_rows.append(line)
        titles=layout(None,True,gap=8)
        for w in labels:titles.addWidget(w)
        titles.addStretch()
        line.addLayout(titles)
        field=layout(None,True,gap=8)
        line.addLayout(field,1)
        return field

    def resizeEvent(self,event):
        super().resizeEvent(event)
        stacked=self.width()<725
        mode=QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight
        for row in self.script_rows:
            if row.direction()!=mode:
                row.setDirection(mode)
                row.setSpacing(3 if stacked else 8)

    def _build(self):
        root=layout(self)
        self.area=scroll()
        root.addWidget(self.area,1)
        outer=layout(self.area.widget(),margins=(22,19,22,16),gap=14)
        outer.setAlignment(Qt.AlignTop)
        outer.addWidget(label('排轴',24,True))
        outer.addWidget(caption(
            '在战斗模式中选择「自动合轴（测试）」即可使用当前轴。普通轴按角色循环出招。角色脚本和兜底都留空时只普攻。'
            'B 站导入轴按原编队顺序执行。完整语法见「自动合轴说明.md」。'))

        # Axis file management: the row that selects which named axis is active.
        card=surface('inset')
        outer.addWidget(card)
        box=layout(card,margins=(14,12,14,12),gap=10)
        header=_actions()
        box.addLayout(header)
        file_title=label('轴文件',15,True)
        file_title.setFixedHeight(32)
        header.addWidget(file_title)
        self.workshop_button=Button('secondary','排轴工坊',None,
                                    lambda:self._import_axis(workshop=True),32)
        header.addWidget(self.workshop_button)
        self.record_button=Button('secondary','录制出招',None,self._record_axis,32)
        header.addWidget(self.record_button)
        self.import_button=Button('secondary','导入排轴',None,self._import_axis,32)
        self.clipboard_button=Button('secondary','从剪贴板导入',None,
                                     lambda:self._import_axis(clipboard=True),32)
        header.addWidget(_pair(self.import_button,self.clipboard_button))
        box.addWidget(caption('轴文件保存在 runtime/automation/axes/，只有「使用中」的一份会在战斗中生效。'))
        pick=_actions()
        box.addLayout(pick)
        active=label('使用中',13,True)
        active.setFixedHeight(30)
        pick.addWidget(active)
        self.axis_select=ComboBox()
        self.axis_select.setMinimumWidth(172)
        self.axis_select.setMaximumWidth(200)
        pick.addWidget(self.axis_select)
        self.axis_select.currentIndexChanged.connect(self._axis_selected)
        pick.addWidget(Button('secondary','新建',None,self._create_axis,30))
        pick.addWidget(Button('secondary','另存为',None,self._duplicate_axis,30))
        pick.addWidget(Button('secondary','重命名',None,self._rename_axis,30))
        pick.addWidget(Button('secondary','删除',None,self._delete_axis,30))
        self.axis_status=label('',12,ink='dim',wrap=True)
        box.addWidget(self.axis_status)
        self.axis_hint=caption()
        box.addWidget(self.axis_hint)
        self._fill_axis_names()

        # The editor itself, in a second card.
        policy=surface('inset')
        outer.addWidget(policy)
        eb=layout(policy,margins=(14,12,14,12),gap=10)
        help_row=layout(None,True,gap=10)
        eb.addLayout(help_row)
        help_row.addWidget(label('出招表',15,True))
        help_row.addStretch()
        self.policy_examples_btn=Button('secondary','查看示例',None,self._open_examples,30)
        help_row.addWidget(self.policy_examples_btn)
        eb.addWidget(caption(
            '指令：E(秒) / Q / holdE(秒) / attack(秒) / wait(秒) / switch(槽位或4位角色ID[,备选]) / '
            'F(槽位或4位角色ID) / execute / l_click / r_click / l_hold(秒) / r_hold(秒) / '
            'jump / dodge / walk(方向, 秒) / keydown(键) / keyup(键) / mousedown / mouseup'))
        eb.addWidget(caption(
            '条件：if_(条件, 指令…) 与 until(条件, 指令)。条件可以是 E、Q、'
            'spend(等待秒, 下降百分点, 资源槽名)、full、empty、slot(百分比, 资源槽名)。'
            'full/empty 看反应釜；slot/spend 看在场角色自己的资源槽，未校准角色不能配置资源槽条件。'
            'if_ 可嵌套，最多三层。'))
        eb.addWidget(caption(
            'switch(1502, 3) 优先切到 1502，角色不在队中才试 3 号位。5/6 是下一位和上一位。'
            'F 和 execute 都等待处决提示。F(2) 切人后再次核对提示，F(5/6) 不可用。'
            '导入或录制的时间轴不执行兜底。'))

        rows=surface('inset')
        eb.addWidget(rows)
        grid=layout(rows,margins=(12,10,12,10),gap=6)
        # The starting slot. Its own setting, so it works even with no scripts.
        open_row=layout(None,True,gap=8)
        grid.addLayout(open_row)
        open_row.addWidget(label('初始切人',13,True))
        self.policy_opener=ComboBox()
        self.policy_opener.setFixedWidth(120)
        i18n.bind_combo(self.policy_opener,[(name,slot) for slot,name in OPENERS])
        self.policy_opener.currentIndexChanged.connect(self._opener_changed)
        open_row.addWidget(self.policy_opener)
        open_row.addWidget(caption('开战时先切到这个槽位，再执行入场与各角色出招表'),1)
        rule(grid)
        # The opener script, which runs once before any role script.
        head=self._script_row(grid,label('入场脚本',13,True))
        self.policy_entry=_script_input()
        i18n.bind_attr(self.policy_entry,'setPlaceholderText','例如 switch(4) —— 开战时先切到 4 号位，留空则不切')
        self.policy_entry.textEdited.connect(self._entry_edited)
        head.addWidget(self.policy_entry,1)
        self.policy_entry_mark=_validation_mark()
        head.addWidget(self.policy_entry_mark)
        rule(grid)
        # Optional shared no-branch script. Kept separate from the role table
        # so clearing every role script leaves it in place.
        fallback_row=self._script_row(grid,label('兜底脚本',13,True))
        self.policy_fallback=_script_input()
        i18n.bind_attr(self.policy_fallback,'setPlaceholderText',
                       '角色无脚本或只含 if_ 且都未命中时执行。留空只普攻')
        i18n.bind_attr(self.policy_fallback,'setToolTip',
                       '例 E, l_click, l_click, switch(5)。清空角色出招表会保留兜底脚本。')
        self.policy_fallback.textEdited.connect(self._fallback_edited)
        fallback_row.addWidget(self.policy_fallback,1)
        self.policy_fallback_mark=_validation_mark()
        fallback_row.addWidget(self.policy_fallback_mark)
        rule(grid)
        # The role table lives in the page's own scroller. A nested ScrollArea
        # would swallow the wheel and stop the whole page from moving, so the
        # rows are added straight to this layout instead.
        table=layout(None,gap=4)
        grid.addLayout(table)
        for rid,row in self.policies.table():
            name=label(row['name'],13,True)
            name.setFixedWidth(112)
            tag=label(row['role'],12,ink='dim')
            tag.setFixedWidth(112)
            line=self._script_row(table,name,tag)
            edit=_script_input()
            edit.setMinimumHeight(32)
            meters=slot_names(rid)
            if meters:
                names=' / '.join(meters)
                i18n.bind_attr(edit,'setToolTip',
                    '可用资源槽 {names}。省略槽名时读取 {primary}。读数不明时不触发条件。',
                    names=names,primary=meters[0])
            else:
                i18n.bind_attr(edit,'setToolTip','该角色尚未校准资源槽，不能使用 slot 或 spend。')
            edit.textEdited.connect(lambda text,r=rid:self._script_edited(r,text))
            line.addWidget(edit,1)
            mark=_validation_mark()
            line.addWidget(mark)
            self.policy_rows[rid]=(edit,mark)
            # Every widget the row owns, so it can be hidden as a unit.
            self.policy_lines[rid]=[name,tag,edit,mark]
        self.policy_status=label('',12,ink='dim',wrap=True)
        eb.addWidget(self.policy_status)

        foot=_actions(margins=(22,10,22,14),gap=10)
        root.addLayout(foot)
        # Hiding unconfigured roles keeps a long table readable. The filter
        # never hides a row the user is editing, or one with an error.
        self.policy_hide=Button('secondary','只看已配置',None,self._toggle_hide,30)
        i18n.bind_attr(self.policy_hide,'setToolTip','隐藏没有出招表的角色，再点一次显示全部')
        foot.addWidget(self.policy_hide)
        foot.addWidget(Button('secondary','清空出招表',None,self._clear_policies,30))
        foot.addWidget(_pair(Button('go','保存出招表',Icon.ACCEPT,self._save_policies,30),
                             Button('secondary','重新读取文件',None,self._reload_policies,30),10))
        # Hand edits to the JSON show up here without restarting the app.
        self.policy_watch=QTimer(self)
        self.policy_watch.setInterval(2000)
        self.policy_watch.timeout.connect(self._poll_policy_file)
        self.policy_watch.start()
        self._fill_policy_widgets()

    # --- axis management ---
    def _record_axis(self,*_):
        if not self.recording_allowed():
            i18n.bind_attr(self.axis_status,'setText','请先停止任务，并在游戏所在桌面录制')
            return
        self._import_axis(record=True)

    def _import_axis(self,*_,record=False,clipboard=False,workshop=False):
        if not self._editing_current_axis():return
        if self.policies.dirty:
            i18n.bind_attr(self.axis_status,'setText','请先保存或重新读取当前出招表')
            return
        original=self._editor_roles
        if workshop:
            from axis_workshop import AxisWorkshopDialog
            dialog=AxisWorkshopDialog(self)
        else:
            dialog=AxisImportDialog(self,record=True) if record else AxisImportDialog(self)
        try:
            if clipboard:
                try:
                    clip=QApplication.clipboard()
                    text=clip.text() if clip is not None else ''
                except (OSError,RuntimeError):
                    i18n.bind_attr(self.axis_status,'setText','无法读取剪贴板，请重新复制或手动粘贴链接')
                    return
                if not text or text.isspace():
                    i18n.bind_attr(self.axis_status,'setText','剪贴板中没有文本，请先在 B 站排轴页点击「复制分享链接」')
                    return
                dialog.decode(source=text)
                if dialog.preview is None and not dialog.source.toPlainText():
                    i18n.bind_attr(self.axis_status,'setText',dialog.status.text())
                    return
            if dialog.exec()!=QDialog.Accepted or not dialog.preview:return
            self._poll_policy_file()
            if original is not self._editor_roles or not self._editing_current_axis():
                i18n.bind_attr(self.axis_status,'setText','当前轴已变化，请重新预览')
                return
            saved=workshop and dialog.saved_name
            if saved:
                error=self.policies.select(saved,expected=dialog.preview.axis)
            else:
                error=self.policies.import_axis(dialog.name.text(),dialog.preview.axis)
            if error:
                i18n.bind_attr(self.axis_status,'setText',error)
                return
            self._fill_axis_names()
            self._fill_policy_widgets()
            message='已切换至「{name}」，战斗将使用这份轴' if saved else '已导入「{name}」，下次启动任务生效'
            i18n.bind_attr(self.axis_status,'setText',message,name=self.policies.name)
        finally:
            dialog.deleteLater()

    def _timeline_hint(self):
        value=self.policies.timeline
        self.policy_fallback.setEnabled(not value)
        edited=self.policies.dirty and self._editor_timed and not value
        self.axis_hint.setVisible(bool(value or edited))
        if value:
            self.axis_hint.setText(timeline_label(value)+'\n'+i18n.t(
                '导入的动作按顺序保存在入场脚本里。修改初始切人、入场脚本或角色出招后，保存时会转为普通轴。'))
        elif edited:
            self.axis_hint.setText(i18n.t('保存后将转为普通轴，移除编队限制、时间刻度和循环设置。重新读取文件可撤销修改。'))

    def _axis_names(self):
        names=self.policies.axis_names()
        # A draft can outlive its source file. Never show another file as
        # active while plan() still reads this editor's saved rotation.
        if self.policies.name not in names and (names or self.policies.dirty):
            names.insert(0,self.policies.name)
        return names

    def _fill_axis_names(self):
        names=self._axis_names()
        with QSignalBlocker(self.axis_select):
            self.axis_select.clear()
            for name in names:
                self.axis_select.addItem(i18n.t(name) if name==DEFAULT_AXIS else name,userData=name)
            self.axis_select.setCurrentIndex(self.axis_select.findData(self.policies.name))
        self.axis_select.setToolTip(self.axis_select.currentText())
        self.axis_select.setEnabled(bool(names))

    def _axis_selected(self,*_):
        name=self.axis_select.currentData()
        if not name or name==self.policies.name:
            return
        error=self.policies.select(name)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            self._fill_axis_names()
            return
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已切换至「{name}」，战斗将使用这份轴',name=name)

    def _prompt_name(self,title,default=''):
        from PySide6.QtWidgets import QInputDialog
        text,ok=QInputDialog.getText(self,i18n.t(title),i18n.t('轴名：'),text=default)
        return text if ok else None

    def _create_axis(self,*_):
        text=self._prompt_name('新建轴')
        if text is None:return
        error=self.policies.create(text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已新建「{name}」并设为使用中',name=clean_axis_name(text)[0])

    def _duplicate_axis(self,*_):
        # A rejected keystroke leaves the last *valid* prefix in Policies.
        # Never turn that prefix into a new active rotation.
        if not self._editing_current_axis() or self._retranslate():return
        source=self._editor_roles
        text=self._prompt_name('另存为',self._editor_axis)
        if text is None or self._editor_roles is not source or not self._sync_draft():return
        error=self.policies.duplicate(text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已另存为「{name}」并设为使用中',name=clean_axis_name(text)[0])

    def _rename_axis(self,*_):
        if not self._editing_current_axis():return
        source=self._editor_roles
        old=self.policies.name
        text=self._prompt_name('重命名轴',old)
        if text is None or self._editor_roles is not source or not self._editing_current_axis():return
        error=self.policies.rename(old,text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        # Renaming preserves the draft, including rejected text in the editor.
        self._editor_axis=self.policies.name
        self._fill_axis_names()
        i18n.bind_attr(self.axis_status,'setText','已重命名为「{name}」',name=clean_axis_name(text)[0])
        self._poll_policy_file()

    def _delete_axis(self,*_):
        if not self._editing_current_axis():return
        source=self._editor_roles
        name=self.policies.name
        if name==DEFAULT_AXIS:
            i18n.bind_attr(self.axis_status,'setText','默认轴不能删除')
            return
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self,i18n.t('删除轴'),i18n.t('确认删除「{name}」？',name=name))!=QMessageBox.Yes:
            return
        if self._editor_roles is not source or not self._editing_current_axis():return
        error=self.policies.delete(name)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已删除「{name}」，已切换至「{active}」',
                       name=name,active=self.policies.name)

    # --- the editor ---
    def _poll_policy_file(self):
        changed=self.policies.reload_if_changed()
        current=self.policies.name
        names=self._axis_names()
        if names!=self._shown_names() or (names and current!=self.axis_select.currentData()):
            self._fill_axis_names()
        other=self.policies.active_name() if self.policies.dirty else current
        if self.policies.issue:
            self._pending_axis=None
            i18n.bind_attr(self.axis_status,'setText',self.policies.issue)
        elif other!=current:
            self._pending_axis=other
            self._show_pending_axis()
        elif changed or not self._same_source():
            # plan() may already have reloaded the selection before our timer.
            self._fill_policy_widgets()
            i18n.bind_attr(self.axis_status,'setText','检测到文件被外部修改，已重新读取')
        elif self._pending_axis is not None:
            self._pending_axis=None
            i18n.bind_attr(self.axis_status,'setText','')

    def _show_pending_axis(self):
        def display(name):
            return i18n.t(name) if name==DEFAULT_AXIS else name
        i18n.bind_attr(self.axis_status,'setText',
            '外部已切换至「{other}」。当前仍使用「{current}」的已保存脚本，保存草稿或重新读取后切换。',
            other=display(self._pending_axis),current=display(self.policies.name))

    def _shown_names(self):
        return [self.axis_select.itemData(i) for i in range(self.axis_select.count())]

    def _reload_policies(self,*_):
        if not self.policies.load():
            i18n.bind_attr(self.axis_status,'setText',self.policies.issue)
            return
        i18n.bind_attr(self.axis_status,'setText','')
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.policy_status,'setText','已重新读取文件')

    def _fill_policy_widgets(self):
        self._editor_axis=self.policies.name
        # Policies.load replaces the table even on same-name reloads. Edits
        # and saves mutate it in place, so they should never reset the fields.
        self._editor_roles=self.policies.roles
        self._editor_timed=bool(self.policies.timeline)
        self._pending_axis=None
        i18n.bind_attr(self.policy_status,'setText','')
        with QSignalBlocker(self.policy_entry):
            self.policy_entry.setText(self.policies.entry)
            self.policy_entry.setCursorPosition(0)
        self.policy_entry_mark.setText('')
        self.policy_entry_mark.setToolTip('')
        with QSignalBlocker(self.policy_fallback):
            self.policy_fallback.setText(self.policies.fallback)
            self.policy_fallback.setCursorPosition(0)
        self.policy_fallback_mark.setText('')
        self.policy_fallback_mark.setToolTip('')
        with QSignalBlocker(self.policy_opener):
            self.policy_opener.setCurrentIndex(
                max(0,self.policy_opener.findData(self.policies.opener)))
        for rid,row in self.policies.table():
            widgets=self.policy_rows.get(rid)
            if widgets is None:
                continue
            edit,mark=widgets
            with QSignalBlocker(edit):
                edit.setText(row['script'])
                edit.setCursorPosition(0)
            mark.setText('')
            mark.setToolTip('')
        self._retranslate()
        self._filter_policy_rows()

    def _role_placeholder(self,rid):
        alias=ROLE_ALIASES.get(rid)
        other=self.policies.roles.get(alias)
        if other and other['script']:
            hint=i18n.t('留空时使用 {name} 的出招表',name=i18n.t(other['name']))
        elif self.policies.fallback:
            hint=i18n.t('留空时使用兜底脚本')
        else:
            hint=i18n.t('留空 = 只普攻')
        meters=slot_names(rid)
        if meters:
            hint+=' · '+i18n.t('资源槽 {names}',names=' / '.join(meters))
        return hint

    def _retranslate(self):
        self._timeline_hint()
        for rid,(edit,_) in self.policy_rows.items():
            edit.setPlaceholderText(self._role_placeholder(rid))
        # Never refill an editor on a language change: it may contain unsaved
        # invalid input. Only its validation marker and tooltip are localized.
        for i in range(self.axis_select.count()):
            if self.axis_select.itemData(i)==DEFAULT_AXIS:
                self.axis_select.setItemText(i,i18n.t(DEFAULT_AXIS))
        self.axis_select.setToolTip(self.axis_select.currentText())
        if self._pending_axis is not None:
            self._show_pending_axis()
        errors=[]
        for rid,(edit,mark) in [(None,(self.policy_entry,self.policy_entry_mark)),
                                ('fallback',(self.policy_fallback,self.policy_fallback_mark)),
                                *self.policy_rows.items()]:
            if rid=='fallback':
                error=('时间轴不能同时包含兜底脚本' if self.policies.timeline and edit.text().strip()
                       else clean_script(edit.text())[1])
            else:
                error=clean_script(edit.text(),rid=rid)[1]
            mark.setText('!' if error else '')
            mark.setToolTip(i18n.translate_event(error) if error else '')
            if error:
                name=i18n.t('兜底脚本') if rid=='fallback' else i18n.t(
                    self.policies.roles[rid]['name'] if rid else '入场脚本')
                errors.append(name+' · '+i18n.translate_event(error))
        if errors:
            i18n.bind_attr(self.policy_status,'setText',' · '.join(errors[:2]))
        return errors

    def _toggle_hide(self,*_):
        self.policy_show_all=not self.policy_show_all
        i18n.bind_attr(self.policy_hide,'setText','显示全部' if self.policy_show_all else '只看已配置')
        self._filter_policy_rows()

    def _filter_policy_rows(self):
        """Hide rows with nothing configured, keeping the ones being edited.

        A row stays visible when it has a script, when the user has typed in it
        without saving, or when it shows a validation error, so the filter can
        never hide work in progress.
        """
        show_all=getattr(self,'policy_show_all',False)
        for rid,widgets in getattr(self,'policy_lines',{}).items():
            edit,mark=self.policy_rows[rid]
            configured=bool((edit.text() or '').strip())
            invalid=bool(mark.text())
            visible=show_all or configured or invalid
            for w in widgets:
                w.setVisible(visible)

    def _opener_changed(self,*_):
        if not self._editing_current_axis():return
        slot=self.policy_opener.currentData()
        self.policies.set_opener(slot)
        self._timeline_hint()
        i18n.bind_attr(self.policy_status,'setText',
            '初始切人已修改，点「保存出招表」写入文件' if slot
            else '初始切人：不切，点「保存出招表」写入文件')

    def _entry_edited(self,text):
        if not self._editing_current_axis():return
        self._draft_edited(self.policies.set_entry(text))

    def _fallback_edited(self,text):
        if not self._editing_current_axis():return
        self._draft_edited(self.policies.set_fallback(text))

    def _script_edited(self,rid,text):
        if not self._editing_current_axis():return
        self._draft_edited(self.policies.set_script(rid,text))

    def _draft_edited(self,error):
        if error and not self.policies.dirty:
            # Even a first, invalid paste is an unsaved edit. Keep the current
            # opener in the draft so plan() and the timer both defer reloads.
            self.policies.set_opener(self.policy_opener.currentData())
        if not self._retranslate():
            i18n.bind_attr(self.policy_status,'setText','已修改，点「保存出招表」写入文件')

    def _open_examples(self,*_):
        AxisExamplesDialog(self).exec()

    def _same_source(self):
        return self._editor_axis==self.policies.name and self._editor_roles is self.policies.roles

    def _editing_current_axis(self):
        if not self._same_source():
            self._poll_policy_file()
            return False
        return True

    def _sync_draft(self):
        if not self._editing_current_axis() or self._retranslate():return False
        if self.policy_opener.currentData()!=self.policies.opener:
            self.policies.set_opener(self.policy_opener.currentData())
        if self.policy_entry.text().strip()!=self.policies.entry:
            self.policies.set_entry(self.policy_entry.text())
        if self.policy_fallback.text().strip()!=self.policies.fallback:
            self.policies.set_fallback(self.policy_fallback.text())
        for rid,(edit,mark) in self.policy_rows.items():
            if edit.text().strip()!=self.policies.roles[rid]['script']:
                self.policies.set_script(rid,edit.text())
        return True

    def _save_policies(self,*_):
        if not self._sync_draft():return
        ok=self.policies.save()
        self._timeline_hint()
        i18n.bind_attr(self.policy_status,'setText',
                       '已保存至「{name}」，下次启动助手任务生效' if ok else '保存失败，请检查文件状态',
                       name=self.policies.name)
        self._poll_policy_file()
        self._filter_policy_rows()

    def _clear_policies(self,*_):
        from PySide6.QtWidgets import QMessageBox
        if not self._editing_current_axis():return
        source=self._editor_roles
        if QMessageBox.question(self,i18n.t('清空全部'),i18n.t('清空入场脚本和角色出招表？初始切人和兜底脚本会保留。'))!=QMessageBox.Yes:
            return
        if self._editor_roles is not source or not self._editing_current_axis():return
        # Do not save the last valid prefix of an invalid fallback draft.
        if self.policies.set_fallback(self.policy_fallback.text()):
            self._retranslate()
            return
        ok=self.policies.clear()
        self._timeline_hint()
        self.policy_entry.clear()
        self.policy_entry_mark.setText('')
        for rid,(edit,mark) in self.policy_rows.items():
            edit.clear()
            mark.setText('')
            mark.setToolTip('')
        i18n.bind_attr(self.policy_status,'setText','已清空全部出招表' if ok else '清空失败，请检查文件状态')
        self._poll_policy_file()
        self._filter_policy_rows()
