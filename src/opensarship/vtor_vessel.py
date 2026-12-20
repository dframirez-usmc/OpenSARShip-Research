"""Incremental, candidate-only vessel view over the three immutable VTOR parents."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import islice, zip_longest
import json
from pathlib import Path
import re
import tempfile

import networkx as nx
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, vtor, vtor_identity as vi, vtor_graph as vg
from . import orientation_enhancements
from . import vtor_associations as ledger, vtor_evidence as evidence
from .pipeline import _verify_checkpoint, load_tables, sha256_file
from .split_exports import digest, read_json, require, verify_manifest, write_json

VERSION = "v0.1.0"
SCHEMA = "opensarship-vtor-vessel-v1"
POLICY = dict(version=ledger.POLICY_VERSION, event="vessel_times", target="observations",
              encounter="singleton_per_event", acceptance="none", max_full_span_s=1200,
              measurement="unchanged", offset="AIS minus SAR in seconds",
              coordinates="unmodified product pixels; conditional native offset; derivative transform",
              motion="deferred", channel_index="zero_based", topology="union_with_parent_graph")
SPECS = {
    "product_details": (
        "scene_id:s! mission:s mode:s orbit:i pass_direction:s slice_number:i start_utc:s stop_utc:s "
        "relative_orbit:i slice_count:i sample_type:s resolution_class:s "
        "first_line_utc:s last_line_utc:s processor:s range_spacing_m:f azimuth_spacing_m:f "
        "range_looks:f azimuth_looks:f width_px:i height_px:i range_sampling_mhz:f line_interval_s:f "
        "xml_status:s! xml_count:i!"),
    "product_documents": (
        "document_id:s! scene_id:s! dataset:s! relative_path:s! source_sha256:s! parsed_sha256:s! "
        "declared_product:s processing_time_raw:s swath:s calibration_raw:s calibration_factor_raw:s"),
    "metadata_sections": (
        "section_id:s! document_id:s! block:s! element:s! block_index:i! child_index:i! children:i!"),
    "product_bands": "band_id:s! scene_id:s! section_id:s swath:s polarization:s band_names:s source:s!",
    "patches": (
        "patch_id:s! observation_id:s! xml_record_id:s! frame:s! upper_left_x:i upper_left_y:i "
        "lower_right_x:i lower_right_y:i center_x:i center_y:i bounds_status:s! negative_bounds:b "
        "reordered:b noise_block:b! interference:b interference_status:s! port:b port_status:s! "
        "multi_ship:b multi_ship_status:s!"),
    "patch_neighbors": "link_id:s! patch_id:s! observation_id:s! evidence_id:s! status:s!",
    "sar_details": ("observation_id:s! xml_record_id:s! north_direction_deg:f chip_direction_deg:f "
                    "incidence_angle_deg:f elevation_angle_deg:f slant_range_time_raw:f slant_status:s! manual_width_m:f"),
    "sar_ais_matches": ("observation_id:s! xml_record_id:s! ais_record_id:s! projected_position_id:s! "
                        "ais_minus_sar_s:f distance_error_m:f length_error_m:f length_error_rate:f"),
    "ais_details": "ais_record_id:s! xml_record_id:s! position_accuracy_code:i rotation_raw:f draught_raw:f",
    "mt_snapshots": "observation_id:s! xml_record_id:s! retrieval_utc:s block_present:b!",
    "raster_assets": ("raster_id:s! patch_id:s! frame:s! storage_format:s dtype:s representation_role:s! "
                      "source_link:s registration:s! origin_x_px:f origin_y_px:f footprint:s! "
                      "attempt_id:s run_id:s radiometry:s interpolation:s"),
    "raster_bands": "band_id:s! raster_id:s! channel_index:i! product_band_id:s mapping_status:s!",
    "lineage_roles": "link_id:s! child_raster_id:s! parent_raster_id:s! parent_role:s! run_id:s status:s!",
    "encounters": "encounter_id:s! vessel_time_id:s!",
    "associations": ledger.SPEC,
    "review_history": ledger.SPEC,
    "nodes": vg.SPECS["nodes"].replace(":s", ":s!"),
    "edges": vg.SPECS["edges"].replace(":s", ":s!"),
}
KEYS = {name: spec.split()[0].split(":")[0] for name, spec in SPECS.items()}
KEYS["edges"] = "edge_id"
TYPES = {"s": pa.string(), "f": pa.float64(), "i": pa.int64(), "b": pa.bool_()}


def schema(name):
    fields = []
    for spec in SPECS[name].split():
        key, kind = spec.split(":")
        fields.append(pa.field(key, TYPES[kind[0]], nullable=not kind.endswith("!") and key != KEYS[name]))
    return pa.schema(fields)


@dataclass(frozen=True)
class Parents:
    structural: Path
    identity: Path
    graph: Path

    def fingerprints(self):
        return {name: sha256_file(path / "manifest.json") for name, path in vars(self).items()}

    def verify(self):
        vtor.verify(self.structural)
        vi.verify(self.identity, self.structural)
        vg.verify(self.graph, self.structural, self.identity)


def _acquisitions(root, parents):
    """Resolve the *same* verified Phase 4 checkpoint used by structural VTOR."""
    from .preparation import latest_prepared
    expected = read_json(parents.structural / "manifest.json")["identity"].get("phase_checkpoints", {}).get("4")
    if expected is None:  # Minimal synthetic parents have no acquisition checkpoint.
        return []
    cfg, _, _ = latest_prepared(root)
    require(_verify_checkpoint(cfg, 4)["checkpoint_sha256"] == expected, "Stale acquisition checkpoint")
    return vtor.rows(load_tables(cfg, 4, ["df_acquisition_xml"])["df_acquisition_xml"])


def resolve(root, enhancement_version="unsplit_v1"):
    """Select a unique verified parent chain. Do not build or refresh upstream products."""
    from .preparation import require_finalized_dataset, REFERENCE
    from .omitted_observations import load_omissions
    from .split_exports import SCHEMA as INPUT_SCHEMA
    root = Path(root).resolve()
    require(re.fullmatch(r"(?:unsplit_)?v[1-9][0-9]*", enhancement_version), "Invalid enhancement version")
    cfg = require_finalized_dataset(root)
    checkpoints = {str(p): _verify_checkpoint(cfg, p)["checkpoint_sha256"] for p in (2, 4, 6, 7, 8)}
    omission = sha256_file(load_omissions(root, cfg)[0] / "manifest.json")
    reference = sha256_file(root / REFERENCE)

    def candidates(path):
        for f in sorted(acq.filesystem_path(root / path).glob("*/manifest.json")):
            if re.fullmatch("[0-9a-f]{64}", f.parent.name):
                yield f.parent, read_json(f)["identity"]

    inputs = {sha256_file(d/"manifest.json"): d for d, m in candidates("enhancements/vqa_inputs/"+enhancement_version)
              if m.get("omissions_manifest_sha256") == omission and m.get("enhancement_version") == enhancement_version
              and all(m["phase_checkpoints"][k] == checkpoints[k] for k in ("7", "8"))
              and m["phase_checkpoints"]["9"] == _verify_checkpoint(cfg, 9)["checkpoint_sha256"]}
    base = Path("enhancements/metadata")
    structural = {sha256_file(d/"manifest.json"): d for d, m in candidates(base/"vtor"/vtor.VERSION)
                  if m.get("enhancement_version") == enhancement_version and m["phase_checkpoints"] == checkpoints
                  and m["omissions_manifest"] == omission and m["unsplit_manifest"] in inputs
                  and m["reference_sha256"] == reference and m["policy"] == vtor.POLICY}
    identities = {sha256_file(d/"manifest.json"): (structural[m["structural_manifest"]], d)
                  for d, m in candidates(base/"vtor_identity"/vi.VERSION)
                  if m["structural_manifest"] in structural and m["policy"] == vi.POLICY}
    chains = [Parents(*identities[m["identity_manifest"]], d)
              for d, m in candidates(base/"vtor_graph"/vg.VERSION)
              if m["identity_manifest"] in identities and m["policy"] == vg.POLICY
              and m["structural_manifest"] in structural]
    require(len(chains) == 1, f"Expected one matching VTOR graph chain, found {len(chains)}. "
            "Build missing vtor-graph parents or supply explicit verified Parents via Python.")
    parents = chains[0]
    parent = read_json(parents.structural/"manifest.json")["identity"]
    unsplit = inputs[parent["unsplit_manifest"]]
    verify_manifest(unsplit, INPUT_SCHEMA)
    ground = vtor.existing_ground_products(root, unsplit)
    require(parent["ground_manifests"] == {kind: h for kind, _, h, _ in ground}, "Stale imagery parents")
    return parents


def _evidence(root, parents):
    product = parents.structural
    def indexed(name, key=None, columns=None):
        return vtor.index(list(vg.parquet_rows(product, name, columns)), key or vtor.KEYS[name])

    out = {name: [] for name in SPECS if name not in ("nodes", "edges")}
    obs = indexed("observations")
    events, vessels = indexed("vessel_times"), indexed("vessels")
    out["encounters"] = [dict(encounter_id=ledger.encounter(k), vessel_time_id=k) for k in events]
    out["associations"] = list(ledger.crosswalk(obs.values(), events.values()))
    ledger.validate_crosswalk(obs, events, vessels, out["associations"])
    docs = defaultdict(list)
    for doc in _acquisitions(root, parents):
        docs[doc["scene_id"]].append(doc)
    for scene in vg.parquet_rows(product, "source_products"):
        for name, rows in evidence.product_evidence(scene, docs.pop(scene["scene_id"], [])).items():
            out[name].extend(rows)
    require(not docs, "Orphan acquisition document")
    ais = indexed("ais_records", "observation_id", ["observation_id", "ais_record_id", "xml_record_id", "ais_datetime_utc"])
    projected = {}
    for pos in vg.parquet_rows(product, "position_evidence", ["position_id", "observation_id", "ais_record_id", "kind"]):
        if pos["kind"] == "ais_projected":
            target = pos["observation_id"]
            require(target not in projected and pos["ais_record_id"] == ais[target]["ais_record_id"],
                    "Projected AIS occurrence mismatch")
            projected[target] = pos["position_id"]
    for s in vg.parquet_rows(product, "source_records"):
        k = s["observation_id"]
        for name, row in evidence.target_evidence(s, obs[k], ais[k]).items():
            if name == "sar_ais_matches":
                require(projected.get(k) == row["projected_position_id"], "Missing source projection")
            out[name].append(row)
    patches = vtor.index(out["patches"], "observation_id")
    require(patches.keys() == obs.keys(), "Missing target patch")
    runs = read_json(product/"manifest.json")["identity"]["ground_manifests"]
    attempts = {}
    for a in vg.parquet_rows(product, "raster_attempts"):
        z = json.loads(a["evidence_json"])
        slot = a["kind"], a["native_image_id"]
        require(slot not in attempts, "Ambiguous processing run")
        require(a["kind"] in runs and a["attempt_id"] == vtor.uid("attempt", runs[a["kind"]], slot[1])
                and z["observation_id"] == a["observation_id"] and z["image_id"] == slot[1],
                "Raster attempt lineage mismatch")
        attempts[slot] = dict(attempt_id=a["attempt_id"], radiometry=z.get("radiometry"),
                              interpolation=z.get("interpolation"))
    # Mirror the Phase 8 geometry check even when a non-primary file happens
    # to have exactly the extent reported by XML.
    primary = {}
    for r in vg.parquet_rows(product, "rasters", ["observation_id", "kind", "representation",
                                                  "width_px", "height_px"]):
        if r["kind"] == "native" and r["representation"] == "Patch":
            require(r["observation_id"] not in primary, "Multiple primary Patch rasters")
            primary[r["observation_id"]] = (r["width_px"], r["height_px"])
    bands = defaultdict(list)
    for b in out["product_bands"]:
        if b["polarization"]:
            bands[b["scene_id"], b["polarization"]].append(b["band_id"])
    rasters = {}
    for r in vg.parquet_rows(product, "rasters"):
        k, target = r["raster_id"], r["observation_id"]
        asset = evidence.asset(r, patches[target], attempts, runs, primary.get(target))
        out["raster_assets"].append(asset)
        rasters[k] = dict(kind=r["kind"], native_image_id=r["native_image_id"], run_id=asset["run_id"])
        matches = bands.get((obs[target]["scene_id"], r["polarization"]), [])
        for i in range(r["channel_count"] or 0):
            status = ("unresolved" if not matches else "ambiguous" if len(matches) > 1 or
                      r["channel_count"] != 1 else "polarization_candidate")
            out["raster_bands"].append(dict(band_id=vtor.uid("band", k, i), raster_id=k,
                channel_index=i, product_band_id=matches[0] if status == "polarization_candidate" else None,
                mapping_status=status))
    for row in vg.parquet_rows(product, "raster_lineage"):
        a, b = row["child_raster_id"], row["parent_raster_id"]
        is_derived = row["relation"] == "derived_from"
        role = rasters[b]["kind"] if is_derived else "source_image_association"
        out["lineage_roles"].append(dict(link_id=vtor.uid("parent", a, b, role), child_raster_id=a,
            parent_raster_id=b, parent_role=role, run_id=rasters[a]["run_id"],
            status="source" if is_derived else "candidate"))
    evidence.validate_lineage(rasters, out["lineage_roles"])
    return out


# These rows add nodes and links. One-to-one scalar details extend existing
# entities without copying the structural graph or adding artificial levels.
LINKS = {
    "encounters": [],
    "product_documents": [("source_products", "scene_id", "DESCRIBES_PRODUCT")],
    "metadata_sections": [("product_documents", "document_id", "SECTION_OF")],
    "product_bands": [("source_products", "scene_id", "BAND_OF_PRODUCT"),
                      ("metadata_sections", "section_id", "BAND_METADATA")],
    "patches": [("observations", "observation_id", "PRIMARY_TARGET")],
    "mt_snapshots": [("observations", "observation_id", "MT_FOR_TARGET"),
                     ("source_records", "xml_record_id", "MT_FROM_XML")],
    "sar_ais_matches": [("observations", "observation_id", "MATCH_FOR_TARGET"),
                        ("ais_records", "ais_record_id", "MATCHED_RECORD"),
                        ("position_evidence", "projected_position_id", "SOURCE_PROJECTION")],
    "raster_bands": [("rasters", "raster_id", "CHANNEL_OF"), ("product_bands", "product_band_id", "POSSIBLE_BAND")],
}


def topology(tables):
    unresolved = {r["scene_id"] for r in tables["product_details"] if r["xml_status"] != "linked"}
    for name, links in LINKS.items():
        for row in tables[name]:
            key = row[KEYS[name]]
            yield "nodes", vg.node(name, key)
            for dest, field, role in links:
                if row[field] is not None:
                    uncertain = role == "POSSIBLE_BAND" or (dest == "source_products" and row[field] in unresolved)
                    yield "edges", vg.edge(vg.nid(name, key), vg.nid(dest, row[field]), role, name,
                                           key, "candidate" if uncertain else "source")
    for r in tables["raster_assets"]:
        k = r["raster_id"]
        for table, field, role in (("patches", "patch_id", "REPRESENTS_PATCH"),
                                   ("raster_attempts", "attempt_id", "OUTPUT_OF")):
            if r[field] is not None:
                status = "candidate" if r["registration"] == "standalone_unverified" else "source"
                yield "edges", vg.edge(vg.nid("rasters", k), vg.nid(table, r[field]), role, "raster_assets", k, status)
    for r in tables["lineage_roles"]:
        yield "edges", vg.edge(vg.nid("rasters", r["child_raster_id"]), vg.nid("rasters", r["parent_raster_id"]),
                               "PARENT_ROLE", "lineage_roles", r["link_id"], r["status"])
    for r in tables["associations"]:
        yield "edges", vg.edge(vg.nid(r["child_type"], r["child_id"]), vg.nid(r["parent_type"], r["parent_id"]),
                               r["relation"], "associations", r["decision_id"], r["status"])


def relations(root, parents):
    tables = _evidence(root, parents)
    for name, rows in tables.items():
        keys = {row[KEYS[name]] for row in rows}
        require(len(keys) == len(rows) and None not in keys, "Duplicate or missing "+name+" key")
        yield name, rows
    for name in ("nodes", "edges"):
        yield name, (row for kind, row in topology(tables) if kind == name)


def _batches(name, rows):
    iterator = iter(rows)
    while chunk := list(islice(iterator, 8192)):
        table = pa.Table.from_pylist(chunk, schema=schema(name))
        for field in table.schema:
            require(field.nullable or not table[field.name].null_count, "Missing "+name+"."+field.name)
        yield table


def _identity(parents):
    return dict(schema=SCHEMA, version=VERSION, parents=parents.fingerprints(), policy=POLICY,
                generators={p.name: sha256_file(p) for p in map(Path, (
                    __file__, ledger.__file__, evidence.__file__, orientation_enhancements.__file__))},
                pyarrow=pa.__version__, networkx=nx.__version__)


def summary(parents, counts):
    base = read_json(parents.structural/"summary.json")
    graph = read_json(parents.graph/"summary.json")
    require(counts["encounters"] == base["time_candidates"] and counts["patches"] == base["observations"]
            and counts["raster_assets"] == base["native_rasters"] + base["derived_rasters"], "Coverage mismatch")
    return dict(product_targets=base["observations"], events=base["time_candidates"],
                vessel_candidates=base["vessel_candidates"], encounters=counts["encounters"],
                patches=counts["patches"], rasters=counts["raster_assets"], channels=counts["raster_bands"],
                withheld_or_completed_attempts=base["raster_attempts"], omitted_targets=base["omitted_observations"],
                omitted_native=base["omitted_native_rasters"], accepted_memberships=0,
                graph_nodes=graph["graph_nodes"]+counts["nodes"], graph_edges=graph["graph_edges"]+counts["edges"])


def verify(directory, root, parents, *, reconstruct=False, _parents_checked=False):
    directory = Path(directory)
    m = verify_manifest(directory, SCHEMA)
    require(m["identity"] == _identity(parents), "Stale vessel parents or implementation")
    if not _parents_checked:
        parents.verify()
    require(set(m["files"]) == {n+".parquet" for n in SPECS} | {"schema.json", "policy.json", "summary.json"}
            and set(m["counts"]) == set(SPECS) and read_json(directory/"schema.json") == SPECS
            and read_json(directory/"policy.json") == POLICY, "Unexpected vessel schema, policy or files")
    for name, rows in relations(root, parents):
        source = pq.ParquetFile(directory/(name+".parquet"))
        require(source.schema_arrow == schema(name) and source.metadata.num_rows == m["counts"][name],
                "Vessel schema or count mismatch: "+name)
        for a, b in zip_longest(source.iter_batches(batch_size=8192), _batches(name, rows)):
            require(a is not None and b is not None and pa.Table.from_batches([a]).equals(b),
                    "Vessel evidence mismatch: "+name)
    expected = summary(parents, m["counts"])
    require(read_json(directory/"summary.json") == expected, "Vessel summary mismatch")
    if reconstruct:
        load_graph(directory, parents, check=True)
    return m


def build(root, parents):
    root = Path(root).resolve()
    parents.verify()
    identity = _identity(parents)
    parent = acq.filesystem_path(root/"enhancements/metadata/vtor_vessel"/VERSION)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent/digest(identity)
    if dest.exists():
        verify(dest, root, parents, _parents_checked=True)
        return dest
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp)/dest.name
        stage.mkdir()
        counts = {}
        for name, rows in relations(root, parents):
            counts[name] = 0
            with pq.ParquetWriter(stage/(name+".parquet"), schema(name), compression="zstd") as writer:
                for table in _batches(name, rows):
                    writer.write_table(table)
                    counts[name] += table.num_rows
        write_json(stage/"schema.json", SPECS)
        write_json(stage/"policy.json", POLICY)
        write_json(stage/"summary.json", summary(parents, counts))
        write_json(stage/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
            counts=counts, files={p.name: sha256_file(p) for p in sorted(stage.iterdir())}))
        verify(stage, root, parents, _parents_checked=True)
        acq.publish_directory(stage, dest)
    verify_manifest(dest, SCHEMA)
    return dest


def check_inputs(directory, parents):
    """Verify the pinned files before reading through a notebook or report."""
    m = verify_manifest(directory, SCHEMA)
    require(m["identity"]["parents"] == parents.fingerprints(), "Stale vessel parents")
    for path, kind in ((parents.graph, vg.SCHEMA), (parents.identity, vi.SCHEMA),
                       (parents.structural, vtor.SCHEMA)):
        verify_manifest(path, kind)


def load_graph(directory, parents, *, node_types=None, check=False):
    """Read the union of the two persisted topologies, optionally as an induced subgraph."""
    directory = Path(directory)
    check_inputs(directory, parents)
    graph = vg.load_graph(parents.graph, node_types=node_types)
    for row in vg.parquet_rows(directory, "nodes"):
        key = row.pop("node_id")
        if node_types is None or row["node_type"] in node_types:
            require(key not in graph, "Duplicate vessel graph node")
            graph.add_node(key, **row)
    for row in vg.parquet_rows(directory, "edges"):
        a, b, key = (row.pop(k) for k in ("source_id", "target_id", "edge_id"))
        if node_types is not None and (a not in graph or b not in graph):
            continue
        require(a in graph and b in graph and not graph.has_edge(a, b, key), "Orphan or duplicate vessel edge")
        graph.add_edge(a, b, key=key, **row)
    if check:
        check_topology(graph, directory, parents, node_types)
    return graph


def check_topology(graph, directory, parents, node_types=None):
    nodes = edges = 0
    for path in (parents.graph, directory):
        for row in vg.parquet_rows(path, "nodes"):
            key = row.pop("node_id")
            if node_types is None or row["node_type"] in node_types:
                require(key in graph and graph.nodes[key] == row, "Node identity or provenance differs")
                nodes += 1
        for row in vg.parquet_rows(path, "edges"):
            a, b, key = (row.pop(k) for k in ("source_id", "target_id", "edge_id"))
            if node_types is not None and (a not in graph or b not in graph):
                continue
            require(graph.get_edge_data(a, b, key) == row, "Keyed edge status or provenance differs")
            edges += 1
    require((len(graph), graph.number_of_edges()) == (nodes, edges), "Graph coverage mismatch")
