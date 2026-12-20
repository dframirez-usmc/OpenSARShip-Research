"""Private comparison of read-only Catalog and unsplit VQA consumers."""
from collections import Counter
import hashlib
from itertools import islice
from pathlib import Path
import re

import pandas as pd
import pyarrow as pa

from . import vqa, vtor_build as vb, vtor_comparison as vc
from .split_exports import digest, membership_digest, plain, read_partition, require, verify_manifest, SCHEMA
from .vtor_queries import Catalog


def compare_queries(current, legacy):
    roster = current.all_targets()
    features = current.read("metadata.target_features", ["observation_id", "in_measurement_view"])
    require(roster.target_id.is_unique and features.observation_id.is_unique
            and set(roster.target_id) == set(features.observation_id)
            and membership_digest(roster.target_id) == current.index["roster"]["target_ids_sha256"]
            and membership_digest(features.loc[features.in_measurement_view, "observation_id"])
            == current.index["cohort"]["target_ids"], "Catalog coverage differs")
    candidate = current.targets(scope="candidate")
    accepted = current.targets(scope="accepted")
    pd.testing.assert_frame_equal(accepted, legacy.targets(scope="accepted"), check_exact=True)
    pd.testing.assert_frame_equal(candidate, legacy.targets(scope="candidate"), check_exact=True)
    require(accepted.empty and candidate.target_id.is_unique and set(candidate.target_id) == set(roster.target_id),
            "Candidate coverage or accepted membership changed")
    event = candidate.groupby("event_id").product_type.nunique().idxmax()
    vessel = candidate.groupby("vessel_id").event_id.nunique().idxmax()
    for method, args, kwargs in (("vessel_history", (vessel,), dict(scope="candidate")),
                                 ("event_comparison", (event,), dict(scope="candidate")),
                                 ("identity_conflicts", (), {}), ("unresolved_associations", (), {})):
        pd.testing.assert_frame_equal(getattr(current, method)(*args, **kwargs),
                                      getattr(legacy, method)(*args, **kwargs), check_exact=True)
    target = candidate.loc[candidate.event_id.eq(event), "target_id"].iloc[0]
    tables = current.source_evidence(target)
    prior = legacy.source_evidence(target)
    require(tables.keys() == prior.keys(), "Source trace table set differs")
    for name in tables:
        pd.testing.assert_frame_equal(tables[name], prior[name], check_exact=True)
    evidence = current.enhancement_evidence(target)
    require(set(evidence["metadata.image_eligibility"].image_id) ==
            set(tables["rasters"].loc[tables["rasters"].kind.eq("native"), "raster_id"]), "Image ownership differs")
    raster = tables["rasters"].sort_values("kind").iloc[0].raster_id
    pd.testing.assert_frame_equal(current.raster_ancestry(raster), legacy.raster_ancestry(raster), check_exact=True)
    return dict(canonical_targets=len(roster), omitted_targets=int(roster.omitted.sum()), candidate_paths=len(candidate),
                accepted_paths=len(accepted), source_tables_equal=len(tables), enhancement_tables_read=len(evidence))


def vqa_projection(frame, input_id):
    """Replay the current registry in bounded output batches. No output directory or pixel reads."""
    selection = (vqa.DEFAULT_REPRESENTATIONS, vqa.POLARIZATIONS)
    support, classes, omissions = vqa.classification_support({"all": frame}, *selection)
    stats = dict(physical_images=0, selected_images=0, samples=0, image_skips=Counter(),
                 fields={}, evidence=Counter(), observations_with_samples=set(), images_with_samples=set())
    rows = vqa.generate_rows(frame, "all", input_id, *selection, False, stats, support=support)
    payload = hashlib.sha256()
    schema = vqa._schema()
    while batch := list(islice(rows, 4096)):
        payload.update(pa.RecordBatch.from_pylist(batch, schema=schema).serialize())
    skipped = sum(sum(x["skipped"].values()) for x in stats["fields"].values())
    require(stats["samples"] > 0 and stats["samples"] + skipped == stats["selected_images"]*len(vqa.OBSERVED_FIELDS)
            and stats["physical_images"] == stats["selected_images"] + sum(stats["image_skips"].values()),
            "VQA projection accounting differs")
    return dict(samples=stats["samples"], skipped=skipped, images=stats["physical_images"],
                singleton_omissions=len(omissions), payload=payload.hexdigest(),
                accounting=digest(plain([stats, classes, omissions])))


def validate(root, version, run):
    root = Path(root).resolve()
    stages = vb.Stages()
    with stages("Reviewed VTOR snapshot"):
        current = Catalog.from_parity(root, run, version)
        _, parity = vb.receipt(root, version, run, "vtor-parity")
        local = parity["local"]
        anchor, _, _ = vc.audit(root, version, local["audit_run"])
        require(digest(anchor) == parity["digests"]["baseline"] and anchor["roster"] == current.index["roster"],
                "Original audit binding differs")
        hashes = dict(anchor["parents"], vessel=anchor["vessel"])
        paths = {k:vb.select(root/"enhancements/metadata"/module.__name__.split(".")[-1]/module.VERSION, hashes[k])
                 for k,module in vb.AUDITED.items()}
        directory = paths.pop("vessel")
        legacy = Catalog(directory, vb.vv.Parents(**paths))
        print("Reviewed snapshot:", current.snapshot, flush=True)
    with stages("Catalog coverage, membership and source traces"):
        metrics = compare_queries(current, legacy)
        print(f"Verified {metrics['canonical_targets']:,} targets and {metrics['candidate_paths']:,} candidate paths", flush=True)
    with stages("Induced vessel and event graph"):
        graph = current.graph(node_types={"observations", "vessel_times", "encounters", "vessels"})
        metrics.update(induced_nodes=len(graph), induced_edges=graph.number_of_edges())
        print(f"Verified {len(graph):,} nodes and {metrics['induced_edges']:,} keyed edges", flush=True)
        del graph
    with stages("Unsplit measurement and nested image records"):
        original = vb.select(root/"enhancements/vqa_inputs"/version, anchor["unsplit"])
        native = current.paths["measurements"]
        old, new = [verify_manifest(p, SCHEMA) for p in (original, native)]
        require(old["counts"]["all"] == new["counts"]["all"] and
                all(old[k] == new[k] for k in ("columns", "json_columns")), "Unsplit decoding differs")
        n = vc.compare(original/"all.parquet", native/"all.parquet", "unsplit")
        print(f"Matched {n:,} rows and {len(new['columns'])} fields", flush=True)
        metrics.update(measurement_fields=len(new["columns"]), processing_targets=n)
    # Hold the input namespace fixed so sample IDs test image, field and registry identity.
    with stages("Unsplit VQA from the audited input"):
        reference = vqa_projection(read_partition(original, "all")[0], old["identity_sha256"])
    with stages("Unsplit VQA from VTOR"):
        result = vqa_projection(current.measurements(), old["identity_sha256"])
        require(result == reference and result["images"] == current.index["cohort"]["images"],
                "VQA sample values, membership, omissions or provenance differ")
        metrics.update(vqa_samples_equal=result["samples"], skipped_pairs=result["skipped"],
                       singleton_omissions=result["singleton_omissions"], processing_images=result["images"])
        print(f"Matched {n:,} targets and {result['samples']:,} VQA samples", flush=True)
    return dict(metrics=metrics, digests=dict(snapshot=vb.fingerprint(current.snapshot), baseline=digest(anchor),
                vqa_rows=result["payload"], vqa_accounting=result["accounting"], input_namespace=old["identity_sha256"]),
                local=dict(parity_run=run, audit_run=local["audit_run"], candidate_run=local["candidate_run"],
                           stage_seconds=stages.seconds, snapshot=str(vb.acq.ordinary_path(current.snapshot)),
                           vqa_version=vqa.VERSION, split_comparison="deferred", cleanup_authorized=False))


def replay(root, version, run, stages):
    """Check one native projection against the prior two-input consumer comparison."""
    with stages("Consumer receipt and retained VTOR snapshot"):
        report, step = vb.receipt(root, version, run, "vtor-consumers")
        local, hashes = step["local"], step["digests"]
        parity_id = local["parity_run"]
        _, parity = vb.receipt(root, version, parity_id, "vtor-parity")
        current = Catalog.from_parity(root, parity_id, version)
        require(all(local[k] == parity["local"][k] for k in ("audit_run", "candidate_run"))
                and hashes["baseline"] == parity["digests"]["baseline"]
                and hashes["snapshot"] == parity["digests"]["candidate"] == vb.fingerprint(current.snapshot)
                and re.fullmatch("[0-9a-f]{64}", hashes["input_namespace"])
                and local["vqa_version"] == vqa.VERSION, "Consumer binding differs. Repeat vtor-consumers")
        print("Reviewed snapshot:", current.snapshot, flush=True)
    with stages("Replay unsplit VQA from VTOR"):
        frame = current.measurements()
        result = vqa_projection(frame, hashes["input_namespace"])
        metrics = dict(processing_targets=len(frame), processing_images=result["images"],
                       vqa_samples_equal=result["samples"], skipped_pairs=result["skipped"],
                       singleton_omissions=result["singleton_omissions"])
        require(result["payload"] == hashes["vqa_rows"] and result["accounting"] == hashes["vqa_accounting"]
                and all(step["metrics"][k] == v for k,v in metrics.items())
                and len(frame) == current.index["cohort"]["targets"]
                and result["images"] == current.index["cohort"]["images"],
                "VQA replay differs from consumer receipt")
        print(f"Matched {result['samples']:,} samples and {result['skipped']:,} skipped pairs", flush=True)
    return dict(metrics=metrics, digests=dict(hashes),
                local=dict(consumer_run=run, consumer_commit=report["commit"], parity_run=parity_id,
                           audit_run=local["audit_run"], candidate_run=local["candidate_run"],
                           vqa_version=vqa.VERSION, stage_seconds=stages.seconds,
                           split_comparison="deferred", cleanup_authorized=False))
