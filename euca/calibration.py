"""Image-only camera alignment for the SR. No persistent settings or game writes."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import math

import cv2
import numpy as np

from .vision import Camera


@dataclass(frozen=True)
class Viewport:
    """Map the fitter's canonical windscreen to the original game pixels."""

    horizon: float = .355
    center: float = .5
    zoom: float = 1.

    @classmethod
    def for_camera(cls, cam):
        if not .26 <= cam.horizon <= .54:
            return cls()
        # As the horizon moves down, the dash masks more nearby pavement.
        # Stay within the glass. This crop does not change the camera FOV.
        view = cls(cam.horizon, min(.70, cam.center))
        zoom = min(1.55, max(1., (.615 - view.aim) / (.647 - cam.horizon)))
        return replace(view, zoom=zoom)

    def x(self, u):
        return self.center + (u - .5) / self.zoom

    @property
    def aim(self):
        # Leave room for short dashes just below the vanishing point. With a
        # low skyline the 0.355 fit otherwise puts them above the vote band.
        return .355 + min(.035, max(0., (self.horizon - .355) * .65))

    def y(self, v):
        return self.horizon + (v - self.aim) / self.zoom

    def column(self, u):
        return .5 + (u - self.center) * self.zoom

    def row(self, v):
        return self.aim + (v - self.horizon) * self.zoom


def _stripes(gray, lines, probe):
    """Pair opposite gradients on the same stripe. A curb or shadow has only one."""
    x, y, u, v = lines.T
    dx, dy = u - x, v - y
    slope = dx / np.where(abs(dy) > 0, dy, 1.)
    good = (abs(dy) >= 15) & (abs(slope) < 2.7)
    indices = np.flatnonzero(good)
    if len(indices) < 4 or len(indices) > 120:
        return []
    edges = sorted((x[i] + slope[i] * (probe-y[i]), slope[i], min(y[i], v[i]),
                    max(y[i], v[i]), dy[i] > 0) for i in indices)
    result = []
    for i, (a, m, top, bottom, rising) in enumerate(edges):
        if not rising:
            continue
        for b, n, lo, hi, other in edges[i+1:]:
            if b-a > 22:
                break
            if other or b-a < 1.6 or not -.025 < n-m < .34:
                continue
            start, end = max(top, lo), min(bottom, hi)
            if end - start < 11:
                continue
            ys = np.linspace(start+1, end-1, 11).round().astype(int)
            thickness = b-a + (n-m)*(ys-probe)
            if thickness.min() <= 0 or not 1.5 <= thickness[5] <= 22:
                continue
            center = (a+b) * .5 + (m+n) * .5 * (ys-probe)
            xs = np.rint(center + thickness * np.array([[-.92], [-.12], [.12], [.92]])).astype(int)
            if xs.min() < 0 or xs.max() >= gray.shape[1]:
                continue
            left, one, two, right = gray[ys, xs].astype(np.int16)
            contrast = np.minimum(one, two) - np.maximum(left, right)
            if np.count_nonzero(contrast >= 12) >= 7:
                result.append(((a+b)*.5, (m+n)*.5, end-start))
    return result


def _pairs(frame, detector, column=.53, span=.54):
    """Paired stripes in normalized original pixels, prior to any rectification."""
    h, w = frame.shape[:2]
    if not 1.2 <= w/h <= 3.6 or h < 320:
        return
    x, y = round((column - span/2)*w), round(.33*h)
    roi = frame[y:round(.67*h), x:round((column + span/2)*w)]
    scale = min(1., 820 / roi.shape[1])
    small = cv2.resize(roi, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    lines = detector.detect(gray)[0]
    if lines is None:
        return
    probe = (.55*h-y)*scale
    stripes = _stripes(gray, lines.reshape(-1, 4).astype(float), probe)
    for a, m, length in stripes:
        if not -2.5 < m < .5:
            continue
        for b, n, size in stripes:
            if not -.35 < n < 2.6:
                continue
            spread = (n-m) * h/w
            if not .46 < spread < 1.28 or b-a < .033*w*scale:
                continue
            rise = (b-a)/(n-m)
            horizon = .55-rise/(scale*h)
            center = (x+(a-m*rise)/scale)/w
            if .28 <= horizon <= .505:
                score = math.sqrt(length * size)
                yield score, float(horizon), float(center), (a/scale+x)/w, (b/scale+x)/w


def measure(frame, detector):
    """Estimate (horizon, vanishing column) without trusting the initial horizon."""
    candidates = [(s, v, u) for s, v, u, a, b in _pairs(frame, detector)
                  if .33 < a < .56 and .44 < b < .74 and .435 <= u <= .565]
    if not candidates:
        return None
    best, v, u = max(candidates)
    for score, row, col in candidates:
        if score > best * .84 and (abs(row-v) > .014 or abs(col-u) > .016):
            return None
    return v, u


def _oblique_sample(frame, detector, truck, cam, road):
    """Solve the focal ratio from the screen VP and the SDK road tangent.

    Use the lane width and lateral offset only to validate the stripe pair
    and estimate the eye offset. A mapped line alone cannot qualify.
    """
    center, width = road
    center = center[:18]
    slope = (center[-1] - center[0]) / (len(center)-1)
    if abs(slope) > .16 or max(abs(center - center[0] - slope*np.arange(len(center)))) > .23:
        return None
    h, w = frame.shape[:2]
    dx = math.tan(truck.head + math.atan(slope))
    dy = math.tan(truck.pitch) * w/h / math.cos(truck.head)
    if math.hypot(dx, dy) < .14:
        return None
    best = []
    column = .45 if truck.head < 0 else .55
    for score, row, col, a, b in _pairs(frame, detector, column, .48):
        if not .044 < b-a < .209 or not .285 < a < b < .72:
            continue
        x, y = col - cam.center, row - .5
        focal = (x*dx + y*dy) / (dx*dx + dy*dy)
        if math.hypot(x-focal*dx, y-focal*dy) > .018 or not .32 < focal < .90:
            continue
        if cam.hfov != Camera.hfov:
            focal = cam.focal(1)
        depth = focal * width / (b-a)
        if not 5 <= depth <= len(center) + 4:
            continue
        lane = np.interp(depth-5, np.arange(len(center)), center)
        offset = ((a+b)*.5 - cam.center - focal*math.tan(truck.head)) * width / (b-a) - lane
        height = (.55-row) * width * h/w / (b-a)
        if abs(offset-cam.offset) <= .88 and 1.2 < height < 3.8:
            best.append((score, float(focal), float(offset), float(height)))
    if not best:
        return None
    top, f, off, height = max(best)
    if any(s > top*.8 and (abs(k-f) > .06 or abs(q-off) > .42) for s, k, q, _ in best):
        return None
    return f, off, height


class Mount:
    """For a steady, slightly off-axis view. Large turns never use image geometry."""

    def __init__(self):
        self.samples = deque(maxlen=20)
        self.lock = self.aim = self.probe = None
        self.since = 0.

    def update(self, frame, detector, stamp, cam, truck, road):
        if truck is None or not .05 <= abs(truck.head) <= .22 or abs(truck.pitch) > .24:
            self.aim = None
            self.samples.clear()
            return None
        if (self.aim is None or abs(truck.head-self.aim[0]) > .012
                or abs(truck.pitch-self.aim[1]) > .009):
            self.aim = truck.head, truck.pitch
            self.samples.clear()
            self.since = stamp
        if road is None:
            self.samples.clear()
            return None
        if stamp - self.since < .18:
            return None
        if abs(truck.yaw) < .09 and (self.probe is None or stamp-self.probe >= .094):
            self.probe = stamp
            point = _oblique_sample(frame, detector, truck, cam, road)
            while self.samples and stamp-self.samples[0][0] > 2.5:
                self.samples.popleft()
            if point is not None:
                self.samples.append((stamp, point))
                if len(self.samples) >= 6 and stamp-self.samples[0][0] >= .5:
                    points = np.array([p for _, p in self.samples])
                    median = np.median(points, axis=0)
                    keep = np.all(abs(points-median) <= (.033, .32, .40), axis=1)
                    if keep[-1] and keep.sum() >= max(6, .72*len(points)):
                        f, offset, height = np.median(points[keep], axis=0)
                        if self.lock is None or (len(points) >= 14 and abs(f-self.lock[0]) > .085):
                            self.lock = float(f), float(offset), float(height)
        if self.lock is None:
            return None
        f, offset, height = self.lock
        azimuth, pitch = self.aim
        h, w = frame.shape[:2]
        horizon = cam.horizon
        if horizon == Camera.horizon:
            horizon = .5 + f*math.tan(pitch)*w/h/math.cos(azimuth)
        center = cam.center + f*math.tan(azimuth)
        if not .28 <= horizon <= .52 or not .32 <= center <= .68:
            return None
        return replace(cam, center=center, horizon=horizon, hfov=math.degrees(2*math.atan(.5/f)),
                       height=height if cam.height == Camera.height else cam.height,
                       offset=offset if cam.offset == Camera.offset else cam.offset)


class Alignment:
    """Lock geometry after consensus. Never carry an old measurement as a new observation."""

    def __init__(self):
        self.detector = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD, .75, .6, 1.)
        self.mount = Mount()
        self.samples = deque(maxlen=15)
        self.last = self.probe = None
        self.source = self.lock = self.pitch = None

    def update(self, frame, stamp, cam, truck, *, available, still=False):
        source = frame.shape, cam, truck is not None
        if self.source != source or (self.last is not None and not 0 < stamp-self.last < .30):
            self.samples.clear()
            self.lock = self.probe = self.pitch = None
            self.mount = Mount()
        self.source, self.last = source, stamp
        mask = (1 << 9) | (1 << 10)
        if not available or (truck and (truck.valid & mask != mask or abs(truck.head) >= .05
                                        or abs(truck.yaw) >= .04 or abs(truck.pitch) > .26)):
            self.samples.clear()
            return self.camera(cam)
        if truck and self.pitch is not None and abs(truck.pitch-self.pitch) > .038:
            self.samples.clear()
            self.lock = self.pitch = None
        if self.probe is not None and stamp-self.probe < .094:
            return self.camera(cam)
        self.probe = stamp
        sample = measure(frame, self.detector)
        while self.samples and stamp-self.samples[0][0] > 1.25:
            self.samples.popleft()
        if sample is None:
            return self.camera(cam)
        self.samples.append((stamp, sample))
        if still:
            self.lock = sample
        elif len(self.samples) >= 5 and stamp-self.samples[0][0] >= .38:
            points = np.array([p for _, p in self.samples])
            median = np.median(points, axis=0)
            keep = np.all(abs(points-median) <= (.009, .010), axis=1)
            if keep[-1] and keep.sum() >= max(5, len(points)*.75):
                v, u = np.median(points[keep], axis=0)
                if self.lock is None or abs(v-self.lock[0]) > .014:
                    self.lock = round(float(v), 3), round(float(u), 3)
                    self.pitch = truck.pitch if truck else None
        return self.camera(cam)

    def camera(self, cam):
        # Explicitly tuned fields always win. In particular a small change of
        # heading is not a reason to steer the camera towards a different lane.
        if self.lock is None or cam.horizon != Camera.horizon:
            return cam
        v, u = self.lock
        if abs(v-cam.horizon) < .012:
            return cam
        center = u if cam.center == Camera.center and abs(u-.5) < .024 else cam.center
        return replace(cam, horizon=v, center=center)
