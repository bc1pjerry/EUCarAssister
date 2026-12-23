"""Build the private mobile atlas from the local ETS2 parser and routing graph."""
from collections import defaultdict
import gzip
import json
import math
from pathlib import Path
import re
import tempfile

if __package__:
    from .laneindex import compile_lanes, write_lanes
    from .navbuildings import footprints
    from .navindex import publish_map, write_index
else:
    from laneindex import compile_lanes, write_lanes
    from navbuildings import footprints
    from navindex import publish_map, write_index

ROOT = Path(__file__).resolve().parents[1] / ".cache"


def xy(node):
    return [round(node["x"], 2), round(node["y"], 2)]


def simplify(points, tolerance=0.45):
    """Keep bends in prefab coordinates, with a sub-metre error budget."""
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        left, right = pending.pop()
        x, y = points[left]
        dx, dy = points[right][0] - x, points[right][1] - y
        length2 = dx * dx + dy * dy
        worst, split = tolerance ** 2, None
        for i in range(left + 1, right):
            u, v = points[i][0] - x, points[i][1] - y
            f = min(1, max(0, (u * dx + v * dy) / length2)) if length2 else 0
            error = (u - f * dx) ** 2 + (v - f * dy) ** 2
            if error > worst:
                worst, split = error, i
        if split is not None:
            keep.add(split)
            pending.extend(((left, split), (split, right)))
    return [points[i] for i in sorted(keep)]


def lane_shape(curves, path, entrance, exit_node):
    """Sample the directed Hermite splines. The routing graph uses lane length,
    while the display must meet the road centre at both ends of the prefab."""
    first = curves[path[0]]["start"]
    points = [(first["x"], first["y"])]
    arc = [0.0]
    for edge in path:
        start, end = curves[edge]["start"], curves[edge]["end"]
        x, y = start["x"], start["y"]
        dx, dy = end["x"] - x, end["y"] - y
        length = math.hypot(dx, dy)
        a, b = start["rotation"], end["rotation"]
        ax, ay = math.cos(a), math.sin(a)
        bx, by = math.cos(b), math.sin(b)
        for step in range(1, 9):
            t = step / 8
            s = 1 - t
            f, g = t * t * (3 - 2 * t), length * t * s
            p = (x + f * dx + g * (s * ax - t * bx),
                 y + f * dy + g * (s * ay - t * by))
            arc.append(arc[-1] + math.dist(points[-1], p))
            points.append(p)
    total = arc[-1]
    if not total:
        return 0, []
    # Taper the lane offset at the ends. Do not shift an entire cloverleaf
    # by the lateral position of its entrance lane.
    start = (entrance["x"], entrance["y"])
    end = (exit_node["x"], exit_node["y"])
    taper = min(total, 65) if total > math.dist(points[0], points[-1]) * 1.01 else total
    centered = []
    for p, d in zip(points, arc):
        u, v = max(0, 1 - d / taper), max(0, 1 - (total - d) / taper)
        centered.append(tuple(p[k] + u * (start[k] - points[0][k]) + v * (end[k] - points[-1][k])
                              for k in (0, 1)))
    return total, simplify(centered)[1:-1]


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
        shapes = defaultdict(list)
        for index, (_, lane) in enumerate(offsets):
            pending = [(lane, ())]
            visited = set()
            found = False
            while pending:
                edge, path = pending.pop()
                if edge in visited:
                    continue
                visited.add(edge)
                path = path + (edge,)
                if edge in exits:
                    found = True
                    dest = exits[edge]
                    choices[dest] |= 1 << index
                    if dest != origin:
                        shapes[dest].append(lane_shape(curves, path, entrance, desc["nodes"][dest]))
                else:
                    # Preserve the parser's branch order, including around cycles.
                    pending.extend((child, path) for child in reversed(curves[edge]["nextLines"]))
            ordered &= found
        for dest, mask in choices.items():
            end_yaw = desc["nodes"][dest]["rotation"] + math.pi
            turn = round(math.degrees(math.remainder(end_yaw - yaw, math.tau)))
            yield origin, dest, turn, len(offsets) if ordered else 0, mask, shapes[dest]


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

    patterns = {d["token"]: (d["nodes"], list(lane_exits(d))) for d in read("prefabDescriptions")}
    turns, curves = [], []
    for prefab in read("prefabs"):
        keys = prefab["nodeUids"]
        template, paths = patterns.get(prefab["token"], ([], []))
        origin = prefab["originNodeIndex"]
        if (not paths or len(template) != len(keys) or not 0 <= origin < len(keys)
                or keys[0] not in nodes):
            continue
        indices = [ids.get(k) for k in keys]
        indices = indices[-origin:] + indices[:-origin]
        rotation = nodes[keys[0]]["rotation"] - template[origin]["rotation"]
        c, s = math.cos(rotation), math.sin(rotation)
        exits = defaultdict(list)
        for i, j, turn, size, mask, shapes in paths:
            a, b = indices[i], indices[j]
            if a == b or (a, b) not in links:
                continue
            exits[a].append((b, turn, size, mask))
            # Parallel lanes share a centreline. A distinct long loop with
            # identical endpoint UIDs must not overwrite the direct connection.
            previous = 0
            for distance in sorted(set(links[a, b])):
                if previous and distance - previous <= max(15, previous * 0.18):
                    continue
                length, points = min(shapes, key=lambda shape: abs(shape[0] - distance))
                if abs(length - distance) > max(2, distance * 0.03):
                    continue
                previous = distance
                # Intermediate points in decimetres relative to the entrance.
                # A record containing only the two IDs is a straight branch.
                line = [a, b]
                for x, y in points:
                    dx, dy = x - template[i]["x"], y - template[i]["y"]
                    line.extend((round(10 * (c * dx - s * dy)), round(10 * (s * dx + c * dy))))
                curves.append(line)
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
    return {"roads": roads, "turns": turns, "curves": curves, "areas": areas}


def coverage(rows, links, anchors):
    """Filter disconnected scenery left in base sectors outside the installed road map."""
    neighbors = defaultdict(list)
    for a, b in links:
        neighbors[a].append(b)
        neighbors[b].append(a)
    connected = set(anchors)
    pending = list(connected)
    while pending:
        for dest in neighbors[pending.pop()]:
            if dest not in connected:
                connected.add(dest)
                pending.append(dest)
    if not connected:
        connected = set(neighbors)
    cells = defaultdict(list)
    for i in connected:
        x, y = rows[i][:2]
        cells[math.floor(x / 500), math.floor(y / 500)].append((x, y))

    def near(x, y, radius=500):
        for u in range(math.floor((x - radius) / 500), math.floor((x + radius) / 500) + 1):
            for v in range(math.floor((y - radius) / 500), math.floor((y + radius) / 500) + 1):
                if any(math.hypot(a - x, b - y) <= radius for a, b in cells.get((u, v), ())):
                    return True
        return False

    return near, connected


def annotations(read, ids, rows, links, nodes, towns, zh):
    countries = {c["token"]: c for c in read("countries")}
    city_index = {c["token"]: i for i, c in enumerate(towns)}
    used = {c["countryToken"] for c in towns}
    names = []
    for city in towns:
        country = countries.get(city["countryToken"], {}).get("name", "")
        areas = [[round(a[k]) for k in ("x", "y", "width", "height")] for a in city["areas"]]
        names.append([zh.get(city["name"], ""), zh.get(country, country),
                      city.get("population", 0), areas, city["token"]])

    # The same brand can have several depots in one city. Join on the full
    # parser identity and unrounded icon position, preserving every entrance.
    companies = defaultdict(set)
    for c in read("companies"):
        if c["nodeUid"] in ids and c["cityToken"] in city_index:
            companies[c["token"], c["cityToken"], c["x"], c["y"]].add(ids[c["nodeUid"]])
    ports = {(p["train"], p["x"], p["y"]): ids[p["nodeUid"]]
             for p in read("ferries") if p["nodeUid"] in ids}
    entrances = {i for group in companies.values() for i in group}
    near, connected = coverage(rows, links, entrances.union(ports.values()))
    marks = []
    for poi in read("pois"):
        kind, icon = poi["type"], poi["icon"]
        if poi.get("secret") or kind == "facility":
            continue
        x, y = poi["x"], poi["y"]
        name = poi.get("label", "").strip()
        entrance = None
        if kind == "company":
            city = city_index.get(poi["cityToken"])
            if not name or name == icon:
                name = "货场"
            for entrance in sorted(companies.pop((icon, poi["cityToken"], x, y), ())):
                marks.append([kind, round(x), round(y), name, zh.get(name, ""), entrance, city, icon])
            continue
        elif kind in ("ferry", "train"):
            entrance = ports.get((kind == "train", x, y))
            if entrance is None:
                continue
        elif kind == "road":
            if not near(x, y, 750):
                continue
            if icon in ("border_ico", "toll_ico", "weigh_ico"):
                kind = icon.removesuffix("_ico")
                name = {"toll": "收费站", "border": "边境检查站", "weigh": "称重站"}[kind]
            else:
                # Parse only explicit route numbers, never assign the nearest road a name.
                match = re.fullmatch(r"[a-z]{1,3}_([a-z]{0,2}\d{1,4})(?:_b|ylw)?", icon)
                if not match:
                    continue
                name = match[1].upper()
        elif kind not in ("viewpoint", "landmark") or not near(x, y, 1200):
            continue
        if name:
            marks.append([kind, round(x), round(y), name, zh.get(name, ""), entrance, None])

    # A single junction plate without an advance distance. Its location is the
    # sign itself, not an exit node or proof of a particular route maneuver.
    for sign in read("signs"):
        items = sign["textItems"]
        if (sign.get("secret") or len(items) != 3 or items[0] != "/def/sign/atlas/junction_de.sii"
                or not re.fullmatch(r"\d{1,3}[A-Za-z]?", items[1])):
            continue
        name = " ".join(re.sub(r"<br\s*/?>", " ", items[2], flags=re.I).split())
        if name and not re.search(r"[<>@]|^\d", name) and near(sign["x"], sign["y"]):
            marks.append(["junction", round(sign["x"]), round(sign["y"]),
                          f"{items[1]} · {name}", "", None, None])
    return {
        "cities": names,
        "countries": [[zh.get(c["name"], c["name"]), *xy(c), c["name"]]
                      for token, c in countries.items() if token in used],
        "marks": marks,
        "buildings": footprints(read, nodes, near),
    }, connected


def build(folder=ROOT / "navdata", archive=ROOT / "europe.json.gz", *, key=bytes(32)):
    def read(key):
        return json.loads((folder / f"europe-{key}.json").read_bytes())

    source = read("graph")
    graph = dict(source["graph"])
    nodes = {n["uid"]: n for n in read("nodes")}
    ids = {uid: i for i, uid in enumerate(uid for uid in nodes if uid in graph)}
    streets = {n for r in read("roads") for n in (r["startNodeUid"], r["endNodeUid"])}
    rows = []
    links = defaultdict(list)
    ferries = []
    for uid, i in ids.items():
        row = [*xy(nodes[uid]), int(uid in streets)]
        for direction in ("forward", "backward"):
            edges = []
            for edge in graph[uid].get(direction, []):
                dest = edge["nodeUid"]
                if dest in ids and edge["direction"] in ("forward", "backward"):
                    j = ids[dest]
                    distance = max(1, round(edge["distance"]))
                    links[i, j].append(distance)
                    if edge.get("isFerry"):
                        ferries.append([i, j])
                    edges.extend([2 * j + int(edge["direction"] == "backward"), distance])
            row.append(edges)
        rows.append(row)
    extra = details(nodes, ids, links, read)
    extra["ferries"] = ferries
    towns = read("cities")
    zh = read("zh") if (folder / "europe-zh.json").is_file() else {}
    extra["labels"], connected = annotations(read, ids, rows, links, nodes, towns, zh)
    extra["stops"] = [[ids[uid], place["facilities"], place.get("description", ""), ids[uid] in connected]
                      for uid, place in source["serviceAreas"] if uid in ids]
    cities = []
    for town in towns:
        # The game stores the upper-left corner of the visible city rectangle.
        area = next((a for a in town["areas"] if not a.get("hidden")), town)
        cities.append([town["name"], round(area["x"] + area.get("width", 0) / 2),
                       round(area["y"] + area.get("height", 0) / 2)])
    version = (folder / "europe-version.txt").read_text().strip()
    if not version or not cities or not rows or not extra["roads"] or not links:
        raise ValueError("未解析出可用欧洲路网，保留原地图")
    if not any(len(line) > 2 for line in extra["curves"]):
        raise ValueError("未解析出可用的路口曲线，保留原地图")
    with tempfile.TemporaryDirectory(dir=archive.parent) as directory:
        staged = Path(directory) / archive.name
        with gzip.open(staged, "wt", encoding="utf8", compresslevel=5) as f:
            json.dump([version, cities, rows, extra], f, separators=(",", ":"), allow_nan=False)
        write_index(staged, ids)
        write_lanes(staged, compile_lanes(nodes, ids, links, read), key)
        publish_map(staged, archive)
    print(version, len(cities), len(rows), len(extra["roads"]), len(extra["turns"]),
          sum(bool(t[3]) for t in extra["turns"]))
    return version


if __name__ == "__main__":
    build()
