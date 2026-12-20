"""Typed evidence for every target, including those outside the measurement view."""
from collections import Counter
import json
from pathlib import Path
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, measurement_inputs as mi, observation_reconstruction as rec
from . import omitted_observations as om, source_taxonomies as tax
from .pipeline import load_tables, sha256_file, _verify_checkpoint
from .runtime import progress
from .research_catalog import numeric, research_image_catalog
from .split_exports import (canonical, digest, membership_digest, plain, read_json,
                            require, verify_manifest, write_json)

SCHEMA = "opensarship-vtor-metadata-v1"
# Dense source projections retain their checkpoint column types. Declare types
# for sparse relations so empty donor/reason tables have a stable schema.
SPECS = {
    "target_features": None, "mt_taxonomy": None, "identity_screening": None,
    "image_eligibility": None, "constraint_edges": None, "group_members": None,
    "class_claims": "observation_id source status informative:b category type raw_xml interpretation_json",
    "class_completions": "observation_id source category type provenance inferred:b status hierarchy:l source_namespace donor_ids:l translation_kind evidence_json",
    "static_completions": ("observation_id field unit raw_xml original:f original_valid:b normalization_status "
                           "value:f provenance recovery_status donor_support donor_takes:i donor_min:f donor_max:f "
                           "tolerance:f ground_truth_verified:b"),
    "completion_donors": ("observation_id field donor_id data_take_group_id observed_value:f "
                          "acquisition_time identity_match_basis:l"),
    "task_decisions": "observation_id scope task candidate:b",
    "decision_reasons": "entity_kind entity_id scope reason",
    "label_omissions": "observation_id field provenance review_required:b effective_value_json",
}


def table(name, rows):
    types = {"s": pa.string(), "l": pa.list_(pa.string()), "i": pa.int64(), "f": pa.float64(), "b": pa.bool_()}
    fields = [spec.split(":") for spec in SPECS[name].split()]
    columns = [[] for _ in fields]
    for row in rows:
        for col, value in zip(columns, row, strict=True):
            col.append(value)
    return pa.Table.from_arrays(columns, schema=pa.schema([(k, types[t[0] if t else "s"]) for k, *t in fields]))


def frame(data):
    return pa.Table.from_pandas(data, preserve_index=False).replace_schema_metadata(None)


def source_frames(root, cfg):
    directory, targets, images = om.load_omissions(root, cfg)
    data = load_tables(cfg, 7, ["df_compiled", "df_compiled_images"])
    return dict(taxonomy=tax.load_vessel_taxonomy_labels(root), reconstruction=rec.load_observation_reconstruction(root),
                omissions=directory, targets=targets, images=images, **data)


def classes(records, labels):
    for oid, row in records.items():
        evidence = row.taxonomy
        label = labels[oid]
        require(evidence["original"] == label.source_taxonomies and
                evidence["source_disagreement"] == label.source_disagreement, "Taxonomy claims differ")
        for source in tax.SOURCES:
            claim = evidence["original"][source]
            completed = evidence["completed"][source]
            value = completed["classification"] or {}
            for key in ("category", "type", "provenance", "inferred", "hierarchy_path"):
                expected = value.get(key) if key in ("category", "type") else completed[key]
                require(plain(getattr(label, source+"_taxonomy_"+key)) == expected,
                        f"Taxonomy completion differs for {oid}/{source}/{key}")
            for donor in completed["donor_observation_ids"]:
                require(donor != oid and donor in records and records[donor].vessel_candidate_group_id ==
                        row.vessel_candidate_group_id and
                        records[donor].taxonomy["original"][completed["source_namespace"]]["informative"],
                        "Unknown or inconsistent classification donor")
            yield oid, source, claim, completed


def static_rows(records, donors):
    for oid, row in records.items():
        require(set(row.static_attributes) == set(rec.STATIC_FIELDS), "Static field coverage differs")
        for field, (_, _, unit) in rec.STATIC_FIELDS.items():
            attr = row.static_attributes[field]
            c = attr["completed"]
            require(attr["unit"] == unit and c["ground_truth_verified"] is False, "Static policy differs")
            witnesses = c.get("donors", [])
            takes = {d["data_take_group_id"] for d in witnesses}
            require(bool(witnesses) == (c["provenance"] == "same_vessel_observed_donors")
                    and len(takes) == c.get("donor_data_take_count", 0)
                    and len(witnesses) == len({d["observation_id"] for d in witnesses}),
                    "Static donor support differs")
            for d in witnesses:
                donor = records.get(d["observation_id"])
                require(donor is not None and donor.data_take_group_id == d["data_take_group_id"]
                        and donor.data_take_group_id not in (None, row.data_take_group_id)
                        and donor.vessel_candidate_group_id == row.vessel_candidate_group_id
                        and donor.static_attributes[field]["original_valid"]
                        and donor.static_attributes[field]["original"] == d["observed_value"],
                        "Static donor is not an observed other-take witness")
                donors.append((oid, field, donor.observation_id, donor.data_take_group_id, d["observed_value"],
                               d["acquisition_time"], d["identity_match_basis"]))
            yield (oid, field, unit, attr["raw_xml"], attr["original"], attr["original_valid"],
                   attr["normalization_status"], c["value"], c["provenance"], attr["recovery_status"],
                   c.get("donor_support"), c.get("donor_data_take_count"), c.get("donor_min"),
                   c.get("donor_max"), c.get("consensus_tolerance"), c["ground_truth_verified"])


def decisions(obs, records):
    flags = sorted(k for k in obs if k.startswith("flag_task_") and k.endswith("_candidate"))
    for flag in flags:
        for oid, value in zip(obs.observation_id, obs[flag]):
            yield oid, "compiled", flag, plain(value)
    for oid, row in records.items():
        for task, value in sorted(row.task_candidates.items()):
            yield oid, "reconstruction", task, value


def omissions(targets, images):
    for kind, rows, flag in (("target", targets, "flag_observation_omitted"), ("image", images, "flag_image_omitted")):
        for row in rows.itertuples(index=False):
            key = row.observation_id if kind == "target" else row.image_id
            require(bool(len(row.omission_reasons)) == getattr(row, flag),
                    "Omission flag disagrees with reasons")
            for reason in row.omission_reasons:
                yield kind, key, "omission", reason
            if kind == "image" and row.flag_research_excluded:
                yield kind, key, "source_research", row.research_exclusion_reason
            if kind == "target" and row.identity_history_reason:
                for reason in row.identity_history_reason.split(";"):
                    yield kind, key, "identity_history", reason


def constraints(edges, records, directory):
    # Preserve repeated evidence even when both endpoints and the type coincide.
    keys = ["observation_id_a", "observation_id_b", "constraint_type", "evidence_id"]
    observed = Counter(edges[keys].itertuples(index=False, name=None))
    with (directory/"relations/split_constraint_edges.jsonl").open(encoding="utf-8") as stream:
        expected = Counter(tuple(r[k] for k in keys) for r in map(json.loads, stream))
    require(observed == expected, "Constraint witnesses differ")
    for a, b, _, _ in observed:
        require(a != b and a in records and b in records and records[a].split_group_id == records[b].split_group_id,
                "Orphan or cross-group constraint")
    return frame(edges[keys].assign(source_ordinal=range(len(edges))))


def relations(cfg, data, directory, cohort):
    obs, physical = data["df_compiled"], data["df_compiled_images"]
    targets, images = data["targets"], data["images"]
    labels = {r.observation_id: r for r in data["taxonomy"].itertuples(index=False)}
    records = {r.observation_id: r for r in data["reconstruction"].itertuples(index=False)}
    require(len(obs) == len(records) == len(data["reconstruction"]) == len(data["taxonomy"]) == len(targets)
            and set(records) == set(obs.observation_id) == set(labels) == set(targets.observation_id),
            "Incomplete target metadata")
    p9 = load_tables(cfg, 9, ["df_phase9_observation_eda", "df_mt_taxonomy"])
    p8 = load_tables(cfg, 8, ["df_image_characteristics", "df_image_research_eligibility"])
    p6 = load_tables(cfg, 6, ["df_split_constraint_edges"])
    features = obs[["observation_id", "xml_record_id", "scene_id", "flag_identity_conflict",
                    "flag_canonical_component_conflict", *rec.GROUP_FIELDS]].merge(
        p9["df_phase9_observation_eda"], on="observation_id", validate="one_to_one")
    require(len(features) == len(obs) == len(p9["df_phase9_observation_eda"]), "Incomplete Phase 9 coverage")
    for row in features.itertuples(index=False):
        r = records[row.observation_id]
        require(all(getattr(row, k) == getattr(r, k) for k in ("xml_record_id", "scene_id", *rec.GROUP_FIELDS)),
                "Target source or group differs")
    yield "constraint_edges", constraints(p6["df_split_constraint_edges"], records, directory)
    yield "group_members", frame(features.melt(id_vars="observation_id", value_vars=list(rec.GROUP_FIELDS),
                                               var_name="group_kind", value_name="group_id"))
    yield "mt_taxonomy", frame(p9["df_mt_taxonomy"])
    for key in ("object_status", "classification_availability", "native_patch_candidate"):
        features[key] = [getattr(records[k], key) for k in features.observation_id]
    features["rough_ais_candidate_json"] = [canonical(records[k].rough_ais_candidate) for k in features.observation_id]
    features["source_labels_json"] = [canonical(labels[k].source_labels) for k in features.observation_id]
    features["source_disagreement_json"] = [canonical(labels[k].source_disagreement) for k in features.observation_id]
    by_id = targets.set_index("observation_id")
    require(features.flag_identity_conflict.tolist() == by_id.loc[features.observation_id, "flag_identity_conflict"].tolist(),
            "Original identity flag differs")
    require([records[k].identity["flag_identity_conflict"] for k in features.observation_id] ==
            by_id.loc[features.observation_id, "flag_effective_identity_conflict"].tolist(), "Effective identity flag differs")
    features["flag_experiment_observation_usable"] = numeric(features.patch_area_px).gt(1) & ~features.observation_id.isin(
        targets.loc[targets.flag_observation_omitted, "observation_id"])
    eligible = p8["df_image_research_eligibility"]
    catalog = research_image_catalog(features, physical, p8["df_image_characteristics"], eligible,
                                     set(images.loc[images.flag_image_omitted, "image_id"]), dict(mi.POLICY))
    images = images.merge(eligible, on="image_id", validate="one_to_one").merge(
        catalog[["image_id", "observation_id", "flag_image_usable"]], on=["image_id", "observation_id"], validate="one_to_one")
    require(len(images) == len(physical) == len(eligible) == len(data["images"]), "Image metadata linkage differs")
    selected = images.loc[images.flag_image_usable.fillna(False)]
    active = set(selected.observation_id)
    require(membership_digest(active) == cohort["target_ids"] and membership_digest(selected.image_id) == cohort["image_ids"],
            "Processing membership differs from measurement view")
    features["in_measurement_view"] = features.observation_id.isin(active)
    yield "target_features", frame(features.drop(columns=list(rec.GROUP_FIELDS)))
    yield "identity_screening", frame(targets.assign(singleton_iteration=targets.singleton_iteration.astype("Int64")))
    yield "image_eligibility", frame(images)
    yield "decision_reasons", table("decision_reasons", omissions(targets, images))
    yield "label_omissions", table("label_omissions", (
        (row.observation_id, k, v["provenance"], v["review_required"], canonical(v["effective_value"]))
        for row in targets.itertuples(index=False) for k, v in sorted(json.loads(row.label_omissions_json).items())))
    yield "task_decisions", table("task_decisions", decisions(obs, records))
    claims, completed = [], []
    for oid, source, claim, c in classes(records, labels):
        original = claim["classification"] or {}
        value = c["classification"] or {}
        claims.append((oid, source, claim["status"], claim["informative"], original.get("category"),
                       original.get("type"), claim.get("raw_xml"), canonical(claim)))
        completed.append((oid, source, value.get("category"), value.get("type"), c["provenance"],
                          c["inferred"], c["completion_status"], c["hierarchy_path"], c["source_namespace"],
                          c["donor_observation_ids"], c.get("translation_kind"), canonical(c)))
    yield "class_claims", table("class_claims", claims)
    yield "class_completions", table("class_completions", completed)
    donors = []
    yield "static_completions", table("static_completions", static_rows(records, donors))
    yield "completion_donors", table("completion_donors", donors)


def build(root, cfg, inputs, cohort, data=None):
    """Compare every column against the verified sources on both creation and reuse."""
    if data is None:
        data = source_frames(root, cfg)
    base = root/"enhancements/metadata"
    directory = base/"observation_reconstruction"/("v"+rec.VERSION)
    parents = {"reconstruction": directory, "taxonomy": base/"vessel_taxonomy"/("v"+tax.VERSION),
               "omissions": data["omissions"]}
    source = read_json(inputs/"manifest.json")["identity"]
    hashes = {k: sha256_file(v/"manifest.json") for k,v in parents.items()}
    require(all(source[k+"_manifest_sha256"] == h for k,h in hashes.items()), "Stale metadata parents")
    identity = dict(schema=SCHEMA, parents=hashes, measurement_manifest=sha256_file(inputs/"manifest.json"),
                    constraints=_verify_checkpoint(cfg, 6)["checkpoint_sha256"], generator=sha256_file(Path(__file__)),
                    pandas=pd.__version__, pyarrow=pa.__version__)
    parent = acq.filesystem_path(root/"enhancements/vtor/metadata")
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent/digest(identity)
    cached = verify_manifest(dest, SCHEMA) if dest.exists() else None
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = dest if cached else Path(tmp)/dest.name
        if not cached:
            stage.mkdir()
        counts = {}
        for name, expected in progress(relations(cfg, data, directory, cohort), total=len(SPECS),
                                       desc="Verify VTOR metadata tables"):
            file = stage/(name+".parquet")
            if not cached:
                pq.write_table(expected, file, compression="zstd")
            require(pq.read_table(file).equals(expected), "Metadata source mismatch in "+name)
            counts[name] = len(expected)
        require(set(counts) == set(SPECS), "Metadata relation coverage differs")
        reasons = pq.read_table(stage/"decision_reasons.parquet", columns=["entity_kind", "reason"],
                                filters=[("scope", "=", "omission")])
        observed = Counter(zip(reasons["entity_kind"].to_pylist(), reasons["reason"].to_pylist()))
        summary = read_json(data["omissions"]/"summary.json")
        for kind, field in (("target", "observation_reason_counts"), ("image", "image_reason_counts")):
            require(Counter({r:n for (k,r),n in observed.items() if k == kind}) == Counter(summary[field]),
                    "Omission cause totals differ for "+kind)
        if cached:
            require(cached["counts"] == counts and set(cached["files"]) == {n+".parquet" for n in counts},
                    "Metadata manifest coverage differs")
        else:
            write_json(stage/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                       counts=counts, files={p.name:sha256_file(p) for p in sorted(stage.iterdir())}))
            verify_manifest(stage, SCHEMA)
            acq.publish_directory(stage, dest)
    print(f"Verified {len(counts)} metadata relations against source records", flush=True)
    return dest
