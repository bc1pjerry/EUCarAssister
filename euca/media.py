"""Local-only frame sources. Only live WGC sources can be paired with a Bridge."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import queue
import shutil
import threading
import time

import cv2
import numpy as np

from .windows import Capture, Truck, api, find_game, kernel, wt

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_TYPES = {".mp4", ".avi", ".mkv", ".mov", ".m4v"}
SESSION_FILE = "frames.jsonl"
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "protocol_whitelist;file"
drive_type = api(kernel, "GetDriveTypeW", wt.UINT, wt.LPCWSTR)


def local(path: Path) -> Path:
    """Reject UNC paths, mapped shares and links leading off a local volume."""

    def check(p):
        if not p.drive.endswith(":") or drive_type(p.anchor) not in (2, 3, 5, 6):
            raise OSError("画面和录制文件仅支持本地磁盘")

    absolute = path.absolute()
    check(absolute)
    resolved = absolute.resolve()
    check(resolved)
    return resolved


@dataclass
class Frame:
    pixels: np.ndarray
    stamp: float
    truck: Truck | None = None


def picture(path: Path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100 * 1024**2:
        raise ValueError("图片过大或不存在")
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.shape[0] < 180 or image.shape[1] < 320:
        raise ValueError("画面无效，至少需要 320 × 180")
    return image


class Live:
    kind = "live"
    name = "欧卡 2"
    count = 0
    index = 0

    def __init__(self):
        self.target = find_game()
        self.capture = Capture(self.target)

    def next(self):
        # Recheck ownership if the game exits, even if WGC retains the last surface.
        captured = self.capture.read()
        if captured is not None:
            self.index += 1
            return Frame(*captured)

    def close(self):
        self.capture.close()


def parse_truck(obj):
    if not isinstance(obj, dict):
        return None
    try:
        truck = Truck(**obj)
        if not all(type(v) in (float, int) and math.isfinite(v) for v in obj.values()) or not all(
            type(v) is int for v in (truck.flags, truck.token, truck.reason, truck.valid)
        ):
            return None
        return truck
    except (ValueError, TypeError, OverflowError):
        return None


class Playback:
    kind = "video"

    def __init__(self, path: Path):
        path = local(path)
        if path.is_dir():
            path = local(path / SESSION_FILE)
        self.path = path
        self.name = path.name
        self.index = 0
        self.reader = None
        self.records = []
        self.still = None
        if not path.is_file():
            raise ValueError("找不到回放文件")
        if path.name == SESSION_FILE:
            self.name = path.parent.name
            self.kind = "clip"
            if path.stat().st_size > 64 * 1024**2:
                raise ValueError("记录索引超出限制")
            with path.open(encoding="utf-8") as f:
                for line in f:
                    row = json.loads(line)
                    t = float(row["t"])
                    if not math.isfinite(t) or t < 0 or self.records and self.records[-1][0] >= t:
                        raise ValueError("回放时间戳异常")
                    self.records.append((t, parse_truck(row.get("truck"))))
            self.count = len(self.records)
            if not self.count:
                raise ValueError("回放文件没有画面")
        elif path.suffix.lower() in IMAGE_TYPES:
            self.kind = "image"
            self.count = 1
            self.still = picture(path)
        elif path.suffix.lower() in VIDEO_TYPES:
            self.reader = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
            self.fps = self.reader.get(cv2.CAP_PROP_FPS)
            if not self.reader.isOpened() or not 1 <= self.fps <= 300:
                self.close()
                raise ValueError("无法播放此视频，请换用 MP4、AVI 或 MKV")
            self.rate = min(20.0, self.fps)
            self.count = max(1, int(self.reader.get(cv2.CAP_PROP_FRAME_COUNT) * self.rate / self.fps))
            self.frame_index = 0
        else:
            raise ValueError("请选择截图、视频或 frames.jsonl")

    def seek(self, index: int):
        self.index = max(0, min(int(index), self.count - 1))
        if self.reader is not None:
            self.frame_index = int(self.index * self.fps / self.rate)
            self.reader.set(cv2.CAP_PROP_POS_FRAMES, self.frame_index)

    def next(self):
        if self.index >= self.count:
            return None
        n = self.index
        self.index += 1
        if self.kind == "image":
            return Frame(self.still, 0.0)
        if self.kind == "clip":
            stamp, truck = self.records[n]
            return Frame(picture(self.path.parent / f"{n:06d}.jpg"), stamp, truck)
        dest = int(n * self.fps / self.rate)
        while self.frame_index < dest:
            if not self.reader.grab():
                return None
            self.frame_index += 1
        ok, image = self.reader.read()
        self.frame_index += 1
        if ok:
            return Frame(image, dest / self.fps)
        return None

    def close(self):
        if self.reader is not None:
            self.reader.release()


class Recorder:
    """JPEGs and timestamps remain seekable after an interrupted recording."""

    def __init__(self, parent: Path):
        self.directory = local(parent) / time.strftime("ETS2_%Y%m%d_%H%M%S")
        self.directory.mkdir(parents=True, exist_ok=False)
        self.q = queue.Queue(8)
        self.error = ""
        self.count = self.missed = 0
        self.start = None
        self.thread = threading.Thread(target=self._write, daemon=True, name="Local recorder")
        self.thread.start()

    def push(self, frame: Frame):
        if self.start is None:
            self.start = frame.stamp
        if frame.stamp - self.start > 600.0:
            self.error = "已达到单次录制 10 分钟上限"
            return
        try:
            self.q.put_nowait(frame)
        except queue.Full:
            self.missed += 1

    def _write(self):
        try:
            with (self.directory / SESSION_FILE).open("x", encoding="utf-8") as log:
                while (frame := self.q.get()) is not None:
                    if self.count % 100 == 0 and shutil.disk_usage(self.directory).free < 2 * 1024**3:
                        raise RuntimeError("剩余磁盘空间不足 2 GB")
                    ok, buf = cv2.imencode(".jpg", frame.pixels, [cv2.IMWRITE_JPEG_QUALITY, 91])
                    if not ok:
                        raise RuntimeError("画面编码失败")
                    buf.tofile(self.directory / f"{self.count:06d}.jpg")
                    data = {"t": round(frame.stamp - self.start, 6), "truck": None}
                    if frame.truck:
                        data["truck"] = asdict(frame.truck)
                        data["truck"]["token"] = 0
                    log.write(json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n")
                    if self.count % 20 == 0:
                        log.flush()
                    self.count += 1
        except Exception as e:
            self.error = str(e)

    def close(self):
        while self.thread.is_alive():
            try:
                self.q.put(None, timeout=0.1)
                break
            except queue.Full:
                continue
        self.thread.join()
