"""Run update I/O outside the GUI. Only a verified, idle install may close the panel."""
import json
from pathlib import Path
import shutil
import sys
import threading

from PySide6.QtCore import QObject, QProcess, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

import updater

CHECK_MS = 6000
CONNECT_MS = 10000
STALL_MS = 15000
EXTRACT_MS = 120000


class Updates(QObject):
    def __init__(self, panel, home, portable):
        super().__init__(panel)
        self.panel = panel
        self.home = home
        self.portable = portable
        self.offered = None
        self.job = None
        self.stage = None
        self.installing = False
        self.closing = False
        self.prompt_timer = QTimer(self)
        self.prompt_timer.setInterval(1500)
        self.prompt_timer.timeout.connect(self.offer)
        self.watch = QTimer(self)
        self.watch.setSingleShot(True)
        self.watch.setTimerType(Qt.PreciseTimer)
        self.watch.timeout.connect(self.timeout)

        self.dialog = QDialog(panel)
        self.dialog.setWindowTitle("更新 OK-SP 标准版")
        self.dialog.setMinimumWidth(380)
        layout = QVBoxLayout(self.dialog)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.bar = QProgressBar()
        self.cancel_button = QPushButton("取消更新")
        self.cancel_button.clicked.connect(self.dialog.reject)
        self.dialog.rejected.connect(self.cancel)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addWidget(QLabel("下载时可继续使用助手，取消不会影响当前版本。"))
        layout.addWidget(self.cancel_button, alignment=Qt.AlignRight)

    def startup(self):
        if self.portable and self.panel.auto_update.isChecked():
            self.check()

    def check(self):
        if self.job or self.stage or self.installing or self.closing:
            return
        self.prompt_timer.stop()
        self.offered = None
        self.panel.update_status.setText("正在查询 GitHub 正式版…")
        self.launch(["--check"], CHECK_MS)

    def launch(self, args, timeout):
        # A socket timeout alone cannot bound DNS, multiple addresses or redirects.
        self.panel.update_button.setEnabled(False)
        self.error = ""
        self.result = {}
        job = self.job = QProcess(self)
        if self.stage:
            job.setWorkingDirectory(str(self.stage))
        job.readyReadStandardOutput.connect(self.read_output)
        job.finished.connect(self.finished)
        job.errorOccurred.connect(self.process_error)
        self.watch.start(timeout)
        job.start(sys.executable, ["-I", "-S", "-B", str(Path(updater.__file__).resolve()), *args])

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.error = "无法启动更新进程。"
            self.finished(1, QProcess.CrashExit)

    def read_output(self):
        while self.job and self.job.canReadLine():
            raw = bytes(self.job.readLine())
            if self.error:
                continue
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise ValueError("invalid message")
                if "progress" not in msg:
                    self.result = msg
                    continue
                n = msg["progress"]
                if n is None:
                    self.watch.start(EXTRACT_MS)
                    self.label.setText("校验通过，正在解压…")
                    self.bar.setRange(0, 0)
                else:
                    self.watch.start(STALL_MS)
                    self.label.setText(f"正在下载 {self.offered.tag}")
                    self.bar.setRange(0, 100)
                    self.bar.setValue(n)
            except (ValueError, TypeError, KeyError):
                self.cancel("更新进程返回了无效数据。")

    def timeout(self):
        reason = {CHECK_MS: "检查更新超时", CONNECT_MS: "连接 GitHub 超时",
                  STALL_MS: "下载长时间没有进度", EXTRACT_MS: "解压超时"}
        self.cancel(reason.get(self.watch.interval(), "更新超时") + "，请稍后重试。")

    def cancel(self, reason="已取消更新。"):
        if self.installing:
            return
        self.watch.stop()
        self.prompt_timer.stop()
        self.dialog.hide()
        if self.job:
            # Discard even a success message already in the pipe. Reap the process
            # before removing the stage or allowing another download.
            self.error = reason
            self.job.kill()
        elif self.stage:
            self.discard(reason)

    def shutdown(self):
        self.closing = True
        self.cancel()
        if self.job:
            self.job.waitForFinished(1000)

    def discard(self, reason):
        self.dialog.hide()
        stage, self.stage = self.stage, None
        self.offered = None
        if stage:
            threading.Thread(target=shutil.rmtree, args=(stage,), kwargs={"ignore_errors": True}).start()
        self.panel.update_button.setEnabled(True)
        if not self.closing:
            self.report(reason + " 可继续使用当前版本。")

    def finished(self, code, status):
        if not self.job or self.sender() != self.job:
            return
        self.read_output()
        self.watch.stop()
        self.job.deleteLater()
        self.job = None
        error = self.error or self.result.get("error")
        if error or code or status != QProcess.NormalExit or self.closing:
            self.discard(error or "更新进程意外退出。")
        elif self.stage:
            if self.result.get("ready") is not True:
                self.discard("更新包未准备好。")
                return
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
            self.label.setText("已准备好，等待任务结束并切回助手后安装。")
            self.prompt_timer.start()
            self.offer()
        elif "release" in self.result:
            self.panel.update_button.setEnabled(True)
            data = self.result.get("release")
            self.on_checked(updater.Release(**data) if data else None)
        else:
            self.discard("未收到版本信息。")

    def report(self, text):
        self.panel.update_status.setText(text)
        self.panel.note(text)

    def on_checked(self, release):
        self.offered = release
        if not release:
            self.report(f"当前已是最新正式版  ·  {updater.VERSION}")
        elif not self.portable:
            self.report(f"发现 {release.tag}，请从 GitHub 更新源码。")
        else:
            self.report(f"发现 {release.tag}，助手空闲且窗口在前台时提示安装。")
            self.prompt_timer.start()
            self.offer()

    def busy(self):
        p = self.panel
        return p.running or p.entering or p.brewing or p.worker.preparing

    def offer(self):
        p = self.panel
        if self.job or self.closing or self.installing or not self.offered or self.busy():
            return
        if not (p.isActiveWindow() or self.dialog.isActiveWindow()) or QApplication.activeModalWidget():
            return
        self.prompt_timer.stop()
        if self.stage:
            self.install()
            return
        release = self.offered
        box = QMessageBox(p)
        box.setWindowTitle("发现 OK-SP 新版本")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"标准版  {updater.VERSION}  →  {release.tag}     {release.size / 2**20:.1f} MB")
        box.setInformativeText((release.notes or "发现新的正式版。") +
                               "\n\n从 GitHub 下载，校验通过且助手空闲时重启。保留设置和日志。")
        install = box.addButton("下载并安装", QMessageBox.AcceptRole)
        later = box.addButton("稍后再说", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() != install or self.busy() or self.closing:
            self.report(f"已暂缓更新至 {release.tag}。可随时重新检查。")
            return
        self.begin_download(release)

    def begin_download(self, release):
        if self.job or self.stage or self.closing or self.installing:
            return
        try:
            self.stage = updater.new_stage(self.home)
        except (OSError, ValueError) as exc:
            self.discard(str(exc))
            return
        self.offered = release
        self.label.setText(f"正在连接 GitHub，{CONNECT_MS // 1000} 秒未响应将自动取消…")
        self.bar.setRange(0, 0)
        self.dialog.show()
        self.panel.update_status.setText("正在准备更新，可在下载窗口取消。")
        self.launch(["--prepare", release.tag, str(release.size), release.digest], CONNECT_MS)

    def install(self):
        self.installing = True
        self.dialog.hide()
        try:
            updater.start_helper(self.stage)
        except OSError as exc:
            self.installing = False
            self.discard(str(exc))
        else:
            self.stage = None  # The detached installer now owns it.
            self.offered = None
            self.installing = False
            self.panel.close()
