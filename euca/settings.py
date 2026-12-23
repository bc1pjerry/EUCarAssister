"""Validated local preferences. No control mode or authority is persisted."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import math

from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import plugin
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


def column():
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(11)
    return wrapper, layout


class Settings(QDialog):
    def __init__(self, parent, opt, updates=None):
        super().__init__(parent)
        self.setWindowTitle("EUCarAssister  ·  设置")
        self.setMinimumWidth(690)
        self.opt = opt
        self.edits = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(12)
        fields = QHBoxLayout()
        fields.setSpacing(38)
        layout.addLayout(fields)
        left, cam = column()
        right, drive = column()
        fields.addWidget(left, 1)
        fields.addWidget(right, 1)
        for specs, title, group in ((CAMERA, "驾驶室视角", cam), (DRIVING, "驾驶辅助", drive)):
            group.addWidget(text(title, "title"))
            grid = QFormLayout()
            grid.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(9)
            for k, name, low, high, step, places, suffix in specs:
                spin = QDoubleSpinBox()
                spin.setDecimals(places)
                spin.setRange(low, high)
                spin.setSingleStep(step)
                spin.setSuffix(suffix)
                spin.setMinimumWidth(146)
                self.edits[k] = spin
                grid.addRow(name, spin)
            group.addLayout(grid)
        cam.addWidget(text("以左上角为原点。右舵驾驶位填负值。", "sub"))
        self.left = QCheckBox("靠左通行（英国等）")
        drive.addWidget(self.left)
        drive.addWidget(text("转向增益只影响辅助输出。\n跟车与导航辅助仍需玩家随时接管。", "sub"))
        drive.addStretch()
        self.fill(opt)
        tools = QHBoxLayout()
        tools.addWidget(text("欧卡 2 插件", "title"))
        tools.addStretch()
        tools.addWidget(button("选择游戏", self.select))
        layout.addLayout(tools)
        self.game = plugin.steam_game()
        self.path = text("", "sub")
        self.path.setWordWrap(True)
        layout.addWidget(self.path)
        self.modules = {}
        for dll, title in ((plugin.PLUGIN, "遥测与输入"), (plugin.SCREEN, "车载 SR 显示")):
            row = QHBoxLayout()
            state = text("", "accent")
            action = button("", lambda checked=False, key=dll: self.install(key))
            action.setToolTip(dll)
            self.modules[dll] = state, action
            row.addWidget(text(title))
            row.addSpacing(10)
            row.addWidget(state)
            row.addStretch()
            row.addWidget(action)
            layout.addLayout(row)
        self.refresh()
        layout.addWidget(
            text("更改插件需要先退出游戏。保存视角或驾驶参数会清空模型历史并解除当前辅助。", "sub")
        )
        if updates is not None:
            layout.addWidget(updates.controls(self))
        actions = QHBoxLayout()
        actions.addWidget(button("恢复默认参数", lambda: self.fill(Options())))
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        actions.addWidget(button("保存设置", self.accept, "primary"))
        layout.addLayout(actions)

    def fill(self, opt):
        for specs, obj in ((CAMERA, opt.camera), (DRIVING, opt)):
            for k, *_ in specs:
                self.edits[k].setValue(getattr(obj, k))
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
        self.path.setText(str(self.game or "请选择 bin/win_x64/eurotrucks2.exe"))
        for module, (state, action) in self.modules.items():
            try:
                status = plugin.status(self.game, module)
                running = plugin.running()
            except (OSError, RuntimeError) as exc:
                state.setText(str(exc))
                action.setDisabled(True)
                continue
            state.setText(status + ("  ·  游戏运行中" if running else ""))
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
