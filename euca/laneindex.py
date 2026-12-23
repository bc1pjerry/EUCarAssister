"""Private, local-only SR lane geometry. The phone atlas keeps its own coarse centre lines."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
import struct
import zlib

if __package__:
    from .navindex import _digest, lane_path, load_index
else:
    from navindex import _digest, lane_path, load_index

_HEADER = struct.Struct("<8s32s32s32s")
_MAGIC = b"EGSLANE1"
_LIMIT = 32 * 1024 * 1024


def game_key(game):
    """Bind the measurements to this specific set of game and DLC archives."""
    items = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(game.glob("*.scs"))]
    if not {"base.scs", "def.scs", "base_map.scs"}.issubset(p[0] for p in items):
        raise ValueError("缺少游戏地图文件")
    return hashlib.sha256(repr(items).encode()).digest()


def write_lanes(archive, data, key):
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    payload = zlib.compress(raw, 4)
    if len(payload) > _LIMIT or len(raw) > 3 * _LIMIT or len(key) != 32:
        raise ValueError("本机车道路网超出支持范围")
    with lane_path(archive).open("xb") as stream:
        stream.write(_HEADER.pack(_MAGIC, _digest(archive), key, hashlib.sha256(payload).digest()))
        stream.write(payload)


def read_lanes(archive, key, *, check_only=False):
    """Reject stale, truncated and mismatched snapshots before decoding anything."""
    path = lane_path(archive)
    try:
        if any(p.is_symlink() or not p.is_file() or p.stat().st_size > _LIMIT + _HEADER.size
               for p in (path, archive)):
            return None
        with path.open("rb") as stream:
            magic, atlas, game, expected = _HEADER.unpack(stream.read(_HEADER.size))
            if magic != _MAGIC or key != game or atlas != _digest(archive):
                return None
            payload = stream.read(_LIMIT + 1)
        if len(payload) > _LIMIT or hashlib.sha256(payload).digest() != expected:
            return None
        if check_only:
            return True
        stream = zlib.decompressobj()
        raw = stream.decompress(payload, 3 * _LIMIT + 1)
        if not stream.eof or stream.unused_data or len(raw) > 3 * _LIMIT:
            return None
        return json.loads(raw)
    except (OSError, ValueError, struct.error, zlib.error, RecursionError):
        return None


def add_lane_index(staged, installed, key):
    """Upgrade a matching phone atlas without replacing its files or invalidating its revision."""
    target = lane_path(installed)
    if (target.exists() or target.is_symlink() or not installed.is_file() or installed.is_symlink()
            or installed.stat().st_size != staged.stat().st_size or installed.stat().st_size > _LIMIT):
        return False
    # gzip stores its creation time at bytes 4..7. Every other byte and
    # every UID in the paired node index must be identical.
    a, b = installed.read_bytes(), staged.read_bytes()
    if a[:4] != b[:4] or a[8:] != b[8:] or not a.startswith(b"\x1f\x8b"):
        return False
    ids = load_index(staged)
    if not ids or ids != load_index(installed) or not read_lanes(staged, key, check_only=True):
        return False
    source = lane_path(staged)
    with source.open("r+b") as f:
        magic, _, version, payload = _HEADER.unpack(f.read(_HEADER.size))
        f.seek(0)
        f.write(_HEADER.pack(magic, hashlib.sha256(a).digest(), version, payload))
    source.rename(target)
    return True


def _point(point):
    return [round(point["x"], 3), round(point["y"], 3), round(point["rotation"], 6)]


def _junctions(read, nodes, ids):
    descriptions = {d["token"]: d for d in read("prefabDescriptions") if d["navCurves"]}
    anchors = defaultdict(list)
    patterns, indices, junctions = [], {}, []
    for obj in read("prefabs"):
        d = descriptions.get(obj["token"])
        origin, keys = obj["originNodeIndex"], obj["nodeUids"]
        if not d or len(keys) != len(d["nodes"]) or not 0 <= origin < len(keys):
            continue
        keys = keys[-origin:] + keys[:-origin]
        ports = [ids[k] for k in keys if k in ids]
        if len(ports) < 2 or not all(k in nodes for k in keys):
            continue
        start, local = nodes[keys[origin]], d["nodes"][origin]
        angle = start["rotation"] - local["rotation"]
        c, s = math.cos(angle), math.sin(angle)
        x = start["x"] - c * local["x"] + s * local["y"]
        y = start["y"] - s * local["x"] - c * local["y"]

        def offset(k, point):
            return (x + c * point["x"] - s * point["y"] - nodes[k]["x"],
                    y + s * point["x"] + c * point["y"] - nodes[k]["y"])

        if any(math.hypot(*offset(k, p)) > 0.35 for k, p in zip(keys, d["nodes"])):
            continue
        curves = d["navCurves"]
        if obj["token"] not in indices:
            indices[obj["token"]] = len(patterns)
            patterns.append([_point(q["start"]) + _point(q["end"]) for q in curves])
        junctions.append([ports, round(x, 3), round(y, 3), round(angle, 6), indices[obj["token"]]])
        for k, port in zip(keys, d["nodes"]):
            if k not in ids:
                continue
            # Use traffic splines at the physical connection, not GPS waypoints.
            for lane, end in (("inputLanes", "start"), ("outputLanes", "end")):
                for edge in port[lane]:
                    pose = curves[edge][end]
                    dx, dy = offset(k, pose)
                    anchors[k].append((dx, dy, pose["rotation"] + angle))
    return anchors, patterns, junctions


def _profile(anchors, heading, count):
    """Lateral position in metres and travel direction relative to the road spline."""
    layout = []
    c, s = math.cos(heading), math.sin(heading)
    for x, y, angle in anchors:
        direction = math.cos(angle - heading)
        if abs(direction) < 0.95 or abs(x * c + y * s) > 0.8:
            return None
        layout.append((round(y * c - x * s, 2), 1 if direction > 0 else -1))
    layout.sort()
    if len(layout) != count or any(abs(dx) > 40 for dx, _ in layout):
        return None
    for (a, u), (b, v) in zip(layout, layout[1:]):
        if b - a < 2.45 or (u == v and b - a > 5.8):
            return None
    return tuple(layout)


def _reverse(layout):
    return tuple((-x, -d) for x, d in reversed(layout))


def compile_lanes(nodes, ids, links, read):
    """Propagate a measured profile only along a unique, unchanged road section."""
    anchors, patterns, junctions = _junctions(read, nodes, ids)
    looks = {look["token"]: look for look in read("roadLooks")}
    incident = defaultdict(list)
    items = []
    for r in read("roads"):
        a, b, key = r["startNodeUid"], r["endNodeUid"], r["roadLookToken"]
        i, j = ids.get(a), ids.get(b)
        if (i is None or j is None or i == j or key not in looks
                or ((i, j) not in links and (j, i) not in links)):
            continue
        for k in (a, b):
            incident[k].append(len(items))
        items.append((a, b, key))

    roads = []
    seen = set()
    for number, (_, _, key) in enumerate(items):
        if number in seen:
            continue
        look = looks[key]
        left, right = look["lanesLeft"], look["lanesRight"]
        count = len(left) + len(right)
        if not 1 <= count <= 12 or not all(".road." in t for t in left + right):
            continue
        chain, evidence, pending = {}, [], [(number, 1)]
        consistent = True
        while pending:
            idx, sign = pending.pop()
            if idx in chain:
                consistent &= chain[idx] == sign
                continue
            seen.add(idx)
            chain[idx] = sign
            a, b, _ = items[idx]
            for k in (a, b):
                if k in anchors:
                    profile = _profile(anchors[k], nodes[k]["rotation"], count)
                    if not profile:
                        consistent = False
                    else:
                        evidence.append(profile if sign == 1 else _reverse(profile))
                elif len(incident[k]) == 2:
                    other = next(index for index in incident[k] if index != idx)
                    if items[other][2] == key:
                        reverse = (items[other][0] == k) == (a == k)
                        pending.append((other, -sign if reverse else sign))
        if not consistent or not evidence:
            continue
        layout = evidence[0]
        forward = sum(d > 0 for _, d in layout)
        if sorted((forward, count - forward)) != sorted((len(left), len(right))):
            continue
        if any(v != d or abs(x - y) > 0.25 for candidate in evidence[1:]
               for (x, d), (y, v) in zip(layout, candidate)):
            continue
        for idx, sign in chain.items():
            a, b, _ = items[idx]
            profile = layout if sign == 1 else _reverse(layout)
            if any(((ids[a], ids[b]) if d > 0 else (ids[b], ids[a])) not in links for _, d in profile):
                continue
            roads.append([ids[a], ids[b], profile])

    points = [_point(nodes[uid]) + [round(nodes[uid]["z"], 2)] for uid in ids]
    if not roads or not junctions:
        raise ValueError("本机地图缺少可验证的车道连接")
    return [points, roads, patterns, junctions]
