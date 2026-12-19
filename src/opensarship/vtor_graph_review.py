"""Aggregate graph and reconciliation review; raw IDs stay in local products."""
from pathlib import Path
import tempfile

import pandas as pd

from . import acquisition as acq, vtor_graph as vg
from .pipeline import sha256_file
from .split_exports import digest, read_json, verify_manifest, write_json

SCHEMA = "opensarship-vtor-graph-review-v1"


def build_report(root, product):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    root, product = Path(root).resolve(), Path(product)
    verify_manifest(product, vg.SCHEMA)
    identity = dict(schema=SCHEMA, version=vg.VERSION, graph_manifest=sha256_file(product / "manifest.json"),
                    generator=sha256_file(Path(__file__)), matplotlib=matplotlib.__version__)
    parent = acq.filesystem_path(root / "reports/vtor_graph" / vg.VERSION)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / digest(identity)
    if dest.exists():
        verify_manifest(dest, SCHEMA)
        return dest

    def read(name, columns=None):
        return pd.read_parquet(product / (name + ".parquet"), columns=columns)

    n = read("nodes", ["node_type"])
    e = read("edges", ["relation", "status"])
    p = read("pair_reviews", ["legacy_blocks", "conditioned_fields", "identity_status", "temporal_status",
                              "same_take", "same_scene", "simultaneous_position_status", "exact_position_block", "temporal_disposition"])
    c = read("components", ["status", "vessel_candidates", "observations", "mmsi_history", "distinct_imo",
                            "distinct_mmsi", "repeated_scene", "simultaneous_position_difference"])
    d = read("static_donors", ["recipient_id", "field", "scope", "donor_take_id", "donor_source_hash"])
    audit = read("blocking_audit")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp) / dest.name
        stage.mkdir()

        def counts(df, fields, name):
            out = df.groupby(fields, dropna=False).size().rename("count").reset_index()
            out.to_csv(stage / (name + ".csv"), index=False)
            return out

        counts(n, ["node_type"], "node_population")
        counts(e, ["relation", "status"], "relationship_population")
        p = p.assign(conditioned=p.conditioned_fields.ne(""), prior=p.legacy_blocks.ne(""))
        counts(p, ["identity_status", "conditioned", "prior"], "candidate_identity_counts")
        counts(p, ["temporal_status", "temporal_disposition", "same_take", "same_scene", "simultaneous_position_status", "exact_position_block"], "temporal_review_counts")
        counts(c, ["status", "mmsi_history", "distinct_imo", "distinct_mmsi"], "component_history_counts")
        counts(c, ["status", "vessel_candidates", "observations"], "component_size_counts")
        audit.to_csv(stage / "conditioned_blocking_audit.csv", index=False)
        counts(d, ["field", "scope"], "static_donor_links")
        # Distinct source hashes / takes are recorded support, not independent
        # measurements. Duplicated payloads do not become new ground truth.
        support = d.groupby(["recipient_id", "field", "scope"], dropna=False).agg(
            other_takes=("donor_take_id", "nunique"), source_hashes=("donor_source_hash", "nunique")).reset_index()
        counts(support, ["field", "scope", "other_takes", "source_hashes"], "static_support_counts")

        def bar(ax, series, title):
            ax.barh(series.index.astype(str), series.values)
            ax.set(title=title, xlabel="Count")
            ax.invert_yaxis()

        fig, axes = plt.subplots(1, 2, figsize=(13, 6), constrained_layout=True)
        bar(axes[0], n.node_type.value_counts(), "Graph nodes by source relation")
        bar(axes[1], c.status.value_counts(), "Vessel component review status")
        fig.suptitle("VTOR graph population — no automatic membership acceptance")
        fig.savefig(stage / "graph_population.png", dpi=150)
        plt.close(fig)

        fig, axes = plt.subplots(1, 2, figsize=(13, 6), constrained_layout=True)
        bar(axes[0], p.identity_status.value_counts(), "Pair identity evidence")
        bar(axes[1], p.temporal_status.value_counts(), "Temporal review (not new Time membership)")
        fig.savefig(stage / "identity_temporal_review.png", dpi=150)
        plt.close(fig)

        fig, axes = plt.subplots(1, 2, figsize=(14, 6), constrained_layout=True)
        bar(axes[0], audit[audit.field.ne("exact_ais_time_position")].set_index("field").new_pairs, "New conditioned pairs per field (overlapping)")
        bar(axes[1], support.groupby("field").size().sort_values(ascending=False), "Missing recipient-field support by scope")
        fig.suptitle("Intrinsic candidate discovery and potential static evidence")
        fig.savefig(stage / "conditioned_static_support.png", dpi=150)
        plt.close(fig)
        write_json(stage / "summary.json", read_json(product / "summary.json"))
        write_json(stage / "manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                                                files={p.name: sha256_file(p) for p in sorted(stage.iterdir())}))
        verify_manifest(stage, SCHEMA)
        acq.publish_directory(stage, dest)
    print("VTOR graph review:", dest, flush=True)
    return dest
