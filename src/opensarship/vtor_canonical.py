"""Immutable, unfiltered canonical VTOR graph and original-byte inventory.

Source payloads remain in dataset/ (no duplicate imagery). Every file has a
stable path, size and SHA-256 node; XML documents additionally retain exact
bytes, including fields not interpreted by the scientific normalizers.
"""
from pathlib import Path
import hashlib
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, vtor, vtor_graph as vg
from .pipeline import load_tables, sha256_file, _fingerprint, STAGES
from .split_exports import digest, require, verify_manifest, write_json, parquet_table
from .preparation import ROOT_NAMES, REFERENCE, load_preparation_manifest
from .width_migration import derive_width_manifest
from .runtime import progress

SCHEMA = "opensarship-vtor-canonical-v1"
VERSION = "canonical_v1"
FILES = pa.schema([("file_id", pa.string()), ("dataset", pa.string()),
                   ("relative_path", pa.string()), ("file_kind", pa.string()),
                   ("size_bytes", pa.int64()), ("sha256", pa.string())])
XML = pa.schema([("file_id", pa.string()), ("xml_bytes", pa.large_binary())])
DATASET_DIRS = {v: k for k, v in ROOT_NAMES.items()}
GROUP_FIELDS = ("canonical_observation_id", "vessel_candidate_group_id",
                "data_take_group_id", "split_group_acquisition_id",
                "split_group_vessel_id", "split_group_id")
SOURCE_FINGERPRINTS = ("file_inventory", "image_associations", "observation_groups", "research_eligibility")


def inventory(manifest):
    """All canonical files, including documents and files ineligible for VQA."""
    rows = []
    for row in manifest.rows:
        rel = row["destination"]
        if rel:
            rel = vtor.safe_relative(rel)
            size, sha = manifest.after[rel]
            rows.append(dict(file_id=vtor.uid("source_file", rel), dataset=ROOT_NAMES[rel.split("/")[0]],
                             relative_path=rel, file_kind=row["file_kind"], size_bytes=size, sha256=sha))
    require(len(rows) == len(manifest.after) == len({r["relative_path"] for r in rows}), "Canonical file inventory differs")
    return sorted(rows, key=lambda r: r["relative_path"])


def source_file_path(root, row):
    path = acq.filesystem_path(Path(root)/"dataset"/vtor.safe_relative(row["relative_path"]))
    acq.check_plain(path)
    require(path.is_file() and path.stat().st_size == row["size_bytes"]
            and sha256_file(path) == row["sha256"], "Canonical source bytes differ: "+row["relative_path"])
    return path


def canonical_tables(cfg):
    """Construct the original source hierarchy without enhancement decisions."""
    p2 = load_tables(cfg, "inventory", ["df_data_take_groups"])
    p4 = load_tables(cfg, "metadata", ["df_ship_raw", "df_scenes"])
    p6 = load_tables(cfg, "redundancy", ["df_vessel_identity_edges", "df_cross_product_candidates", "df_split_constraint_edges"])
    p7 = load_tables(cfg, "compiled", ["df_compiled", "df_compiled_images"])
    p8 = load_tables(cfg, "characterization", ["df_image_characteristics", "df_image_geometry",
                                                   "df_image_channel_statistics", "df_image_research_eligibility"])
    p9 = load_tables(cfg, "population", ["df_phase9_observation_eda"])
    obs, images = p7["df_compiled"], p7["df_compiled_images"]
    # The existing structural writer expects an omission record for every
    # entity. The neutral records are not approvals: null is unevaluated.
    oo = [dict(observation_id=k, flag_observation_omitted=False) for k in obs.observation_id]
    oi = [dict(image_id=r.image_id, observation_id=r.observation_id, flag_image_omitted=False)
          for r in images.itertuples(index=False)]
    tables = vtor.build_tables(*map(vtor.rows, (obs, images, p4["df_ship_raw"], p4["df_scenes"],
        p2["df_data_take_groups"], p6["df_vessel_identity_edges"], p6["df_cross_product_candidates"],
        p8["df_image_characteristics"])), oo, oi)
    for r in tables["observations"]:
        r["omitted"] = None
    for r in tables["rasters"]:
        r["eligible"] = None
    for r in tables["eligibility"]:
        r.update(scope="enhancement_not_evaluated", eligible=None, evidence_json="{}")
    vtor.validate(tables)
    # The complete normalized row projections preserve field-level evidence
    # beyond the core typed structural schema; raw bytes remain authoritative.
    projections = {
        "observation_metadata": obs, "image_metadata": images,
        "image_characteristics": p8["df_image_characteristics"],
        "image_geometry": p8["df_image_geometry"],
        "image_channel_statistics": p8["df_image_channel_statistics"],
        "source_image_quality": p8["df_image_research_eligibility"],
        "population_features": p9["df_phase9_observation_eda"],
        "constraint_edges": p6["df_split_constraint_edges"],
        "group_members": obs[["observation_id", *GROUP_FIELDS]].melt(
            id_vars="observation_id", var_name="group_kind", value_name="group_id"),
    }
    return tables, projections


def topology(tables, files):
    """Typed source graph; all canonical files are connected to their dataset."""
    nodes = [vg.node(name, r[vtor.KEYS[name]]) for name in vg.STRUCTURAL_NODES for r in tables[name]]
    nodes.extend(vg.node("source_files", r["file_id"]) for r in files)
    nodes.extend(vg.node("datasets", n) for n in sorted({r["dataset"] for r in files}))
    by_path = {r["relative_path"]: r for r in files}
    edges = []
    def link(a, b, role, name, key, status="source"):
        edges.append(vg.edge(a, b, role, name, key, status))
    for name, links in vg.LINKS.items():
        for row in tables[name]:
            key = row[vtor.KEYS[name]]
            for target, field, role, status in links:
                if row[field] is not None:
                    link(vg.nid(name,key), vg.nid(target,row[field]), role,name,key,status)
    for row in tables["eligibility"]:
        target = {"observation":"observations","raster":"rasters"}[row["entity_type"]]
        link(vg.nid("eligibility",row["decision_id"]),vg.nid(target,row["entity_id"]),
             "ELIGIBILITY_OF","eligibility",row["decision_id"],"unevaluated")
    for name, role in (("identity_edges","LEGACY_IDENTITY"),("temporal_candidates","LEGACY_TEMPORAL")):
        for r in tables[name]:
            link(vg.nid("observations",r["observation_id_a"]),vg.nid("observations",r["observation_id_b"]),
                 role,name,r["edge_id"],"candidate")
    for r in tables["raster_lineage"]:
        a,b=r["child_raster_id"],r["parent_raster_id"]
        link(vg.nid("rasters",a),vg.nid("rasters",b),r["relation"],"raster_lineage",vtor.uid("lineage",a,b))
    for r in files:
        key=r["file_id"]
        link(vg.nid("source_files",key),vg.nid("datasets",r["dataset"]),"FILE_IN_DATASET","source_files",key)
    for r in tables["rasters"]:
        file=by_path.get(r["relative_path"].removeprefix("dataset/"))
        require(file is not None and file["sha256"]==r["sha256"],"Native raster missing from canonical inventory")
        link(vg.nid("rasters",r["raster_id"]),vg.nid("source_files",file["file_id"]),
             "RASTER_BYTES","rasters",r["raster_id"])
    for r in tables["source_records"]:
        path=DATASET_DIRS[r["dataset"]]+"/"+r["relative_path"].replace("\\","/")
        file=by_path.get(path)
        require(file is not None and file["sha256"]==r["source_sha256"],"Source XML missing from canonical inventory")
        link(vg.nid("source_records",r["xml_record_id"]),vg.nid("source_files",file["file_id"]),
             "XML_BYTES","source_records",r["xml_record_id"])
    # Files in product directories (including acquisition XML) link to the
    # product even if they contain no target record.
    products={r["scene_id"] for r in tables["source_products"]}
    for r in files:
        matches=products.intersection(Path(r["relative_path"]).parts)
        require(len(matches)<=1,"Ambiguous source product directory")
        for scene in matches:
            link(vg.nid("source_files",r["file_id"]),vg.nid("source_products",scene),
                 "FILE_IN_PRODUCT","source_files",r["file_id"])
    ids={n["node_id"] for n in nodes}
    require(len(ids)==len(nodes) and all(e["source_id"] in ids and e["target_id"] in ids for e in edges)
            and len({(e["source_id"],e["target_id"],e["edge_id"]) for e in edges})==len(edges),
            "Invalid canonical graph topology")
    return nodes, edges


def build(root, cfg, source):
    """Build or verify a golden-candidate canonical catalog after source verification."""
    root=Path(root).resolve()
    require(source["approved_reference_status"]=="PASSED","Canonical scientific reference requires review")
    anchor=load_preparation_manifest(root)
    current,pending=derive_width_manifest(root/"dataset",anchor)
    require(not pending and current.metadata["expected_file_inventory"]==source["file_inventory"],
            "Canonical inventory fingerprint differs")
    files=inventory(current)
    identity=dict(schema=SCHEMA, version=VERSION, mode="canonical",
                  source={k:source[k]["sha256"] for k in SOURCE_FINGERPRINTS},
                  reference_sha256=sha256_file(root/REFERENCE),
                  stages={STAGES[p]:_fingerprint(p) for p in range(2,10)},
                  generators={n:sha256_file(Path(__file__).with_name(n)) for n in
                              ("vtor_canonical.py","vtor.py","vtor_graph.py","split_exports.py")},
                  pandas=pd.__version__,pyarrow=pa.__version__)
    parent=acq.filesystem_path(root/"enhancements/vtor/canonical"/VERSION)
    parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verified=verify(dest)
        require(verified["identity"]==identity and pq.read_table(dest/"source_files.parquet").to_pylist()==files,
                "Canonical catalog source roster changed")
        return dest
    tables,projections=canonical_tables(cfg)
    require(len(tables["observations"])==source["counts"]["observations"] and
            len(tables["rasters"])==source["counts"]["images"] and len(files)==source["counts"]["files"],
            "Canonical roster differs from reference")
    nodes,edges=topology(tables,files)
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        counts={};json_columns={}
        def save(name,table):
            p=stage/(name+".parquet");pq.write_table(table,p,compression="zstd")
            require(pq.read_table(p).equals(table),"Canonical relation round-trip differs: "+name)
            counts[name]=table.num_rows
        for name,rows in progress(tables.items(),desc="Writing canonical VTOR relations"):
            save(name,vtor.arrow_table(name,rows))
        for name,df in projections.items():
            # Absolute workstation paths are non-source implementation details;
            # dataset-relative paths and all other normalized fields are retained.
            df=df.drop(columns=[c for c in df if "filepath" in c.lower() or "absolute_path" in c.lower()])
            table,json_columns[name]=parquet_table(df)
            save(name,table)
        save("source_files",pa.Table.from_pylist(files,schema=FILES))
        save("graph_nodes",vg.arrow("nodes",nodes))
        save("graph_edges",vg.arrow("edges",edges))
        xml=[r for r in files if r["file_kind"]=="xml"]
        with pq.ParquetWriter(stage/"xml_documents.parquet",XML,compression="zstd") as writer:
            for r in progress(xml,desc="Preserving complete canonical XML documents"):
                raw=source_file_path(root,r).read_bytes()
                require(hashlib.sha256(raw).hexdigest()==r["sha256"],"XML changed while opening")
                writer.write_table(pa.Table.from_pylist([dict(file_id=r["file_id"],xml_bytes=raw)],schema=XML))
        counts["xml_documents"]=len(xml)
        write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=identity,identity_sha256=dest.name,
                   counts=counts,json_columns=json_columns,files={p.name:sha256_file(p) for p in stage.iterdir()}))
        verify(stage)
        acq.publish_directory(stage,dest)
    return dest


def verify(directory):
    """Verify manifest, source conservation and absence of enhancement decisions."""
    directory=Path(directory)
    m=verify_manifest(directory,SCHEMA)
    required=set(vtor.SPECS)|{"source_files","xml_documents","graph_nodes","graph_edges",
              "observation_metadata","image_metadata","image_characteristics","image_geometry",
              "image_channel_statistics","source_image_quality","population_features","constraint_edges","group_members"}
    require(set(m["counts"])==required and set(m["files"])=={k+".parquet" for k in required},
            "Canonical relation inventory differs")
    for name,n in m["counts"].items():
        require(pq.ParquetFile(directory/(name+".parquet")).metadata.num_rows==n,"Canonical relation count differs")
    files=pq.read_table(directory/"source_files.parquet").to_pylist()
    by_id={r["file_id"]:r for r in files}
    require(len(by_id)==len(files)==len({r["relative_path"] for r in files}),"Duplicate canonical source")
    xml_ids=set()
    for batch in pq.ParquetFile(directory/"xml_documents.parquet").iter_batches(batch_size=1):
        for r in batch.to_pylist():
            key=r["file_id"];file=by_id.get(key)
            require(key not in xml_ids and file is not None and file["file_kind"]=="xml" and
                    hashlib.sha256(r["xml_bytes"]).hexdigest()==file["sha256"],"Canonical XML bytes differ")
            xml_ids.add(key)
    require(xml_ids=={r["file_id"] for r in files if r["file_kind"]=="xml"},"Canonical XML coverage differs")
    for name,col in (("observations","omitted"),("rasters","eligible"),("eligibility","eligible")):
        values=pq.read_table(directory/(name+".parquet"),columns=[col])[col]
        require(values.null_count==len(values),"Canonical data contains enhancement decisions")
    require(m["counts"]["raster_attempts"]==0,"Canonical contains derived raster attempts")
    return m


class Catalog:
    """Read immutable canonical relations, source assets and the source graph."""
    def __init__(self,root,directory,*,expected_sha256=None):
        self.root=Path(root).resolve();self.directory=Path(directory)
        require(self.directory.resolve().is_relative_to((self.root/"enhancements/vtor/canonical").resolve()),
                "Canonical directory outside workspace")
        if expected_sha256 is not None:
            require(sha256_file(self.directory/"manifest.json")==expected_sha256,"Canonical manifest differs")
        self.manifest=verify(self.directory)

    def read(self,name,*,columns=None,filters=None):
        require(name in self.manifest["counts"],"Unknown canonical relation")
        file=name+".parquet"
        verify_manifest(self.directory,SCHEMA,only=[file])
        return pq.read_table(self.directory/file,columns=columns,filters=filters)

    def source_path(self,file_id):
        rows=self.read("source_files",filters=[("file_id","=",file_id)]).to_pylist()
        require(len(rows)==1,"Unknown canonical file")
        return source_file_path(self.root,rows[0])

    def graph(self,*,node_types=None):
        import networkx as nx
        g=nx.MultiDiGraph()
        for row in self.read("graph_nodes").to_pylist():
            if node_types is None or row["node_type"] in node_types:
                g.add_node(row["node_id"],**row)
        for row in self.read("graph_edges").to_pylist():
            if row["source_id"] in g and row["target_id"] in g:
                g.add_edge(row["source_id"],row["target_id"],key=row["edge_id"],**row)
        return g
