"""Native OSSDD box parsing. No coordinate convention or instance correspondence is inferred."""
from __future__ import annotations

import math
import re

from ..split_exports import require


def parse_boxes(path, kind):
    """Read declared count and rows; preserve raw lines, indices and ordered coordinates."""
    if kind not in ("aabb", "rbb"):
        raise ValueError("Unknown OSSDD annotation kind")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    nonempty = [(n, line) for n, line in enumerate(lines, 1) if line.strip()]
    require(bool(nonempty), f"Empty annotation file: {path.name}")
    count_line = nonempty[0][1].strip()
    require(re.fullmatch(r"[0-9]+", count_line) is not None, f"Invalid declared count: {path.name}")
    declared = int(count_line)
    require(declared == len(nonempty) - 1, f"Annotation count mismatch: {path.name}")
    seen = set()
    result = []
    for line_number, raw in nonempty[1:]:
        # Official grammar is whitespace-delimited. Also accept the literal
        # double-pipe rendering shown in the dataset card; no freeform guessing.
        fields = re.split(r"\s*\|\|\s*|\s+", raw.strip())
        require(len(fields) == (7 if kind == "aabb" else 11), f"Invalid {kind} row: {path.name}:{line_number}")
        index = fields[0]
        require(re.fullmatch(r"[0-9]+", index) is not None, f"Invalid instance index: {path.name}:{line_number}")
        instance = int(index)
        require(instance <= 2**63 - 1 and instance not in seen, f"Duplicate/invalid instance index: {path.name}:{line_number}")
        seen.add(instance)
        try:
            values = [float(x) for x in fields[1:]]
        except ValueError:
            raise ValueError(f"Invalid numeric coordinate: {path.name}:{line_number}") from None
        require(all(map(math.isfinite, values)), f"Nonfinite coordinates: {path.name}:{line_number}")
        result.append(dict(instance_index=instance, source_line=line_number, raw_line=raw,
                           coordinates=values[:-2], center_x=values[-2], center_y=values[-1]))
    return declared, result


def geometry_flags(kind, row, width, height):
    """Diagnostic only: do not infer pixel-edge inclusivity or physical suitability."""
    coords = row["coordinates"]
    xy = list(zip(coords[::2], coords[1::2]))
    flags = []
    if kind == "aabb":
        if xy[1][0] <= xy[0][0] or xy[1][1] <= xy[0][1]:
            flags.append("nonpositive_coordinate_extent")
    elif len(set(xy)) != 4:
        flags.append("repeated_corner")
    elif all((xy[i][0]-xy[0][0])*(xy[1][1]-xy[0][1]) ==
             (xy[i][1]-xy[0][1])*(xy[1][0]-xy[0][0]) for i in (2, 3)):
        flags.append("collinear_corners")
    if width is None or height is None:
        flags.append("raster_geometry_unavailable")
    elif any(not (0 <= x < width and 0 <= y < height) for x, y in xy):
        flags.append("outside_pixel_center_bounds")
    elif any(x == 0 or y == 0 or x == width - 1 or y == height - 1 for x, y in xy):
        flags.append("touches_pixel_center_boundary")
    return flags
