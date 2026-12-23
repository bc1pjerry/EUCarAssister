"""The desktop preview and mouse-transparent game layer share the same projection."""

from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QColor,
    QPainter,
    QFont,
    QImage,
    QPen,
    QPixmap,
    QIcon,
    QPolygonF,
    QPainterPath,
    QLinearGradient,
)
from PySide6.QtWidgets import QWidget, QApplication, QSizePolicy

from .road import project_lanes
from .runtime import State
from .surround import NAMES
from .markings import LANE_WIDTH

MINT = "#4be5c0"
SKY = "#77baff"
LIGHT = "#f3f6fa"
MUTED = "#97a6b7"
AMBER = "#ffbf6e"
CORAL = "#ff7b79"
PANEL = "#141c26"
DARK = "#0a1017"
CENTER = Qt.AlignCenter
LEFT = Qt.AlignLeft | Qt.AlignVCenter
RIGHT = Qt.AlignRight | Qt.AlignVCenter


def font(px, bold=False, face="Microsoft YaHei UI"):
    f = QFont(face)
    f.setPixelSize(int(px))
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return f


def label(p, bounds, text, px=13, color=LIGHT, align=LEFT, bold=False, face="Microsoft YaHei UI"):
    p.setPen(QColor(color))
    p.setFont(font(px, bold, face))
    p.drawText(QRectF(*bounds), int(align), str(text))


def box(p, rect, color, radius=6):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(*rect), radius, radius)


def stroke(p, color, width=1.0):
    p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)


def poly(points):
    return QPolygonF([QPointF(float(x), float(y)) for x, y in points])


def logo():
    canvas = QPixmap(96, 96)
    canvas.fill(Qt.transparent)
    with QPainter(canvas) as p:
        p.setRenderHint(QPainter.Antialiasing)
        box(p, (1, 1, 94, 94), MINT, 25)
        p.setBrush(QColor("#092326"))
        p.drawPolygon(poly([(37, 18), (45, 18), (28, 78), (11, 78)]))
        p.drawPolygon(poly([(51, 18), (59, 18), (85, 78), (68, 78)]))
        for y, h, w in [(22, 7, 3), (35, 10, 5), (54, 20, 7)]:
            box(p, (48 - w / 2, y, w, h), "#092326", 1)
    return QIcon(canvas)


def tag(p, x, y, text, tint=MINT, size=13):
    p.setFont(font(size, True))
    w = p.fontMetrics().horizontalAdvance(text) + 22
    box(p, (x, y, w, size + 15), "#e00b131c", 7)
    label(p, (x + 1, y, w - 2, size + 14), text, size, tint, CENTER, True)


def lane_fill(p, data, w, h, scale):
    scene = data.scene
    if not scene.lines:
        return
    cam = data.camera
    if scene.paint:
        paint = scene.paint
        y = np.linspace(*paint.bounds, 60)
        a, b = paint.at(y)
        left, right = [np.stack((x * w, y * h), axis=1) for x in (a, b)]
    else:
        left, right = project_lanes(data.prediction, data.road.lanes, cam, w, h)
    p.save()
    p.setClipRect(QRectF(w * 0.18, h * 0.19, w * 0.65, h * 0.49), Qt.IntersectClip)
    p.setPen(Qt.NoPen)
    grad = QLinearGradient(0, h * 0.627, 0, h * cam.horizon)
    grad.setColorAt(0, QColor("#16328cff"))
    grad.setColorAt(0.5, QColor("#71328cff"))
    grad.setColorAt(1, QColor("#10328cff"))
    if not scene.divided:
        p.setBrush(grad)
        p.drawPolygon(poly(np.vstack((left, right[::-1]))))
    for lane in (left, right):
        stroke(p, "#ad123866", 4.2 * scale)
        p.drawPolyline(poly(lane))
        stroke(p, "#eaf8ff", 1.9 * scale)
        p.drawPolyline(poly(lane))
    if scene.path is not None:
        path = scene.path
        if scene.paint:
            x0, x1 = paint.at(y)
            metric = cam.focal(1) * LANE_WIDTH / (x1 - x0)
            offset = np.interp(metric, path[:, 0], path[:, 1]) + cam.offset
            valid = (metric >= path[0, 0]) & (metric <= path[-1, 0])
            x = cam.center + offset * cam.focal(1) / metric
            coords = np.stack((x[valid] * w, y[valid] * h), axis=1)
        else:
            coords = cam.project(w, h, path[:, 0], path[:, 1] + cam.offset, path[:, 0] * 0.0)
        if len(coords) >= 2:
            stroke(p, "#ffffff", 2.7 * scale)
            p.drawPolyline(poly(coords))
    p.restore()


def overlay(p, data, w, h, details=True):
    road, scene = data.road, data.scene
    if scene.hidden or road.exterior:
        return
    scale = max(0.72, min(1.65, w / 1050))
    p.setRenderHint(QPainter.Antialiasing)
    lane_fill(p, data, w, h, scale)
    visible = {v.box: v for v in scene.visible}
    for b in road.objects:
        if b.label not in (0, 1, 2, 3) or b.score < 0.36 or b.bottom > 0.84:
            continue
        if b.mirror:
            if b.label == 3 or b.score < 0.56 or not scene.mirrors[int(b.mirror > 0)]:
                continue
        elif b.label < 3 and b not in visible:
            continue
        x, y, bw, bh = b.x * w, b.y * h, b.w * w, b.h * h
        lead = b in visible and visible[b].lead
        color = AMBER if lead or b.mirror else MINT
        if b.light:
            color = {"红灯": CORAL, "黄灯": AMBER, "绿灯": MINT}[b.light]
        stroke(p, "#80152c3c", 3.6 * scale)
        p.drawRoundedRect(QRectF(x - 2, y - 2, bw + 4, bh + 4), 3, 3)
        stroke(p, color, 1.9 * scale)
        p.drawRoundedRect(QRectF(x - 2, y - 2, bw + 4, bh + 4), 3, 3)
        desc = b.light or (NAMES[b.label] if b.label < 3 else "信号灯")
        if b.mirror:
            desc = "后视镜"
        elif b in visible:
            track = visible[b]
            desc = ("对向" if track.oncoming else "") + track.title
            if track.forward < 90.0:
                desc += f"  ≈{track.forward:.0f} m"
        if details and (lead or b.score > 0.50 or b.light):
            tag(
                p,
                max(4, min(w - 90 * scale, x + bw / 2 - 40 * scale)),
                max(2, y - 32 * scale),
                desc,
                color,
                round(12 * scale),
            )
    if not details:
        return
    route = road.route
    if route.trace:
        pts = poly([(x * w, y * h) for x, y in route.trace])
        stroke(p, "#b90d2232", 4.5 * scale)
        p.drawPolyline(pts)
        stroke(p, MINT, 2.3 * scale)
        p.drawPolyline(pts)
    if road.gate or road.light in ("红灯", "黄灯"):
        tag(
            p,
            w * 0.4,
            h * 0.25,
            "疑似收费栏杆 · 请接管" if road.gate else f"{road.light} · 请接管",
            AMBER,
            round(15 * scale),
        )


def info(s):
    if s.failure:
        return s.failure
    if s.kind != "live" or not s.result:
        return s.status
    truck = s.result.truck
    if not s.fps and s.index > 1:
        return s.status
    if not truck:
        if not s.sdk_flags:
            return "未连接遥测插件"
        if not s.sdk_flags & 4:
            return "已连接插件 · 等待进入驾驶"
        return "等待车辆遥测"
    if not truck.flags & 4:
        return "已暂停 · 未接管"
    if s.result.scene.issue:
        return s.result.scene.issue
    return s.status


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.state = State()
        self.show_marks = True
        self.view = 0
        self.setMinimumSize(440, 252)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def idle(self, p, w, h):
        # A perspective grid keeps the idle state visually distinct from a live feed.
        van = QPointF(w / 2, h * 0.53)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor("#101a25"))
        g.setColorAt(0.57, QColor("#163039"))
        g.setColorAt(1, QColor("#101821"))
        p.fillRect(0, 0, w, h, g)
        p.setPen(QPen(QColor("#35467079"), 1))
        for i in range(-12, 13):
            p.drawLine(van, QPointF(w / 2 + i * w * 0.17, h))
        for i in range(1, 9):
            y = h * (0.53 + 0.47 * (i / 9) ** 2)
            p.drawLine(QPointF(0, y), QPointF(w, y))
        stroke(p, "#764be5c0", 2)
        for sign in (-1, 1):
            p.drawLine(QPointF(w / 2 + sign * w * 0.027, h * 0.58), QPointF(w / 2 + sign * 0.27 * w, h))
        title = "连接欧卡 2，查看道路识别" if self.state.provider else "正在启动本地推理"
        if self.state.failure:
            title = "画面未连接"
        label(p, (0, h * 0.25, w, 42), title, 22, LIGHT, CENTER, True)
        detail = self.state.failure or "也可以将截图、视频或回放文件拖到这里"
        label(
            p,
            (22, h * 0.25 + 47, w - 44, 52),
            detail,
            14,
            AMBER if self.state.failure else MUTED,
            Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
        )

    def camera(self, p, d, width, height, crop=False, details=True):
        image = d.image
        ih, iw = image.shape[:2]
        factor = max(width / iw, height / ih) if crop else min(width / iw, height / ih)
        dw, dh = iw * factor, ih * factor
        p.save()
        p.setClipRect(QRectF(0, 0, width, height), Qt.IntersectClip)
        p.translate((width - dw) * 0.5, (height - dh) * 0.5)
        p.drawImage(
            QRectF(0, 0, dw, dh), QImage(image.data, iw, ih, image.strides[0], QImage.Format_BGR888)
        )
        if self.show_marks and (self.state.kind != "live" or (
                d.fresh(time.perf_counter()) and (not self.state.sdk_flags or self.state.sdk_flags & 4))):
            overlay(p, d, dw, dh, details)
        p.restore()

    def paintEvent(self, event):
        from .sr import render_sr

        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            w, h = self.width(), self.height()
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
            p.setClipPath(clip)
            d = self.state.result
            if not d:
                self.idle(p, w, h)
                return
            p.fillRect(self.rect(), QColor("#080d12"))
            live = self.state.kind == "live"
            stale = live and not d.fresh(time.perf_counter())
            menu = live and self.state.sdk_flags and not self.state.sdk_flags & 4
            if self.view == 2 or menu or stale:
                self.camera(p, d, w, h)
                if menu:
                    tag(p, 14, 14, "游戏菜单或已暂停", LIGHT)
            elif self.view == 1:
                mid = round(w * 0.52)
                self.camera(p, d, mid - 2, h, True)
                p.save()
                p.translate(mid, 0)
                render_sr(p, d, w - mid, h)
                p.restore()
            else:
                render_sr(p, d, w, h)
                cw = min(w * 0.307, h * 0.54)
                ch = cw * d.image.shape[0] / d.image.shape[1]
                if cw > 145 and ch < h * 0.5:
                    p.save()
                    p.translate(w - cw - 16, h - ch - 16)
                    box(p, (-2, -2, cw + 4, ch + 4), "#edffffff", 9)
                    corner = QPainterPath()
                    corner.addRoundedRect(QRectF(0, 0, cw, ch), 8, 8)
                    p.setClipPath(corner, Qt.IntersectClip)
                    self.camera(p, d, cw, ch, details=False)
                    p.restore()
            if self.state.recording:
                tag(p, 14, h - 72, f"●  录制中  {self.state.captured} 帧", CORAL)
            if stale:
                p.fillRect(self.rect(), QColor("#cd080d12"))
                label(p, (0, 0, w, h), "等待新画面 · 未接管", 18, AMBER, CENTER, True)


class Hud(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.view = 0
        self.show_marks = True
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.state = State()

    def sync(self, s, enabled):
        d = s.result
        if not (
            enabled
            and d
            and s.target
            and s.target.focused()
            and d.fresh(time.perf_counter())
            and s.sdk_flags & 4
            and d.truck
        ):
            self.hide()
            return
        rc = s.target.rect()
        if not rc:
            self.hide()
            return
        screen = next(
            (sc for sc in QApplication.screens() if sc.geometry().contains(rc[0] + 1, rc[1] + 1)),
            QApplication.primaryScreen(),
        )
        ratio = screen.devicePixelRatio()
        origin = screen.geometry().topLeft()
        box_rc = (
            origin.x() + round((rc[0] - origin.x()) / ratio),
            origin.y() + round((rc[1] - origin.y()) / ratio),
            round(rc[2] / ratio),
            round(rc[3] / ratio),
        )
        if self.geometry().getRect() != box_rc:
            self.setGeometry(*box_rc)
        if not self.isVisible():
            self.show()
        if self.state is not s:
            self.state = s
            self.update()

    def paintEvent(self, event):
        if not self.state.result:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            data = self.state.result
            if self.show_marks and self.view in (1, 2):
                overlay(p, data, w, h)
            show_gauges = False
            if self.view in (0, 1):
                from .sr import render_sr

                p.save()
                # A small independent surface, never part of the captured HWND.
                edge = min(0.225 * w, 0.355 * h)
                # Leave the default left mirrors and the windscreen unobstructed.
                p.translate(round(w * 0.143), round(h * 0.635))
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(0, 0, edge, edge * 0.92), 12, 12)
                p.setClipPath(clip)
                show_gauges = edge >= 240
                render_sr(p, data, edge, edge * 0.92, detail=show_gauges)
                p.restore()
            text = "辅助中" if self.state.engaged else "未接管"
            note = info(self.state)
            if note and note != "仅观察 · 不发送控制" and (self.view == 2 or note != data.scene.issue):
                text += "    " + note
            if not show_gauges and data.truck and data.truck.valid & 1:
                text = f"{data.truck.speed * 3.6:.0f} km/h    " + text
            size = max(13, round(w / 116))
            p.setFont(font(size, True))
            x = (w - p.fontMetrics().horizontalAdvance(text) - 22) / 2
            tag(p, x, max(17, h * 0.047), text, MINT if self.state.engaged else LIGHT, size)
