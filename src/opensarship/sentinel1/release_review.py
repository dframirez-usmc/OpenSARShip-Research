"""Offline scientific closeout diagnostics; never promote label or identity evidence.

A native chip center is NOT an annotated vessel center. Raw annotation
containment under two possible coordinate origins is sensitivity evidence
only; do not reorder RBB vertices, align AABB and RBB indices, or correct
annotations. Absolute geolocation accuracy is not established.
"""
from collections import Counter, defaultdict
import math
from pathlib import Path
import json

import numpy as np

from .. import acquisition as acq
from ..ossdd import metadata as om, vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import read_json, require
from . import bulk, metadata, snapshots, spatial_vtor as sv, supplemental, supplemental_projection as sp, supplemental_verification as cv

SCHEMA="opensarship-sentinel1-release-review-v1"
FAMILY=("enhancements","sentinel1","release_review")
POLICY="Independent raw AABB/RBB containment of registered native chip center under zero/one-based coordinate-origin sensitivities; convex ordered RBB only; preserve raw annotations; no convention selection, identity or label acceptance. Geographic and image-context statistics are diagnostics, not calibrated uncertainty."
SPECS={
    "detection_evidence":"scene_id:s patch_id:s observation_id:s native_raster_id:s ossdd_raster_id:s polarization:s measurement_id:s measurement_sha256:s detection_id:s annotation_kind:s annotation_file_id:s annotation_sha256:s raw_coordinates_json:s raw_geometry_flags:s patch_x:f patch_y:f raw_zero_inside:b raw_one_inside:b raw_zero_center_distance_px:f raw_one_center_distance_px:f status:s",
    "detection_pairs":"scene_id:s patch_id:s observation_id:s native_raster_id:s detection_id:s annotation_kind:s band_rows:i stable_inside_bands:s stable_dual_band:b status:s",
    "observation_review":"scene_id:s patch_id:s observation_id:s native_raster_id:s annotation_kind:s raw_detections:i stable_dual_band_detections:i status:s",
    "uncertainty":"dataset:s product_type:s polarization:s metric:s count:i median:f p95:f maximum:f",
    "review_queue":"dataset:s product_type:s scene_id:s raster_id:s observation_id:s patch_id:s reason:s",
}


def contains(points,x,y):
    """Convex closed polygon containment; no repair of source vertex order."""
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    turns=[cross(points[i],points[(i+1)%4],points[(i+2)%4]) for i in range(4)]
    if not (all(t>0 for t in turns) or all(t<0 for t in turns)):return None
    sides=[cross(points[i],points[(i+1)%4],(x,y)) for i in range(4)]
    return all(t>=-1e-8 for t in sides) or all(t<=1e-8 for t in sides)


def raw_test(det,x,y,w,h,origin):
    """Interpret raw numeric coordinates only for this sensitivity setting."""
    values=det["coordinates"];kind=det["annotation_kind"]
    if kind not in ("aabb","rbb") or len(values)!=(4 if kind=="aabb" else 8) or not all(map(math.isfinite,values)):return None,None
    # Native pixel-center coordinates are fixed zero-based. A possible
    # one-based annotation is tested at a +1 shift, never rewritten.
    xy=list(zip(values[::2],values[1::2]))
    if any(not (origin<=a<=w-1+origin and origin<=b<=h-1+origin) for a,b in xy):return None,None
    u,v=x+origin,y+origin
    if kind=="aabb":
        (a,b),(c,d)=xy
        if a>=c or b>=d:return None,None
        inside=a<=u<=c and b<=v<=d
    else:inside=contains(xy,u,v)
    if inside is None:return None,None
    cx,cy=det["center_x"],det["center_y"]
    dist=math.hypot(u-cx,v-cy) if cx is not None and cy is not None and math.isfinite(cx) and math.isfinite(cy) and origin<=cx<=w-1+origin and origin<=cy<=h-1+origin else None
    return inside,dist


def evidence(overlap,det,t,files):
    x,y=overlap["native_center_ossdd_x"],overlap["native_center_ossdd_y"]
    a,da=raw_test(det,x,y,t["width_px"],t["height_px"],0)
    b,db=raw_test(det,x,y,t["width_px"],t["height_px"],1)
    status=("stable_raw_containment_candidate" if a is True and b is True else
            "stable_raw_noncontainment" if a is False and b is False else "raw_coordinate_sensitivity_review")
    return dict({k:overlap[k] for k in ("scene_id","patch_id","observation_id","native_raster_id","ossdd_raster_id","polarization","measurement_id","measurement_sha256")},
        detection_id=det["detection_id"],annotation_kind=det["annotation_kind"],annotation_file_id=det["file_id"],
        annotation_sha256=files[det["file_id"]]["sha256"],raw_coordinates_json=json.dumps(det["coordinates"]),
        raw_geometry_flags=";".join(det["geometry_flags"]),patch_x=x,patch_y=y,raw_zero_inside=a,raw_one_inside=b,
        raw_zero_center_distance_px=da,raw_one_center_distance_px=db,status=status)


def detection_tables(graph,detections,files):
    trans=sv.index(graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    dets=defaultdict(list)
    for d in detections:dets[d["patch_id"]].append(d)
    rows=[];groups=defaultdict(list);opps=set()
    for r in progress(graph.read("common_source_overlaps").to_pylist(),desc="Audit common-source detection containment"):
        if not r["native_center_inside"]:continue
        t=trans[r["ossdd_transform_id"]];n=trans[r["native_transform_id"]]
        require(t["measurement_id"]==n["measurement_id"]==r["measurement_id"] and t["patch_id"]==r["patch_id"] and n["raster_id"]==r["native_raster_id"],"Common-source transform lineage differs")
        k=(r["scene_id"],r["patch_id"],r["observation_id"],r["native_raster_id"])
        opps.add(k)
        for d in dets[r["patch_id"]]:
            row=evidence(r,d,t,files);rows.append(row)
            groups[(*k,d["detection_id"],d["annotation_kind"])].append(row)
    pairs=[];obs=defaultdict(list)
    for (scene,patch,oid,rid,det,kind),rs in sorted(groups.items()):
        pols={r["polarization"] for r in rs if r["status"]=="stable_raw_containment_candidate"}
        dual={"VV","VH"}<=pols or {"HH","HV"}<=pols
        row=dict(scene_id=scene,patch_id=patch,observation_id=oid,native_raster_id=rid,detection_id=det,
                 annotation_kind=kind,band_rows=len(rs),stable_inside_bands=",".join(sorted(pols)),stable_dual_band=dual,
                 status="dual_band_raw_containment_candidate" if dual else "detection_correspondence_review")
        pairs.append(row);obs[scene,patch,oid,rid,kind].append(row)
    reviews=[]
    for scene,patch,oid,rid in sorted(opps):
        for kind in ("aabb","rbb"):
            rs=obs[scene,patch,oid,rid,kind];n=sum(r["stable_dual_band"] for r in rs)
            reviews.append(dict(scene_id=scene,patch_id=patch,observation_id=oid,native_raster_id=rid,annotation_kind=kind,
                raw_detections=len(rs),stable_dual_band_detections=n,status="single_raw_containment_candidate" if n==1 else "multiple_raw_containment_review" if n>1 else "no_stable_dual_band_containment"))
    return rows,pairs,reviews


def diagnostics(graph):
    values=defaultdict(list);queue=[]
    ts=sv.index(graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    def add(key,value):
        if value is not None and math.isfinite(value):values[key].append(value)
    for p in graph.read("coordinates").to_pylist():
        t=ts[p["transform_id"]];k=(t["dataset"],t["product_type"],t["polarization"])
        if p["status"] in sv.GEO_OK:
            add((*k,"grid_interpolation_sensitivity_m"),p.get("interpolation_sensitivity_m"))
            add((*k,"slc_tie_time_span_s"),p.get("tie_time_span_max_s"))
    for r in graph.read("raster_evidence").to_pylist():
        if r["dataset"]!="opensarship":continue
        add((r["dataset"],r["product_type"],"paired","band_center_separation_m"),r["band_center_separation_m"])
        if not r["selected_bands"] or r["geographic_point_reviews"]:
            queue.append(dict(r,reason="native_registration_unresolved" if not r["selected_bands"] else "native_geographic_point_review"))
    for r in graph.read("patch_evidence").to_pylist():
        add(("ossdd","GRD","paired","band_center_separation_m"),r["band_center_separation_m"])
        if not r["selected_bands"] or r["geographic_point_reviews"]:
            queue.append(dict(r,dataset="ossdd",product_type="GRD",reason="ossdd_no_product_hypothesis" if not r["candidate_scene_count"] else
                "ossdd_registration_unresolved" if not r["selected_bands"] else "ossdd_geographic_point_review"))
    stats=[dict(dataset=k[0],product_type=k[1],polarization=k[2],metric=k[3],count=len(v),median=float(np.median(v)),
                p95=float(np.percentile(v,95)),maximum=float(max(v))) for k,v in sorted(values.items())]
    return stats,queue


@counted_operation
def run(root,context_path):
    root=acq.filesystem_root(Path(root))
    cp=ov.owned(root,context_path,cv.BATCH_FAMILY,direct=True)
    cm=bulk._plain_manifest(cp,cv.BATCH_SCHEMA);cpar=cm["identity"]["parents"]
    require(cpar["policy"]==cv.POLICY,"Context comparison policy differs")
    pp=ov.owned(root,cpar["projection"]["path"],sp.FAMILY,direct=True)
    pm=bulk._plain_manifest(pp,sp.SCHEMA);require(ov.ref(root,pp)==cpar["projection"],"Projection parent differs")
    ppar=pm["identity"]["parents"]
    plan=supplemental.open_plan(root,ppar["supplemental_plan"]["path"])
    require(bulk._plan_ref(root,plan)==ppar["supplemental_plan"],"Supplemental plan parent differs")
    graph=sv.Component(root,ppar["spatial_vtor"]["path"])
    require(graph.ref==ppar["spatial_vtor"],"Spatial parent differs")
    scenes=sv.rows(cp,"scenes")
    require(len(scenes)==len({r["scene_id"] for r in scenes}) and
            len(scenes)==len(cpar["scene_components"]) and {(r["component_path"],r["manifest_sha256"]) for r in scenes}=={(r["path"],r["sha256"]) for r in cpar["scene_components"]},"Context checkpoint roster differs")
    for r in scenes:
        c=ov.owned(root,r["component_path"],cv.FAMILY,direct=True);m=bulk._plain_manifest(c,cv.SCHEMA)
        require(ov.ref(root,c)["sha256"]==r["manifest_sha256"] and m["identity"]["parents"]==dict(projection=cpar["projection"],policy=cv.POLICY,scene=r["scene_id"]),"Context checkpoint lineage differs")
    catalog=om.Catalog(root,graph.manifest["identity"]["parents"]["ossdd_metadata"]["path"])
    require(ov.ref(root,catalog.directory)==graph.manifest["identity"]["parents"]["ossdd_metadata"],"OSSDD metadata parent differs")
    comp=ov.Component(root,catalog.manifest["identity"]["component"]["path"])
    require(ov.ref(root,comp.directory)==catalog.manifest["identity"]["component"],"OSSDD annotation parent differs")
    files=sv.index(comp.read("source_files").to_pylist(),lambda r:r["file_id"])
    d,p,o=detection_tables(graph,comp.read("detections").to_pylist(),files)
    u,q=diagnostics(graph)
    tables=dict(detection_evidence=d,detection_pairs=p,observation_review=o,uncertainty=u,review_queue=q)
    context=read_json(cp/"summary.json")
    projection=read_json(pp/"summary.json")
    mp=ov.owned(root,ppar["metadata"]["path"],metadata.SUPPLEMENTAL_FAMILY,direct=True)
    mm=bulk._plain_manifest(mp,metadata.SUPPLEMENTAL_SCHEMA)
    require(ov.ref(root,mp)==ppar["metadata"] and mm["identity"]["parents"]["supplemental_plan"]==ppar["supplemental_plan"],"Supplemental metadata review lineage differs")
    ms=read_json(mp/"summary.json")
    metadata_complete=(ms["products_with_verified_metadata_source"]==len(plan["rows"]) and ms["products_review"]==0 and
        projection["usable_target_measurements"]==projection["target_measurements"])
    prior_coverage=(context["geographic_searches"]==projection["source_band_searches"] and context["valid_geographic_priors"]==projection["valid_geographic_priors"])
    full=(ppar["scope"]=="all" and cpar["selected_scene"] is None and {r["scene_id"] for r in scenes}=={r["scene_id"] for r in plan["rows"]})
    summary=dict(canonical_products=graph.read("products").num_rows,supplemental_products=len(plan["rows"]),
        context_products=len(scenes),context_complete_scenes=context["checkpoint_complete_scenes"],
        context_measurement_pair_reviews=context["measurement_pair_reviews"],context_unique_searches=context["unique_context_searches"],
        context_full_scope=full,supplemental_metadata_complete=metadata_complete,context_prior_coverage_complete=prior_coverage,
        ready_for_scientific_review=bool(full and metadata_complete and prior_coverage and context["checkpoint_review_scenes"]==0),
        raw_detection_band_tests=len(d),raw_detection_pairs=len(p),dual_band_stable_detection_pairs=sum(r["stable_dual_band"] for r in p),
        single_stable_raw_detection_cases=sum(r["status"]=="single_raw_containment_candidate" for r in o),
        multiple_stable_raw_detection_cases=sum(r["status"]=="multiple_raw_containment_review" for r in o),
        uncertainty_diagnostic_groups=len(u),review_queue_rows=len(q),verified_registrations=0,labels_transferred=0,accepted_vessel_associations=0)
    summary.update({"review_"+k:n for k,n in sorted(Counter(r["reason"] for r in q).items())})
    return snapshots.publish(root,FAMILY,SCHEMA,dict(context=ov.ref(root,cp),projection=cpar["projection"],spatial_vtor=graph.ref,
        ossdd=ov.ref(root,comp.directory),policy=POLICY),SPECS,tables,summary,csv_tables=("detection_pairs","observation_review","uncertainty","review_queue"))
