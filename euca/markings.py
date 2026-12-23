"""Independent paint fit for the SR display. Does not authorize vehicle control."""

from __future__ import annotations

from dataclasses import dataclass
import cv2
import numpy as np

from .calibration import Viewport


def _strip(frame, interpolation=cv2.INTER_LINEAR, view=Viewport()):
    """Rectify only the small working band. Keep the detector and overlay in game pixels."""
    h, w = frame.shape[:2]
    x1, x2 = int(view.x(.275) * w), int(view.x(.795) * w)
    y1, y2 = int(view.y(.375) * h), int(view.y(.615) * h)
    return cv2.resize(frame[y1:y2, x1:x2], (500, 130), interpolation=interpolation)


def peaks(frame, faint=False, *, wide=False, view=Viewport()):
    small = _strip(frame, view=view)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    a = cv2.GaussianBlur(gray, (3, 3), 0.62)
    # a narrow bright ridge, with darker pavement on both sides
    adj = np.maximum(a[:, :-18], a[:, 18:])
    strength = cv2.subtract(a[:, 9:-9], adj)
    ridge = cv2.morphologyEx(a, cv2.MORPH_TOPHAT, np.ones((1, 17), np.uint8))[:, 9:-9]
    threshold = 6 if faint else 10
    mask = (strength > threshold) & (ridge > (8 if faint else 13)) & (a[:, 9:-9] > 54)
    b, g, r = cv2.split(small[:, 9:-9])
    mask &= (cv2.absdiff(r, b) < 48) & (cv2.absdiff(g, b) < 38)
    full = cv2.morphologyEx(mask.astype("uint8"), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    num, labels, stats, _ = cv2.connectedComponentsWithStats(full, 8)
    good = (
        (stats[:, 3] >= 5)
        & (stats[:, 4] >= (9 if faint else 13))
        & (stats[:, 2] < (4.6 if wide else 2) * stats[:, 3] + 6)
        & (stats[:, 4] < stats[:, 3] * 14)
    )
    good[0] = False
    keep = good[labels]
    if faint:
        # Door frames and guard rails can occupy most of the vote budget.
        # The SR pass can also verify steep outer stripes against a
        # pair of dashes. Keep the normal road-observation mask unchanged.
        start, end = (18, 466) if wide else (43, 445)
        keep[:, :start] = False
        keep[:, end:] = False
    y, x = np.nonzero(keep)
    if len(y) > (7400 if faint else 5500) or not len(y):
        return np.empty((0, 3))
    new = np.ones(len(y), bool)
    new[1:] = (np.diff(y) != 0) | (np.diff(x) > 1)
    bins = np.where(new)[0]
    lengths = np.diff(np.append(bins, len(x)))
    keep = lengths <= 14
    mid = x[bins] + (lengths - 1) * 0.5 + 9.0
    rx = np.clip(mid.round().astype(int), 11, 488)
    ry = y[bins]
    mean = cv2.blur(a, (4, 3)).astype("float32")
    bg_left = mean[ry, rx - 10]
    bg_right = mean[ry, rx + 10]
    bright = a[ry, rx] - np.maximum(bg_left, bg_right)
    contrast = np.abs(bg_left - bg_right)
    response = np.clip((bright - 0.43 * contrast) / (22.0 if faint else 36.0), 0.08, 1.0)
    keep &= (bright > threshold) & (contrast < bright + 18)
    return np.stack((mid[keep], ry[keep], response[keep]), axis=1)


def seeds(p, faint=False):
    x0, y0, strength = p.T
    keep = (y0 > 24) & (x0 > 62) & (x0 < 439)
    x, y, s = x0[keep], y0[keep], strength[keep]
    if len(x) < 22:
        return
    slopes = np.arange(-1.65, 2.06, 0.075)
    indices = np.rint((x[None, :] - slopes[:, None] * (y[None, :] - 88)) / 3).astype(np.int32)
    codes = indices.clip(0, 169) + 170 * np.arange(len(slopes))[:, None]
    votes = np.bincount(
        codes.ravel(), weights=np.broadcast_to(s, indices.shape).ravel(), minlength=170 * len(slopes)
    ).reshape(-1, 170)
    score = cv2.filter2D(votes, -1, np.array([[0.50, 1, 0.5]]))
    maxima = score == cv2.dilate(score, np.ones((5, 7), np.uint8))
    picks = np.where((score > (6.0 if faint else 7.0)) & maxima)
    if len(picks[0]) < 2:
        return
    base = picks[1] * 3
    grad = slopes[picks[0]]
    votes = score[picks]
    possibilities = []
    for side in (-1, 1):
        ok = (
            (base > 73) & (base < 273) & (grad < 0.58)
            if side < 0
            else (base > (200 if faint else 230)) & (base < 423) & (grad > (-0.34 if faint else -0.1))
        )
        order = np.argsort(-votes[ok])[:12]
        possibilities.append((base[ok][order], grad[ok][order], votes[ok][order]))
    (a, b, ls), (c, d, rs) = possibilities
    if not len(a) or not len(c):
        return
    a, b, ls = a[:, None], b[:, None], ls[:, None]
    width = c - a
    slope = d - b
    centre = (a + c) * 0.5
    mid_d = (b + d) * 0.5
    converge = 88 - width / np.maximum(0.45, slope)
    joint = np.minimum(ls, 65) + np.minimum(rs, 60) + np.minimum(ls, rs) * 0.65
    joint -= (
        np.abs(width - 127) * 0.66
        + np.abs(converge) * 0.32
        + np.abs(centre - 241) * 0.47
        + np.abs(mid_d - 0.21) * 10
    )
    joint[
        (width < 82)
        | (width > 180)
        | (slope < 0.81)
        | (slope > 2.27)
        | (abs(converge) > 40)
        | (abs(centre - 243) > 82)
    ] = -999
    li, ri = np.unravel_index(joint.argmax(), joint.shape)
    if joint[li, ri] < 21:
        return
    return (
        float(a[li, 0]),
        float(c[ri]),
        float(b[li, 0]),
        float(d[ri]),
        float(ls[li, 0]),
        float(rs[ri]),
    )


def solve(p, seed):
    left, right, b, d = seed[:4]
    x, y, w = p.T
    t = (y - 88) / 66
    # Basis for each lane. Curvature is shared in the image, width decreases in perspective.
    normal = np.array([np.ones(len(x)), t, t * t])
    coef = np.array([left, b * 66, 0.0, right, d * 66])
    for radius in (5.0, 4.5, 4.0):
        lo = coef[:3] @ normal
        hi = coef[3] + coef[4] * t + coef[2] * t * t
        err_left = abs(x - lo)
        err_right = abs(x - hi)
        far = np.maximum(-t - 0.28, 0)
        dist = np.minimum(err_left, err_right)
        good = (dist < radius + far * 11) & (hi - lo > 22)
        is_right = err_right < err_left
        i = ~is_right & good
        j = is_right & good
        if min(i.sum(), j.sum()) < 11:
            return
        mat = np.stack((~is_right, (~is_right) * t, t * t, is_right, is_right * t), axis=1)
        weights = w * good / (1 + (dist / (2.0 + 4.0 * far)) ** 2)
        cov = mat.T * weights
        coef = np.linalg.solve(cov @ mat + np.diag([0.0005, 0.001, 0.045, 0.0005, 0.001]), cov @ x)
    left, b, k, right, d = coef
    delta = right - left
    if (
        not 0.78 < (d - b) / 66 < 2.3
        or abs(k) > 52
        or not 82 < delta < 194
        or abs((left + right) * 0.5 - 245) > 82
    ):
        return
    bottom = min(y[i].max(), y[j].max())
    top = max(y[i].min(), y[j].min())
    if bottom < 62 or min(np.ptp(y[i]), np.ptp(y[j])) < 14:
        return
    return coef, top, bottom, i, j


# Fixed working strip normalized to the game viewport. x is right, y is down.
X0, XPIX = 0.275, 0.520 / 500
Y0, YPIX = 0.375, 0.240 / 130
LANE_WIDTH = 3.60  # nominal, used for visualization only


@dataclass(frozen=True)
class Paint:
    coeff: np.ndarray
    top: float
    bottom: float
    dashed: tuple[bool, bool]
    support: int
    neighbours: tuple[bool, bool]
    view: Viewport = Viewport()

    def at(self, y):
        """Return both painted boundaries at a normalized image row."""
        t = ((self.view.row(np.asarray(y)) - Y0) / YPIX - 88) / 66.0
        a, b, c, d, e = self.coeff
        return (self.view.x(X0 + XPIX * (a + b * t + c * t * t)),
                self.view.x(X0 + XPIX * (d + e * t + c * t * t)))

    def agrees(self, other, tolerance=0.35):
        """Compare edge positions rather than poorly conditioned dash coefficients."""
        if self.view != other.view:
            return False
        rows = self.view.y(np.array([0.485, 0.55]))
        left, right = self.at(rows)
        lo, hi = other.at(rows)
        width = np.maximum(right - left, 0.065)
        return (np.all(abs((hi - lo) - (right - left)) < 0.28 * width)
                and np.all(np.maximum(abs(lo - left), abs(hi - right)) < tolerance * width))

    def vanishing_point(self, surface=None):
        """Manual calibration suggestion only. Extrapolate a well-supported straight pair."""
        a, b, bend, d, e = self.coeff
        long_pair = self.support >= 30 and self.bottom - self.top >= 45
        # Two short dashes alone cannot determine camera pitch. Require
        # both adjacent stripes and an independent pair of paved verges.
        highway = surface is not None and all(self.neighbours) and all(self.dashed) and self.support >= 14
        if not ((long_pair or highway) and abs(bend) <= 3 and b < -8 and e > 8 and e - b > 50):
            return None
        # Both boundaries share the quadratic term. Their width cancels at t.
        t = (a - d) / (e - b)
        horizon = self.view.y(Y0 + YPIX * (88 + 66 * t))
        center = self.view.x(X0 + XPIX * (a + b * t + bend * t * t))
        if surface is not None:
            y, x = surface.vanishing
            if abs(horizon - y) > 0.012 or abs(center - x) > 0.014:
                return None
            if not long_pair:
                horizon, center = y, x
        if .28 <= horizon <= .52 and .44 <= center <= .56 and abs(horizon-self.view.horizon) <= .065:
            return round(float(horizon), 3), round(float(center), 3)
        return None

    @property
    def bounds(self):
        return (self.view.y(max(0.378, Y0 + (self.top - 7) * YPIX)),
                self.view.y(min(0.622, Y0 + (self.bottom + 15) * YPIX)))

    def relative(self, u, v):
        """Lateral position in lane widths from the left line, allowing short extrapolation."""
        near, far = self.bounds
        if v < near - 0.035 or v > far + 0.08:
            return None
        left, right = self.at(v)
        return float((u - left) / (right - left)) if right - left > 0.026 else None

    def divided(self, cam):
        """The cab may straddle a marking. Boundaries remain useful, lane identity does not."""
        left, right = self.at(self.bounds[1])
        width = right - left
        if width <= 0.026:
            return True
        offset = ((left + right) * 0.5 - cam.center) * LANE_WIDTH / width - cam.offset
        return bool(abs(offset) > LANE_WIDTH * 0.39)

    def metric(self, cam):
        """Back project at the assumed lane width, including the measured heading and bend."""
        # The preview extends a few rows for legibility. Do not count those
        # pixels as overlap when matching against the map or the model.
        y = self.view.y(Y0 + YPIX * np.linspace(self.bottom, self.top, 80))
        left, right = self.at(y)
        usable = right - left >= 0.015
        left, right = left[usable], right[usable]
        scale = LANE_WIDTH / (right - left)
        depth = cam.focal(1) * scale
        mid = ((left + right) * 0.5 - cam.center) * scale - cam.offset
        return depth, mid

    def position(self, b, cam):
        left, right = self.at(b.bottom)
        if right - left < 0.023:
            return None
        depth = LANE_WIDTH * cam.focal(1) / (right - left)
        side = (b.cx - cam.center) * depth / cam.focal(1)
        return float(depth), float(side)


def _broken(y):
    ys = np.unique(y)
    gaps = np.diff(ys)
    if len(ys) < 16 or len(ys) > .88 * (ys[-1] - ys[0] + 1):
        return False
    # A lone pixel on the far side of glare does not make a dashed stripe.
    side = np.arange(1, len(ys))
    return bool(np.any((gaps >= 7) & (gaps <= 46) & (ys[:-1] > 18)
                       & (side >= 4) & (len(ys) - side >= 4)))


def _refine_pair(p, coeff):
    """An extra painted stripe can sit a short distance inside a gravel shoulder."""
    a, b, c, d, e = coeff
    x, y, w = p.T
    t = (y - 88) / 66.0
    span = d - a + (e - b) * t
    lane_pos = (x - (a + b * t + c * t * t)) / np.maximum(span, 18.0)
    for side in (0, 1):
        fraction = lane_pos if side else 1.0 - lane_pos
        inner = (y > 31) & (span > 46) & (fraction > 0.76) & (fraction < 0.905) & (w > 0.52)
        if inner.sum() < 16 or np.ptp(y[inner]) < 30:
            continue
        ratio = np.median(fraction[inner])
        hits = inner & (abs(fraction - ratio) < 0.035)
        if hits.sum() < 15 or np.ptp(y[hits]) < 29 or (d - a) * ratio < 99:
            continue
        # Refit on the inner line instead of scaling the lane in world space.
        if side:
            d, e = a + (d - a) * ratio, b + (e - b) * ratio
        else:
            a, b = d - (d - a) * ratio, e - (e - b) * ratio
        finer = solve(p, (a, d, b / 66, e / 66))
        if finer is not None:
            return finer
    return None


def _neighbours(p, coeff):
    x, y, w = p.T
    a, b, c, d, e = coeff
    t = (y - 88) / 66.0
    span = d - a + (e - b) * t
    rel = (x - (a + b * t + c * t * t)) / np.maximum(span, 18.0)
    found = []
    for target in (-1.0, 2.0):
        match = (span > 40) & (abs(rel - target) < 0.10) & (w > 0.42) & (x > 42) & (x < 450)
        found.append(bool(match.sum() >= 14 and np.ptp(y[match]) >= 24))
    return tuple(found)


def _guided_seed(points, lateral):
    """Recover steep bends with measured points in two separate map-gated bands."""
    fits = []
    for side in (lateral < 0, lateral > 0):
        x, y, weight = points[side].T
        if len(y) < 16 or np.ptp(y) < 24:
            return None
        slope, base = np.polyfit(y - 88, x, 1, w=weight)
        keep = abs(x - base - slope * (y-88)) < 9
        if keep.sum() < 14 or np.ptp(y[keep]) < 22:
            return None
        fits.append(np.polyfit(y[keep] - 88, x[keep], 1, w=weight[keep]))
    (b, a), (e, d) = fits
    return a, d, b, e


def _short_pair(points, lateral, view, camera):
    """Fit staggered dashes on the current frame, using a shared perspective width."""
    x, y, power = points.T
    right = lateral > 0
    if min(right.sum(), (~right).sum()) < 7 or len(y) < 25:
        return None
    t = (y - 88) / 66
    horizon = (Y0 + 88 * YPIX - view.row(camera.horizon)) / (66 * YPIX)
    # Fit the centre and width to measured pixels. Weight the sides equally
    # so a long road edge cannot drown out a short dash on the other side.
    design = np.column_stack((np.ones(len(y)), t, t*t, (t+horizon) * np.where(right, 1., -1.)))
    weight = power**5 * np.where(right, 1 / right.sum(), 1 / (~right).sum())
    for radius in (9, 5, 3.5):
        cov = design.T * weight
        a, b, c, d = np.linalg.solve(cov @ design + np.diag([1e-7, 1e-6, .012, 1e-6]), cov @ x)
        error = abs(x - design @ [a, b, c, d])
        weight /= 1 + (error / radius)**2
    half = d * horizon
    if not 45 < half < 89 or abs(c) > 27 or not .9 < 2*d/66 < 2.2:
        return None
    support = []
    for side in (~right, right):
        rows = np.unique(y[side & (error < 3.4)])
        if len(rows) < 7 or len(rows) < .38 * len(np.unique(y[side])):
            return None
        runs = np.split(rows, np.flatnonzero(np.diff(rows) > 2) + 1)
        if max(map(len, runs)) < 7:
            return None
        support.append(rows)
    weak, strong = sorted(support, key=len)
    if len(strong) < 15 or np.ptp(strong) < 14:
        return None
    top = max(r[0] for r in support)
    bottom = min(r[-1] for r in support)
    if bottom - top < 6 and top - bottom < 25 and weak[0] < strong[0]:
        top, bottom = weak[0], weak[-1]
    if top > 85 or bottom < 52 or bottom - top < 6:
        return None
    coeff = np.array([a-half, b-d, c, a+half, b+d])
    return Paint(coeff, float(top), float(bottom), tuple(_broken(r) for r in support),
                 len(weak), (False, False), view)


def detect_paint(frame, *, faint=False, view=Viewport(), guide=None):
    h, w = frame.shape[:2]
    if not .9 < w/h < 3.6:
        return None
    p = peaks(frame, faint, view=view)
    if guide is None or not len(p):
        return _fit_paint(p, faint, view)
    # A guide can discard a candidate pixel but can never supply one.
    camera, center, lane_width = guide
    u = view.x(X0 + XPIX * p[:, 0])
    v = view.y(Y0 + YPIX * p[:, 1])
    depth = camera.focal(1) * camera.height * w/h / np.maximum(.01, v-camera.horizon)
    right = (u - camera.center) * depth / camera.focal(1) - camera.offset
    lateral = right - np.interp(depth - 5., np.arange(len(center)), center)
    error = abs(abs(lateral) - lane_width*.5)
    valid = (depth >= 5) & (depth <= 4+len(center))
    keep = valid & (error < .72)
    pair = _fit_paint(p[keep], faint, view, lateral[keep])
    if pair is not None:
        return pair
    keep = valid & (depth <= 30) & (error < .55) & (p[:, 2] >= .56)
    return _short_pair(p[keep], lateral[keep], view, camera)


def _fit_paint(p, faint, view, lateral=None):
    seed = seeds(p, faint)
    if not seed and lateral is not None and len(p):
        seed = _guided_seed(p, lateral)
    if not seed:
        return None
    result = solve(p, seed)
    if result is None:
        return None
    coeff, top, bottom, i, j = _refine_pair(p, result[0]) or result
    a, b, c, d, e = coeff
    # Reject a pair of posts or a railing which doesn't converge toward the road.
    if not -51 < 88 - (d - a) * 66 / (e - b) < 29 or not 90 < d - a < 179:
        return None
    if top > 85 or bottom < 61 or top > bottom - 9:
        return None
    if faint and (min(i.sum(), j.sum()) < 15 or abs(c) > 32):
        return None
    if abs(c) > 38 or min(np.ptp(p[i, 1]), np.ptp(p[j, 1])) < 14:
        return None
    # Through a dash gap, the other stripe often continues. Use only a
    # short part of this additional support and require actual paint pixels.
    far = min(p[i, 1].min(), p[j, 1].min())
    if np.count_nonzero((i | j) & (p[:, 1] < top)) >= 12:
        top -= min(21.0, (top - far) * 0.48)
    return Paint(
        coeff,
        float(top),
        float(bottom),
        (_broken(p[i, 1]), _broken(p[j, 1])),
        int(min(i.sum(), j.sum())),
        _neighbours(p, coeff),
        view,
    )


def dash_scores(paint, boxes, *, fragments=True):
    """Associate this frame's dash detections with left/right and adjacent stripes."""
    scores = [0.0] * 4
    for b in boxes:
        if b.label != 9 or b.mirror or b.score < 0.40 or (fragments and b.h > 0.085):
            continue
        v = b.y + b.h * 0.5
        if paint.bounds[0] - 0.012 <= v <= paint.bounds[1] + 0.025:
            position = paint.relative(b.cx, v)
            if position is not None and -1.1 < position < 2.1:
                index = round(position)
                if abs(position - index) < 0.10:
                    scores[index + 1] = max(scores[index + 1], b.score)
    return scores


def sparse_paint(frame, boxes, cam, previous=None, *, view=Viewport()):
    """Display-only recovery of short dashes. Require independent detector support."""
    if not any(b.label == 9 and b.score >= 0.40 and not b.mirror for b in boxes):
        return None
    x, y, strength = peaks(frame, faint=True, wide=True, view=view).T
    use = (y >= 50) & (strength >= 0.22)
    x, y = x[use], y[use]
    if len(x) < 26:
        return None
    mask = np.zeros((130, 500), np.uint8)
    pixels = y.astype(int), x.round().astype(int)
    mask[pixels] = 1
    _, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(mask, np.ones((1, 5), np.uint8)))
    groups = np.flatnonzero(stats[1:, 3] >= 9) + 1
    if not 2 <= len(groups) <= 12:
        return None
    segments = []
    for group in groups:
        hits = labels[pixels] == group
        rows, cols = y[hits], x[hits]
        if len(rows) > 1.25 * (np.ptp(rows) + 1):
            continue
        slope, base = np.polyfit(rows - 88, cols, 1)
        if abs(slope) <= 4.4 and np.std(cols - slope * (rows - 88)) < 1.2:
            segments.append((base, slope, rows.min(), rows.max()))
    segments.sort()
    candidates = []
    for i, (a, b, top_a, end_a) in enumerate(segments[:-1]):
        d, e, top_b, end_b = segments[i + 1]
        width, spread = d - a, e - b
        top, bottom = max(top_a, top_b), min(end_a, end_b)
        center = (view.column(cam.center) - X0) / XPIX + cam.offset * width / LANE_WIDTH
        if not (90 < width < 179 and a < center < d and bottom - top >= 7
                and 0.85 < spread < 2.3 and abs(88 - width / spread) < 35):
            continue

        # A third stripe must independently match both spacing and convergence.
        def neighbour(index, x0, slope):
            if not 0 <= index < len(segments):
                return False
            x, m, start, end = segments[index]
            return bool(abs(x - x0) < 12 and abs(m - slope) < 0.30
                        and min(end, bottom) - max(start, top) >= 7 and end - start >= 19)

        outer = neighbour(i - 1, a - width, b - spread), neighbour(i + 2, d + width, e + spread)
        coeff = np.array([a, b * 66, 0.0, d, e * 66])
        paint = Paint(coeff, top, bottom, (False, False), int(bottom - top + 1), outer, view)
        scores = dash_scores(paint, boxes)
        aligned = previous is not None and previous.agrees(paint, tolerance=0.07)
        # A pair alone needs two clear, separate dash detections. With a
        # third measured stripe one matching box is sufficient.
        pair = min(scores[1:3]) >= 0.60 or (
            aligned and min(scores[1:3]) >= 0.45 and max(scores[1:3]) >= 0.75
        )
        third = any(outer) and (max(scores) >= 0.50 or (
            aligned and max(dash_scores(paint, boxes, fragments=False)) >= 0.40
        ))
        if (bottom - top >= 12 and pair) or third:
            dashed = tuple(v >= 0.50 for v in scores[1:3])
            candidates.append(Paint(coeff, top, bottom, dashed, paint.support, outer, view))
    return candidates[0] if len(candidates) == 1 else None


@dataclass(frozen=True)
class Surface:
    """Estimated paved area in metres, independent of individual lane markings."""

    center: float
    slope: float
    width: float
    extent: float
    vanishing: tuple[float, float]


def pavement(frame, paint, cam):
    """Find a continuous pair of contrasting paved shoulders. This never extends a lane."""
    if not any(paint.neighbours) or abs(paint.coeff[2]) > 12:
        return None
    view = paint.view
    strip = _strip(frame, cv2.INTER_AREA, view)
    rows = np.arange(24, 100)
    plane = cv2.cvtColor(cv2.blur(strip, (3, 1)), cv2.COLOR_BGR2YCrCb)[rows].astype(np.int16)
    left, right = (view.column(a) for a in paint.at(view.y(Y0 + rows * YPIX)))
    span = (right - left) / XPIX
    center = ((left + right) * 0.5 - X0) / XPIX
    offset = (np.arange(18, 482) - center[:, None]) / np.maximum(span[:, None], 1)
    light, red, blue = plane.transpose(2, 0, 1)
    neutral = (light >= 45) & (abs(red - 128) < 8) & (abs(blue - 128) < 8)
    edges = []
    # Compare pixels four columns to either side. Neutral pavement must
    # end at a darker, coloured verge. A white line or shadow alone fails.
    for side, adjacent in zip((-1, 1), paint.neighbours, strict=True):
        inner, outer = slice(14, -22), slice(22, -14)
        if side < 0:
            inner, outer = outer, inner
        brightness = light[:, inner] - light[:, outer]
        chroma = blue[:, inner] - blue[:, outer]
        pos = side * offset
        valid = ((pos > (1.02 if adjacent else 0.40)) & (pos < 2.62)
                 & (brightness >= 13) & (chroma >= 5) & neutral[:, inner] & (blue[:, outer] < 124))
        score = np.where(valid, np.minimum(brightness, 45) + 2 * chroma, 0)
        edges.append(np.where(np.any(valid, axis=1), score.argmax(axis=1) + 18, 0))

    a, b = edges
    good = (a > 0) & (b > 0) & (span > 15)
    if good.sum() < 24:
        return None
    pair = np.column_stack((a, b))
    ratios = (pair - center[:, None]) / np.maximum(span[:, None], 1)
    # Check that both edges converge with the paint at the same scale.
    median = np.median(ratios[good], axis=0)
    good &= np.all(abs(ratios - median) < 0.32, axis=1)
    if good.sum() < 24:
        return None
    for _ in range(2):
        y = rows[good]
        slope, base = np.polyfit(y, pair[good], 1)
        fit = rows[:, None] * slope + base
        good &= np.all(abs(fit - pair) < 5.0, axis=1)
        if good.sum() < 24:
            return None
    y = rows[good]
    if np.max(np.diff(y)) > 6 or y[-1] < 61 or not (slope[0] < -0.4 and slope[1] > 0.4):
        return None
    # Width is measured in units of the fitted lane. A verge is not
    # evidence of a particular number of lanes.
    width = LANE_WIDTH * np.median((b[good] - a[good]) / span[good])
    spread = slope[1] - slope[0]
    horizon = (base[0] - base[1]) / spread
    vanish = view.x(X0 + XPIX * (base[0] + horizon * slope[0]))
    far_width = (y[0] - horizon) * spread * XPIX / view.zoom
    if far_width < 0.025 or not 0.29 <= Y0 + horizon * YPIX <= 0.45:
        return None
    heading = (vanish - cam.center) / cam.focal(1)
    center = width * slope.mean() / spread - cam.offset
    if abs(heading) > 0.20 or abs(center) + 0.75 > width * 0.5:
        return None
    return Surface(center, heading, width, cam.focal(1) * width / far_width,
                   (view.y(Y0 + horizon * YPIX), vanish))
