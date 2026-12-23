"""Screen-derived observations. Coordinates in this module are image fractions."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .vision import _open


@dataclass(frozen=True)
class Route:
    trace: tuple = ()
    direction: int = 0  # -1 left, +1 right
    near: bool = False
    fork: bool = False

    @property
    def description(self):
        if not self.trace:
            return "未识别路线"
        if not self.direction:
            return "沿当前道路"
        side = "左" if self.direction < 0 else "右"
        if self.fork:
            return f"疑似{side}侧岔道"
        return f"{'前方' if self.near else '远处'}向{side}弯"


def read_map(frame) -> Route:
    """Read the default rotating Route Advisor. A blue truck alone is not a route."""
    h, w = frame.shape[:2]
    width = min(w, int(h * 0.48))
    height = int(h * 0.42)
    tile = cv2.resize(frame[h - height :, w - width :], (480, 420), interpolation=cv2.INTER_LINEAR)
    hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
    blue = cv2.inRange(hsv, (86, 78, 100), (115, 255, 255))
    candidates = []
    for contour in cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, bw, bh = cv2.boundingRect(contour)
        if (
            135 < x < 377
            and 130 < y < 345
            and 11 <= bw <= 47
            and 6 <= bh <= 33
            and 1.05 < bw / bh < 2.7
            and cv2.contourArea(contour) > 0.24 * bw * bh
        ):
            candidates.append((x + bw // 2, y + bh // 2, bh))
    if len(candidates) != 1:
        return Route()
    cx, cy, size = candidates[0]
    red = cv2.inRange(hsv, (0, 138, 111), (17, 255, 255)) | cv2.inRange(
        hsv, (175, 162, 140), (179, 255, 255)
    )
    green = cv2.inRange(hsv, (33, 139, 112), (72, 255, 255))
    # Bridge the green direction triangles and small road-number labels.
    road = cv2.morphologyEx(red | green, cv2.MORPH_CLOSE, np.ones((8, 5), np.uint8))
    amber = cv2.inRange(hsv, (18, 125, 160), (27, 225, 255))
    points = [(cx, cy)]
    splits = 0
    step = max(3, round(size * 0.28))
    for row in range(cy - max(size // 2 + 2, 6), max(4, cy - int(8.4 * size)), -step):
        col, prev = points[-1]
        if prev - row > size * 1.65:
            break
        pixels = np.flatnonzero(road[row])
        if not len(pixels):
            continue
        parts = np.split(pixels, np.flatnonzero(np.diff(pixels) > 1) + 1)
        runs = [s for s in parts if 2 <= len(s) < size * 3.8]
        if not runs:
            continue
        strip = min(runs, key=lambda a: abs(a.mean() - col))
        mid = int(strip.mean())
        if abs(mid - col) > max(12, (prev - row) * 2.25):
            continue
        points.append((mid, row))
        # An independent amber road continuing through a split is supporting
        # evidence only. This cannot distinguish all curves from motorway exits.
        valley = slice(min(mid, cx) + 3, max(mid, cx) - 3)
        if (
            abs(mid - cx) > 1.7 * size
            and amber[row, cx - 4 : cx + 5].any()
            and ((amber[row, valley] | road[row, valley]) == 0).sum() > 0.38 * size
        ):
            splits += 1
    if len(points) < 6 or cy - points[-1][1] < 2.7 * size:
        return Route()
    base = np.median([x for x, y in points[1:5]])
    # Ignore a single excursion into an overlapping road-number label.
    xs = np.array([x - base for x, y in points[1:]])
    smoothed = np.convolve(xs, np.ones(4) / 4, mode="valid")
    bend = smoothed[np.argmax(np.abs(smoothed))]
    close = [x - base for x, y in points[2:] if cy - y < 3.6 * size]
    direction = int(np.sign(bend)) if abs(bend) > 1.03 * size else 0
    near = bool(direction and close and max(x * direction for x in close) > 0.72 * size)
    trace = tuple(
        ((w - width + x * width / 480) / w, (h - height + y * height / 420) / h) for x, y in points
    )
    return Route(trace, direction, near, bool(direction and splits >= 3))


@dataclass(frozen=True)
class Box:
    label: int
    score: float
    x: float
    y: float
    w: float
    h: float
    light: str = ""

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def bottom(self):
        return self.y + self.h

    @property
    def mirror(self):
        if self.cx < 0.175 and 0.04 < self.y < 0.77:
            return -1
        if self.cx > 0.85 and 0.035 < self.y < 0.43:
            return 1
        return 0


def signal_color(patch):
    if min(patch.shape[:2]) < 3:
        return ""
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    hot = (sat > 85) & (val > 150)
    areas = []
    for i, mask in enumerate(
        ((hue < 10) | (hue > 168), (hue >= 10) & (hue < 38), (hue > 38) & (hue < 99))
    ):
        lit = np.where(hot & mask)[0]
        if len(lit) and abs(float(np.mean(lit)) / patch.shape[0] - (i + 0.5) / 3) < 0.31:
            areas.append((len(lit), ("红灯", "黄灯", "绿灯")[i]))
    areas.sort(reverse=True)
    if not areas or areas[0][0] < max(2, hot.size * 0.008):
        return ""
    if len(areas) > 1 and areas[0][0] < areas[1][0] * 1.6:
        return ""
    return areas[0][1]


def barrier(frame):
    """A red/white horizontal gate across the road. Advisory, never authorizes passage."""
    h, w = frame.shape[:2]
    strip = cv2.resize(frame[int(0.38 * h) : int(0.63 * h), int(0.28 * w) : int(0.72 * w)], (420, 144))
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    red = ((hue < 8) | (hue > 170)) & (sat > 110) & (val > 105)
    white = (sat < 66) & (val > 155)
    for y in np.flatnonzero((red.sum(axis=1) > 17) & (white.sum(axis=1) > 15)):
        xs = np.flatnonzero(red[y])
        runs = np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1)
        runs = [r for r in runs if 3 <= len(r) <= 45]
        for a, b, d in zip(runs, runs[1:], runs[2:], strict=False):
            if (
                a[0] < 246
                and d[-1] > 174
                and d[-1] - a[0] > 38
                and 2 < b[0] - a[-1] < 48
                and 2 < d[0] - b[-1] < 48
                and white[y, a[-1] + 1 : b[0]].mean() > 0.6
                and white[y, b[-1] + 1 : d[0]].mean() > 0.6
            ):
                return True
    return False


class Traffic:
    def __init__(self, gpu=True):
        self.net = _open("ets2.onnx", gpu)
        self.reset()

    def reset(self):
        self.previous = ()
        self.scan = 0
        self.stamp = None

    @staticmethod
    def _similar(a, b):
        return (
            abs(a.cx - b.cx) < max(0.004, 0.39 * max(a.w, b.w))
            and abs(a.bottom - b.bottom) < max(0.008, 0.38 * max(a.h, b.h))
            and 0.48 * b.w < a.w < 1.87 * b.w
        )

    @staticmethod
    def _plausible(b):
        return (
            0.252 < b.cx < 0.785
            and 0.272 < b.bottom < 0.79
            and b.w >= 0.007
            and (0.29 < b.w / b.h < (1.55 if b.w > 0.047 else 1.12))
        )

    def inspect(self, frame, stamp=None):
        """Validate small targets at a second scale, preserving the source aspect ratio.

        The full image retains both mirrors. Recheck the windscreen when needed
        and occasionally scan it for targets missed in the full image.
        """
        if stamp is None or self.stamp is None or not 0 < stamp - self.stamp < 0.20:
            self.reset()
        self.stamp = stamp
        boxes = self._infer(frame)
        keep = [b for b in boxes if b.label > 2 or b.mirror]
        targets = [b for b in boxes if b.label <= 2 and not b.mirror and self._plausible(b)]
        self.scan = (self.scan + 1) % 4
        zoom = ()
        if self.previous or self.scan == 1 or any(b.w < 0.064 for b in targets):
            h, w = frame.shape[:2]
            x0, y0, x1, y1 = int(0.21 * w), int(0.16 * h), int(0.81 * w), int(0.76 * h)
            sx, sy = (x1 - x0) / w, (y1 - y0) / h
            zoom = [
                Box(b.label, b.score, x0 / w + b.x * sx, y0 / h + b.y * sy, b.w * sx, b.h * sy)
                for b in self._infer(frame[y0:y1, x0:x1])
                if b.label <= 2
            ]
        selected = self._confirm(targets, zoom)
        self.previous = tuple(b for b in selected if b.score > 0.45)
        return tuple(keep) + selected

    def _confirm(self, targets, zoom):
        candidates = []
        for b in targets:
            check = max((v for v in zoom if self._similar(b, v)), key=lambda v: v.score, default=None)
            if check and (
                check.score >= 0.47
                and b.score >= 0.29
                or check.score >= 0.74
                or b.score >= 0.61
                and check.score > 0.32
            ):
                label = check.label if check.score > b.score + 0.19 else b.label
                candidates.append(Box(label, 0.47 * b.score + 0.53 * check.score, b.x, b.y, b.w, b.h))
            elif b.score >= 0.83 and b.w > 0.037 or b.score >= 0.37 and b.w >= 0.064:
                candidates.append(b)
        for b in zoom:
            if (
                not self._plausible(b)
                or not 0.31 < b.cx < 0.72
                or b.w / b.h > 1.04
                or not 0.008 < b.w < 0.145
                or b.bottom > 0.70
                or b.y < 0.205
            ):
                continue
            # A crop-only rescue must be central and very clear, or match a
            # recent detection. Never use a previous box as a new measurement.
            tracked = any(self._similar(b, a) for a in self.previous)
            if (
                b.score >= 0.80
                and abs(b.cx - 0.5) < 0.05 + 3.0 * b.w
                or tracked
                and b.score >= 0.455
                and abs(b.cx - 0.5) < 0.055 + 4.5 * b.w
            ):
                candidates.append(b)
        found = []
        for b in sorted(candidates, key=lambda v: -v.score):
            threshold = 0.50 if b.w > 0.026 or abs(b.cx - 0.5) < 0.045 else 0.59
            if (
                b.w < 0.034
                and b.score < threshold
                and not any(self._similar(b, a) for a in self.previous)
            ):
                continue
            if any(
                self._similar(b, v)
                or (
                    abs(b.cx - v.cx) < 0.37 * max(v.w, b.w)
                    and abs(b.bottom - v.bottom) < 0.37 * max(v.h, b.h)
                )
                for v in found
            ):
                continue
            found.append(b)
        return tuple(found)

    def _infer(self, frame):
        h, w = frame.shape[:2]
        tensor = cv2.dnn.blobFromImage(frame, 1 / 255.0, (960, 544), swapRB=True)
        raw = self.net.run(None, {"images": tensor})[0][0]
        if raw.shape != (300, 6) or not np.isfinite(raw).all():
            raise ValueError("交通检测网络输出异常")
        result = []
        for left, top, right, bottom, score, kind in raw[raw[:, 4] >= 0.24].tolist():
            if kind not in (0, 1, 2, 3, 9, 12, 13):
                continue
            x, y, r, b = (
                max(0.0, left / 960),
                max(0.0, top / 544),
                min(1.0, right / 960),
                min(1.0, bottom / 544),
            )
            if r <= x or b <= y:
                continue
            light = ""
            if kind == 3 and 0.21 < (x + r) / 2 < 0.80 and y < 0.48:
                light = signal_color(frame[int(y * h) : int(b * h), int(x * w) : int(r * w)])
            result.append(Box(int(kind), score, x, y, r - x, b - y, light))
        return tuple(result)
