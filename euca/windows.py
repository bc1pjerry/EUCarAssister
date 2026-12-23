"""Window ownership, Windows Graphics Capture, and the SCS shared memory ABI."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import struct
import time

import cv2
import numpy as np

from .assets import NATIVE

user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
pointer = c.c_void_p
u32 = c.c_uint32
HWND = wt.HWND
enum_proc = c.WINFUNCTYPE(wt.BOOL, HWND, wt.LPARAM)


def api(module, name, result, *args):
    fn = getattr(module, name)
    fn.argtypes, fn.restype = args, result
    return fn


enum_windows = api(user, "EnumWindows", wt.BOOL, enum_proc, wt.LPARAM)
visible = api(user, "IsWindowVisible", wt.BOOL, HWND)
minimized = api(user, "IsIconic", wt.BOOL, HWND)
foreground = api(user, "GetForegroundWindow", HWND)
pid_of = api(user, "GetWindowThreadProcessId", u32, HWND, c.POINTER(u32))
rect_of = api(user, "GetClientRect", wt.BOOL, HWND, c.POINTER(wt.RECT))
window_rect = api(user, "GetWindowRect", wt.BOOL, HWND, c.POINTER(wt.RECT))
point_of = api(user, "ClientToScreen", wt.BOOL, HWND, c.POINTER(wt.POINT))
open_proc = api(kernel, "OpenProcess", wt.HANDLE, u32, wt.BOOL, u32)
close_handle = api(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
query_path = api(
    kernel, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, u32, wt.LPWSTR, c.POINTER(u32)
)
open_filemap = api(kernel, "OpenFileMappingW", wt.HANDLE, u32, wt.BOOL, wt.LPCWSTR)
view_filemap = api(kernel, "MapViewOfFile", pointer, wt.HANDLE, u32, u32, u32, c.c_size_t)
unmap = api(kernel, "UnmapViewOfFile", wt.BOOL, pointer)


@lru_cache(maxsize=1)
def library():
    path = NATIVE / "euca_capture.dll"
    if not path.is_file():
        raise RuntimeError("缺少采集模块，请运行欧卡助手安装程序进行修复。")
    lib = c.WinDLL(str(path))
    api(lib, "open_capture", c.c_long, HWND, u32, c.POINTER(pointer))
    api(lib, "read_capture", c.c_int, pointer, pointer, c.c_size_t, pointer, pointer, pointer)
    api(lib, "close_capture", None, pointer)
    api(lib, "capture_hdr", c.c_int, pointer)
    api(lib, "snapshot", c.c_int, pointer, pointer)
    api(lib, "submit", c.c_int, pointer, pointer)
    return lib


def process_id(hwnd):
    pid = u32()
    pid_of(hwnd, c.byref(pid))
    return pid.value


def executable(pid):
    h = open_proc(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = c.create_unicode_buffer(32768)
        length = u32(len(buf))
        return Path(buf.value) if query_path(h, 0, buf, c.byref(length)) else None
    finally:
        close_handle(h)


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    path: Path

    def rect(self):
        rc, origin = wt.RECT(), wt.POINT()
        if not rect_of(self.hwnd, c.byref(rc)) or not point_of(self.hwnd, c.byref(origin)):
            return None
        return origin.x, origin.y, rc.right, rc.bottom

    def focused(self):
        return (
            foreground() == self.hwnd and process_id(self.hwnd) == self.pid and not minimized(self.hwnd)
        )


def game_windows():
    found = []

    @enum_proc
    def collect(hwnd, unused):
        if visible(hwnd):
            pid = process_id(hwnd)
            path = executable(pid)
            if (
                path
                and path.name.lower() == "eurotrucks2.exe"
                and path.parent.name.lower() == "win_x64"
            ):
                target = Target(hwnd, pid, path)
                rc = target.rect()
                if rc and rc[2] >= 640 and rc[3] >= 360:
                    found.append(target)
        return True

    enum_windows(collect, 0)
    return found


def find_game():
    windows = game_windows()
    if not windows:
        raise RuntimeError("未找到欧卡 2 驾驶窗口，请启动游戏并退出最小化。")
    if len(windows) != 1:
        raise RuntimeError("检测到多个游戏窗口，请只保留一个。")
    return windows[0]


class Capture:
    def __init__(self, target: Target):
        self.target = target
        self.lib = library()
        self.handle = pointer()
        self.pixels = np.empty(0, np.uint8)
        self.last = 0
        error = self.lib.open_capture(target.hwnd, target.pid, c.byref(self.handle))
        if error:
            raise RuntimeError(f"无法捕获游戏窗口 0x{error & 0xFFFFFFFF:08X}，请尝试无边框窗口")

        self.hdr = bool(self.lib.capture_hdr(self.handle))

    def close(self):
        if self.handle:
            self.lib.close_capture(self.handle)
            self.handle = None

    def read(self):
        w, h, stamp = c.c_int(), c.c_int(), c.c_int64()
        result = self.lib.read_capture(
            self.handle,
            self.pixels.ctypes.data,
            self.pixels.nbytes,
            c.byref(w),
            c.byref(h),
            c.byref(stamp),
        )
        if result < 0:
            raise RuntimeError(f"采集已中断 0x{result & 0xFFFFFFFF:08X}，请重新连接游戏")
        if result == 0 or result == 3:
            return None
        width, height = w.value, h.value
        if width * height > 8192 * 4320:
            raise RuntimeError("捕获分辨率过大")
        if result == 2:
            self.pixels = np.empty(width * height * 4, np.uint8)
            return None
        # WGC may time a frame for the next compositor vsync (slightly in the future).
        delivered = time.perf_counter()
        if stamp.value / 1e7 > delivered + 0.05:
            raise RuntimeError("画面时钟异常，已停止采集")
        timestamp = min(stamp.value / 1e7, delivered)
        if timestamp <= self.last:
            return None
        self.last = timestamp
        raw = self.pixels[: width * height * 4].reshape(height, width, 4)
        # Windowed WGC can include a title bar and narrow frame.
        rc = self.target.rect()
        if not rc or min(rc[2:]) <= 0:
            return None
        cw, ch = rc[2:]
        if 0 <= width - cw < 128 and 0 <= height - ch < 192:
            x = (width - cw) // 2
            y = max(0, height - ch - x)
            raw = raw[y : y + ch, x : x + cw]
        return cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR), timestamp


# Versioned layout, mirrored by native/session.h. QPC in microseconds.
FEEDBACK = struct.Struct("<4I2Q2I21fI")
REQUEST = struct.Struct("<2I2Q3fI")
PROTOCOL = 0x45554303
REQUIRED = sum(1 << i for i in (0, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14))
REASONS = (
    "等待启用",
    "手动解除",
    "游戏失焦",
    "游戏暂停",
    "玩家已接管",
    "控制建议已过期",
    "车辆状态不允许",
    "输入设备未激活",
    "遥测已中断",
    "视角已改变",
)


@dataclass(frozen=True)
class Truck:
    stamp: float
    flags: int
    token: int
    reason: int
    valid: int
    speed: float
    limit: float
    distance: float
    steering: float
    throttle: float
    brake: float
    effective: float
    wheel_l: float
    wheel_r: float
    yaw: float
    head: float
    cruise: float
    gear: float
    parking: float
    engine: float
    left: float
    right: float
    pitch: float
    sent_steer: float
    sent_throttle: float
    sent_brake: float

    @property
    def wheel(self):
        return (self.wheel_l + self.wheel_r) / 2

    @property
    def active(self):
        return bool(self.flags & 16)

    @property
    def ready(self):
        return self.flags & 15 == 15 and self.valid & REQUIRED == REQUIRED

    @property
    def stop_text(self):
        return REASONS[self.reason] if 0 <= self.reason < len(REASONS) else "控制已解除"

    def fresh(self, now):
        return 0 <= now - self.stamp < 0.12


class Bridge:
    def __init__(self, target: Target, *, writable=False):
        self.writable = writable
        self.access = 6 if writable else 4  # FILE_MAP_READ | optional FILE_MAP_WRITE
        self.target = target
        self.lib = library()
        self.ptr = None
        self.last_try = -1.0
        self.sent_token = 0
        self.data = c.create_string_buffer(FEEDBACK.size)

    def read(self):
        now = time.perf_counter()
        if not self.ptr:
            if now - self.last_try < 0.5:
                return None
            self.last_try = now
            mapping = open_filemap(self.access, False, f"Local\\EUCarAssister.v3.{self.target.pid}")
            if not mapping:
                return None
            try:
                self.ptr = view_filemap(mapping, self.access, 0, 0, FEEDBACK.size + REQUEST.size)
            finally:
                close_handle(mapping)
        if not self.ptr:
            return None
        for _ in range(3):
            if self.lib.snapshot(self.ptr, self.data):
                break
        else:
            return None
        _, version, pid, flags, stamp, token, reason, mask, *values = FEEDBACK.unpack(self.data)
        if version != PROTOCOL or pid != self.target.pid or not flags & 1:
            self.close()
            return None
        if not np.isfinite(values[:-1]).all():
            return None
        return Truck(stamp / 1e6, flags, token, reason, mask, *values[:-1])

    def send(self, token, stamp, mode, steer, throttle, brake):
        if not self.writable or not self.ptr or not token or not self.target.focused():
            self.release()
            return False
        packet = REQUEST.pack(0, mode, token, int(stamp * 1e6), steer, throttle, brake, 0)
        if not self.lib.submit(self.ptr, packet):
            self.release()
            return False
        self.sent_token = token
        return True

    def release(self, token=0):
        if self.writable and self.ptr and (token or self.sent_token):
            packet = REQUEST.pack(0, 0, token or self.sent_token, 0, 0, 0, 0, 0)
            self.lib.submit(self.ptr, packet)
        self.sent_token = 0

    def close(self):
        self.release()
        if self.ptr:
            unmap(self.ptr)
            self.ptr = None
