"""Non-blocking release check and explicit portable install confirmation."""
import threading
from urllib.error import HTTPError, URLError

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

import updater


class InstallProgress(QProgressDialog):
    def reject(self):
        # Esc must not re-enable tasks during the install handoff.
        pass

    def closeEvent(self, event):
        event.ignore()


class Updates(QObject):
    checked = Signal(object, str)
    progress = Signal(str)
    prepared = Signal(object, str)

    def __init__(self, panel, home, portable):
        super().__init__(panel)
        self.panel = panel
        self.home = home
        self.portable = portable
        self.offered = None
        self.installing = False
        self.checking = False
        self.checked.connect(self.on_checked)
        self.prepared.connect(self.on_prepared)
        self.prompt_timer = QTimer(self)
        self.prompt_timer.setInterval(1500)
        self.prompt_timer.timeout.connect(self.offer)
        self.dialog = InstallProgress("正在连接 GitHub…", "", 0, 0, panel)
        self.dialog.setWindowTitle("更新 OK-SP 标准版")
        self.dialog.setCancelButton(None)
        self.dialog.setWindowModality(Qt.ApplicationModal)
        self.dialog.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.dialog.setMinimumWidth(360)
        self.dialog.setAutoClose(False)
        self.progress.connect(self.dialog.setLabelText)

    def startup(self):
        if self.portable and self.panel.auto_update.isChecked():
            self.check()

    def check(self):
        if self.checking or self.installing:
            return
        self.prompt_timer.stop()
        self.checking = True
        self.panel.update_button.setEnabled(False)
        self.panel.update_status.setText("正在查询 GitHub 正式版…")

        def work():
            try:
                release = updater.latest()
            except HTTPError as e:
                self.checked.emit(None, f"GitHub 返回 {e.code}，请稍后重试。")
            except URLError:
                self.checked.emit(None, "无法连接 GitHub，请检查网络后重试。")
            except Exception as e:
                self.checked.emit(None, "检查失败 · " + str(e))
            else:
                self.checked.emit(release, "")

        threading.Thread(target=work, daemon=True).start()

    def report(self, text):
        self.panel.update_status.setText(text)
        self.panel.note(text)

    def on_checked(self, release, error):
        self.checking = False
        self.panel.update_button.setEnabled(True)
        self.offered = release
        if not release:
            self.report(error or f"当前已是最新正式版  ·  {updater.VERSION}")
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
        if self.busy() or not p.isActiveWindow() or QApplication.activeModalWidget():
            return
        self.prompt_timer.stop()
        release = self.offered
        box = QMessageBox(p)
        box.setWindowTitle("发现 OK-SP 新版本")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"标准版  {updater.VERSION}  →  {release.tag}     {release.size / 2**20:.1f} MB")
        box.setInformativeText((release.notes or "发现新的正式版。") +
                               "\n\n从 GitHub 下载并校验后重启助手。保留设置和日志。")
        install = box.addButton("下载并安装", QMessageBox.AcceptRole)
        later = box.addButton("稍后再说", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() != install or self.busy():
            self.report(f"已暂缓更新至 {release.tag}。可随时重新检查。")
            return
        self.installing = True
        self.dialog.setLabelText("正在连接 GitHub…")
        self.dialog.show()

        def work():
            try:
                stage = updater.prepare(self.home, release, self.progress.emit)
            except Exception as e:
                self.prepared.emit(None, str(e))
            else:
                self.prepared.emit(stage, "")

        threading.Thread(target=work, daemon=True).start()

    def on_prepared(self, stage, error):
        self.dialog.hide()
        if stage is not None:
            try:
                updater.start_helper(stage)
            except OSError as e:
                error = str(e)
            else:
                self.installing = False
                self.panel.close()
                return
        self.installing = False
        self.report("更新已取消 · " + error)
        QMessageBox.warning(self.panel, "未安装更新", error)
