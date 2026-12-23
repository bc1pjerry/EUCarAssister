"""Approximate map silhouettes from the installed game's building model bounds."""
import math
import re


# Some items in the building catalog are signs, facade parts or distant scenery.
_DECOR = re.compile(
    r"(?:^|[/_])(?:far|distant|panorama|background|sprite|billboard|advertising|"
    r"brands?|signs?|logo|bus_stops?|roof|details?|wall|pipes?|chimney|staircase|"
    r"truckramp|ramp|air_conditioner|fence)(?:[/_.]|$)"
)


def footprints(read, nodes, near):
    """Return oriented display rectangles, never routing or collision geometry."""
    catalog = {}
    for item in read("modelDescriptions"):
        path = item.get("path", "").lower()
        if "/building/" in path and not _DECOR.search(path):
            catalog[item["token"]] = item

    result, seen = [], set()
    for model in read("models"):
        item = catalog.get(model["token"])
        node = nodes.get(model["nodeUid"])
        if not item or not node or model.get("secret") or model.get("hidden"):
            continue
        a, b, scale = item["start"], item["end"], model["scale"]
        sx, sy = scale["x"], scale["y"]
        width = round(abs((b["x"] - a["x"]) * sx), 1)
        depth = round(abs((b["y"] - a["y"]) * sy), 1)
        short, long = sorted((width, depth))
        if not (3 <= short <= long <= 170 and long <= 8 * short
                and 20 <= width * depth <= 13000 and 3 <= item["height"] * scale["z"] <= 250):
            continue

        # The node anchors the model origin. Rotate the signed local midpoint
        # before folding the angle, so off-centre and mirrored models stay put.
        dx = (a["x"] + b["x"]) * sx / 2
        dy = (a["y"] + b["y"]) * sy / 2
        angle = node["rotation"] + math.pi / 2
        if not math.isfinite(angle):
            continue
        c, s = math.cos(angle), math.sin(angle)
        x = round(node["x"] + dx * c - dy * s, 1)
        y = round(node["y"] + dx * s + dy * c, 1)
        if not (math.isfinite(x) and math.isfinite(y) and near(x, y)):
            continue

        # Multiple models may occupy the same footprint, e.g. stacked floors.
        key = (round(x), round(y), round(short), round(long))
        if key in seen:
            continue
        seen.add(key)
        result.append([x, y, width, depth, round(math.remainder(angle, math.pi), 3) or 0])
    return result
