"""Read-only gauges. Never substitute estimated or stale numbers for SDK data."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QWidget

from .drawing import (
    label,
    box,
    stroke,
    State,
    MINT,
    LIGHT,
    MUTED,
    AMBER,
    SKY,
    CORAL,
    CENTER,
    RIGHT,
    LEFT,
    PANEL,
)


def current(state: State):
    d = state.result
    return d if d and (state.kind != "live" or d.fresh(time.perf_counter())) else None


def source_name(state):
    if state.kind == "clip" and state.result and state.result.truck:
        return "录制遥测"
    if state.kind != "live":
        return "等待连接" if state.kind == "idle" else "无遥测"
    if not state.sdk_flags:
        return "未连接"
    if not state.sdk_flags & 4:
        return "游戏菜单 / 暂停"
    data = current(state)
    return "遥测在线" if data and data.truck and data.truck.valid & 1 else "等待数据"


def gear_text(gear):
    if gear > 0:
        return f"D{int(gear)}"
    return f"R{-int(gear)}" if gear < 0 else "N"


def meter(p, x, y, w, text, value, colour, centre=False):
    label(p, (x, y - 12, 46, 24), text, 13, MUTED)
    length = w - 116
    start = x + 46
    box(p, (start, y - 3, length, 6), "#2a3745", 3)
    if centre:
        box(p, (start + length * 0.5 - 1, y - 6, 2, 12), "#74859a", 1)
    if value is None:
        reading = "—"
    else:
        v = max(-1.0, min(1.0, value))
        if centre:
            first, size = start + length * (0.5 + min(v, 0) * 0.5), length * abs(v) * 0.5
            reading = ("左 " if v < -0.005 else "右 " if v > 0.005 else "") + f"{abs(v) * 100:.0f}%"
        else:
            first, size = start, length * abs(v)
            reading = f"{v * 100:.0f}%"
        if size > 0:
            box(p, (first, y - 3, size, 6), colour, 3)
    label(p, (x + w - 69, y - 12, 69, 24), reading, 13, LIGHT, RIGHT, True)


class Instruments(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(294)
        self.setMinimumHeight(518)
        self.state = State()
        self.setToolTip(
            "车速和限速来自 SCS 遥测。车道置信度取左右内侧线的较低值。"
            "距离由画面估算。带横线的项目暂无有效数据。"
        )

    def paintEvent(self, event):
        s = self.state
        data = current(s)
        truck = data.truck if data and (s.kind != "live" or s.sdk_flags & 4) else None
        valid = truck.valid if truck else 0
        road = data.road if data and not data.scene.hidden else None
        adv = data.advice if data else None
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            extra = (h - 518) / 3
            y1, y2 = 136 + extra, 327 + 2 * extra
            box(p, (0, 0, w, h), PANEL, 12)
            for y in (y1, y2):
                stroke(p, "#283440")
                p.drawLine(QPointF(20, y), QPointF(w - 20, y))
            label(p, (20, 14, w - 40, 24), "车辆状态", 15, LIGHT, LEFT, True)
            label(p, (110, 14, w - 130, 24), source_name(s), 12, MINT if valid & 1 else MUTED, RIGHT)
            y = 37 + extra * 0.5
            speed = f"{abs(truck.speed) * 3.6:.0f}" if valid & 1 else "—"
            label(p, (17, y, 109, 66), speed, 52, LIGHT, LEFT, True, "Segoe UI")
            label(
                p,
                (18 + p.fontMetrics().horizontalAdvance(speed) + 8, y + 28, 65, 25),
                "km/h",
                14,
                MUTED,
            )
            if valid & 2 and truck.limit > 0:
                stroke(p, CORAL, 5)
                p.setBrush(QColor(LIGHT))
                p.drawEllipse(QRectF(w - 71, y + 11, 46, 46))
                label(
                    p,
                    (w - 72, y + 10, 48, 48),
                    f"{truck.limit * 3.6:.0f}",
                    19,
                    "#1b2631",
                    CENTER,
                    True,
                    "Segoe UI",
                )
            else:
                stroke(p, "#394857", 2)
                p.drawEllipse(QRectF(w - 71, y + 11, 46, 46))
                label(p, (w - 72, y + 10, 48, 48), "—", 16, MUTED, CENTER)
            gear = gear_text(truck.gear) if valid & (1 << 12) else "—"
            distance = "—"
            if valid & 4 and truck.distance > 0:
                distance = (
                    f"{truck.distance / 1000:.1f} km"
                    if truck.distance >= 1000
                    else f"{truck.distance:.0f} m"
                )
            label(p, (20, y1 - 35, 85, 22), "挡位  " + gear, 13, MUTED)
            label(p, (100, y1 - 35, w - 120, 22), "剩余里程  " + distance, 13, MUTED, RIGHT)

            source = "道路感知"
            if data and data.scene.map_view is not None:
                source = "地图 + 视觉" if data.scene.lines else "地图参考"
            elif data and s.kind == "live" and not data.scene.hidden:
                source = "仅视觉"
            label(p, (20, y1 + 12, 140, 25), source, 15, LIGHT, LEFT, True)
            n = len(data.scene.visible) if road else 0
            count = f"前视 {n} 辆" if road and not road.exterior else "—"
            label(p, (142, y1 + 12, w - 162, 25), count, 12, SKY if n else MUTED, RIGHT)
            pred = data.prediction if road else None
            lanes = f"{pred.confidence:.0%}" if pred is not None else "—"
            lead = next((v for v in data.scene.visible if v.lead), None) if road else None
            gap = f"约 {lead.forward:.0f} m" if lead else "—"
            route = road.route.description if road else "—"
            signal = ("疑似栏杆" if road.gate else road.light or "—") if road else "—"
            caution = signal in ("疑似栏杆", "红灯", "黄灯")
            items = [
                (
                    "模型车道置信度",
                    lanes,
                    MINT if pred is not None and pred.confidence >= 0.5 else AMBER if pred is not None else MUTED,
                ),
                ("同车道前车", gap, LIGHT if gap != "—" else MUTED),
                ("小地图", route, LIGHT if road and road.route.trace else MUTED),
                ("信号与栏杆", signal, CORAL if caution else MINT if signal == "绿灯" else MUTED),
            ]
            for i, (title, value, color) in enumerate(items):
                y = y1 + 48 + i * (33 + extra / 4)
                label(p, (20, y, 108, 26), title, 13, MUTED)
                label(p, (126, y, w - 146, 26), value, 14, color, RIGHT, True)
            label(p, (20, y2 + 12, 130, 25), "控制建议", 15, LIGHT, LEFT, True)
            can_advise = bool(adv and adv.valid())
            target = f"目标 {adv.target * 3.6:.0f} km/h" if can_advise else "暂无建议"
            label(p, (145, y2 + 12, w - 165, 25), target, 12, MINT if can_advise else MUTED, RIGHT)
            for i, (name, color, field) in enumerate(
                (("转向", SKY, "steer"), ("油门", MINT, "throttle"), ("制动", CORAL, "brake"))
            ):
                meter(
                    p,
                    20,
                    y2 + 58 + i * (32 + extra / 3),
                    w - 40,
                    name,
                    getattr(adv, field) if can_advise else None,
                    color,
                    i == 0,
                )

            if adv and adv.blocked:
                note = adv.blocked
            elif adv:
                note = adv.message
            else:
                note = "等待画面与车辆数据"
            if s.kind == "live" and not s.sdk_flags & 4:
                note = "等待进入驾驶" if s.sdk_flags else "等待遥测插件"
            box(p, (16, h - 46, w - 32, 31), "#0e1620", 7)
            label(p, (18, h - 46, w - 36, 31), note, 12, MINT if can_advise else MUTED, CENTER)
