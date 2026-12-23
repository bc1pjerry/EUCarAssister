"""Temporal vision and policy inference using the pinned comma.ai ONNX interfaces."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

import cv2
import numpy as np
import onnxruntime as ort

from .assets import MODELS, ensure_models

# Grids in openpilot selfdrive/modeld/constants.py, revision in assets.py
TIMES = np.linspace(0, 1, 33) ** 2 * 10
DISTANCES = np.linspace(0, 1, 33) ** 2 * 192
VIEWPORTS = ((910.0, 47.6), (455.0, 151.8))


@dataclass(frozen=True)
class Camera:
    hfov: float = 74.0
    horizon: float = 0.355
    center: float = 0.50
    height: float = 1.95
    # Driver's eyes offset toward the left side of the truck in metres.
    offset: float = 0.45

    def focal(self, width: int) -> float:
        return width * 0.5 / math.tan(math.radians(self.hfov * 0.5))

    def project(self, width, height, x, y, z=0.0):
        """Model coordinates have x forward, y right and z down from the road plane. Return source image pixels."""
        scale = self.focal(width) / np.maximum(x, 0.25)
        return np.stack(
            (width * self.center + y * scale, height * self.horizon + (self.height + z) * scale),
            axis=-1,
        )

    def crop(self, frame: np.ndarray, view: tuple[float, float]):
        h, w = frame.shape[:2]
        focal, mid = view
        factor = self.focal(w) / focal
        transform = np.array(
            [[factor, 0, w * self.center - 256 * factor], [0, factor, h * self.horizon - mid * factor]],
            np.float32,
        )
        return cv2.warpAffine(
            frame,
            transform,
            (512, 256),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_CONSTANT,
        )


@dataclass(frozen=True)
class Prediction:
    path: np.ndarray
    path_std: np.ndarray
    lanes: np.ndarray
    probabilities: np.ndarray
    edges: np.ndarray
    leads: np.ndarray
    lead_std: np.ndarray
    lead_prob: np.ndarray
    motion: np.ndarray
    road: np.ndarray
    intent: np.ndarray
    history_s: float
    # Per-boundary lateral uncertainty at DISTANCES, for the SR renderer only.
    lane_std: np.ndarray | None = None

    @property
    def confidence(self):
        return float(min(self.probabilities[1:3]))

    def lane(self, i, distance):
        return float(np.interp(distance, DISTANCES, self.lanes[i, :, 0]))


def probabilities(logits):
    return 1.0 / (1.0 + np.exp(np.clip(-logits, -30, 30)))


def deviation(log_std):
    return np.exp(np.clip(log_std, -25, 11))


def parse(vision: np.ndarray, policy: np.ndarray, seconds: float) -> Prediction:
    if vision.shape != (1576,) or policy.shape != (1000,):
        raise ValueError("模型输出形状与固定版本不符")
    if not np.isfinite(vision).all() or not np.isfinite(policy).all():
        raise ValueError("模型返回无效数值")
    # This model packs *all* means, then *all* log standard deviations.
    plan = policy[:990].reshape(2, 33, 15)
    lead = vision[917:1061].reshape(2, 3, 6, 4)
    lanes = vision[117:645].reshape(2, 4, 33, 2)
    edge = vision[653:917].reshape(2, 2, 33, 2)
    scores = policy[990:998]
    intent = np.exp(scores - scores.max())
    return Prediction(
        plan[0],
        deviation(plan[1]),
        lanes[0],
        probabilities(vision[646:653:2]),
        edge[0],
        lead[0],
        deviation(lead[1]),
        probabilities(vision[1061:1064]),
        vision[87:93],
        vision[105:111],
        intent / intent.sum(),
        seconds,
        deviation(lanes[1, :, :, 0]),
    )


def planes(bgr):
    """One model camera frame in 4 luma + 2 chroma channels."""
    raw = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
    lum = raw[:256].reshape(128, 2, 256, 2).transpose(3, 1, 0, 2)
    return np.concatenate((lum.reshape(4, 128, 256), raw[256:].reshape(2, 128, 256)))


def _open(name: str, gpu: bool):
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2 if gpu else 4
    opts.inter_op_num_threads = 1
    opts.enable_mem_pattern = not gpu
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    providers = ["CPUExecutionProvider"]
    if gpu and "DmlExecutionProvider" in ort.get_available_providers():
        providers.insert(0, "DmlExecutionProvider")
    return ort.InferenceSession(str(MODELS / name), sess_options=opts, providers=providers)


class DriverModel:
    def __init__(self, gpu=True):
        ensure_models()
        self.encoder = _open("driving_vision.onnx", gpu)
        self.policy = _open("driving_policy.onnx", False)
        self.provider = (
            "DirectML" if self.encoder.get_providers()[0] == "DmlExecutionProvider" else "CPU"
        )
        self.reset()

    def reset(self):
        self.images = deque(maxlen=5)
        self.features = np.zeros((97, 512), np.float32)
        self.requests = np.zeros((100, 8), np.float16)
        self.last_intent = 0
        self.last_time = None
        self.source = None
        self.frames = 0

    def step(self, frame, camera: Camera, stamp: float, left_traffic=False, intent=0):
        """Supply 20 Hz frames. Reset temporal state on gaps, seeks or new camera geometry."""
        key = (frame.shape, camera, left_traffic)
        if self.last_time is not None and (
            not 0 < stamp - self.last_time <= 0.15 or self.source != key
        ):
            self.reset()
        self.source = key
        self.last_time = stamp
        pair = [planes(camera.crop(frame, view)) for view in VIEWPORTS]
        self.images.append(pair)
        inputs = {
            key: np.concatenate((self.images[0][i], pair[i]))[None]
            for i, key in enumerate(("img", "big_img"))
        }
        vision = self.encoder.run(None, inputs)[0].astype(np.float32).ravel()
        if not np.isfinite(vision).all():
            self.reset()
            raise ValueError("视觉网络输出异常")
        self.features[:-1] = self.features[1:]
        self.features[-1] = vision[1064:]
        self.requests[:-1] = self.requests[1:]
        self.requests[-1].fill(0)
        if intent != self.last_intent and intent in (3, 4):
            self.requests[-1, intent] = 1
        self.last_intent = intent
        policy = (
            self.policy.run(
                None,
                {
                    "features_buffer": self.features[None, ::4].astype(np.float16),
                    "traffic_convention": np.array([[not left_traffic, left_traffic]], np.float16),
                    "desire_pulse": self.requests.reshape(1, 25, 4, 8).max(2),
                },
            )[0]
            .astype(np.float32)
            .ravel()
        )
        self.frames += 1
        return parse(vision, policy, min((self.frames - 1) * 0.05, 4.8))
