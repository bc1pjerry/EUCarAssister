"""Small original vehicle meshes in metres, projected by the SR camera."""

from __future__ import annotations

import math
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPolygonF, QRadialGradient


class VehicleMesh:
    def __init__(self, painter, lens, x, y, yaw=0.0):
        self.p = painter
        self.lens = lens
        self.cx, self.cy = x, y
        self.c, self.s = math.cos(yaw), math.sin(yaw)
        self.near = 1 if -x * self.c + (y + lens.behind) * self.s > 0 else -1
        self.p.setPen(Qt.NoPen)

    def pt(self, x, y, z):
        return self.lens.point(self.cx + x * self.c + y * self.s, self.cy + y * self.c - x * self.s, z)

    def face(self, colour, *vertices):
        points = QPolygonF([self.pt(*a) for a in vertices])
        if isinstance(colour, tuple):
            bounds = points.boundingRect()
            grad = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
            for i, shade in enumerate(colour):
                grad.setColorAt(i / (len(colour) - 1), QColor(shade))
            self.p.setBrush(grad)
        else:
            self.p.setBrush(QColor(colour))
        self.p.drawPolygon(points)

    def rear(self, colour, x1, x2, y, z1, z2):
        self.face(colour, (x1, y, z1), (x2, y, z1), (x2, y, z2), (x1, y, z2))

    def top(self, colour, x1, x2, y1, y2, z):
        self.face(colour, (x1, y1, z), (x2, y1, z), (x2, y2, z), (x1, y2, z))

    def wall(self, colour, x, y1, y2, z1, z2):
        self.face(colour, (x, y1, z1), (x, y2, z1), (x, y2, z2), (x, y1, z2))

    def block(self, x1, x2, y1, y2, z1, z2, back, roof, side="#536573"):
        self.wall(side, x2 if self.near == 1 else x1, y1, y2, z1, z2)
        self.rear(back, x1, x2, y1, z1, z2)
        self.top(roof, x1, x2, y1, y2, z2)

    def shade(self, w, back, front, brake=False):
        # Project the footprint first so softness follows perspective and
        # yaw, even when a distant vehicle occupies just a few pixels.
        a, b = self.pt(0, back, 0), self.pt(0, front, 0)
        radius = self.pt(w, back, 0).x() - a.x()
        length = math.hypot(b.x() - a.x(), b.y() - a.y())
        self.p.save()
        self.p.translate((a + b) * 0.5)
        self.p.rotate(math.degrees(math.atan2(b.x() - a.x(), a.y() - b.y())))
        self.p.scale(1.52 * radius, 0.60 * length + radius * 0.33)
        g = QRadialGradient(0, 0, 1)
        g.setColorAt(0, QColor("#a6070c14"))
        g.setColorAt(0.50, QColor("#6a0b111a"))
        g.setColorAt(0.78, QColor("#20141a24"))
        g.setColorAt(1, QColor("#00141a24"))
        self.p.setBrush(g)
        self.p.drawEllipse(QRectF(-1, -1, 2, 2))
        self.p.restore()
        if brake:
            self.p.save()
            self.p.translate(a)
            self.p.scale(1.65 * radius, 0.50 * radius)
            glow = QRadialGradient(0, 0, 1)
            glow.setColorAt(0, QColor("#90ff261f"))
            glow.setColorAt(1, QColor("#00fa2520"))
            self.p.setBrush(glow)
            self.p.drawEllipse(QRectF(-1, -1, 2, 2))
            self.p.restore()

    def tyres(self, y, width, outer, r):
        if self.cy > 40:
            for sign in (-1, 1):
                self.rear("#202329", *sorted((sign * (outer - width), sign * outer)), y, 0, r)
            return

        def yz(t):
            return y - r * math.sin(t), r - r * math.cos(t)

        for sign in (-1, 1):
            xo, xi = sign * outer, sign * (outer - width)
            for i, col in enumerate(("#131c24", "#212a32", "#36404a", "#202932")):
                start, stop = math.pi * i * 0.25, math.pi * (i + 1) * 0.25
                self.face(col, (xi, *yz(start)), (xo, *yz(start)), (xo, *yz(stop)), (xi, *yz(stop)))
            for rad, col in ((r, "#25303a"), (0.62 * r, "#a9b4be"), (0.43 * r, "#465465")):
                self.face(
                    col,
                    *[
                        (xo, y + rad * math.cos(t * math.pi / 8), r + rad * math.sin(t * math.pi / 8))
                        for t in range(16)
                    ],
                )

    def tractor(self, brake=False, blink=(False, False)):
        """Short-wheelbase tractor. Its shape doesn't imply a detected trailer."""
        self.shade(1.29, -3.25, 2.81, brake)
        self.tyres(1.43, 0.39, 1.22, 0.52)
        self.block(-0.58, 0.58, -3.22, 2.12, 0.39, 0.96, "#242d39", "#273745")
        for s in (-1, 1):
            self.block(
                *sorted((s * 0.59, s * 1.17)),
                -1.02,
                0.47,
                0.38,
                1.1,
                "#34516d",
                ("#e0ebf2", "#728494", "#b1c1d2"),
                "#668095",
            )
        # Cab back wall and curved roof fairing.
        blue = ("#4586eb", "#1456ba", "#062b75")
        self.block(
            -1.23, 1.23, 0.39, 2.72, 0.50, 3.43, blue, ("#6bb5ff", "#408ef9", "#2e6fe0"), "#1653ab"
        )
        self.rear(("#71a6ee", "#276cd2", "#104594"), -1.16, 1.16, 0.38, 1.38, 3.35)
        for x in (-0.92, -0.65, -0.38, -0.11, 0.16, 0.43, 0.70, 0.97):
            self.rear("#913c7ad5", x - 0.058, x + 0.028, 0.36, 1.51, 3.17)
            self.rear("#608ecafa", x + 0.027, x + 0.045, 0.35, 1.51, 3.17)
        self.rear("#144f9f", -1.14, 1.14, 0.34, 3.13, 3.23)
        self.rear("#a2cfff", -1.13, 1.13, 0.34, 3.23, 3.26)
        self.face(
            ("#abdfff", "#509efc", "#1e76de"),
            (-1.18, 0.45, 3.43),
            (1.18, 0.45, 3.43),
            (1.09, 1.01, 3.86),
            (-1.09, 1.01, 3.86),
        )
        self.top(("#9ad0ff", "#5ba3fd", "#246bd4"), -1.09, 1.09, 1.01, 2.52, 3.86)
        self.top("#d6eeff", -1.04, 1.04, 2.48, 2.54, 3.87)
        self.top(("#4183c4", "#2159a2"), -0.54, 0.54, 1.38, 2.14, 3.88)
        self.top(("#235081", "#4e91c9"), -0.49, 0.49, 1.42, 2.07, 3.89)
        for s in (-1, 1):
            self.face(
                ("#226ac3", "#0745a4"),
                (1.23 * s, 0.34, 3.41),
                (1.08 * s, 0.98, 3.85),
                (1.08 * s, 2.51, 3.85),
                (1.23 * s, 2.73, 3.41),
            )
            self.face(
                ("#549aff", "#1e65c7", "#13458e"),
                (1.27 * s, 0.17, 1.06),
                (0.99 * s, 0.23, 1.12),
                (1.04 * s, 0.28, 3.36),
                (1.23 * s, 0.28, 3.41),
            )
            self.face(
                "#162d45",
                (1.2 * s, 2.20, 2.8),
                (1.47 * s, 2.25, 2.77),
                (1.46 * s, 2.15, 2.65),
                (1.2 * s, 2.06, 2.68),
            )
            self.block(
                *sorted((1.39 * s, 1.56 * s)), 1.91, 2.14, 2.23, 2.94, "#19354d", "#87add2", "#14273d"
            )
            self.top("#9db1c1", *sorted((0.81 * s, 1.17 * s)), -0.81, 0.08, 1.12)
        # Deck, fifth wheel and rear axle.
        self.block(-0.83, 0.83, -1.15, 0.32, 0.95, 1.15, "#455364", ("#c2cfdb", "#7a8b9e"))
        for i in range(5):
            self.top("#536a83", -0.71, 0.71, -0.19 * i, 0.05 - 0.19 * i, 1.16)
        for x in (-0.41, 0.41):
            self.block(x - 0.08, x + 0.08, -3, 0.07, 0.64, 1.05, "#2a3847", "#53697f")
        self.tyres(-1.92, 0.54, 1.21, 0.54)
        for s in (-1, 1):
            x1, x2 = sorted((s * 0.63, s * 1.26))
            self.top(("#3d4a58", "#202c38"), x1, x2, -2.35, -1.53, 1.18)
            self.face(
                ("#566372", "#243342"),
                (x1, -2.35, 1.18),
                (x2, -2.35, 1.18),
                (x2, -2.67, 0.85),
                (x1, -2.67, 0.85),
            )
            for k in (0.16, 0.33, 0.50):
                self.top("#738294", x1 + k, x1 + k + 0.018, -2.35, -1.53, 1.19)
        self.face(
            ("#172536", "#44515d"),
            *[
                (0.6 * math.cos(t * math.pi / 10), -1.72 + 0.69 * math.sin(t * math.pi / 10), 1.23)
                for t in range(20)
            ],
        )
        self.face("#111c26", (-0.22, -2.43, 1.25), (0.0, -1.65, 1.25), (0.22, -2.43, 1.25))
        self.block(-1.21, 1.21, -3.08, -2.76, 0.39, 0.86, "#172432", "#49596c")
        self.rear("#b7c4ce", -0.27, 0.27, -3.09, 0.5, 0.68)
        for i, s in enumerate((-1, 1)):
            lamp = "#ff301f" if brake else "#a9192a"
            self.rear(lamp, *sorted((s * 0.65, s * 1.13)), -3.10, 0.52, 0.73)
            self.rear(
                "#ff9c7c" if brake else "#fe6973", *sorted((s * 0.68, s * 1.11)), -3.11, 0.66, 0.69
            )
            if blink[i]:
                self.rear("#ffb221", *sorted((s * 0.97, s * 1.14)), -3.11, 0.51, 0.75)

    def car(self, oncoming=None):
        self.shade(0.95, 0, 4.4)
        self.tyres(0.86, 0.23, 0.93, 0.32)
        self.tyres(3.63, 0.23, 0.93, 0.32)
        s = self.near
        self.face(("#89919a", "#5b636e", "#373e49"),
                  (s * 0.80, 0.03, 0.23), (s * 0.96, 0.30, 0.27), (s * 0.96, 4.03, 0.27),
                  (s * 0.83, 4.36, 0.52), (s * 0.91, 3.86, 0.83), (s * 0.94, 0.35, 0.86))
        self.face(("#ced4dc", "#9099a4", "#626c78"),
                  (-0.94, 0.34, 0.82), (-0.93, 3.94, 0.82), (-0.76, 4.38, 0.75),
                  (0.76, 4.38, 0.75), (0.93, 3.94, 0.82), (0.94, 0.34, 0.82),
                  (0.79, 0.02, 0.79), (-0.79, 0.02, 0.79))
        self.face(("#a7b0bc", "#7c8792", "#575f6a"),
                  (-0.78, 0.05, 0.21), (-0.93, 0.08, 0.34), (-0.95, 0.24, 0.66),
                  (-0.79, 0.02, 0.81), (0, 0, 0.84), (0.79, 0.02, 0.81),
                  (0.95, 0.24, 0.66), (0.93, 0.08, 0.34), (0.78, 0.05, 0.21))
        self.rear("#424954", -0.76, 0.76, 0.03, 0.21, 0.31)
        # The glasshouse is narrower than the shoulders. A longer hood
        # and white lamps are reserved for confirmed oncoming traffic.
        y, end = (1.05, 3.92) if oncoming else (0.42, 3.52)
        self.face(("#7e8894", "#373f49"),
                  (s * 0.90, y, 0.82), (s * 0.90, end, 0.82),
                  (s * 0.70, end - 0.70, 1.46), (s * 0.72, y + 0.74, 1.46))
        self.face(("#505d6a", "#222a34"),
                  (s * 0.88, y + 0.17, 0.88), (s * 0.88, end - 0.18, 0.88),
                  (s * 0.73, end - 0.76, 1.41), (s * 0.74, y + 0.80, 1.41))
        self.face(("#d6dbe3", "#adb5be", "#868f9b"),
                  (-0.91, y, 0.83), (-0.73, y + 0.73, 1.44), (-0.56, y + 0.79, 1.49),
                  (0.56, y + 0.79, 1.49), (0.73, y + 0.73, 1.44), (0.91, y, 0.83))
        self.face(("#303943", "#687583", "#28303c"),
                  (-0.82, y + 0.02, 0.88), (-0.67, y + 0.72, 1.41),
                  (0, y + 0.74, 1.45), (0.67, y + 0.72, 1.41), (0.82, y + 0.02, 0.88))
        self.face(("#e0e4e8", "#bfc7d0", "#8b949f"),
                  (-0.73, y + 0.73, 1.44), (-0.70, end - 0.70, 1.46), (-0.55, end - 0.55, 1.49),
                  (0.55, end - 0.55, 1.49), (0.70, end - 0.70, 1.46), (0.73, y + 0.73, 1.44),
                  (0, y + 0.69, 1.46))
        if oncoming:
            self.rear("#313941", -0.59, 0.59, 0, 0.31, 0.48)
            self.top(("#dce2e8", "#aab3bd"), -0.77, 0.77, 0.07, 1.03, 0.86)
        self.rear("#b6c1cc", -0.27, 0.27, 0, 0.39, 0.53)
        for sign in (-1, 1):
            lamp = "#545f6a" if oncoming is None else ("#f6fcff" if oncoming else "#c34448")
            self.face(lamp, (0.39 * sign, 0.01, 0.60), (0.85 * sign, 0.08, 0.55),
                      (0.91 * sign, 0.16, 0.74), (0.43 * sign, 0.01, 0.71))
            if self.cy < 40:
                self.top("#666e78", *sorted((0.89 * sign, 1.05 * sign)), 2.57, 2.76, 1.02)

    def heavy(self, bus=False, oncoming=None):
        if oncoming and not bus:
            self.shade(1.26, 0.0, 9.5)
            self.tyres(7.62, 0.44, 1.19, 0.46)
            self.tyres(1.57, 0.38, 1.16, 0.46)
            self.block(-1.03, 1.03, 0.26, 9.37, 0.43, 1.13, "#273443", "#485863")
            self.block(
                -1.24,
                1.24,
                2.52,
                9.48,
                1.01,
                2.87,
                ("#c4cdd7", "#8d9dac"),
                ("#eff6fc", "#b6c1cc"),
                "#8395a6",
            )
            self.block(
                -1.18,
                1.18,
                0.04,
                2.38,
                0.43,
                3.18,
                ("#c2cfdc", "#778798"),
                ("#dae4ec", "#9babb9"),
                "#5c7084",
            )
            self.face(
                ("#344456", "#5f7b91", "#243344"),
                (-1.09, 0.0, 1.61),
                (1.09, 0.0, 1.61),
                (0.99, 0.24, 2.77),
                (-0.99, 0.24, 2.77),
            )
            self.rear("#293b4d", -0.73, 0.73, 0.0, 0.64, 1.42)
            for z in (0.75, 0.95, 1.15, 1.35):
                self.rear("#73879a", -0.72, 0.72, -0.03, z, z + 0.045)
            for sign in (-1, 1):
                self.rear("#f8feff", *sorted((sign * 0.78, sign * 1.11)), -0.04, 0.77, 1.003)
                self.rear("#33465b", *sorted((sign * 1.18, sign * 1.39)), 0.34, 1.86, 2.43)
            return
        end = 10.6 if bus else 12.4
        self.shade(1.29, 0, end)
        for y in (1.0, 2.2, end - 1.35):
            self.tyres(y, 0.46, 1.21, 0.5)
        self.block(
            -1.21,
            1.21,
            0,
            end,
            0.52,
            3.60,
            ("#b1bfcd", "#748596"),
            ("#ecf1f7", "#cad2db", "#b1bbc8"),
            "#8d9caa",
        )
        if bus or oncoming:
            self.rear(("#233449", "#6b8192"), -1.1, 1.1, -0.02, 1.86, 3.43)
            for h in (0.94, 1.19, 1.44):
                self.rear("#52606c", -0.81, 0.81, -0.02, h, h + 0.11)
            self.top("#b1becd", -0.91, 0.91, end * 0.38, end * 0.65, 3.62)
        else:
            self.rear(("#dae0e6", "#aab8c5"), -1.14, 1.14, -0.01, 1.0, 3.51)
            for x in (-0.72, -0.08, 0.08, 0.72):
                self.rear("#8797a7", x - 0.033, x + 0.033, -0.04, 1.0, 3.52)
        self.rear("#4b5863", -1.14, 1.14, -0.04, 0.55, 0.85)
        for s in (-1, 1):
            self.rear(
                "#d7e3eb" if oncoming is None else ("#edfcff" if oncoming else "#ea555f"),
                *sorted((s * 0.68, s * 1.09)),
                -0.06,
                0.62,
                0.77,
            )
