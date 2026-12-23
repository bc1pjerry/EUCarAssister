"""Fuse screen observations with the model. No access to game input APIs."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .calibration import Viewport
from .markings import Paint, XPIX, Y0, YPIX, detect_paint
from .scene import Traffic, Route, Box, barrier, read_map
from .vision import Camera, Prediction, DISTANCES


@dataclass(frozen=True)
class Road:
    route: Route
    objects: tuple[Box, ...]
    lane_ok: bool
    issue: str
    lead: Box | None
    gap: float | None
    lead_speed: float | None
    light: str
    gate: bool
    side_blocked: tuple[bool, bool]
    dashed: tuple[bool, bool]
    # Lanes are ordered from image left to right.
    lanes: tuple
    paint: Paint | None = None
    exterior: bool = False


def lane_geometry(pred: Prediction):
    xs = np.arange(5.0, 61.0, 1.0)
    return tuple(
        np.stack(
            (xs, np.interp(xs, DISTANCES, lane[:, 0]), np.interp(xs, DISTANCES, lane[:, 1])), axis=1
        )
        for lane in pred.lanes
    )


def sight_lines(pred, cam, width, height, objects):
    lanes = lane_geometry(pred)
    left, right = lanes[1], lanes[2]
    widths = right[:, 1] - left[:, 1]
    if not (
        2.35 < np.median(widths[3:16]) < 5.15
        and np.all(widths[3:16] > 1.9)
        and max(widths[3:16]) - min(widths[3:16]) < 1.7
    ):
        return lanes, "车道宽度异常"
    if not (-3.8 < left[6, 1] < 0.5 and -0.5 < right[6, 1] < 3.8):
        return lanes, "车辆偏离可用车道"
    if not 0.6 < pred.road[2] < 3.8:
        return lanes, "相机高度不可信"
    marks = [
        b
        for b in objects
        if b.label == 9
        and b.score > 0.32
        and 0.23 < b.cx < 0.79
        and cam.horizon + 0.024 < b.bottom < 0.75
    ]
    # Require two independent cues for a marginal lane prediction.
    if pred.confidence < 0.11 or (pred.confidence < 0.42 and not marks):
        return lanes, "当前视角或车道不清"
    if not (1.2 < width / height < 3.8):
        return lanes, "画面比例异常"
    return lanes, ""


def project_lanes(pred, lanes, cam, width, height):
    # Model z includes the encoder's estimate of road height. Keep grade but
    # substitute the calibrated game camera height for that vertical offset.
    return tuple(
        cam.project(width, height, line[:, 0], line[:, 1], line[:, 2] - pred.road[2])
        for line in lanes[1:3]
    )


def projection_valid(pred, lanes, cam, width, height, view=Viewport()):
    """Reject an uncorroborated corridor that spans the shoulder or two lanes."""
    sample_y = view.y(Y0 + 88 * YPIX) * height
    pair = []
    for line in project_lanes(pred, lanes, cam, width, height):
        x, y = line[::-1].T
        if not (y[0] < sample_y < y[-1]) or np.any(np.diff(y[y > height * view.y(.44)]) <= 0):
            return False
        pair.append(np.interp(sample_y, y, x) / width)
    return 90 * XPIX < (pair[1] - pair[0]) * view.zoom < 179 * XPIX and pair[0] < cam.center < pair[1]


def locate_vehicle(b: Box, camera: Camera, w: int, h: int):
    """Estimate depth using both a ground intersection and an apparent width."""
    foc = camera.focal(w)
    typical = 1.85 if b.label == 0 else 2.55
    by_width = typical * foc / max(b.w * w, 1.0)
    drop = (b.bottom - camera.horizon) * h
    by_ground = foc * camera.height / max(1.0, drop)
    dist = float(
        np.clip(0.55 * by_width + 0.45 * np.clip(by_ground, 0.6 * by_width, 1.6 * by_width), 1.0, 180.0)
    )
    side = (b.cx - camera.center) * w * dist / foc
    return dist, side


def side_markings(boxes, cam, width, height, pred):
    result = [False, False]
    for b in boxes:
        if b.label != 9 or b.score < 0.52 or not 0.24 < b.cx < 0.78:
            continue
        cy = b.bottom - b.h * 0.5
        if not cam.horizon + 0.045 < cy < 0.68 or b.h > 0.083 or b.w > 0.12:
            continue
        x = cam.focal(width) * float(pred.road[2]) / ((cy - cam.horizon) * height)
        if not 5 < x < 32:
            continue
        side = (b.cx - cam.center) * width * x / cam.focal(width)
        for i in range(2):
            if abs(side - pred.lane(i + 1, x)) < 0.62:
                result[i] = True
    return tuple(result)


def observe_offset(frame, camera, traffic, stamp, view, guide):
    """Off-axis SR never runs the driving policy or makes lead/signal claims."""
    if guide is None:
        return Road(Route(), (), False, "请回正驾驶视角", None, None, None, "", False,
                    (False, False), (False, False), ())
    objects = traffic.inspect(frame, stamp)
    obstruction = any(b.label == 2 and b.w > .18 and b.h > .27 and b.bottom > .58
                      and abs(b.cx-camera.center) < .18 and b.score >= .5 for b in objects)
    if obstruction:
        return Road(Route(), (), False, "请确认驾驶室视角", None, None, None, "", False,
                    (False, False), (False, False), (), exterior=True)
    boxes = tuple(b for b in objects if b.label == 9 or (
        b.label in (0, 1, 2) and not b.mirror and b.score >= .56
        and abs(b.cx-camera.center) < .18 and b.bottom > camera.horizon
    ))
    paint = detect_paint(frame, view=view)
    if paint is None:
        paint = detect_paint(frame, faint=True, view=view, guide=(camera, *guide))
    return Road(read_map(frame), boxes, False, "标线证据不足", None, None, None, "", False,
                (False, False), (False, False), (), paint)


def observe(frame, camera: Camera, pred: Prediction, traffic: Traffic, stamp=None, *, view=Viewport()) -> Road:
    height, width = frame.shape[:2]
    boxes = traffic.inspect(frame, stamp)
    route = read_map(frame)
    paint = detect_paint(frame, view=view)
    # A large truck and no road cues cannot distinguish the exterior camera
    # from a blocked windscreen. Withhold lane-relative claims in either case.
    exterior = bool(
        not paint
        and (
            pred.confidence < 0.14
            or any(
                b.w > 0.19 and b.h > 0.28 and b.bottom > 0.58 and 0.3 < b.cx < 0.7 and b.label == 2
                for b in boxes
            )
        )
        and any(
            b.label == 2 and b.w > 0.145 and b.h > 0.26 and 0.23 < b.cx < 0.75 and b.score > 0.43
            for b in boxes
        )
    )
    lanes, problem = sight_lines(pred, camera, width, height, boxes)
    pavement = frame[
        round(height * view.y(.44)) : round(height * view.y(.55)) : 5,
        round(width * view.x(.435)) : round(width * view.x(.565)) : 5
    ]
    # Missing radiance cannot be recovered from 8-bit clips.
    if np.mean(np.min(pavement, axis=2) > 249) > 0.50:
        paint = None
        problem = "路面过曝，无法确认标线"
    if not paint and not problem and not exterior:
        # Only lower image thresholds when the model and road geometry agree.
        # A faint pair may improve SR but cannot independently enable control.
        paint = detect_paint(frame, faint=True, view=view)
        if pred.confidence < 0.42 or not projection_valid(pred, lanes, camera, width, height, view):
            problem = "标线证据不足"
    if paint and paint.divided(camera):
        problem = "靠近分道线，车道归属待确认"
    if exterior:
        problem = "请确认驾驶室视角"
    gap = lead = lead_speed = None
    blocked = [False, False]
    lights = set()
    for b in boxes:
        if b.light and b.score >= 0.4 and abs(b.cx - camera.center) < 0.20:
            lights.add(b.light)
        if b.label not in (0, 1, 2):
            continue
        if b.mirror:
            blocked[(b.mirror + 1) // 2] = True
            continue
        if not camera.horizon - 0.045 < b.bottom < 0.79:
            continue
        d, side = locate_vehicle(b, camera, width, height)
        # Compare relative to lane at object depth, not the image centre.
        at = min(55.0, d)
        left, right = pred.lane(1, at), pred.lane(2, at)
        if d < 60:
            if left - 4.8 < side < left + 0.5:
                blocked[0] = True
            if right - 0.5 < side < right + 4.8:
                blocked[1] = True
        relative = paint.relative(b.cx, b.bottom) if paint else None
        inside = (
            0.12 < relative < 0.88
            if relative is not None
            else pred.confidence > 0.42 and pred.lead_prob[0] > 0.55
        )
        if (
            inside
            and left < side < right
            and 0.23 < b.cx < 0.78
            and b.score >= 0.36
            and (gap is None or gap > d)
        ):
            lead, gap = b, d

    if not problem and lead is not None:
        x, _, v, _ = pred.leads[0, 0].tolist()
        if pred.lead_prob[0] > 0.55 and 0 < x < 170 and 0.45 * gap < x < 2.0 * gap:
            gap = 0.65 * x + 0.35 * gap
            if -1 < v < 55 and pred.lead_std[0, 0, 2] < 12:
                lead_speed = max(0.0, v)
    elif problem:
        lead = gap = None

    light = next((s for s in ("红灯", "黄灯", "绿灯") if s in lights), "")
    return Road(
        route,
        boxes,
        not problem,
        problem,
        lead,
        gap,
        lead_speed,
        light,
        barrier(frame),
        tuple(blocked),
        side_markings(boxes, camera, width, height, pred),
        lanes,
        paint,
        exterior,
    )
