"""Perspective SR rendering. Geometry comes only from the same frame as the camera panel."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPolygonF

from .drawing import CENTER, LEFT, RIGHT, label, box, font, stroke
from .surround import DEPTH
from .vehicles import VehicleMesh

INK = "#17283b"
BLUE = "#1367dd"
SLATE = "#526779"


class Lens:
    """Perspective camera tilted down toward a truck. Road coordinates are in metres."""

    behind = 25.7
    height = 17.0
    pitch = math.radians(20.0)
    c, s = math.cos(pitch), math.sin(pitch)

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.f = h * 1.8
        self.fx = self.f * min(1.15, max(0.87, w / h))
        self.cx = w * 0.5
        self.vanish = -0.245 * h
        self.cy = self.vanish + self.f * self.s / self.c

    def point(self, x, y, z=0.0):
        ground = self.height - z
        # Compress the far field into the top of the display. Distance
        # labels always refer to the original unsquashed scene coordinates.
        if y > 43.0:
            y = 43.0 + 14.0 * (1.0 - math.exp(-(y - 43.0) / 14.0))
        forward = y + self.behind
        depth = self.c * forward + self.s * ground
        return QPointF(
            self.cx + self.fx * x / depth,
            self.cy + self.f * (self.c * ground - self.s * forward) / depth,
        )


def gradient(h, *stops):
    g = QLinearGradient(0, 0, 0, h)
    for pos, color in stops:
        g.setColorAt(pos, QColor(color))
    return g


def road_width(scene):
    points = np.arange(-10.0, scene.extent + 0.2, 1.0)

    def extend(line):
        if line is None:
            return None
        # Continue the local heading only a few metres under the icon.
        # Damp the extrapolation behind the cab where there are no pixels.
        tangent = np.clip((line[3] - line[0]) / 3, -0.13, 0.13)
        behind = np.minimum(0.0, points - DEPTH[0])
        return np.interp(points, DEPTH, line) + 5.0 * np.tanh(behind / 5.0) * tangent

    return points, tuple(extend(line) for line in scene.lines)


def ribbon(p, lens, ys, left, right, fill):
    if len(ys) < 2:
        return
    points = [lens.point(x, y) for x, y in zip(left, ys, strict=True)]
    points += [lens.point(x, y) for x, y in zip(right[::-1], ys[::-1], strict=True)]
    p.setBrush(QColor(fill) if isinstance(fill, str) else fill)
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygonF(points))


def stripe(p, lens, ys, xs, colour, dash, phase, width):
    if dash:
        # Alignment moves in world metres, including after a skipped render.
        for start in np.arange(-18.0, ys[-1] + 9, 9.0) - phase:
            a, b = max(ys[0], start), min(start + 4.15, ys[-1])
            if b <= a:
                continue
            y = np.linspace(a, b, 5)
            x = np.interp(y, ys, xs)
            ribbon(p, lens, y, x - width, x + width, colour)
    else:
        ribbon(p, lens, ys, xs - width, xs + width, colour)


def highway(p, lens, s, night=False):
    ys, lines = road_width(s)
    a, b = lines[1:3]
    mid = (a + b) * 0.5
    width = np.maximum((b - a) * 0.5, 0.96)
    horizon = min(0.50, lens.point(0, ys[-1]).y() / lens.h)
    fade = gradient(
        lens.h,
        (0.0, "#00c7d0da"),
        (horizon, "#13ccd6df"),
        (horizon + 0.13, "#79c9d4df"),
        (0.85, "#c0c1ceda"),
        (1.0, "#acccd6e0"),
    )
    adjacent = "#a827384c" if night else "#55d8dfe6"
    if night:
        fade = gradient(lens.h, (0, "#082038"), (0.58, "#263f57"), (1, "#253750"))
    ribbon(p, lens, ys, a, b, adjacent if s.divided else fade)
    for i, x in enumerate(lines):
        if x is None:
            continue
        is_outer = i in (0, 3)
        dashed = s.dashed[i - 1] if not is_outer else False
        if is_outer:
            ribbon(p, lens, ys, *((x, a) if i == 0 else (b, x)), adjacent)
        stripe(p, lens, ys, x, "#a990a3b7" if is_outer else "#ca657d98", dashed, s.phase, 0.104)
        stripe(p, lens, ys, x, "#dcecff" if night else "#f9ffffff", dashed, s.phase, 0.083 if night else 0.067)
    # The shaded centre denotes a measured lane. A policy path is a separate line.
    use = (ys > 1.0) & (not s.divided)
    y = ys[use]
    x = mid[use]
    half = np.minimum(1.24, width[use] - 0.22)
    tint = gradient(
        lens.h,
        (max(0.05, horizon - 0.01), "#14529cff"),
        (horizon + 0.12, "#883888ff"),
        (0.62, "#c43186f5"),
        (0.81, "#282177f8"),
        (1.0, "#002177f8"),
    )
    if night:
        tint = gradient(lens.h, (0, "#002375db"), (0.4, "#d6248bfc"), (0.7, "#e00862df"), (1, "#000861f1"))
    ribbon(p, lens, y, x - half, x + half, tint)
    for sign in (-1, 1):
        edge = x + half * sign
        ribbon(p, lens, y, edge - 0.033, edge + 0.033, "#8b237fea")
    if s.path is not None:
        stripe(p, lens, s.path[:, 0], s.path[:, 1], "#e6f3fbff", False, 0.0, 0.052)
    # A short fade-out prevents an abrupt horizon where the fit ends.
    y_end = lens.point(0, ys[-1]).y()
    g = gradient(
        lens.h,
        (0.0, "#f9fbfe"),
        (max(0.0, y_end / lens.h), "#f1f5f8"),
        (min(0.86, y_end / lens.h + 0.107), "#00f0f5f9"),
    )
    if night:
        top = max(0.0, y_end / lens.h)
        g = gradient(lens.h, (0, "#091524"), (top, "#0b192a"), (min(0.9, top + 0.16), "#000b192a"))
    p.fillRect(QRectF(0, 0, lens.w, lens.h), g)


def _hint(p, x, y, caption, scale=1.0, active=False):
    px = max(10, round(12 * scale))
    p.setFont(font(px, True))
    w = p.fontMetrics().horizontalAdvance(caption) + 18 * scale
    h = px + 11 * scale
    box(p, (x - w / 2, y + 1, w, h), "#26435769", h / 2)
    box(p, (x - w / 2, y, w, h), BLUE if active else "#edffffff", h / 2)
    label(p, (x - w / 2, y, w, h), caption, px, "#ffffff" if active else INK, CENTER, True)


def objects(p, lens, scene, detail):
    tags = []
    for v in sorted(scene.tracks, key=lambda t: -t.forward):
        if v.forward > 135:
            continue
        near = lens.point(v.side, v.forward)
        if not -25 < near.x() < lens.w + 25:
            continue
        angle = 0.0
        if scene.lines and v.forward < scene.extent:
            line = (scene.lines[1] + scene.lines[2]) * 0.5
            angle = math.atan(float(np.interp(v.forward, DEPTH, np.gradient(line))))
        oncoming = True if v.oncoming else (False if v.lead else None)
        p.save()
        p.setOpacity(max(0.08, 1.0 - v.age / 0.18))
        body = VehicleMesh(p, lens, v.side, v.forward, angle)
        if v.label == 0:
            body.car(oncoming)
        else:
            body.heavy(v.label == 1, oncoming)
        p.restore()
        if detail and v.age == 0 and (v.lead or v.box.score >= 0.52):
            top = body.pt(0, 3.8 if v.label == 0 else 10.0, 1.52 if v.label == 0 else 3.45)
            title = ("对向" if v.oncoming else "") + v.title
            if v.forward < 90.0:
                title += f"  ≈{v.forward:.0f} m"
            tags.append((top.x(), top.y(), title, v.lead))
    if detail:
        scale = min(1.26, max(0.85, lens.h / 545))
        placed = []
        for tx, ty, t, lead in reversed(tags):
            x = min(lens.w - 70 * scale, max(70 * scale, tx))
            y = max(12, ty - 30 * scale)
            if any(abs(x - ox) < 132 * scale and abs(y - oy) < 29 * scale for ox, oy in placed):
                continue
            if len(placed) < 5:
                _hint(p, x, y, t, scale, lead)
                placed.append((x, y))


def legend(p, w, h, scene, truck, d):
    scale = min(1.35, max(0.82, h / 555))
    pad = max(14, round(w * 0.032))
    if truck and truck.valid & 1:
        number = f"{abs(truck.speed) * 3.6:.0f}"
        label(
            p,
            (pad - 3, pad - 15, 155, 87 * scale),
            number,
            round(58 * scale),
            INK,
            LEFT,
            True,
            "Segoe UI",
        )
        tw = p.fontMetrics().horizontalAdvance(number)
        label(
            p,
            (pad + tw + 5, pad + 29 * scale, 74, 22 * scale),
            "km/h",
            round(14 * scale),
            SLATE,
            LEFT,
            True,
            "Segoe UI",
        )
        if truck.valid & 2 and 0 < truck.limit < 65:
            radius = 20 * scale
            center = QPointF(pad + radius, pad + 93 * scale)
            stroke(p, "#e8423b", 4 * scale)
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(center, radius, radius)
            label(
                p,
                (pad, center.y() - radius, 2 * radius, 2 * radius),
                f"{truck.limit * 3.6:.0f}",
                round(17 * scale),
                INK,
                CENTER,
                True,
                "Segoe UI",
            )
    elif w > 440:
        label(p, (pad, pad, 132, 24), "SR  路况", 16, INK, LEFT, True)
    if scene.divided:
        caption = "分道线附近"
    elif scene.paint:
        caption = "路面标线"
    elif scene.lines:
        caption = "模型车道"
    else:
        caption = "车道未确认"
    if scene.path is not None:
        caption += "  ·  预测轨迹"
    label(p, (w - 240 - pad, pad, 240, 23), caption, round(13 * scale), SLATE, RIGHT, True)
    if scene.issue:
        label(
            p,
            (0, h * (0.40 if scene.tracks else 0.21), w, 27),
            scene.issue,
            round(14 * scale),
            "#905509" if scene.divided else SLATE,
            CENTER,
            True,
        )
    if d.road.light or d.road.gate:
        _hint(p, w * 0.5, 12, "疑似栏杆" if d.road.gate else d.road.light, scale)
    for i, hit in enumerate(scene.mirrors):
        if hit:
            x = pad + 44 if not i else w - pad - 44
            _hint(p, x, h * 0.52, "左镜有车" if i == 0 else "右镜有车", scale)
    label(
        p,
        (pad, h - 40, w - pad * 2, 24),
        "前视估算   ·   " + str(len(scene.visible)) + " 辆",
        12,
        SLATE,
        LEFT,
        True,
    )


def tractor(p, lens, d):
    t = d.truck
    brake = bool(t and t.valid & 32 and t.brake > 0.07)
    blink = (False, False)
    if t and t.valid & (3 << 15) == 3 << 15 and d.stamp % 1.0 < 0.52:
        blink = bool(t.left), bool(t.right)
    VehicleMesh(p, lens, 0, 0).tractor(brake, blink)


def render_sr(p: QPainter, d, w, h, detail=True):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(QRectF(0, 0, w, h), Qt.IntersectClip)
    lens = Lens(w, h)
    scene = d.scene
    bg = gradient(h, (0.0, "#fcfdff"), (0.22, "#f0f4f8"), (0.64, "#dde6ee"), (1.0, "#cbd7e3"))
    p.fillRect(QRectF(0, 0, w, h), bg)
    if scene.lines:
        highway(p, lens, scene)
    objects(p, lens, scene, detail)
    tractor(p, lens, d)
    if detail:
        legend(p, w, h, scene, d.truck, d)
    p.restore()
