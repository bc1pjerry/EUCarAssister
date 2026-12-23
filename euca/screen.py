"""Cab-only D3D11 display channel, separate from the truck input session."""

from __future__ import annotations

import ctypes as c
from dataclasses import dataclass
import struct
import time

import numpy as np

from .windows import close_handle, open_filemap, unmap, view_filemap

VERSION = 0x45534701
WIDTH, HEIGHT = 768, 432
SMALL_W, SMALL_H, SLOTS = 192, 108, 48
STATS = struct.Struct("<16IQ2I48x")  # last_draw, held bindings, interrupted uploads
COMMAND = struct.Struct("<7I2Q16x")  # 60 bytes following the sequence counter
HEADER = struct.Struct("<8I2QI12x")
OFFSET = STATS.size + 64
TABLE = OFFSET + WIDTH * HEIGHT * 4
STRIDE = HEADER.size + SMALL_W * SMALL_H * 4
SIZE = TABLE + SLOTS * STRIDE
assert (OFFSET, COMMAND.size, HEADER.size) == (192, 60, 64)
if c.sizeof(c.c_void_p) != 8:
    raise RuntimeError("中控屏需要 Windows x64")


@dataclass(frozen=True)
class Screen:
    id: int
    width: int
    height: int
    format: int
    bind: int
    levels: int
    samples: int
    captured: int
    seen: int
    uses: int
    rgba: np.ndarray


class Link:
    """Own just the display command and the RGBA plane. No game-control commands."""

    def __init__(self, target):
        self.pid = target.pid
        self.ptr = None
        self.started = False
        name = f"Local\\EUCarAssister.Screen.v1.{self.pid}"
        handle = open_filemap(6, False, name)
        if not handle:
            raise OSError("未连接中控屏插件")
        try:
            self.ptr = view_filemap(handle, 6, 0, 0, SIZE)
        finally:
            close_handle(handle)
        if not self.ptr:
            raise OSError("无法连接中控屏插件")
        version, pid, _, ready = self.stats()[:4]
        if version != VERSION or pid != self.pid or ready != 1:
            self.close()
            raise OSError("中控屏插件版本不匹配或已断开")

    def stats(self):
        if not self.ptr:
            raise OSError("中控屏已断开")
        return STATS.unpack(c.string_at(self.ptr, STATS.size))

    def screens(self, max_age=2.5, *, gps_only=False, busy_ids=None):
        if not self.ptr:
            return []
        now = time.perf_counter_ns() // 1000
        result = []
        for i in range(SLOTS):
            addr = self.ptr + TABLE + i * STRIDE
            seq, *fields = HEADER.unpack(c.string_at(addr, HEADER.size))
            if not seq:
                continue
            if seq & 1:
                if busy_ids is not None:
                    busy_ids.add(fields[0])
                continue
            if gps_only and (fields[1:5] != [1024, 512, 29, 40] or fields[5] != 11):
                continue
            if not fields[7] or not 0 <= now - fields[7] < max_age * 1e6:
                continue
            data = c.string_at(addr + HEADER.size, STRIDE - HEADER.size)
            if c.c_uint32.from_address(addr).value != seq:
                if busy_ids is not None:
                    busy_ids.add(fields[0])
                continue
            rgba = np.frombuffer(data, np.uint8).reshape(SMALL_H, SMALL_W, 4)
            result.append(Screen(*fields, rgba))
        return result

    def _write(self, mode, preferred=0, targets=(), pixels=None, stamp=0):
        if not self.ptr:
            return
        if len(targets) > 4:
            raise ValueError("中控屏目标数量超限")
        dest = self.ptr + STATS.size
        ids = tuple(targets) + (0,) * (4 - len(targets))
        cmd = COMMAND.pack(mode, *ids, preferred, 0, time.perf_counter_ns() // 1000, stamp)
        seq = (c.c_uint32.from_address(dest).value + 2) & 0x7FFFFFFE or 2
        # One writer under the app lock. On x64 these aligned 32-bit stores
        # are atomic and ordered with respect to the intervening memcpy.
        marker = c.c_uint32.from_address(dest)
        marker.value = seq - 1
        c.memmove(dest + 4, cmd, len(cmd))
        if pixels is not None:
            c.memmove(self.ptr + OFFSET, pixels.ctypes.data, pixels.nbytes)
        marker.value = seq
        self.started = mode != 0

    def discover(self, preferred=0):
        self._write(1, preferred)

    def present(self, ids, rgba, stamp):
        if not ids or rgba.shape != (HEIGHT, WIDTH, 4) or rgba.dtype != np.uint8:
            raise ValueError("中控屏画面或目标无效")
        self._write(2, targets=ids, pixels=np.ascontiguousarray(rgba), stamp=int(stamp * 1e6))

    def stop(self):
        if self.started:
            self._write(0)

    def close(self):
        if self.ptr:
            self.stop()
            unmap(self.ptr)
            self.ptr = None
