"""Non-interrupting GitHub release checks and the explicit install action."""

from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QMessageBox, QPlainTextEdit, QProgressBar,
    QVBoxLayout, QWidget,
)

from . import updates
from .settings import button, maintenance_blocker, text


def _request(action, release, archive, inbox, stop):
    """No Qt objects cross the worker boundary, including during app shutdown."""
    def progress(done, total):
        inbox.put(("progress", (done, total)))

    try:
        if action == "check":
            result = updates.check()
        elif action == "download":
            result = updates.download(release, progress, stop.is_set)
        else:
            result = updates.install(release, archive)
        inbox.put((action, result))
    except InterruptedError:
        inbox.put(("cancelled", None))
    except Exception as exc:
        inbox.put(("error", str(exc)))


class Updates(QObject):
    changed = Signal()
    key = "updates/check_at_launch"

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.release = self.archive = None
        self.operation = None
        self.installing = False
        self.message = ""
        self.percent = 0
        self.stop = threading.Event()
        self.inbox = queue.SimpleQueue()
        self.poll = QTimer(self, interval=100)
        self.poll.timeout.connect(self.receive)
        self.startup = QTimer(self, singleShot=True, interval=2500)
        self.startup.timeout.connect(self.start)
        if self.automatic():
            self.startup.start()

    def automatic(self):
        return self.window.settings.value(self.key, True, type=bool)

    def controls(self, parent):
        return _Controls(parent, self)

    def start(self, action="check"):
        if self.window.closing or self.operation or self.installing:
            return
        if self.window.worker.state.preparing:
            if action == "check" and self.automatic():
                self.startup.start()
            return
        self.startup.stop()
        self.stop.clear()
        self.operation = action
        if action == "check":
            self.release = self.archive = None
        self.message = {
            "check": "正在检查 GitHub Releases…",
            "download": "正在下载更新…",
            "prepare": "正在核对更新文件，请勿关闭助手或启动游戏…",
        }[action]
        self.percent = 0
        threading.Thread(target=_request, args=(action, self.release, self.archive, self.inbox, self.stop),
                         name="Release " + action, daemon=action == "check").start()
        self.poll.start()
        self.changed.emit()

    def shutdown(self):
        self.startup.stop()
        self.stop.set()

    def receive(self):
        pending = False
        while not self.inbox.empty():
            kind, value = self.inbox.get()
            pending = True
            if kind == "progress":
                done, total = value
                self.percent = min(100, int(100 * done / max(1, total)))
                if self.percent == 100:
                    self.message = "正在校验更新包…"
                continue
            self.poll.stop()
            if kind == "check":
                self.release = value
                self.message = "发现新版本" if value else "当前已是最新版本"
            elif kind == "download":
                self.archive = value
                self.message = "更新包已校验，退出游戏后即可更新"
            elif kind == "prepare":
                self.installing = True
            elif kind == "cancelled":
                self.message = "已取消下载"
            else:
                prefix = {"check": "检查失败", "download": "下载失败", "prepare": "未能启动更新"}
                self.message = f"{prefix[self.operation]} · {value}"
                if self.operation == "prepare":
                    self.archive = None
            self.operation = None
        if pending:
            self.changed.emit()


class _Controls(QWidget):
    def __init__(self, parent, model):
        super().__init__(parent)
        self.model = model
        self.settings_dialog = parent
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(text(f"软件更新  ·  v{updates.VERSION}", "title"))
        layout.addStretch()
        self.auto = QCheckBox("启动时自动检查更新")
        self.auto.setChecked(model.automatic())
        layout.addWidget(self.auto)
        self.action = button("", self.open_details)
        self.action.setMinimumWidth(112)
        layout.addWidget(self.action)
        model.changed.connect(self.refresh)
        parent.accepted.connect(self.save)
        self.refresh()

    def save(self):
        if not self.auto.isChecked():
            self.model.startup.stop()
        self.model.window.settings.setValue(self.model.key, self.auto.isChecked())

    def refresh(self):
        m = self.model
        self.action.setText("正在检查…" if m.operation == "check" else
                            f"下载中 {m.percent}%" if m.operation == "download" else
                            f"查看 v{m.release.version}" if m.release else "检查更新")

    def open_details(self):
        if self.model.release is None:
            self.model.start()
        dialog = _Details(self, self.model)
        if dialog.exec() == QDialog.Accepted:
            self.settings_dialog.accept()
        dialog.deleteLater()


class _Details(QDialog):
    def __init__(self, parent, model):
        super().__init__(parent)
        self.model = model
        self.setWindowTitle("欧卡助手 · 软件更新")
        self.setFixedWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        self.title = text("", "title")
        self.state = text("", "accent")
        self.state.setWordWrap(True)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setFixedHeight(150)
        self.notes.setStyleSheet("background:#141c26;border:0;border-radius:8px;padding:7px")
        self.progress = QProgressBar()
        self.hint = text("", "sub")
        self.hint.setWordWrap(True)
        for item in (self.title, self.state, self.notes, self.progress, self.hint):
            layout.addWidget(item)
        row = QHBoxLayout()
        row.setSpacing(16)
        self.cancel = button("取消下载", self.cancel_download, "stop")
        self.close_button = button("关闭", self.reject)
        self.action = button("", self.act, "primary")
        row.addWidget(self.cancel)
        row.addStretch()
        row.addWidget(self.close_button)
        row.addWidget(self.action)
        layout.addLayout(row)
        model.changed.connect(self.refresh)
        self.refresh()

    def cancel_download(self):
        self.model.stop.set()
        self.cancel.setEnabled(False)

    def reject(self):
        if self.model.operation != "prepare":
            super().reject()

    def refresh(self):
        m = self.model
        if m.installing:
            self.accept()
            return
        release = m.release
        self.state.setText(m.message)
        self.title.setText(f"当前版本  v{updates.VERSION}" if not release else
                           f"v{updates.VERSION}  →  v{release.version}    {release.size / 1048576:.1f} MB")
        self.notes.setVisible(bool(release))
        if release and not self.notes.toPlainText():
            self.notes.setPlainText(release.notes or "此版本暂无更新说明。")
        downloading = m.operation == "download"
        preparing = m.operation == "prepare"
        self.progress.setVisible(downloading or preparing)
        self.progress.setRange(0, 0 if preparing else 100)
        self.progress.setValue(m.percent)
        self.cancel.setVisible(downloading)
        self.cancel.setEnabled(not m.stop.is_set())
        self.close_button.setEnabled(not preparing)
        self.close_button.setText("后台下载" if downloading else "关闭")
        self.action.setVisible(not m.operation)
        if not release:
            self.hint.setText("自动检查只提示新版本，下载和更新均需要手动确认。")
            self.action.setText("重新检查")
        elif updates.can_install():
            self.hint.setText("请先结束录制、停止手机共享、断开连接并退出欧卡 2。更新完成后助手将重新启动。")
            self.action.setText("更新并重启" if m.archive else "下载更新")
        else:
            self.hint.setText("当前运行方式暂不支持应用内更新。可在 GitHub 获取最新版免安装程序。")
            self.action.setText("查看发布页")
        self.adjustSize()

    def act(self):
        m = self.model
        if not m.release:
            m.start()
        elif not updates.can_install():
            url = QUrl(m.release.url)
            if url.scheme() != "https" or url.host() != "github.com" or not QDesktopServices.openUrl(url):
                self.state.setText("无法打开 GitHub 发布页")
        elif m.archive is None:
            m.start("download")
        else:
            self.install()

    def install(self):
        m = self.model

        try:
            if reason := maintenance_blocker(m.window):
                self.state.setText(reason)
                return
            if QMessageBox.question(
                self, "确认更新", f"保存设置并退出助手，更新至 v{m.release.version} 后重新启动？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            ) != QMessageBox.Yes:
                return
            if reason := maintenance_blocker(m.window):
                self.state.setText(reason)
                return
            m.start("prepare")
        except Exception as exc:
            self.state.setText(f"未能启动更新 · {exc}")
