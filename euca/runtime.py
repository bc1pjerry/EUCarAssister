"""Single owner for capture, inference and SCS sessions. The UI only takes snapshots."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
import queue
import threading
import time

import cv2
import numpy as np

from .control import Advice, Controller, Mode, Options
from .media import Frame, Live, Playback, Recorder
from .road import Road, observe
from .scene import Traffic
from .surround import Surround, SurroundTracker
from .vision import Camera, DriverModel, Prediction
from .windows import Bridge, Target, Truck


@dataclass(frozen=True)
class Result:
    image: np.ndarray
    prediction: Prediction
    road: Road
    advice: Advice
    truck: Truck | None
    stamp: float
    inference: float
    elapsed: float
    camera: Camera
    scene: Surround


@dataclass(frozen=True)
class State:
    kind: str = "idle"
    name: str = ""
    provider: str = ""
    status: str = "准备视觉模型"
    failure: str = ""
    result: Result | None = None
    target: Target | None = None
    sdk_flags: int = 0
    hdr: bool = False
    engaged: bool = False
    paused: bool = False
    fps: float = 0.0
    age_ms: float = 0.0
    index: int = 0
    count: int = 0
    recording: str = ""
    captured: int = 0


class Pipeline:
    def __init__(self, gpu=True):
        cv2.setNumThreads(2)
        self.driver = DriverModel(gpu)
        self.traffic = Traffic(gpu)
        self.reset()

    def reset(self):
        self.driver.reset()
        self.traffic.reset()
        self.controller = Controller()
        self.surround = SurroundTracker()

    def analyze(self, frame: Frame, opt: Options, live=False, paused=False):
        start = time.perf_counter()
        p = self.driver.step(
            frame.pixels, opt.camera, frame.stamp, opt.left_traffic, self.controller.intent
        )
        t = time.perf_counter()
        road = observe(frame.pixels, opt.camera, p, self.traffic, frame.stamp)
        adv = self.controller.advance(frame.stamp, p, road, frame.truck, opt, replay=not live)
        inactive = paused or bool(frame.truck and not frame.truck.flags & 4)
        scene = self.surround.step(
            frame.stamp, road, p, opt.camera, frame.truck, frame.pixels, inactive
        )
        # The GUI never holds on to full resolution video or the recording buffer.
        h, w = frame.pixels.shape[:2]
        preview = cv2.resize(frame.pixels, (min(w, 1440), round(h * min(w, 1440) / w)))
        return Result(
            preview,
            p,
            road,
            adv,
            frame.truck,
            frame.stamp,
            (t - start) * 1000,
            (time.perf_counter() - start) * 1000,
            opt.camera,
            scene,
        )


class Authority:
    """Accept a one-use token issued in the game's physical input callback."""

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self.token = 0
        self.rejected = 0
        self.reason = ""

    def stop(self, reason="", token=0):
        if self.token or token:
            self.rejected = token or self.token
            self.reason = reason
            self.bridge.release(self.rejected)
        self.token = 0

    def apply(self, result: Result, mode: Mode, fps: float):
        now = time.perf_counter()
        if mode == Mode.OBSERVE:
            self.stop()
            return False, "仅观察 · 不发送控制"
        adv = result.advice
        original = result.truck
        cur = self.bridge.read()
        token = cur.token if cur else 0
        cause = ""
        if not self.bridge.target.focused():
            cause = "等待游戏回到前台"
        elif not cur or not original or not cur.fresh(now) or not cur.ready:
            cause = "遥测未就绪或已过期"
        elif not 0 <= now - result.stamp <= 0.1 or fps < 12.0:
            cause = "画面延迟或帧率超限"
        elif not adv.valid():
            cause = adv.blocked or "建议无效"
        elif token and token != original.token:
            # An Insert press during inference must wait for a complete new frame.
            if self.token:
                self.stop("接管状态变化")
            return False, "核对接管状态"
        if cause:
            self.stop(cause, token)
            return False, cause
        if not token:
            if self.token:
                self.stop(cur.stop_text)
            msg = self.reason or (cur.stop_text if cur.reason else "")
            return False, (msg + " · " if msg else "") + "按 Insert 启用"
        if token == self.rejected:
            return False, self.reason or "请重新按 Insert 启用"
        if not self.token:
            if cur.active or not 0 <= now - token / 1e6 <= 0.32:
                self.stop("需要重新启用", token)
                return False, self.reason
            self.token = token
            self.reason = ""
        if mode == Mode.STEER:
            gas, brake = 0.0, 0.0
        else:
            gas, brake = adv.throttle, adv.brake
        if not self.bridge.send(token, result.stamp, min(2, int(mode)), adv.steer, gas, brake):
            self.stop("输出已解除", token)
            return False, self.reason
        return cur.active, adv.message if cur.active else "等待游戏确认"


class Worker(threading.Thread):
    def __init__(self, opts: Options, *, observe_only=False):
        super().__init__(daemon=True, name="EUCarAssister")
        self.observe_only = observe_only
        self.opts = replace(opts, mode=Mode.OBSERVE) if observe_only else opts
        self.messages = queue.Queue()
        self.notify = queue.Queue()
        self.quit = threading.Event()
        self.state = State()
        self.source = self.authority = self.recorder = None
        self.pipeline = None
        self.times = deque(maxlen=21)
        self.next_due = self.received = 0.0
        self.paused = self.once = False

    def command(self, name, data=None):
        self.messages.put((name, data))

    def shutdown(self):
        self.quit.set()
        self.command("stop")

    def _reset(self):
        self.pipeline.reset()
        self.times.clear()
        self.received = time.perf_counter()
        self.next_due = 0.0
        self.once = True
        if self.authority:
            self.authority.stop("已重置，请重新启用")

    def _finish_recording(self):
        if self.recorder:
            rec, self.recorder = self.recorder, None
            rec.close()
            text = rec.error or f"已录制 {rec.count} 帧，跳过 {rec.missed} 帧\n{rec.directory}"
            self.notify.put(text)
            self.state = replace(self.state, recording="", captured=0)

    def _close(self):
        if self.authority:
            self.authority.stop()
            self.authority.bridge.close()
            self.authority = None
        if self.source:
            self.source.close()
            self.source = None
        self._finish_recording()
        self.state = State(provider=self.state.provider, status="等待连接")

    def _message(self, name, value):
        if name in ("open", "live", "stop"):
            self._close()
            # An input mode belongs to one connection, never to the next source.
            self.opts = replace(self.opts, mode=Mode.OBSERVE)
            if name == "stop":
                return
            self.source = Live() if name == "live" else Playback(Path(value))
            if isinstance(self.source, Live):
                self.authority = Authority(Bridge(self.source.target))
            self._reset()
            self.paused = False
            self.state = replace(
                self.state,
                kind=self.source.kind,
                name=self.source.name,
                count=self.source.count,
                status="正在读取画面",
                target=getattr(self.source, "target", None),
                hdr=bool(self.authority and self.source.capture.hdr),
            )
        elif name == "options":
            if self.observe_only:
                value = replace(value, mode=Mode.OBSERVE)
            self.opts = value
            self._reset()
            if isinstance(self.source, Playback):
                self.source.seek(max(0, self.source.index - 1))
            elif self.authority:
                writable = value.mode != Mode.OBSERVE
                if self.authority.bridge.writable != writable:
                    self.authority.bridge.close()
                    self.authority = Authority(Bridge(self.source.target, writable=writable))
                self.state = replace(self.state, engaged=False, status="正在应用设置")
        elif name in ("pause", "seek") and isinstance(self.source, Playback):
            if name == "pause":
                if self.source.index >= self.source.count:
                    self._reset()
                    self.source.seek(0)
                    self.paused = False
                else:
                    self.paused = not self.paused
            else:
                self._reset()
                self.source.seek(value)
            self.state = replace(self.state, paused=self.paused)
        elif name == "record" and isinstance(self.source, Live):
            if self.recorder:
                self._finish_recording()
            elif value:
                try:
                    self.recorder = Recorder(Path(value))
                    self.state = replace(self.state, recording=str(self.recorder.directory))
                except OSError as e:
                    self.notify.put(f"无法录制：{e}")

    def _step(self):
        src = self.source
        live = isinstance(src, Live)
        start = time.perf_counter()
        frame = src.next()
        if frame is None:
            if live:
                if start - self.received > 0.15 and self.state.status != "等待游戏刷新":
                    self.authority.stop("未收到新画面")
                    self.state = replace(self.state, engaged=False, status="等待游戏刷新", fps=0.0)
                    self.pipeline.reset()
                    self.times.clear()
                self.next_due = start + 0.005
            else:
                self.once = False
                self.paused = True
                self.state = replace(self.state, paused=True, status="回放结束")
            return
        self.once = False
        self.received = time.perf_counter()
        sdk_flags = 0
        if live:
            truck = self.authority.bridge.read()
            sdk_flags = truck.flags if truck else 0
            if truck and truck.fresh(self.received) and abs(truck.stamp - frame.stamp) < 0.12:
                frame.truck = truck
            if self.recorder:
                self.recorder.push(frame)
                if self.recorder.error:
                    self._finish_recording()
        result = self.pipeline.analyze(
            frame, self.opts, live, paused=bool(sdk_flags and not sdk_flags & 4)
        )
        end = time.perf_counter()
        self.times.append(start)
        fps = (len(self.times) - 1) / max(0.001, start - self.times[0])
        active = False
        if live:
            if self.quit.is_set() or not self.messages.empty():
                self.authority.stop("状态已变化")
                return
            active, status = self.authority.apply(result, self.opts.mode, fps)
            age = (end - frame.stamp) * 1e3
            step = 0.05
        else:
            age = 0.0
            status = "静态画面 · 仅观察" if src.kind == "image" else "离线回放 · 仅观察"
            if src.index == src.count:
                self.paused = True
                if src.kind != "image":
                    status = "回放结束"
            step = 1 / getattr(src, "rate", 20.0)
            if src.kind == "clip" and src.index < src.count:
                step = min(0.75, max(0.015, src.records[src.index][0] - frame.stamp))
        self.next_due = max(
            start + 0.001, self.next_due + step if abs(start - self.next_due) < 0.012 else start + step
        )
        self.state = replace(
            self.state,
            status=status,
            result=result,
            engaged=active,
            sdk_flags=sdk_flags,
            index=src.index,
            fps=fps,
            age_ms=age,
            paused=self.paused,
            captured=self.recorder.count if self.recorder else 0,
        )

    def run(self):
        try:
            self.pipeline = Pipeline()
            self.state = State(provider=self.pipeline.driver.provider, status="等待连接")
            while not self.quit.is_set():
                try:
                    if not self.source or (self.paused and not self.once):
                        self._message(*self.messages.get())
                        continue
                    try:
                        command = self.messages.get_nowait()
                    except queue.Empty:
                        delay = self.next_due - time.perf_counter()
                        if delay > 0.0:
                            # Python's Windows sleep uses a high-resolution timer.
                            # Queue.get(timeout) can add a full scheduler tick per frame.
                            time.sleep(min(delay, 0.010))
                        else:
                            self._step()
                    else:
                        self._message(*command)
                except Exception as exc:
                    self._close()
                    self.state = replace(self.state, failure=str(exc), status="已停止")
        except Exception as exc:
            self.state = State(status="启动失败", failure=str(exc))
        finally:
            if self.source or self.authority:
                self._close()
