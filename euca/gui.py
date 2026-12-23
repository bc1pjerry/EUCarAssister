"""Desktop application. Every connection starts in observer mode."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import queue

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .cab import Cab
from .control import Mode, MODES
from .drawing import Hud, Preview, info, logo
from .instruments import Instruments, current
from .media import IMAGE_TYPES
from .navpair import PhonePairing
from .runtime import Worker
from .settings import Settings, button, load_options, save_options, text
from .update_ui import Updates


def restyle(widget, name):
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def checkbox(title, checked=True):
    check = QCheckBox(title)
    check.setChecked(checked)
    check.setCursor(Qt.PointingHandCursor)
    return check


def row(spacing=10):
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    return h


def documents():
    return Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation))


class Window(QMainWindow):
    def __init__(self, store: QSettings, *, cab=False):
        super().__init__()
        self.settings = store
        self.opts = load_options(store)
        self.worker = Worker(self.opts, observe_only=cab)
        self.hud = Hud()
        self.cab = Cab()
        self.phone = PhonePairing()
        self.observe_only = cab
        self.seen = None
        self.closing = False
        self.expired = False
        title = "车载 SR  ·  仅观察" if cab else "欧洲卡车 2 智能驾驶系统"
        self.setWindowTitle(f"EUCarAssister  ·  {title}")
        self.setWindowIcon(logo())
        self.setAcceptDrops(True)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 17, 22, 12)
        layout.setSpacing(15)

        top = row()
        mark = text("")
        mark.setPixmap(self.windowIcon().pixmap(36, 36))
        top.addWidget(mark)
        top.addWidget(text("EUCarAssister", "brand"))
        top.addSpacing(7)
        self.badge = text("仅观察", "readOnly")
        top.addWidget(self.badge)
        top.addStretch()
        self.mobile = button("手机导航", self.phone.reveal)
        self.mobile.setToolTip("显示局域网导航二维码，或停止共享")
        top.addWidget(self.mobile)
        self.open_button = button("打开回放", self.open_file)
        self.open_button.setToolTip("打开截图、视频或本应用录制的 frames.jsonl   Ctrl+O")
        top.addWidget(self.open_button)
        self.record = button("开始录制", self.recording)
        self.record.setToolTip("连接游戏后，将窗口画面和同步遥测录到本机")
        top.addWidget(self.record)
        self.updates = Updates(self)
        self.settings_button = button("设置", self.preferences)
        self.updates.changed.connect(self.update_badge)
        top.addWidget(self.settings_button)
        self.connection = button("连接游戏", self.connect_game, "primary")
        top.addWidget(self.connection)
        layout.addLayout(top)

        middle = row(16)
        left = QVBoxLayout()
        left.setSpacing(12)
        head = row(10)
        self.title = text("驾驶视图", "title")
        self.name = text("", "source")
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.views = QWidget()
        view_row = row(1)
        self.views.setLayout(view_row)
        self.buttons = QButtonGroup(self)
        for i, label in enumerate(("路况 SR", "对照", "原画")):
            switch = button(label, lambda value=False, v=i: self.view_changed(v), "view")
            switch.setCheckable(True)
            self.buttons.addButton(switch, i)
            view_row.addWidget(switch)
        self.buttons.button(0).setChecked(True)
        head.addWidget(self.title)
        head.addWidget(self.views)
        head.addWidget(self.name, 1)
        self.recent = button("打开最近截图", self.last_shot, "flat")
        self.recent.setToolTip("从欧卡 2 的 screenshot 文件夹读取最新截图")
        head.addWidget(self.recent)
        self.marks = checkbox("识别标记")
        self.cab_check = checkbox("车载 SR", cab)
        self.cab_check.setToolTip("以仅观察模式显示到 MAN 右侧 GPS 屏。取消勾选后恢复导航。")
        self.cab_check.toggled.connect(self.toggle_cab)
        self.overlay = checkbox("游戏内叠加", self.opts.overlay and not cab)
        self.overlay.setToolTip("仅游戏前台驾驶时显示。SR 为小窗，原画为道路标记，对照同时显示两者。")
        self.marks.toggled.connect(self.marking)
        self.overlay.toggled.connect(self.toggle_overlay)
        head.addWidget(self.marks)
        head.addWidget(self.overlay)
        head.addWidget(self.cab_check)
        left.addLayout(head)
        self.preview = Preview()
        left.addWidget(self.preview, 1)

        self.timeline = QWidget()
        playback = row()
        self.timeline.setLayout(playback)
        self.play = button("暂停", self.pause)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setTracking(False)
        self.slider.valueChanged.connect(self.seek)
        self.position = text("", "sub")
        self.position.setMinimumWidth(102)
        self.position.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        playback.addWidget(self.play)
        playback.addWidget(self.slider, 1)
        playback.addWidget(self.position)
        left.addWidget(self.timeline)
        self.timeline.hide()

        strip = QWidget()
        strip.setObjectName("strip")
        controls = row(14)
        controls.setContentsMargins(16, 13, 16, 13)
        strip.setLayout(controls)
        controls.addWidget(text("辅助模式", "sub"))
        self.modes = QComboBox()
        self.modes.addItems(MODES)
        self.modes.currentIndexChanged.connect(self.mode)
        self.modes.setToolTip(
            "车载 SR 启动器已锁定仅观察" if cab else "只有实时连接下可切换模式。回放不会向游戏发送任何指令。"
        )
        controls.addWidget(self.modes)
        status = QVBoxLayout()
        status.setSpacing(3)
        self.summary = text("正在启动", "accent")
        self.detail = text("", "sub")
        for line in (self.summary, self.detail):
            line.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            status.addWidget(line)
        controls.addLayout(status, 1)
        self.stop = button("解除辅助", self.disarm, "stop")
        self.stop.setToolTip("立即回到仅观察。游戏前台按 End 也可解除。")
        controls.addWidget(self.stop)
        left.addWidget(strip)
        middle.addLayout(left, 1)
        self.panel = Instruments()
        middle.addWidget(self.panel)
        layout.addLayout(middle, 1)

        bottom = row(16)
        self.backend = text("本地推理", "sub")
        self.performance = text("", "sub")
        self.performance.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bottom.addWidget(self.backend)
        bottom.addWidget(self.performance, 1)
        bottom.addWidget(text("openpilot   /   ETS2LA", "sub"))
        layout.addLayout(bottom)
        QShortcut(QKeySequence.Open, self).activated.connect(self.open_file)
        QShortcut(QKeySequence("Space"), self).activated.connect(self.pause)
        QShortcut(QKeySequence("End"), self).activated.connect(self.disarm)
        self.setMinimumSize(1000, 660)
        screen = self.screen().availableGeometry()
        self.resize(min(1270, screen.width() - 40), min(780, screen.height() - 44))
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        self.tick()
        self.worker.start()
        self.timer.start()

    def view_changed(self, index):
        self.preview.view = self.hud.view = index
        self.preview.update()
        self.hud.update()

    def mode(self, index):
        mode = Mode(index)
        if mode != Mode.OBSERVE and (
            self.observe_only or self.cab_check.isChecked() or self.worker.state.kind != "live"
        ):
            self.disarm()
            return
        if mode == self.opts.mode:
            return
        self.opts = replace(self.opts, mode=mode)
        self.worker.command("options", self.opts)
        self.seen = None

    def disarm(self):
        self.modes.setCurrentIndex(0)

    def connect_game(self):
        if self.closing or self.updates.operation == "prepare" or self.updates.installing:
            return
        self.disarm()
        self.worker.command("stop" if self.worker.state.kind == "live" else "live")

    def load(self, path):
        if self.closing or self.updates.operation == "prepare" or self.updates.installing:
            return
        self.disarm()
        self.worker.command("open", Path(path))

    def dragEnterEvent(self, event):
        files = event.mimeData().urls()
        if len(files) == 1 and files[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.load(event.mimeData().urls()[0].toLocalFile())
        event.acceptProposedAction()

    def last_shot(self):
        folder = documents() / "Euro Truck Simulator 2" / "screenshot"
        try:
            shots = (p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES and p.is_file())
            self.load(max(shots, key=lambda p: p.stat().st_mtime_ns))
        except (OSError, ValueError):
            self.open_file()

    def open_file(self):
        self.disarm()
        folder = documents() / "Euro Truck Simulator 2" / "screenshot"
        file, _ = QFileDialog.getOpenFileName(
            self,
            "打开图片、视频或回放",
            str(folder if folder.is_dir() else documents()),
            "本地画面 (*.png *.jpg *.jpeg *.bmp *.webp *.mp4 *.avi *.m4v *.mkv *.mov frames.jsonl);;录制回放 (frames.jsonl)",
        )
        if file:
            self.load(file)

    def pause(self):
        if self.worker.state.kind in ("clip", "video"):
            self.worker.command("pause")

    def seek(self, index):
        if self.worker.state.kind in ("clip", "video"):
            self.worker.command("seek", index)

    def recording(self):
        if self.worker.state.recording:
            self.worker.command("record")
            return
        self.disarm()
        path = QFileDialog.getExistingDirectory(
            self, "选择本地录制目录，将保存游戏画面和遥测", str(documents())
        )
        if path:
            self.worker.command("record", Path(path))

    def update_badge(self):
        self.settings_button.setText("设置 · 有更新" if self.updates.release else "设置")

    def preferences(self):
        self.disarm()
        popup = Settings(self, self.opts, self.updates)
        if popup.exec() == QDialog.Accepted:
            self.opts = popup.options()
            save_options(self.settings, self.opts)
            if not self.updates.installing:
                self.worker.command("options", self.opts)
        popup.deleteLater()
        if self.updates.installing:
            self.close()

    def marking(self, checked):
        self.preview.show_marks = self.hud.show_marks = checked
        self.preview.update()
        self.hud.update()

    def toggle_cab(self, checked):
        self.disarm()
        self.seen = None
        if not checked:
            self.phone.stop()
            self.cab.close()
        self.overlay.blockSignals(True)
        self.overlay.setChecked(not checked and self.opts.overlay)
        self.overlay.blockSignals(False)

    def toggle_overlay(self, checked):
        self.opts = replace(self.opts, overlay=checked)
        save_options(self.settings, self.opts)

    def tick(self):
        s = self.worker.state
        try:
            note = self.worker.notify.get_nowait()
        except queue.Empty:
            pass
        else:
            # Never pop up a modal dialog over the game while the player drives.
            self.record.setToolTip(note)
            self.statusBar().showMessage(note.replace("\n", "    "), 10000)
        cab = s.kind == "live" and self.cab_check.isChecked() and not self.closing
        self.phone.sync(s.target if cab else None)
        self.mobile.setVisible(bool(self.phone.target))
        self.cab.sync(s, cab and self.opts.mode == self.worker.opts.mode == Mode.OBSERVE)
        self.hud.sync(s, self.opts.overlay and not self.closing and not cab)
        expired = bool(s.result and not current(s))
        if s is self.seen and expired == self.expired:
            return
        self.expired = expired
        self.seen = s
        live = s.kind == "live"
        playable = s.kind in ("video", "clip")
        if not live:
            self.disarm()
        self.preview.state = self.panel.state = s
        self.preview.update()
        self.panel.update()
        self.connection.setText("断开游戏" if live else "连接游戏")
        restyle(self.connection, "stop" if live else "primary")
        self.connection.setEnabled(bool(s.provider))
        self.open_button.setEnabled(bool(s.provider))
        self.record.setEnabled(live)
        self.record.setText("结束录制" if s.recording else "开始录制")
        restyle(self.record, "stop" if s.recording else "")
        self.recent.setVisible(not live)
        self.recent.setEnabled(bool(s.provider))
        self.views.setVisible(s.result is not None)
        self.title.setVisible(not s.result)
        self.marks.setVisible(bool(s.result))
        self.title.setText(
            {"image": "截图分析", "live": "实时画面", "clip": "录制回放", "video": "视频回放"}.get(
                s.kind, "驾驶视图"
            )
        )
        name = "实时 · 欧卡 2" if live else s.name
        self.name.setText(
            self.name.fontMetrics().elidedText(name, Qt.ElideMiddle, max(10, self.name.width()))
        )
        self.name.setToolTip(s.name)
        self.cab_check.setVisible(live)
        self.overlay.setEnabled(not cab)
        self.modes.setEnabled(live and not (cab or self.observe_only))
        armed = self.opts.mode != Mode.OBSERVE and live
        self.stop.setVisible(armed)
        self.badge.setText(("辅助中" if s.engaged and not expired else "未接管") if armed else "仅观察")
        restyle(self.badge, "armed" if armed else "readOnly")
        self.timeline.setVisible(playable)
        if playable:
            self.play.setText(("重播" if s.index >= s.count else "播放") if s.paused else "暂停")
            self.position.setText(f"{s.index} / {s.count} 帧")
            if not self.slider.isSliderDown():
                self.slider.blockSignals(True)
                self.slider.setRange(0, max(0, s.count - 1))
                self.slider.setValue(max(0, s.index - 1))
                self.slider.blockSignals(False)
        summary = "等待新画面 · 未接管" if expired else info(s)
        self.summary.setText(
            self.summary.fontMetrics().elidedText(
                summary, Qt.ElideRight, max(230, self.summary.width())
            )
        )
        self.summary.setToolTip(summary)
        if armed:
            detail = "End 解除辅助  ·  手动操作优先"
        elif live:
            detail = f"{self.cab.message}  ·  仅观察" if cab else "当前只读，车辆由玩家控制"
        elif s.kind == "idle":
            detail = "固定驾驶室视角，在游戏中进入驾驶"
        else:
            detail = "文件分析与游戏控制隔离"
        self.detail.setText(detail)
        self.backend.setText(f"●  {s.provider}" if s.provider else "本地推理")
        d = current(s)
        metrics = ["仅在本机处理画面"]
        if d:
            metrics = [f"分析 {d.elapsed:.1f} ms"]
            if live:
                metrics.insert(0, f"{s.fps:.1f} FPS")
                if s.hdr:
                    metrics.insert(0, "HDR")
                metrics.append(f"帧延迟 {s.age_ms:.0f} ms")
            elif playable:
                metrics.insert(0, f"{int(d.stamp // 60):02d}:{int(d.stamp % 60):02d}")
        self.performance.setText("    ·    ".join(metrics))

    def closeEvent(self, event):
        if self.updates.operation == "prepare":
            event.ignore()
            return
        if not self.closing:
            self.closing = True
            self.timer.stop()
            self.phone.stop()
            self.cab.close()
            self.hud.close()
            self.worker.shutdown()
            self.updates.shutdown()
        if self.worker.is_alive() or self.updates.operation == "download":
            event.ignore()
            self.setEnabled(False)
            self.setWindowTitle("EUCarAssister  ·  正在结束后台任务并保存录制")
            QTimer.singleShot(60, self.close)
        else:
            event.accept()
