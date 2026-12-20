"""Coordinated, offline VTOR construction. No split, VQA export or latest-product lookup."""
from dataclasses import dataclass
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, measurement_inputs as measurements
from . import vtor, vtor_graph as vg, vtor_identity as vi, vtor_vessel as vv
from .ground_plane_manifest import verify_ground_manifest
from .omitted_observations import load_omissions
from .pipeline import _verify_checkpoint, load_tables, sha256_file
from .preparation import REFERENCE, require_finalized_dataset
from .split_exports import digest, read_json, require, verify_manifest, write_json
from .vtor_audit import check_roster

SCHEMA = "opensarship-vtor-snapshot-v1"
LAYERS = dict(structural=vtor, identity=vi, graph=vg, vessel=vv)
GROUND = {"ground_plane_full": "slc_ground_plane/v0.1.1",
          "ground_plane_compact": "slc_ground_plane_chipped/v0.4.0"}


@dataclass(frozen=True)
class Imagery:
    """Immutable source binding for approved reuse. No legacy input directory required."""
    manifests: dict
    source_manifest: str
    measurement_payload: str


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
        from .ground_plane_quality import build_quality
        full = build_full(root, inputs)
        compact, _ = build_quality(root, inputs, full)
        reuse = Imagery(dict(ground_plane_full=fingerprint(full), ground_plane_compact=fingerprint(compact)),
                        fingerprint(inputs), sha256_file(inputs/"all.parquet"))
    require(set(reuse.manifests) == set(GROUND) and reuse.measurement_payload == sha256_file(inputs/"all.parquet"),
            "Missing imagery stage or incompatible measurement payload")
    products = []
    for kind, family in GROUND.items():
        expected = reuse.manifests[kind]
        path = select(root/"enhancements/imagery"/family, expected)
        identity = verify_ground_manifest(path)["identity"]
        if kind == "ground_plane_full":
            require(identity["input_manifest"] == reuse.source_manifest, "Full footprint input differs")
        else:
            require(identity["input_manifest_sha256"] == reuse.source_manifest
                    and identity["source_manifest_sha256"] == reuse.manifests["ground_plane_full"],
                    "Compact input or full footprint differs")
        records = read_json(path/"records.json")
        require(len(records) == len(slc) and {r["image_id"]: (r["observation_id"], r["source_sha256"])
                for r in records} == slc, "SLC source population or ownership differs")
        relative = path.relative_to(acq.filesystem_path(root)).as_posix()
        products.append((kind, relative, expected, records))
    return products


def structural(root, cfg, inputs, products):
    """Preserve the frozen v0.18 producer fingerprint and its separate legacy resolver."""
    omission, targets, images = load_omissions(root, cfg)
    identity = dict(schema=vtor.SCHEMA, version=vtor.VERSION, policy=vtor.POLICY,
                    reference_sha256=sha256_file(root/REFERENCE),
                    phase_checkpoints={str(i): _verify_checkpoint(cfg, i)["checkpoint_sha256"]
                                       for i in (2, 4, 6, 7, 8)},
                    omissions_manifest=fingerprint(omission), measurement_manifest=fingerprint(inputs),
                    ground_manifests={kind: sha for kind, _, sha, _ in products},
                    generator_sha256=sha256_file(Path(__file__)), kernel_sha256=sha256_file(Path(vtor.__file__)),
                    pyarrow=pa.__version__)
    require(read_json(inputs/"manifest.json")["identity"]["omissions_manifest_sha256"] ==
            identity["omissions_manifest"], "Measurement omission lineage differs")
    parent = acq.filesystem_path(root/"enhancements/vtor/structural"/vtor.VERSION)
    dest = parent/digest(identity)
    if dest.exists():
        vtor.verify(dest)
        return dest

    # Supply the entire roster to the same scientific kernel used in the comparison release.
    def phase(number, *names):
        data = load_tables(cfg, number, list(names))
        return [data[n] for n in names]

    source = [*phase(7, "df_compiled", "df_compiled_images"), *phase(4, "df_ship_raw", "df_scenes"),
              *phase(2, "df_data_take_groups"), *phase(6, "df_vessel_identity_edges", "df_cross_product_candidates"),
              *phase(8, "df_image_characteristics"), targets, images]
    tables = vtor.build_tables(*map(vtor.rows, source), derived=products)
    del source
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp)/dest.name
        stage.mkdir()
        for name, rows in tables.items():
            table = vtor.arrow_table(name, rows)
            file = stage/(name+".parquet")
            pq.write_table(table, file, compression="zstd")
            require(pq.read_table(file).equals(table), "Structural round-trip differs for "+name)
        write_json(stage/"schema.json", vtor.SPECS)
        write_json(stage/"policy.json", vtor.POLICY)
        write_json(stage/"summary.json", vtor.summary(tables, products))
        write_json(stage/"manifest.json", dict(schema=vtor.SCHEMA, identity=identity, identity_sha256=dest.name,
                   counts={k: len(v) for k, v in tables.items()},
                   files={p.name: sha256_file(p) for p in sorted(stage.iterdir())}))
        del tables, rows, table
        vtor.verify(stage)
        acq.publish_directory(stage, dest)
    return dest


def publish(root, inputs, layers, roster, cohort):
    """Commit a single index only after all four immutable component builders succeed."""
    base = acq.filesystem_path(root)
    components = {k: dict(path=acq.filesystem_path(v).relative_to(base).as_posix(), sha256=fingerprint(v))
                  for k, v in dict(layers, measurements=inputs).items()}
    relations = {}
    for layer, module in LAYERS.items():
        manifest = verify_manifest(layers[layer], module.SCHEMA)
        for name in module.SPECS:
            relations[layer+"."+name] = dict(rows=manifest["counts"][name],
                                              sha256=manifest["files"][name+".parquet"])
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


def build(root, version="unsplit_v1", *, reuse=None):
    root = Path(root).resolve()
    cfg = require_finalized_dataset(root)
    if reuse is None:
        from .enhancements import build_enhancements
        build_enhancements(root, offline=True)
    print("VTOR 1/5 | Independent measurement view", flush=True)
    inputs = measurements.build(root, cfg, version)
    cohort, slc = measurements.cohort(inputs)
    print("VTOR 2/5 | Full and compact SLC imagery", flush=True)
    products = ground(root, inputs, slc, reuse)
    print("VTOR 3/5 | Complete source roster and raster lineage", flush=True)
    base = structural(root, cfg, inputs, products)
    del products, slc
    roster = check_roster(root, base, cfg)
    print("VTOR 4/5 | Identity and graph relations", flush=True)
    identity = vi.build(root, base)
    graph = vg.build(root, base, identity)
    print("VTOR 5/5 | Vessel evidence and snapshot", flush=True)
    parents = vv.Parents(base, identity, graph)
    layers = dict(vars(parents), vessel=vv.build(root, parents))
    return publish(root, inputs, layers, roster, cohort)
