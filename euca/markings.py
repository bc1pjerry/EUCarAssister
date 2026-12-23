"""Independent paint fit for the SR display. Does not authorize vehicle control."""

from __future__ import annotations

from dataclasses import dataclass
import cv2
import numpy as np


# Work on a fixed-size strip. At 16:9 the scan spans rows 208..334 of a 960-pixel view.
def peaks(frame, faint=False):
    h, w = frame.shape[:2]
    x1, x2 = int(0.275 * w), int(0.795 * w)
    y1, y2 = int(0.375 * h), int(0.615 * h)
    small = cv2.resize(frame[y1:y2, x1:x2], (500, 130), interpolation=cv2.INTER_LINEAR)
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
        & (stats[:, 2] < 2 * stats[:, 3] + 6)
        & (stats[:, 4] < stats[:, 3] * 14)
    )
    good[0] = False
    keep = good[labels]
    if faint:
        # Door frames and guard rails can occupy most of the vote budget.
        keep[:, :43] = False
        keep[:, 445:] = False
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

    def at(self, y):
        """Return both painted boundaries at a normalized image row."""
        t = ((np.asarray(y) - Y0) / YPIX - 88) / 66.0
        a, b, c, d, e = self.coeff
        return X0 + XPIX * (a + b * t + c * t * t), X0 + XPIX * (d + e * t + c * t * t)

    @property
    def bounds(self):
        return max(0.378, Y0 + (self.top - 7) * YPIX), min(0.622, Y0 + (self.bottom + 15) * YPIX)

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
        lo, hi = self.bounds
        y = np.linspace(hi, lo, 42)
        left, right = self.at(y)
        scale = LANE_WIDTH / np.maximum(right - left, 0.02)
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
    return bool(len(ys) >= 16 and np.any((gaps >= 6) & (gaps <= 46) & (ys[:-1] > 18)))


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


def detect_paint(frame, *, faint=False):
    p = peaks(frame, faint)
    seed = seeds(p, faint)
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
    if not 0.9 < frame.shape[1] / frame.shape[0] < 3.6:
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
    )
