"""Coordinated, offline VTOR construction. No split, VQA export or latest-product lookup."""
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic
from types import SimpleNamespace
from pathlib import Path
import tempfile
import re

from . import acquisition as acq, measurement_inputs as measurements
from . import vtor, vtor_graph as vg, vtor_identity as vi, vtor_vessel as vv, vtor_metadata as vm, vtor_raster as vr
from . import vtor_recovery as recovery
from .ground_plane_manifest import verify_ground_manifest
from .pipeline import load_tables, sha256_file
from .preparation import require_finalized_dataset
from .split_exports import digest, membership_digest, read_json, require, verify_manifest, write_json
from .runtime import STAGE, LOOPS

SCHEMA = "opensarship-vtor-snapshot-v4"
AUDITED = dict(structural=vtor, identity=vi, graph=vg, vessel=vv)
PROJECTIONS = dict(metadata=vm, raster=vr, recovery=recovery)
LAYERS = dict(AUDITED, **PROJECTIONS)
GROUND = {"ground_plane_full": "slc_ground_plane/v0.1.1",
          "ground_plane_compact": "slc_ground_plane_chipped/v0.4.0"}


@dataclass(frozen=True)
class Imagery:
    """Immutable source binding for approved reuse. No legacy input directory required."""
    manifests: dict
    source_manifest: str
    measurement_payload: str


def check_roster(root, structural, cfg):
    """Compare scientific keys, including omitted records, before any filtering."""
    import pyarrow.parquet as pq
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


def fingerprint(path):
    return sha256_file(path/"manifest.json")


def select(parent, expected):
    """Resolve exactly one manifest by content within a known family, irrespective of mtime."""
    root = acq.filesystem_path(parent)
    matches = [f for f in root.glob("*/manifest.json") if sha256_file(f) == expected]
    require(len(matches) == 1, f"Missing or ambiguous manifest in {parent} for {expected}")
    acq.check_plain(matches[0].parent)
    acq.check_plain(matches[0])
    return matches[0].parent


def ground(root, inputs, slc, reuse):
    if reuse is None:
        from .ground_plane_product import build as build_full
        from .ground_plane_quality import quality_identity, verify_quality_pixels, build_quality
        # Both builders verify their outputs. A warm compact product needs
        # its own pixel and file checks, without reopening the full parent.
        full = build_full(root, inputs)
        source = fingerprint(inputs)
        hashes = {"ground_plane_full": fingerprint(full)}
        compact = acq.filesystem_path(root/"enhancements/imagery"/GROUND["ground_plane_compact"]
                                      /digest(quality_identity(full, inputs)))
        if compact.exists():
            hashes["ground_plane_compact"] = fingerprint(compact)
            verify_quality_pixels(compact)
        else:
            compact, _ = build_quality(root, inputs, full)
            hashes["ground_plane_compact"] = fingerprint(compact)
        paths = dict(ground_plane_full=full, ground_plane_compact=compact)
    else:
        hashes, source = reuse.manifests, reuse.source_manifest
        require(set(hashes) == set(GROUND) and reuse.measurement_payload == sha256_file(inputs/"all.parquet"),
                "Missing imagery stage or incompatible measurement payload")
        paths = {k:select(root/"enhancements/imagery"/family, hashes[k]) for k,family in GROUND.items()}
    products = []
    for kind, path in paths.items():
        expected = hashes[kind]
        manifest = verify_ground_manifest(path) if reuse else read_json(path/"manifest.json")
        identity = manifest["identity"]
        require(digest(identity) == path.name, "Imagery identity differs")
        if kind == "ground_plane_full":
            require(identity["input_manifest"] == source, "Full footprint input differs")
        else:
            require(identity["input_manifest_sha256"] == source
                    and identity["source_manifest_sha256"] == hashes["ground_plane_full"],
                    "Compact input or full footprint differs")
        records = read_json(path/"records.json")
        require(fingerprint(path) == expected and sha256_file(path/"records.json") == manifest["files"]["records.json"],
                "Imagery changed during verification")
        require(len(records) == len(slc) and {r["image_id"]: (r["observation_id"], r["source_sha256"])
                for r in records} == slc, "SLC source population or ownership differs")
        relative = path.relative_to(acq.filesystem_path(root)).as_posix()
        products.append((kind, relative, expected, records))
    return products


class Stages:
    """Keep wall times out of immutable product identities."""
    def __init__(self):
        self.seconds = {}
        self.throughput = {}
        self.prefix = ""

    @contextmanager
    def __call__(self, label):
        label = self.prefix + label
        tag = f"[VTOR {len(self.seconds)+1:02d}]"
        token = STAGE.set(tag)
        loop_token = LOOPS.set([])
        start = monotonic()
        state = "FAILED"
        try:
            print(f"{tag} RUNNING | {label}", flush=True)
            outcome = SimpleNamespace(skipped=False)
            yield outcome
            state = "SKIPPED" if outcome.skipped else "PASSED"
        except KeyboardInterrupt:
            state = "CANCELLED"
            raise
        finally:
            if LOOPS.get():
                self.throughput[label] = LOOPS.get()
            LOOPS.reset(loop_token)
            STAGE.reset(token)
            self.seconds[label] = round(monotonic()-start, 3)
            print(f"{tag} {state} | {label} | {self.seconds[label]:.1f} s", flush=True)


def relation_index(layers):
    """Recompute the complete index from the actual, verified component files."""
    relations = {}
    for layer, module in LAYERS.items():
        manifest = verify_manifest(layers[layer], module.SCHEMA)
        require(set(manifest["counts"]) == set(module.SPECS), "Unexpected relation set in "+layer)
        for name in module.SPECS:
            relations[layer+"."+name] = dict(rows=manifest["counts"][name],
                                              sha256=manifest["files"][name+".parquet"])
    return relations


def receipt(root, version, run, profile):
    """Read a successful local receipt by exact ID without trusting embedded file paths."""
    require(run and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", run), "Invalid candidate run ID")
    directory = root/"reports/validation"/run
    acq.check_plain(directory)
    acq.check_plain(directory/"validation_report.json")
    report = read_json(directory/"validation_report.json")
    require(report["run_id"] == run and report["profile"] == profile and report["state"] == "PASSED"
            and report["commit_verified"] is True and report["enhancement_version"] == version
            and re.fullmatch("[0-9a-f]{40}", report["commit"])
            and all(s["state"] == "PASSED" for s in report["steps"]), "Unverified candidate receipt")
    steps = [s for s in report["steps"] if s["name"] == profile+"-evidence"]
    require(len(steps) == 1, "Expected one matching evidence step")
    return report, steps[0]


def components(root, path):
    """Verify a version 4 snapshot, every component and the inter-layer parent hashes."""
    acq.check_plain(path)
    acq.check_plain(path/"manifest.json")
    index = verify_manifest(path, SCHEMA)["identity"]
    require(set(index["components"]) == {*LAYERS, "measurements"}, "Snapshot component set differs")
    base = acq.filesystem_path(root)
    paths = {}
    for key, item in index["components"].items():
        relative = vtor.safe_relative(item["path"])
        directory = base/relative
        require(relative.startswith(("enhancements/vtor/", "enhancements/metadata/"))
                and directory.resolve().is_relative_to(base.resolve()), "Component outside workspace")
        acq.check_plain(directory)
        acq.check_plain(directory/"manifest.json")
        require(fingerprint(directory) == item["sha256"], "Component fingerprint differs for "+key)
        paths[key] = directory
    measurements_manifest = verify_manifest(paths["measurements"], measurements.SCHEMA)
    require(measurements_manifest["identity"].get("role") == "vtor_measurements_v1",
            "Expected native measurements")
    identifiers = {k: item["sha256"] for k,item in index["components"].items()}
    bindings = {k: read_json(directory/"manifest.json")["identity"] for k,directory in paths.items()}
    for layer, parents in {"identity": ("structural",), "graph": ("structural", "identity"),
                           "raster": ("structural",)}.items():
        require(all(bindings[layer][k+"_manifest"] == identifiers[k] for k in parents), "Stale "+layer+" parent")
    for layer, parents in {"vessel": ("structural", "identity", "graph"), "recovery": ("metadata", "raster")}.items():
        require(bindings[layer]["parents"] == {k: identifiers[k] for k in parents}, "Stale "+layer+" parents")
    require(all(bindings[k]["measurement_manifest"] == identifiers["measurements"]
                for k in ("structural", *PROJECTIONS)), "Stale measurement parent")
    require(bindings["raster"]["ground"] == bindings["structural"]["ground_manifests"], "Stale imagery parents")
    require(relation_index(paths) == index["relations"], "Snapshot index differs from component manifests")
    return index, paths


def publish(root, inputs, layers, roster, cohort):
    """Commit a single index only after all immutable component builders succeed."""
    base = acq.filesystem_path(root)
    components = {k: dict(path=acq.filesystem_path(v).relative_to(base).as_posix(), sha256=fingerprint(v))
                  for k, v in dict(layers, measurements=inputs).items()}
    relations = relation_index(layers)
    identity = dict(schema=SCHEMA, components=components, relations=relations, roster=roster, cohort=cohort,
                    generator=sha256_file(Path(__file__)))
    parent = base/"enhancements/vtor/snapshots"
    dest = parent/digest(identity)
    parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
            stage = Path(tmp)/dest.name
            stage.mkdir()
            write_json(stage/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name, files={}))
            verify_manifest(stage, SCHEMA)
            acq.publish_directory(stage, dest)
    require(verify_manifest(dest, SCHEMA)["identity"] == identity, "Snapshot differs")
    return dest


def build(root, version="unsplit_v1", *, reuse=None, stages=None):
    root = Path(root).resolve()
    stages = stages or Stages()
    with stages("Canonical source and metadata"):
        cfg = require_finalized_dataset(root)
        if reuse is None:
            from .enhancements import build_enhancements
            build_enhancements(root, offline=True)
    with stages("Measurement inputs"):
        inputs = measurements.build(root, cfg, version)
    return _assemble(root, cfg, inputs, reuse, stages)


@vtor.verification_scope()
def _assemble(root, cfg, inputs, reuse, stages, frames=None, *, reconcile=None):
    """Continue from inputs verified in this call, never from a saved success flag."""
    with stages("Processing cohort"):
        cohort, slc = measurements.cohort(inputs)
    with stages("Metadata, constraints and task decisions"):
        # The compressed checkpoint is sequential. Read it once for both projections.
        p8 = load_tables(cfg, 8, [*vr.PHASE8.values(), "df_image_research_eligibility"])
        metadata = vm.build(root, cfg, inputs, cohort, p8, frames)
        if frames is not None:
            frames.clear()  # Release the run's source frames before graph replay.
    with stages("Full and compact imagery with masks"):
        products = ground(root, inputs, slc, reuse)
        if reconcile is not None:
            products = reconcile(products)
    with stages("Canonical roster and raster lineage"):
        base = vtor.build_structural(root, cfg, inputs, products)
        roster = check_roster(root, base, cfg)
    with stages("Raster measurements, orientation and transforms"):
        raster = vr.build(root, cfg, inputs, base, products, p8)
        del products, slc, p8
    with stages("Directional and measurement candidates"):
        directions = recovery.build(root, inputs, metadata, raster)
    with stages("Vessel identity"):
        identity = vi.build(root, base)
    with stages("Graph construction and verification"):
        graph = vg.build(root, base, identity)
    with stages("Vessel evidence"):
        parents = vv.Parents(base, identity, graph)
        layers = dict(vars(parents), vessel=vv.build(root, parents), metadata=metadata, raster=raster, recovery=directions)
    with stages("Snapshot manifests"):
        return publish(root, inputs, layers, roster, cohort)


def read_metadata(snapshot, name, *, columns=None, filters=None):
    return _read(snapshot, "metadata", name, columns, filters)


def read_raster(snapshot, name, *, columns=None, filters=None):
    return _read(snapshot, "raster", name, columns, filters)


def read_recovery(snapshot, name, *, columns=None, filters=None):
    """Read experimental observations, image bearings or pair evidence without promoting labels."""
    return _read(snapshot, "recovery", name, columns, filters)


def _read(snapshot, layer, name, columns, filters):
    """Read a typed relation from one explicit snapshot without scanning the graph."""
    import pyarrow.parquet as pq

    module = PROJECTIONS[layer]
    require(name in module.SPECS, f"Unknown {layer} relation")
    snapshot = acq.filesystem_path(Path(snapshot))
    schema = read_json(snapshot/"manifest.json")["schema"]
    require(schema == SCHEMA or (layer in ("metadata", "raster") and schema == "opensarship-vtor-snapshot-v3")
            or (layer == "metadata" and schema == "opensarship-vtor-snapshot-v2"),
            "Unsupported snapshot version for "+layer)
    index = verify_manifest(snapshot, schema)["identity"]
    item = index["components"][layer]
    component = snapshot.parent.parent/layer/Path(item["path"]).name
    require(component.relative_to(snapshot.parents[3]).as_posix() == item["path"]
            and fingerprint(component) == item["sha256"], f"{layer} snapshot binding differs")
    file = name+".parquet"
    manifest = verify_manifest(component, module.SCHEMA, only=[file])
    relation = index["relations"][layer+"."+name]
    require(manifest["identity"]["measurement_manifest"] == index["components"]["measurements"]["sha256"]
            and manifest["files"][file] == relation["sha256"] and manifest["counts"][name] == relation["rows"],
            f"{layer} relation binding differs")
    if layer == "raster":
        require(manifest["identity"]["structural_manifest"] == index["components"]["structural"]["sha256"],
                "Raster structural binding differs")
    if layer == "recovery":
        require(manifest["identity"]["candidate_only"] is True and manifest["identity"]["parents"] ==
                {k:index["components"][k]["sha256"] for k in ("metadata","raster")}, "Recovery snapshot binding differs")
    return pq.read_table(component/file, columns=columns, filters=filters)
