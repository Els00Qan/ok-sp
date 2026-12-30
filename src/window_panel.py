"""Shared window controls for the game selected by the host application."""
import os
from pathlib import Path
from PySide6.QtCore import QEvent,QPoint,QRectF,Qt,QTimer
from PySide6.QtGui import QColor,QPainter
from PySide6.QtWidgets import QGridLayout,QHBoxLayout,QButtonGroup,QFileDialog,QMessageBox,QSizePolicy
from qfluentwidgets import FluentIcon as Icon,RadioButton
from panel_kit import Button,label,caption,layout,scroll,rule,surface,toggle,colors,stylesheet
from screen import CAPTURE_HEALTH,Capture
from diagnostics import build_diagnostics,with_child_capture
from update_ui import VERSION
import i18n
import liquid_glass
import glass_fluent
import glass_styles


METHODS=(
    ('WGC','WGC','默认方式，支持后台窗口采集（需 Windows 10 1903 及以上）。'),
    ('WGC HDR','WGC_HDR','开启 HDR 后画面过亮时可尝试。'),
    ('窗口 RenderFull','BitBlt_RenderFull','兼容模式，速度较慢，适合排查黑屏。'),
)
INPUTS=((True,'允许后台运行 · PostMessage','切出后向游戏窗口发送消息，不主动切回游戏。请勿最小化。'),
        (False,'仅前台运行 · SendInput','切到其他窗口时暂停任务，切回游戏后继续。'),
        ('child','子会话（鼠标隔离）','开始任务时自动连接独立桌面。首次使用需登录 Windows。'))


def configure(p,cfg):
    p.child_mode=cfg.get('child_mode') is True
    p.capture_preference=cfg.get('capture_preference','WGC')
    if p.capture_preference not in {key for key,_,_ in METHODS}:p.capture_preference='WGC'
    Capture.preferred=p.capture_preference
    i18n.bind_attr(p.method,'setText',dict((k,title) for k,title,_ in METHODS)[p.capture_preference])
    i18n.bind_attr(p.method,'setToolTip','优先截图方式。不可用时会自动回退，实际方式见窗口采集。'
                       'Windows 10 1903 以下的旧系统不支持 WGC，会自动使用「窗口 RenderFull」。')
    p.show_marks=cfg.get('show_marks',True)
    p.cursor_sync=bool(cfg.get('cursor_sync',True))
    p.mouse_guard=cfg.get('mouse_guard',True)


class WindowPanel(liquid_glass.GlassBar):
    def __init__(self,p,logs):
        super().__init__('windowOptions')
        self.setParent(p,Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.p=p
        self.logs=logs
        self.setAttribute(Qt.WA_DeleteOnClose,False)
        root=layout(self,margins=(16,13,16,12),gap=8)
        head=QHBoxLayout()
        root.addLayout(head)
        title=label('游戏窗口',17,True,elide=True)
        title.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Preferred)
        title.setMinimumWidth(60)
        head.addWidget(title)
        self.status=label('',12,ink='chip')
        head.addWidget(self.status)
        head.addStretch()
        self.dismiss=Button('flat',icon=Icon.CLOSE,slot=self.hide,height=28)
        self.dismiss.setFixedWidth(28)
        i18n.bind_attr(self.dismiss,'setAccessibleName','收起')
        head.addWidget(self.dismiss)
        row=QHBoxLayout()
        root.addLayout(row)
        row.addWidget(label('PC  ·  SilverPalaceClient-Win64-Shipping.exe',12,ink='dim',elide=True,tr=False),1)
        row.addWidget(Button('small',icon=Icon.SYNC,slot=self.refresh,height=30))
        row.itemAt(1).widget().setFixedWidth(32)
        i18n.bind_attr(row.itemAt(1).widget(),'setToolTip','重新检测游戏窗口')
        self.preview=Button('secondary','截图预览',Icon.CAMERA,self.probe,31)
        row.addWidget(self.preview)
        self.area=area=scroll()
        area.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Ignored)
        root.addWidget(area,1)
        content=layout(area.widget(),margins=(0,0,9,1),gap=6)
        content.setAlignment(Qt.AlignTop)
        self.interact=self.radios(content,'交互方式',INPUTS,self.input)
        self.child=Button('secondary','打开独立桌面（测试）',Icon.FULL_SCREEN,self.child_desktop,34)
        i18n.bind_attr(self.child,'setToolTip','在 Windows 子会话中运行游戏和助手。需要重新打开游戏，不会接管主桌面鼠标。')
        content.addWidget(self.child)
        self.child_hint=label('',12,ink='dim',wrap=True)
        content.addWidget(self.child_hint)
        self.capture=self.radios(content,'截图方式',METHODS,self.prefer)
        self.cursor=toggle(p.cursor_sync,'后台点击时短暂移动鼠标并归位')
        self.cursor.checkedChanged.connect(self.set_cursor)
        cursor=QHBoxLayout()
        cursor.addWidget(caption('后台点击时短暂移动鼠标并归位'),1)
        cursor.addWidget(self.cursor)
        content.addLayout(cursor)
        title='前后台鼠标操作短时保护'
        self.guard=toggle(p.mouse_guard,title)
        i18n.bind_attr(self.guard,'setToolTip','移动、点击、滚轮和转向时短暂忽略实体鼠标输入，单次最多 0.2 秒。持续普攻不长锁，切换游戏焦点或按 {hotkey} 即解除。键盘仍可用。')
        self.guard.checkedChanged.connect(self.set_guard)
        guard=QHBoxLayout()
        guard.addWidget(caption(title),1)
        guard.addWidget(self.guard)
        content.addLayout(guard)
        self.marks=toggle(p.show_marks,'在预览中标记交互位置')
        self.marks.checkedChanged.connect(self.set_marks)
        marks=QHBoxLayout()
        marks.addWidget(caption('在预览中标记交互位置'),1)
        marks.addWidget(self.marks)
        content.addLayout(marks)
        rule(root)
        self.footer=QGridLayout()
        root.addLayout(self.footer)
        self.footer.setSpacing(3)
        self.ocr=Button('flat','OCR',Icon.SEARCH,lambda:self.probe(ocr=True),tr=False)
        i18n.bind_attr(self.ocr,'setToolTip','只识别当前游戏画面中的文字，结果仅在本机显示')
        self.footer_buttons=(Button('flat','导出诊断包',Icon.DOWNLOAD,self.export),
                             Button('flat','日志目录',Icon.FOLDER,self.open_logs),
                             Button('flat','查看日志',Icon.HISTORY,lambda:self.navigate('logs')),self.ocr)
        self._columns=0
        self._fit_actions(516)
        # Move and Resize arrive together while dragging a corner. Read the
        # anchor after the toolbar has laid out its new contents.
        self._reposition=QTimer(self)
        self._reposition.setSingleShot(True)
        self._reposition.timeout.connect(self._place_if_open)
        p.installEventFilter(self)
        p.capture_link.installEventFilter(self)

    def radios(self,content,title,spec,select):
        heading=label(title,13,True,ink='dim')
        heading.setContentsMargins(4,4,0,1)
        content.addWidget(heading)
        frame=surface('inset')
        content.addWidget(frame)
        options=layout(frame,margins=(4,4,4,4),gap=2)
        group=QButtonGroup(self)
        rows={}
        for key,name,hint in spec:
            row=Button('task',height=51)
            row.setCheckable(True)
            i18n.bind_attr(row,'setAccessibleName',name)
            i18n.bind_attr(row,'setToolTip',hint)
            group.addButton(row)
            line=layout(row,True,(11,3,10,3),6)
            indicator=RadioButton()
            indicator.setFixedWidth(23)
            indicator.setFocusPolicy(Qt.NoFocus)
            indicator.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.toggled.connect(indicator.setChecked)
            line.addWidget(indicator)
            texts=layout(None,gap=1)
            texts.addWidget(label(name,13,True,elide=True))
            texts.addWidget(label(hint,12,ink='dim',elide=True))
            line.addLayout(texts,1)
            row.clicked.connect(lambda _,value=key:select(value))
            rows[key]=row
            options.addWidget(row)
        return rows

    def refresh(self):
        self.p.refresh_window()
        self.status.setText(self.p.connection.text())
        self.capture[self.p.capture_preference].setChecked(True)
        isolated=self.p.child_mode
        self.interact['child' if isolated else self.p.buttons['background'].isChecked()].setChecked(True)
        remote=getattr(getattr(self.p,'child_control',None),'active',False)
        ready=not (remote or self.p.entering or self.p.brewing or self.p.worker.preparing)
        for widget in (*self.capture.values(),self.marks,self.cursor,self.guard,self.preview):
            widget.setEnabled(ready)
        self.preview.setEnabled(ready and not isolated)
        self.ocr.setEnabled(ready and not self.p.running and not isolated)
        from child_desktop import can_switch
        switch=can_switch(self.p)
        for key,widget in self.interact.items():
            widget.setEnabled(switch if isolated or key=='child' else ready)
        i18n.bind_attr(self.child,'setText','查看独立桌面' if isolated else '打开独立桌面（测试）')
        hint_key=('主助手可直接开始和停止任务。主桌面的游戏不会迁移，请先退出游戏。'
                  if isolated else '手动切换会关闭主助手。需要自动连接时，请选择上方「子会话」。')
        i18n.bind_attr(self.child_hint,'setText',hint_key)
        i18n.bind_attr(self.child,'setToolTip',hint_key)
        self.child.setEnabled(isolated or switch)

    def child_desktop(self):
        from child_desktop import request_desktop
        self.hide()
        request_desktop(self.p)

    @property
    def _glass(self):
        # Qt.Popup is a window in its own right. Its buttons and switches
        # look up the material on this window, not on the owning shell.
        return getattr(self.p,'_glass',None)

    def _material(self):
        scene=self._glass
        if not scene:self.clear_material()
        extra=(liquid_glass.stylesheet(scene.dark,scene.frosted)+glass_styles.fields(scene.dark)
               if scene else '')
        self.setStyleSheet(stylesheet(colors())+extra)
        glass_fluent.apply(self)
        for button in self.findChildren(Button):button.refresh()
        self.update()

    def paintEvent(self,event):
        scene=self._glass
        if not scene or scene.frosted:
            # A separate popup does not inherit the shell's native blur.
            # Provide contrast under the shared lens without squaring its corners.
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                if not scene:
                    palette=colors()
                    painter.setPen(QColor(palette['edge']))
                    painter.setBrush(QColor(palette['panel']))
                    painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),10,10)
                    return
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(11,22,43,232) if scene.dark else QColor(241,247,255,234))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(1,1,-1,-1),23,23)
        super().paintEvent(event)

    def eventFilter(self,obj,event):
        if self.isVisible() and (obj is self.p or obj is self.p.capture_link):
            if event.type() in (QEvent.Move,QEvent.Resize):
                self._reposition.start(0)
            elif event.type()==QEvent.StyleChange and obj is self.p:self._material()
            elif event.type()==QEvent.Hide:self.hide()
        return super().eventFilter(obj,event)

    def event(self,event):
        if event.type()==QEvent.WindowDeactivate and self.isVisible():self.hide()
        return super().event(event)

    def _fit_actions(self,width):
        needed=sum(button.sizeHint().width() for button in self.footer_buttons)+3*self.footer.spacing()
        columns=4 if needed<=width-34 else 2
        if columns!=self._columns:
            self._columns=columns
            for index,button in enumerate(self.footer_buttons):
                self.footer.addWidget(button,*divmod(index,columns))

    def open_panel(self):
        self.refresh()
        self._material()
        self._position_panel()
        self.area.verticalScrollBar().setValue(0)
        self.show()
        self.raise_()

    def _place_if_open(self):
        if self.isVisible():
            self._position_panel()

    def _position_panel(self):
        anchor=self.p.capture_link
        rect=anchor.screen().availableGeometry().adjusted(8,8,-8,-8)
        pos=anchor.mapToGlobal(QPoint(0,anchor.height()+6))
        above=anchor.mapToGlobal(QPoint(0,-6)).y()-rect.top()
        below=rect.bottom()+1-pos.y()
        width=min(516,rect.width())
        self._fit_actions(width)
        self.layout().activate()
        # Only the body scrolls. Reserve exactly the fixed header/footer and
        # leave the remaining space for the hints at their actual wrap width.
        margins=self.layout().contentsMargins()
        body=self.area.widget().layout().heightForWidth(width-margins.left()-margins.right())
        height=min(self.minimumSizeHint().height()+body,rect.height(),max(320,above,below))
        self.resize(width,height)
        y=pos.y() if below>=above else rect.top()+above-self.height()
        self.move(max(rect.left(),min(pos.x(),rect.right()+1-self.width())),
                  max(rect.top(),min(y,rect.bottom()+1-self.height())))

    def prefer(self,key):
        configure(self.p,dict(capture_preference=key,show_marks=self.p.show_marks,cursor_sync=self.p.cursor_sync,
                              mouse_guard=self.p.mouse_guard,child_mode=self.p.child_mode))
        self.p.sync()

    def input(self,enabled):
        from child_desktop import can_switch
        isolated=enabled=='child'
        if self.p.child_mode!=isolated and not can_switch(self.p):
            self.refresh()
            return
        self.p.child_mode=isolated
        background=self.p.buttons['background']
        if not isolated and background.isChecked()!=enabled:
            background.setChecked(enabled)  # checkedChanged calls sync and saves.
        else:
            self.p.sync()
        self.refresh()

    def set_marks(self,enabled):
        self.p.show_marks=enabled
        self.p.sync()

    def set_cursor(self,enabled):
        self.p.cursor_sync=enabled
        self.p.sync()

    def set_guard(self,enabled):
        self.p.mouse_guard=enabled
        self.p.sync()

    def navigate(self,page):
        self.hide()
        self.p.switchTo(self.p.pages[page])

    def probe(self,checked=False,ocr=False):
        self.navigate('capture')
        self.p.ocr_result.hide()
        self.p.worker.probe='ocr' if ocr else True

    def open_logs(self):
        self.hide()
        try:os.startfile(str(self.logs))
        except OSError:QMessageBox.warning(self.p,i18n.t('日志'),i18n.t('无法打开日志目录'))

    def export(self):
        self.hide()
        dest,_=QFileDialog.getSaveFileName(self.p,i18n.t('导出诊断包'),'OK-SP-diagnostics.zip',i18n.t('诊断包 (*.zip)'))
        if not dest:return
        if not dest.lower().endswith('.zip'):dest+='.zip'
        rows=[self.p.events.item(i).text() for i in range(self.p.events.count()-1,-1,-1)]
        w=self.p.worker
        state={
            'version':VERSION,
            'status':self.p.status.text(),
            'goal':self.p.goal.text(),
            'running':bool(self.p.running),'entering':bool(self.p.entering),
            'brewing':bool(self.p.brewing),'hotel_active':bool(self.p.hotel_active),
            'capture_preference':getattr(self.p,'capture_preference',''),
            'child_mode':getattr(self.p,'child_mode',False),
            'cursor_sync':bool(getattr(self.p,'cursor_sync',False)),
            'mouse_guard':bool(self.p.mouse_guard),
            'worker':{'live':bool(w.live),'preparing':bool(w.preparing),
                      'combat_paused':bool(w.combat_paused),'checked':bool(w.checked),
                      'version':int(w.version)},
        }
        try:
            path=build_diagnostics(dest,logs_dir=self.logs,cfg=w.cfg,events=rows,
                                   state=state,health=with_child_capture(self.p,CAPTURE_HEALTH.snapshot()),
                                   replay=w.journal.snapshot())
            QMessageBox.information(self.p,i18n.t('诊断包'),i18n.t('诊断包已保存：\n{path}\n\n默认不含截图；日志和配置中的本机路径已过滤。',path=path))
        except Exception as exc:
            QMessageBox.warning(self.p,i18n.t('诊断包'),i18n.t('导出失败：{exc}',exc=exc))
