"""Read-only independent audit of a frozen v0.20 benchmark and its VTOR evidence.

Do not call the split builder or its grouping/assignment implementation. The
five-stage scientific pipeline remains unchanged; this consumer checks outputs.
"""
from collections import Counter, defaultdict
import csv
import math
from pathlib import Path
import tempfile

import networkx as nx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, dataset_model as dm, vqa, vtor_build as vb, vtor_canonical as vc
from . import __version__
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, membership_digest, read_json, require, verify_manifest, write_json

SCHEMA = "opensarship-benchmark-audit-v1"
SPLIT_SCHEMA = "opensarship-vqa-stratified-split-v1"
GROUP_KINDS = {"canonical_observation_id", "vessel_candidate_group_id", "split_group_vessel_id"}
PARTITIONS = ("train", "test")
BATCH_SIZE = 4096


class EvidenceGraph:
    """Independent graph traversal with explicit, typed witness edges.

    Star edges are a compact representation of common-key equivalence, not
    assertions of pairwise physical vessel identity.
    """
    def __init__(self, ids):
        ids = list(ids)
        require(ids and len(set(ids)) == len(ids) and all(ids), "Invalid canonical roster")
        self.graph = nx.Graph()
        self.graph.add_nodes_from(ids)
        self.edges = set()
        self.keys = {}

    def link(self, kind, key, a, b):
        require(a in self.graph and b in self.graph, "Unknown leakage witness endpoint")
        require(key is not None, "Missing leakage witness key")
        if a != b:
            a, b = sorted((a, b))
            self.graph.add_edge(a, b)
            self.edges.add((kind, str(key), a, b))

    def member(self, kind, key, oid):
        require(oid in self.graph and key is not None, "Invalid protected membership")
        first = self.keys.setdefault((kind, key), oid)
        self.link(kind, key, first, oid)

    def components(self):
        result = {}
        for members in nx.connected_components(self.graph):
            key = min(members)
            result.update((oid, key) for oid in members)
        return result


def graph_from_catalog(canonical, layers):
    columns = ["observation_id", "vessel_candidate_id", "time_candidate_id", "scene_id",
               "data_take_group_id", "sar_datetime_utc", "product_type", "legacy_vessel_group_id", "legacy_event_id"]
    records = pq.read_table(canonical / "observations.parquet", columns=columns).to_pylist()
    by_id = {r["observation_id"]: r for r in records}
    graph = EvidenceGraph(r["observation_id"] for r in records)
    for r in sorted(pq.read_table(canonical / "group_members.parquet").to_pylist(), key=lambda r: r["observation_id"]):
        if r["group_kind"] in GROUP_KINDS:
            graph.member(r["group_kind"], r["group_id"], r["observation_id"])
    for r in pq.read_table(canonical / "constraint_edges.parquet", filters=[("constraint_type", "=", "exact_content")]).to_pylist():
        graph.link("exact_content", r["evidence_id"], r["observation_id_a"], r["observation_id_b"])
    proposals = pq.read_table(layers["graph"] / "component_members.parquet", columns=["vessel_id", "component_id"]).to_pylist()
    by_vessel = {r["vessel_id"]: r["component_id"] for r in proposals}
    require(len(by_vessel) == len(proposals), "Duplicate strong-component vessel membership")
    for oid, r in sorted(by_id.items()):
        graph.member("strong_identifier_component", by_vessel[r["vessel_candidate_id"]], oid)
    return graph, by_id


class PartitionReader:
    """Compare against real output rows in bounded batches, across row groups."""
    def __init__(self, file, schema):
        parquet = pq.ParquetFile(file)
        require(parquet.schema_arrow.equals(schema), "Partition schema differs from ALL")
        self.batches = (pa.Table.from_batches([b]) for b in parquet.iter_batches(batch_size=BATCH_SIZE))
        self.pending = next(self.batches, None)
        self.count = 0

    def match(self, expected):
        while len(expected):
            require(self.pending is not None, "Partition missing expected rows")
            n = min(len(expected), len(self.pending))
            require(expected.slice(0, n).equals(self.pending.slice(0, n)), "Partition row values/order differ from ALL")
            self.count += n
            expected = expected.slice(n)
            self.pending = self.pending.slice(n) if n < len(self.pending) else next(self.batches, None)

    def finish(self):
        require(self.pending is None, "Partition has unexpected extra rows")
        return self.count


class TaskStatistics:
    def __init__(self):
        self.samples = Counter()
        self.observations = defaultdict(set)
        self.images = defaultdict(set)
        self.provenance = Counter()
        self.provenance_obs = defaultdict(set)
        self.labels = defaultdict(set)
        self.label_provenance = defaultdict(set)
        self.numeric = defaultdict(dict)
        self.representations = Counter()
        self.donor_samples = Counter()
        self.review_flags = Counter()

    def add(self, row, partition):
        field, oid, iid = row["source_field"], row["observation_id"], row["image"]["image_id"]
        task = vqa.REGISTRY[field]
        for split in ("all", partition):
            k = (field, split)
            p = (*k, row["provenance"])
            self.samples[k] += 1
            self.observations[k].add(oid)
            self.images[k].add(iid)
            self.provenance[p] += 1
            self.provenance_obs[p].add(oid)
            self.representations[(*k, row["image"].get("representation") or "unspecified")] += 1
            self.donor_samples[k] += bool(row["donor_observation_ids"])
            for flag in row["review_flags"]:
                self.review_flags[(*k, flag)] += 1
            if task["kind"] == "text":
                label = row["short_label"]
                require(isinstance(label, str) and label, "Invalid categorical target")
                self.labels[(field, label)].add(oid)
                self.label_provenance[(field, label, oid)].add(row["provenance"])
            else:
                value = row["short_label_numeric"]
                require(value is not None and math.isfinite(value), "Nonfinite quantitative answer")
                if task["kind"] == "angle":
                    require(0 <= value < 360, "Invalid circular quantitative answer")
                # Direction questions use image coordinates; physical/motion
                # scalars are observation-level. Retain distinct conflicting
                # values, report them separately, never silently average them.
                unit_id = iid if task["kind"] == "angle" else oid
                self.numeric[k].setdefault(unit_id, set()).add(value)

    def tables(self, graph_members, assignment):
        tasks, classes, provenance, numeric, bins, representations, flags = [], [], [], [], [], [], []
        for (field, split), n in sorted(self.samples.items()):
            k = (field, split)
            task = vqa.REGISTRY[field]
            tasks.append(dict(field=field, partition=split, kind=task["kind"], unit=task["unit"],
                              samples=n, observations=len(self.observations[k]), images=len(self.images[k]),
                              donor_linked_samples=self.donor_samples[k]))
        for (field, label), members in sorted(self.labels.items()):
            g = {graph_members[o] for o in members}
            train = sum(assignment[o] == "train" for o in members)
            test = len(members) - train
            classes.append(dict(source_field=field, label=label, observations=len(members), train=train,
                                test=test, independent_groups=len(g), status="both" if test else
                                "single_protected_group" if len(g) == 1 else "train_only_group_constraint"))
        for (field, split, p), count in sorted(self.provenance.items()):
            provenance.append(dict(field=field, partition=split, provenance=p, samples=count,
                                   observations=len(self.provenance_obs[(field, split, p)])))
        for (field, split, representation), count in sorted(self.representations.items()):
            representations.append(dict(field=field, partition=split, representation=representation, samples=count))
        for (field, split, flag), count in sorted(self.review_flags.items()):
            flags.append(dict(field=field, partition=split, review_flag=flag, samples=count))
        for field in sorted({k[0] for k in self.numeric}):
            angle = vqa.REGISTRY[field]["kind"] == "angle"
            def values(split):
                records = self.numeric.get((field, split), {})
                return np.array([next(iter(v)) for v in records.values() if len(v) == 1], dtype=float)
            all_values = values("all")
            edges = np.linspace(0, 360, 25) if angle else (np.histogram_bin_edges(all_values, bins=24) if len(all_values) else np.array([0., 1.]))
            for split in ("all", *PARTITIONS):
                records = self.numeric.get((field, split), {})
                a = values(split)
                row = dict(field=field, partition=split, unit=vqa.REGISTRY[field]["unit"],
                           weighting="image" if angle else "observation", units=len(records),
                           consistent_units=len(a), conflicting_units=len(records)-len(a),
                           minimum=None, p05=None, median=None, p95=None, maximum=None, mean=None, std=None,
                           circular_mean_deg=None, circular_resultant_length=None)
                if len(a):
                    if angle:
                        z = np.exp(1j*np.deg2rad(a)).mean()
                        row.update(circular_mean_deg=float(np.rad2deg(np.angle(z)) % 360) if abs(z) > 1e-12 else None,
                                   circular_resultant_length=float(abs(z)))
                    else:
                        row.update(zip(("minimum", "p05", "median", "p95", "maximum"), map(float, np.percentile(a,[0,5,50,95,100]))))
                        row.update(mean=float(a.mean()), std=float(a.std()))
                numeric.append(row)
                for i, count in enumerate(np.histogram(a, bins=edges)[0]):
                    bins.append(dict(field=field, partition=split, left=float(edges[i]), right=float(edges[i+1]),
                                     count=int(count), fraction=float(count/len(a)) if len(a) else 0.))
        return dict(task_statistics=tasks, class_coverage=classes, provenance=provenance,
                    numeric_statistics=numeric, numeric_histograms=bins, representations=representations, review_flags=flags)


def scan_partitions(vqa_dir, split_dir, assignment, graph):
    source = pq.ParquetFile(vqa_dir / "all.parquet")
    schema = source.schema_arrow
    readers = {s: PartitionReader(split_dir / (s+".parquet"), schema) for s in PARTITIONS}
    stats, seen, image_owners, obs = TaskStatistics(), set(), {}, set()
    ix = schema.get_field_index("split")
    columns = ["sample_id", "observation_id", "split", "source_field", "short_label", "short_label_numeric",
               "provenance", "donor_observation_ids", "review_flags", "image"]
    batches = source.iter_batches(batch_size=BATCH_SIZE)
    for batch in progress(batches, total=math.ceil(source.metadata.num_rows/BATCH_SIZE), desc="Audit ALL and partition row batches"):
        table = pa.Table.from_batches([batch])
        rows = table.select(columns).to_pylist()
        parts = []
        for r in rows:
            sid, oid, im = r["sample_id"], r["observation_id"], r["image"]
            require(r["split"] == "all" and sid and sid not in seen, "Duplicate or invalid ALL sample")
            require(oid in assignment and oid in graph.graph, "Sample observation absent from assignment or canonical roster")
            require(im["image_id"] and im["sha256"] and image_owners.setdefault(im["image_id"], (oid, im["sha256"])) == (oid, im["sha256"]),
                    "Invalid emitted image identity or owner")
            seen.add(sid); obs.add(oid); parts.append(assignment[oid])
            graph.member("emitted_image_sha256", im["sha256"], oid)
            for donor in r["donor_observation_ids"]:
                graph.link("answer_donor", r["source_field"], oid, donor)
            stats.add(r, assignment[oid])
        for split, reader in readers.items():
            expected = table.filter(pa.array([s == split for s in parts]))
            if len(expected):
                reader.match(expected.set_column(ix, schema.field(ix), pa.array([split]*len(expected))))
    counts = {s: reader.finish() for s, reader in readers.items()}
    require(obs == set(assignment) and sum(counts.values()) == len(seen) and all(counts.values()), "Partition population differs")
    return stats, counts, len(image_owners)


def verify_protection(graph, assignment, recorded):
    components = graph.components()
    split_sets = defaultdict(set)
    for oid, split in assignment.items():
        require(recorded[oid] == components[oid], "Recorded protected component differs from independent traversal")
        split_sets[components[oid]].add(split)
    require(all(len(s) == 1 for s in split_sets.values()), "Protected component crosses TRAIN/TEST")
    kinds = Counter(e[0] for e in graph.edges)
    return components, {k: dict(witness_edges=kinds[k], cross_partition_edges=0) for k in sorted(GROUP_KINDS | {
        "exact_content", "strong_identifier_component", "emitted_image_sha256", "answer_donor"})}


def diagnose_class(field, label, stats, graph, components, records, assignment):
    members = stats.labels.get((field, label), set())
    selected = {components[o] for o in members}
    groups = []
    nodes_by_group, edges_by_group = defaultdict(set), defaultdict(list)
    for oid, group in components.items():
        if group in selected:
            nodes_by_group[group].add(oid)
    for k, key, a, b in sorted(graph.edges):
        group = components[a]
        if group in selected:
            edges_by_group[group].append(dict(kind=k, witness_key=key, observation_a=a, observation_b=b))
    for group in sorted(selected):
        nodes = nodes_by_group[group]
        edges = edges_by_group[group]
        groups.append(dict(component_id=group, label_observations=len(nodes & members),
                           assigned_observations=sum(o in assignment for o in nodes), canonical_observations=len(nodes),
                           observations=[dict(records[o], partition=assignment.get(o), emits_requested_label=o in members,
                                             label_provenance=sorted(stats.label_provenance.get((field,label,o),set()))) for o in sorted(nodes)],
                           witness_edges=edges, witness_edge_counts=dict(Counter(e["kind"] for e in edges))))
    return dict(field=field, label=label, observations=len(members), protected_groups=len(groups), groups=groups,
                found=bool(members), interpretation="Connected by explicit leakage witnesses; shared keys are not proof of physical vessel identity. Unassigned nodes can bridge groups.")


def attach_identity_evidence(diagnostic, canonical, layers):
    """Trace actual source identifiers and pair review dispositions, not guesses."""
    groups = diagnostic["groups"]
    if not groups:
        return
    observation_group = {r["observation_id"]:g["component_id"] for g in groups for r in g["observations"]}
    ids = sorted(observation_group)
    vessel_groups = defaultdict(set)
    for g in groups:
        for r in g["observations"]:
            vessel_groups[r["vessel_candidate_id"]].add(g["component_id"])
    # Project and scan each relation once even when a common class occurs in
    # thousands of protected groups. Avoid rereading 400k pair reviews/group.
    identifiers, attributes, reviews_by_group, memberships = (defaultdict(list) for _ in range(4))
    for r in pq.read_table(canonical/"vessel_identifiers.parquet", filters=[("observation_id","in",ids)]).to_pylist():
        value = r.pop("value")
        r["value_sha256"] = digest(value) if value is not None else None
        identifiers[observation_group[r["observation_id"]]].append(r)
    attrs = pq.read_table(canonical/"vessel_attributes.parquet", filters=[("observation_id","in",ids),
                          ("field","in",["mt_elaborated_type","ais_ship_type_code","ais_ship_type_group","mt_length_overall_m","mt_width_extreme_m"])])
    for r in attrs.to_pylist():
        attributes[observation_group[r["observation_id"]]].append(r)
    reviews = pq.read_table(layers["graph"]/"pair_reviews.parquet", columns=["pair_id","observation_id_a","observation_id_b",
             "vessel_id_a","vessel_id_b","identity_status","mmsi_state","imo_state","name_state","callsign_state",
             "mt_type_state","same_scene","same_take","same_time","sar_dt_s","sar_distance_m","temporal_status","temporal_disposition"],
             filters=[("observation_id_a","in",ids),("observation_id_b","in",ids)])
    for r in reviews.to_pylist():
        g = observation_group[r["observation_id_a"]]
        if observation_group[r["observation_id_b"]] == g:
            reviews_by_group[g].append(r)
    for r in pq.read_table(layers["graph"]/"component_members.parquet",filters=[("vessel_id","in",sorted(vessel_groups))]).to_pylist():
        for g in vessel_groups[r["vessel_id"]]:
            memberships[g].append(r)
    for group in groups:
        g = group["component_id"]
        group["source_identifier_evidence"] = sorted(identifiers[g], key=lambda r:(r["observation_id"],r["field"]))
        group["source_type_and_dimensions"] = sorted(attributes[g],key=lambda r:(r["observation_id"],r["field"]))
        group["identity_pair_reviews"] = sorted(reviews_by_group[g],key=lambda r:r["pair_id"])
        group["strong_component_membership"] = sorted(memberships[g],key=lambda r:r["vessel_id"])
        group["distinct_candidate_vessels"] = len({r["vessel_candidate_id"] for r in group["observations"]})
        group["distinct_scenes"] = len({r["scene_id"] for r in group["observations"]})
        group["distinct_data_takes"] = len({r["data_take_group_id"] for r in group["observations"]})
        group["distinct_time_candidates"] = len({r["time_candidate_id"] for r in group["observations"]})


def resolve_inputs(root, receipt):
    """Validate exact paths, hashes and parent bindings; never choose newest output."""
    root = acq.filesystem_path(root.resolve())
    families = dict(canonical="enhancements/vtor/canonical", enhanced="enhancements/vtor/snapshots",
                    model="enhancements/vtor/models/enhanced", vqa="outputs/vqa", split="outputs/experimental_split")
    paths = {}
    for key, family in families.items():
        p = acq.filesystem_path(Path(receipt["local"][key]))
        require(acq.resolved_within(p, root/family), "Receipt path outside expected workspace: "+key)
        acq.check_plain(p); acq.check_plain(p/"manifest.json")
        require(sha256_file(p/"manifest.json") == receipt["digests"][key], "Receipt manifest hash differs: "+key)
        paths[key] = p
    model = verify_manifest(paths["model"], dm.SCHEMA)["identity"]
    require(model["mode"] == "enhanced" and set(model["components"]) == {"canonical", "enhanced"}, "Expected enhanced model")
    for key in ("canonical", "enhanced"):
        item = model["components"][key]
        require(item["sha256"] == receipt["digests"][key] and
                acq.resolved_within(root/vb.vtor.safe_relative(item["path"]), paths[key]) and
                acq.resolved_within(paths[key], root/vb.vtor.safe_relative(item["path"])), "Model parent differs")
    cm = vc.verify(paths["canonical"])
    _, layers = vb.components(root, paths["enhanced"])
    dm.verify_overlay(paths["canonical"], layers)
    vm = verify_manifest(paths["vqa"], vqa.SCHEMA)
    sm = verify_manifest(paths["split"], SPLIT_SCHEMA)
    require(set(vm["counts"]) == {"all"} and vm["identity"]["splits"] == ["all"] and
            vm["identity"]["input_mode"] == "enhancements" and
            vm["identity"]["input_manifest_sha256"] == sha256_file(layers["measurements"]/"manifest.json"), "VQA parent differs")
    require(all(sm["identity"][k+"_manifest"] == receipt["digests"][k] for k in ("canonical", "enhanced", "vqa")), "Split parent differs")
    return paths, layers, cm, vm, sm


def compare_receipts(current, previous):
    keys = sorted(set(current["digests"]) | set(previous["digests"]))
    differences = {k: dict(current=current["digests"].get(k), previous=previous["digests"].get(k))
                   for k in keys if current["digests"].get(k) != previous["digests"].get(k)}
    return dict(identical_digests=not differences, compared_digests=len(keys), differences=differences,
                identical_metrics=current["metrics"] == previous["metrics"],
                scope="Receipt comparison, not an independent cold reconstruction")


def csv_table(path, records):
    with path.open("w", encoding="utf-8", newline="") as f:
        if records:
            writer = csv.DictWriter(f, fieldnames=list(records[0]))
            writer.writeheader(); writer.writerows(records)


def audit(root, receipt, output, *, field="marinetraffic_taxonomy_type", label="Cargo Barge", previous=None):
    """Publish only a new report directory. Never mutate the audited artifacts."""
    from .benchmark_figures import render
    output = Path(output).resolve()
    report_root = Path(root).resolve()/"reports"
    require(acq.resolved_within(output, report_root) and output != report_root and not output.exists(),
            "Audit output must be a new directory under reports/")
    require(field in vqa.CLASSIFICATION_FIELDS and bool(label), "Choose a classification field and nonempty label")
    stages = vb.Stages()
    with stages("Audit exact manifests and VTOR parent bindings"):
        paths, layers, cm, vm, sm = resolve_inputs(Path(root), receipt)
        assignments = pq.read_table(paths["split"]/"assignments.parquet").to_pylist()
        assignment = {r["observation_id"]: r["split"] for r in assignments}
        recorded = {r["observation_id"]: r["component_id"] for r in assignments}
        require(len(assignment) == len(assignments) and set(assignment.values()) == set(PARTITIONS), "Invalid assignment table")
        lock = read_json(paths["split"]/"split_lock.json")
        require(lock["identity"] == sm["identity"], "Split lock identity differs")
        for s in PARTITIONS:
            ids = sorted(o for o, p in assignment.items() if p == s)
            require(lock[s+"_observation_ids"] == ids and sm["identity"][s+"_membership"] == membership_digest(ids), "Frozen membership differs")
        require(sm["identity"]["source_membership"] == membership_digest(assignment), "Source membership differs")
    with stages("Independently reconstruct protected groups and compare every VQA row"):
        graph, records = graph_from_catalog(paths["canonical"], layers)
        stats, counts, image_count = scan_partitions(paths["vqa"], paths["split"], assignment, graph)
        components, leakage = verify_protection(graph, assignment, recorded)
        require(sum(counts.values()) == vm["counts"]["all"]["samples"], "ALL manifest count differs")
        for s in PARTITIONS:
            require(sm["counts"][s] == dict(samples=counts[s], observations=sum(p == s for p in assignment.values())), "Split manifest counts differ")
    with stages("Characterize multitask support, provenance and acquisition overlap"):
        tables = stats.tables(components, assignment)
        coverage = read_json(paths["split"]/"coverage.json")
        require(tables["class_coverage"] == coverage["classes"] and all(r["train"] for r in tables["class_coverage"]), "Independent class coverage differs")
        require(all(r["observations"] >= vqa.CLASSIFICATION_MIN_SUPPORT for r in tables["class_coverage"]), "Singleton label emitted")
        groups = Counter(components[o] for o in assignment)
        sizes = Counter(groups.values())
        require(coverage["groups"] == len(groups) and coverage["largest_group"] == max(sizes) and
                coverage["observations"] == len(assignment) and coverage["samples"] == counts and
                all(coverage[s+"_groups"] == len({components[o] for o,p in assignment.items() if p == s}) for s in PARTITIONS) and
                coverage["actual_test_observations"] == sum(p == "test" for p in assignment.values()), "Protected group counts differ")
        tables["group_sizes"] = [dict(observations=n, groups=count) for n,count in sorted(sizes.items())]
        overlap = []
        for k in ("scene_id", "data_take_group_id"):
            sets = {s: {records[o][k] for o,p in assignment.items() if p == s and records[o][k]} for s in PARTITIONS}
            overlap.append(dict(unit=k, train=len(sets["train"]), test=len(sets["test"]), shared=len(sets["train"] & sets["test"])))
        tables["acquisition_overlap"] = overlap
        vcov = read_json(paths["vqa"]/"coverage.json")["all"]
        skips = []
        require(set(f for f,s in stats.samples if s == "all") <= set(vcov["fields"]), "VQA task inventory differs")
        for f, row in sorted(vcov["fields"].items()):
            require(row["created"] == stats.samples[(f,"all")] and row["observations"] == len(stats.observations[(f,"all")]) and
                    row["possible"] == row["created"] + sum(row["skipped"].values()), "VQA field accounting differs: "+f)
            require(row["provenance"] == {p:n for (field_,s,p),n in stats.provenance.items() if field_ == f and s == "all"}, "VQA provenance differs: "+f)
            skips.extend(dict(field=f, reason=reason, skipped_pairs=n) for reason,n in sorted(row["skipped"].items()))
            # Include entirely suppressed tasks and empty individual partitions.
            for s in ("all", *PARTITIONS):
                if not stats.samples[(f,s)]:
                    task = vqa.REGISTRY[f]
                    tables["task_statistics"].append(dict(field=f, partition=s, kind=task["kind"], unit=task["unit"],
                        samples=0, observations=0, images=0, donor_linked_samples=0))
        tables["task_statistics"].sort(key=lambda r:(r["field"],r["partition"]))
        require(sum(r["skipped_pairs"] for r in skips) == vm["counts"]["all"]["skipped_samples"], "VQA skips differ")
        tables["skip_reasons"] = skips
        diagnostic = diagnose_class(field, label, stats, graph, components, records, assignment)
        attach_identity_evidence(diagnostic, paths["canonical"], layers)
        comparison = compare_receipts(receipt, previous) if previous is not None else None
        metrics = dict(samples=sum(counts.values()), train_samples=counts["train"], test_samples=counts["test"],
                       observations=len(assignment), emitted_images=image_count, protected_groups=len(groups),
                       largest_protected_group=max(sizes), leakage_violations=0, classes=len(tables["class_coverage"]),
                       train_only_classes=sum(not r["test"] for r in tables["class_coverage"]),
                       diagnostic_observations=diagnostic["observations"], diagnostic_groups=diagnostic["protected_groups"])
        summary = dict(schema=SCHEMA, state="PASSED", metrics=metrics, leakage=leakage,
                       acquisition_overlap=overlap, seed=sm["identity"]["seed"], requested_test_fraction=sm["identity"]["test_fraction"],
                       actual_test_observation_fraction=sum(p=="test" for p in assignment.values())/len(assignment),
                       actual_test_sample_fraction=counts["test"]/sum(counts.values()), source_counts=cm["counts"],
                       upstream_digests=receipt["digests"], comparison=comparison,
                       limitations=["Leakage checks cover recorded witnesses, not unknown vessel identity or statistical independence.",
                                    "Acquisition overlap is reported, not prohibited by this benchmark.",
                                    "Manifest verification audits catalog bytes, not an independent rehash of the raw dataset.",
                                    "Numeric summaries weight physical values by observation and image-relative angles by image; conflicting units are excluded and counted."])
    with stages("Write publication figures, provenance tables and reproducibility receipt"):
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".audit-") as temp:
            stage = Path(temp)/"product"; stage.mkdir()
            for name, data in tables.items():
                csv_table(stage/(name+".csv"), data)
            write_json(stage/"class_group_diagnostic.json", diagnostic)
            write_json(stage/"audit_summary.json", summary)
            render(stage, tables)
            files = {p.name:sha256_file(p) for p in sorted(stage.iterdir())}
            import platform
            import matplotlib
            reproduction = dict(schema=SCHEMA, software_version=__version__, generator_sha256=sha256_file(Path(__file__)),
                                environment=dict(python=platform.python_version(), platform=platform.platform(), numpy=np.__version__,
                                                 pyarrow=pa.__version__, networkx=nx.__version__, matplotlib=matplotlib.__version__),
                                input_receipt_sha256=digest(receipt), prior_receipt_sha256=digest(previous) if previous is not None else None,
                                figure_generator_sha256=sha256_file(Path(__file__).with_name("benchmark_figures.py")),
                                upstream_digests=receipt["digests"], split_identity=sm["identity"], report_files=files,
                                diagnostic=dict(field=field,label=label), comparison=comparison)
            write_json(stage/"reproducibility_receipt.json", reproduction)
            require(not output.exists(), "Audit report appeared during construction")
            stage.rename(output)
    return dict(metrics=metrics, digests={"audit_summary":sha256_file(output/"audit_summary.json"),
                "reproducibility_receipt":sha256_file(output/"reproducibility_receipt.json")},
                local=dict(report_directory=str(output), diagnostic=str(output/"class_group_diagnostic.json"),
                           comparison=comparison, stage_seconds=stages.seconds))
