"""Truck-fixed SR geometry. Coordinates are (right, forward) in game metres.

This is a local, read-only view of drivable road profiles and junction traffic
splines, not an observation of painted lines, obstacles or the player's route.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np

from .assets import ROOT
from .laneindex import game_key, read_lanes

RANGE = 240
_CELL = 128


@dataclass(frozen=True)
class Strip:
    left: np.ndarray
    right: np.ndarray
    dividers: tuple
    junction: bool = False


@dataclass(frozen=True)
class MapView:
    strips: tuple[Strip, ...]
    # Only a unique, direction-compatible lane can constrain the camera fit.
    center: np.ndarray | None = None
    width: float = 0.0
    junction: bool = False
    roadside: bool = False


def _spline(a, b, step):
    start, end = np.array(a[:2]), np.array(b[:2])
    delta = end - start
    length = math.hypot(*delta)
    u = np.linspace(0, 1, max(3, min(800, math.ceil(length / step))) + 1)[:, None]
    v = 1 - u
    ta = np.array([math.cos(a[2]), math.sin(a[2])])
    tb = np.array([math.cos(b[2]), math.sin(b[2])])
    line = start + u * u * (3 - 2 * u) * delta + length * u * v * (v * ta - u * tb)
    tangent = np.empty_like(line)
    tangent[1:-1] = line[2:] - line[:-2]
    tangent[0], tangent[-1] = ta, tb
    tangent /= np.maximum(1e-6, np.linalg.norm(tangent, axis=1)[:, None])
    return line, np.column_stack((-tangent[:, 1], tangent[:, 0]))


def _widths(layout):
    # Across a median the distance between lane centres is not a lane width.
    widths = []
    for i, (x, _) in enumerate(layout):
        nearby = [abs(x - y) for j, (y, _) in enumerate(layout)
                  if abs(j - i) == 1 and 2.45 <= abs(x - y) <= 5.2]
        widths.append(min(nearby, default=3.75))
    return widths


def _bands(line, normal, layout, widths):
    start = 0
    for i, (x, d) in enumerate(layout):
        if i + 1 < len(layout) and d == layout[i + 1][1] and layout[i + 1][0] - x <= 5.2:
            continue
        lo = layout[start][0] - widths[start] / 2
        hi = x + widths[i] / 2
        dividers = tuple(line + normal * ((layout[j][0] + layout[j+1][0]) / 2)
                         for j in range(start, i))
        yield Strip(line + normal * lo, line + normal * hi, dividers)
        start = i + 1


def _in_view(road, origin, matrix):
    left = (road.left - origin) @ matrix
    right = (road.right - origin) @ matrix
    # Clip before projection. A curve can turn back towards the cab.
    x, y = ((left + right) * 0.5).T
    ok = (y > -18) & (y < RANGE) & (abs(x) < 32 + np.maximum(y, 0) * .44)
    edges = np.flatnonzero(np.diff(np.r_[False, ok, False])).reshape(-1, 2)
    for a, b in edges:
        if b - a >= 2:
            yield Strip(left[a:b], right[a:b], tuple((q[a:b] - origin) @ matrix
                                                    for q in road.dividers), road.junction)


class LaneMap:
    """Spatial index plus a small local mesh cache, rebuilt only on a new connection."""

    @classmethod
    def open(cls, exe: Path, archive=ROOT / ".cache/europe.json.gz"):
        try:
            data = read_lanes(archive, game_key(exe.parents[2]))
            return cls(*data) if data else None
        except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError):
            return None

    def __init__(self, nodes, roads, templates, junctions):
        self.nodes = nodes
        self.roads = roads
        self.templates = templates
        self.junctions = junctions
        self.cache = {}
        self.grid = defaultdict(list)
        self.at_node = defaultdict(list)
        self.ports = []
        self.bounds = []
        for a, b, layout in roads:
            u, v = nodes[a], nodes[b]
            dx, dy = v[0] - u[0], v[1] - u[1]
            # Cubic Bezier control points bound the whole Hermite spline.
            length = math.hypot(dx, dy) / 3
            hull = [u, v, (u[0]+length*math.cos(u[2]), u[1]+length*math.sin(u[2])),
                    (v[0]-length*math.cos(v[2]), v[1]-length*math.sin(v[2]))]
            self._add((a, b), hull, max(abs(k[0]) for k in layout) + 6.5)
        for keys, _, _, _, _ in junctions:
            self._add(keys, [nodes[k] for k in keys], 32)

    def _add(self, keys, hull, pad):
        i = len(self.ports)
        self.ports.append(keys)
        for key in keys:
            self.at_node[key].append(i)
        xs = [n[0] for n in hull]
        ys = [n[1] for n in hull]
        x0, y0, x1, y1 = min(xs)-pad, min(ys)-pad, max(xs)+pad, max(ys)+pad
        self.bounds.append((x0, y0, x1, y1))
        if not 0 <= max(x1 - x0, y1 - y0) <= 6000:
            return
        for x in range(math.floor(x0 / _CELL), math.floor(x1 / _CELL)+1):
            for y in range(math.floor(y0 / _CELL), math.floor(y1 / _CELL)+1):
                self.grid[x, y].append(i)

    def _mesh(self, i):
        if i in self.cache:
            return self.cache[i]
        if i < len(self.roads):
            a, b, layout = self.roads[i]
            line, normal = _spline(self.nodes[a], self.nodes[b], 2.5)
            widths = _widths(layout)
            result = (line, normal, widths, tuple(_bands(line, normal, layout, widths)))
        else:
            keys, dx, dy, angle, template = self.junctions[i - len(self.roads)]
            c, s = math.cos(angle), math.sin(angle)
            matrix = np.array([[c, s], [-s, c]])
            parts, positions = [], []
            # Adjacent traffic curves in older UK prefabs can be 4.5 m
            # apart. Use the attached road spacing for the neutral bed.
            spacings = [w for k in keys for j in self.at_node[k] if j < len(self.roads)
                        for w in _widths(self.roads[j][2])]
            half = .5 * min(4.65, max(3.2, float(np.median(spacings)) if spacings else 3.75))
            for curve in self.templates[template]:
                a, b = curve[:3], curve[3:]
                if math.dist(a[:2], b[:2]) < .15:
                    continue
                line, normal = _spline(a, b, 2.0)
                line = line @ matrix + (dx, dy)
                normal = normal @ matrix
                positions.append(line)
                parts.append(Strip(line - normal * half, line + normal * half, (), True))
            result = (np.vstack(positions) if positions else None, None, (), tuple(parts))
        if len(self.cache) >= 64:
            del self.cache[next(iter(self.cache))]
        self.cache[i] = result
        return result

    def _match(self, i, pose, forward):
        line, normal, widths, _ = self._mesh(i)
        if line is None:
            return None
        if normal is None:
            distance = np.min(np.linalg.norm(line - pose, axis=1))
            if distance <= 5.5:
                return distance, None, False
            return None
        # Project to the finite spline. Never extend an endpoint into a junction.
        delta = np.diff(line, axis=0)
        t = np.sum((pose-line[:-1])*delta, axis=1) / np.maximum(1e-8, np.sum(delta*delta, axis=1))
        foot = line[:-1] + np.clip(t, 0, 1)[:, None] * delta
        j = np.argmin(np.sum((foot-pose)**2, axis=1))
        direction = delta[j] / max(1e-6, np.linalg.norm(delta[j]))
        offset = pose-foot[j]
        alignment = direction @ forward
        if abs(offset @ direction) > .7:
            return None
        lateral = direction[0]*offset[1] - direction[1]*offset[0]
        layout = self.roads[i][2]
        candidates = sorted((abs(x-lateral), n) for n, (x, _) in enumerate(layout))
        distance, lane = candidates[0]
        # A crossed centre line does not remove the road. The opposite
        # carriageway can identify pavement, never a forward lane or route.
        if distance > widths[lane] * .5 + .1:
            # On a verge we can still show a unique parallel road beside the
            # truck. Never snap the truck onto it, or bridge a central median.
            outside = lateral < layout[0][0] or lateral > layout[-1][0]
            if (outside and abs(alignment) >= .965
                    and distance - widths[lane] * .5 <= min(widths[lane], 3.5)):
                return distance, None, True
            return None
        if (distance > widths[lane] * .44 or alignment * layout[lane][1] < .94
                or (len(candidates) > 1 and candidates[1][0] - distance < .55)):
            lane = None
        return distance, lane, False

    def _corridor(self, i, lane, origin, matrix):
        """Join consecutive strips only when there is exactly one unchanged continuation."""
        def profile(road, way):
            return [(side * way, d * way) for side, d in self.roads[road][2][::way]]

        line, normal, widths, _ = self._mesh(i)
        side, way = self.roads[i][2][lane]
        width = widths[lane]
        layout = profile(i, way)
        index = lane if way == 1 else len(layout) - 1 - lane
        path = [(line + normal * side)[::way]]
        seen = {i}
        while len(seen) < 16 and np.linalg.norm(path[-1][-1] - origin) < RANGE:
            port = self.ports[i][1 if way == 1 else 0]
            others = [j for j in self.at_node[port] if j != i]
            if len(others) != 1 or others[0] in seen or others[0] >= len(self.roads):
                break
            i = others[0]
            seen.add(i)
            way = 1 if self.ports[i][0] == port else -1
            following = profile(i, way)
            if len(following) != len(layout) or any(
                    abs(a - b) > .25 or d != e for (a, d), (b, e) in zip(layout, following)):
                break
            line, normal, _, _ = self._mesh(i)
            offset = following[index][0]
            part = (line + normal * (way * offset))[::way]
            prev = path[-1]
            if (np.linalg.norm(prev[-1] - part[0]) > .35
                    or (prev[-1] - prev[-2]) @ (part[1] - part[0]) <= 0):
                break
            path.append(part[1:])
        return (np.vstack(path) - origin) @ matrix, width

    def view(self, x, z, yaw):
        """Only the SDK world placement is used here, never the head offset."""
        if not (abs(x) <= 1e7 and abs(z) <= 1e7 and math.isfinite(yaw)):
            return None
        origin = np.array([x, z])
        c, s = math.cos(yaw), math.sin(yaw)
        matrix = np.array([[c, s], [s, -c]])
        found, nearby = [], []
        for i in self.grid.get((math.floor(x / _CELL), math.floor(z / _CELL)), ()):
            x0, y0, x1, y1 = self.bounds[i]
            if not (x0 <= x <= x1 and y0 <= z <= y1):
                continue
            hit = self._match(i, origin, matrix[:, 1])
            if hit is not None:
                (nearby if hit[2] else found).append((hit[0], i, hit[1]))
        roadside = not found
        if roadside:
            found = nearby
        if not found:
            return None
        found.sort()
        nearest, start, lane = found[0]
        for dist, other, _ in found[1:]:
            # No SDK elevation here. Never guess a level or parallel carriageway.
            if (roadside or dist - nearest < 2) and not set(self.ports[start]).intersection(self.ports[other]):
                return None
        center = None
        width = 0.
        if lane is not None:
            center, width = self._corridor(start, lane, origin, matrix)
        strips = []
        # Include only connected pavement, not a nearby highway across a wall.
        pending, seen = deque([start]), {start}
        while pending and len(strips) < 320:
            i = pending.popleft()
            for road in self._mesh(i)[3]:
                strips.extend(_in_view(road, origin, matrix))
            for k in self.ports[i]:
                node = self.nodes[k]
                dx, dy = node[0] - x, node[1] - z
                if not -25 < dx*s - dy*c < RANGE+15 or abs(dx*c + dy*s) > 140:
                    continue
                for j in self.at_node[k]:
                    if j not in seen and len(seen) < 32:
                        pending.append(j)
                        seen.add(j)
        if not strips:
            return None
        return MapView(tuple(strips), center, width, start >= len(self.roads), roadside)
