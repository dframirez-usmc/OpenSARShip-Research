"""Independent, read-only OSSDD structural VTOR extension; no vessel inference.

Native catalog relations remain authoritative. The component binds their exact
manifest and extracted inventory and stores only new structural projections.
A separately content-addressed attachment can compose an existing VTOR model.
"""
from collections import Counter, defaultdict
from itertools import islice
import json
import math
from pathlib import Path
import tempfile
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.compute as pc

from .. import acquisition as acq, dataset_model, vtor_graph as vg
from ..runtime import progress
from ..split_exports import digest, require, verify_manifest, read_json, write_json
from . import acquisition as source, annotations, catalog, inventory

SCHEMA = "opensarship-vtor-ossdd-v1"
MODEL_SCHEMA = "opensarship-vtor-ossdd-attachment-v1"
FAMILY = ("enhancements", "vtor", "ossdd")
CATALOG_FAMILY = ("enhancements", "ossdd", "catalogs")
KEYS = dict(source_releases="source_release_id", source_files="file_id", patches="patch_id",
            rasters="raster_id", annotation_files="file_id", detections="detection_id")
NATIVE = tuple(catalog.SPECS)
S, I = pa.string(), pa.int64()
SPECS = {
    "source_releases": pa.schema([
        ("source_release_id", S), ("repository", S), ("revision", S),
        ("archive_sha256", S), ("archive_bytes", I), ("source_url", S),
        ("annotation_license", S), ("imagery_terms", S), ("card_sha256", S),
        ("extracted_inventory_sha256", S), ("source_catalog_manifest_sha256", S),
    ]),
    "patch_contexts": pa.schema([
        ("patch_id", S), ("source_release_id", S), ("metadata_file_id", S),
        ("source_product_id", S), ("source_window_x_px", I), ("source_window_y_px", I),
        ("source_transform_json", S), ("registration_status", S),
        ("observation_association_status", S),
    ]),
}


def owned(root, path, family, *, direct=False):
    """Resolve only trusted workspace-relative paths; reject links in every segment."""
    root = acq.filesystem_root(Path(root))
    path = Path(path)
    path = acq.filesystem_path(path if path.is_absolute() else root / path)
    require(path.is_relative_to(root), "OSSDD VTOR path outside workspace")
    parts = acq.safe_parts(path.relative_to(root).as_posix())
    require(tuple(parts[:len(family)]) == family and len(parts) > len(family)
            and (not direct or len(parts) == len(family) + 1),
            "OSSDD VTOR path outside expected artifact family")
    current = root
    for part in parts:
        current = current / part
        acq.check_plain(current)
    require(acq.resolved_within(path, root.joinpath(*family)), "OSSDD VTOR path escapes artifact family")
    return path


def ref(root, path):
    """Fingerprint a workspace-relative artifact in a consistent I/O namespace."""
    # On Windows, publishers return extended-length paths even when callers
    # supply an ordinary Path root. Normalize both without resolving links.
    root = acq.filesystem_path(root)
    path = acq.filesystem_path(path)
    relative = path.relative_to(root).as_posix()
    manifest = path / "manifest.json"
    source.check_file(manifest)
    return dict(path=relative, sha256=source.sha256(manifest))


def indexed(rows, key):
    result = {r[key]: r for r in rows}
    require(None not in result and len(result) == len(rows), f"Duplicate/null OSSDD VTOR key: {key}")
    return result


def load_native(root, directory):
    """Verify pinned source catalog, schema, hashes and inventory conservation."""
    directory = owned(root, directory, CATALOG_FAMILY, direct=True)
    source.check_file(directory / "manifest.json")
    manifest = verify_manifest(directory, catalog.SCHEMA)
    require(manifest["identity"]["schema"] == catalog.SCHEMA and set(manifest["counts"]) == set(NATIVE)
            and set(manifest["files"]) == {n + ".parquet" for n in NATIVE} | {"summary.json"},
            "OSSDD source catalog relation inventory differs")
    provenance = manifest["identity"]["source"]
    pins = dict(schema=source.SOURCE_SCHEMA, repository=source.REPO_ID, revision=source.REVISION,
                source_url=source.SOURCE_URL, archive=source.ARCHIVE, archive_sha256=source.ARCHIVE_SHA256,
                annotation_license=source.LICENSE, imagery_terms="Copernicus Sentinel Data Terms and Conditions")
    require(set(provenance) == set(pins) | {"archive_bytes", "card_sha256"} and
            all(provenance.get(k) == v for k, v in pins.items()), "OSSDD source catalog is not the pinned release")
    require(type(provenance.get("archive_bytes")) is int and provenance["archive_bytes"] > 0,
            "Invalid OSSDD archive byte count")
    extract = owned(root, root / "enhancements/ossdd/source" / source.ARCHIVE_SHA256,
                    ("enhancements", "ossdd", "source"), direct=True)
    source.check_file(extract / "manifest.json")
    inv = read_json(extract / "manifest.json")
    require(inv["schema"] == inventory.SCHEMA and inv["archive_sha256"] == source.ARCHIVE_SHA256
            and digest(inv["files"]) == inv["inventory_sha256"] == manifest["identity"]["inventory_sha256"],
            "OSSDD extracted inventory differs from catalog")
    rows = {}
    for name, schema in catalog.SPECS.items():
        table = pq.read_table(directory / (name + ".parquet"))
        require(table.schema.equals(schema) and table.num_rows == manifest["counts"][name],
                f"OSSDD source catalog relation schema/count differs: {name}")
        rows[name] = table.to_pylist()
    require(len(rows["source_files"]) == len(inv["files"]) and
            all({k: r[k] for k in i} == i for r, i in zip(rows["source_files"], inv["files"])),
            "OSSDD source-file roster differs from extracted inventory")
    context = dict(catalog=ref(root, directory), extracted_inventory=ref(root, extract),
                   inventory_sha256=inv["inventory_sha256"], provenance=provenance)
    return context, rows


def validate_native(rows, archive):
    """Validate exact keys, foreign-key domains, coverage and source count evidence."""
    tables = {n: indexed(rows[n], KEYS[n]) for n in NATIVE}
    files, patches = tables["source_files"], tables["patches"]
    require(len({r["relative_path"] for r in files.values()}) == len(files), "Duplicate OSSDD source path")
    require(len({r["patch_key"] for r in patches.values()}) == len(patches), "Duplicate OSSDD patch key")
    metadata = [r for r in files.values() if r["role"] == "metadata"]
    require(len(metadata) == 1, "Expected one OSSDD metadata file")
    metadata_id = metadata[0]["file_id"]
    role_keys = set()
    for f in files.values():
        relative = "/".join(acq.safe_parts(f["relative_path"]))
        role, key = catalog.identify(relative)
        pid = catalog.stable_id("patch", archive, key) if key is not None else None
        require(f["file_id"] == catalog.stable_id("file", archive, relative) and
                f["role"] == role and f["patch_id"] == pid, "OSSDD file identity/role differs")
        if pid is not None:
            require(pid in patches and patches[pid][f"{role}_file_id"] == f["file_id"]
                    and (pid, role) not in role_keys, "OSSDD file/patch role mismatch")
            role_keys.add((pid, role))
    seen_metadata = set()
    for p in patches.values():
        pid = p["patch_id"]
        require(pid == catalog.stable_id("patch", archive, p["patch_key"]), "OSSDD patch identity differs")
        for role in catalog.ROLES:
            fid = p[f"{role}_file_id"]
            require((fid is None and (pid, role) not in role_keys) or
                    (fid in files and files[fid]["patch_id"] == pid and files[fid]["role"] == role),
                    "OSSDD patch references wrong source file")
        if p["metadata_row"] is not None:
            require(p["metadata_row"] >= 2 and p["metadata_row"] not in seen_metadata
                    and p["metadata_json"] is not None, "Invalid OSSDD metadata row reference")
            raw = json.loads(p["metadata_json"])
            require(isinstance(raw, dict) and raw.get("file_name") == p["source_file_name"]
                    and isinstance(p["source_file_name"], str)
                    and Path(p["source_file_name"].strip()).stem == p["patch_key"]
                    and raw.get("split") == p["source_split"] and raw.get("class") == p["scene_class"],
                    "OSSDD patch metadata evidence differs")
            seen_metadata.add(p["metadata_row"])
        else:
            require(p["metadata_json"] is None, "OSSDD metadata without source row")
    raster_files = set()
    for r in tables["rasters"].values():
        fid = r["file_id"]
        require(fid in files and files[fid]["role"] in ("vv", "vh", "mask")
                and files[fid]["role"] == r["role"] and files[fid]["patch_id"] == r["patch_id"]
                and fid not in raster_files and r["raster_id"] == catalog.stable_id("raster", fid),
                "OSSDD raster/file relationship differs")
        raster_files.add(fid)
    require(raster_files == {k for k, f in files.items() if f["role"] in ("vv", "vh", "mask")},
            "OSSDD raster coverage differs")
    labels = tables["annotation_files"]
    require(set(labels) == {k for k, f in files.items() if f["role"] in ("aabb", "rbb")},
            "OSSDD annotation file coverage differs")
    by_file = defaultdict(list)
    detection_indices, lines = set(), set()
    for r in tables["detections"].values():
        fid, idx, line = r["file_id"], r["instance_index"], r["source_line"]
        require(fid in labels and r["patch_id"] == labels[fid]["patch_id"]
                and r["annotation_kind"] == labels[fid]["annotation_kind"]
                and r["detection_id"] == catalog.stable_id("detection", fid, idx)
                and idx is not None and idx >= 0 and line is not None and line >= 2
                and (fid, idx) not in detection_indices and (fid, line) not in lines,
                "OSSDD detection lineage or identity differs")
        detection_indices.add((fid, idx))
        lines.add((fid, line))
        coords = r["coordinates"]
        require(coords is not None and len(coords) == (4 if r["annotation_kind"] == "aabb" else 8)
                and all(v is not None and math.isfinite(v) for v in coords)
                and ((r["center_x"] is None and r["center_y"] is None) or
                     (r["center_x"] is not None and r["center_y"] is not None and
                      math.isfinite(r["center_x"]) and math.isfinite(r["center_y"]))) and
                isinstance(r["raw_line"], str), "OSSDD invalid native geometry evidence")
        by_file[fid].append(r)
    for fid, r in labels.items():
        f = files[fid]
        require(r["annotation_kind"] == f["role"] and r["patch_id"] == f["patch_id"]
                and r["parsed_count"] == len(by_file[fid]) and r["declared_count"] >= 0,
                "OSSDD annotation lineage/count differs")
        missing = annotations.missing_instance_index(r["declared_count"], by_file[fid], fid)
        require(r["missing_instance_index"] == missing and r["count_matches"] == (missing is None),
                "OSSDD annotation count warning differs")
        if missing is not None:
            patch = patches[r["patch_id"]]
            require(not patch["complete"] and f"{r['annotation_kind']}_annotation_count_mismatch" in patch["flags"],
                    "OSSDD patch loses annotation count warning")
    return metadata_id


def namespaced(name):
    return "ossdd." + name


def graph_nodes(rows):
    for name, key in KEYS.items():
        for row in rows[name]:
            yield vg.node(namespaced(name), row[key])


def graph_edges(rows, release, metadata_id):
    def link(name, row, target, key, relation):
        source_key = row[KEYS[name]]
        return vg.edge(vg.nid(namespaced(name), source_key), vg.nid(namespaced(target), key),
                       relation, namespaced(name), source_key, "source")
    for f in rows["source_files"]:
        yield link("source_files", f, "source_releases", release, "OSSDD_FILE_IN_RELEASE")
        if f["patch_id"] is not None:
            yield link("source_files", f, "patches", f["patch_id"], "OSSDD_FILE_IN_PATCH")
    for p in rows["patches"]:
        yield link("patches", p, "source_releases", release, "OSSDD_PATCH_IN_RELEASE")
        if p["metadata_row"] is not None:
            yield link("patches", p, "source_files", metadata_id, "OSSDD_PATCH_METADATA")
    for name, role in (("rasters", "RASTER"), ("annotation_files", "ANNOTATION")):
        for r in rows[name]:
            yield link(name, r, "patches", r["patch_id"], f"OSSDD_{role}_IN_PATCH")
            yield link(name, r, "source_files", r["file_id"], f"OSSDD_{role}_BYTES")
    for r in rows["detections"]:
        yield link("detections", r, "patches", r["patch_id"], "OSSDD_DETECTION_IN_PATCH")
        yield link("detections", r, "annotation_files", r["file_id"], "OSSDD_DETECTION_FROM_ANNOTATION")


def batch_arrow(name, iterator):
    """Bound transient Python graph-row allocations; no NetworkX on build."""
    iterator = iter(iterator)
    chunks = []
    while batch := list(islice(iterator, 16384)):
        chunks.append(vg.arrow(name, batch))
    return pa.concat_tables(chunks) if chunks else vg.arrow(name, [])


def derive(context, rows):
    provenance = context["provenance"]
    archive = provenance["archive_sha256"]
    metadata_id = validate_native(rows, archive)
    release = catalog.stable_id("release", provenance["repository"], provenance["revision"], archive)
    rows["source_releases"] = [dict(provenance, source_release_id=release,
                                  extracted_inventory_sha256=context["inventory_sha256"],
                                  source_catalog_manifest_sha256=context["catalog"]["sha256"])]
    contexts = [dict(patch_id=p["patch_id"], source_release_id=release,
                     metadata_file_id=metadata_id if p["metadata_row"] is not None else None,
                     source_product_id=None, source_window_x_px=None, source_window_y_px=None,
                     source_transform_json=None, registration_status="unresolved",
                     observation_association_status="not_evaluated") for p in rows["patches"]]
    node_count = sum(len(rows[n]) for n in KEYS)
    edge_count = (len(rows["source_files"]) + sum(f["patch_id"] is not None for f in rows["source_files"])
                  + len(rows["patches"]) + sum(p["metadata_row"] is not None for p in rows["patches"])
                  + 2 * sum(len(rows[n]) for n in ("rasters", "annotation_files", "detections")))
    nodes = batch_arrow("nodes", progress(graph_nodes(rows), total=node_count, desc="Project OSSDD VTOR nodes"))
    edges = batch_arrow("edges", progress(graph_edges(rows, release, metadata_id), total=edge_count,
                                          desc="Project OSSDD VTOR edges"))
    # Explicit conservation, unique keys and endpoint checks before publication.
    ids = nodes["node_id"]
    require(len(nodes) == node_count and len(edges) == edge_count
            and pc.count_distinct(ids).as_py() == node_count
            and pc.count_distinct(edges["edge_id"]).as_py() == edge_count
            and pc.all(pc.is_in(edges["source_id"], value_set=ids)).as_py()
            and pc.all(pc.is_in(edges["target_id"], value_set=ids)).as_py(),
            "OSSDD VTOR graph topology differs")
    tables = dict(source_releases=pa.Table.from_pylist(rows["source_releases"], schema=SPECS["source_releases"]),
                  patch_contexts=pa.Table.from_pylist(contexts, schema=SPECS["patch_contexts"]),
                  graph_nodes=nodes, graph_edges=edges)
    metrics = dict(source_files=len(rows["source_files"]), patches=len(rows["patches"]),
                   rasters=len(rows["rasters"]), annotation_files=len(rows["annotation_files"]),
                   aabb_annotations=sum(r["annotation_kind"] == "aabb" for r in rows["detections"]),
                   rbb_annotations=sum(r["annotation_kind"] == "rbb" for r in rows["detections"]),
                   incomplete_patches=sum(not p["complete"] for p in rows["patches"]),
                   count_mismatch_patches=len({r["patch_id"] for r in rows["annotation_files"] if not r["count_matches"]}),
                   source_files_by_role=dict(sorted(Counter(r["role"] for r in rows["source_files"]).items())),
                   rasters_by_role=dict(sorted(Counter(r["role"] for r in rows["rasters"]).items())),
                   count_mismatch_files={kind: sum(r["annotation_kind"] == kind and not r["count_matches"]
                                                  for r in rows["annotation_files"]) for kind in ("aabb", "rbb")},
                   rows_without_source_center={kind: sum(r["annotation_kind"] == kind and r["center_x"] is None
                                                         for r in rows["detections"]) for kind in ("aabb", "rbb")},
                   box_geometry_flags=dict(sorted(Counter(f for r in rows["detections"] for f in r["geometry_flags"]).items())),
                   raw_geotiff_header_rasters=sum(r["geotiff_tags_json"] not in (None, "{}") for r in rows["rasters"]),
                   source_products_resolved=0, observations_associated=0, physical_measurements=0,
                   graph_nodes=len(nodes), graph_edges=len(edges),
                   patches_by_source_split=dict(sorted(Counter((p["source_split"] or "missing") for p in rows["patches"]).items())),
                   scope="Structural native source evidence; no accepted vessel association, registration or metric geometry.")
    return tables, metrics


def identity(context):
    return dict(schema=SCHEMA, inputs=context,
                generators={p.name: source.sha256(p) for p in (Path(__file__), Path(vg.__file__),
                                                               Path(annotations.__file__))},
                pyarrow=pa.__version__)


def compare_component(path, manifest, tables, metrics):
    require(set(manifest["counts"]) == set(tables)
            and set(manifest["files"]) == {n + ".parquet" for n in tables} | {"summary.json"},
            "OSSDD VTOR component relation inventory differs")
    require(read_json(path / "summary.json") == metrics, "OSSDD VTOR summary differs")
    for name, table in tables.items():
        require(manifest["counts"][name] == len(table) and
                pq.read_table(path / (name + ".parquet")).equals(table),
                f"OSSDD VTOR projection differs: {name}")


def verify(root, component):
    """Independently replay the exact structural graph from the bound native catalog."""
    root = acq.filesystem_root(Path(root))
    path = owned(root, component, FAMILY + ("components",), direct=True)
    source.check_file(path / "manifest.json")
    manifest = verify_manifest(path, SCHEMA)
    require(manifest["identity"]["schema"] == SCHEMA, "Invalid OSSDD VTOR identity")
    pinned = manifest["identity"]["inputs"]
    context, rows = load_native(root, pinned["catalog"]["path"])
    require(context == pinned, "OSSDD VTOR source catalog or extracted inventory differs")
    tables, metrics = derive(context, rows)
    compare_component(path, manifest, tables, metrics)
    return manifest


def build(root, source_catalog, *, verify_source=False):
    """Build/replay a component from an exact existing catalog, optionally rehash raw source."""
    root = acq.filesystem_root(Path(root))
    context, rows = load_native(root, source_catalog)
    if verify_source:
        archive = source.directory(root, "downloads", "ossdd") / source.ARCHIVE
        source.verified_archive(archive)
        extract = root.joinpath(*acq.safe_parts(context["extracted_inventory"]["path"]))
        with zipfile.ZipFile(archive) as zf:
            checked = inventory.verify_extracted(extract, source.ARCHIVE_SHA256, inventory.members(zf))
        require(checked["inventory_sha256"] == context["inventory_sha256"], "OSSDD source replay differs")
    ident = identity(context)
    parent = source.directory(root, *FAMILY, "components", create=True)
    dest = parent / digest(ident)
    tables, metrics = derive(context, rows)
    del rows
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        source.check_file(dest / "manifest.json")
        m = verify_manifest(dest, SCHEMA)
        require(m["identity"] == ident, "OSSDD VTOR component identity differs")
        compare_component(dest, m, tables, metrics)
    else:
        with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
            stage = Path(tmp) / dest.name
            stage.mkdir()
            for name, table in tables.items():
                pq.write_table(table, stage / (name + ".parquet"), compression="zstd")
            write_json(stage / "summary.json", metrics)
            write_json(stage / "manifest.json", dict(schema=SCHEMA, identity=ident, identity_sha256=dest.name,
                       counts={n: len(t) for n, t in tables.items()},
                       files={p.name: source.sha256(p) for p in sorted(stage.iterdir())}))
            compare_component(stage, verify_manifest(stage, SCHEMA), tables, metrics)
            acq.publish_directory(stage, dest)
    del tables
    # Re-open independently from stored paths, not from the in-memory builder inputs.
    verify(root, dest)
    return dest, metrics


class Component:
    """Native and structural namespaces, explicit source access and optional graph view."""
    def __init__(self, root, component):
        self.root = acq.filesystem_root(Path(root))
        self.directory = owned(self.root, component, FAMILY + ("components",), direct=True)
        self.manifest = verify(self.root, self.directory)
        self.inputs = self.manifest["identity"]["inputs"]
        self.native = owned(self.root, self.inputs["catalog"]["path"], CATALOG_FAMILY, direct=True)
        self._manifest_sha = source.sha256(self.directory / "manifest.json")

    def read(self, relation, *, columns=None, filters=None):
        source.check_file(self.directory / "manifest.json")
        require(source.sha256(self.directory / "manifest.json") == self._manifest_sha,
                "OSSDD VTOR component manifest changed")
        if relation in NATIVE:
            path, schema = self.native, catalog.SCHEMA
            require(ref(self.root, path) == self.inputs["catalog"], "OSSDD bound catalog changed")
        else:
            require(relation in self.manifest["counts"], "Unknown OSSDD VTOR relation")
            path, schema = self.directory, SCHEMA
        name = relation + ".parquet"
        verify_manifest(path, schema, only=[name])
        return pq.read_table(path / name, columns=columns, filters=filters)

    def source_path(self, file_id):
        records = self.read("source_files", filters=[("file_id", "=", file_id)]).to_pylist()
        require(len(records) == 1, "Unknown OSSDD source file")
        r = records[0]
        extract = owned(self.root, self.inputs["extracted_inventory"]["path"],
                        ("enhancements", "ossdd", "source"), direct=True)
        require(ref(self.root, extract) == self.inputs["extracted_inventory"], "OSSDD extracted inventory changed")
        path = owned(self.root, extract / "files" / r["relative_path"],
                     ("enhancements", "ossdd", "source", extract.name, "files"))
        require(path.is_file() and path.stat().st_size == r["size_bytes"] and source.sha256(path) == r["sha256"],
                "OSSDD source asset bytes differ")
        return path

    def graph(self, *, node_types=None):
        import networkx as nx
        graph = nx.MultiDiGraph()
        for batch in self.read("graph_nodes").to_batches(max_chunksize=16384):
            for row in batch.to_pylist():
                if node_types is None or row["node_type"] in node_types:
                    graph.add_node(row["node_id"], **row)
        for batch in self.read("graph_edges").to_batches(max_chunksize=16384):
            for row in batch.to_pylist():
                if row["source_id"] in graph and row["target_id"] in graph:
                    graph.add_edge(row["source_id"], row["target_id"], key=row["edge_id"], **row)
        return graph


def attach(root, base_model, component):
    """Publish a pointer-only composition; never modify the baseline model."""
    root = acq.filesystem_root(Path(root))
    base = owned(root, base_model, ("enhancements", "vtor", "models"))
    comp = owned(root, component, FAMILY + ("components",), direct=True)
    base_ref, comp_ref = ref(root, base), ref(root, comp)
    dataset_model.open_model(root, base)
    verify(root, comp)
    require(ref(root, base) == base_ref and ref(root, comp) == comp_ref, "Attachment inputs changed")
    ident = dict(schema=MODEL_SCHEMA, base_model=base_ref, ossdd_component=comp_ref)
    parent = source.directory(root, *FAMILY, "models", create=True)
    dest = parent / digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
            stage = Path(tmp) / dest.name
            stage.mkdir()
            write_json(stage / "manifest.json", dict(schema=MODEL_SCHEMA, identity=ident,
                       identity_sha256=dest.name, files={}))
            verify_manifest(stage, MODEL_SCHEMA)
            acq.publish_directory(stage, dest)
    acq.check_plain(dest)
    source.check_file(dest / "manifest.json")
    require(verify_manifest(dest, MODEL_SCHEMA)["identity"] == ident, "OSSDD attachment differs")
    return dest


class Model:
    """Persistent opt-in composed reader; legacy dataset_model consumers unchanged."""
    def __init__(self, root, directory):
        self.root = acq.filesystem_root(Path(root))
        self.directory = owned(self.root, directory, FAMILY + ("models",), direct=True)
        source.check_file(self.directory / "manifest.json")
        m = verify_manifest(self.directory, MODEL_SCHEMA)
        ident = m["identity"]
        require(ident["schema"] == MODEL_SCHEMA and not m["files"], "Invalid OSSDD attachment")
        base = owned(self.root, ident["base_model"]["path"], ("enhancements", "vtor", "models"))
        comp = owned(self.root, ident["ossdd_component"]["path"], FAMILY + ("components",), direct=True)
        require(ref(self.root, base) == ident["base_model"] and ref(self.root, comp) == ident["ossdd_component"],
                "OSSDD attachment inputs differ")
        self.base = dataset_model.Catalog(self.root, base)
        self.ossdd = Component(self.root, comp)
        self.mode = self.base.mode

    def read(self, relation, *, columns=None, filters=None):
        layer, sep, name = relation.partition(".")
        if layer == "ossdd" and sep:
            return self.ossdd.read(name, columns=columns, filters=filters)
        return self.base.read(relation, columns=columns, filters=filters)

    def graph(self, *, mode="canonical", node_types=None):
        graph = self.base.graph(mode=mode, node_types=node_types)
        other = self.ossdd.graph(node_types=node_types)
        require(not set(graph).intersection(other), "OSSDD graph node namespace collision")
        graph.add_nodes_from(other.nodes(data=True))
        graph.add_edges_from(other.edges(keys=True, data=True))
        return graph


def run(root, source_catalog, *, base_model=None, verify_source=False):
    component, metrics = build(root, source_catalog, verify_source=verify_source)
    result = dict(metrics=metrics, digests=dict(component=source.sha256(component / "manifest.json")),
                  local=dict(component=acq.ordinary_path(component), source_files_rehashed=verify_source))
    manifest = verify_manifest(component, SCHEMA)
    result["digests"].update(source_catalog=manifest["identity"]["inputs"]["catalog"]["sha256"],
                             extracted_inventory=manifest["identity"]["inputs"]["inventory_sha256"])
    if base_model is not None:
        model = attach(root, base_model, component)
        result["local"]["model"] = acq.ordinary_path(model)
        result["digests"]["model"] = source.sha256(model / "manifest.json")
    return result
