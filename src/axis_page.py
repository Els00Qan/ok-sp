"""Standalone 排轴 page: named combo scripts for 自动合轴（测试）.

Each axis is one ``<轴名>.json`` under ``runtime/automation/axes/``; the chosen
one is recorded in ``active.json`` and is what the fight reads. The editor
itself was moved here from ``combat_profiles.py`` so the 角色方案 page only
carries portrait templates and guard/dodge rules.
"""
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QWidget
from qfluentwidgets import ComboBox, FluentIcon as Icon

from panel_kit import Button, caption, label, layout, rule, scroll, surface
from role_policy import (DEFAULT_AXIS, EXAMPLES, MAX_SCRIPT, OPENERS,
                         clean_axis_name)


class AxisPage(QWidget):
    """The 排轴 settings page, backed by ``role_policy.Policies``."""

    def __init__(self, policies):
        super().__init__()
        self.policies=policies
        self.policy_rows={}
        self.policy_lines={}
        self.policy_show_all=False
        self._build()
        self._poll_policy_file()

    def _build(self):
        outer=layout(self,margins=(22,19,22,24),gap=14)
        outer.setAlignment(Qt.AlignTop)
        outer.addWidget(label('排轴',24,True))
        outer.addWidget(caption(
            '「战斗模式」选择「自动合轴（测试）」时按四人头像分别处理，不限定编队，'
            '按「使用中」的轴执行。每行一个出招表，角色上场后按它执行，执行完从头循环；'
            '留空表示该角色只普攻、不切人。完整语法见工作目录「自动合轴说明.md」。'))

        # Axis file management: the row that selects which named axis is active.
        card=surface('inset')
        outer.addWidget(card)
        box=layout(card,margins=(14,12,14,12),gap=10)
        box.addWidget(label('轴文件',15,True))
        box.addWidget(caption(
            '每个轴单独保存为 runtime/automation/axes/<轴名>.json；'
            '可保存多份并命名，同一时刻只有「使用中」的一份供给战斗。'))
        pick=layout(None,True,gap=8)
        box.addLayout(pick)
        pick.addWidget(label('使用中',13,True))
        self.axis_select=ComboBox()
        self.axis_select.setFixedWidth(200)
        pick.addWidget(self.axis_select)
        self.axis_select.currentIndexChanged.connect(self._axis_selected)
        pick.addWidget(Button('secondary','新建',None,self._create_axis,30))
        pick.addWidget(Button('secondary','另存为',None,self._duplicate_axis,30))
        pick.addWidget(Button('secondary','重命名',None,self._rename_axis,30))
        pick.addWidget(Button('secondary','删除',None,self._delete_axis,30))
        pick.addStretch()
        self.axis_status=label('',12,ink='dim',wrap=True)
        box.addWidget(self.axis_status)
        self._fill_axis_names()

        # The editor itself, in a second card.
        policy=surface('inset')
        outer.addWidget(policy)
        eb=layout(policy,margins=(14,12,14,12),gap=10)
        eb.addWidget(label('出招表',15,True))
        help_row=layout(None,True,gap=10)
        eb.addLayout(help_row)
        help_row.addWidget(caption(
            '指令：E(秒) / Q / holdE(秒) / attack(秒) / wait(秒) / switch(1-4) / '
            'l_click / r_click / l_hold(秒) / r_hold(秒) / jump / walk(方向, 秒) / '
            'keydown(键) / keyup(键) / mousedown / mouseup / arc'))
        help_row.addStretch()
        self.policy_example=ComboBox()
        self.policy_example.setFixedWidth(300)
        self.policy_example.addItem('插入示例…',userData='')
        for text,tip in EXAMPLES:
            self.policy_example.addItem(tip,userData=text)
        help_row.addWidget(self.policy_example)
        eb.addWidget(caption(
            '条件：if_(条件, 指令…) 与 until(条件, 指令…)。条件可以是 E、Q、'
            'spend(等待秒, 下降百分点, 资源槽名)、full、empty、slot(百分比, 资源槽名)。'
            'full/empty 看反应釜；slot/spend 看在场角色自己的资源槽，未校准的角色该条件不成立。'
            'if_ 可嵌套，最多四层。'))

        rows=surface('inset')
        eb.addWidget(rows)
        grid=layout(rows,margins=(12,10,12,10),gap=6)
        # The starting slot. Its own setting, so it works even with no scripts.
        open_row=layout(None,True,gap=8)
        grid.addLayout(open_row)
        open_row.addWidget(label('初始切人',13,True))
        self.policy_opener=ComboBox()
        self.policy_opener.setFixedWidth(120)
        for slot,name in OPENERS:
            self.policy_opener.addItem(name,userData=slot)
        self.policy_opener.currentIndexChanged.connect(self._opener_changed)
        open_row.addWidget(self.policy_opener)
        open_row.addWidget(caption('开战时先切到这个槽位，再执行入场与各角色出招表'))
        open_row.addStretch()
        rule(grid)
        # The opener script, which runs once before any role script.
        head=layout(None,True,gap=8)
        grid.addLayout(head)
        head.addWidget(label('入场脚本',13,True))
        self.policy_entry=QLineEdit()
        self.policy_entry.setPlaceholderText('例如 switch(4) —— 开战时先切到 4 号位，留空则不切')
        self.policy_entry.setMaxLength(MAX_SCRIPT)
        self.policy_entry.textEdited.connect(self._entry_edited)
        head.addWidget(self.policy_entry,1)
        self.policy_entry_mark=label('',12,ink='dim')
        self.policy_entry_mark.setFixedWidth(26)
        head.addWidget(self.policy_entry_mark)
        rule(grid)
        # The role table lives in the page's own scroller. A nested ScrollArea
        # would swallow the wheel and stop the whole page from moving, so the
        # rows are added straight to this layout instead.
        table=layout(None,gap=4)
        grid.addLayout(table)
        for rid,row in self.policies.table():
            line=layout(None,True,gap=8)
            table.addLayout(line)
            name=label(row['name'],13,True)
            name.setFixedWidth(96)
            line.addWidget(name)
            tag=label(row['role'],12,ink='dim')
            tag.setFixedWidth(78)
            line.addWidget(tag)
            edit=QLineEdit(row['script'])
            edit.setPlaceholderText('留空 = 只普攻')
            edit.setMaxLength(MAX_SCRIPT)
            edit.textEdited.connect(lambda text,r=rid:self._script_edited(r,text))
            line.addWidget(edit,1)
            mark=label('',12,ink='dim')
            mark.setFixedWidth(26)
            line.addWidget(mark)
            self.policy_rows[rid]=(edit,mark)
            # Every widget the row owns, so it can be hidden as a unit.
            widgets=[line.itemAt(i).widget() for i in range(line.count())]
            self.policy_lines[rid]=[w for w in widgets if w is not None]
        self.policy_status=label('',12,ink='dim',wrap=True)
        eb.addWidget(self.policy_status)

        foot=layout(None,True,gap=10)
        eb.addLayout(foot)
        # Hiding unconfigured roles keeps a long table readable. The filter
        # never hides a row the user is editing, or one with an error.
        self.policy_hide=Button('secondary','只看已配置',None,self._toggle_hide,30)
        self.policy_hide.setToolTip('隐藏没有出招表的角色，再点一次显示全部')
        foot.addWidget(self.policy_hide)
        foot.addWidget(Button('secondary','清空全部',None,self._clear_policies,30))
        foot.addWidget(Button('go','保存出招表',Icon.ACCEPT,self._save_policies,30))
        foot.addWidget(Button('secondary','重新读取文件',None,self._reload_policies,30))
        foot.addStretch()
        self.policy_example.currentIndexChanged.connect(self._insert_example)
        # Hand edits to the JSON show up here without restarting the app.
        self.policy_watch=QTimer(self)
        self.policy_watch.setInterval(2000)
        self.policy_watch.timeout.connect(self._poll_policy_file)
        self.policy_watch.start()
        self._fill_policy_widgets()

    # --- axis management ---
    def _fill_axis_names(self):
        names=self.policies.axis_names()
        active=self.policies.active_name()
        with QSignalBlocker(self.axis_select):
            self.axis_select.clear()
            for name in names:
                self.axis_select.addItem(name,userData=name)
            self.axis_select.setCurrentIndex(max(0,self.axis_select.findData(active)))
        self.axis_select.setEnabled(bool(names))

    def _axis_selected(self,*_):
        name=self.axis_select.currentData()
        if not name or name==self.policies.name:
            return
        error=self.policies.select(name)
        if error:
            self.axis_status.setText(error)
            self._fill_axis_names()
            return
        self._fill_policy_widgets()
        self.axis_status.setText(f'已切换至「{name}」，战斗将使用这份轴')

    def _prompt_name(self,title,default=''):
        from PySide6.QtWidgets import QInputDialog
        text,ok=QInputDialog.getText(self,title,'轴名：',text=default)
        return text if ok else None

    def _create_axis(self,*_):
        text=self._prompt_name('新建轴')
        if text is None:return
        error=self.policies.create(text)
        if error:
            self.axis_status.setText(error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        self.axis_status.setText(f'已新建「{clean_axis_name(text)[0]}」并设为使用中')

    def _duplicate_axis(self,*_):
        text=self._prompt_name('另存为',self.policies.name)
        if text is None:return
        error=self.policies.duplicate(text)
        if error:
            self.axis_status.setText(error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        self.axis_status.setText(f'已另存为「{clean_axis_name(text)[0]}」并设为使用中')

    def _rename_axis(self,*_):
        old=self.policies.name
        text=self._prompt_name('重命名轴',old)
        if text is None:return
        error=self.policies.rename(old,text)
        if error:
            self.axis_status.setText(error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        self.axis_status.setText(f'已重命名为「{clean_axis_name(text)[0]}」')

    def _delete_axis(self,*_):
        name=self.policies.name
        if name==DEFAULT_AXIS:
            self.axis_status.setText('默认轴不能删除')
            return
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self,'删除轴',f'确认删除「{name}」？')!=QMessageBox.Yes:
            return
        error=self.policies.delete(name)
        if error:
            self.axis_status.setText(error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        self.axis_status.setText(f'已删除「{name}」，已切换至「{self.policies.name}」')

    # --- the editor ---
    def _poll_policy_file(self):
        changed=self.policies.reload_if_changed()
        names=self.policies.axis_names()
        active=self.policies.active_name()
        if names!=self._shown_names() or active!=self.axis_select.currentData():
            self._fill_axis_names()
        if changed:
            self._fill_policy_widgets()
            self.axis_status.setText('检测到文件被外部修改，已重新读取')

    def _shown_names(self):
        return [self.axis_select.itemData(i) for i in range(self.axis_select.count())]

    def _reload_policies(self,*_):
        self.policies.load()
        self._fill_axis_names()
        self._fill_policy_widgets()
        self.policy_status.setText('已重新读取文件')

    def _fill_policy_widgets(self):
        with QSignalBlocker(self.policy_entry):
            self.policy_entry.setText(self.policies.entry)
        self.policy_entry_mark.setText('')
        self.policy_entry_mark.setToolTip('')
        self.policy_entry_mark.setStyleSheet('')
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
            mark.setText('')
            mark.setToolTip('')
            mark.setStyleSheet('')
        self._filter_policy_rows()

    def _toggle_hide(self,*_):
        self.policy_show_all=not self.policy_show_all
        self.policy_hide.setText('显示全部' if self.policy_show_all else '只看已配置')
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
        slot=self.policy_opener.currentData()
        self.policies.set_opener(slot)
        self.policy_status.setText(
            '初始切人已修改，点「保存出招表」写入文件' if slot
            else '初始切人：不切，点「保存出招表」写入文件')

    def _entry_edited(self,text):
        error=self.policies.set_entry(text)
        if error:
            self.policy_entry_mark.setText('!')
            self.policy_entry_mark.setToolTip(error)
            self.policy_entry_mark.setStyleSheet('color:#d9534f')
            self.policy_status.setText(f'入场 · {error}')
        else:
            self.policy_entry_mark.setText('')
            self.policy_entry_mark.setToolTip('')
            self.policy_entry_mark.setStyleSheet('')
            self.policy_status.setText('已修改，点「保存出招表」写入文件')

    def _script_edited(self,rid,text):
        """Validate as it is typed, so a typo is visible before saving."""
        error=self.policies.set_script(rid,text)
        _,mark=self.policy_rows[rid]
        if error:
            mark.setText('!')
            mark.setToolTip(error)
            mark.setStyleSheet('color:#d9534f')
            self.policy_status.setText(f'{rid} · {error}')
        else:
            mark.setText('')
            mark.setToolTip('')
            mark.setStyleSheet('')
            self.policy_status.setText('已修改，点「保存出招表」写入文件')
        # Do not re-filter while typing: hiding the field being edited would
        # take the cursor away mid-word. The filter runs on save instead.

    def _insert_example(self,*_):
        text=self.policy_example.currentData()
        self.policy_example.setCurrentIndex(0)
        if not text:
            return
        self.policy_status.setText(f'示例：{text}')

    def _save_policies(self,*_):
        names=dict(self.policies.table())
        failed=[]
        entry_error=self.policies.set_entry(self.policy_entry.text())
        if entry_error:
            failed.append(f'入场：{entry_error}')
        for rid,(edit,mark) in self.policy_rows.items():
            error=self.policies.set_script(rid,edit.text())
            if error:
                failed.append(f'{names[rid]["name"]}：{error}')
        if failed:
            self.policy_status.setText('；'.join(failed[:2]))
            return
        ok=self.policies.save()
        self.policy_status.setText(
            f'已保存至「{self.policies.name}」，下次启动助手任务生效'
            if ok else '保存失败，本次仅内存生效')
        self._fill_axis_names()
        self._filter_policy_rows()

    def _clear_policies(self,*_):
        ok=self.policies.clear()
        self.policy_entry.clear()
        self.policy_entry_mark.setText('')
        for rid,(edit,mark) in self.policy_rows.items():
            edit.clear()
            mark.setText('')
            mark.setToolTip('')
            mark.setStyleSheet('')
        self.policy_status.setText('已清空全部出招表' if ok else '清空失败，本次仅内存生效')
        self._filter_policy_rows()
