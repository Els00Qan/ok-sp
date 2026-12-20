"""Interactive front end for PyAppify packages, which skip its native launcher."""
import logging
import re
from pathlib import Path

import pyappify
from pyappify.updates import uses_launcher
from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout,
                               QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from update_ui import Updates, VERSION, notes_text


def needs_launcher(packaged, request, scheduled, args):
    return (packaged and request is None and not scheduled
            and not {'--self-test','--test'}.intersection(args)
            and not uses_launcher() and pyappify.is_package_install())


class LauncherUpdates(Updates):
    def busy(self):
        return self.panel.panel is not None


class PackageLauncher(QWidget):
    def __init__(self):
        super().__init__()
        self.panel=None
        self.wait=QEventLoop(self)
        self.setWindowTitle('OK-SP 启动器')
        icon=QIcon(str(Path(__file__).with_name('icons')/'ok-sp.png'))
        self.setWindowIcon(icon)
        self.setMinimumWidth(540)
        self.resize(654,462)
        self.setStyleSheet("""
            QWidget { background:#191a21; color:#edf1fa; font: 10pt "Microsoft YaHei UI"; }
            QLabel#title { font-size:17pt; font-weight:600; }
            QPlainTextEdit, QComboBox, QPushButton { background:#262833; border:1px solid #3b4051;
                border-radius:6px; padding:7px 12px; }
            QPushButton:hover { background:#353b4a; }
            QPushButton#start { background:#087acb; color:white; padding:10px 28px; font-weight:600; }
            QPushButton#start:hover { background:#138ae0; }
            QCheckBox::indicator:unchecked { border:1px solid #858da4; border-radius:3px; }
            QComboBox QAbstractItemView { selection-background-color:#087acb; }
            QPushButton:disabled, QComboBox:disabled { color:#969cad; }
            QLabel#status { color:#b3c1d5; }
        """)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(24,22,24,22)
        layout.setSpacing(14)
        heading=QHBoxLayout()
        logo=QLabel()
        logo.setPixmap(icon.pixmap(46,46))
        heading.addWidget(logo)
        title=QLabel('OK-SP')
        title.setObjectName('title')
        heading.addWidget(title)
        heading.addWidget(QLabel(f'白银之城  ·  标准版  {VERSION}'),1)
        self.settings=QPushButton('更新设置')
        heading.addWidget(self.settings)
        layout.addLayout(heading)
        row=QHBoxLayout()
        self.history=QComboBox()
        self.preview_updates=QCheckBox('包含测试版')
        self.update_button=QPushButton('检查更新')
        self.install=QPushButton('安装所选版本')
        row.addWidget(self.history,1)
        for control in (self.preview_updates,self.update_button,self.install):
            row.addWidget(control)
        layout.addLayout(row)
        self.notes=QPlainTextEdit()
        self.notes.setReadOnly(True)
        layout.addWidget(self.notes,1)
        bottom=QHBoxLayout()
        self.update_status=QLabel('可直接启动，或先检查更新。')
        self.update_status.setTextFormat(Qt.PlainText)
        self.update_status.setObjectName('status')
        self.update_status.setWordWrap(True)
        bottom.addWidget(self.update_status,1)
        self.start=QPushButton('启动 OK-SP')
        self.start.setObjectName('start')
        bottom.addWidget(self.start)
        layout.addLayout(bottom)
        self.updates=LauncherUpdates(self,True)
        self.settings.clicked.connect(self.configure)
        self.preview_updates.toggled.connect(self.updates.clear_preview)
        self.update_button.clicked.connect(lambda:self.updates.check())
        self.install.clicked.connect(self.updates.select_version)
        self.history.currentIndexChanged.connect(self.show_notes)
        self.start.clicked.connect(self.launch)
        self.refresh_versions({})

    def note(self,text):
        self.update_status.setText(text)
        logging.info('OK-SP 启动器 · %s',text)

    def configure(self):
        if self.panel is None:
            if self.updates.manage_versions():
                self.updates.offered=None
                self.updates.available.clear()
                self.refresh_versions({})
                self.note('更新设置已保存，可重新检查更新。')
        else:
            self.launch()
            self.panel.switchTo(self.panel.pages['about'])

    def refresh_versions(self,entries,selected=None):
        selected=selected or self.history.currentData()
        self.history.blockSignals(True)
        self.history.clear()
        self.history.addItem(f'{VERSION}  ·  当前',VERSION)
        for tag in entries:self.history.addItem(tag,tag)
        self.history.setCurrentIndex(max(0,self.history.findData(selected)))
        self.history.blockSignals(False)
        self.show_notes()

    def show_notes(self):
        tag=self.history.currentData()
        self.install.setEnabled(self.updates.can_select(tag))
        if tag in self.updates.available:
            text=notes_text(self.updates.available[tag])
        else:
            from about_ui import notes_by_version
            notes=notes_by_version(Path(__file__).with_name('CHANGELOG.md'))
            lines=notes.get(VERSION.split('-')[0],[])
            text='\n\n'.join('• '+re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',line) for line in lines)
        self.notes.setPlainText(text or '暂无更新说明')

    def choose_start(self):
        self.show()
        return self.wait.exec()==1

    def launch(self):
        if self.panel is not None:
            if self.panel.isMinimized():self.panel.showNormal()
            else:self.panel.show()
            self.panel.raise_()
            self.panel.activateWindow()
            return
        if self.updates.job or self.updates.stage or self.updates.installing:
            self.note('请先完成或取消更新。')
            return
        self.updates.shutdown()
        self.wait.exit(1)

    def attached(self,panel):
        if panel.close_launcher_after_start.isChecked():
            self.close()
            return
        self.panel=panel
        panel.startup_window=self
        # Once running, only the assistant may decide that it is idle enough to update.
        for control in (self.preview_updates,self.update_button,self.install,self.history):
            control.setEnabled(False)
        self.settings.setText('关于与更新')
        self.start.setText('显示助手')
        self.note('助手已启动，可关闭此窗口。')

    def closeEvent(self,event):
        if self.updates.installing:
            event.ignore()
            return
        self.updates.shutdown()
        if self.wait.isRunning():self.wait.exit(0)
        event.accept()
