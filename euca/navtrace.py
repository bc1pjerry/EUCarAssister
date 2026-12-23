"""Read-only, screen-relative shape of a visible ETS2 route. No world scale."""

import threading
import time

import cv2
import numpy as np

from .scene import read_map
from .screen import HEIGHT, WIDTH
from .windows import Capture, find_game

LEASE = .8  # Only an authenticated, successful position poll renews this.


def _relative(path):
    offsets = path - path[0]
    scale = np.abs(offsets).max()
    if not scale or not np.isfinite(scale):
        return None
    points = np.round(offsets * (100 / scale), 1).tolist()
    points[0] = [0, 0]
    return points


def _red(hsv):
    h, s, v = cv2.split(hsv)
    return ((h <= 15) | (h >= 174)) & (s >= 120) & (v >= 107)


def advisor_points(image, trace):
    """Use the existing Route Advisor detector, keeping the image's aspect ratio."""
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        return None
    h, w = image.shape[:2]
    if min(h, w) < 320 or not 6 <= len(trace) <= 64:
        return None
    path = np.asarray(trace, dtype=float)
    if path.shape != (len(trace), 2) or not ((path >= 0) & (path < 1)).all():
        return None
    path = path * (w, h)
    x, y = path[0]
    if not (w - .36 * h <= x < w - .06 * h and .70 * h < y < .95 * h):
        return None
    dx, dy = np.diff(path, axis=0).T
    if ((dy >= 0).any() or y - path[-1, 1] < max(9, .015 * h)
            or (np.abs(dx) > np.maximum(.013 * h, -2.5 * dy)).any()):
        return None
    # The detector bridges direction icons. Reject green-only markers and labels.
    col, row = path[1:].astype(int).T
    delta = np.arange(-2, 3)
    rows = (row[:, None, None] + delta[:, None]).clip(0, h - 1)
    cols = (col[:, None, None] + delta).clip(0, w - 1)
    samples = image[rows, cols].reshape(len(row), -1, 3)
    seen = _red(cv2.cvtColor(samples, cv2.COLOR_BGR2HSV)).any(axis=1)
    # A red pin or speed-limit icon cannot stand in for an extended route.
    if (seen.sum() < max(3, len(row) // 3)
            or np.ptp(row[seen]) < max(6, .45 * (y - path[-1, 1]))):
        return None
    return _relative(path)


def cab_points(tile):
    """Only called for a twice-verified original MAN GPS thumbnail, never the SR output."""
    if tile.rgba.shape != (108, 192, 4) or tile.rgba.dtype != np.uint8:
        return None
    hsv = cv2.cvtColor(tile.rgba[::-1, :127, :3], cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv[44:65, 52:76], (86, 80, 155), (115, 255, 255))
    stats = cv2.connectedComponentsWithStats(blue)[2]
    arrows = [item for item in stats[1:] if item[4] >= 5]
    if len(arrows) != 1:
        return None
    x, y, w, h, area = map(int, arrows[0])
    cx, cy = x + (w - 1) / 2 + 52, y + (h - 1) / 2 + 44
    if not (3 <= w <= 12 and 3 <= h <= 10 and .25 <= area / (w * h) <= .92
            and abs(cx - 63) <= 4 and abs(cy - 54) <= 4):
        return None
    # The forward tip of the cyan arrow should be narrower than its base.
    arrow = blue[y:y + h, x:x + w]
    if np.count_nonzero(arrow[0]) >= np.count_nonzero(arrow[h // 2:]) / (h - h // 2):
        return None
    red = _red(hsv)
    points = [(cx, cy)]
    widths = []
    first = y + 43
    for row in range(first, 1, -1):
        prev, last = points[-1]
        gap = first - row + 1 if len(points) == 1 else last - row
        if gap > 3:
            break
        radius = 3 + gap
        start, end = max(0, int(prev) - radius), min(127, int(prev) + radius + 1)
        pixels = np.flatnonzero(red[row, start:end])
        if not pixels.size:
            continue
        # Stop at junctions, icons, thick patches or gaps. Never choose a branch.
        if (len(pixels) > 6 or pixels[-1] - pixels[0] + 1 != len(pixels)
                or (widths and len(pixels) > max(4, widths[-1] + 1))
                or pixels[0] == 0 or pixels[-1] == end - start - 1):
            break
        mid = start + (int(pixels[0]) + int(pixels[-1])) / 2
        if abs(mid - prev) > min(3, 1 + gap):
            break
        points.append((mid, row))
        widths.append(len(pixels))
    span = cy - points[-1][1]
    if (span < 15 or len(widths) < max(12, .65 * span)
            or sum(widths) > 4 * len(widths)):
        return None
    # Reverse the MAN display's horizontal compression (see cab.compose).
    return _relative(np.asarray(points) * (WIDTH / 127, HEIGHT / 108))


def live_trace(state, sample, now):
    data, target = state.result, state.target
    if (state.kind != "live" or not target or state.paused or not state.sdk_flags & 4
            or not data or not data.truck or not data.truck.flags & 4
            or not 0 <= now - data.stamp < .25 or not 0 <= now - data.truck.stamp < .25
            or not abs(data.stamp - data.truck.stamp) < .12 or not target.focused()):
        return None
    if data.road.route.trace:
        points = advisor_points(data.image, data.road.route.trace)
        return (target.pid, data.stamp, points, "advisor") if points else None
    if sample and not data.road.exterior:
        pid, frame, tile = sample
        stamp = tile.captured / 1e6
        if pid == target.pid and frame == data.stamp and 0 <= now - stamp < .35:
            points = cab_points(tile)
            return (pid, stamp, points, "cab") if points else None
    return None


class AdvisorReader(threading.Thread):
    """Temporary, single-owner WGC reader for a paired standalone phone."""

    def __init__(self, last_fix):
        super().__init__(name="Route Advisor", daemon=True)
        self.until = last_fix + LEASE
        self.cancel = threading.Event()
        self.trace = None

    def active(self):
        return not self.cancel.is_set() and time.perf_counter() < self.until

    def run(self):
        from .nav import position

        capture = None
        try:
            target = find_game()
            while self.active() and target.focused():
                # position rechecks uniqueness, HWND/PID and fresh, unpaused telemetry.
                fix = position(target)
                if not fix or (fix[5] and fix[5]["distance"] == 0) or not self.active():
                    return
                if capture is None:
                    capture = Capture(target)
                if not self.active() or not target.focused():
                    return
                frame = capture.read()
                result = None
                if frame is not None:
                    image, stamp = frame
                    if (self.active() and target.focused()
                            and 0 <= time.perf_counter() - stamp < .4):
                        points = advisor_points(image, read_map(image).trace)
                        if points and self.active() and target.focused():
                            result = (target.pid, stamp, points, "advisor")
                    del image, frame
                self.trace = result
                self.cancel.wait(.18)
        except (RuntimeError, OSError, ValueError, cv2.error):
            pass  # Optional view. Missing or unsupported capture means unknown.
        finally:
            self.trace = None
            if capture is not None:
                capture.close()
