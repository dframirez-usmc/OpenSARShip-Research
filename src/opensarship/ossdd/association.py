"""Independent, content-addressed OSSDD registration and association candidates."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq
import tifffile

from .. import acquisition as acq, dataset_model, vtor_canonical
from ..products import SENTINEL1_PATTERN
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, registration as reg, vtor as ov

SCHEMA = "opensarship-ossdd-association-v1"
FAMILY = ov.FAMILY + ("associations",)
S, I, F, B = pa.string(), pa.int64(), pa.float64(), pa.bool_()
SPECS = {
    "patch_search": pa.schema([("patch_id", S), ("prefix", S), ("candidate_scene_ids", pa.list_(S)),
        ("status", S), ("registrations", I), ("candidate_patch_origins", I), ("capped_templates", I)]),
    "template_inventory": pa.schema([("canonical_raster_id", S), ("observation_id", S),
        ("scene_id", S), ("prefix", S), ("polarization", S), ("status", S), ("anchors", I)]),
    "raster_search": pa.schema([("patch_raster_id", S), ("patch_id", S), ("status", S),
        ("templates", I), ("common_anchor_codes", I), ("capped_templates", I), ("proposals_tested", I)]),
    "registrations": pa.schema([("registration_id", S), ("patch_id", S), ("patch_raster_id", S),
        ("canonical_raster_id", S), ("observation_id", S), ("scene_id", S), ("polarization", S),
        ("offset_x", I), ("offset_y", I), ("width", I), ("height", I), ("anchor_support", I),
        ("correlation", F), ("normalized_residual", F), ("overlap_pixels", I), ("exact_pixels", B),
        ("target_x", I), ("target_y", I), ("candidate_scene_origin_x", I), ("candidate_scene_origin_y", I)]),
    "detection_candidates": pa.schema([("detection_id", S), ("registration_id", S), ("observation_id", S),
        ("patch_id", S), ("annotation_kind", S), ("status", S)]),
    "detection_status": pa.schema([("detection_id", S), ("patch_id", S), ("annotation_kind", S),
        ("status", S), ("candidate_observations", I), ("candidate_registrations", I)]),
    "repeat_groups": pa.schema([("observation_id", S), ("annotation_kind", S),
        ("patch_ids", pa.list_(S)), ("detection_ids", pa.list_(S)), ("patch_count", I)]),
}


def prefix(key):
    m = re.fullmatch(r"([0-9a-fA-F]{4})_\d+(?:_\d+)?", key)
    return m[1].lower() if m else None


def uid(scene_id):
    m = SENTINEL1_PATTERN.fullmatch(scene_id or "")
    return m["product_uid"].lower() if m and m["product_code"].startswith("GRD") else None


def select_patches(patches, limit):
    """Deterministic prefix/split round-robin pilot; not a probability sample."""
    groups = defaultdict(list)
    for p in patches:
        groups[(prefix(p["patch_key"]) or "", p["source_split"] or "")].append(p["patch_id"])
    for ids in groups.values():
        ids.sort(key=lambda x: digest([SCHEMA, x]), reverse=True)
    if limit is None:
        return {p["patch_id"] for p in patches}
    result = set()
    while len(result) < limit and groups:
        for key in sorted(groups):
            result.add(groups[key].pop())
            if not groups[key]:
                del groups[key]
            if len(result) == limit:
                break
    return result


def source_templates(observations, records, rasters):
    """Only OpenSARShip-1 physical numerical GRD TIFFs of known polarization."""
    obs = {r["observation_id"]: r for r in observations}
    v1 = {r["observation_id"] for r in records if r["dataset"] == "OpenSARShip-1"}
    groups = defaultdict(list)
    for r in rasters:
        oid = r["observation_id"]
        o = obs[oid]
        pre = uid(o["scene_id"])
        if (oid in v1 and o["product_type"] == "GRD" and pre and
            r["relative_path"].startswith("dataset/OpenSARShip_1/") and
            r["kind"] == "native" and r["representation"] in ("Patch", "Patch_Cal") and
            r["polarization"] in ("VV", "VH") and
            Path(r["relative_path"]).suffix.lower() in (".tif", ".tiff")):
            groups[(pre, r["polarization"])].append(dict(r, scene_id=o["scene_id"]))
    return groups


def image(path, width, height):
    """Never coerce multi-channel, complex, or shape-mismatched arrays."""
    try:
        a = tifffile.imread(path)
    except (ValueError, OSError, RuntimeError, NotImplementedError):
        return None
    if (a.ndim != 2 or a.shape != (height, width) or a.dtype.kind not in "uif" or a.size < reg.POLICY["min_pixels"]):
        return None
    return a


def evidence_rows(patches, detections, registrations, patch_search):
    """Resolve candidate multiplicity without accepting vessel labels."""
    by_patch = defaultdict(list)
    for r in registrations:
        by_patch[r["patch_id"]].append(r)
    by_box, candidates = defaultdict(list), []
    by_observation_kind = defaultdict(set)
    geometry = defaultdict(set)
    for r in registrations:
        geometry[(r["patch_id"], r["observation_id"])].add(
            (r["offset_x"], r["offset_y"], r["width"], r["height"], r["target_x"], r["target_y"]))
    for d in detections:
        for r in by_patch[d["patch_id"]]:
            if r["target_x"] is not None and reg.contains(d, r["target_x"], r["target_y"]):
                c = dict(detection_id=d["detection_id"], registration_id=r["registration_id"],
                         observation_id=r["observation_id"], patch_id=d["patch_id"],
                         annotation_kind=d["annotation_kind"])
                by_box[d["detection_id"]].append(c)
                by_observation_kind[(d["patch_id"], r["observation_id"], d["annotation_kind"])].add(d["detection_id"])
    patches = {p["patch_id"]: p for p in patches}
    search = {p["patch_id"]: p for p in patch_search}
    status, repeat = [], defaultdict(lambda: defaultdict(set))
    for d in detections:
        pid, did = d["patch_id"], d["detection_id"]
        rows = by_box[did]
        obs = {r["observation_id"] for r in rows}
        if not rows:
            state = "not_evaluated" if search[pid]["status"] == "not_evaluated" else "unmatched_in_search"
        elif len(obs) != 1 or any(len(geometry[(pid, r["observation_id"])]) != 1 or
                len(by_observation_kind[(pid,r["observation_id"],d["annotation_kind"])]) != 1 for r in rows):
            state = "ambiguous_candidate"
        elif (not patches[pid]["complete"] or not patches[pid]["pair_shape_agrees"] or
              d["geometry_flags"] or search[pid]["candidate_patch_origins"] != 1 or
              search[pid].get("capped_templates", 0) > 0):
            state = "flagged_candidate"
        else:
            state = "unique_review_candidate"
            repeat[(next(iter(obs)), d["annotation_kind"])][pid].add(did)
        candidates.extend(dict(r, status=state) for r in rows)
        status.append(dict(detection_id=did, patch_id=pid, annotation_kind=d["annotation_kind"], status=state,
                           candidate_observations=len(obs), candidate_registrations=len(rows)))
    repeats = [dict(observation_id=oid, annotation_kind=kind, patch_ids=sorted(groups),
                    detection_ids=sorted(d for ids in groups.values() for d in ids), patch_count=len(groups))
               for (oid,kind), groups in sorted(repeat.items()) if len(groups) > 1]
    return candidates, status, repeats


def derive(root, component, canonical, limit):
    patches = component.read("patches").to_pylist()
    detections = component.read("detections").to_pylist()
    patch_rasters = defaultdict(list)
    for r in component.read("rasters").to_pylist():
        if r["role"] in ("vv", "vh"):
            patch_rasters[r["patch_id"]].append(r)
    source_files = ov.indexed(component.read("source_files").to_pylist(), "file_id")
    cf = ov.indexed(canonical.read("source_files").to_pylist(), "relative_path")
    observations = canonical.read("observations").to_pylist()
    groups = source_templates(observations, canonical.read("source_records").to_pylist(),
                              canonical.read("rasters").to_pylist())
    meta = ov.indexed(canonical.read("observation_metadata", columns=["observation_id",
        "sar_upper_left_x","sar_upper_left_y","sar_lower_right_x","sar_lower_right_y","center_x","center_y"]).to_pylist(),
        "observation_id")
    scenes = defaultdict(set)
    for o in observations:
        pre = uid(o["scene_id"])
        if pre:
            scenes[pre].add(o["scene_id"])
    selected = select_patches(patches, limit)
    ordered = sorted(patches, key=lambda p: (prefix(p["patch_key"]) or "", p["patch_id"]))
    extract = ov.owned(root, component.inputs["extracted_inventory"]["path"],
                       ("enhancements","ossdd","source"), direct=True)
    require(ov.ref(root, extract) == component.inputs["extracted_inventory"], "Extracted inventory changed")
    tables = {k: [] for k in SPECS}
    cache, cached_prefix = {}, None
    for p in progress(ordered, total=len(ordered), desc="Register OSSDD patches"):
        pid, pre = p["patch_id"], prefix(p["patch_key"])
        scene_ids = sorted(scenes[pre])
        start = len(tables["registrations"])
        state = "not_evaluated"
        capped = 0
        if pid in selected:
            state = "no_product_uid_candidate" if not scene_ids else "no_usable_templates"
            if cached_prefix != pre:
                cache, cached_prefix = {}, pre
            for pr in sorted(patch_rasters[pid], key=lambda r:r["role"]):
                pol = pr["role"].upper()
                if pol not in cache:
                    templates, infos = {}, {}
                    for r in sorted(groups[(pre, pol)], key=lambda r:r["raster_id"]):
                        rid = r["raster_id"]
                        record = cf[r["relative_path"].removeprefix("dataset/")]
                        require(record["sha256"] == r["sha256"], "Canonical raster source hash differs")
                        cp = ov.owned(root, root/r["relative_path"], ("dataset","OpenSARShip_1"))
                        require(cp.stat().st_size == record["size_bytes"] and source.sha256(cp) == record["sha256"],
                                "Canonical raster bytes differ: " + r["relative_path"])
                        a = image(cp, r["width_px"], r["height_px"])
                        pts = reg.anchors(a) if a is not None else []
                        if len(pts) >= reg.POLICY["minimum_anchors"]:
                            templates[rid] = (a, pts)
                            infos[rid] = r
                        tables["template_inventory"].append(dict(canonical_raster_id=rid,
                            observation_id=r["observation_id"],scene_id=r["scene_id"],prefix=pre,polarization=pol,
                            status="indexed" if rid in templates else "unsupported_or_insufficient_texture",anchors=len(pts)))
                    cache[pol] = templates, infos
                templates, infos = cache[pol]
                stats = dict(common_anchor_codes=0, capped_templates=0, proposals_tested=0)
                band_state = "no_usable_templates"
                if templates:
                    f = source_files[pr["file_id"]]
                    path = ov.owned(root, extract/"files"/f["relative_path"],
                                    ("enhancements","ossdd","source",extract.name,"files"))
                    require(path.stat().st_size == f["size_bytes"] and source.sha256(path) == f["sha256"],
                            "OSSDD raster bytes differ: "+f["relative_path"])
                    a = image(path, pr["width_px"], pr["height_px"])
                    band_state = "unsupported_patch_raster"
                    if a is not None:
                        matches, stats = reg.search(a, templates)
                        band_state = "search_completed_with_caps" if stats["common_anchor_codes"] or stats["capped_templates"] else "search_completed"
                        for result in matches:
                            rid = result.pop("raster_id")
                            r = infos[rid]
                            h,w = templates[rid][0].shape
                            x,y = result["offset_x"],result["offset_y"]
                            anchor = reg.crop_anchor(meta[r["observation_id"]],w,h)
                            target_x,target_y,origin_x,origin_y = (None,)*4
                            if anchor:
                                ax,ay,ox,oy = anchor
                                target_x,target_y,origin_x,origin_y = x+ax,y+ay,ox-x,oy-y
                            tables["registrations"].append(dict(
                                registration_id=ov.catalog.stable_id("registration",pid,pr["raster_id"],rid,x,y),
                                patch_id=pid,patch_raster_id=pr["raster_id"],canonical_raster_id=rid,
                                observation_id=r["observation_id"],scene_id=r["scene_id"],polarization=pol,
                                width=w,height=h,target_x=target_x,target_y=target_y,
                                candidate_scene_origin_x=origin_x,candidate_scene_origin_y=origin_y,**result))
                capped += stats["capped_templates"]
                tables["raster_search"].append(dict(patch_id=pid,patch_raster_id=pr["raster_id"],status=band_state,
                                                   templates=len(templates),**stats))
                if band_state.startswith("search_completed"):
                    state = "searched"
        rows = tables["registrations"][start:]
        if rows:
            state = "registration_candidates"
        origins = {(r["scene_id"],r["candidate_scene_origin_x"],r["candidate_scene_origin_y"])
                   for r in rows if r["candidate_scene_origin_x"] is not None}
        tables["patch_search"].append(dict(patch_id=pid,prefix=pre,candidate_scene_ids=scene_ids,status=state,
                                           registrations=len(rows),candidate_patch_origins=len(origins),capped_templates=capped))
    candidates, statuses, repeats = evidence_rows(patches,detections,tables["registrations"],tables["patch_search"])
    tables.update(detection_candidates=candidates,detection_status=statuses,repeat_groups=repeats)
    metrics = dict(patches=len(patches), selected_patches=len(selected), detections=len(detections),
                   patch_status=dict(Counter(r["status"] for r in tables["patch_search"])),
                   raster_status=dict(Counter(r["status"] for r in tables["raster_search"])),
                   template_status=dict(Counter(r["status"] for r in tables["template_inventory"])),
                   registration_candidates=len(tables["registrations"]),
                   registrations_by_polarization=dict(Counter(r["polarization"] for r in tables["registrations"])),
                   exact_pixel_registrations=sum(r["exact_pixels"] for r in tables["registrations"]),
                   prefixes_with_product_candidates=len({p["prefix"] for p in tables["patch_search"] if p["candidate_scene_ids"]}),
                   patches_with_conflicting_origin_candidates=sum(p["candidate_patch_origins"]>1 for p in tables["patch_search"]),
                   registrations_with_xml_anchor=sum(r["target_x"] is not None for r in tables["registrations"]),
                   registered_patch_count=sum(p["registrations"]>0 for p in tables["patch_search"]),
                   detections_by_status=dict(Counter(r["status"] for r in statuses)),
                   repeat_groups=len(repeats), accepted_associations=0, physical_measurements=0,
                   scope="Candidate-only local integer-translation search; no official scene resolution, metric geometry or label promotion.")
    return {n:pa.Table.from_pylist(sorted(rows,key=lambda r: tuple(str(r[k]) for k in SPECS[n].names)),schema=SPECS[n])
            for n,rows in tables.items()}, metrics


def build(root, component_path, base_model, *, max_patches=None):
    require(max_patches is None or type(max_patches) is int and max_patches>0, "Expected positive patch limit")
    root = acq.filesystem_root(Path(root))
    comp = ov.Component(root, component_path)
    model = ov.owned(root, base_model, ("enhancements","vtor","models"))
    model_ref = ov.ref(root, model)
    _, paths = dataset_model.open_model(root, model)
    # Normalize model-returned paths in the same filesystem namespace as
    # root before relative_to() hashes their portable manifest references.
    # Windows ordinary and extended-length paths can identify the same
    # directory while pathlib treats their drives as different.
    # Canonical writer adds its schema-version directory before the identity.
    # Validate that exact family rather than treating the identity as an
    # immediate child of canonical/ (the unversioned synthetic layout).
    canonical_path = ov.owned(root, paths["canonical"],
                              ("enhancements","vtor","canonical",vtor_canonical.VERSION), direct=True)
    canonical = vtor_canonical.Catalog(root, canonical_path)
    ident = dict(schema=SCHEMA, component=ov.ref(root,comp.directory),base_model=model_ref,
                 canonical=ov.ref(root,canonical_path),policy=reg.POLICY,max_patches=max_patches,
                 generator={p.name:source.sha256(p) for p in (Path(__file__),Path(reg.__file__))})
    parent = source.directory(root,*FAMILY,create=True)
    dest = parent/digest(ident)
    # A rerun independently replays real pixel evidence, instead of silently
    # reusing a previous candidate result. No permanent raster copies.
    tables, metrics = derive(root,comp,canonical,max_patches)
    require(ov.ref(root,comp.directory)==ident["component"] and ov.ref(root,model)==model_ref and
            ov.ref(root,canonical_path)==ident["canonical"],"Association inputs changed")
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]=={n:len(t) for n,t in tables.items()} and
                set(m["files"])=={n+".parquet" for n in tables}|{"summary.json"},"Association manifest differs")
        for n,t in tables.items():
            require(pq.read_table(path/(n+".parquet")).equals(t),"Association replay differs: "+n)
        require(read_json(path/"summary.json")==metrics,"Association summary differs")
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name
            stage.mkdir()
            for n,t in tables.items():
                pq.write_table(t,stage/(n+".parquet"),compression="zstd")
            write_json(stage/"summary.json",metrics)
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,
                       counts={n:len(t) for n,t in tables.items()},
                       files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage)
            acq.publish_directory(stage,dest)
        compare(dest)
    return dict(metrics=metrics,digests=dict(association=source.sha256(dest/"manifest.json"),
                component=ident["component"]["sha256"],canonical=ident["canonical"]["sha256"]),
                local=dict(association=acq.ordinary_path(dest)))


class Catalog:
    """Read a bound candidate artifact; call build again for pixel replay."""
    def __init__(self, root, directory):
        self.root = acq.filesystem_root(Path(root))
        self.directory = ov.owned(self.root, directory, FAMILY, direct=True)
        self.manifest = verify_manifest(self.directory, SCHEMA)
        self.sha = source.sha256(self.directory/"manifest.json")
        ident = self.manifest["identity"]
        for key, family in (("component",ov.FAMILY+("components",)),
                            ("base_model",("enhancements","vtor","models")),
                            ("canonical",("enhancements","vtor","canonical"))):
            path = ov.owned(self.root,ident[key]["path"],family)
            require(ov.ref(self.root,path)==ident[key],"Association input manifest differs: "+key)
        require(set(self.manifest["counts"])==set(SPECS) and
                set(self.manifest["files"])=={n+".parquet" for n in SPECS}|{"summary.json"},
                "Association relation inventory differs")

    def read(self, relation, *, columns=None, filters=None):
        require(relation in SPECS,"Unknown association relation")
        require(source.sha256(self.directory/"manifest.json")==self.sha,"Association manifest changed")
        file=relation+".parquet"
        verify_manifest(self.directory,SCHEMA,only=[file])
        path=self.directory/file
        require(pq.read_schema(path).equals(SPECS[relation]) and
                pq.ParquetFile(path).metadata.num_rows==self.manifest["counts"][relation],
                "Association relation schema/count differs")
        return pq.read_table(path,columns=columns,filters=filters)

    def graph(self):
        """Disposable candidate-only graph; no accepted canonical graph updates."""
        import networkx as nx
        from .. import vtor_graph as vg
        graph=nx.MultiDiGraph()
        for r in self.read("registrations").to_pylist():
            rid=vg.nid("ossdd.registrations",r["registration_id"])
            graph.add_node(rid,**r,node_type="ossdd.registrations")
            for kind,key,relation in (("ossdd.rasters",r["patch_raster_id"],"REGISTERED_PATCH_CANDIDATE"),
                                      ("rasters",r["canonical_raster_id"],"REGISTERED_CHIP_CANDIDATE"),
                                      ("observations",r["observation_id"],"REGISTERED_OBSERVATION_CANDIDATE")):
                target=vg.nid(kind,key)
                graph.add_node(target,node_type=kind,source_key=key)
                graph.add_edge(rid,target,key=relation,relation=relation,status="candidate")
        for c in self.read("detection_candidates").to_pylist():
            did=vg.nid("ossdd.detections",c["detection_id"])
            rid=vg.nid("ossdd.registrations",c["registration_id"])
            graph.add_node(did,node_type="ossdd.detections",source_key=c["detection_id"])
            graph.add_edge(did,rid,key="DETECTION_REGISTRATION_CANDIDATE",
                           relation="DETECTION_REGISTRATION_CANDIDATE",status=c["status"])
        return graph
