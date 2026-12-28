"""Independent OSSDD analytical review. Native annotation agreement is not vessel identity."""
from collections import Counter, defaultdict
import math
from pathlib import Path
import tempfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, association, geometry, metadata, vtor as ov

SCHEMA = "opensarship-ossdd-review-v1"
FAMILY = ("reports","ossdd")
CSV_RELATIONS=("coverage","geometry_statistics","agreement_statistics","prefix_coverage")
POLICY = dict(iou_threshold=0.5,unique_margin=0.1,
              matching="all positive continuous AABB/envelope overlaps; mutual unique best only",
              scope="diagnostics, never accepted identity or metric vessel labels",
              sample="deterministic priority and source-split stratification, not representative",
              display_percentiles=[1,99])
S,I,F,B=pa.string(),pa.int64(),pa.float64(),pa.bool_()
LS=pa.list_(S)
SPECS={
    "annotation_overlaps":pa.schema([
        ("patch_id",S),("source_split",S),("aabb_id",S),("rbb_id",S),
        ("iou",F),("center_distance_px",F),("aabb_minus_envelope_x_px",F),
        ("aabb_minus_envelope_y_px",F),("aabb_to_envelope_area_ratio",F),
        ("same_source_index",B),("aabb_quality_flagged",B),("rbb_quality_flagged",B),
        ("status",S)]),
    "detection_review":pa.schema([
        ("detection_id",S),("patch_id",S),("source_split",S),("annotation_kind",S),
        ("instance_index",I),("measurement_status",S),("axis_status",S),
        ("geometry_flags",LS),("quality_flags",LS),("source_center_residual_px",F),
        ("pair_status",S),("overlap_count",I),("threshold_overlap_count",I),
        ("best_iou",F),("unique_partner_id",S),("association_status",S)]),
    "patch_review":pa.schema([
        ("patch_id",S),("patch_key",S),("source_split",S),("prefix",S),
        ("complete",B),("patch_flags",LS),("aabb_count",I),("rbb_count",I),
        ("count_disagreement",B),("count_warning",B),("flagged_detections",I),
        ("near_square_rbb",I),("center_disagreement",I),("source_geometry_flagged",I),
        ("unique_review_pairs",I),("flagged_review_pairs",I),("ambiguous_detections",I),
        ("unmatched_detections",I),("source_product_status",S),("header_transform_status",S),
        ("association_status",S),("registration_candidates",I)]),
    "coverage":pa.schema([
        ("population",S),("source_split",S),("dimension",S),("status",S),
        ("count",I),("denominator",I),("fraction",F)]),
    "geometry_statistics":pa.schema([
        ("source_split",S),("annotation_kind",S),("cohort",S),("field",S),("unit",S),
        ("population",I),("finite_count",I),("null_count",I),("minimum",F),("p01",F),
        ("p05",F),("p25",F),("median",F),("p75",F),("p95",F),("p99",F),("maximum",F)]),
    "agreement_statistics":pa.schema([
        ("source_split",S),("cohort",S),("field",S),("unit",S),
        ("population",I),("finite_count",I),("null_count",I),("minimum",F),("p01",F),
        ("p05",F),("p25",F),("median",F),("p75",F),("p95",F),("p99",F),("maximum",F)]),
    "prefix_coverage":pa.schema([
        ("prefix",S),("source_splits",LS),("patch_count",I),("patch_counts_json",S),
        ("cross_split_prefix",B),("candidate_scene_ids",LS)]),
    "cross_split_byte_duplicates":pa.schema([
        ("sha256",S),("asset_scope",S),("roles",LS),("source_splits",LS),
        ("file_count",I),("patch_count",I),("file_ids",LS),("patch_ids",LS)]),
    "overlay_selection":pa.schema([
        ("overlay_file",S),("patch_id",S),("patch_key",S),("source_split",S),("reason",S),
        ("source_file_ids",LS),("source_sha256",LS)]),
}
UNIQUE={"unique_review_candidate","flagged_review_candidate"}
QUALITY_GEOMETRY=("source_geometry_flagged","source_center_disagrees_under_rounding_assumption")


def envelope(d):
    """Continuous AABB or RBB envelope, no clipping or inclusive +1."""
    c=d["coordinates"]
    if d["annotation_kind"]=="aabb":
        a=tuple(c)
    else:
        a=(min(c[::2]),min(c[1::2]),max(c[::2]),max(c[1::2]))
    return a if a[2]>a[0] and a[3]>a[1] else None


def overlap(a,b):
    iw=max(0.,min(a[2],b[2])-max(a[0],b[0]))
    ih=max(0.,min(a[3],b[3])-max(a[1],b[1]))
    if not iw or not ih:
        return None
    aw,ah=a[2]-a[0],a[3]-a[1]
    bw,bh=b[2]-b[0],b[3]-b[1]
    return dict(iou=iw*ih/(aw*ah+bw*bh-iw*ih),
                center_distance_px=math.hypot((a[0]+a[2]-b[0]-b[2])/2,(a[1]+a[3]-b[1]-b[3])/2),
                aabb_minus_envelope_x_px=aw-bw,aabb_minus_envelope_y_px=ah-bh,
                aabb_to_envelope_area_ratio=aw*ah/(bw*bh))


def pair_annotations(patch, detections, measurements, statuses):
    """Preserve all positive overlaps and every annotation's pairing state.

    A qualified pair must be mutual best and have a margin >= 0.1 over
    *all* other positive overlaps on both sides. Source indices are compared
    after geometric selection, not used as correspondence keys.
    """
    groups=defaultdict(list)
    for d in detections:
        groups[d["annotation_kind"]].append(d)
    valid={}
    for d in detections:
        did=d["detection_id"]
        m=measurements[did]
        if m["shape_status"] in ("aabb_extent","rectangle_like"):
            box=envelope(d)
            if box is not None:
                valid[did]=box
    edges=[]
    by_id=defaultdict(list)
    for a in groups["aabb"]:
        ai=a["detection_id"]
        if ai not in valid:
            continue
        for b in groups["rbb"]:
            bi=b["detection_id"]
            if bi not in valid:
                continue
            o=overlap(valid[ai],valid[bi])
            if o is None:
                continue
            e=dict(patch_id=patch["patch_id"],source_split=patch["source_split"],aabb_id=ai,rbb_id=bi,
                   same_source_index=a["instance_index"]==b["instance_index"],
                   aabb_quality_flagged=bool(measurements[ai]["quality_flags"]),
                   rbb_quality_flagged=bool(measurements[bi]["quality_flags"]),
                   status="below_iou_threshold" if o["iou"]<POLICY["iou_threshold"] else "ambiguous_overlap_candidate",**o)
            edges.append(e);by_id[ai].append(e);by_id[bi].append(e)
    def choices(did):
        return sorted(by_id[did],key=lambda e:(-e["iou"],e["aabb_id"],e["rbb_id"]))
    ranked={d["detection_id"]:choices(d["detection_id"]) for d in detections}
    def decisive(did,e):
        r=ranked[did]
        return r[0] is e and (len(r)==1 or e["iou"]-r[1]["iou"]>=POLICY["unique_margin"]-1e-12)
    for e in edges:
        if e["iou"]>=POLICY["iou_threshold"] and decisive(e["aabb_id"],e) and decisive(e["rbb_id"],e):
            e["status"]=("flagged_review_candidate" if not patch["complete"] or not patch["pair_shape_agrees"] or
                         e["aabb_quality_flagged"] or e["rbb_quality_flagged"] else "unique_review_candidate")
    rows=[]
    for d in detections:
        did=d["detection_id"];m=measurements[did];r=ranked[did]
        q=[e for e in r if e["iou"]>=POLICY["iou_threshold"]]
        match=[e for e in q if e["status"] in UNIQUE]
        require(len(match)<=1,"Nonunique diagnostic pair")
        other=groups["rbb" if d["annotation_kind"]=="aabb" else "aabb"]
        if did not in valid:
            state="invalid_or_unsupported_geometry"
        elif not any(x["detection_id"] in valid for x in other):
            state="no_eligible_other_kind"
        elif match:
            state=match[0]["status"]
        elif q:
            state="ambiguous_overlap_candidate"
        elif r:
            state="below_iou_threshold"
        else:
            state="no_positive_overlap"
        partner=(match[0]["rbb_id"] if d["annotation_kind"]=="aabb" else match[0]["aabb_id"]) if match else None
        rows.append(dict(detection_id=did,patch_id=patch["patch_id"],source_split=patch["source_split"],
                         annotation_kind=d["annotation_kind"],instance_index=d["instance_index"],
                         measurement_status=m["measurement_status"],axis_status=m["axis_status"],
                         geometry_flags=d["geometry_flags"],quality_flags=m["quality_flags"],
                         source_center_residual_px=m["source_center_residual_px"],pair_status=state,
                         overlap_count=len(r),threshold_overlap_count=len(q),best_iou=r[0]["iou"] if r else None,
                         unique_partner_id=partner,association_status=statuses[did]["status"]))
    return edges,rows


def grouping(rows):
    """All-source and explicit split cohorts."""
    result=defaultdict(list)
    for r in rows:
        result[r["source_split"] or "missing"].append(r)
    return [("all",rows),*sorted(result.items())]


def statistics(rows,field):
    vals=[r.get(field) for r in rows]
    finite=np.array([v for v in vals if v is not None and math.isfinite(v)],dtype=float)
    qs=np.quantile(finite,[0,.01,.05,.25,.5,.75,.95,.99,1]).tolist() if finite.size else [None]*9
    return dict(population=len(rows),finite_count=int(finite.size),null_count=len(rows)-int(finite.size),
                **dict(zip(("minimum","p01","p05","p25","median","p75","p95","p99","maximum"),qs)))


def distribution_rows(measurements,edges):
    out,agree=[],[]
    by_kind=defaultdict(list)
    for r in measurements:
        by_kind[r["annotation_kind"]].append(r)
    for kind,items in sorted(by_kind.items()):
        fields={"extent_x_px":"px","extent_y_px":"px","area_px2":"px²","source_center_residual_px":"px"}
        if kind=="rbb":
            fields.update(major_px="px",minor_px="px",aspect_ratio="ratio",axial_angle_image_deg="deg",
                          axis_sensitivity_deg="deg",dimension_sensitivity_px="px")
        for split,group in grouping(items):
            for cohort,rows in (("all",group),("unflagged",[r for r in group if r["measurement_status"]=="image_space_candidate"])):
                for field,unit in fields.items():
                    out.append(dict(source_split=split,annotation_kind=kind,cohort=cohort,field=field,unit=unit,
                                    **statistics(rows,field)))
    for split,group in grouping(edges):
        for cohort in ("unique_review_candidate","flagged_review_candidate","all_positive_overlaps"):
            rows=group if cohort=="all_positive_overlaps" else [r for r in group if r["status"]==cohort]
            for field,unit in (("iou","ratio"),("center_distance_px","px"),("aabb_minus_envelope_x_px","px"),
                               ("aabb_minus_envelope_y_px","px"),("aabb_to_envelope_area_ratio","ratio")):
                agree.append(dict(source_split=split,cohort=cohort,field=field,unit=unit,**statistics(rows,field)))
    return out,agree


def coverage_rows(patches,detections,rasters,products,fields):
    out=[]
    for population,rows,dimensions in (
        ("patch",patches,("source_product_status","header_transform_status","association_status","complete","count_warning","count_disagreement")),
        ("annotation",detections,("annotation_kind","measurement_status","axis_status","pair_status","association_status")),
        ("raster",rasters,("role","status")),
        ("product",products,("catalogue_status","catalogue_identity_status","catalogue_time_status")),
        ("product_field",fields,("comparison_status",))):
        groups=grouping(rows) if population in ("patch","annotation","raster") else [("all",rows)]
        for split,group in groups:
            for dimension in dimensions:
                counts=Counter(str(r[dimension]) for r in group)
                for status,count in sorted(counts.items()):
                    out.append(dict(population=population,source_split=split,dimension=dimension,status=status,
                                    count=count,denominator=len(group),fraction=count/len(group)))
            # Flags may overlap, thus separate denominator and a non-partition dimension.
            flag_fields=("patch_flags",) if population=="patch" else ("quality_flags","geometry_flags") if population=="annotation" else ()
            for field in flag_fields:
                for status,count in sorted(Counter(f for r in group for f in set(r[field])).items()):
                    out.append(dict(population=population,source_split=split,dimension=field,status=status,
                                    count=count,denominator=len(group),fraction=count/len(group)))
    return out


def split_audit(patches,files,meta):
    by_prefix=defaultdict(list)
    for p in patches.values():
        pre=meta[p["patch_id"]]["prefix"]
        if pre is not None:
            by_prefix[pre].append(p)
    prefixes=[]
    import json
    for pre,rows in sorted(by_prefix.items()):
        counts=Counter(r["source_split"] or "missing" for r in rows)
        actual=set(counts)-{"missing"}
        prefixes.append(dict(prefix=pre,source_splits=sorted(counts),patch_count=len(rows),
                             patch_counts_json=json.dumps(dict(sorted(counts.items())),sort_keys=True),
                             cross_split_prefix=len(actual)>1,
                             candidate_scene_ids=sorted({n for r in rows for n in meta[r["patch_id"]]["candidate_scene_ids"]})))
    hashes=defaultdict(list)
    for f in files:
        if f["role"] in ("vv","vh","mask") and f["patch_id"] in patches:
            hashes[("mask" if f["role"]=="mask" else "sar",f["sha256"])].append(f)
    duplicates=[]
    for (scope,sha),rows in sorted(hashes.items()):
        splits={patches[r["patch_id"]]["source_split"] for r in rows} - {None}
        if len(splits)>1:
            duplicates.append(dict(sha256=sha,asset_scope=scope,roles=sorted({r["role"] for r in rows}),
                                   source_splits=sorted(splits),file_count=len(rows),
                                   patch_count=len({r["patch_id"] for r in rows}),file_ids=sorted(r["file_id"] for r in rows),
                                   patch_ids=sorted({r["patch_id"] for r in rows})))
    return prefixes,duplicates


def select_overlays(patches,files,max_overlays):
    """Priority strata, round robin by reason+split, source bytes bound in roster."""
    categories=(
        ("declared_count_warning",lambda p:p["count_warning"]),
        ("center_disagreement",lambda p:p["center_disagreement"]>0),
        ("source_geometry_warning",lambda p:p["source_geometry_flagged"]>0),
        ("ambiguous_overlap",lambda p:p["ambiguous_detections"]>0),
        ("unmatched_annotation",lambda p:p["unmatched_detections"]>0),
        ("near_square_rbb",lambda p:p["near_square_rbb"]>0),
        ("unique_review_pair",lambda p:p["unique_review_pairs"]>0),
        ("general_coverage",lambda p:True))
    rows_by_patch=defaultdict(list)
    for f in files:
        if f["role"] in ("vv","vh","mask"):
            rows_by_patch[f["patch_id"]].append(f)
    pools=[]
    for reason,test in categories:
        by_split=defaultdict(list)
        for p in patches:
            if rows_by_patch[p["patch_id"]] and test(p):
                by_split[p["source_split"] or "missing"].append(p)
        for split,rows in sorted(by_split.items()):
            pools.append((reason,sorted(rows,key=lambda r:digest([SCHEMA,r["patch_id"]]),reverse=True)))
    selected=[];seen=set()
    while len(selected)<max_overlays and any(rows for _,rows in pools):
        for reason,rows in pools:
            while rows and rows[-1]["patch_id"] in seen:
                rows.pop()
            if not rows:
                continue
            p=rows.pop();pid=p["patch_id"];seen.add(pid)
            f=sorted(rows_by_patch[pid],key=lambda x:x["role"])
            selected.append(dict(overlay_file=f"overlay_{len(selected)+1:03d}.png",patch_id=pid,
                                 patch_key=p["patch_key"],source_split=p["source_split"],reason=reason,
                                 source_file_ids=[r["file_id"] for r in f],source_sha256=[r["sha256"] for r in f]))
            if len(selected)==max_overlays:
                break
    return selected


def derive(component,geom,assoc,meta,max_overlays):
    patches=ov.indexed(component.read("patches").to_pylist(),"patch_id")
    detections=ov.indexed(component.read("detections").to_pylist(),"detection_id")
    files=component.read("source_files").to_pylist()
    rasters=ov.indexed(component.read("rasters").to_pylist(),"raster_id")
    ms=ov.indexed(geom.read().to_pylist(),"detection_id")
    ds=ov.indexed(assoc.read("detection_status").to_pylist(),"detection_id")
    ps=ov.indexed(assoc.read("patch_search").to_pylist(),"patch_id")
    pm=ov.indexed(meta.read("patch_metadata").to_pylist(),"patch_id")
    rm=ov.indexed(meta.read("raster_transforms").to_pylist(),"raster_id")
    require(set(patches)==set(ps)==set(pm) and set(detections)==set(ms)==set(ds) and set(rasters)==set(rm),
            "Review input coverage differs")
    require(all(d["patch_id"]==ms[i]["patch_id"]==ds[i]["patch_id"] and
                d["annotation_kind"]==ms[i]["annotation_kind"]==ds[i]["annotation_kind"] and
                d["file_id"]==ms[i]["annotation_file_id"] and d["instance_index"]==ms[i]["instance_index"]
                and ms[i]["source_split"]==patches[d["patch_id"]]["source_split"] for i,d in detections.items()),
            "Review detection lineage differs")
    require(all(r["patch_id"]==rm[i]["patch_id"] and r["file_id"]==rm[i]["file_id"] and r["role"]==rm[i]["role"]
                for i,r in rasters.items()),"Review raster lineage differs")
    require(all(p["patch_key"]==pm[i]["patch_key"] and p["source_split"]==pm[i]["source_split"] for i,p in patches.items()),
            "Review patch lineage differs")
    require(all(r["verified_major_m"] is None and r["verified_minor_m"] is None for r in ms.values()) and
            all(r["resolved_source_product_id"] is None and r["native_measurement_transform_json"] is None for r in pm.values()),
            "This review accepts candidate-only artifacts")
    by_patch=defaultdict(list)
    for d in detections.values():
        by_patch[d["patch_id"]].append(d)
    counts=defaultdict(list)
    for f in component.read("annotation_files").to_pylist():
        counts[f["patch_id"]].append(f)
    edges,dr,pr=[],[],[]
    for pid,p in progress(sorted(patches.items()),desc="Review native OSSDD annotation agreement"):
        es,rs=pair_annotations(p,by_patch[pid],ms,ds)
        edges.extend(es);dr.extend(rs)
        kinds=Counter(r["annotation_kind"] for r in rs)
        statuses=Counter(r["pair_status"] for r in rs)
        pr.append(dict(patch_id=pid,patch_key=p["patch_key"],source_split=p["source_split"],prefix=pm[pid]["prefix"],
                       complete=p["complete"],patch_flags=p["flags"],aabb_count=kinds["aabb"],rbb_count=kinds["rbb"],
                       count_disagreement=kinds["aabb"]!=kinds["rbb"],
                       count_warning=any(not f["count_matches"] for f in counts[pid]),
                       flagged_detections=sum(bool(r["quality_flags"]) for r in rs),
                       near_square_rbb=sum(r["axis_status"]=="ambiguous_near_square" for r in rs),
                       center_disagreement=sum(QUALITY_GEOMETRY[1] in r["quality_flags"] for r in rs),
                       source_geometry_flagged=sum(QUALITY_GEOMETRY[0] in r["quality_flags"] for r in rs),
                       unique_review_pairs=sum(e["status"]=="unique_review_candidate" for e in es),
                       flagged_review_pairs=sum(e["status"]=="flagged_review_candidate" for e in es),
                       ambiguous_detections=statuses["ambiguous_overlap_candidate"],
                       unmatched_detections=sum(statuses[k] for k in ("no_positive_overlap","below_iou_threshold","no_eligible_other_kind")),
                       source_product_status=pm[pid]["source_product_status"],header_transform_status=pm[pid]["header_transform_status"],
                       association_status=ps[pid]["status"],registration_candidates=ps[pid]["registrations"]))
    products=meta.read("products").to_pylist()
    fields=meta.read("metadata_fields").to_pylist()
    coverage=coverage_rows(pr,dr,[dict(r,source_split=patches[r["patch_id"]]["source_split"]) for r in rm.values()],products,fields)
    stats,agreestats=distribution_rows(list(ms.values()),edges)
    prefixes,dupes=split_audit(patches,files,pm)
    selection=select_overlays(pr,files,max_overlays)
    unique=[e for e in edges if e["status"] in UNIQUE]
    regs=assoc.read("registrations")
    metrics=dict(patches=len(pr),detections=len(dr),rasters=len(rm),patches_by_source_split=dict(Counter(p["source_split"] or "missing" for p in pr)),
                 detections_by_kind=dict(Counter(d["annotation_kind"] for d in dr)),
                 patch_count_warning=sum(p["count_warning"] for p in pr),
                 patch_aabb_rbb_count_disagreement=sum(p["count_disagreement"] for p in pr),
                 positive_overlap_edges=len(edges),overlap_edge_status=dict(Counter(e["status"] for e in edges)),
                 detection_pair_status=dict(Counter(r["pair_status"] for r in dr)),
                 unique_review_pairs=sum(e["status"]=="unique_review_candidate" for e in unique),
                 flagged_review_pairs=sum(e["status"]=="flagged_review_candidate" for e in unique),
                 unique_pairs_different_source_index=sum(not e["same_source_index"] for e in unique),
                 prefix_count=len(prefixes),cross_split_prefixes=sum(p["cross_split_prefix"] for p in prefixes),
                 cross_split_sar_byte_duplicate_groups=sum(d["asset_scope"]=="sar" for d in dupes),
                 cross_split_mask_byte_duplicate_groups=sum(d["asset_scope"]=="mask" for d in dupes),
                 source_product_status=dict(Counter(p["source_product_status"] for p in pr)),
                 catalogue_status=dict(Counter(p["catalogue_status"] for p in products)),
                 registration_candidates=regs.num_rows,
                 registration_pilot_selected=sum(p["association_status"]!="not_evaluated" for p in pr),
                 registration_searched_patches=sum(p["association_status"] in ("searched","registration_candidates") for p in pr),
                 registered_patches=sum(p["registration_candidates"]>0 for p in pr),
                 patch_association_status=dict(Counter(p["association_status"] for p in pr)),
                 detection_association_status=dict(Counter(r["association_status"] for r in dr)),
                 overlay_examples=len(selection),overlay_reasons=dict(Counter(r["reason"] for r in selection)),
                 accepted_associations=0,verified_metric_comparisons=0,accepted_vessel_labels=0,
                 scope="Native annotation envelope agreement and diagnostic review only; no independent ground truth or split modification.")
    require(len(dr)==len(detections) and len({d["detection_id"] for d in dr})==len(dr) and
            sum(r["pair_status"] in UNIQUE for r in dr)==2*len(unique),"Review detection or pair conservation differs")
    relations=dict(annotation_overlaps=edges,detection_review=dr,patch_review=pr,coverage=coverage,
                   geometry_statistics=stats,agreement_statistics=agreestats,prefix_coverage=prefixes,
                   cross_split_byte_duplicates=dupes,overlay_selection=selection)
    tables={n:pa.Table.from_pylist(sorted(rows,key=lambda r:tuple(str(r[k]) for k in SPECS[n].names[:4])),schema=SPECS[n])
            for n,rows in relations.items()}
    return tables,metrics,dict(patches=patches,detections=by_patch,measurements=ms,rasters=rasters,edges=edges,files=files)


def build(root, component_path, geometry_path, association_path, metadata_path, *, max_overlays=24):
    """Verify exact provenance and generate immutable local review files."""
    from . import review_visuals as visuals
    import matplotlib
    import tifffile
    require(type(max_overlays) is int and 0<=max_overlays<=100,"Expected overlay limit 0..100")
    root=acq.filesystem_root(Path(root))
    component=ov.Component(root,component_path)
    geom=geometry.Catalog(root,geometry_path)
    assoc=association.Catalog(root,association_path)
    meta=metadata.Catalog(root,metadata_path)
    bound=ov.ref(root,component.directory)
    for c in (geom,assoc,meta):
        require(c.manifest["identity"]["component"]==bound,"Review artifacts bind different OSSDD components")
    for key in ("base_model","canonical"):
        require(assoc.manifest["identity"][key]==meta.manifest["identity"][key],
                "Review metadata and association bind different "+key)
    ident=dict(schema=SCHEMA,component=bound,geometry=ov.ref(root,geom.directory),
               association=ov.ref(root,assoc.directory),metadata=ov.ref(root,meta.directory),
               policy=POLICY,max_overlays=max_overlays,
               generator={p.name:source.sha256(p) for p in (Path(__file__),Path(visuals.__file__))},
               libraries=dict(numpy=np.__version__,pyarrow=pa.__version__,matplotlib=matplotlib.__version__,tifffile=tifffile.__version__))
    parent=source.directory(root,*FAMILY,create=True)
    dest=parent/digest(ident)
    tables,summary,data=derive(component,geom,assoc,meta,max_overlays)
    selections=tables["overlay_selection"].to_pylist()
    expected={n+".parquet" for n in tables}|{n+".csv" for n in CSV_RELATIONS}|{"summary.json","report.md",*visuals.FIGURES}|{r["overlay_file"] for r in selections}
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]=={n:len(t) for n,t in tables.items()} and
                set(m["files"])==expected,"OSSDD review manifest differs")
        for n,t in tables.items():
            require(pq.read_table(path/(n+".parquet")).equals(t),"OSSDD review replay differs: "+n)
        require(read_json(path/"summary.json")==summary,"OSSDD review summary differs")
    # The actual source bytes of every selected raster are verified even on
    # warm reuse. Aggregate calculations need no full 14 GB imagery scan.
    checked={}
    for s in progress(selections,desc="Verify selected OSSDD overlay rasters"):
        for fid in s["source_file_ids"]:
            if fid not in checked:
                checked[fid]=component.source_path(fid)
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            for n,t in tables.items():
                pq.write_table(t,stage/(n+".parquet"),compression="zstd")
            import csv
            import json
            for n in CSV_RELATIONS:
                t=tables[n]
                with (stage/(n+".csv")).open("w",encoding="utf-8",newline="") as f:
                    writer=csv.DictWriter(f,fieldnames=t.column_names)
                    writer.writeheader()
                    for row in t.to_pylist():
                        writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,list) else v for k,v in row.items()})
            write_json(stage/"summary.json",summary)
            visuals.render(stage,tables,summary,data,checked)
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,
                       counts={n:len(t) for n,t in tables.items()},files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage);acq.publish_directory(stage,dest)
        compare(dest)
    for key,c in (("component",component),("geometry",geom),("association",assoc),("metadata",meta)):
        require(ov.ref(root,c.directory)==ident[key],"Review input changed: "+key)
    return dict(metrics=summary,digests=dict(review=source.sha256(dest/"manifest.json"),component=bound["sha256"]),
                local=dict(review=acq.ordinary_path(dest),report=acq.ordinary_path(dest/"report.md")))
