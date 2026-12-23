"""Perspective SR rendering. Neutral SDK-aligned pavement and observed lane markings."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

from .drawing import CENTER, LEFT, box, label, stroke
from .surround import DEPTH
from .vehicles import VehicleMesh


class Lens:
    """Fixed chase camera. Lanes and vehicle meshes use the same perspective."""

    behind = 57.0
    height = 19.0
    pitch = math.radians(20.0)
    c, s = math.cos(pitch), math.sin(pitch)

    def __init__(self, w, h, compact=False):
        self.w, self.h = w, h
        # Route Advisor can cover the right half of the MAN infotainment
        # screen. Keep all essential content on the unobstructed side.
        self.safe = w * 0.52 if compact else w
        self.cx = self.safe * 0.5
        self.vanish = -0.195 * h
        # Anchor the cab on the ground at 80.5% of the screen. The lens
        # never zooms in response to noisy per-frame confidence or range.
        self.f = h * self.c * (self.c * self.behind + self.s * self.height) / self.height
        self.fx = self.f * min(1.18, max(0.82, self.safe / h))
        self.cy = self.vanish + self.f * self.s / self.c

    def point(self, x, y, z=0.0):
        ground = self.height - z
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


def _under_cab(points):
    """Damp the nearest heading where the dashboard hides the pavement."""
    return 5.0 * np.tanh(np.minimum(0.0, points - DEPTH[0]) / 5.0)


def road_width(scene):
    start = -1.0 if scene.map_view is not None else -14.0
    points = np.append(np.arange(start, scene.extent, 1.0), scene.extent)

    def extend(line):
        if line is None:
            return None
        tangent = np.clip((line[3] - line[0]) / 3, -0.13, 0.13)
        return np.interp(points, DEPTH, line) + _under_cab(points) * tangent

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


def mapped_road(p, lens, scene, night):
    # Draw traffic splines as a common bed without outlining individual
    # movements through a junction. None of these strokes describe paint.
    surface = "#41464f" if night else "#c9cfd7"
    sky = "#181a1f" if night else "#f6f7f9"
    bed = gradient(lens.h, (0, sky), (.18, surface), (.84, surface), (1, sky))
    line = "#86909e" if night else "#939dab"
    edge = gradient(lens.h, (0, "#00000000"), (.16, line), (.84, line), (1, "#00000000"))
    pen = QPen(QBrush(edge), max(.85, lens.h * .0036))
    divider = QPen(QBrush(edge), max(.8, lens.h * .0028))
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(bed)
    pavement = QPainterPath()
    pavement.setFillRule(Qt.WindingFill)
    outlines = []
    for strip in scene.map_view.strips:
        left = [lens.point(x, y) for x, y in strip.left]
        right = [lens.point(x, y) for x, y in strip.right]
        pavement.addPolygon(QPolygonF(left + right[::-1]))
        pavement.closeSubpath()
        if not strip.junction:
            outlines.extend(((pen, left), (pen, right)))
            for line in strip.dividers:
                outlines.append((divider, [lens.point(x, y) for x, y in line]))
    p.drawPath(pavement)
    p.setBrush(Qt.NoBrush)
    p.setOpacity(.76)
    for style, points in outlines:
        p.setPen(style)
        p.drawPolyline(QPolygonF(points))
    p.restore()


def highway(p, lens, s, night=False):
    ys, lines = road_width(s)
    left, right = lines[1:3]
    top = lens.point(0, s.extent).y() / lens.h

    def mist(colour, end=top):
        # Fade the geometry itself. A short lane must not mask a distant
        # vehicle or move the horizon of the entire scene.
        clear = QColor(colour)
        clear.setAlpha(0)
        if s.map_view is not None:
            return gradient(lens.h, (end, clear), (min(end + .08, .735), colour),
                            (.75, colour), (.82, clear))
        return gradient(lens.h, (end, clear), (end + 0.095, colour), (0.84, colour), (1, clear))

    if s.surface is not None:
        # The paired verges can remain visible after the dashes end.
        # A neutral road bed carries no claim about lanes or a route.
        surface = s.surface
        end = lens.point(0, surface.extent).y() / lens.h
        y = np.linspace(-14.0, surface.extent, 48)
        middle = surface.center + surface.slope * (np.maximum(y, DEPTH[0]) + _under_cab(y))
        lo, hi = middle - surface.width * 0.5, middle + surface.width * 0.5
        ribbon(p, lens, y, lo, hi, mist("#a23e4249" if night else "#9dc5cad1", end))
        # A verge has a softer edge than a measured lane marking.
        edge = mist("#3789909a" if night else "#36939ba6", end)
        for x in (lo, hi):
            ribbon(p, lens, y, x - 0.064, x + 0.064, edge)

    asphalt = "#8c34383f" if night else "#75c6cbd1"
    ribbon(p, lens, ys, left, right, mist(asphalt))
    for i in (0, 3, 1, 2):
        x = lines[i]
        if x is None:
            continue
        outer = i in (0, 3)
        if outer:
            end = s.outer_extent[int(i == 3)] if s.outer_extent else s.extent
            stop = ys.searchsorted(end, side="right")
            fade = lens.point(0, end).y() / lens.h
            lo, hi = (x, left) if i == 0 else (right, x)
            ribbon(p, lens, ys[:stop], lo[:stop], hi[:stop], mist(asphalt, fade))
            colour = mist("#729ca3ad" if night else "#709098a2", fade)
            stripe(p, lens, ys[:stop], x[:stop], colour, False, s.phase, 0.078)
        else:
            colour = mist("#e7d0d4dc" if night else "#d0838c97")
            stripe(p, lens, ys, x, colour, s.dashed[i - 1], s.phase, 0.095)

    if s.divided:
        return
    # A subtle wash identifies the observed lane. Only a verified policy
    # trace gets a saturated blue path, clipped inside both boundaries.
    start = ys.searchsorted(1.0)
    peak = max(0.58, (top + 0.81) * 0.5)
    tint = gradient(lens.h, (top, "#00248bff"), (min(top + 0.10, peak), "#252e8dff"),
                    (peak, "#503483ff" if night else "#37237bff"), (0.81, "#00248bff"))
    ribbon(p, lens, ys[start:], left[start:] + 0.13, right[start:] - 0.13, tint)
    if s.path is not None:
        y, x = s.path.T
        room = np.minimum(x - np.interp(y, ys, left), np.interp(y, ys, right) - x)
        half = np.clip(room - 0.13, 0, 0.42)
        end = lens.point(0, y[-1]).y() / lens.h
        peak = max(0.69, (end + 0.80) * 0.5)
        beam = gradient(lens.h, (end, "#003597ff"), (min(end + 0.068, peak), "#ed3b9fff"),
                        (peak, "#ff0876f9"), (0.80, "#001c79fc"))
        ribbon(p, lens, y, x - half, x + half, beam)


def objects(p, lens, scene):
    heading = np.gradient((scene.lines[1] + scene.lines[2]) * 0.5) if scene.lines else None
    for v in sorted(scene.tracks, key=lambda t: -t.forward):
        if not 1.5 < v.forward <= DEPTH[-1]:
            continue
        near = lens.point(v.side, v.forward)
        if not -25 < near.x() < lens.w + 25:
            continue
        angle = 0.0
        if heading is not None and v.forward < scene.extent:
            angle = math.atan(float(np.interp(v.forward, DEPTH, heading)))
        oncoming = True if v.oncoming else (False if v.lead else None)
        p.save()
        p.setOpacity(max(0.08, 1 - v.age / 0.18))
        body = VehicleMesh(p, lens, v.side, v.forward, angle)
        if v.label == 0:
            body.car(oncoming)
        else:
            body.heavy(v.label == 1, oncoming)
        p.restore()


def instruments(p, lens, truck, night):
    # Large, quiet speed reading at left, local speed-limit sign at right.
    w, h = lens.safe, lens.h
    scale = min(h / 432, w / 380)
    narrow = w < 1.15 * h
    size = (55 if narrow else 81 if night else 64) * scale
    pad = (16 if narrow else 22) * scale
    ink, muted = ("#f5f6f8", "#bac1cc") if night else ("#20242b", "#555f6c")
    speed = f"{abs(truck.speed) * 3.6:.0f}" if truck.valid & 1 else "—"
    label(p, (pad - size * 0.04, 0, size * 2, size * 1.25), speed,
          size, ink, LEFT, False, "Segoe UI")
    label(p, (pad, size * 1.04, size, size * 0.37), "km/h", max(10, size * 0.26),
          muted, LEFT, True, "Segoe UI")
    if truck.valid & 2 and 0 < truck.limit < 65:
        radius = (30 if night and not narrow else 23) * scale
        center = QPointF(w - pad - radius, pad + radius)
        stroke(p, "#e83c39", radius * 0.19)
        p.setBrush(QColor("#fcfcfd"))
        p.drawEllipse(center, radius, radius)
        number = f"{truck.limit * 3.6:.0f}"
        label(p, (center.x() - radius, center.y() - radius, 2 * radius, 1.95 * radius),
              number, radius * (0.85 if len(number) == 3 else 1.04),
              "#181a1e", CENTER, True, "Segoe UI")


def alerts(p, lens, d, night):
    scene, road = d.scene, d.road
    w, h = lens.safe, lens.h
    scale = min(h / 432, w / 380)
    size = max(11, round((21 if night else 16) * scale))
    # Keep uncertainty explicit even in the smallest HUD. Diagnostics
    # and object labels remain available in the camera and side panel.
    if not scene.lines or scene.divided:
        caption = "车道待确认" if scene.divided else "车道未确认"
        mapped = scene.map_view is not None
        if mapped:
            caption = "地图参考"
            size = max(11, round(size * .82))
        elif scene.issue == "视角未知":
            caption = scene.issue
        elif road.exterior or scene.issue == "请回正驾驶视角":
            caption = "请回正驾驶视角"
        if scene.issue == "游戏菜单或已暂停":
            caption = "已暂停"
        bg = "#df191c21" if night else "#e5f4f5f7"
        width = (len(caption) + 1.25) * size
        box(p, ((w - width) / 2, h * 0.932 - size * 0.83, width, size * 1.66), bg, size * 0.5)
        colour = ("#c5cbd4" if night else "#4d5662") if mapped else ("#ffc46a" if night else "#864607")
        label(p, (0, h * 0.932 - size, w, size * 2), caption, size, colour, CENTER, True)
        if scene.hidden:
            return

    if road.light or road.gate:
        # Leave the long-range centre clear. A detected signal has no
        # reliable 3D location, so show it with the instruments instead.
        x, y = ((w - 39 * scale, 99 * scale) if w < 1.15 * h
                else (w - 52 * scale, 119 * scale))
        if road.light:
            box(p, (x - 13 * scale, y - 30 * scale, 26 * scale, 60 * scale), "#17191d", 10 * scale)
            for i, (name, colour) in enumerate((("红灯", "#ff4840"), ("黄灯", "#ffbd34"), ("绿灯", "#31df7b"))):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(colour if road.light == name else "#41454b"))
                p.drawEllipse(QPointF(x, y + (i - 1) * 18 * scale), 7 * scale, 7 * scale)
        if road.gate:
            box(p, (w - 6 * size, y + 34 * scale, 5 * size, 1.7 * size), "#ec282225", 0.5 * size)
            label(p, (w - 6 * size, y + 34 * scale, 5 * size, 1.7 * size),
                  "疑似栏杆", size, "#ffce77", CENTER, True)
    for i, seen in enumerate(scene.mirrors):
        if not seen:
            continue
        # Anchor the indication to its mirror, not to a guessed position
        # or distance on the road.
        x = (w - 38 * scale) if i else 38 * scale
        p.save()
        p.translate(x, h * 0.61)
        p.scale(scale if i else -scale, scale)
        tint = "#ffbb4b" if night else "#c26b08"
        stroke(p, tint, 3)
        p.drawRoundedRect(QRectF(-12, -18, 24, 36), 7, 7)
        p.drawLine(QPointF(-12, 7), QPointF(12, 7))
        p.drawLine(QPointF(-12, 12), QPointF(-19, 18))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tint))
        p.drawPolygon(QPolygonF([QPointF(0, -12), QPointF(-7, 0), QPointF(7, 0)]))
        p.restore()


def tractor(p, lens, d):
    t = d.truck
    brake = bool(t and t.valid & 32 and t.brake > 0.07)
    blink = (False, False)
    if t and t.valid & (3 << 15) == 3 << 15 and d.stamp % 1.0 < 0.52:
        blink = bool(t.left), bool(t.right)
    VehicleMesh(p, lens, 0, 0).tractor(brake, blink)


def render_sr(p: QPainter, d, w, h, detail=True, *, night=False, compact=False):
    p.save()
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    rect = QRectF(0, 0, w, h)
    p.setClipRect(rect, Qt.IntersectClip)
    lens = Lens(w, h, compact)
    bg = QRadialGradient(QPointF(lens.cx, 0.62 * h), max(0.8 * h, lens.safe * 0.65))
    bg.setColorAt(0, QColor("#30343a" if night else "#e3e6eb"))
    bg.setColorAt(1, QColor("#14161a" if night else "#f8f9fa"))
    p.fillRect(rect, bg)
    if d.scene.map_view is not None:
        mapped_road(p, lens, d.scene, night)
    if d.scene.lines:
        highway(p, lens, d.scene, night)
    objects(p, lens, d.scene)
    tractor(p, lens, d)
    # Screenshots and plain videos have no SDK gauges. The desktop panel
    # already reports missing telemetry, so leave the scene unobstructed.
    if detail and d.truck is not None:
        instruments(p, lens, d.truck, night)
    alerts(p, lens, d, night)
    p.restore()
