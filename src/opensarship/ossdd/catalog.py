"""Typed, content-addressed OSSDD source catalog (not yet a VTOR model component)."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import tempfile
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq
import tifffile

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, plain, read_json, require, verify_manifest, write_json
from . import annotations, inventory
from .acquisition import ARCHIVE, check_file, directory, sha256

SCHEMA = "opensarship-ossdd-catalog-v2"
ROLE_DIRECTORIES = {
    "chip_vv": ("vv", ("chip_vv_",), (".tif", ".tiff")),
    "chip_vh": ("vh", ("chip_vh_",), (".tif", ".tiff")),
    "metadata_aabb": ("aabb", ("metadata_aabb_",), (".txt",)),
    "metadata_rbb": ("rbb", ("metadata_rbb_",), (".txt",)),
    "rotated_masks": ("mask", ("rotated_mask_", "binary_mask_", "mask_"), (".tif", ".tiff")),
    "binary_masks": ("mask", ("rotated_mask_", "binary_mask_", "mask_"), (".tif", ".tiff")),
}
ROLES = ("vv", "vh", "aabb", "rbb", "mask")
S, I, F, B = pa.string(), pa.int64(), pa.float64(), pa.bool_()
SPECS = {
    "source_files": pa.schema([
        ("file_id", S), ("relative_path", S), ("member_name", S), ("size_bytes", I),
        ("sha256", S), ("crc32", S), ("role", S), ("patch_id", S),
    ]),
    "patches": pa.schema([
        ("patch_id", S), ("patch_key", S), ("source_file_name", S), ("source_split", S),
        ("scene_class", S), ("metadata_row", I), ("metadata_json", S),
        *((f"{role}_file_id", S) for role in ROLES), ("pair_shape_agrees", B),
        ("complete", B), ("flags", pa.list_(S)),
    ]),
    "rasters": pa.schema([
        ("raster_id", S), ("patch_id", S), ("file_id", S), ("role", S),
        ("width_px", I), ("height_px", I), ("dtype", S), ("samples_per_pixel", I),
        ("page_count", I), ("geotiff_tags_json", S), ("flags", pa.list_(S)),
    ]),
    "annotation_files": pa.schema([
        ("file_id", S), ("patch_id", S), ("annotation_kind", S), ("declared_count", I),
        ("parsed_count", I), ("count_matches", B), ("missing_instance_index", I),
    ]),
    "detections": pa.schema([
        ("detection_id", S), ("patch_id", S), ("file_id", S), ("annotation_kind", S),
        ("instance_index", I), ("source_line", I), ("raw_line", S),
        ("coordinates", pa.list_(F)), ("center_x", F), ("center_y", F),
        ("geometry_flags", pa.list_(S)),
    ]),
}


def stable_id(kind, *values):
    return f"ossdd:{kind}:{digest(list(values))}"


def identify(path):
    """Classify by source directory/prefix. Unknown members remain in source_files."""
    p = Path(path)
    role_spec = ROLE_DIRECTORIES.get(p.parent.name.casefold())
    if role_spec:
        role, prefixes, extensions = role_spec
        if p.suffix.casefold() in extensions:
            for prefix in prefixes:
                if p.stem.casefold().startswith(prefix):
                    key = p.stem[len(prefix):]
                    if key:
                        return role, key
    if p.name.casefold() == "metadata.csv":
        return "metadata", None
    return "other", None


def check_annotations(root):
    """Read only annotation members of the local ZIP; not a source-integrity receipt."""
    archive = directory(root, "downloads", "ossdd") / ARCHIVE
    check_file(archive)
    require(archive.is_file(), "OSSDD archive is missing; acquire the official ZIP first")
    file_counts, row_counts, missing_centers, declared_rows = Counter(), Counter(), Counter(), Counter()
    failures, examples = Counter(), []
    warnings, warning_examples = Counter(), []
    warning_patches = set()
    with zipfile.ZipFile(archive) as zf:
        labels = [(rel, info, identify(rel)[0]) for rel, info in inventory.members(zf).items()
                  if identify(rel)[0] in ("aabb", "rbb")]
        for rel, info, kind in progress(labels, desc="Check OSSDD annotations"):
            file_counts[kind] += 1
            try:
                declared, boxes = annotations.parse_boxes_text(zf.read(info).decode("utf-8-sig"), kind, rel)
                missing = annotations.missing_instance_index(declared, boxes, rel)
            except (ValueError, zipfile.BadZipFile) as exc:
                failures[kind] += 1
                if len(examples) < 20:
                    examples.append(str(exc))
                continue
            row_counts[kind] += len(boxes)
            declared_rows[kind] += declared
            if missing is not None:
                warnings[kind] += 1
                warning_patches.add(identify(rel)[1])
                if len(warning_examples) < 20:
                    warning_examples.append(dict(relative_path=rel, annotation_kind=kind,
                                                 declared_count=declared, parsed_count=len(boxes),
                                                 missing_instance_index=missing))
            missing_centers[kind] += sum(row["center_x"] is None for row in boxes)
    kinds = ("aabb", "rbb")
    status = "FAILED" if not all(file_counts[k] and not failures[k] for k in kinds) else (
        "PASSED_WITH_WARNINGS" if warnings else "PASSED")
    return dict(status=status,
                annotation_files={k: file_counts[k] for k in kinds},
                parsed_rows={k: row_counts[k] for k in kinds},
                declared_rows_in_parsed_files={k: declared_rows[k] for k in kinds},
                count_mismatch_files={k: warnings[k] for k in kinds},
                count_mismatch_patches=len(warning_patches),
                example_count_warnings=warning_examples,
                rows_without_source_center={k: missing_centers[k] for k in kinds},
                failed_files={k: failures[k] for k in kinds}, example_errors=examples,
                note="Annotation grammar/ZIP member CRC check only; known single missing-index deficits are warnings; "
                     "no inferred detections, full archive SHA-256, "
                     "extracted-file verification, catalog publication or scientific acceptance.")


def read_metadata(path):
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        fields = reader.fieldnames or []
        require(len(fields) == len(set(fields)) and {"file_name", "split"} <= set(fields),
                "OSSDD metadata.csv requires unique file_name and split columns")
        for row in reader:
            require(None not in row and all(v is not None for v in row.values()), "Malformed OSSDD metadata.csv row")
            name = row["file_name"].strip()
            require(len(acq.safe_parts(name)) == 1 and Path(name).suffix.casefold() in {".tif", ".tiff"},
                    "Invalid OSSDD metadata filename")
            key = Path(name).stem
            require(key and key not in rows, "Duplicate OSSDD metadata patch")
            rows[key] = (reader.line_num, row)
    require(bool(rows), "Empty OSSDD metadata.csv")
    return rows


def tiff_header(path, role):
    """Header-only inspection, not a validated georeference or raster decode."""
    row = dict(width_px=None, height_px=None, dtype=None, samples_per_pixel=None,
               page_count=None, geotiff_tags_json=None, flags=[])
    try:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            row.update(width_px=int(page.imagewidth), height_px=int(page.imagelength),
                       dtype=str(page.dtype), samples_per_pixel=int(page.samplesperpixel),
                       page_count=len(tif.pages))
            # Retain raw header evidence: no interpretation of CRS, origin or scale.
            tag_ids = (33550, 33922, 34264, 34735, 34736, 34737, 42112, 42113)
            tags = {str(k): plain(page.tags[k].value) for k in tag_ids if k in page.tags}
            row["geotiff_tags_json"] = json.dumps(tags, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except Exception:
        row["flags"].append("tiff_header_unreadable")
        return row
    if row["samples_per_pixel"] != 1 or row["page_count"] != 1:
        row["flags"].append("unexpected_band_or_page_count")
    if row["dtype"] != ("uint8" if role == "mask" else "float32"):
        row["flags"].append("unexpected_dtype")
    return row


def relations(source_dir, manifest):
    """Every member retained, AABB and RBB object IDs remain separate namespaces."""
    root = source_dir / "files"
    archive = manifest["archive_sha256"]
    files, patch_files, meta_paths = [], defaultdict(dict), []
    for member in manifest["files"]:
        rel = member["relative_path"]
        role, key = identify(rel)
        pid = stable_id("patch", archive, key) if key is not None else None
        fid = stable_id("file", archive, rel)
        row = dict(member, file_id=fid, role=role, patch_id=pid)
        files.append(row)
        if role == "metadata":
            meta_paths.append(root / rel)
        if key is not None:
            require(role not in patch_files[key], f"Duplicate OSSDD patch role: {key}/{role}")
            patch_files[key][role] = row
    require(len(meta_paths) == 1, "Expected exactly one OSSDD metadata.csv")
    metadata = read_metadata(meta_paths[0])
    # Match only the documented exact base filename, not approximate strings.
    patches, rasters, annotation_files, detections = [], [], [], []
    for key in progress(sorted(set(patch_files) | set(metadata)), desc="Catalog OSSDD patches"):
        pid = stable_id("patch", archive, key)
        roles = patch_files[key]
        line, raw = metadata.get(key, (None, {}))
        split = raw.get("split")
        flags = []
        if not raw:
            flags.append("metadata_missing")
        elif split not in {"train", "val", "test"}:
            flags.append("unexpected_source_split")
        flags.extend(f"{role}_missing" for role in ROLES if role not in roles)
        raster_rows = {}
        for role in ("vv", "vh", "mask"):
            if role in roles:
                file = roles[role]
                header = tiff_header(root / file["relative_path"], role)
                raster = dict(header, raster_id=stable_id("raster", file["file_id"]),
                              patch_id=pid, file_id=file["file_id"], role=role)
                rasters.append(raster)
                raster_rows[role] = raster
                flags.extend(f"{role}_{flag}" for flag in raster["flags"])
        shape = lambda r: (r["width_px"], r["height_px"])
        pair = None
        if "vv" in raster_rows and "vh" in raster_rows:
            a, b = shape(raster_rows["vv"]), shape(raster_rows["vh"])
            if None not in a + b:
                pair = a == b
                if not pair:
                    flags.append("polarization_shape_mismatch")
        anchor = raster_rows.get("vh") or raster_rows.get("vv") or {}
        width, height = anchor.get("width_px"), anchor.get("height_px")
        if pair is False:
            width, height = None, None
        if "mask" in raster_rows and None not in (width, height) + shape(raster_rows["mask"]):
            if shape(raster_rows["mask"]) != (width, height):
                flags.append("mask_shape_mismatch")
        if split in {"train", "val", "test"} and width is not None and height is not None:
            size = 700 if split == "train" else 512
            if (width, height) != (size, size):
                flags.append("unexpected_published_patch_size")
        for kind in ("aabb", "rbb"):
            if kind not in roles:
                continue
            file = roles[kind]
            count, boxes = annotations.parse_boxes(root / file["relative_path"], kind)
            missing = annotations.missing_instance_index(count, boxes, file["relative_path"])
            if missing is not None:
                flags.append(f"{kind}_annotation_count_mismatch")
            annotation_files.append(dict(file_id=file["file_id"], patch_id=pid, annotation_kind=kind,
                                         declared_count=count, parsed_count=len(boxes),
                                         count_matches=missing is None, missing_instance_index=missing))
            for row in boxes:
                detections.append(dict(row, detection_id=stable_id("detection", file["file_id"], row["instance_index"]),
                                       patch_id=pid, file_id=file["file_id"], annotation_kind=kind,
                                       geometry_flags=annotations.geometry_flags(kind, row, width, height)))
        patches.append(dict(patch_id=pid, patch_key=key, source_file_name=raw.get("file_name"),
                            source_split=split, scene_class=raw.get("class"), metadata_row=line,
                            metadata_json=json.dumps(raw, sort_keys=True, ensure_ascii=False) if raw else None,
                            **{f"{role}_file_id": roles.get(role, {}).get("file_id") for role in ROLES},
                            pair_shape_agrees=pair, complete=bool(raw and not flags and pair is True), flags=flags))
    rows = dict(source_files=files, patches=patches, rasters=rasters,
                annotation_files=annotation_files, detections=detections)
    summary = dict(
        source_files=len(files), source_files_by_role=dict(sorted(Counter(r["role"] for r in files).items())),
        patches=len(patches), patches_by_source_split=dict(sorted(Counter(r["source_split"] or "missing" for r in patches).items())),
        complete_patches=sum(r["complete"] for r in patches),
        patch_flags=dict(sorted(Counter(f for r in patches for f in r["flags"]).items())),
        rasters=len(rasters), raster_header_geotiff_tags=sum(r["geotiff_tags_json"] not in (None, "{}") for r in rasters),
        aabb_annotations=sum(r["annotation_kind"] == "aabb" for r in detections),
        rbb_annotations=sum(r["annotation_kind"] == "rbb" for r in detections),
        declared_annotation_rows={kind: sum(r["declared_count"] for r in annotation_files
                                             if r["annotation_kind"] == kind) for kind in ("aabb", "rbb")},
        count_mismatch_files={kind: sum(r["annotation_kind"] == kind and not r["count_matches"]
                                         for r in annotation_files) for kind in ("aabb", "rbb")},
        count_mismatch_patches=len({r["patch_id"] for r in annotation_files if not r["count_matches"]}),
        rows_without_source_center={kind: sum(r["annotation_kind"] == kind and r["center_x"] is None
                                              for r in detections) for kind in ("aabb", "rbb")},
        box_geometry_flags=dict(sorted(Counter(f for r in detections for f in r["geometry_flags"]).items())),
        # AABB and RBB annotations do not necessarily describe exactly the same objects.
        note="Source annotation rows, not independently associated or unique vessels. TIFF headers only; no physical geometry inferred.",
    )
    require(any(r["role"] == "vv" for r in rasters) and any(r["role"] == "vh" for r in rasters),
            "No recognized dual-polarization OSSDD raster population; inspect actual filenames/layout")
    return {name: pa.Table.from_pylist(rows[name], schema=schema) for name, schema in SPECS.items()}, summary


def build(root, source_dir, source, manifest):
    parent = directory(root, "enhancements", "ossdd", "catalogs", create=True)
    identity = dict(schema=SCHEMA, source=source, inventory_sha256=manifest["inventory_sha256"],
                    parser={p.name: sha256(p) for p in (Path(__file__), Path(annotations.__file__), Path(inventory.__file__))},
                    pyarrow=pa.__version__, tifffile=tifffile.__version__)
    dest = parent / digest(identity)
    tables, summary = relations(source_dir, manifest)
    counts = {name: len(table) for name, table in tables.items()}
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        existing = verify_manifest(dest, SCHEMA)
        require(existing["identity"] == identity and existing["counts"] == counts and
                read_json(dest / "summary.json") == summary, "OSSDD cached catalog differs")
        for name, table in tables.items():
            require(pq.read_table(dest / f"{name}.parquet").equals(table), f"OSSDD relation mismatch: {name}")
        return dest, summary
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp) / dest.name
        stage.mkdir()
        for name, table in tables.items():
            path = stage / f"{name}.parquet"
            pq.write_table(table, path, compression="zstd")
            require(pq.read_table(path).equals(table), f"OSSDD Parquet readback differs: {name}")
        write_json(stage / "summary.json", summary)
        write_json(stage / "manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                   counts=counts, files={p.name: sha256(p) for p in sorted(stage.iterdir())}))
        verify_manifest(stage, SCHEMA)
        acq.publish_directory(stage, dest)
    return dest, summary


class Catalog:
    """Read exact independently validated catalog; full VTOR integration is a subsequent milestone."""
    def __init__(self, path):
        self.path = Path(path)
        acq.check_plain(self.path)
        self.manifest = verify_manifest(self.path, SCHEMA)

    def read(self, relation, *, columns=None, filters=None):
        require(relation in SPECS, "Unknown OSSDD relation")
        return pq.read_table(self.path / f"{relation}.parquet", columns=columns, filters=filters)
