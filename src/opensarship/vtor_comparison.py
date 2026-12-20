"""Private comparison gate against the pinned historical products."""
from io import StringIO
from itertools import zip_longest
from pathlib import Path
import re

import pandas as pd
import pyarrow.parquet as pq

from . import acquisition as acq, measurement_inputs as measurements, vtor_build as native
from .pipeline import _verify_checkpoint, sha256_file
from .vtor_projection import frame
from .preparation import latest_prepared, LEGACY_REFERENCE, MANIFEST, REFERENCE
from .split_exports import SCHEMA, digest, read_json, require, verify_manifest


def inventory_counts(data):
    """Independent expectations from the original audit, without corpus constants."""
    phases = data["checkpoints"]
    nested = data["nested_fields"]
    obs = phases["7"]["tables"]["dataframes.df_compiled"]
    n = obs["rows"]
    flags = sum(f["name"].startswith("flag_task_") and f["name"].endswith("_candidate") for f in obs["fields"])
    tasks = sum(sum(v.values()) for k,v in nested.items() if k.startswith("reconstruction/task_candidates/"))
    donors = sum(sum(v.values()) for k,v in nested.items()
                 if k.startswith("reconstruction/static_attributes/") and k.endswith("/completed/donors/[]"))
    static = sum(sum(v.values()) for k,v in nested.items()
                 if k.startswith("reconstruction/static_attributes/") and k.count("/") == 2)
    return dict(target_features=n, identity_screening=n,
                image_eligibility=data["legacy_parquet"]["omissions.image_eligibility"]["rows"],
                class_claims=2*n, class_completions=2*n, static_completions=static,
                task_decisions=tasks+flags*n, completion_donors=donors,
                group_members=n*len(native.vm.rec.GROUP_FIELDS),
                label_omissions=data["enhancement_metrics"]["identity_label_review_observations"]*
                                len(native.vm.om.IDENTITY_LABEL_FIELDS),
                constraint_edges=phases["6"]["tables"]["dataframes.df_split_constraint_edges"]["rows"],
                mt_taxonomy=phases["9"]["tables"]["dataframes.df_mt_taxonomy"]["rows"])


def raster_counts(data):
    phase = data["checkpoints"]["8"]["tables"]
    counts = {k: phase["dataframes."+v]["rows"] for k,v in native.vr.PHASE8.items()}
    counts.update({k: data["legacy_parquet"]["orientation."+k]["rows"] for k in native.vr.ORIENTATION})
    counts["scene_diagnostics"] = data["relations"]["structural.source_products"]["rows"]
    counts["raster_transforms"] = data["relations"]["structural.raster_attempts"]["rows"]
    return counts


def audit(root, version, run_id=None, *, expected=None, raster_expected=None, recovery=None, generated=None):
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
    if expected is not None:
        expected.update(inventory_counts(data))
    if raster_expected is not None:
        raster_expected.update(raster_counts(data))
    if recovery is not None:
        recovery.extend(data["directional_reports"])
    if generated is not None:
        generated.extend(data["generated_files"])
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
    for layer, module in native.AUDITED.items():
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
    extra = {layer+"."+k for layer,module in native.PROJECTIONS.items() for k in module.SPECS}
    require(set(checked) | extra == set(snapshot["relations"]), "Snapshot relation coverage differs")
    return checked


def validate(root, version, run_id, cfg, source, enhanced, stages, frames):
    root = Path(root).resolve()
    with stages("Audit and checkpoint lineage"):
        expected, raster_expected, reports = {}, {}, []
        anchor, commit, selected = audit(root, version, run_id, expected=expected, raster_expected=raster_expected,
                                         recovery=reports)
        _, _, pointer = latest_prepared(root)
        require(anchor["source"] == source and anchor["enhancements"] == enhanced
                and anchor["preparation"] == pointer, "Source, preparation or metadata changed since audit")
        require(anchor["references"] == {str(p): sha256_file(root/p) for p in (MANIFEST, REFERENCE, LEGACY_REFERENCE)}
                and anchor["checkpoints"] == {str(i): _verify_checkpoint(cfg, i)["checkpoint_sha256"]
                                              for i in range(2, 10)}, "Stale references or checkpoints")
    with stages("Pinned directional recovery reference"):
        reference = recovery_reference(root, anchor, reports)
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
    path = native._assemble(root, cfg, inputs, reuse, stages, frames)
    with stages("Audited relation comparison"):
        snapshot = verify_manifest(path, native.SCHEMA)["identity"]
        require(snapshot["roster"] == anchor["roster"]
                and snapshot["components"]["measurements"]["sha256"] == native.fingerprint(inputs),
                "Roster or measurement parent changed")
        checked = compare_layers(root, anchor, snapshot)
        item = snapshot["components"]["metadata"]
        directory = acq.filesystem_path(root/item["path"])
        metadata = verify_manifest(directory, native.vm.SCHEMA)
        require(native.fingerprint(directory) == item["sha256"]
                and metadata["identity"]["measurement_manifest"] == native.fingerprint(inputs)
                and metadata["identity"]["constraints"] == anchor["checkpoints"]["6"]
                and all(anchor["enhancements"][k+"_manifest"] == v for k,v in metadata["identity"]["parents"].items()),
                "Metadata lineage differs from audit")
        counts = metadata["counts"]
        for name, n in expected.items():
            require(counts[name] == n, f"Metadata inventory mismatch in {name}: {counts[name]} vs {n}")
        require(counts["target_features"] == counts["identity_screening"] == anchor["roster"]["targets"]
                and counts["image_eligibility"] == anchor["roster"]["native_images"], "Metadata roster differs")
        component = snapshot["components"]["raster"]
        directory = acq.filesystem_path(root/component["path"])
        raster = verify_manifest(directory, native.vr.SCHEMA)
        binding = raster["identity"]
        require(native.fingerprint(directory) == component["sha256"]
                and binding["measurement_manifest"] == native.fingerprint(inputs)
                and binding["structural_manifest"] == snapshot["components"]["structural"]["sha256"]
                and binding["orientation"] == anchor["enhancements"]["orientation_manifest"]
                and binding["checkpoint"] == anchor["checkpoints"]["8"] and binding["ground"] == anchor["ground"],
                "Raster lineage differs from audit")
        for name, n in raster_expected.items():
            require(raster["counts"][name] == n, f"Raster inventory mismatch in {name}")
    with stages("Directional recovery comparison"):
        recovery = snapshot["components"]["recovery"]
        path_recovery = acq.filesystem_path(root/recovery["path"])
        manifest = verify_manifest(path_recovery, native.recovery.SCHEMA)
        binding = manifest["identity"]
        require(native.fingerprint(path_recovery) == recovery["sha256"] and binding["candidate_only"] is True
                and binding["measurement_manifest"] == native.fingerprint(inputs)
                and binding["parents"] == {"metadata":item["sha256"], "raster":component["sha256"]},
                "Recovery lineage differs from snapshot")
        recovery_metrics = compare_recovery(reference, path_recovery)
    cohort = snapshot["cohort"]
    metrics = dict(canonical_targets=anchor["roster"]["targets"], native_images=anchor["roster"]["native_images"],
                   processing_targets=cohort["targets"], processing_images=cohort["images"],
                   measurement_fields=len(new["columns"]), relations_equal=len(checked),
                   raster_attempts=checked["structural.raster_attempts"], rasters=checked["structural.rasters"],
                   events=checked["structural.vessel_times"], candidate_links=checked["vessel.associations"])
    metrics.update(metadata_relations_verified=len(counts), **counts)
    metrics.update(raster_relations_verified=len(raster["counts"]), **raster["counts"])
    metrics.update(recovery_relations_verified=len(manifest["counts"]), **manifest["counts"], **recovery_metrics)
    print(f"Matched {len(checked)} relations and {len(new['columns'])} measurement fields", flush=True)
    return dict(metrics=metrics, digests=dict(baseline=digest(anchor), snapshot=native.fingerprint(path),
                measurements=native.fingerprint(inputs), metadata=item["sha256"], raster=component["sha256"],
                recovery=recovery["sha256"], recovery_reference=native.fingerprint(reference),
                target_ids=cohort["target_ids"], image_ids=cohort["image_ids"],
                **anchor["ground"]), local=dict(snapshot=str(path), audit_run=selected, audit_commit=commit,
                recovery_version=native.recovery.dr.VERSION, stage_seconds=stages.seconds, imagery="verified reuse", relations=checked, cleanup_authorized=False))


def recovery_reference(root, anchor, reports):
    """Select the reviewed experiment from the signed-off audit, never by recency."""
    dr = native.recovery.dr
    version = "v0.3.0"
    choices = [r for r in reports if r["path"].startswith(version+"/")]
    require(dr.VERSION == version and len(choices) == 1,
            "Expected one audited v0.3.0 directional recovery report. Preserve all variants for review.")
    entry = choices[0]
    path = native.select(root/"reports/directional_recovery"/version, entry["manifest"])
    identity = verify_manifest(path, dr.SCHEMA)["identity"]
    require(entry["path"] == f"{version}/{path.name}/manifest.json"
            and identity["input_manifest"] == anchor["unsplit"]
            and identity["quality_manifest"] == anchor["ground"]["ground_plane_compact"]
            and identity["policy"] == dr.POLICY and identity["length_policy"] == dr.LENGTH_POLICY,
            "Directional reference lineage or policy differs")
    geometry = native.select(root/"reports/geometry_analysis"/("v"+dr.geo.VERSION), identity["geometry_manifest"])
    fit = verify_manifest(geometry, dr.geo.SCHEMA)
    require(fit["identity"]["input_manifest_sha256"] == anchor["unsplit"] and fit["candidate_only"] is True,
            "Directional geometry reference differs")
    return path


def compare_candidates(reference, name, data, keys, *, parquet=False):
    """Ignore physical row order only. Preserve nulls, zero bearings and empty CSV strings."""
    if parquet:
        old = pq.read_table(reference/(name+".parquet"))
        new = data
    else:
        # Round-trip through the historical writer so no numeric inference,
        # NA tokens or float tolerance can hide a changed value.
        def csv(path):
            return frame(pd.read_csv(path, dtype=str, na_filter=False, skip_blank_lines=False))
        old = csv(reference/(name+".csv"))
        new = csv(StringIO(data.to_pandas().to_csv(index=False)))
    require(len(old) == len(new), f"Recovery population differs in {name}: {len(old)} vs {len(new)}")
    require(old.schema == new.schema, f"Recovery schema differs in {name}")
    order = [(k, "ascending") for k in keys]
    a, b = old.sort_by(order), new.sort_by(order)
    changed = [k for k in a.column_names if not a[k].equals(b[k])]
    if changed:
        field = changed[0]
        row = next(i for i,(x,y) in enumerate(zip(a[field],b[field])) if not x.equals(y))
        key = {k:a[k][row].as_py() for k in keys}
        raise ValueError(f"Recovery mismatch in {name}, fields {changed}, first reference key {key}")


def compare_recovery(reference, directory):
    summary = read_json(reference/"summary.json")
    require(summary["candidate_only"] is True, "Expected a candidate recovery report")
    results = {}
    for name, keys in native.recovery.SPECS.items():
        table = pq.read_table(directory/(name+".parquet"))
        print(f"Checking recovery {name} | {len(table):,} rows", flush=True)
        if name == "directional_image_candidates":
            table = table.drop(["raster_id", "attempt_id"])
        compare_candidates(reference, name, table, keys, parquet=name.startswith("directional_"))
        if name == "directional_image_candidates":
            continue
        data = table.to_pandas()
        if name == "directional_observations":
            results.update(observations=len(data), direction_frame_candidates=int(data.direction_frame_candidate.sum()),
                           direction_without_position=int((data.direction_frame_candidate & ~data.position_pass).sum()),
                           heading_conflicts=int(data.heading_conflict.sum()), H_donor_recovered=int(data.H_donor.notna().sum()),
                           C_donor_recovered=int(data.C_donor.notna().sum()), manual_star_flipped=int(data.M_star_flipped.sum()),
                           manual_star_corroborated=int(data.M_star_corroborated.sum()))
        elif name == "measurement_quality":
            withheld = table.filter(table["flag_manual_length_inconsistent"])
            compare_candidates(reference, "manual_length_withheld", withheld, keys)
            results["manual_length_withheld"] = len(withheld)
        elif name == "matched_frame_validation":
            agreement = data.ground_frame_agrees
            results.update(matched_pairs=len(data), strict_donor_pairs=int(data.strict_donor_candidate.sum()),
                           matched_frames_agree=int(agreement.eq(True).sum()))
            missing = int(agreement.isna().sum())
            disagree = int(agreement.eq(False).sum())
        elif name == "location_donor_candidates":
            results["location_unconfirmed"] = int((data.location_review_candidate & data.identity_agreement.eq("")).sum())
    for key, value in results.items():
        require(value == summary[key], "Recovery summary differs for "+key)
    results.update(matched_frames_unavailable=missing, matched_frames_disagree=disagree)
    print(f"Matched v0.3.0 recovery | {results['matched_pairs']:,} pairs | "
          f"{results['matched_frames_agree']:,} agree | {disagree:,} disagree | {missing:,} unavailable", flush=True)
    return {"recovery_"+k:v for k,v in results.items()}
