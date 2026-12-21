"""Read-only v0.19 comparison baseline. Never call a product builder here."""
from collections import Counter, defaultdict
import gzip
import json
import os
from pathlib import Path
import stat

import pyarrow.parquet as pq

from . import acquisition as acq, storage, vtor_vessel as vv
from .runtime import STAGE, progress
from .layout import read_split_lock
from .pipeline import _receipt, _verify_checkpoint, sha256_file
from .preparation import REQUIRED_ARCHIVES, REFERENCE, MANIFEST, LEGACY_REFERENCE
from .split_exports import digest, membership_digest, read_json, require

LOCK_NAMES = {"static_split_lock.json", "import_split_lock.json"}


def _walk(path, skip):
    """Never follow junctions. An unreadable tree cannot yield a complete inventory."""
    if path in skip:
        return
    acq.check_plain(path)
    mode = path.lstat().st_mode
    if stat.S_ISREG(mode):
        yield path
    else:
        require(stat.S_ISDIR(mode), f"Special file in audit tree: {path}")
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            yield from _walk(child, skip)


def inventory(root, run, *, include=None):
    """Fingerprint generated files and retain each lock independently of its location."""
    root, run = map(acq.filesystem_path, (root, run))
    skip = {run, root/"reports/validation/.run_lock", root/"reports/validation/latest.json"}
    entries, locks = [], []
    for name in ("enhancements", "outputs", "reports", "archived", "prepare_work",
                 "setup_work", "fix_work", "rename_work"):
        folder = root/name
        if not os.path.lexists(folder):
            continue
        print(f"Inventory of {name}", flush=True)
        files = _walk(folder, skip)
        if STAGE.get():
            files = progress(files, desc=f"Scan {name}" if include else f"Fingerprint {name}")
        for path in files:
            rel = path.relative_to(root).as_posix()
            if include is not None and not include(rel):
                continue
            # Historical dataset backups may be large. Capture their control files only.
            if name == "archived" and path.name not in LOCK_NAMES | {"manifest.json", "preservation.json"}:
                continue
            before = path.stat()
            sha = sha256_file(path)
            after = path.stat()
            require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
                    f"File changed during audit: {rel}")
            entries.append(dict(path=rel, bytes=before.st_size, sha256=sha))
            if path.name in LOCK_NAMES:
                ids = read_split_lock(path)["test_observation_ids"]
                locks.append(dict(path=rel, sha256=sha, members=len(ids),
                                  membership_sha256=membership_digest(ids)))
    return entries, locks


def archive_status(root):
    """Inspect local ZIPs only. Missing archives are a recovery warning."""
    folder = acq.filesystem_path(root/"downloads")
    if os.path.lexists(folder):
        acq.check_plain(folder)
        require(folder.is_dir(), "Invalid downloads directory")
    result = {}
    archives = progress(REQUIRED_ARCHIVES, desc="Verify local ZIPs") if STAGE.get() else REQUIRED_ARCHIVES
    for name in archives:
        path = folder/name
        expected = acq.REFERENCE[name]["sha256"]
        if not os.path.lexists(path):
            result[name] = dict(status="missing", expected=expected)
            continue
        acq.check_plain(path)
        require(path.is_file(), f"Invalid archive: {name}")
        actual = acq.sha256_archive(path, verbose=STAGE.get() is None)["sha256"]
        require(actual == expected, f"Archive checksum mismatch: {name}")
        result[name] = dict(status="verified", sha256=actual)
    return result


def checkpoint_tables(path):
    """Decode one table at a time using the repository's existing storage codec."""
    tables = {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        header = json.loads(next(stream))
        require(header["format"] == storage.FORMAT, "Unknown checkpoint format")
        expected = {f"{group}.{key}" for group, keys in header["tables"].items() for key in keys}
        for line in stream:
            obj = json.loads(line)
            key = obj["category"] + "." + obj["name"]
            require(key in expected and key not in tables, "Unexpected or duplicate checkpoint table")
            frame = storage.unpack_frame(obj["frame"])
            fields = [dict(name=str(col), dtype=str(dtype), nulls=int(nulls))
                      for col, dtype, nulls in zip(frame.columns, frame.dtypes, frame.isna().sum())]
            tables[key] = dict(rows=len(frame), fields=fields)
            del frame, obj
    require(set(tables) == expected, "Missing checkpoint table")
    return tables


def parquet_schema(path):
    with pq.ParquetFile(path) as source:
        fields = [dict(name=f.name, dtype=str(f.type), nullable=f.nullable)
                  for f in source.schema_arrow]
        return dict(rows=source.metadata.num_rows, fields=fields)


def _observe(value, path, counts):
    # Count occurrences, including explicit nulls and empty collections. Never emit values.
    counts[path][type(value).__name__] += 1
    if isinstance(value, dict):
        for field, item in value.items():
            _observe(item, path + "/" + field.replace("~", "~0").replace("/", "~1"), counts)
    elif isinstance(value, list):
        for item in value:
            _observe(item, path + "/[]", counts)


def legacy_fields(inputs, products):
    """Cover nested unsplit records plus omitted observations in original products."""
    counts = defaultdict(Counter)
    for source, directory in products.items():
        for path in sorted((directory/"products").glob("*.json")):
            for row in read_json(path)["observations"]:
                _observe(row, source, counts)
    manifest = read_json(inputs/"manifest.json")
    cols = manifest["json_columns"]
    with pq.ParquetFile(inputs/"all.parquet") as source:
        if cols:
            for batch in source.iter_batches(columns=cols, batch_size=128):
                for col in cols:
                    for scalar in batch.column(batch.schema.get_field_index(col)):
                        value = scalar.as_py()
                        _observe(None if value is None else json.loads(value), "unsplit/"+col, counts)
    return {k: dict(sorted(v.items())) for k, v in sorted(counts.items())}


def audit_vessel(root, parents):
    """Derive the existing extension address exactly as the v0.18 builder does."""
    directory = acq.filesystem_path(root/"enhancements/metadata/vtor_vessel"/vv.VERSION)/digest(vv._identity(parents))
    require((directory/"manifest.json").is_file(), "Missing matching vessel product. Audit cannot build it.")
    # Replays all four products including candidate links and source evidence.
    manifest = vv.verify(directory, root, parents)
    schemas = {}
    for layer, path in {**vars(parents), "vessel": directory}.items():
        counts = read_json(path/"manifest.json")["counts"]
        for name, n in sorted(counts.items()):
            schema = parquet_schema(path/(name+".parquet"))
            require(schema["rows"] == n, f"Row count mismatch in {layer}.{name}")
            schemas[layer+"."+name] = schema
    links = pq.read_table(directory/"associations.parquet", columns=["relation", "status"])
    require(set(links["status"].to_pylist()) <= {"candidate"} and manifest["counts"]["review_history"] == 0,
            "Unexpected adjudication in comparison baseline")
    base = read_json(parents.structural/"manifest.json")["counts"]
    require(Counter(links["relation"].to_pylist()) == {
        "TARGET_EVENT": base["observations"], "EVENT_ENCOUNTER": base["vessel_times"],
        "ENCOUNTER_VESSEL": base["vessel_times"]}, "Candidate link coverage differs")
    return directory, schemas


def check_roster(root, structural, cfg):
    """Compare scientific keys, including omitted records, before any filtering."""
    from .pipeline import load_tables
    from .omitted_observations import load_omissions

    tables = load_tables(cfg, 7, ["df_compiled", "df_compiled_images"])
    _, obs, images = load_omissions(root, cfg)
    targets = pq.read_table(structural/"observations.parquet",
                            columns=["observation_id", "xml_record_id", "scene_id", "omitted"]).to_pylist()
    native = pq.read_table(structural/"rasters.parquet", filters=[("kind", "=", "native")],
                           columns=["raster_id", "observation_id", "sha256", "eligible"]).to_pylist()
    omitted = dict(zip(obs.observation_id, obs.flag_observation_omitted))
    excluded = dict(zip(images.image_id, images.flag_image_omitted))
    expected = {(r.observation_id, r.xml_record_id, r.scene_id, bool(omitted[r.observation_id]))
                for r in tables["df_compiled"].itertuples(index=False)}
    actual = {(r["observation_id"], r["xml_record_id"], r["scene_id"], r["omitted"]) for r in targets}
    require(len(expected) == len(targets) == len(omitted) == len(tables["df_compiled"]) and
            actual == expected, "Target, XML or omission mismatch")
    expected = {(r.image_id, r.observation_id, r.file_sha256, not excluded[r.image_id])
                for r in tables["df_compiled_images"].itertuples(index=False)}
    actual = {(r["raster_id"], r["observation_id"], r["sha256"], r["eligible"]) for r in native}
    require(len(expected) == len(native) == len(excluded) == len(tables["df_compiled_images"]) and
            actual == expected, "Native image association, checksum or omission mismatch")
    return dict(targets=len(targets), native_images=len(native),
                target_ids_sha256=membership_digest(omitted), image_ids_sha256=membership_digest(excluded))


def _input(root, version, structural, dependencies):
    expected = read_json(structural/"manifest.json")["identity"]["unsplit_manifest"]
    parent = acq.filesystem_path(root/"enhancements/vqa_inputs"/version)
    matches = [p for p in parent.glob("*/manifest.json") if sha256_file(p) == expected]
    require(len(matches) == 1, "Missing or ambiguous unsplit dependency")
    m = read_json(matches[0])
    require(m["identity"]["input_mode"] == "enhancements", "Wrong input mode")
    require(m["identity"]["reference_sha256"] == sha256_file(root/REFERENCE), "Stale unsplit reference")
    for name, sha in dependencies.items():
        require(m["identity"][name+"_sha256"] == sha, "Stale unsplit dependency: " + name)
    with pq.ParquetFile(matches[0].parent/"all.parquet") as file:
        projection = file.read(columns=["observation_id", "split"])
    ids = projection["observation_id"].to_pylist()
    require(len(ids) == len(set(ids)) == m["counts"]["all"]["observations"]
            and None not in ids and set(projection["split"].to_pylist()) == {"all"}
            and membership_digest(ids) == m["counts"]["all"]["membership_sha256"],
            "Invalid unsplit membership")
    observations = pq.read_table(structural/"observations.parquet", columns=["observation_id", "omitted"])
    retained = {r["observation_id"] for r in observations.to_pylist() if r["omitted"] is False}
    # Image filtering can remove additional targets. Never infer the complete roster from this view.
    require(set(ids) <= retained, "Unknown or omitted target in unsplit input")
    return matches[0].parent


def capture(root, version, run, source, enhanced):
    """Return local evidence only. The caller writes under a fresh validation run."""
    from . import observation_reconstruction as rec, source_taxonomies as tax
    from . import omitted_observations, orientation_enhancements
    from .preparation import latest_prepared

    root = Path(root).resolve()
    entries, locks = inventory(root, run)
    archives = archive_status(root)
    print("Verifying existing VTOR parents, imagery and vessel extension", flush=True)
    parents = vv.resolve(root, version)
    directory, schemas = audit_vessel(root, parents)
    cfg, _, pointer = latest_prepared(root)
    roster = check_roster(root, parents.structural, cfg)
    inputs = _input(root, version, parents.structural, enhanced["digests"])
    checkpoints = {}
    for phase in range(2, 10):
        print(f"Reading Phase {phase} checkpoint schema", flush=True)
        info = _verify_checkpoint(cfg, phase)
        checkpoints[str(phase)] = dict(sha256=info["checkpoint_sha256"],
                                       receipt_sha256=sha256_file(_receipt(cfg, phase)),
                                       tables=checkpoint_tables(cfg.checkpoint(phase)))
    metadata = root/"enhancements/metadata"
    products = dict(taxonomy=metadata/"vessel_taxonomy"/("v"+tax.VERSION),
                    reconstruction=metadata/"observation_reconstruction"/("v"+rec.VERSION))
    legacy = {}
    for name, path in [("unsplit", inputs), ("orientation", orientation_enhancements.product_path(root, cfg)[0]),
                       ("omissions", omitted_observations.product_path(root, cfg)[0])]:
        for file in sorted(acq.filesystem_path(path).glob("*.parquet")):
            legacy[name+"."+file.stem] = parquet_schema(file)
    print("Profiling nested legacy fields", flush=True)
    fields = legacy_fields(inputs, products)
    base = read_json(parents.structural/"manifest.json")["identity"]
    warnings = []
    if set(base["ground_manifests"]) != {"ground_plane_full", "ground_plane_compact"}:
        warnings.append("Incomplete ground-plane coverage")
    if any(a["status"] != "verified" for a in archives.values()):
        warnings.append("Original archives missing locally")
    if not source["metrics"]["scientific_reference_verified"]:
        warnings.append("Historical scientific reference differs. Review the integrity comparison.")
    if not locks:
        warnings.append("No frozen split lock found within the inventory scope")
    # Retain every matching diagnostic version. Never infer approval from recency.
    recovery = []
    family = acq.filesystem_path(root/"reports/directional_recovery")
    for file in sorted(family.glob("*/*/manifest.json")):
        identity = read_json(file).get("identity", {})
        if (identity.get("input_manifest") == base["unsplit_manifest"]
                and identity.get("quality_manifest") == base["ground_manifests"].get("ground_plane_compact")):
            recovery.append(dict(manifest=sha256_file(file), path=file.relative_to(family).as_posix()))
    if len(recovery) != 1:
        warnings.append(f"Found {len(recovery)} matching directional reports. Review before migration.")
    if len({lock["membership_sha256"] for lock in locks}) > 1:
        warnings.append("Distinct frozen memberships found. Preserve each version separately.")
    software = {p.name: sha256_file(p) for p in sorted(Path(__file__).parent.glob("*.py"))}
    # Directory and report hashes document local provenance, not portable equivalence.
    anchor = dict(parents=parents.fingerprints(), vessel=sha256_file(directory/"manifest.json"),
                  ground=base["ground_manifests"], unsplit=base["unsplit_manifest"],
                  enhancements=enhanced["digests"], source=source["digests"], roster=roster,
                  references={k: sha256_file(root/k) for k in (MANIFEST, REFERENCE, LEGACY_REFERENCE)},
                  preparation=pointer, checkpoints={k: v["sha256"] for k, v in checkpoints.items()})
    return dict(schema="opensarship-vtor-audit-v1", baseline=anchor, baseline_sha256=digest(anchor),
                warnings=warnings, locks=locks, archives=archives, checkpoints=checkpoints,
                software=software, directional_reports=recovery,
                relations=schemas, legacy_parquet=legacy, nested_fields=fields,
                generated_files=entries, cleanup_authorized=False)
