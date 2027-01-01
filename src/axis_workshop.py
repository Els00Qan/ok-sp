"""Local and online rotation previews. No game input or automatic installs."""
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QListWidget, QPlainTextEdit, QWidget
from qfluentwidgets import CheckBox, ComboBox, isDarkTheme

from axis_import import LongSkillRequired, native_preview, share_json
from combat_resources import DETECTIVES
import i18n
from panel_kit import DARK, LIGHT, Button, caption, dialog_body, label, layout
from role_policy import MAX_NAME, clean_axis_name
from silver_match import ROLES
from team_workshop import TEAMS, automatic_party


def starter(team):
    """Build an ordinary, editable rotation. Use role IDs even if slots move."""
    if not automatic_party(team):
        if isinstance(team,(tuple,list)) and all(rid in team for rid in DETECTIVES):
            raise ValueError('雾宁和海基只能选择一位')
        raise ValueError('请选择四位不同的角色')
    rows={}
    for i,rid in enumerate(team):
        target=team[(i+1)%4]
        # Only wait for a skill when its branch runs. These are interruptible
        # combo waits, so the defensive checks still run between actions.
        rows[rid]={'script':'if_(E, E, wait(0.55)), if_(Q, Q, wait(0.8)), '
                          f'l_click, wait(0.22), l_click, wait(0.22), switch({target})'}
    return dict(version=3,entry=f'switch({team[0]})',opener=0,roles=rows)


def _title(rid):
    return i18n.t(ROLES[rid]['name'])


def _available_name(team,names):
    base='·'.join(_title(r) for r in team)
    if len(base)>MAX_NAME:
        base=i18n.t('{role}小队',role=_title(team[0]))
    used={n.casefold() for n in names}
    name=base
    n=1
    while name.casefold() in used:
        n+=1
        suffix=f' ({n})'
        name=base[:MAX_NAME-len(suffix)]+suffix
    return name


def _members(data):
    if 'timeline' in data:
        return data['timeline']['team']
    return [rid for rid,row in data['roles'].items() if rid in ROLES and row['script'].strip()]


def workshop_cache_path(policies):
    """Place the online cache beside the app's runtime data, not in the repo."""
    folder=getattr(policies,'folder',None)
    if folder is None:
        return None
    folder=Path(folder)
    runtime=folder.parent if folder.name=='automation' else folder
    return runtime/'workshop_cache.json'


class AxisWorkshopDialog(QDialog):
    """Browse presets or saved files. Only the parent commits a confirmed preview."""

    @staticmethod
    def glass_style(dark,enabled):
        if enabled:return ''
        return """
            QDialog {background:%(canvas)s; color:%(ink)s}
            QListWidget, QLineEdit, QPlainTextEdit {
                color:%(ink)s; background:%(inset)s; border:1px solid %(edge)s;
                border-radius:7px; padding:6px}
            QListWidget::item {padding:9px 6px; border-radius:5px}
            QListWidget::item:hover {background:%(hover)s}
            QListWidget::item:selected {background:%(selected)s; color:%(blue)s}
            QLineEdit:focus {border-color:%(blue)s}
        """ % (DARK if dark else LIGHT)

    def __init__(self,parent):
        super().__init__(parent)
        self.policies=parent.policies
        self.preview=None
        self.saved_name=None
        self.setWindowTitle(i18n.t('排轴工坊'))
        available=self.screen().availableGeometry()
        self.setMinimumWidth(min(560,available.width()-32))
        self.resize(min(840,available.width()-32),min(600,available.height()-64))
        self.setStyleSheet(self.glass_style(isDarkTheme(),False))
        # On short desktops keep the editor and footer visible by using the
        # space above the preset list for the introduction.
        compact=available.height()<540
        shell=layout(self,margins=(16,10,16,10) if compact else (20,18,20,18),gap=6 if compact else 10)
        outer=dialog_body(self,shell,360)
        library=layout(None,gap=8)
        intro=library if compact else outer
        intro.addWidget(label('排轴工坊',21,True))
        intro.addWidget(caption('选择入门模板并调整四人顺序，或查看本机保存的轴。只在本机处理，确认使用后下次启动任务生效。'))
        body=layout(None,True,gap=16)
        outer.addLayout(body,1)
        body.addLayout(library,2)
        search_row=layout(None,True,gap=6)
        self.search=QLineEdit()
        self.search.setPlaceholderText(i18n.t('搜索轴名、角色或编号'))
        self.search.setMinimumWidth(self.search.fontMetrics().horizontalAdvance(self.search.placeholderText())+30)
        self.search.setClearButtonEnabled(True)
        search_row.addWidget(self.search,1)
        self.refresh_online=Button('secondary','在线工坊',None,self._load_online)
        search_row.addWidget(self.refresh_online)
        library.addLayout(search_row)
        self.list=QListWidget()
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.setWordWrap(True)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        library.addWidget(self.list,1)
        box=layout(None,gap=4 if compact else 9)
        body.addLayout(box,3)
        self.heading=label('',15,True,wrap=True)
        box.addWidget(self.heading)
        self.editor=QWidget()
        picks=layout(self.editor,gap=6)
        self.roles=[]
        for i in range(4):
            if i%2==0:
                row=layout(None,True,gap=6)
                picks.addLayout(row)
            row.addWidget(label(str(i+1),13,True,ink='dim'))
            pick=ComboBox()
            for rid in ROLES:
                pick.addItem(_title(rid),userData=rid)
            self.roles.append(pick)
            pick.currentIndexChanged.connect(self._preview)
            row.addWidget(pick,1)
        box.addWidget(self.editor)
        self.include_long_skill=CheckBox()
        i18n.bind_attr(self.include_long_skill,'setText','估算长按 E（最长 1.8 秒）')
        self.include_long_skill.toggled.connect(self._preview)
        self.include_long_skill.hide()
        box.addWidget(self.include_long_skill)
        self.summary=caption()
        box.addWidget(self.summary)
        self.details=QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(68 if compact else 90)
        box.addWidget(self.details,1)
        naming=layout(None,True,gap=8)
        box.addLayout(naming)
        naming.addWidget(label('轴名',13,True))
        self.name=QLineEdit()
        self.name.textChanged.connect(self.name.setToolTip)
        self.name.textChanged.connect(self._validate)
        naming.addWidget(self.name,1)
        self.status=label('',13,ink='text',wrap=True)
        shell.addWidget(self.status)
        actions=layout(None,True,gap=8)
        shell.addLayout(actions)
        self.copy_button=Button('secondary','复制分享 JSON',None,self._copy)
        actions.addWidget(self.copy_button)
        actions.addStretch()
        actions.addWidget(Button('secondary','取消',None,self.reject))
        self.confirm=Button('go','另存并使用',None,self.accept)
        actions.addWidget(self.confirm)
        for button in self.findChildren(Button):
            button.setAutoDefault(False)
        self.items=[]
        self.online_entries={}
        self.current_online=None
        self.names=self.policies.axis_names()
        for index,(_,team) in enumerate(TEAMS.values(),1):
            self._add(f"{i18n.t('入门模板')} {index}",team,None)
        for name in self.names:
            try:members=_members(self.policies.saved_axis(name))
            except ValueError:members=[]
            self._add(name,members,name)
        self.search.textChanged.connect(self._filter)
        self.list.currentRowChanged.connect(self._select)
        self.list.setCurrentRow(0)

    def _add(self,title,team,saved,online_entry=None):
        members=' · '.join(_title(r) for r in team)
        if online_entry is not None:
            tag=' · '.join(online_entry.tags[:2])
            label_text=f"{i18n.t('在线工坊')} · {title}"+(f' ({tag})' if tag else '')
        else:
            label_text=(i18n.t('本地轴')+' · ' if saved else '')+title
        text=label_text+('\n'+members if members else '')
        self.list.addItem(text)
        self.list.item(len(self.items)).setToolTip(text)
        terms=[label_text,members,*team,*(ROLES[r]['name'] for r in team)]
        if online_entry is not None:
            terms.append(online_entry.search_blob())
            self.online_entries[online_entry.id]=online_entry
        self.items.append((saved,team,' '.join(terms).casefold(),online_entry))

    def _load_online(self):
        from workshop_client import DEFAULT_MIRRORS, WorkshopClient
        mirrors=tuple(getattr(self.parent(),'workshop_mirrors',()) or DEFAULT_MIRRORS)
        client=WorkshopClient(mirrors=mirrors,cache_path=workshop_cache_path(getattr(self.parent(),'policies',None)))
        try:
            entries,note=client.fetch_index()
        except RuntimeError as exc:
            self.status.setText(str(exc))
            return
        # Local items precede the online suffix. Keep an edited local template
        # intact. Re-validate a selected online item even if its row is unchanged.
        row=self.list.currentRow()
        selected=self.current_online
        added=len({e.id for e in entries}-self.online_entries.keys())
        with QSignalBlocker(self.list):
            while self.items and self.items[-1][3] is not None:
                self.items.pop()
                self.list.takeItem(len(self.items))
            self.online_entries.clear()
            for entry in entries:
                self._add(entry.title,list(entry.roles),None,online_entry=entry)
            if selected:
                row=next((i for i,item in enumerate(self.items)
                          if item[3] and item[3].id==selected.id),-1)
            self.list.setCurrentRow(row)
            self._filter(self.search.text())
            if selected and (row<0 or self.list.item(row).isHidden()):
                # Delisting does not imply consent to install a different axis.
                self.list.setCurrentRow(-1)
        if selected or self.list.currentRow()!=row:
            self._select(self.list.currentRow())
        if not self.status.text() or self.preview is not None:
            self.status.setText(i18n.translate_event(note)+(i18n.t(' · 新增 {added} 套',added=added) if added else ''))

    def _filter(self,text):
        terms=text.casefold().split()
        matches=[]
        for i,(_,_,info,_) in enumerate(self.items):
            match=all(term in info for term in terms)
            self.list.item(i).setHidden(not match)
            if match:matches.append(i)
        if self.list.currentRow() not in matches:
            self.list.setCurrentRow(matches[0] if matches else -1)

    def _select(self,index):
        self.saved_name=None
        self.current_online=None
        self.editor.setVisible(False)
        # Opt-in is local to this version of this rotation. Never transfer
        # consent to a different row or a newly downloaded revision.
        with QSignalBlocker(self.include_long_skill):
            self.include_long_skill.setChecked(False)
        self.include_long_skill.hide()
        if index<0:
            self.heading.setText(i18n.t('没有匹配的轴'))
            self.summary.clear()
            self.name.clear()
            self._invalidate()
            return
        self.saved_name,team,_,self.current_online=self.items[index]
        self.name.setReadOnly(bool(self.saved_name))
        if self.current_online is not None:
            e=self.current_online
            self.heading.setText(f"{i18n.t('在线工坊')} · {e.title}")
            self.confirm.setText(i18n.t('安装并使用'))
            self.name.setText(e.title[:MAX_NAME])
            meta=f"{i18n.t('作者')} {e.author} · v{e.version}"+(' · '+e.description if e.description else '')
            self.summary.setText(meta)
        elif self.saved_name:
            self.heading.setText(i18n.t('本地轴'))
            self.confirm.setText(i18n.t('使用这份轴'))
            self.name.setText(self.saved_name)
            self.summary.setText(i18n.t('使用已有文件，保留原轴名和编队设置。'))
        else:
            self.editor.setVisible(True)
            self._suggested=''
            self.name.clear()
            self.heading.setText(i18n.t('出场顺序'))
            self.confirm.setText(i18n.t('另存并使用'))
            self.summary.setText(i18n.t('技能和绝技亮起时依次使用，点按两次普攻，再按角色编号切到下一位。四人循环，另存后可编辑。'))
            for pick,rid in zip(self.roles,team):
                with QSignalBlocker(pick):
                    pick.setCurrentIndex(pick.findData(rid))
        self._preview()

    def _invalidate(self):
        self.preview=None
        self.status.clear()
        self.details.clear()
        self.confirm.setEnabled(False)
        self.copy_button.setEnabled(False)

    def _preview(self,*_):
        self._invalidate()
        try:
            if self.current_online is not None:
                from workshop_client import WorkshopClient
                self.preview=WorkshopClient().resolve_preview(
                    self.current_online,include_long_skill=self.include_long_skill.isChecked())
            elif self.saved_name:
                data=self.policies.saved_axis(self.saved_name)
                self.preview=native_preview(data)
            else:
                team=[p.currentData() for p in self.roles]
                data=starter(team)
                data['name']=_available_name(team,self.names)
                if self.name.text()==self._suggested:
                    self.name.setText(data['name'])
                self._suggested=data['name']
                self.preview=native_preview(data)
        except LongSkillRequired as exc:
            self.include_long_skill.show()
            self.status.setText(str(exc))
            return
        except (OSError,RecursionError):
            self.status.setText(i18n.t('在线排轴暂时无法读取，请稍后重试'))
            return
        except ValueError as exc:
            self.status.setText(i18n.translate_event(str(exc)))
            return
        lines=self.preview.lines
        if self.current_online and self.include_long_skill.isChecked():
            lines=(*self.preview.notes,*lines)
        self.details.setPlainText('\n'.join(lines))
        self._validate()

    def _validate(self):
        if self.preview is None:return
        name,error=clean_axis_name(self.name.text())
        self.copy_button.setEnabled(not error)
        if not error and not self.saved_name and self.policies._exists(name):
            error='轴名已存在，请换一个名称'
        self.status.setText(i18n.t(error) if error else '')
        self.confirm.setEnabled(not error)

    def _copy(self):
        if self.preview is None:return
        try:
            text=share_json(self.preview.axis,self.name.text())
            clipboard=QApplication.clipboard()
            if clipboard is None:raise RuntimeError
            clipboard.setText(text)
        except ValueError as exc:
            self.status.setText(i18n.translate_event(str(exc)))
        except (OSError,RuntimeError):
            self.status.setText(i18n.t('无法写入剪贴板，请重试'))
        else:
            self.status.setText(i18n.t('已复制轴名和出招数据，可在发条雀中点「从剪贴板导入」。'))
