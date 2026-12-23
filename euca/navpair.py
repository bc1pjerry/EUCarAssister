"""Pair a phone independently or for the lifetime of a read-only SR session."""
from io import BytesIO
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QVBoxLayout

from .navtrace import AdvisorReader, LEASE, live_trace
from .settings import button, text


class PhonePairing(QDialog):
    returned = Signal()

    def __init__(self):
        # Independent top level: the dedicated SR launcher minimizes the dashboard.
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle("欧卡助手 · 手机导航")
        self.setFixedWidth(350)
        self.target = self.server = None
        self.standalone = False
        self.reader = None
        self.retry_after = 0.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.setSpacing(9)
        layout.addWidget(text("扫码打开手机导航", "brand"))
        self.hint = text("请连接同一可信局域网，勿转发二维码。\n"
                         "配对后只读游戏 GPS 路线，节点不可用时在本机识别前台小地图。"
                         "仅共享地图、遥测和路线，不保存或传输画面。", "sub")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.network = QComboBox()
        self.network.hide()
        self.network.activated.connect(self.start)
        layout.addWidget(self.network)
        self.code = text("")
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setWordWrap(True)
        self.code.setFixedSize(288, 288)
        self.code.setStyleSheet("background: white; color: #153248; padding: 4px; border-radius: 12px")
        layout.addWidget(self.code, alignment=Qt.AlignCenter)
        self.note = text("HTTP 未加密", "sub")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.stop_button = button("停止共享", self.pause)
        self.back = button("返回助手", self.restore)
        self.done = button("收起", self.hide, "primary")
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.back)
        buttons.addWidget(self.done, 1)
        layout.addLayout(buttons)
        self.timeout = QTimer(self, singleShot=True, interval=60000)
        self.timeout.timeout.connect(self.hide)

    def sync(self, target):
        if target != self.target:
            self.clear_trace()
            # A manually started session keeps its URL across SR switches.
            # During SR, restrict its telemetry to the same confirmed game.
            if self.standalone and self.server:
                self.server.target = target
            else:
                self.stop()
            self.target = target
            if target and (not self.server or not self.server.paired.is_set()):
                self.reveal()
        elif self.server and self.server.paired.is_set():
            if self.isVisible() and self.close_on_pair:
                self.hide()

    def reading(self):
        return self.reader is not None and self.reader.is_alive()

    def clear_trace(self):
        if self.server:
            self.server.trace = None
        if self.reader:
            self.reader.cancel.set()
            if not self.reading():
                self.reader = None

    def share_trace(self, state, sample, *, idle):
        server = self.server
        now = time.perf_counter()
        last_fix = getattr(server, "last_fix", 0.0)
        if not (server and server.want_trace and server.paired.is_set()
                and last_fix and 0 <= now - last_fix < LEASE):
            self.clear_trace()
            return
        if state.kind == "live" and (server.target is None or server.target == state.target):
            if self.reader:
                self.clear_trace()
            server.trace = live_trace(state, sample, now)
            return
        if not (idle and self.standalone and state.kind == "idle" and not state.preparing):
            self.clear_trace()
            return
        if not self.reading():
            server.trace = None
            if now < self.retry_after:
                return
            self.retry_after = now + 1.0
            self.reader = AdvisorReader(last_fix)
            try:
                self.reader.start()
            except RuntimeError:
                self.reader = None
                return
        self.reader.until = last_fix + LEASE
        trace = self.reader.trace
        server.trace = trace if trace and self.reader.active() and 0 <= now - trace[1] < .4 else None

    def restore(self):
        self.hide()
        self.returned.emit()

    def reveal(self):
        self.close_on_pair = not self.server or not self.server.paired.is_set()
        if not self.server:
            self.refresh()
        self.adjustSize()
        rect = self.screen().availableGeometry()
        self.move(rect.right() - self.width() - 28,
                  rect.top() + max(0, min(52, rect.height() - self.height())))
        self.show()
        self.timeout.start()

    def refresh(self):
        self.network.clear()
        try:
            from .nav import addresses
            hosts = addresses()
        except ImportError:
            self.error("缺少导航依赖，请前往 设置 → 程序维护 → 配置游戏。")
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
        standalone = self.standalone or self.target is None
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
            self.standalone = standalone
            self.note.setText("独立共享 · HTTP 未加密" if standalone else "关闭车载 SR 后停止共享 · HTTP 未加密")
            self.stop_button.setText("停止共享")
            self.close_on_pair = True
            self.timeout.start()

    def error(self, message):
        self.release()
        self.code.setText(message)
        self.stop_button.setText("重试")

    def release(self):
        self.clear_trace()
        if self.server:
            self.server.stop()
            self.server = None
        self.standalone = False
        self.note.setText("HTTP 未加密")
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
