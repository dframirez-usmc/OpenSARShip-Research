"""Exact, manifest-bound GRD pilot selection and local storage preflight."""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from uuid import UUID

from .. import acquisition as acq
from ..products import SENTINEL1_PATTERN
from ..split_exports import require, verify_manifest
from ..ossdd.acquisition import directory, check_file

PARENT_SCHEMA = "opensarship-ossdd-final-v1"
# Researcher-approved order. Never select by the four-hex suffix.
PILOT = (
    ("S1A_IW_GRDH_1SDV_20160328T095421_20160328T095446_010568_00FB64_215C",
     "3fe3bfab-f234-5e6e-9ea2-e328d10b40b5"),
    ("S1A_IW_GRDH_1SDV_20160817T221236_20160817T221301_012646_013D9A_4929",
     "25da73ce-f69f-5bc7-a1f7-ed62e3f9890d"),
    ("S1A_IW_GRDH_1SDV_20160302T221225_20160302T221250_010196_00F0D2_D0C8",
     "da523e8a-336b-5e45-b1c8-e8f3478b7654"),
)
FIELDS = ("scene_id", "platform", "product_code", "expected_polarizations", "candidate_patches",
          "catalogue_status", "catalogue_identity_status", "cdse_uuid", "snapshot_content_bytes",
          "snapshot_online", "plan_status")
SCOPE = {"first": 1, "pilot": 3}
RESERVE = 32 * 1024**2


@dataclass(frozen=True)
class Product:
    scene_id: str
    uuid: str
    candidate_patches: int
    snapshot_bytes: int

    @property
    def safe_name(self):
        return self.scene_id + ".SAFE"

    @property
    def archive_name(self):
        return self.scene_id + ".zip"


def stamp(value):
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)


def parse_plan(root, source, selection="first"):
    """Only accept the exact CSV in a verified existing v0.21 final report.

    Verification checks the final artifact's manifest and all its member hashes;
    it is not a rerun of its scientific parents. Never reconstruct a missing plan.
    """
    require(selection in SCOPE, "Choose first or pilot")
    root = acq.filesystem_root(Path(root))
    source = acq.filesystem_path(root / Path(source))
    family = directory(root, "reports", "ossdd_final")
    require(source.name == "scene_plan.csv" and source.parent.parent == family,
            "Use exact reports/ossdd_final/<identity>/scene_plan.csv")
    acq.check_plain(source.parent)
    for path in source.parent.iterdir():
        acq.check_plain(path)
    m = verify_manifest(source.parent, PARENT_SCHEMA)
    require("scene_plan.csv" in m["files"], "Scene plan not bound by parent manifest")
    before = acq.hash_file(source.parent / "manifest.json")
    with source.open(encoding="utf-8", newline="") as fp:
        reader = csv.DictReader(fp)
        require(tuple(reader.fieldnames or ()) == FIELDS, "Unexpected scene plan columns")
        rows = list(reader)
    require(bool(rows), "Empty scene plan")
    seen_names, seen_ids, items = set(), set(), {}
    for row in rows:
        require(None not in row and all(v is not None for v in row.values()), "Malformed scene plan row")
        name = row["scene_id"]
        match = SENTINEL1_PATTERN.fullmatch(name)
        require(match is not None, "Invalid full scene name in plan")
        require(name not in seen_names, "Duplicate scene name in plan")
        seen_names.add(name)
        uid = row["cdse_uuid"]
        if uid:
            require(str(UUID(uid)) == uid and uid not in seen_ids, "Invalid or duplicate catalogue UUID")
            seen_ids.add(uid)
        if row["plan_status"] != "exact_catalogue_product_planned":
            continue
        require(uid and row["snapshot_online"] == "True" and
                row["catalogue_status"] == "exact_name_unique" and
                row["catalogue_identity_status"] == "name_time_and_available_identity_fields_consistent",
                "Planned scene lacks confirmed catalogue snapshot evidence")
        require(match["satellite"] == row["platform"] and match["product_code"] == row["product_code"],
                "Scene plan product fields disagree")
        n, size = int(row["candidate_patches"]), int(row["snapshot_content_bytes"])
        require(n >= 0 and size > 0, "Invalid planned count or size")
        items[name] = (Product(name, uid, n, size), row)
    selected = []
    for name, uid in PILOT[:SCOPE[selection]]:
        require(name in items, "Approved pilot product absent from verified plan")
        product, row = items[name]
        require(product.uuid == uid and row["platform"] == "S1A" and row["product_code"] == "GRDH" and
                sorted(json.loads(row["expected_polarizations"])) == ["VH", "VV"],
                "Approved pilot product differs from plan")
        selected.append(product)
    require(acq.hash_file(source) == m["files"]["scene_plan.csv"] and
            acq.hash_file(source.parent / "manifest.json") == before,
            "Scene plan changed while reading")
    parent = dict(path=source.parent.relative_to(root).as_posix(), manifest_sha256=before,
                  scene_plan_sha256=m["files"]["scene_plan.csv"])
    return parent, selected, dict(planned_products=len(items),
        planned_candidate_links=sum(p.candidate_patches for p, _ in items.values()),
        planned_catalogue_bytes=sum(p.snapshot_bytes for p, _ in items.values()))


def free_space(path):
    parent = path
    while not parent.exists():
        parent = parent.parent
    return shutil.disk_usage(parent).free


def paths(root, product):
    parent = directory(root, "downloads", "sentinel1", "grd")
    final, partial = parent / product.uuid, parent / (".partial-" + product.uuid)
    for d in (final, partial):
        if d.exists() or d.is_symlink():
            acq.check_plain(d)
            require(d.is_dir(), "Expected acquisition directory")
    return final, partial


def preview(root, source, selection="first"):
    root = acq.filesystem_root(Path(root))
    parent, selected, totals = parse_plan(root, source, selection)
    entries = []
    for p in selected:
        final, partial = paths(root, p)
        part = partial / (p.archive_name + ".part")
        check_file(part)
        entries.append(dict(**asdict(p), archive=acq.ordinary_path(final / p.archive_name),
                            published_directory_present=final.is_dir(),
                            unverified_partial_bytes=part.stat().st_size if part.is_file() else 0))
    # Estimates only: ContentLength may describe a different archive representation.
    return dict(parent=parent, selection=selection, products=entries, **totals,
                selected_products=len(selected), selected_candidate_links=sum(p.candidate_patches for p in selected),
                selected_catalogue_bytes=sum(p.snapshot_bytes for p in selected),
                recommended_free_bytes=10_000_000_000 if selection == "first" else 25_000_000_000,
                download_volume_free_bytes=free_space(directory(root, "downloads", "sentinel1")),
                extraction_volume_free_bytes=free_space(directory(root, "enhancements", "sentinel1")),
                network=False, source_writes=False)
