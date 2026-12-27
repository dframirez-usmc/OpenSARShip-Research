"""Native OSSDD box parsing. No coordinate convention or instance correspondence is inferred."""
from __future__ import annotations

import math
import re

from ..split_exports import require


def parse_boxes(path, kind):
    """Read declared count and rows; preserve raw lines, indices and ordered coordinates."""
    return parse_boxes_text(path.read_text(encoding="utf-8-sig"), kind, path.name)


def parse_boxes_text(text, kind, name):
    """Accept explicit source centers or coordinate-only rows; never infer centers."""
    if kind not in ("aabb", "rbb"):
        raise ValueError("Unknown OSSDD annotation kind")
    coordinate_count = 4 if kind == "aabb" else 8
    fields_without_center = 1 + coordinate_count
    fields_with_center = fields_without_center + 2
    lines = text.splitlines()
    nonempty = [(n, line) for n, line in enumerate(lines, 1) if line.strip()]
    require(bool(nonempty), f"Empty annotation file: {name}")
    count_line = nonempty[0][1].strip()
    require(re.fullmatch(r"[0-9]+", count_line) is not None, f"Invalid declared count: {name}")
    declared = int(count_line)
    require(declared <= 2**63 - 1, f"Invalid declared count: {name}")
    seen = set()
    result = []
    for line_number, raw in nonempty[1:]:
        # Official grammar is whitespace-delimited. Also accept the literal
        # double-pipe rendering shown in the dataset card; no freeform guessing.
        fields = re.split(r"\s*\|\|\s*|\s+", raw.strip())
        require(len(fields) in (fields_without_center, fields_with_center),
                f"Invalid {kind} row: {name}:{line_number}: got {len(fields)} fields; "
                f"expected {fields_without_center} (index + coordinates) or "
                f"{fields_with_center} (with center pair)")
        index = fields[0]
        require(re.fullmatch(r"[0-9]+", index) is not None, f"Invalid instance index: {name}:{line_number}")
        instance = int(index)
        require(instance <= 2**63 - 1 and instance not in seen, f"Duplicate/invalid instance index: {name}:{line_number}")
        seen.add(instance)
        try:
            values = [float(x) for x in fields[1:]]
        except ValueError:
            raise ValueError(f"Invalid numeric coordinate: {name}:{line_number}") from None
        require(all(map(math.isfinite, values)), f"Nonfinite coordinates: {name}:{line_number}")
        # Preserve only directly observed source values. A missing pair is null,
        # not a derived mean or a change to the pixel-coordinate convention.
        center_x, center_y = values[coordinate_count:] or (None, None)
        result.append(dict(instance_index=instance, source_line=line_number, raw_line=raw,
                           coordinates=values[:coordinate_count], center_x=center_x, center_y=center_y))
    missing_instance_index(declared, result, name)
    return declared, result


def missing_instance_index(declared, rows, name):
    """Recognize the observed one-row deficit without repairing source annotations.

    All rows have already passed numeric/uniqueness checks. Count mismatches
    are accepted only for a nonempty, one-based set missing exactly one index
    in the declared range. The absent index is evidence, not a detection.
    """
    parsed = len(rows)
    if parsed == declared:
        return None
    indices = {row["instance_index"] for row in rows}
    require(parsed > 0 and parsed == declared - 1 and len(indices) == parsed
            and all(1 <= i <= declared for i in indices),
            f"Unsupported annotation count mismatch: {name}: declared {declared}, parsed {parsed}")
    # Arithmetic avoids allocating a range from an untrusted declared count.
    return declared * (declared + 1) // 2 - sum(indices)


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
