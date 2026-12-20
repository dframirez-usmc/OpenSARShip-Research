"""Private comparison gate. Only this adapter opens the historical unsplit product."""
from itertools import zip_longest
from pathlib import Path
import re

import pyarrow.parquet as pq

from . import acquisition as acq, measurement_inputs as measurements, vtor_build as native
from .pipeline import _verify_checkpoint, sha256_file
from .preparation import latest_prepared, LEGACY_REFERENCE, MANIFEST, REFERENCE
from .split_exports import SCHEMA, digest, read_json, require, verify_manifest


def audit(root, version, run_id=None):
    parent = root/"reports/validation"
    if run_id is None:
        paths = list(parent.glob("*/vtor-baseline.json"))
        require(len(paths) == 1, "Expected one audit. Specify its directory name with --baseline-run.")
        run_id = paths[0].parent.name
    require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", run_id), "Invalid audit run ID")
    run = parent/run_id
    acq.check_plain(run)
    report = read_json(run/"validation_report.json")
    require(report["profile"] == "vtor-audit" and report["state"] == "PASSED"
            and report["commit_verified"] is True and report["run_id"] == run_id
            and report["enhancement_version"] == version, "Unverified or incompatible audit run")
    evidence = read_json(run/"vtor-audit-evidence.json")["digests"]
    steps = [s for s in report["steps"] if s["name"] == "vtor-audit-evidence" and s["state"] == "PASSED"]
    path = run/"vtor-baseline.json"
    require(len(steps) == 1 and steps[0]["digests"] == evidence
            and sha256_file(path) == evidence["audit_file"], "Audit receipt or file differs")
    data = read_json(path)
    anchor = data["baseline"]
    require(data["schema"] == "opensarship-vtor-audit-v1"
            and digest(anchor) == data["baseline_sha256"] == evidence["baseline"], "Audit anchor differs")
    return anchor, report["commit"], run_id


def compare(left, right, name):
    """Compare decoded values including ordered nested evidence, even across Parquet writers."""
    with pq.ParquetFile(left) as a, pq.ParquetFile(right) as b:
        require(a.schema_arrow == b.schema_arrow and a.metadata.num_rows == b.metadata.num_rows,
                "Schema or population mismatch in "+name)
        for i, (x, y) in enumerate(zip_longest(a.iter_batches(256), b.iter_batches(256))):
            require(x is not None and y is not None, "Batch coverage mismatch in "+name)
            if not x.equals(y):
                fields = [k for k in a.schema_arrow.names if not x.column(k).equals(y.column(k))]
                raise ValueError(f"Value mismatch in {name}, batch {i}, fields {fields}")
        return a.metadata.num_rows


def compare_layers(root, anchor, snapshot):
    metadata = root/"enhancements/metadata"
    hashes = dict(anchor["parents"], vessel=anchor["vessel"])
    checked = {}
    for layer, module in native.LAYERS.items():
        print("Checking audited relations", layer, flush=True)
        old = native.select(metadata/module.__name__.split(".")[-1]/module.VERSION, hashes[layer])
        previous = verify_manifest(old, module.SCHEMA)
        item = snapshot["components"][layer]
        current = acq.filesystem_path(root/item["path"])
        require(native.fingerprint(current) == item["sha256"], "Snapshot component changed")
        require(set(previous["counts"]) == set(module.SPECS), "Legacy relation set differs")
        for name in module.SPECS:
            key = layer+"."+name
            file = name+".parquet"
            checked[key] = compare(old/file, current/file, key)
            require(checked[key] == snapshot["relations"][key]["rows"] == previous["counts"][name],
                    "Recorded count differs for "+key)
    require(set(checked) == set(snapshot["relations"]), "Snapshot relation coverage differs")
    return checked


def validate(root, version, run_id, cfg, source, enhanced, stages):
    root = Path(root).resolve()
    with stages("Audit and checkpoint lineage"):
        anchor, commit, selected = audit(root, version, run_id)
        _, _, pointer = latest_prepared(root)
        require(anchor["source"] == source and anchor["enhancements"] == enhanced
                and anchor["preparation"] == pointer, "Source, preparation or metadata changed since audit")
        require(anchor["references"] == {str(p): sha256_file(root/p) for p in (MANIFEST, REFERENCE, LEGACY_REFERENCE)}
                and anchor["checkpoints"] == {str(i): _verify_checkpoint(cfg, i)["checkpoint_sha256"]
                                              for i in range(2, 10)}, "Stale references or checkpoints")
    with stages("Measurement inputs and comparison"):
        inputs = measurements.build(root, cfg, version)
        old = native.select(root/"enhancements/vqa_inputs"/version, anchor["unsplit"])
        original = verify_manifest(old, SCHEMA)
        new = verify_manifest(inputs, SCHEMA)
        require(original["counts"]["all"] == new["counts"]["all"] and original["json_columns"] == new["json_columns"]
                and original["columns"] == new["columns"], "Measurement schema, decoding or membership differs")
        compare(old/"all.parquet", inputs/"all.parquet", "measurements")
    # Bind the verified logical equivalence to this exact candidate. The native builder
    # can now check the bytes without opening any historical VQA product.
    reuse = native.Imagery(anchor["ground"], anchor["unsplit"], new["files"]["all.parquet"])
    path = native._assemble(root, cfg, inputs, reuse, stages)
    with stages("Audited relation comparison"):
        snapshot = verify_manifest(path, native.SCHEMA)["identity"]
        require(snapshot["roster"] == anchor["roster"]
                and snapshot["components"]["measurements"]["sha256"] == native.fingerprint(inputs),
                "Roster or measurement parent changed")
        checked = compare_layers(root, anchor, snapshot)
    cohort = snapshot["cohort"]
    metrics = dict(canonical_targets=anchor["roster"]["targets"], native_images=anchor["roster"]["native_images"],
                   processing_targets=cohort["targets"], processing_images=cohort["images"],
                   measurement_fields=len(new["columns"]), relations_equal=len(checked),
                   raster_attempts=checked["structural.raster_attempts"], rasters=checked["structural.rasters"],
                   events=checked["structural.vessel_times"], candidate_links=checked["vessel.associations"])
    print(f"Matched {len(checked)} relations and {len(new['columns'])} measurement fields", flush=True)
    return dict(metrics=metrics, digests=dict(baseline=digest(anchor), snapshot=native.fingerprint(path),
                measurements=native.fingerprint(inputs), target_ids=cohort["target_ids"], image_ids=cohort["image_ids"],
                **anchor["ground"]), local=dict(snapshot=str(path), audit_run=selected, audit_commit=commit,
                stage_seconds=stages.seconds, imagery="verified reuse", relations=checked, cleanup_authorized=False))
