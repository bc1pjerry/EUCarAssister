"""Display-only reconstruction in metres. Never feed tracks or interpolation into control."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import math

import numpy as np

from .calibration import Viewport
from .lanemap import MapView
from .markings import LANE_WIDTH, Paint, Surface, dash_scores, detect_paint, pavement, sparse_paint
from .road import Road, locate_vehicle
from .scene import Box
from .vision import Camera, DISTANCES, Prediction
from .windows import Truck

# Longitude starts at the camera. Positive lateral values are on the right of the truck.
# The controller's local 5..60 m corridor is deliberately independent.
DEPTH = np.arange(5.0, 151.0, 1.0)
NAMES = ("轿车", "客车", "卡车")
WEAK_MARKS = ("标线证据不足", "当前视角或车道不清")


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
    calibration: tuple[float, float] | None = None
    outer_extent: tuple[float, float] | None = None
    surface: Surface | None = None
    camera_sample: tuple[float, float] | None = None
    map_view: MapView | None = None
    hidden: bool = False
    measured_start: float = 5.

    @property
    def visible(self):
        return tuple(v for v in self.tracks if v.age == 0.0)


def forward_view(truck):
    if not truck:
        return True  # Plain video or still without an SDK camera pose.
    return bool(truck.valid & (1 << 10) and abs(truck.head) <= .12 and abs(truck.pitch) <= .26)


def _overlap(view):
    """A finite, forward-monotone piece of the matched lane, up to the first turn-back."""
    if view.center is None or view.junction:
        return None
    line = view.center
    start = max(0, int(np.argmin(np.sum(line * line, axis=1))) - 1)
    x, y = line[start:].T
    stop = np.flatnonzero(np.diff(y) <= .01)
    if stop.size:
        x, y = x[:stop[0]+1], y[:stop[0]+1]
    if len(y) < 2 or y[0] > DEPTH[0] or y[-1] < 13:
        return None
    return np.interp(DEPTH, y, x), float(y[-1])


def calibration_road(view):
    matched = _overlap(view) if view is not None else None
    if not matched or matched[1] < 22:
        return None
    stop = DEPTH.searchsorted(min(55., matched[1]), side="right")
    return matched[0][:stop], view.width


def fuse(scene: Surround, view: MapView | None) -> Surround:
    """Constrain SR only. Neither controller lanes nor camera pixels are replaced by map data."""
    if view is None:
        return scene
    scene = replace(scene, map_view=view, surface=None)

    def unconfirmed(reason):
        return replace(scene, lines=(), path=None, paint=None, extent=0.0,
                       calibration=None, camera_sample=None, issue=reason,
                       tracks=tuple(replace(v, lead=False) for v in scene.tracks))

    if scene.hidden or not scene.lines:
        return unconfirmed("地图参考，前方视觉未确认")
    overlap = _overlap(view)
    if overlap is None or scene.divided:
        return unconfirmed("车道归属待确认")
    mapped, end = overlap
    left, right = scene.lines[1:3]
    error = mapped - (left + right) * .5
    width = right - left
    extent = min(scene.extent, end)
    near = DEPTH <= min(24, extent)
    # The short tangent drawn beneath the dashboard is not a measurement.
    direct = near & (DEPTH >= scene.measured_start)
    if (near.sum() < 8 or not direct.any() or not np.all(np.isfinite(error[near]))
            or np.median(abs(error[near])) > 1.05 or np.max(abs(error[near])) > 1.7
            or np.median(abs(error[direct])) > 1.05
            or np.median(abs(width[near] - view.width)) > 1.0
            or abs(np.mean(np.diff(error[near]))) > .115):
        return unconfirmed("地图与标线不一致")
    # Stop the observed corridor if the estimates diverge near a fork. Map
    # geometry beyond it stays neutral. Do not extrapolate a chosen branch.
    conflict = np.flatnonzero((abs(error) > 1.4 + .025 * DEPTH) & (DEPTH <= extent))
    if conflict.size:
        extent = min(extent, float(DEPTH[conflict[0]]) - 1)
    if extent < 12 or min(24., extent) < scene.measured_start + 1:
        return unconfirmed("车道归属待确认")
    # Use a common truck-fixed position for both layers. Paint still
    # determines visibility and dash pattern, never a second road edge.
    weight = .72 + .23 * np.clip((DEPTH - 8) / 55, 0, 1)
    shift = error * weight
    projected = view.width * np.hypot(1., np.clip(np.gradient(mapped), -.85, .85))
    half = .5 * (projected - width) * weight
    # The network's outer predictions may lie beyond a verge or median.
    # The map already supplies adjacent geometry, so avoid a duplicate lane.
    lines = (None, left + shift - half, right + shift + half, None)
    path = scene.path
    if path is not None:
        path = path[path[:, 0] <= extent]
        if (len(path) < 3 or not np.all((path[:, 1] > np.interp(path[:, 0], DEPTH, lines[1]))
                                       & (path[:, 1] < np.interp(path[:, 0], DEPTH, lines[2])))):
            path = None
    return replace(scene, lines=lines, path=path, extent=extent, outer_extent=(0., 0.))


def draw_path(pred: Prediction, road: Road):
    return (
        pred is not None and road.lane_ok
        and pred.history_s >= 0.65
        and pred.motion[0] > 2.0
        and pred.path[20, 0] > 9
        and np.all(np.diff(pred.path[:21, 0]) > -0.02)
    )


def _display_paint(road, frame, cam, previous, view, guide):
    paint = road.paint
    if not paint:
        if road.issue in WEAK_MARKS:
            # A new crop can place the third confirming stripe just outside
            # the band. Re-measure it in the preceding band on THIS frame.
            if previous and previous.view != view and any(previous.neighbours):
                wide = sparse_paint(frame, road.objects, cam, previous, view=previous.view)
                if wide and any(wide.neighbours) and previous.agrees(wide, tolerance=.07):
                    return wide
            sparse = sparse_paint(frame, road.objects, cam, previous, view=view)
            if sparse is None and guide is not None:
                return detect_paint(frame, faint=True, view=view, guide=(cam, *guide))
            return sparse
        return None
    if paint.support < 30 and not all(paint.neighbours):
        wider = sparse_paint(frame, road.objects, cam, previous, view=view)
        if wider and any(wider.neighbours):
            # Short dashes and distant clutter can produce an unstable
            # quadratic. Prefer a locally verified set of parallel stripes
            # only if it matches both points at the base of the original fit.
            near = np.array(paint.at(view.y(.537)))
            if max(abs(near - wider.at(view.y(.537)))) < 0.08 * (near[1] - near[0]):
                return wider
    return paint


def _model_corridor(pred, cam):
    """Use a contiguous prefix of the network's metre grid. Never extend a last tangent."""
    lines = np.array([np.interp(DEPTH, DISTANCES, lane[:, 0]) for lane in pred.lanes]) - cam.offset
    left, right = lines[1:3]
    width = right - left
    center = (left + right) * 0.5
    valid = (
        np.isfinite(center) & (width > 2.25) & (width < 5.15)
        & (abs(np.gradient(width)) < 0.20) & (abs(np.gradient(center)) < 0.65)
    )
    # An inner-lane probability is global. It cannot vouch for the far end
    # of a curve, where the network often predicts very large deviations.
    far = np.zeros_like(valid)
    if pred.confidence > 0.42 and pred.lane_std is not None:
        sigma = np.maximum(pred.lane_std[1], pred.lane_std[2])
        far = np.interp(DEPTH, DISTANCES, sigma) < np.minimum(3.6, 1.0 + 0.022 * DEPTH)
        far &= DEPTH <= 60 + 90 * min(1.0, (pred.confidence - 0.42) / 0.13)
    valid &= (DEPTH <= 60) | far
    n = int(np.argmax(~valid)) if not valid.all() else len(DEPTH)
    return lines, float(DEPTH[n - 1]) if n >= 10 else 0.0


def _paint_corridor(paint, cam, truck):
    depth, center = paint.metric(cam)
    if (len(depth) < 7 or not np.all(np.diff(depth) > 0) or depth[0] >= DEPTH[-1]
            or not np.isfinite(center).all()):
        return None
    mid = np.interp(DEPTH, depth, center)
    # Continue only the nearest tangent under the dashboard. Limit its
    # bend with paired yaw telemetry, never use it to fill the far field.
    slope = np.clip((center[6] - center[0]) / max(0.4, depth[6] - depth[0]), -0.16, 0.16)
    under = np.minimum(0.0, DEPTH - depth[0])
    curve = 0.0
    if (truck and truck.valid & 1 and truck.valid & (1 << 9)
            and truck.speed > 4.0 and truck.yaw * slope > 0.0):
        limit = min(0.016, abs(slope) / max(1.0, depth[0] - 5.0))
        curve = np.clip(truck.yaw / truck.speed, -limit, limit)
    mid += under * slope + 0.5 * under**2 * curve
    end = min(float(depth[-1]), float(DEPTH[-1]))
    steep = np.flatnonzero(abs(np.diff(mid)) > 0.65)
    if steep.size:
        end = min(end, float(DEPTH[steep[0]]))
    if end <= depth[0]:
        return None
    return mid, float(depth[0]), end


def _combine(lines, extent, measured):
    """Join only matching estimates with an overlap. Keep paint in the foreground."""
    mid, start, end = measured
    width = LANE_WIDTH
    if extent > end:
        overlap = (DEPTH >= max(start, end - 16)) & (DEPTH <= end)
        model = lines[1:3].mean(axis=0)
        error = mid - model
        if (overlap.sum() >= 5 and np.max(abs(error[overlap])) < 0.85
                and abs(np.mean(np.diff(error[overlap]))) < 0.085):
            # Preserve the observed join, then ease out its small lateral
            # bias. Never carry a constant offset through a distant bend.
            blend = np.clip((DEPTH - max(start, end - 16)) / min(16, end - start), 0, 1)
            shift = np.median(error[overlap]) * np.clip(1 - (DEPTH - end) / 30, 0, 1)
            mid = mid + (model + shift - mid) * (blend**2 * (3 - 2 * blend))
            # A short dash may only overlap five metres of the model.
            # Give width its own longer transition to avoid a visible pinch.
            taper = np.clip((DEPTH - end) / 35.0, 0, 1)
            width += (lines[2] - lines[1] - width) * (taper**2 * (3 - 2 * taper))
            end = extent
    lines[1], lines[2] = mid - width * 0.5, mid + width * 0.5
    return end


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
    # A pixel of box-width noise at 120 m must not look like a sudden
    # approach. Filter the prediction residual, not the last smoothed range.
    predicted = a.forward - a.closing * interval
    residual = b.forward - predicted
    tau = 0.09 + 0.15 * min(1.0, b.forward / 110)
    blend = 1.0 - math.exp(-interval / tau)
    closing = np.clip(a.closing - blend**2 * residual / max(0.05, 2 * interval), -35.0, 45.0)
    forward = predicted + residual * blend
    if not 1.5 < forward <= DEPTH[-1]:
        forward = b.forward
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
        forward=forward,
        side=a.side + (b.side - a.side) * blend,
        closing=float(closing),
    )


class SurroundTracker:
    """Constant memory. Recreate after switching sources or seeking."""

    def __init__(self):
        self.last = None
        self.source = None
        self.serial = 0
        self.phase = 0.0
        self.paint = None
        self.pending = None
        self.samples = deque(maxlen=24)
        self.has_pose = None
        self.extent = self.uncertain = 0.0
        self.previous = ()
        self.mirror_time = [0.0, 0.0]
        self.lines = ()
        self.surface = None
        self.outer_extent = (0.0, 0.0)
        self.path = None
        self.stripes = [0.0, 0.0]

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

    def _stabilize(self, paint, dt):
        if paint is None:
            self.pending = self.paint = None
            return None
        if self.paint is not None:
            if self.paint.agrees(paint):
                weight = math.exp(-dt / 0.115)
                paint = replace(paint, coeff=weight * self.paint.coeff + (1 - weight) * paint.coeff)
            elif self.pending is None or not self.pending.agrees(paint):
                # No stale lane while a possible change of lane is unconfirmed.
                self.pending = paint
                return None
        self.pending = None
        self.paint = paint
        return paint

    def _calibration(self, stamp, sample, truck):
        """Only suggest a recent, repeatable vanishing point. Never apply it here."""
        pose = (1 << 9) | (1 << 10)
        if self.has_pose != (truck is not None):
            self.samples.clear()
            self.has_pose = truck is not None
        if truck and (truck.valid & pose != pose or not truck.flags & 4
                      or abs(truck.head) >= 0.05 or abs(truck.yaw) >= 0.04 or abs(truck.pitch) > 0.26):
            self.samples.clear()
            return None
        if self.samples and stamp - self.samples[-1][0] >= 0.20:
            self.samples.clear()
        if sample is None:
            return None
        while self.samples and stamp - self.samples[0][0] > 1.2:
            self.samples.popleft()
        self.samples.append((stamp, sample))
        if len(self.samples) < 6 or stamp - self.samples[0][0] < 0.24:
            return None
        values = np.array([v for _, v in self.samples])
        median = np.median(values, axis=0)
        inliers = np.all(abs(values - median) <= (0.009, 0.008), axis=1)
        if not inliers[-1] or inliers.sum() < max(6, 0.75 * len(values)):
            return None
        return tuple(np.round(np.median(values[inliers], axis=0), 3).tolist())

    def _surface(self, frame, paint, cam, dt):
        current = pavement(frame, paint, cam)
        if current is None:
            return None
        end = min(current.extent, float(DEPTH[-1]))
        prior = self.surface
        if prior and abs(prior.width - current.width) < 1.6 and abs(prior.center - current.center) < 0.9:
            end = min(end, prior.extent + 85.0 * dt)
            w = math.exp(-dt / 0.20)
            return Surface(
                current.center + w * (prior.center - current.center),
                current.slope + w * (prior.slope - current.slope),
                current.width + w * (prior.width - current.width),
                end,
                current.vanishing,
            )
        return replace(current, extent=end)

    def _boundaries(self, road, pred, cam, dt, paint, truck):
        if pred is None:
            ys, limit = np.zeros((4, len(DEPTH))), 0.
        else:
            ys, limit = _model_corridor(pred, cam)
        extent = limit if pred is not None and road.lane_ok and pred.confidence >= 0.42 else 0.0
        measured_start, measured_end = DEPTH[0], 0.
        if paint:
            measurement = _paint_corridor(paint, cam, truck)
            if measurement is not None:
                measured_start, measured_end = measurement[1:]
                extent = _combine(ys, extent, measurement)
            else:
                extent = 0.0
        elif road.paint is not None:
            # Failed consistency check. Do not switch to another lane source.
            extent = 0.0
        if extent <= DEPTH[0]:
            self.lines = ()
            self.extent = 0.0
            self.outer_extent = (0.0, 0.0)
            self.stripes = [0.0, 0.0]
            return (), None, 0.0, 0.0

        if self.extent:
            # A loss of evidence takes effect this frame. Smooth only the
            # supported overlap, with stronger damping at long range.
            extent = min(extent, self.extent + dt * 85.0)
            if max(np.max(abs(ys[i, :10] - self.lines[i][:10])) for i in (1, 2)) < 0.90:
                w = np.exp(-dt / (0.105 + 0.20 * np.minimum(DEPTH / 100, 1)))
                w *= np.clip((self.extent - DEPTH) / 8, 0, 1)
                # A new bend should remain responsive even at large depths.
                delta = np.abs(ys[1:3] - np.array(self.lines[1:3]))
                w *= np.clip(1.35 - delta.max(axis=0) / (1 + DEPTH * 0.025), 0, 1)
                for i in (1, 2):
                    ys[i] += w * (self.lines[i] - ys[i])
        self.extent = extent
        scores = dash_scores(paint, road.objects) if paint else (0.0,) * 4
        verified = tuple(
            measured_end if paint and (paint.neighbours[i] or scores[outer] >= 0.60) else 0.0
            for i, outer in enumerate((0, 3))
        )
        self._adjacent(ys, pred, dt, verified, limit if road.lane_ok else 0.0)
        for i in range(2):
            broken = (paint and paint.dashed[i]) or scores[i + 1] >= 0.52 or (road.lane_ok and road.dashed[i])
            solid = paint and paint.support >= 45 and paint.support > .77 * (paint.bottom - paint.top)
            self.stripes[i] = .56 if broken else 0. if solid else max(0., self.stripes[i] - dt)
        return self.lines, self._trajectory(road, pred, cam, dt), extent, measured_start

    def _adjacent(self, ys, pred, dt, verified, limit):
        extent = self.extent
        lines = list(ys)
        sides = []
        for outer, inner, sign in ((0, 1, -1), (3, 2, 1)):
            # A short adjacent marking does not verify another lane all
            # the way to the end of the inner pair.
            edge = int(sign > 0)
            side_end = 0.0
            separation = (ys[outer] - ys[inner]) * sign
            if limit and pred.probabilities[outer] >= 0.34:
                valid = (separation > 2.1) & (separation < 5.3) & (DEPTH <= min(extent, limit))
                if pred.lane_std is not None:
                    sigma = np.interp(DEPTH, DISTANCES, pred.lane_std[outer])
                    valid &= (DEPTH <= 60) | (sigma < 3.6)
                n = np.count_nonzero(np.logical_and.accumulate(valid))
                if n >= 10:
                    side_end = float(DEPTH[n - 1])
            if side_end < verified[edge]:
                lines[outer] = ys[inner] + sign * LANE_WIDTH
                side_end = min(extent, verified[edge])
            if not side_end:
                lines[outer] = None
            elif self.lines and self.lines[outer] is not None:
                delta = self.lines[outer] - lines[outer]
                w = math.exp(-dt / 0.18) * np.clip((self.outer_extent[edge] - DEPTH) / 8, 0, 1)
                lines[outer] += delta * w * np.clip(1 - abs(delta), 0, 1)
            sides.append(side_end)
        self.outer_extent = tuple(sides)
        self.lines = tuple(lines)

    def _trajectory(self, road, pred, cam, dt):
        if not draw_path(pred, road):
            return None
        raw = pred.path[:21, :2].astype(float).copy()
        raw[:, 1] -= cam.offset
        raw = raw[(raw[:, 0] > 2.0) & (raw[:, 0] < self.extent)]
        if len(raw) < 3 or not np.all(np.diff(raw[:, 0]) > 0):
            return None
        left, right = (np.interp(raw[:, 0], DEPTH, line) for line in self.lines[1:3])
        if not np.all((left < raw[:, 1]) & (raw[:, 1] < right)):
            return None
        if self.path is not None:
            x, y = self.path.T
            prev = np.interp(raw[:, 0], x, y, left=np.nan, right=np.nan)
            stable = (left < prev) & (prev < right) & (abs(prev - raw[:, 1]) < 0.7)
            raw[stable, 1] += math.exp(-dt / 0.14) * (prev[stable] - raw[stable, 1])
        return raw

    def _traffic(self, road, cam, frame, dt, paint, divided):
        height, width = frame.shape[:2]
        mirrors = [False, False]
        boxes = []
        lead_box = None
        if self.lines and not divided and road.gap is not None and 1.5 < road.gap <= self.extent:
            lead_box = road.lead
        for b in road.objects:
            if b.label not in (0, 1, 2) or b.score < 0.36 or b.bottom > 0.84 or b.w <= 0 or b.h <= 0:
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
            elif b.score < 0.48 and b is not lead_box:
                continue
            lead = b is lead_box and (frac is None or 0.02 < frac < 0.98)
            if lead:
                y *= road.gap / d
                d = road.gap
            # A far-off speck has insufficient angular resolution to
            # separate a vehicle from a rock outside the nearest lanes.
            if b.w < 0.019 and abs(y - cam.offset) > 5.8 and b.score < 0.86:
                continue
            if not 1.5 < d <= DEPTH[-1] or abs(y - cam.offset) > (8.2 if b.score < 0.65 else 13.0):
                continue
            if d > 135.0 and b.score < 0.65:
                continue
            votes = tuple(b.score if i == b.label else 0.0 for i in range(3))
            boxes.append(Vehicle(0, b, d, y - cam.offset, lead=lead, votes=votes))
        for i, found in enumerate(mirrors):
            self.mirror_time[i] = min(0.6, self.mirror_time[i] + dt) if found else 0.0
            mirrors[i] = self.mirror_time[i] >= 0.12
        return boxes, tuple(mirrors)

    def step(
        self,
        stamp: float,
        road: Road,
        pred: Prediction | None,
        cam: Camera,
        truck: Truck | None,
        frame: np.ndarray,
        paused=False,
        view=Viewport(),
        corrected=False,
        guide=None,
    ) -> Surround:
        dt = 0.05 if self.last is None else stamp - self.last
        source = (cam, frame.shape, view)
        turned = not corrected and not forward_view(truck)
        prior = self.paint if (self.source and self.source[1] == frame.shape and 0 < dt < .15
                               and self.pending is None) else None
        if paused or road.exterior or turned or self.source != source or not 0.0 < dt < 0.20:
            self.__init__()
            dt = 0.05
        self.source = source
        self.last = stamp
        if paused or road.exterior or turned:
            issue = "游戏菜单或已暂停" if paused else "请回正驾驶视角" if turned else road.issue
            if not paused and truck and not truck.valid & (1 << 10):
                issue = "视角未知"
            return Surround((), None, (), (False, False), (False, False), 0.0, None, 0.0, issue,
                            hidden=True)
        if truck and truck.valid & 1:
            self.phase = (self.phase + dt * truck.speed) % 9.0
        elif pred is not None and pred.history_s > 0.5 and 0.0 < pred.motion[0] < 42.0:
            self.phase = (self.phase + dt * pred.motion[0]) % 9.0
        observed = _display_paint(road, frame, cam, prior, view, guide)
        paint = self._stabilize(observed, dt)
        lines, path, extent, measured_start = self._boundaries(road, pred, cam, dt, paint, truck)
        self.surface = self._surface(frame, paint, cam, dt) if lines and paint else None
        uncertain = paint and (observed.divided(cam) or paint.divided(cam))
        if lines:
            distance = min(-lines[1][0], lines[2][0])
            uncertain = uncertain or distance < (0.80 if self.uncertain else 0.65)
        self.uncertain = 0.30 if uncertain else max(0.0, self.uncertain - dt)
        divided = bool(lines and self.uncertain > 0.0)
        issue = (road.issue or "标线证据不足") if not lines else ""
        if divided:
            issue = "靠近分道线，车道归属待确认"
            path = None
        self.path = path
        boxes, mirrors = self._traffic(road, cam, frame, dt, paint, divided)
        speed = truck.speed if truck and truck.valid & 1 else None
        tracks = self._tracks(boxes, dt, speed)
        # During a dash gap the model may reject its lane. Only an
        # independently observed four-stripe fit with two matching verges
        # can still inform the multi-frame camera estimate. Never feed
        # this evidence back into Road or into the controller.
        supported = (road.issue in WEAK_MARKS and self.surface is not None
                     and all(observed.neighbours) and all(observed.dashed))
        sample = None
        if lines and paint and (road.lane_ok or supported) and not divided:
            sample = observed.vanishing_point(self.surface)
        else:
            self.samples.clear()
        calibration = self._calibration(stamp, sample, truck)
        return Surround(
            lines,
            path,
            tracks,
            mirrors,
            tuple(v > 0 for v in self.stripes),
            self.phase,
            paint,
            extent,
            issue=issue,
            divided=divided,
            calibration=calibration,
            outer_extent=self.outer_extent,
            surface=self.surface,
            camera_sample=sample if road.lane_ok else None,
            measured_start=measured_start,
        )
