"""Conservative native GRD translation search; all results are candidates.

Ordinal anchors are invariant to strictly increasing intensity transforms.
Full-chip positive affine agreement is required after proposals; no resampling,
axis swap, flip, crop extrapolation or image-space to metric conversion.
"""
from collections import defaultdict
from itertools import combinations
import math

import numpy as np

POLICY = dict(anchor_count=8, minimum_anchors=2, min_pixels=64,
              max_occurrences=192, min_correlation=0.999,
              max_normalized_residual=0.045, minimum_anchor_spacing=4,
              max_proposals_per_chip=128)
# Nine samples, full strict pairwise ordering. 36 bits fit in uint64. Repeated
# values are excluded: otherwise constant/no-data areas dominate the index.
PAIRS = tuple(combinations(range(9), 2))
INVALID = np.uint64(2**64 - 1)


def codes(image):
    a = np.asarray(image)
    if a.ndim != 2 or min(a.shape) < 3:
        return np.empty((0, 0), dtype=np.uint64)
    h, w = a.shape
    samples = [a[y:y+h-2, x:x+w-2] for y in range(3) for x in range(3)]
    result = np.zeros((h-2, w-2), dtype=np.uint64)
    valid = np.ones(result.shape, dtype=bool)
    for sample in samples:
        valid &= np.isfinite(sample)
    for i, j in PAIRS:
        valid &= samples[i] != samples[j]
        result <<= np.uint64(1)
        result |= samples[i] > samples[j]
    result[~valid] = INVALID
    return result


def anchors(image):
    """Pick distinctive spaced strict ordinal anchors, in deterministic order."""
    a = np.asarray(image)
    if a.ndim != 2 or a.size < POLICY["min_pixels"] or not np.isfinite(a).all():
        return []
    c = codes(a)
    if not c.size:
        return []
    yy, xx = np.nonzero(c != INVALID)
    if not len(yy):
        return []
    # Prefer uncommon within-chip orderings, then strong local contrast.
    keys = c[yy, xx]
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    samples = np.stack([a[yy+y, xx+x] for y in range(3) for x in range(3)], axis=0).astype(np.float64)
    contrast = np.ptp(samples, axis=0)
    order = np.lexsort((xx, yy, -contrast, counts[inverse]))
    result, seen = [], set()
    for i in order:
        y, x, key = int(yy[i]), int(xx[i]), int(keys[i])
        if key in seen or any(max(abs(x-x0), abs(y-y0)) < POLICY["minimum_anchor_spacing"]
                              for _, x0, y0 in result):
            continue
        seen.add(key)
        result.append((key, x, y))
        if len(result) == POLICY["anchor_count"]:
            break
    return result


def agreement(chip, window):
    """Full finite, nonconstant image agreement; normalized affine residual."""
    a = np.asarray(chip, dtype=np.float64).ravel()
    b = np.asarray(window, dtype=np.float64).ravel()
    if a.size < POLICY["min_pixels"] or a.shape != b.shape or not (np.isfinite(a).all() and np.isfinite(b).all()):
        return None
    a0, b0 = a - a.mean(), b - b.mean()
    aa, bb = float(np.dot(a0, a0)), float(np.dot(b0, b0))
    if not (aa > 0 and bb > 0 and math.isfinite(aa) and math.isfinite(bb)):
        return None
    ab = float(np.dot(a0, b0))
    if ab <= 0:
        return None
    corr = min(1., ab / math.sqrt(aa * bb))
    residual = float(np.linalg.norm(b0 - ab/aa * a0) / math.sqrt(bb))
    # Rounded evidence stabilizes low-order platform arithmetic; thresholds
    # are applied to the same persisted precision.
    corr, residual = round(corr, 10), round(residual, 10)
    if corr < POLICY["min_correlation"] or residual > POLICY["max_normalized_residual"]:
        return None
    return dict(correlation=corr, normalized_residual=residual, overlap_pixels=int(a.size),
                exact_pixels=bool(np.array_equal(a, b)))


def search(patch, templates):
    """Search one patch/band once. templates: raster ID -> (array, anchors).

    Crowded anchor codes and capped proposal sets are explicitly counted;
    uniqueness is only among evaluated proposals, never a global guarantee.
    """
    if patch.ndim != 2 or min(patch.shape) < 3:
        return [], dict(common_anchor_codes=0, capped_templates=0, proposals_tested=0)
    index = defaultdict(list)
    ph, pw = patch.shape
    for rid, (chip, points) in templates.items():
        h, w = chip.shape
        if h <= ph and w <= pw:
            for key, x, y in points:
                index[key].append((rid, x, y))
    stats = dict(common_anchor_codes=0, capped_templates=0, proposals_tested=0)
    if not index:
        return [], stats
    field = codes(patch)
    queries = np.array(sorted(index), dtype=np.uint64)
    flat = field.ravel()
    pos = np.searchsorted(queries, flat)
    matched = (pos < len(queries)) & (queries[np.minimum(pos, len(queries)-1)] == flat)
    offsets = np.flatnonzero(matched)
    if not len(offsets):
        return [], stats
    # Group matched positions only; do not sort the full patch.
    q = pos[offsets]
    order = np.argsort(q, kind="stable")
    offsets, q = offsets[order], q[order]
    starts = np.r_[0, np.flatnonzero(q[1:] != q[:-1])+1, len(q)]
    votes = defaultdict(lambda: defaultdict(set))
    for start, stop in zip(starts[:-1], starts[1:]):
        if stop-start > POLICY["max_occurrences"]:
            stats["common_anchor_codes"] += 1
            continue
        key = int(queries[q[start]])
        for offset in offsets[start:stop]:
            y, x = divmod(int(offset), field.shape[1])
            for rid, ax, ay in index[key]:
                dx, dy = x-ax, y-ay
                h, w = templates[rid][0].shape
                if 0 <= dx <= pw-w and 0 <= dy <= ph-h:
                    votes[rid][(dx, dy)].add(key)
    matches = []
    for rid, options in sorted(votes.items()):
        proposals = [(x, y, len(support)) for (x, y), support in sorted(options.items())
                     if len(support) >= POLICY["minimum_anchors"]]
        if len(proposals) > POLICY["max_proposals_per_chip"]:
            stats["capped_templates"] += 1
            continue
        chip = templates[rid][0]
        h, w = chip.shape
        for x, y, support in proposals:
            stats["proposals_tested"] += 1
            result = agreement(chip, patch[y:y+h, x:x+w])
            if result is not None:
                matches.append(dict(raster_id=rid, offset_x=x, offset_y=y, anchor_support=support, **result))
    return matches, stats


def crop_anchor(row, width, height):
    """Candidate local target center from coherent original XML extent.

    Even an extent match does not independently verify XML/raster axis origin
    or pixel-edge convention. No fallback to assumed image midpoint.
    """
    keys = ("sar_upper_left_x", "sar_upper_left_y", "sar_lower_right_x",
            "sar_lower_right_y", "center_x", "center_y")
    values = [row.get(k) for k in keys]
    if any(v is None or not math.isfinite(v) or int(v) != v for v in values):
        return None
    x0, y0, x1, y1, cx, cy = map(int, values)
    # Require conventional ordered bounds, do not silently flip axes.
    if x1-x0 not in (width, width-1) or y1-y0 not in (height, height-1):
        return None
    x, y = cx-x0, cy-y0
    if 0 <= x < width and 0 <= y < height:
        return x, y, x0, y0
    return None


def contains(box, x, y):
    """Strict interior in source pixel coordinates. No tolerance expansion."""
    c = box["coordinates"]
    if box["annotation_kind"] == "aabb":
        return c[0] < x < c[2] and c[1] < y < c[3]
    # RBB source corner order may vary; use a convex polygon only when
    # all four unique corners form a strictly convex quadrilateral.
    points = list(zip(c[::2], c[1::2]))
    if len(set(points)) != 4:
        return False
    cx, cy = sum(p[0] for p in points)/4, sum(p[1] for p in points)/4
    points.sort(key=lambda p: math.atan2(p[1]-cy, p[0]-cx))
    def cross(a, b, p):
        return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])
    return (all(cross(points[i], points[(i+1)%4], points[(i+2)%4]) > 0 for i in range(4))
            and all(cross(points[i], points[(i+1)%4], (x,y)) > 0 for i in range(4)))
