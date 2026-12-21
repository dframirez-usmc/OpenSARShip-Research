"""Local downstream checks. Never solve, stage, import or rewrite a split."""
from collections import Counter
import hashlib
from itertools import islice

import pyarrow as pa

from . import vqa
from .layout import read_split_lock
from .pipeline import sha256_file
from .split_exports import digest, membership_digest, plain, read_partition, require, verify_manifest, SCHEMA
from .vtor_queries import Catalog


def vqa_projection(frame, input_id, *, dataset_root=None):
    """Replay the current registry in bounded output batches. Optionally check selected source bytes."""
    return project({"all":frame}, input_id, dataset_root=dataset_root)["all"]


def project(frames, input_id, *, dataset_root=None):
    selection = (vqa.DEFAULT_REPRESENTATIONS, vqa.POLARIZATIONS)
    support, classes, omissions = vqa.classification_support(frames, *selection)
    members = {s:set(f.observation_id) for s,f in frames.items()}
    population = set().union(*members.values())
    return {split:project_partition(frame, split, input_id, selection, support, classes,
                                   [r for r in omissions if r["split"] == split], dataset_root,
                                   population - members[split])
            for split,frame in frames.items()}


def project_partition(frame, split, input_id, selection, support, classes, omissions, dataset_root, opposite):
    stats = dict(physical_images=0, selected_images=0, samples=0, image_skips=Counter(),
                 fields={}, evidence=Counter(), observations_with_samples=set(), images_with_samples=set())
    rows = vqa.generate_rows(frame, split, input_id, *selection, False, stats, support=support, dataset_root=dataset_root)
    payload = hashlib.sha256()
    schema = vqa._schema()
    while batch := list(islice(rows, 4096)):
        if split != "all":
            require(all(donor not in opposite for row in batch for donor in row["donor_observation_ids"]),
                    "VQA donor crosses frozen partitions")
        payload.update(pa.RecordBatch.from_pylist(batch, schema=schema).serialize())
    skipped = sum(sum(x["skipped"].values()) for x in stats["fields"].values())
    require(stats["samples"] > 0 and stats["samples"] + skipped == stats["selected_images"]*len(vqa.OBSERVED_FIELDS)
            and stats["physical_images"] == stats["selected_images"] + sum(stats["image_skips"].values()),
            "VQA projection accounting differs")
    return dict(samples=stats["samples"], skipped=skipped, images=stats["physical_images"],
                singleton_omissions=len(omissions), payload=payload.hexdigest(),
                accounting=digest(plain([stats, classes, omissions])))


def coverage(current):
    roster = current.all_targets()
    features = current.read("metadata.target_features", ["observation_id", "in_measurement_view"])
    require(roster.target_id.is_unique and features.observation_id.is_unique
            and set(roster.target_id) == set(features.observation_id)
            and membership_digest(roster.target_id) == current.index["roster"]["target_ids_sha256"]
            and membership_digest(features.loc[features.in_measurement_view, "observation_id"])
            == current.index["cohort"]["target_ids"], "Catalog coverage differs")
    candidate = current.targets(scope="candidate")
    accepted = current.targets(scope="accepted")
    require(accepted.empty and candidate.target_id.is_unique and set(candidate.target_id) == set(roster.target_id),
            "Candidate coverage or accepted membership changed")
    return dict(canonical_targets=len(roster), candidate_paths=len(candidate), accepted_paths=len(accepted))


def raster_index(catalog):
    """Check source ownership and both steps of each SLC transformation."""
    rows = catalog.read("structural.rasters", ["raster_id", "observation_id", "native_image_id", "kind", "sha256"])
    assets = {r.raster_id:r for r in rows.itertuples(index=False)}
    require(len(assets) == len(rows), "Duplicate raster")
    linked = set()
    for row in catalog.read("structural.raster_lineage").itertuples(index=False):
        child, parent = assets[row.child_raster_id], assets[row.parent_raster_id]
        require(child.observation_id == parent.observation_id and child.raster_id != parent.raster_id,
                "Raster lineage crosses targets")
        if child.kind == "native":
            require(parent.kind == "native" and row.relation == "source_image_association", "Invalid native parent")
            continue
        expected = {"ground_plane_full":"native", "ground_plane_compact":"ground_plane_full"}
        require(child.raster_id not in linked and row.relation == "derived_from"
                and child.native_image_id == parent.native_image_id
                and expected.get(child.kind.removesuffix("_debug")) == parent.kind, "Invalid derived raster ancestry")
        linked.add(child.raster_id)
    native = {k:(v.observation_id, v.sha256) for k,v in assets.items() if v.kind == "native"}
    require(len(native) + len(linked) == len(assets) and all(assets[k].native_image_id == k for k in native),
            "Incomplete raster ancestry")
    return native, len(linked)


def check_isolation(groups, edges, test, train):
    """Apply the static vessel protocol, including repeated exact-content witnesses."""
    require(train and test and not train.intersection(test), "Empty or overlapping partition")
    sides = {}
    def track(key, target):
        if target in test or target in train:
            require(sides.setdefault(key, target in test) == (target in test),
                    "Frozen split leakage through "+key[0])
    for row in groups.itertuples(index=False):
        if row.group_kind in {"canonical_observation_id", "vessel_candidate_group_id", "split_group_vessel_id"}:
            track((row.group_kind, row.group_id), row.observation_id)
    for row in edges.itertuples(index=False):
        if row.constraint_type == "exact_content":
            for target in (row.observation_id_a, row.observation_id_b):
                track(("exact_content", row.evidence_id), target)


def check_export(directory, test, train, images):
    """Compare the lock and both physical partitions with the processing cohort."""
    manifest = verify_manifest(directory, SCHEMA)
    identity = manifest["identity"]
    require(identity["split_lock_sha256"] == sha256_file(directory/"static_split_lock.json")
            and identity["test_membership_sha256"] == membership_digest(test), "Split lock binding differs")
    seen, frames = set(), {}
    for split, expected in (("train", train), ("test", test)):
        frame, _ = read_partition(directory, split)
        require(set(frame.observation_id) == expected, "Partition membership differs")
        before = len(seen)
        for oid, records in zip(frame.observation_id, frame.image_records):
            require(records, "Empty partition target")
            for im in records:
                key = im["image_id"]
                require(key not in seen and images.get(key) == (oid, im["benchmark"]["file_sha256"])
                        and im["compiled"]["observation_id"] == oid, "Partition image binding differs")
                seen.add(key)
        require(len(seen)-before == manifest["counts"][split]["images"], "Partition counts differ")
        frames[split] = frame.sort_values("observation_id")
    require(seen == images.keys(), "Split image coverage differs")
    return project(frames, directory.name)


def compare_frozen_vqa(catalog, directory, test, train, images):
    # Keep only one complete decoded cohort resident at a time. Fix both the
    # sample ID namespace and target order to compare scientific content.
    reference = check_export(directory, test, train, images)
    data = catalog.measurements()
    partitions = {split:data.loc[data.observation_id.isin(ids)].assign(split=split).sort_values("observation_id")
                  for split,ids in (("train",train), ("test",test))}
    require(project(partitions, directory.name) == reference, "Frozen VQA rows or accounting differ")
    return reference


def frozen_splits(root, catalog, targets, images):
    locks = set()
    for parent in (root/"enhancements/outputs/prepared", root/"outputs/prepared"):
        for pattern in ("benchmark", "benchmark_versions/*"):
            locks.update(parent.glob("run-*/"+pattern+"/static_split_lock.json"))
    exports = root/"outputs/experimental_split"
    products = {p.parent for pattern in ("manifest.json", "static_split_lock.json", "train.parquet", "test.parquet")
                for p in exports.glob("*/*/*/"+pattern)}
    locks.update(d/"static_split_lock.json" for d in products)
    checked, projections = {}, {}
    if locks:
        groups = catalog.read("metadata.group_members")
        edges = catalog.read("metadata.constraint_edges", filters=[("constraint_type", "=", "exact_content")])
        for path in sorted(locks):
            test = set(read_split_lock(path)["test_observation_ids"])
            require(test <= targets, "Frozen TEST outside VTOR processing cohort")
            train = targets - test
            key = membership_digest(test)
            if key not in checked:
                check_isolation(groups, edges, test, train)
                checked[key] = dict(test=len(test), train=len(train))
            if path.parent in products:
                projections[path.parent.name] = compare_frozen_vqa(catalog, path.parent, test, train, images)
                print("Matched TRAIN and TEST VQA rows, provenance and skip accounting", flush=True)
    return dict(locks=len(locks), exports=len(products), memberships=checked, vqa=projections)


def readiness(root, snapshot, stages):
    with stages("VTOR coverage and raster ancestry"):
        catalog = Catalog.from_snapshot(snapshot)
        metrics = coverage(catalog)
        native, metrics["derived_rasters"] = raster_index(catalog)
        print(f"Verified {metrics['canonical_targets']:,} targets and {len(native):,} native images")
    with stages("Induced vessel and event graph"):
        graph = catalog.graph(node_types={"observations", "vessel_times", "encounters", "vessels"})
        metrics.update(induced_nodes=len(graph), induced_edges=graph.number_of_edges())
        del graph
    with stages("Unsplit VQA and source image verification"):
        frame = catalog.measurements()
        targets = set(frame.observation_id)
        images = {}
        for oid, records in zip(frame.observation_id, frame.image_records):
            for im in records:
                key = im["image_id"]
                binding = (oid, im["benchmark"]["file_sha256"])
                require(key not in images and native.get(key) == binding, "VTOR image binding differs")
                images[key] = binding
        cohort = catalog.index["cohort"]
        require(membership_digest(targets) == cohort["target_ids"]
                and membership_digest(images) == cohort["image_ids"], "VTOR measurement membership differs")
        projection = vqa_projection(frame, catalog.paths["measurements"].name, dataset_root=root/"dataset")
        del frame
        metrics.update(vqa_samples=projection["samples"], vqa_skipped=projection["skipped"],
                       singleton_omissions=projection["singleton_omissions"])
        print(f"Verified {projection['samples']:,} samples and {projection['skipped']:,} skipped pairs")
    with stages("Frozen split membership and leakage") as outcome:
        frozen = frozen_splits(root, catalog, targets, images)
        metrics.update(frozen_locks=frozen["locks"], split_exports=frozen["exports"],
                       frozen_populations=len(frozen["memberships"]))
        outcome.skipped = not frozen["locks"]
        frozen["membership_status"] = "SKIPPED" if outcome.skipped else "PASSED"
        frozen["partition_vqa_status"] = "PASSED" if frozen["exports"] else "SKIPPED"
        if outcome.skipped:
            summary = "SKIPPED | No frozen split found. Only unsplit checks apply."
        elif not frozen["exports"]:
            summary = f"Checked {frozen['locks']} locks. SKIPPED | No TRAIN/TEST exports to compare."
        else:
            summary = f"Checked {frozen['locks']} locks and matched VQA for {frozen['exports']} exports."
    return dict(metrics=metrics, frozen=frozen, summary=summary, vqa_version=vqa.VERSION,
                digests=dict(vqa_rows=projection["payload"], vqa_accounting=projection["accounting"],
                             frozen_memberships=digest(frozen["memberships"]), frozen_vqa=digest(frozen["vqa"])))
