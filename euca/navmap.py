"""Build the private mobile atlas from the local ETS2 parser and routing graph."""
from collections import defaultdict
import gzip
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".cache"


def xy(node):
    return [round(node["x"], 2), round(node["y"], 2)]


def lane_exits(desc):
    """Travel left to right, independent of the country's traffic side."""
    curves = desc["navCurves"]
    exits = {edge: i for i, n in enumerate(desc["nodes"]) for edge in n["outputLanes"]}
    for origin, entrance in enumerate(desc["nodes"]):
        if not entrance["inputLanes"]:
            continue
        yaw = entrance["rotation"]
        offsets = []
        for lane in entrance["inputLanes"]:
            start = curves[lane]["start"]
            across = ((start["y"] - entrance["y"]) * math.cos(yaw)
                      - (start["x"] - entrance["x"]) * math.sin(yaw))
            offsets.append((across, lane))
        offsets.sort()
        # Suppress detailed lane hints when entrance centres overlap or are incomplete.
        ordered = all(b[0] - a[0] > 1 for a, b in zip(offsets, offsets[1:]))
        choices = defaultdict(int)
        for index, (_, lane) in enumerate(offsets):
            pending = [lane]
            visited = set()
            found = False
            while pending:
                edge = pending.pop()
                if edge in visited:
                    continue
                visited.add(edge)
                if edge in exits:
                    found = True
                    choices[exits[edge]] |= 1 << index
                else:
                    pending.extend(curves[edge]["nextLines"])
            ordered &= found
        for dest, mask in choices.items():
            end_yaw = desc["nodes"][dest]["rotation"] + math.pi
            turn = round(math.degrees(math.remainder(end_yaw - yaw, math.tau)))
            yield origin, dest, turn, len(offsets) if ordered else 0, mask


def details(nodes, ids, links, read):
    looks = {r["token"]: r for r in read("roadLooks")}
    roads = []
    counts = {}
    for road in read("roads"):
        a, b = ids.get(road["startNodeUid"]), ids.get(road["endNodeUid"])
        if a is None or b is None or ((a, b) not in links and (b, a) not in links):
            continue
        look = looks.get(road["roadLookToken"])
        if not look:
            continue
        left, right = look["lanesLeft"], look["lanesRight"]
        main = any("motorway" in t or "expressway" in t for t in left + right)
        for end, lanes in ((b, right), (a, left)):
            if lanes and all(".road." in t for t in lanes):
                counts[end] = len(lanes)
        roads.append([a, b, int(main), round(nodes[road["startNodeUid"]]["rotation"], 5),
                      round(nodes[road["endNodeUid"]]["rotation"], 5)])

    patterns = {d["token"]: list(lane_exits(d)) for d in read("prefabDescriptions")}
    turns = []
    for prefab in read("prefabs"):
        indices = [ids.get(k) for k in prefab["nodeUids"]]
        origin = prefab["originNodeIndex"]
        indices = indices[-origin:] + indices[:-origin]
        exits = defaultdict(list)
        for i, j, turn, size, mask in patterns.get(prefab["token"], ()):
            if max(i, j) >= len(indices):
                continue
            a, b = indices[i], indices[j]
            if a != b and (a, b) in links:
                exits[a].append((b, turn, size, mask))
        for a, options in exits.items():
            if len(options) < 2:
                continue
            for b, turn, size, mask in options:
                # The road entering this junction must agree with the prefab.
                if size != counts.get(a) or not 2 <= size <= 6 or mask == (1 << size) - 1:
                    size = mask = 0
                turns.append([a, b, turn, size, mask])
    areas = []
    for area in read("mapAreas"):
        keys = area["nodeUids"]
        if len(keys) >= 3 and all(k in nodes for k in keys) and not area.get("secret"):
            areas.append([area["color"], *[xy(nodes[k]) for k in keys]])
    return {"roads": roads, "turns": turns, "areas": areas}


def build(folder=ROOT / "navdata", archive=ROOT / "europe.json.gz"):
    def read(key):
        return json.loads((folder / f"europe-{key}.json").read_bytes())

    source = read("graph")
    graph = dict(source["graph"])
    nodes = {n["uid"]: n for n in read("nodes")}
    ids = {uid: i for i, uid in enumerate(uid for uid in nodes if uid in graph)}
    streets = {n for r in read("roads") for n in (r["startNodeUid"], r["endNodeUid"])}
    rows = []
    links = set()
    ferries = []
    for uid, i in ids.items():
        row = [*xy(nodes[uid]), int(uid in streets)]
        for direction in ("forward", "backward"):
            edges = []
            for edge in graph[uid].get(direction, []):
                dest = edge["nodeUid"]
                if dest in ids and edge["direction"] in ("forward", "backward"):
                    j = ids[dest]
                    links.add((i, j))
                    if edge.get("isFerry"):
                        ferries.append([i, j])
                    edges.extend([2 * j + int(edge["direction"] == "backward"),
                                  max(1, round(edge["distance"]))])
            row.append(edges)
        rows.append(row)
    extra = details(nodes, ids, links, read)
    extra["ferries"] = ferries
    extra["stops"] = [[ids[uid], place["facilities"]] for uid, place in source["serviceAreas"]
                      if uid in ids]
    cities = [[c["name"], round(c["x"]), round(c["y"])] for c in read("cities")]
    version = (folder / "europe-version.txt").read_text().strip()
    if not version or not cities or not rows or not extra["roads"] or not links:
        raise ValueError("未解析出可用欧洲路网，保留原地图")
    temp = archive.with_suffix(".tmp")
    try:
        with gzip.open(temp, "wt", encoding="utf8", compresslevel=5) as f:
            json.dump([version, cities, rows, extra], f, separators=(",", ":"), allow_nan=False)
        temp.replace(archive)
    finally:
        temp.unlink(missing_ok=True)
    print(version, len(cities), len(rows), len(extra["roads"]), len(extra["turns"]),
          sum(bool(t[3]) for t in extra["turns"]))
    return version


if __name__ == "__main__":
    build()
