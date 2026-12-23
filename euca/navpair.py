"""Pair a phone with one active, read-only SR session, without activating the window."""
from io import BytesIO

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QVBoxLayout

from .settings import button, text


class PhonePairing(QDialog):
    def __init__(self):
        # Independent top level: the dedicated SR launcher minimizes the dashboard.
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle("EUCarAssister · 手机导航")
        self.setFixedWidth(332)
        self.target = self.server = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(text("扫码打开手机导航", "brand"))
        self.hint = text("手机和电脑需连接同一可信局域网", "sub")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.network = QComboBox()
        self.network.activated.connect(self.start)
        layout.addWidget(self.network)
        self.code = text("")
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setWordWrap(True)
        self.code.setFixedSize(288, 288)
        self.code.setStyleSheet("background: white; color: #153248; padding: 4px; border-radius: 12px")
        layout.addWidget(self.code)
        self.note = text("仅共享游戏地图和遥测 · HTTP 未加密", "sub")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.stop_button = button("停止共享", self.pause)
        self.done = button("收起", self.hide, "primary")
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.done, 1)
        layout.addLayout(buttons)
        self.timeout = QTimer(self, singleShot=True, interval=60000)
        self.timeout.timeout.connect(self.hide)

    def sync(self, target):
        if target != self.target:
            self.stop()
            self.target = target
            if target:
                self.reveal()
        elif self.server and self.server.paired.is_set():
            if self.isVisible() and self.close_on_pair:
                self.hide()

    def reveal(self):
        if not self.target:
            return
        self.close_on_pair = not self.server or not self.server.paired.is_set()
        if not self.server:
            self.refresh()
        self.adjustSize()
        rect = self.screen().availableGeometry()
        self.move(rect.right() - self.width() - 28, rect.top() + 52)
        self.show()
        self.timeout.start()

    def refresh(self):
        self.network.clear()
        try:
            from .nav import addresses
            hosts = addresses()
        except ImportError:
            self.error("缺少导航依赖，请运行 setup.cmd")
            return
        self.network.addItems(hosts)
        self.network.setVisible(len(hosts) > 1)
        if not hosts:
            self.error("未找到局域网，请检查 Wi-Fi 或网线。")
        elif len(hosts) > 1:
            self.network.setPlaceholderText("选择和手机同网段的地址")
            self.network.setCurrentIndex(-1)
            self.error("请选择与手机同网段的电脑 IP 地址。")
        else:
            self.start()

    def start(self):
        from .nav import Navigation, segno
        self.release()
        try:
            self.server = Navigation(self.network.currentText(), self.target)
            qr = segno.make(self.server.url, error="M", micro=False)
            buf = BytesIO()
            qr.save(buf, kind="png", scale=276 // qr.symbol_size()[0])
            pixmap = QPixmap()
            if not pixmap.loadFromData(buf.getvalue(), "PNG"):
                raise ValueError
            self.code.setPixmap(pixmap)
            self.server.thread.start()
        except FileNotFoundError:
            self.error("缺少地图或网页文件，请检查工程并重建导航地图。")
        except (OSError, ValueError, RuntimeError):
            self.error("无法开启共享。请检查网络，或关闭已单独启动的导航服务后重试。")
        else:
            self.stop_button.setText("停止共享")
            self.close_on_pair = True

    def error(self, message):
        self.release()
        self.code.setText(message)
        self.stop_button.setText("重试")

    def release(self):
        if self.server:
            self.server.stop()
            self.server = None
        self.code.clear()

    def pause(self):
        if self.server:
            self.release()
            self.hide()
        else:
            self.refresh()

    def stop(self):
        self.target = None
        self.timeout.stop()
        self.hide()
        self.release()
