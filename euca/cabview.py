"""Standalone night SR for the cab. The desktop mirror is never re-captured."""

import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient

from .drawing import CENTER, LEFT, RIGHT, label, stroke
from .screen import WIDTH, HEIGHT
from .sr import Lens, gradient, highway, objects, tractor


def render_display(data, compact=False):
    """Straight RGBA in display orientation, independent of DPI and window size."""
    rgba = np.empty((HEIGHT, WIDTH, 4), np.uint8)
    canvas = QImage(rgba.data, WIDTH, HEIGHT, WIDTH * 4, QImage.Format_RGBA8888)
    scene, truck = data.scene, data.truck
    with QPainter(canvas) as p:
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        lens = Lens(WIDTH, HEIGHT)
        # Leave the right area empty when Route Advisor overlaps this truck's
        # display. Coordinates remain in the same texture as the original map.
        edge = 372 if compact else WIDTH - 34
        if compact:
            lens.cx = 204
            lens.fx *= 0.90
        p.fillRect(canvas.rect(), gradient(HEIGHT, (0, "#091524"), (0.52, "#152638"), (1, "#0a1220")))
        if scene.lines:
            highway(p, lens, scene, night=True)
        else:
            pool = QRadialGradient(QPointF(WIDTH / 2, HEIGHT * 0.8), HEIGHT * 0.54)
            pool.setColorAt(0.0, QColor("#293e5b"))
            pool.setColorAt(1.0, QColor("#001c3451"))
            p.fillRect(canvas.rect(), pool)
        objects(p, lens, scene, False)
        tractor(p, lens, data)

        white, cool = "#f2f7ff", "#9ebbd5"
        speed = f"{abs(truck.speed) * 3.6:.0f}" if truck and truck.valid & 1 else "—"
        label(p, (26, 8, 180, 95), speed, 70 if compact else 82, white, LEFT, True, "Segoe UI")
        end = p.fontMetrics().horizontalAdvance(speed)
        unit = (30, 82, 90, 34) if compact else (38 + end, 52, 84, 42)
        label(p, unit, "km/h", 24, cool, LEFT, True, "Segoe UI")
        if truck and truck.valid & 2 and 0 < truck.limit < 65:
            stroke(p, "#fa4645", 7)
            p.setBrush(QColor("#edf3fa"))
            p.drawEllipse(QPointF(64, 164), 33, 33)
            label(p, (30, 129, 68, 68), f"{truck.limit * 3.6:.0f}", 32,
                  "#0a1e31", CENTER, True, "Segoe UI")

        if not scene.lines:
            status = "车道未确认"
        elif scene.divided:
            status = "分道线附近"
        elif scene.path is not None:
            status = "预测轨迹"
        else:
            status = "路面标线" if scene.paint else "模型车道"
        ready = scene.lines and not scene.divided
        label(p, (edge - 183, 24, 183, 46), status, 26, "#70cdff" if ready else "#ffc775", RIGHT, True)
        nearby = min(scene.visible, key=lambda v: (not v.lead, v.forward), default=None)
        if nearby and not (compact and (data.road.gate or data.road.light)):
            caption = ("对向" if nearby.oncoming else "") + nearby.title
            label(p, (edge - 196, 79, 196, 42), caption, 25, cool, RIGHT, True)
            label(p, (edge - 198, 115, 198, 50), f"≈ {nearby.forward:.0f} m",
                  32 if compact else 36, white, RIGHT, True, "Segoe UI")
        if data.road.gate or data.road.light:
            warning = "疑似栏杆" if data.road.gate else data.road.light
            label(p, (lens.cx - 99, 13 if not compact else 68, 198, 45), warning,
                  23 if compact else 26, "#ffd278", CENTER, True)
        for i, seen in enumerate(scene.mirrors):
            if seen:
                label(p, (24 if not i else edge - 186, 285, 186, 46), "左镜有车" if not i else "右镜有车",
                      25, "#ffc65d", RIGHT if i else LEFT, True)
        label(p, (24, 355, 59, 53), "SR", 31, "#5cbfff", LEFT, True, "Segoe UI")
        label(p, (78, 358, 126, 51), "仅观察", 25, cool, LEFT, True)
        label(p, (edge - 184, 358, 184, 51), f"前视  {len(scene.visible)} 辆", 25, cool, RIGHT, True)
    return rgba
