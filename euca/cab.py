"""Recognise a specific stock GPS layout before replacing its map, never its gauges."""

from __future__ import annotations

import time

import cv2
import numpy as np

from .cabview import render_display
from .screen import HEIGHT, WIDTH, Link


def gps_layout(tile):
    # The MAN display and its instrument panel have the same D3D descriptor.
    # Require both the map's player arrow and the separate dark side panel.
    if (tile.width, tile.height, tile.format, tile.bind, tile.levels) != (1024, 512, 29, 40, 11):
        return False
    image = tile.rgba[::-1, :, :3]
    r, g, b = cv2.split(image[47:61, 56:71])
    arrow = (b > 177) & (g > 99) & (r < 98) & (b.astype(int) - g > 24)
    if np.count_nonzero(arrow) < 4:
        return False
    panel = image[:, 132:].max(axis=2)
    if np.mean(panel < 78) < 0.90 or np.mean(panel < 8) > 0.60:
        return False
    base = image[::2, :124:2].astype(np.int16)
    median = np.median(base, axis=(0, 1))
    flat = np.max(np.abs(base - median), axis=2) <= 6
    return bool(flat.mean() > 0.30 and median[2] - median[0] > 8)


def advisor_visible(data):
    # A route can end with the advisor still open. Look for its independent
    # cyan player arrow as well as the route recognised by the normal pipeline.
    if data.road.route.trace:
        return True
    h, w = data.image.shape[:2]
    roi = data.image[int(h * .80):int(h * .92), int(w * .86):int(w * .95)]
    mask = cv2.inRange(roi, (160, 126, 0), (255, 255, 122))
    return cv2.countNonZero(mask) >= max(10, mask.size // 450)


def compose(result, tile, compact=False):
    # GPS occupies 127 / 192 of the MAN infotainment surface. UVs have the
    # vertical axis reversed, and the visible map stretches to a wide screen.
    canvas = render_display(result, compact)
    cut = WIDTH * 127 // 192
    out = np.empty_like(canvas)
    out[:, :cut] = cv2.resize(canvas, (cut, HEIGHT), interpolation=cv2.INTER_AREA)[::-1]
    out[:, cut:] = cv2.resize(tile.rgba[:, 127:], (WIDTH - cut, HEIGHT), interpolation=cv2.INTER_LINEAR)
    return out


class Cab:
    def __init__(self):
        self.link = None
        self.gps_sample = None
        self.retry = self.last = self.compact_until = 0.0
        self.id = self.hits = self.stamp = 0
        self.message = ""

    def release(self):
        self.gps_sample = None
        if self.link:
            self.link.stop()
        self.id = self.hits = self.stamp = 0
        self.last = 0.0

    def close(self):
        self.release()
        if self.link:
            self.link.close()
        self.link = None
        self.retry = 0.0
        self.message = ""

    def sync(self, state, enabled):
        self.message = ""
        if not enabled or state.kind != "live" or not state.target:
            if self.link:
                self.close()
            return False
        now = time.perf_counter()
        d = state.result
        if self.link and self.link.pid != state.target.pid:
            self.close()
        if not self.link and now >= self.retry:
            self.retry = now + 1.0
            try:
                self.link = Link(state.target)
            except OSError:
                pass
        if not self.link:
            self.message = "未连接中控屏插件"
            return False
        stats = self.link.stats()
        if not stats[3]:
            self.close()
            self.message = "中控屏已断开"
            return False
        if not (
            stats[2] and state.target.focused() and d
            and (state.sdk_flags & 4 or (not state.sdk_flags and d.truck is None))
            and d.fresh(now) and not state.engaged
            and (not d.road.exterior or d.scene.map_view is not None) and not (d.truck and d.truck.active)
        ):
            self.release()
            self.message = "中控屏待机"
            return False
        if not d.truck:
            # Don't refresh the display lease on an unpaired sample. Keep the
            # verified identity across a short gap, never the stale pixels.
            if now - self.last >= 0.25:
                self.release()
            self.message = "等待同步遥测"
            return False
        if self.last != d.stamp:
            self.last = d.stamp
            self._update(d, now)
        if self.hits < 2:
            self.message = "等待匹配 MAN 中控导航"
            return False
        drawn = stats[11] == self.id and 0 <= now - stats[16] / 1e6 < 0.28
        self.message = "车载 SR 已显示" if drawn else "中控屏等待刷新"
        return drawn

    def _update(self, data, now):
        self.gps_sample = None
        busy = set()
        tiles = self.link.screens(1.9, gps_only=True, busy_ids=busy)
        matches = [
            tile for tile in tiles
            if -0.02 <= now - tile.seen / 1e6 < 0.24 and gps_layout(tile)
        ]
        # Updating the thumbnail is not evidence that the GPS went away.
        # Retry on the next UI tick without sending a frame or a heartbeat.
        if not matches and self.id in busy and 0 <= now - self.stamp / 1e6 < 0.5:
            self.last = 0.0
            return
        if len(matches) != 1:
            self.id = self.hits = self.stamp = 0
            self.link.discover()
            return
        tile = matches[0]
        if self.id != tile.id:
            self.id = tile.id
            self.stamp = self.hits = 0
        if self.stamp != tile.captured:
            self.hits = min(2, self.hits + 1)
            self.stamp = tile.captured
        if self.hits >= 2:
            if advisor_visible(data):
                self.compact_until = now + 1.6
            rgba = compose(data, tile, now < self.compact_until)
            self.link.present((self.id,), rgba, data.stamp)
            # Expose only the already verified original thumbnail to the local reader.
            self.gps_sample = self.link.pid, data.stamp, tile
        else:
            self.link.discover(self.id)
