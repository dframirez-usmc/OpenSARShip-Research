"""Independent same-take image-context concordance, not pixel identity.

Compare log amplitudes on local east/north grids with a common smoothing
scale. Source imagery is the exact independently registered measurement,
not the supplemental target or an annotation. The comparison deliberately
permits only a small translation; it does not estimate vessel motion or
correct any supplied coordinates.
"""
from collections import Counter, defaultdict
import math
from pathlib import Path
import zipfile

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.signal import fftconvolve

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, geolocation as geo, metadata, registration as reg, slc_geometry as sg, snapshots, spatial_vtor as sv, supplemental, supplemental_projection as sp

SCHEMA="opensarship-sentinel1-supplemental-context-v1"
BATCH_SCHEMA="opensarship-sentinel1-supplemental-context-batch-v1"
FAMILY=("enhancements","sentinel1","supplemental_context")
BATCH_FAMILY=("enhancements","sentinel1","supplemental_context_batch")
# Fixed provisional policy: a 480 m context sampled on a 20 m lattice,
# ±100 m in each ground axis. Scope is not an accuracy claim.
STEP=20.
HALF=12
RADIUS=5
SMOOTH=20.
MAX_AFFINE_ERROR=5.
MIN_NCC=.65
MIN_MARGIN=.08
POLICY="Measurement SHA-256; local east/north tangent 25x25 at 20 m, 20 m Gaussian sigma, +/-100 m translation only; native valid support, 5 m sampled local-affine model check; NCC>=0.65 and peak margin>=0.08, nonboundary; independent bands; provisional image-context evidence, no vessel identity or pixel equivalence."
CANDIDATE=sp.BASE+" prior_id:s target_measurement_id:s target_measurement_sha256:s target_swath:s burst_index:i prior_x:f prior_y:f source_affine_error_m:f target_affine_error_m:f zero_lag_ncc:f best_ncc:f second_ncc:f peak_margin:f offset_east_m:f offset_north_m:f refined_x:f refined_y:f refined_latitude:f refined_longitude:f boundary:b status:s"
SPECS={
    "candidates":CANDIDATE,
    "searches":sp.BASE+" geographic_priors:i scored_priors:i high_priors:i chosen_prior_id:s best_ncc:f offset_east_m:f offset_north_m:f refined_latitude:f refined_longitude:f status:s",
    "band_consistency":"target_scene_id:s source_scene_id:s dataset:s entity_id:s polarizations:s searches:i unique_context_bands:i offset_disagreement_m:f refined_center_separation_m:f status:s",
    "measurement_pairs":"target_scene_id:s source_measurement_id:s target_measurement_id:s hypotheses:i status:s error_type:s",
}
BATCH_SPECS=dict(SPECS,scenes="scene_id:s component_path:s manifest_sha256:s geographic_searches:i valid_geographic_priors:i scored_priors:i unique_context_searches:i dual_band_consistent:i status:s")


def forward(model,x,y):
    inverse,burst=model
    p=sg.locate(burst,inverse.grid,x,y) if burst else inverse.grid.interpolate(x,y)
    if p["status"] not in sv.GEO_OK:raise ValueError("coordinate_support_review")
    return p["latitude"],p["longitude"]


def en(point,origin):
    lat,lon=point;lat0,lon0=origin
    return np.array([6371008.8*math.radians((lon-lon0+180)%360-180)*math.cos(math.radians(lat0)),
                     6371008.8*math.radians(lat-lat0)])


def local_grid(model,x,y,half):
    """Native pixels per metre; validate sampled affine approximation."""
    origin=forward(model,x,y)
    jac=np.column_stack([(en(forward(model,x+1,y),origin)-en(forward(model,x-1,y),origin))/2,
                         (en(forward(model,x,y+1),origin)-en(forward(model,x,y-1),origin))/2])
    scale=np.linalg.svd(jac,compute_uv=False)
    require(np.isfinite(scale).all() and scale[-1]>.1 and scale[0]<200 and scale[0]/scale[-1]<100,
            "local_jacobian_review")
    inv=np.linalg.inv(jac);span=half*STEP
    error=0.
    # Validate sampled geometry across the full comparison extent. All
    # sample positions must lie inside supported pixels/same SLC burst.
    for e in np.linspace(-span,span,5):
        for n in np.linspace(-span,span,5):
            u,v=inv@np.array([e,n])
            actual=en(forward(model,x+u,y+v),origin)
            error=max(error,float(np.linalg.norm(actual-np.array([e,n]))))
    require(error<=MAX_AFFINE_ERROR,"local_affine_review")
    return origin,inv,jac,error


def sample(array,model,x,y,half):
    origin,inv,jac,error=local_grid(model,x,y,half)
    lattice=np.arange(-half,half+1)*STEP
    east,north=np.meshgrid(lattice,lattice)
    xs=x+inv[0,0]*east+inv[0,1]*north;ys=y+inv[1,0]*east+inv[1,1]*north
    # Common approximate smoothing in physical units along native axes.
    sx,sy=SMOOTH/np.linalg.norm(jac,axis=0)
    px,py=math.ceil(4*sx)+2,math.ceil(4*sy)+2
    x0,x1=math.floor(xs.min())-px,math.ceil(xs.max())+px+1
    y0,y1=math.floor(ys.min())-py,math.ceil(ys.max())+py+1
    require(0<=x0<x1<=array.shape[1] and 0<=y0<y1<=array.shape[0] and (x1-x0)*(y1-y0)<=4_000_000,
            "context_extent_review")
    _,burst=model
    require(burst is None or burst.window_valid(x0,y0,x1-x0,y1-y0),"burst_context_support_review")
    a=np.asarray(array[y0:y1,x0:x1])
    # GRD is detected amplitude; complex SLC amplitude removes phase, not
    # speckle or processing differences. Never claim calibrated intensity.
    a=np.abs(a.astype(np.complex64) if np.iscomplexobj(a) else a.astype(np.float32))
    require(np.isfinite(a).all(),"nonfinite_context_review")
    a=gaussian_filter(np.log1p(a),sigma=(sy,sx),mode="nearest")
    values=map_coordinates(a,[ys-y0,xs-x0],order=1,prefilter=False)
    require(np.isfinite(values).all(),"nonfinite_context_review")
    return values,origin,inv,error


def correlate(template,search):
    """NCC over bounded shifts; second peak outside a 1-cell neighborhood."""
    t=np.asarray(template,dtype=np.float64);a=np.asarray(search,dtype=np.float64)
    h,w=t.shape
    require(h==w and h==2*HALF+1 and a.shape==(h+2*RADIUS,w+2*RADIUS),"context_shape_review")
    centered=t-t.mean();norm=np.linalg.norm(centered)
    require(norm>1e-8,"constant_source_context_review")
    a=a-a.mean()
    var=np.maximum(0,reg.integral_sum(a*a,h,w)-reg.integral_sum(a,h,w)**2/(h*w))
    with np.errstate(divide="ignore",invalid="ignore"):
        scores=np.where(var>1e-16,np.clip(fftconvolve(a,centered[::-1,::-1],mode="valid")/(norm*np.sqrt(var)),-1,1),-np.inf)
    require(np.isfinite(scores).any(),"constant_target_context_review")
    zero=float(scores[RADIUS,RADIUS]) if np.isfinite(scores[RADIUS,RADIUS]) else None
    j,i=np.unravel_index(np.argmax(scores),scores.shape);best=float(scores[j,i])
    scores[max(0,j-1):j+2,max(0,i-1):i+2]=-np.inf
    second=float(scores.max()) if np.isfinite(scores).any() else None
    margin=best-second if second is not None else None
    boundary=bool(i in (0,2*RADIUS) or j in (0,2*RADIUS))
    return dict(zero_lag_ncc=zero,best_ncc=best,second_ncc=second,peak_margin=margin,offset_east_m=(int(i)-RADIUS)*STEP,
                offset_north_m=(int(j)-RADIUS)*STEP,boundary=boundary,
                status="context_concordance_candidate" if not boundary and best>=MIN_NCC and margin is not None and margin>=MIN_MARGIN else "context_score_review")


def compare(prior,source,target,source_model,target_model):
    base=dict(prior,prior_x=prior["target_x"],prior_y=prior["target_y"])
    try:
        t,origin,_,se=sample(source,source_model,prior["source_x"],prior["source_y"],HALF)
        q,origin2,inv,te=sample(target,target_model,prior["target_x"],prior["target_y"],HALF+RADIUS)
        require(geo.distance_m(origin,origin2)<=.02 and geo.distance_m(origin,(prior["source_latitude"],prior["source_longitude"]))<=.02,
                "prior_center_provenance_review")
        if target_model[1] is not None:
            p,status=target_model[1].point(prior["target_x"],prior["target_y"])
            require(p is not None and p[0]==prior["burst_index"],"prior_burst_review")
        score=correlate(t,q);dx,dy=inv@np.array([score["offset_east_m"],score["offset_north_m"]])
        x,y=prior["target_x"]+dx,prior["target_y"]+dy
        lat,lon=forward(target_model,x,y)
        return dict(base,**score,source_affine_error_m=se,target_affine_error_m=te,refined_x=float(x),refined_y=float(y),refined_latitude=float(lat),refined_longitude=float(lon))
    except ValueError as exc:
        # These exceptions contain controlled local geometry/status messages.
        return dict(base,status=str(exc) if str(exc).endswith("_review") else "context_geometry_review")


def summarize_search(search,rows):
    scored=[r for r in rows if r.get("best_ncc") is not None]
    high=[r for r in rows if r["status"]=="context_concordance_candidate"]
    out=dict(search,geographic_priors=len(rows),scored_priors=len(scored),high_priors=len(high))
    if not rows:status="no_valid_geographic_prior"
    elif len(scored)<len(rows):status="partial_context_review" if scored else "context_unscored_review"
    elif len(high)>1:status="multiple_context_candidates"
    elif len(high)==1:
        best=high[0];other=[r["best_ncc"] for r in scored if r is not best]
        if other and best["best_ncc"]-max(other)<MIN_MARGIN:status="competing_context_review"
        else:
            status="unique_context_candidate"
            out.update(chosen_prior_id=best["prior_id"],**{k:best[k] for k in ("best_ncc","offset_east_m","offset_north_m","refined_latitude","refined_longitude")})
    else:status="context_score_review"
    if scored and "best_ncc" not in out:out["best_ncc"]=max(r["best_ncc"] for r in scored)
    return dict(out,status=status)


def consistency(searches):
    groups=defaultdict(list)
    for r in searches:
        entity=r["source_raster_id"] if r["dataset"]=="opensarship" else r["patch_id"]
        groups[r["target_scene_id"],r["source_scene_id"],r["dataset"],entity].append(r)
    for (target,source,dataset,entity),rows in sorted(groups.items()):
        chosen=[r for r in rows if r["status"]=="unique_context_candidate"]
        pols={r["polarization"] for r in rows}
        offset=sep=None
        if pols not in ({"VV","VH"},{"HH","HV"}):status="single_or_other_band_context"
        elif len(rows)!=2 or len(chosen)!=2:status="dual_band_context_review"
        else:
            a,b=chosen
            offset=math.hypot(a["offset_east_m"]-b["offset_east_m"],a["offset_north_m"]-b["offset_north_m"])
            sep=geo.distance_m((a["refined_latitude"],a["refined_longitude"]),(b["refined_latitude"],b["refined_longitude"]))
            status="dual_band_context_consistency_candidate" if offset<=2*STEP and sep<=2*STEP else "dual_band_context_disagreement_review"
        yield dict(target_scene_id=target,source_scene_id=source,dataset=dataset,entity_id=entity,polarizations=",".join(sorted(pols)),
                   searches=len(rows),unique_context_bands=len(chosen),offset_disagreement_m=offset,refined_center_separation_m=sep,status=status)


def metrics(tables):
    candidates=tables["candidates"];searches=tables["searches"];bands=tables["band_consistency"];pairs=tables["measurement_pairs"]
    unique=[r for r in searches if r["status"]=="unique_context_candidate"]
    offsets=[math.hypot(r["offset_east_m"],r["offset_north_m"]) for r in unique]
    disagreements=[r["offset_disagreement_m"] for r in bands if r["offset_disagreement_m"] is not None]
    result=dict(geographic_searches=len(searches),valid_geographic_priors=len(candidates),
        scored_priors=sum(r.get("best_ncc") is not None for r in candidates),unique_context_searches=len(unique),
        distinct_context_observations=len({r["observation_id"] for r in unique if r["observation_id"] is not None}),
        distinct_context_ossdd_patches=len({r["patch_id"] for r in unique if r["patch_id"] is not None}),
        dual_band_consistent=sum(r["status"]=="dual_band_context_consistency_candidate" for r in bands),
        measurement_pair_reviews=sum(r["status"]=="measurement_read_review" for r in pairs),
        measurement_pair_geometry_reviews=sum(r["status"]=="geometry_review_no_target_read" for r in pairs),
        verified_registrations=0,labels_transferred=0,accepted_vessel_associations=0,archive_payload_bytes=0)
    for prefix,values in (("context_offset_m",offsets),("dual_band_offset_disagreement_m",disagreements)):
        result.update({prefix+"_"+name:float(np.percentile(values,q)) if values else None for name,q in (("median",50),("p95",95),("max",100))})
    result.update({"search_"+k:n for k,n in sorted(Counter(r["status"] for r in searches).items())})
    result.update({"prior_"+k:n for k,n in sorted(Counter(r["status"] for r in candidates).items())})
    return result


def run_scene(root,scene,searches,priors,source_models,target_models,source_measures,target_measures,
              source_products,target_products,source_archives,target_archives,scratch,reserve):
    groups=defaultdict(list)
    for p in priors:groups[p["source_measurement_id"],p["target_measurement_id"]].append(p)
    tables={k:[] for k in SPECS}
    # Hold one source measurement at a time; reopen only the relevant
    # supplemental strips, preserving the source hash for every comparison.
    paired=defaultdict(list)
    for (sid,tid),ps in sorted(groups.items()):paired[sid].append((tid,ps))
    errors=(ValueError,OSError,KeyError,RuntimeError,TypeError,NotImplementedError,zipfile.BadZipFile)
    def failed(sid,tid,ps,exc):
        tables["measurement_pairs"].append(dict(target_scene_id=scene,source_measurement_id=sid,
            target_measurement_id=tid,hypotheses=len(ps),status="measurement_read_review",error_type=type(exc).__name__))
        tables["candidates"].extend(dict(p,prior_x=p["target_x"],prior_y=p["target_y"],status="measurement_read_review") for p in ps)
    bar=progress(list(paired.items()),desc="Compare source measurement groups")
    for sid,targets in bar:
        sm=source_measures[sid];spid=sm["scene_id"]
        try:
            # Failures must be retryable; never label a read failure a completed checkpoint.
            with reg.measurement_array(root,source_products[spid],sm,scratch,reserve,
                    complex_source=source_archives[spid]["product_type"]=="SLC",archive_sha256=source_archives[spid]["archive_sha256"]) as source:
                for tid,ps in targets:
                    tm=target_measures[tid];tpid=tm["scene_id"]
                    if sid not in source_models or tid not in target_models:
                        tables["measurement_pairs"].append(dict(target_scene_id=scene,source_measurement_id=sid,target_measurement_id=tid,
                            hypotheses=len(ps),status="geometry_review_no_target_read",error_type=None))
                        tables["candidates"].extend(dict(p,prior_x=p["target_x"],prior_y=p["target_y"],status="measurement_geometry_review") for p in ps)
                        continue
                    try:
                        with reg.measurement_array(root,target_products[tpid],tm,scratch,reserve,
                                complex_source=target_archives[tpid]["product_type"]=="SLC",supplemental=True,
                                archive_sha256=target_archives[tpid]["archive_sha256"]) as target:
                            # Collect only after the entire group completes.
                            matched=[compare(p,source,target,source_models[sid],target_models[tid]) for p in ps]
                        tables["candidates"].extend(matched)
                        tables["measurement_pairs"].append(dict(target_scene_id=scene,source_measurement_id=sid,
                            target_measurement_id=tid,hypotheses=len(ps),status="measurements_opened"))
                    except errors as exc:failed(sid,tid,ps,exc)
        except errors as exc:
            # If an error occurs on source close, retain already completed groups
            # and mark only those without evidence.
            done={r["target_measurement_id"] for r in tables["measurement_pairs"] if r["source_measurement_id"]==sid}
            for tid,ps in targets:
                if tid not in done:failed(sid,tid,ps,exc)
    by_search=defaultdict(list)
    for p in tables["candidates"]:by_search[p["search_id"]].append(p)
    require(len(tables["candidates"])==len(priors) and {r["prior_id"] for r in tables["candidates"]}=={r["prior_id"] for r in priors},
            "Context prior coverage differs")
    tables["searches"]=[summarize_search(s,by_search[s["search_id"]]) for s in searches]
    tables["band_consistency"]=list(consistency(tables["searches"]))
    return tables


def load_metadata(root,canonical,graph,needed):
    types={r["scene_id"]:r["product_type"] for r in canonical["rows"]}
    source_measures={};source_models={};archives={}
    refs=graph.manifest["identity"]["parents"]["metadata"]
    # GRD and SLC parents can be the same component, or different snapshots.
    graph_measures=sv.index(graph.read("measurements").to_pylist(),lambda r:r["measurement_id"])
    by_path=defaultdict(set)
    for mid in needed:
        m=graph_measures[mid];by_path[m["metadata_component"]].add(mid)
    for r in {r["path"]:r for r in refs}.values():
        path,_,ref=sv.open_ref(root,canonical,r,"metadata",metadata.SUPPORTED_SCHEMAS)
        wanted=by_path[r["path"]]
        if not wanted:continue
        selected=[m for m in sv.rows(path,"measurements") if sv.measurement_id(m) in wanted]
        require({sv.measurement_id(m) for m in selected}==wanted,"Canonical measurement lineage differs")
        for m in selected:
            mid=sv.measurement_id(m);source_measures[mid]=m
            require(m["measurement_sha256"]==graph_measures[mid]["measurement_sha256"] and m["annotation_sha256"]==graph_measures[mid]["annotation_sha256"],"Canonical measurement annotation differs")
        models,_=sp.models(selected,sv.rows(path,"geolocation_points"),sv.rows(path,"bursts"),types)
        source_models.update({sv.measurement_id(m):models[sv.key(m)] for m in selected if sv.key(m) in models})
        ss={m["scene_id"] for m in selected}
        archives.update({p["scene_id"]:p for p in sv.rows(path,"products") if p["scene_id"] in ss})
    require(set(source_measures)==needed,"Missing canonical source measurement")
    gp=sv.index(graph.read("products").to_pylist(),lambda r:r["scene_id"])
    require(all(p["archive_sha256"]==gp[sid]["archive_sha256"] for sid,p in archives.items()),"Canonical source archive differs")
    return source_measures,source_models,archives


def checkpoint(root,path,parents,searches,priors):
    m=bulk._plain_manifest(path,SCHEMA);require(m["identity"]["parents"]==parents,"Context checkpoint parents differ")
    tables={k:sv.rows(path,k) for k in SPECS}
    require(len(tables["searches"])==len(searches) and {r["search_id"] for r in tables["searches"]}=={r["search_id"] for r in searches} and
        len(tables["candidates"])==len(priors) and {r["prior_id"] for r in tables["candidates"]}=={r["prior_id"] for r in priors},
        "Context checkpoint evidence coverage differs")
    summary=read_json(path/"summary.json")
    require(summary==metrics(tables),"Context checkpoint metrics differ")
    return tables,summary


@counted_operation
def run(root,projection_path,*,scene=None,reserve=25_000_000_000,recompute=False):
    root=acq.filesystem_root(Path(root))
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    pp=ov.owned(root,projection_path,sp.FAMILY,direct=True)
    pm=bulk._plain_manifest(pp,sp.SCHEMA);parent=pm["identity"]["parents"]
    plan=supplemental.open_plan(root,parent["supplemental_plan"]["path"])
    require(bulk._plan_ref(root,plan)==parent["supplemental_plan"],"Supplemental plan differs")
    pi=read_json(plan["path"]/"manifest.json")["identity"]
    canonical=bulk.open_plan(root,pi["canonical_plan"]["path"])
    require(bulk._plan_ref(root,canonical)==pi["canonical_plan"],"Canonical plan differs")
    graph=sv.Component(root,parent["spatial_vtor"]["path"])
    require(graph.ref==parent["spatial_vtor"]==pi["spatial_vtor"],"Spatial VTOR differs")
    mp=ov.owned(root,parent["metadata"]["path"],metadata.SUPPLEMENTAL_FAMILY,direct=True)
    mm=bulk._plain_manifest(mp,metadata.SUPPLEMENTAL_SCHEMA);require(ov.ref(root,mp)==parent["metadata"],"Supplemental metadata differs")
    require(mm["identity"]["parents"]["supplemental_plan"]==parent["supplemental_plan"] and mm["identity"]["parents"]["scope"]==parent["scope"],"Supplemental metadata lineage differs")
    selected=[r["scene_id"] for r in plan["rows"] if parent["scope"]=="all" or parent["scope"]==r["product_type"]]
    require(scene is None or scene in selected,"Scene not selected in projection")
    if scene:selected=[scene]
    sr=[r for r in sv.rows(pp,"searches") if r["target_scene_id"] in selected]
    prior=[r for r in sv.rows(pp,"priors") if r["target_scene_id"] in selected and r["status"]=="geographic_prior_candidate"]
    searches=sv.index(sr,lambda r:r["search_id"]);sv.index(prior,lambda r:r["prior_id"])
    counts=Counter(r["search_id"] for r in prior)
    require(all(s["valid_priors"]==counts[sid] for sid,s in searches.items()) and set(counts)<=set(searches),"Projection prior coverage differs")
    # Cross-check exact source and target measurement lineage and the spatial
    # transform, not merely the identifiers carried by a projection row.
    transforms=sv.index(graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    for p in prior:
        t=transforms[p["source_transform_id"]];s=searches[p["search_id"]]
        require(all(p[k]==s[k] for k in ("source_transform_id","source_measurement_id","source_measurement_sha256","target_scene_id","polarization","source_x","source_y")) and
                t["measurement_id"]==p["source_measurement_id"] and t["measurement_sha256"]==p["source_measurement_sha256"] and
                t["polarization"]==p["polarization"] and t["scene_id"]==p["source_scene_id"] and
                (t["exact_complex"] is True if t["product_type"]=="SLC" else t["exact_pixel_fraction"]==1),"Projection source lineage differs")
    source_measures,source_models,source_archives=load_metadata(root,canonical,graph,{p["source_measurement_id"] for p in prior})
    target_archives=sv.index(sv.rows(mp,"products"),lambda r:r["scene_id"])
    target_measures=sv.index(sv.rows(mp,"measurements"),sv.measurement_id)
    needed={p["target_measurement_id"] for p in prior}
    for p in prior:
        m=target_measures[p["target_measurement_id"]]
        require(m["scene_id"]==p["target_scene_id"] and m["polarization"]==p["polarization"] and
            m["measurement_sha256"]==p["target_measurement_sha256"] and m["annotation_sha256"]==p["target_annotation_sha256"],"Projection target lineage differs")
    mt=[target_measures[mid] for mid in sorted(needed)]
    target_geometry,_=sp.models(mt,sv.rows(mp,"geolocation_points"),sv.rows(mp,"bursts"),{k:v["product_type"] for k,v in target_archives.items()})
    target_models={sv.measurement_id(m):target_geometry[sv.key(m)] for m in mt if sv.key(m) in target_geometry}
    source_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(canonical["rows"],canonical["records"]) if r["scene_id"] in source_archives}
    target_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(plan["rows"],plan["records"]) if r["scene_id"] in selected}
    scratch=directory(root,"enhancements","sentinel1",create=True);family=directory(root,*FAMILY,create=True)
    common=dict(projection=ov.ref(root,pp),policy=POLICY)
    expected={sid:dict(common,scene=sid) for sid in selected}
    by_scene=defaultdict(list);by_prior=defaultdict(list)
    for r in sr:by_scene[r["target_scene_id"]].append(r)
    for r in prior:by_prior[r["target_scene_id"]].append(r)
    indexed=defaultdict(list)
    if not recompute:
        for d in sorted(family.iterdir()):
            if not d.is_dir() or len(d.name)!=64:continue
            acq.check_plain(d);acq.check_plain(d/"manifest.json");m=read_json(d/"manifest.json")
            p=m.get("identity",{}).get("parents",{});sid=p.get("scene")
            if m.get("schema")==SCHEMA and sid in expected and p==expected[sid]:indexed[sid].append(d)
    relations={k:[] for k in BATCH_SPECS};refs=[];reused=0
    bar=progress(selected,desc="Supplemental context scene checkpoints",report_each=True)
    for sid in bar:
        ss,ps=by_scene[sid],by_prior[sid];choices=[]
        for d in indexed[sid]:
            t,s=checkpoint(root,d,expected[sid],ss,ps)
            if s["measurement_pair_reviews"]==0:choices.append((d,t,s))
        require(len(choices)<=1,"Multiple complete context checkpoints; use --recompute")
        if choices:d,t,s=choices[0];reused+=1
        else:
            t=run_scene(root,sid,ss,ps,source_models,target_models,source_measures,target_measures,
                        source_products,target_products,source_archives,target_archives,scratch,reserve)
            d,s=snapshots.publish(root,FAMILY,SCHEMA,expected[sid],SPECS,t,metrics(t),csv_tables=("searches","band_consistency","measurement_pairs"))
            t,s=checkpoint(root,d,expected[sid],ss,ps)
        ref=ov.ref(root,d);refs.append(ref);complete=s["measurement_pair_reviews"]==0
        relations["scenes"].append(dict(scene_id=sid,component_path=ref["path"],manifest_sha256=ref["sha256"],
            **{k:s[k] for k in ("geographic_searches","valid_geographic_priors","scored_priors","unique_context_searches","dual_band_consistent")},
            status="source_checkpoint_complete" if complete else "source_checkpoint_review"))
        for k in SPECS:relations[k].extend(t[k])
        bar.set_postfix(scene=sid[-4:],checkpoint="reused" if choices else "computed",source="complete" if complete else "review")
    summary=dict(metrics(relations),selected_products=len(selected),checkpoint_complete_scenes=sum(r["status"]=="source_checkpoint_complete" for r in relations["scenes"]))
    summary["checkpoint_review_scenes"]=len(selected)-summary["checkpoint_complete_scenes"]
    require(ov.ref(root,pp)==common["projection"] and ov.ref(root,mp)==parent["metadata"] and ov.ref(root,graph.directory)==graph.ref,"Context parent changed")
    path,s=snapshots.publish(root,BATCH_FAMILY,BATCH_SCHEMA,dict(common,scene_components=refs,selected_scene=scene),
                             BATCH_SPECS,relations,summary,csv_tables=("scenes","searches","band_consistency","measurement_pairs"))
    return path,dict(s,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(selected)-reused)
