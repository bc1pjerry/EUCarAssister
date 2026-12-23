"""Display-only reconstruction in metres. Never feed tracks or interpolation into control."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from .markings import LANE_WIDTH, Paint
from .road import Road, locate_vehicle
from .scene import Box
from .vision import Camera, Prediction
from .windows import Truck

# Longitude starts at the camera. Positive lateral values are on the right of the truck.
DEPTH = np.arange(5.0, 61.0, 1.0)
NAMES = ("轿车", "客车", "卡车")


@dataclass(frozen=True)
class Vehicle:
    key: int
    box: Box
    forward: float
    side: float
    age: float = 0.0
    sightings: int = 1
    lead: bool = False
    closing: float = 0.0
    oncoming: bool = False
    votes: tuple[float, ...] = ()

    @property
    def label(self):
        return int(np.argmax(self.votes)) if self.votes else self.box.label

    @property
    def title(self):
        return NAMES[self.label] if self.box.score >= 0.62 or self.sightings >= 3 else "车辆"


@dataclass(frozen=True)
class Surround:
    lines: tuple
    path: np.ndarray | None
    tracks: tuple[Vehicle, ...]
    mirrors: tuple[bool, bool]
    dashed: tuple[bool, bool]
    phase: float
    paint: Paint | None
    extent: float
    issue: str = ""
    divided: bool = False

    @property
    def visible(self):
        return tuple(v for v in self.tracks if v.age == 0.0)


def draw_path(pred: Prediction, road: Road):
    return (
        road.lane_ok
        and pred.history_s >= 0.65
        and pred.motion[0] > 2.0
        and pred.path[20, 0] > 9
        and np.all(np.diff(pred.path[:21, 0]) > -0.02)
    )


def _match(a: Vehicle, b: Vehicle, dt: float):
    """Distance in camera space. A pair competes only once in each direction."""
    dy = abs(a.side - b.side)
    d = max(4.0, min(a.forward, b.forward))
    dd = abs(a.forward - a.closing * dt - b.forward)
    dx = abs(a.box.cx - b.box.cx)
    max_dx = max(0.011, 0.65 * (a.box.w + b.box.w)) + 0.16 * dt
    if dx > max_dx or dd > 3.0 + d * 0.35 + 42 * dt or dy > 1.6 + d * 0.041 + dt * 4:
        return math.inf
    size = abs(math.log(a.box.w / b.box.w))
    if size > 1.05:
        return math.inf
    return dx / max_dx + 0.35 * size + dd / d + 0.16 * dy + 0.18 * (a.box.label != b.box.label)


def _blend(a: Vehicle, b: Vehicle, dt: float, speed) -> Vehicle:
    interval = dt + a.age
    velocity = (a.forward - b.forward) / max(0.025, interval)
    closing = np.clip(a.closing * 0.80 + velocity * 0.20, -35.0, 45.0)
    blend = 1.0 - math.exp(-interval / 0.11)
    # Latch orientation only after repeated, rapid closing observations.
    # A single box or lane side is insufficient to infer travel direction.
    approaching = (
        speed is not None
        and speed > 1.0
        and a.sightings >= 3
        and min(a.closing, closing) > speed + 4.0
        and b.box.w > a.box.w
    )
    votes = tuple(0.78 * x + y for x, y in zip(a.votes, b.votes, strict=True))
    return replace(
        b,
        key=a.key,
        sightings=a.sightings + 1,
        votes=votes,
        oncoming=bool(a.oncoming or approaching),
        forward=(a.forward - a.closing * interval) * (1 - blend) + b.forward * blend,
        side=a.side + (b.side - a.side) * blend,
        closing=float(closing),
    )


class SurroundTracker:
    """Constant memory. Recreate after switching sources or seeking."""

    def __init__(self):
        self.last = None
        self.serial = 0
        self.phase = 0.0
        self.paint = None
        self.extent = self.uncertain = 0.0
        self.previous = ()
        self.mirror_time = [0.0, 0.0]
        self.lines = ()
        self.stripes = [0.0, 0.0]
        self.outside = [0.0, 0.0]

    def _tracks(self, boxes, dt, speed):
        matches = sorted(
            (_match(a, b, dt), i, j) for i, a in enumerate(self.previous) for j, b in enumerate(boxes)
        )
        matched, used = {}, set()
        for cost, i, j in matches:
            if not math.isfinite(cost):
                break
            if i not in used and j not in matched:
                matched[j] = i
                used.add(i)
        tracks = []
        for j, b in enumerate(boxes):
            if j in matched:
                tracks.append(_blend(self.previous[matched[j]], b, dt, speed))
            else:
                self.serial += 1
                tracks.append(replace(b, key=self.serial))
        # Fade out briefly on detector misses. Never retain a lead designation.
        for i, a in enumerate(self.previous):
            if i not in used and a.sightings >= 3 and a.age + dt < 0.18:
                tracks.append(replace(a, age=a.age + dt, lead=False))
        self.previous = tuple(tracks[:40])
        return self.previous

    def _boundaries(self, road, pred, cam, dt, paint, truck):
        if not paint and (not road.lane_ok or road.paint is not None):
            self.lines = ()
            self.extent = 0.0
            self.stripes = [0.0, 0.0]
            self.outside = [0.0, 0.0]
            return (), None, 0.0
        ys = np.array([lane[:, 1] for lane in road.lanes]) - cam.offset
        extent = 60.0
        if paint:
            depth, centre = paint.metric(cam)
            extent = float(np.clip(depth[-1], depth[0], DEPTH[-1]))
            # Under the dashboard, extend the nearest observed tangent. A
            # matching yaw rate on a bend limits the lateral extrapolation.
            mid = np.interp(DEPTH, depth, centre)
            slope = np.clip((centre[6] - centre[0]) / max(0.4, depth[6] - depth[0]), -0.16, 0.16)
            under = np.minimum(0.0, DEPTH - depth[0])
            curve = 0.0
            if (
                truck
                and truck.valid & 1
                and truck.valid & (1 << 9)
                and truck.speed > 4.0
                and truck.yaw * slope > 0.0
            ):
                limit = min(0.016, abs(slope) / max(1.0, depth[0] - 5.0))
                curve = np.clip(truck.yaw / truck.speed, -limit, limit)
            mid += under * slope + 0.5 * under**2 * curve
            ys[1], ys[2] = mid - LANE_WIDTH / 2, mid + LANE_WIDTH / 2
        if self.extent:
            # Grow the visible range slowly but shorten it immediately when
            # support disappears. Never draw farther than current evidence.
            extent = min(extent, self.extent + dt * 22.0)
        self.extent = extent
        if self.lines and max(np.max(abs(ys[i, :12] - self.lines[i][:12])) for i in (1, 2)) < 0.98:
            weight = math.exp(-dt / 0.11)
            for i, line in enumerate(self.lines):
                if line is not None:
                    ys[i] += weight * (line - ys[i])
        lines = list(ys)
        for outer, inner in ((0, 1), (3, 2)):
            edge = int(outer == 3)
            self.outside[edge] = (
                0.27 if paint and paint.neighbours[edge] else max(0.0, self.outside[edge] - dt)
            )
            if paint and self.outside[edge] > 0.0:
                lines[outer] = ys[inner] + (LANE_WIDTH if outer == 3 else -LANE_WIDTH)
                continue
            separation = (ys[outer] - ys[inner]) * (1 if outer == 3 else -1)
            if (
                not road.lane_ok
                or pred.probabilities[outer] < 0.34
                or not np.all((separation[:24] > 2.1) & (separation[:24] < 5.3))
            ):
                lines[outer] = None
        self.lines = tuple(lines)
        path = None
        if draw_path(pred, road):
            raw = pred.path[:21, :2].astype(float).copy()
            raw[:, 1] -= cam.offset
            raw = raw[(raw[:, 0] > 2.0) & (raw[:, 0] < min(extent, 60.0))]
            if len(raw) > 2:
                # A policy leaving the visible corridor is not drawn as a valid route.
                left, right = (np.interp(raw[:, 0], DEPTH, ys[i]) for i in (1, 2))
                if np.all((left < raw[:, 1]) & (raw[:, 1] < right)):
                    path = raw
        marking = paint.dashed if paint else road.dashed
        for i in range(2):
            self.stripes[i] = 0.56 if marking[i] else max(0.0, self.stripes[i] - dt)
        return self.lines, path, extent

    def step(
        self,
        stamp: float,
        road: Road,
        pred: Prediction,
        cam: Camera,
        truck: Truck | None,
        frame: np.ndarray,
        paused=False,
    ) -> Surround:
        dt = 0.05 if self.last is None else stamp - self.last
        if paused or road.exterior or not 0.0 < dt < 0.20:
            self.__init__()
            dt = 0.05
        self.last = stamp
        if paused or road.exterior:
            issue = "游戏菜单或已暂停" if paused else road.issue
            return Surround((), None, (), (False, False), (False, False), 0.0, None, 0.0, issue)
        if truck and truck.valid & 1:
            self.phase = (self.phase + dt * truck.speed) % 9.0
        elif pred.history_s > 0.5 and 0.0 < pred.motion[0] < 42.0:
            self.phase = (self.phase + dt * pred.motion[0]) % 9.0
        height, width = frame.shape[:2]
        mirrors = [False, False]
        boxes = []
        paint = road.paint
        if paint:
            # Do not jump to an adjacent pair after one bad fit.
            if self.paint and max(abs(paint.coeff[k] - self.paint.coeff[k]) for k in (0, 3)) > 72:
                paint = None
            elif self.paint:
                w = math.exp(-dt / 0.075)
                paint = replace(paint, coeff=w * self.paint.coeff + (1.0 - w) * paint.coeff)
        self.paint = paint
        lines, path, extent = self._boundaries(road, pred, cam, dt, paint, truck)
        for b in road.objects:
            if b.label not in (0, 1, 2) or b.score < 0.36 or b.bottom > 0.84:
                continue
            if b.mirror:
                # The side window and mirror glass overlap in screen space.
                # Require a sustained detection inside the mirror, away from its edge.
                inside = (
                    (b.cx < 0.13 and b.bottom < 0.69)
                    if b.mirror < 0
                    else (0.878 < b.cx < 0.99 and b.bottom < 0.37)
                )
                if inside and b.score >= 0.56:
                    mirrors[int(b.mirror > 0)] = True
                continue
            if not cam.horizon - 0.075 < b.bottom < 0.765 or not 0.256 < b.cx < 0.784:
                continue
            if b.w * width / (b.h * height) > 2.8 and b.score < 0.77:
                continue
            d, y = locate_vehicle(b, cam, width, height)
            frac = paint.relative(b.cx, b.bottom) if paint else None
            if frac is not None:
                if not -1.04 < frac < 2.04 and b.score < 0.83:
                    continue
                projected = paint.position(b, cam)
                if projected and d * 0.48 < projected[0] < d * 1.95:
                    d = d * 0.45 + projected[0] * 0.55
                    y = (b.cx - cam.center) * d / cam.focal(1)
            elif b.score < 0.48 and b is not road.lead:
                continue
            lead = b is road.lead and road.gap is not None and (frac is None or 0.02 < frac < 0.98)
            if lead:
                y *= road.gap / d
                d = road.gap
            # A far-off speck has insufficient angular resolution to
            # separate a vehicle from a rock outside the nearest lanes.
            if b.w < 0.019 and abs(y - cam.offset) > 5.8 and b.score < 0.86:
                continue
            if not 1.5 < d < 135.0 or abs(y - cam.offset) > (8.2 if b.score < 0.65 else 13.0):
                continue
            votes = tuple(b.score if i == b.label else 0.0 for i in range(3))
            boxes.append(Vehicle(0, b, d, y - cam.offset, lead=lead, votes=votes))
        for i, found in enumerate(mirrors):
            self.mirror_time[i] = min(0.6, self.mirror_time[i] + dt) if found else 0.0
            mirrors[i] = self.mirror_time[i] >= 0.12
        speed = truck.speed if truck and truck.valid & 1 else None
        tracks = self._tracks(boxes, dt, speed)
        self.uncertain = 0.30 if paint and paint.divided(cam) else max(0.0, self.uncertain - dt)
        divided = bool(lines and self.uncertain > 0.0)
        issue = (road.issue or "标线证据不足") if not lines else ""
        if divided:
            issue = "靠近分道线，车道归属待确认"
            path = None
        return Surround(
            lines,
            path,
            tracks,
            tuple(mirrors),
            tuple(v > 0 for v in self.stripes),
            self.phase,
            paint,
            extent,
            issue,
            divided,
        )
