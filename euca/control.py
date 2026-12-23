"""Game-only steering and speed suggestions. No I/O or background control loop."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import math

import numpy as np

from .road import Road
from .vision import Camera, Prediction, TIMES
from .windows import Truck


class Mode(IntEnum):
    OBSERVE = 0
    STEER = 1
    CRUISE = 2
    ROUTE = 3


MODES = ("仅观察", "车道保持", "车道保持 + 跟车", "导航辅助 · 实验")


@dataclass(frozen=True)
class Options:
    camera: Camera = Camera()
    mode: Mode = Mode.OBSERVE
    speed_kmh: int = 80
    headway: float = 2.6
    left_traffic: bool = False
    gain: float = 1.0
    overlay: bool = True


@dataclass(frozen=True)
class Advice:
    blocked: str = ""
    steer: float = 0.0
    throttle: float = 0.0
    brake: float = 0.0
    target: float = 0.0
    curve: float = 0.0
    message: str = ""
    intent: int = 0

    def valid(self):
        return (
            not self.blocked
            and all(
                map(math.isfinite, (self.steer, self.throttle, self.brake, self.target, self.curve))
            )
            and abs(self.steer) <= 0.55
            and 0 <= self.throttle <= 0.85
            and 0 <= self.brake <= 1
            and not (self.throttle and self.brake)
        )


def bound(x, lo, hi):
    if not math.isfinite(x):
        raise ValueError("控制参数无效")
    return max(lo, min(hi, x))


def _check_road(p: Prediction, road: Road, truck: Truck | None, opt: Options):
    if not road.lane_ok:
        return road.issue or "没有可靠车道"
    if not all(np.isfinite(a).all() for a in (p.path, p.lanes, p.leads, p.motion, p.probabilities)):
        return "模型数值无效"
    if truck is None:
        return "无车辆遥测"
    if not truck.flags & 4:
        return "游戏已暂停"
    if not truck.ready:
        return "遥测或输入未就绪"
    if not truck.engine or truck.gear < 1 or truck.parking:
        return "需要前进挡并松开驻车制动"
    if not 4.2 <= truck.speed <= 33.4:
        return "仅支持 16–120 km/h 行驶中启用"
    if abs(truck.head) > 0.16 or abs(truck.pitch) > 0.26:
        return "请回正驾驶视角"
    if opt.mode >= Mode.CRUISE and truck.cruise > 0.1:
        return "请关闭游戏定速巡航"
    if p.history_s < 1.0:
        return "正在积累连续画面"
    motion = float(p.motion[0])
    if not 0.41 < motion / truck.speed < 1.85:
        return "视觉速度与车速不符，请检查视角"
    if p.path[16, 0] < 4 or np.min(np.diff(p.path[:16, 0])) < -0.05:
        return "预测路径不连续"
    if p.lead_prob[0] > 0.80 and p.leads[0, 0, 0] < 25 and road.gap is None:
        return "前车判断不一致，请接管"
    if opt.mode == Mode.ROUTE and not road.route.trace:
        return "导航地图不可见"
    return ""


class Change:
    """An indicator confirms a single manoeuvre. A bend alone never changes lanes."""

    def __init__(self):
        self.side = 0
        self.duration = 0.0
        self.blocked_until_off = True
        self.clear = [0.0, 0.0]
        self.marking = [0.0, 0.0]

    def assess(self, road, p, truck, dt, allowed):
        signal = int(truck.right) - int(truck.left)
        valid = (truck.valid & (3 << 15)) == 3 << 15
        if not allowed or not valid or (truck.left and truck.right):
            active = bool(self.side and allowed)
            self.__init__()
            return ("转向灯状态异常，请接管" if active else ""), ""
        if not truck.left and not truck.right and not self.side:
            self.blocked_until_off = False
        for i in range(2):
            self.clear[i] = 0.0 if road.side_blocked[i] else self.clear[i] + dt
            self.marking[i] = 0.42 if road.dashed[i] else max(0.0, self.marking[i] - dt)
        if self.side:
            self.duration += dt
            i = int(self.side > 0)
            if signal == -self.side or road.side_blocked[i]:
                return "目标车道有冲突，请接管", ""
            if self.duration > 6.0:
                return "变道超时，请接管", ""
            if self.duration > 1.0 and not signal:
                self.side = 0
                return "", "变道意图结束"
            return "", "正在辅助向" + ("右" if self.side > 0 else "左") + "变道"
        route = road.route
        if not route.direction or not route.fork:
            return "", route.description
        i = int(route.direction > 0)
        side = "右" if i else "左"
        if signal != route.direction or self.blocked_until_off:
            return "", f"{side}侧分岔 · 确认后打{side}灯"
        if (
            self.clear[i] < 1.6
            or not self.marking[i]
            or p.probabilities[3 if i else 0] < 0.48
            or not 12.0 < truck.speed < 27.0
            or not 0.5 < p.confidence
        ):
            return "", f"{side}侧条件不满足 · 保持本车道"
        self.side = signal
        self.blocked_until_off = True
        self.duration = 0.0
        return "", f"已请求向{side}变道"


class Controller:
    def __init__(self):
        self.last = None
        self.axis = 0.0
        self.target_accel = 0.0
        self.stable = 0.0
        self.stop_count = 0
        self.slow_until = 0.0
        self.route = Change()
        self.intent = 0

    def advance(
        self,
        stamp: float,
        pred: Prediction,
        road: Road,
        truck: Truck | None,
        opt: Options,
        replay=False,
    ) -> Advice:
        dt = stamp - self.last if self.last is not None else 0.05
        if not 0 < dt < 0.15:
            self.__init__()
            dt = 0.05
        self.last = stamp
        problem = _check_road(pred, road, truck, opt)
        if problem:
            self.__init__()
            return Advice(problem)
        self.stable += dt
        if self.stable < 0.4:
            return Advice("正在核对车道与速度")

        busy = not replay and opt.mode == Mode.ROUTE and truck.active
        problem, note = self.route.assess(road, pred, truck, dt, busy)
        if problem:
            self.__init__()
            return Advice(problem)
        self.intent = {-1: 3, 1: 4, 0: 0}[self.route.side]
        speed = truck.speed
        # Coordinate system is positive to image right. Both target and feedback
        # are in wheel radians here; convert to the SCS input axis only at the end.
        look = bound(speed * 1.08, 11.0, 29.0)
        left, right = (pred.lane(i, look) for i in (1, 2))
        line_y = (left + right) * 0.5 - opt.camera.offset
        path = pred.path
        planned_y = float(np.interp(look, path[:22, 0], path[:22, 1])) - opt.camera.offset
        # Prefer the policy through bends but constrain it to the detected lane.
        inside = bound(planned_y, left + 0.55 - opt.camera.offset, right - 0.55 - opt.camera.offset)
        aim = planned_y if self.intent else 0.62 * line_y + 0.38 * inside
        curve = 2 * aim / (look * look + aim * aim)
        if abs(curve) > 0.048 or abs(truck.yaw) > 0.55:
            return Advice("弯道过急，请接管")
        # Estimate road-wheel demand with a 4 m tractor wheelbase and cancel
        # only a small portion of the measured tracking error to avoid hunting.
        angle = math.atan(4.0 * curve)
        feedback = bound((angle - truck.wheel) * 0.14, -0.014, 0.014)
        demand = (angle + feedback) * opt.gain / 0.59
        slew = dt * bound(8.0 / max(speed, 1.0), 0.29, 0.7)
        axis = bound(demand, self.axis - slew, self.axis + slew)
        self.axis = bound(axis, -0.5, 0.5)
        target = opt.speed_kmh / 3.6
        if truck.valid & 2 and truck.limit > 0:
            target = min(target, truck.limit)
        future = np.abs(path[8:21, 14]) / np.maximum(path[8:21, 3], 3.0)
        peak = max(abs(curve), float(np.percentile(future, 85)), 0.0001)
        target = min(target, math.sqrt(1.8 / peak))
        label = note or "沿车道行驶"
        if road.route.near and opt.mode == Mode.ROUTE:
            target = min(target, 15.0)
        if road.gap is not None:
            safe = 7.0 + opt.headway * speed
            if road.gap < max(5.0, safe * 1.5):
                base = road.lead_speed if road.lead_speed is not None else speed
                target = min(target, max(0.0, base + 0.24 * (road.gap - safe)))
                label = "跟随前车" if not self.intent else label
        needs_stop = road.gate or road.light in ("红灯", "黄灯")
        self.stop_count = self.stop_count + 1 if needs_stop else 0
        if self.stop_count >= 3:
            self.slow_until = stamp + 1.5
        if stamp < self.slow_until:
            target = 0.0
            label = "疑似栏杆 · 请接管" if road.gate else "信号灯 · 请接管"
        projected = float(np.interp(1.2, TIMES, path[:, 6]))
        demand_a = bound(0.55 * (target - speed) + 0.25 * bound(projected, -2.0, 0.8), -3.6, 1.1)
        if target <= speed:
            demand_a = min(0.0, demand_a)
        if needs_stop:
            demand_a = min(demand_a, 0.0)
        self.target_accel = bound(demand_a, self.target_accel - 6 * dt, self.target_accel + 1.8 * dt)
        if demand_a <= 0 < self.target_accel:
            self.target_accel = 0.0
        if road.gap is not None:
            closing = speed - road.lead_speed if road.lead_speed is not None else 0.0
            if road.gap < 5.0 or closing > 0.5 and road.gap / closing < 2.1:
                self.target_accel = -4.0
                label = "前车过近 · 请接管"
        gas = bound(self.target_accel / 1.6, 0.0, 0.8) if self.target_accel > 0.075 else 0.0
        brake = bound(-self.target_accel / 4.0, 0.0, 1.0) if self.target_accel < -0.075 else 0.0
        result = Advice("", self.axis, gas, brake, target, curve, label, self.intent)
        if not result.valid():
            self.__init__()
            return Advice("控制建议无效")
        return result
