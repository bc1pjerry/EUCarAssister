"""Validated local preferences. No control mode or authority is persisted."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import math
import os
import subprocess

from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import plugin
from .assets import ROOT
from .control import Options, Camera

# field, label, low, high, increment, decimals, suffix
CAMERA = (
    ("hfov", "水平视场角", 42, 115, 1, 1, " °"),
    ("horizon", "地平线高度比", 0.24, 0.68, 0.005, 3, ""),
    ("center", "消失点水平比", 0.28, 0.72, 0.005, 3, ""),
    ("height", "视点离地高度", 1.0, 4.0, 0.05, 2, " m"),
    ("offset", "驾驶位左偏量", -1.25, 1.25, 0.05, 2, " m"),
)
DRIVING = (
    ("speed_kmh", "最高目标速度", 30, 100, 5, 0, " km/h"),
    ("headway", "跟车时距", 1.6, 4.5, 0.1, 1, " s"),
    ("gain", "转向增益", 0.4, 1.8, 0.05, 2, " ×"),
)
MAINTENANCE = {"配置游戏": "--repair", "重建地图": "--map", "卸载": "--uninstall"}


def maintenance_blocker(window):
    """Both maintenance and in-app updates exit the dashboard and change local files."""
    if window.worker.state.preparing:
        return "正在准备本地资源，请稍后再试。"
    if window.busy() or window.updates.operation:
        return "助手正在连接、检查更新或处理后台任务，请稍后再试。"
    state = window.worker.state
    if state.kind == "live" or state.engaged or state.recording:
        return "请先结束录制并断开游戏连接。"
    if window.phone.server:
        return "请先在手机导航窗口停止共享。"
    try:
        if plugin.running():
            return "请先退出欧卡 2。"
    except (OSError, RuntimeError):
        return "无法确认游戏已退出，请稍后重试。"
    return ""


def load_options(store: QSettings):
    def values(specs, defaults):
        result = {}
        for key, _, low, high, _, decimals, _ in specs:
            v = getattr(defaults, key)
            try:
                field = float(store.value(key, v))
                if math.isfinite(field) and low <= field <= high:
                    v = field if decimals else int(field)
            except (TypeError, ValueError, OverflowError):
                pass
            result[key] = v
        return result

    def flag(name, default):
        return str(store.value(name, default)).lower() in ("true", "1")

    return Options(
        camera=Camera(**values(CAMERA, Camera())),
        **values(DRIVING, Options()),
        left_traffic=flag("left_traffic", False),
        overlay=flag("overlay", True),
    )


def save_options(store: QSettings, opt: Options):
    for specs, obj in ((CAMERA, opt.camera), (DRIVING, opt)):
        for key, *_ in specs:
            store.setValue(key, getattr(obj, key))
    store.setValue("left_traffic", opt.left_traffic)
    store.setValue("overlay", opt.overlay)
    store.sync()


def text(value, style=""):
    widget = QLabel(value)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    return widget


def button(name, fn, style=""):
    b = QPushButton(name)
    b.setObjectName(style)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(fn)
    b.setAutoDefault(False)
    return b


def setting_row(title, hint, *controls):
    row = QHBoxLayout()
    row.setSpacing(16)
    labels = QVBoxLayout()
    labels.setSpacing(5)
    labels.addWidget(text(title))
    labels.addWidget(text(hint, "sub") if isinstance(hint, str) else hint)
    row.addLayout(labels, 1)
    for control in controls:
        row.addWidget(control)
    return row


class Settings(QDialog):
    def __init__(self, parent, opt, updates=None, *, estimate=None):
        super().__init__(parent)
        self.setWindowTitle("欧卡助手  ·  设置")
        self.maintenance = False
        self.setMinimumWidth(700)
        self.opt = opt
        self.edits = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 14, 24, 22)
        layout.setSpacing(26)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("settingsTabs")
        self.tabs.tabBar().setObjectName("settingsBar")
        layout.addWidget(self.tabs)
        self.driving_page()
        self.estimate = estimate
        self.tuning_page()
        self.fill(opt)
        self.plugin_page()
        launcher = (ROOT / "EuroGo.exe").is_file()
        if updates is not None or launcher:
            self.maintenance_page(updates, launcher)

        actions = QHBoxLayout()
        actions.setSpacing(16)
        self.reset = button("恢复本页默认值", self.reset_page)
        self.tabs.currentChanged.connect(lambda index: self.reset.setVisible(index < 2))
        actions.addWidget(self.reset)
        actions.addStretch()
        cancel = button("取消", self.reject)
        cancel.setMinimumWidth(96)
        save = button("保存设置", self.accept, "primary")
        save.setMinimumWidth(112)
        actions.addWidget(cancel)
        actions.addWidget(save)
        layout.addLayout(actions)
        if updates is not None and updates.release:
            self.tabs.setCurrentIndex(self.tabs.count() - 1)

    def page(self, name):
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(4, 22, 4, 4)
        layout.setSpacing(20)
        self.tabs.addTab(wrapper, name)
        return layout

    def editor(self, spec):
        key, label, low, high, step, places, suffix = spec
        spin = QDoubleSpinBox()
        spin.setAccessibleName(label)
        spin.setDecimals(places)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setSuffix(suffix)
        spin.setFixedWidth(152)
        self.edits[key] = spin
        return spin

    def driving_page(self):
        page = self.page("常用设置")
        page.addWidget(text("驾驶辅助", "title"))
        speed, headway, _ = DRIVING
        page.addLayout(setting_row(speed[1], "读到更低的道路限速时，自动降低目标速度。", self.editor(speed)))
        page.addLayout(setting_row(headway[1], "数值越大，与前车保持的距离越远。", self.editor(headway)))
        self.left = QCheckBox("靠左通行")
        self.left.setMinimumWidth(152)
        page.addLayout(setting_row("通行方向", "在英国等靠左行驶的地区勾选。", self.left))
        page.addStretch()
        page.addWidget(text("保存后保持仅观察模式。驾驶室视角和转向增益可在「高级微调」中调整。", "sub"))

    def tuning_page(self):
        page = self.page("高级微调")
        suggestion = button("采用估算值", self.apply_estimate)
        suggestion.setMinimumWidth(112)
        suggestion.setEnabled(self.estimate is not None)
        if self.estimate:
            horizon, center = self.estimate
            hint = f"地平线高度比 {horizon:.3f}    消失点水平比 {center:.3f}"
        else:
            hint = "视角未知。请在标线清晰的直路上保持正视片刻，或打开正视截图。"
        page.addLayout(setting_row("从车道线估算视角", hint, suggestion))
        grid = QGridLayout()
        grid.setVerticalSpacing(16)
        grid.setHorizontalSpacing(16)
        grid.setColumnMinimumWidth(2, 12)
        hfov, horizon, center, height, offset = CAMERA
        for i, spec in enumerate((horizon, center, hfov, height, offset, DRIVING[2])):
            row, col = i // 2, (i % 2) * 3
            grid.addWidget(text(spec[1]), row, col)
            grid.addWidget(self.editor(spec), row, col + 1)
        page.addLayout(grid)
        page.addWidget(text("比例从画面左上角起算，右舵偏移填负值。转向增益仅影响辅助输出。\n"
                            "仅观察时自动对齐默认地平线。辅助驾驶使用已保存的标定，截图估算仅供参考。", "sub"))
        page.addStretch()

    def apply_estimate(self):
        if self.estimate:
            horizon, center = self.estimate
            self.edits["horizon"].setValue(horizon)
            self.edits["center"].setValue(center)

    def plugin_page(self):
        page = self.page("欧卡 2 插件")
        self.path = text("", "sub")
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        select = button("选择游戏", self.select)
        select.setMinimumWidth(112)
        page.addLayout(setting_row("游戏程序", self.path, select))
        self.game = plugin.steam_game()
        self.modules = {}
        for dll, title in ((plugin.PLUGIN, "遥测与输入"), (plugin.SCREEN, "车载 SR 显示"),
                           (plugin.NAV, "手机导航")):
            state = text("", "accent")
            action = button("", lambda checked=False, key=dll: self.install(key))
            action.setMinimumWidth(112)
            action.setToolTip(dll)
            self.modules[dll] = state, action
            row = QHBoxLayout()
            row.setSpacing(16)
            row.addWidget(text(title))
            row.addStretch()
            row.addWidget(state)
            row.addWidget(action)
            page.addLayout(row)
        page.addStretch()
        self.plugin_note = text("", "sub")
        page.addWidget(self.plugin_note)
        self.refresh()

    def maintenance_page(self, updates, launcher):
        page = self.page("程序维护")
        if updates is not None:
            page.addWidget(updates.controls(self))
        if launcher:
            page.addWidget(text("游戏维护", "title"))
            for name, title, hint in (("配置游戏", "游戏目录与插件", "选择游戏目录，检查并补齐助手插件。"),
                                      ("重建地图", "本机导航地图", "游戏升级或调整 DLC 后，可重新生成地图。")):
                action = button(name, lambda checked=False, n=name: self.maintain(n))
                action.setMinimumWidth(112)
                page.addLayout(setting_row(title, hint, action))
        page.addStretch()
        if launcher:
            remove = QHBoxLayout()
            remove.setSpacing(20)
            uninstall = button("卸载", lambda: self.maintain("卸载"), "stop")
            uninstall.setMinimumWidth(112)
            remove.addWidget(uninstall)
            remove.addWidget(text("移除助手管理的组件，保留个人设置和录制。", "sub"))
            remove.addStretch()
            page.addLayout(remove)

    def maintain(self, name):
        if self.maintenance:
            return
        window = self.parentWidget()
        if reason := maintenance_blocker(window):
            QMessageBox.information(self, name, reason)
            return
        if QMessageBox.question(
            self, name, f"退出欧卡助手并打开“{name}”窗口？\n未保存的设置将丢失。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) != QMessageBox.Yes:
            return
        if reason := maintenance_blocker(window):
            QMessageBox.information(self, name, reason)
            return
        try:
            subprocess.Popen([ROOT / "EuroGo.exe", MAINTENANCE[name], "--wait", str(os.getpid())],
                             cwd=ROOT)
        except OSError:
            QMessageBox.warning(self, name, "无法启动维护程序，请检查 EuroGo.exe 是否可用。")
            return
        self.maintenance = True
        self.reject()

    def reset_page(self):
        self.fill(Options(), self.tabs.currentIndex())

    def fill(self, opt, page=None):
        for specs, obj in ((CAMERA, opt.camera), (DRIVING, opt)):
            for k, *_ in specs:
                field_page = 0 if k in ("speed_kmh", "headway") else 1
                if page is None or page == field_page:
                    self.edits[k].setValue(getattr(obj, k))
        if page is None or page == 0:
            self.left.setChecked(opt.left_traffic)

    def options(self):
        cam = Camera(**{k: self.edits[k].value() for k, *_ in CAMERA})
        return replace(
            self.opt,
            camera=cam,
            left_traffic=self.left.isChecked(),
            speed_kmh=int(self.edits["speed_kmh"].value()),
            headway=self.edits["headway"].value(),
            gain=self.edits["gain"].value(),
        )

    def select(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择欧卡 2 的 64 位程序", "", "欧卡 2 (eurotrucks2.exe)"
        )
        if path:
            self.game = Path(path)
            self.refresh()

    def refresh(self):
        path = str(self.game or "请选择 bin/win_x64/eurotrucks2.exe")
        self.path.setToolTip(path)
        self.path.setText(self.path.fontMetrics().elidedText(path, Qt.ElideMiddle, 412))
        try:
            running = plugin.running()
            note = "游戏运行中，退出后可更改插件。" if running else "更改插件需要先退出游戏。"
        except (OSError, RuntimeError):
            running = True
            note = "无法确认游戏状态，暂时不能更改插件。"
        self.plugin_note.setText(note + "插件操作确认后立即生效。")
        for module, (state, action) in self.modules.items():
            try:
                status = plugin.status(self.game, module)
            except (OSError, RuntimeError) as exc:
                status = "无法检查"
                state.setToolTip(str(exc))
            else:
                state.setToolTip("")
            state.setText(status)
            action.setText("卸载插件" if status == "已安装" else "安装插件")
            action.setEnabled(status in ("已安装", "未安装") and not running)

    def install(self, module):
        try:
            path = plugin.destination(self.game, module)
            remove = plugin.status(self.game, module) == "已安装"
            action = "卸载" if remove else "安装"
            if QMessageBox.question(
                self,
                f"{action}插件",
                f"确定{action}此插件？\n{path}",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) == QMessageBox.Yes:
                plugin.install(self.game, remove, module)
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "插件操作未完成", str(exc))
        self.refresh()
