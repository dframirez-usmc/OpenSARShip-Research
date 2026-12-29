"""Independent, content-addressed OSSDD registration and association candidates."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import tempfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import tifffile

from .. import acquisition as acq, dataset_model, vtor_canonical
from ..products import SENTINEL1_PATTERN, POLARIZATION_MAP
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, registration as reg, vtor as ov

LEGACY_SCHEMA = "opensarship-ossdd-association-v1"
SCHEMA = "opensarship-ossdd-association-v2"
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


# Preserve read access to previously verified association candidates.
LEGACY_SPECS = dict(SPECS)
for name in ("template_inventory", "registrations"):
    SPECS[name] = SPECS[name].append(pa.field("canonical_channel_index", I)).append(
        pa.field("canonical_source_polarization", S)).append(pa.field("polarization_evidence", S))
SPECS["template_inventory"] = SPECS["template_inventory"].append(pa.field("canonical_channel_count", I))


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
        ids.sort(key=lambda x: digest([LEGACY_SCHEMA, x]), reverse=True)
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
    """Numeric original v1 GRD TIFFs; product membership is not band order."""
    obs = {r["observation_id"]: r for r in observations}
    v1 = {r["observation_id"] for r in records if r["dataset"] == "OpenSARShip-1"}
    groups, screening = defaultdict(list), Counter()
    for r in rasters:
        oid = r["observation_id"]
        o = obs[oid]
        pre = uid(o["scene_id"])
        if not (oid in v1 and o["product_type"] == "GRD" and pre and
                r["relative_path"].startswith("dataset/OpenSARShip_1/") and r["kind"] == "native"):
            screening["outside_original_grd_cohort"] += 1
            continue
        if r["representation"] not in ("Patch", "Patch_Cal"):
            screening["not_numeric_representation"] += 1
            continue
        if Path(r["relative_path"]).suffix.lower() not in (".tif", ".tiff"):
            screening["non_tiff_numeric"] += 1
            continue
        product = SENTINEL1_PATTERN.fullmatch(o["scene_id"])
        bands = tuple(p for p in POLARIZATION_MAP[product["polarization_code"]] if p in ("VV","VH"))
        if not bands:
            screening["no_compatible_product_polarization"] += 1
            continue
        if r["polarization"] is not None and r["polarization"] not in bands:
            screening["source_polarization_conflict"] += 1
            continue
        screening["numeric_candidate_with_label" if r["polarization"] else "numeric_candidate_without_label"] += 1
        groups[pre].append(dict(r, scene_id=o["scene_id"], product_bands=bands))
    return groups, dict(screening)


def native_channels(path, width, height, count, *, allow_complex=False, max_channels=2):
    """Decode scalar/multichannel numerical TIFF without assuming band identity.

    Match characterization's supported YX, explicit S/C axes and homogeneous
    page stacks; the default rejects complex samples. SLC callers may opt into
    bounded complex/paired scalar layouts; reject ambiguous layouts and
    mismatches with verified canonical dimensions/channel count.
    """
    if not width or not height or type(count) is not int or not 1<=count<=max_channels:
        return None
    try:
        with tifffile.TiffFile(path) as tf:
            series = list(tf.series)
            if not series or sum(int(np.prod(s.shape,dtype=np.int64)) for s in series) > 16_000_000:
                return None
            if len(series) > 1:
                if len(series) != count or not all(s.axes=="YX" and s.shape==series[0].shape and
                                                    s.dtype==series[0].dtype for s in series):
                    return None
                a = np.stack([s.asarray() for s in series],axis=-1)
            else:
                s = series[0]
                axes = s.axes
                a = s.asarray()
                if axes == "YX" and a.ndim == 2:
                    a = a[...,None]
                elif a.ndim == 3 and len(axes)==3 and axes.count("Y")==axes.count("X")==1:
                    other = next(i for i,axis in enumerate(axes) if axis not in "YX")
                    if axes[other] not in "SC" and not (axes[other] in "QI" and len(s.pages)==a.shape[other]):
                        return None
                    a = np.moveaxis(a,(axes.index("Y"),axes.index("X"),other),(0,1,2))
                else:
                    return None
    except (ValueError, OSError, RuntimeError, NotImplementedError):
        return None
    if a.shape != (height,width,count) or a.dtype.kind not in ("uifc" if allow_complex else "uif"):
        return None
    return a


def index_templates(root, prefix_value, candidates, files, inventory):
    """Hash/read each native raster once per prefix and index its channels."""
    cache = {p: ({}, {}) for p in ("VV","VH")}
    for r in sorted(candidates,key=lambda r:r["raster_id"]):
        rid = r["raster_id"]
        record = files[r["relative_path"].removeprefix("dataset/")]
        require(record["sha256"] == r["sha256"], "Canonical raster source hash differs")
        cp = ov.owned(root, root/r["relative_path"], ("dataset","OpenSARShip_1"))
        require(cp.stat().st_size == record["size_bytes"] and source.sha256(cp) == record["sha256"],
                "Canonical raster bytes differ: " + r["relative_path"])
        count = r["channel_count"]
        a = native_channels(cp,r["width_px"],r["height_px"],count)
        # An explicit label restricts only a single-channel source. Never
        # propagate a raster-level label to every channel in a multiband file.
        labelled = count == 1 and r["polarization"] in r["product_bands"]
        bands = (r["polarization"],) if labelled else r["product_bands"]
        evidence = "explicit_single_channel_label" if labelled else "pixel_content_candidate_only"
        channels = range(count) if a is not None else (None,)
        for channel in channels:
            plane = a[...,channel] if channel is not None else None
            points = reg.anchors(plane) if plane is not None else []
            status = ("unsupported_layout_or_dtype" if plane is None else
                      "indexed" if len(points)>=reg.POLICY["minimum_anchors"] else "insufficient_texture")
            for pol in bands:
                record = dict(canonical_raster_id=rid, observation_id=r["observation_id"],
                              scene_id=r["scene_id"],prefix=prefix_value,polarization=pol,
                              status=status,anchors=len(points),canonical_channel_index=channel,
                              canonical_channel_count=count,canonical_source_polarization=r["polarization"],
                              polarization_evidence=evidence)
                inventory.append(record)
                if status == "indexed":
                    key = ov.catalog.stable_id("native-channel",rid,channel)
                    templates, infos = cache[pol]
                    templates[key] = (plane,points)
                    infos[key] = dict(r,canonical_channel_index=channel,polarization_evidence=evidence)
    return cache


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
            patch_state=search[pid]["status"]
            state = (patch_state if patch_state=="not_evaluated" else
                     "unsearched_"+patch_state if patch_state in ("no_usable_templates","no_product_uid_candidate") else
                     "unmatched_in_search")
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
    groups, screening = source_templates(observations, canonical.read("source_records").to_pylist(),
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
    cache, cached_prefix = {}, object()
    for p in progress(ordered, total=len(ordered), desc="Register OSSDD patches"):
        pid, pre = p["patch_id"], prefix(p["patch_key"])
        scene_ids = sorted(scenes[pre])
        start = len(tables["registrations"])
        state = "not_evaluated"
        capped = 0
        if pid in selected:
            state = "no_product_uid_candidate" if not scene_ids else "no_usable_templates"
            if cached_prefix != pre:
                cache = index_templates(root,pre,groups.get(pre,[]),cf,tables["template_inventory"])
                cached_prefix = pre
            for pr in sorted(patch_rasters[pid], key=lambda r:r["role"]):
                pol = pr["role"].upper()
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
                            key = result.pop("raster_id")
                            r = infos[key]
                            rid = r["raster_id"]
                            channel = r["canonical_channel_index"]
                            h,w = templates[key][0].shape
                            x,y = result["offset_x"],result["offset_y"]
                            anchor = reg.crop_anchor(meta[r["observation_id"]],w,h)
                            target_x,target_y,origin_x,origin_y = (None,)*4
                            if anchor:
                                ax,ay,ox,oy = anchor
                                target_x,target_y,origin_x,origin_y = x+ax,y+ay,ox-x,oy-y
                            tables["registrations"].append(dict(
                                registration_id=ov.catalog.stable_id("registration",pid,pr["raster_id"],rid,channel,x,y),
                                patch_id=pid,patch_raster_id=pr["raster_id"],canonical_raster_id=rid,
                                observation_id=r["observation_id"],scene_id=r["scene_id"],polarization=pol,
                                canonical_channel_index=channel,canonical_source_polarization=r["polarization"],
                                polarization_evidence=r["polarization_evidence"],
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
                   canonical_raster_screening=screening,
                   selected_prefixes_with_numeric_templates=len({prefix(p["patch_key"]) for p in patches
                           if p["patch_id"] in selected and groups.get(prefix(p["patch_key"]))}),
                   registrations_by_polarization_evidence=dict(Counter(r["polarization_evidence"] for r in tables["registrations"])),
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
        self.schema = read_json(self.directory/"manifest.json")["schema"]
        require(self.schema in (SCHEMA,LEGACY_SCHEMA),"Unsupported association schema")
        self.specs = SPECS if self.schema==SCHEMA else LEGACY_SPECS
        self.manifest = verify_manifest(self.directory, self.schema)
        self.sha = source.sha256(self.directory/"manifest.json")
        ident = self.manifest["identity"]
        for key, family in (("component",ov.FAMILY+("components",)),
                            ("base_model",("enhancements","vtor","models")),
                            ("canonical",("enhancements","vtor","canonical"))):
            path = ov.owned(self.root,ident[key]["path"],family)
            require(ov.ref(self.root,path)==ident[key],"Association input manifest differs: "+key)
        require(set(self.manifest["counts"])==set(self.specs) and
                set(self.manifest["files"])=={n+".parquet" for n in self.specs}|{"summary.json"},
                "Association relation inventory differs")

    def read(self, relation, *, columns=None, filters=None):
        require(relation in self.specs,"Unknown association relation")
        require(source.sha256(self.directory/"manifest.json")==self.sha,"Association manifest changed")
        file=relation+".parquet"
        verify_manifest(self.directory,self.schema,only=[file])
        path=self.directory/file
        require(pq.read_schema(path).equals(self.specs[relation]) and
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
