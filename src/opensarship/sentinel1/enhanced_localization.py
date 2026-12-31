"""D39 vessel-localized evidence, never an automatic annotation transfer.

Use exact registered raw OSSDD boxes under both coordinate origins, two
previous context translations, both polarizations, and common-height geometry.
Local intensity agreement is an additional diagnostic, not independent truth.
"""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from shapely.geometry import Polygon
from shapely.strtree import STRtree

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..ossdd.acquisition import directory
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import (bulk, context_geometry_experiment as exp, enhanced_context_review as er,
    enhanced_validation_plan as vp, geolocation as geo, inverse_grid as ig,
    native_common_height_recovery as rec, registration as reg, release_review as rr,
    snapshots, spatial_vtor as sv, supplemental_verification as cv, terrain_reconciliation as tr)

FAMILY=("enhancements","sentinel1","enhanced_localization")
SCHEMA="opensarship-sentinel1-enhanced-localization-v1"
SCENE_FAMILY=("enhancements","sentinel1","enhanced_localization_scene")
SCENE_SCHEMA="opensarship-sentinel1-enhanced-localization-scene-v1"
STEP=10.
SMOOTH=20.
MAX_HALF=60 # bounded local lattice; no extrapolation
MIN_SAMPLES=4 # computational NCC support, not independent resolution cells
POLICY=dict(geometry="raw AABB/RBB ordered corners, both 0/1 origins, centroid arithmetic mean not physical center; common-height inverse restricted to selected measurement and burst; both independent prior context offsets",
    imagery="10 m tangent sample spacing, 20 m Gaussian log-amplitude smoothing (correlated samples); annotation-interior masked NCC versus four nonoverlapping cardinal translations on target; no fitted offset or new threshold acceptance",
    min_samples=MIN_SAMPLES,max_half_samples=MAX_HALF,
    competition="same target measurement, origin and anchor; distinct observation polygon positive-area overlap review; no identity merge",acceptance="review_only")
ROW=("localization_id:s unit_id:s nomination_id:s observation_id:s source_scene_id:s target_scene_id:s patch_id:s native_raster_id:s detection_id:s annotation_kind:s "
     "polarization:s annotation_sha256:s source_transform_id:s native_transform_id:s source_measurement_id:s source_measurement_sha256:s target_measurement_id:s target_measurement_sha256:s target_annotation_sha256:s "
     "burst_index:i origin:i context_anchor:s offset_east_m:f offset_north_m:f "
     "source_polygon_json:s target_polygon_json:s source_center_x:f source_center_y:f target_center_x:f target_center_y:f source_latitude:f source_longitude:f target_latitude:f target_longitude:f "
     "max_roundtrip_m:f roi_samples:i control_shift_m:f source_inside_mean:f target_inside_mean:f source_surround_mean:f target_surround_mean:f "
     "localized_ncc:f control_east_ncc:f control_west_ncc:f control_north_ncc:f control_south_ncc:f max_control_ncc:f local_control_margin:f status:s")
UNIT=("unit_id:s observation_id:s source_scene_id:s target_scene_id:s representative_witnesses:i localization_rows:i geometry_supported:i scored_rows:i "
      "all_controls_outscored:i minimum_local_ncc:f minimum_control_margin:f max_witness_centroid_spread_m:f cross_kind_comparisons:i cross_kind_min_iou:f cross_kind_max_centroid_separation_m:f competing_observations:i status:s")
CONFLICT="localization_id_a:s localization_id_b:s unit_id_a:s unit_id_b:s observation_id_a:s observation_id_b:s target_measurement_id:s origin:i context_anchor:s overlap_iou:f"
SPECS=dict(localization_evidence=ROW,unit_review=UNIT,overlap_conflicts=CONFLICT,scenes="scene_id:s component_path:s manifest_sha256:s rows:i scored_rows:i")
SCENE_SPECS={"localization_evidence":ROW}


def polygon(raw,kind,origin,width,height):
    """Do not repair order, choose coordinate origin, or merge box types."""
    v=json.loads(raw)
    if kind not in ("aabb","rbb") or len(v)!=(4 if kind=="aabb" else 8) or not all(type(x) in (int,float) and math.isfinite(x) for x in v):
        raise ValueError("raw_polygon_review")
    pts=[(float(x-origin),float(y-origin)) for x,y in zip(v[::2],v[1::2])]
    if kind=="aabb":
        (x,y),(u,w)=pts
        if x>=u or y>=w:raise ValueError("raw_polygon_review")
        pts=[(x,y),(u,y),(u,w),(x,w)]
    if not all(0<=x<=width-1 and 0<=y<=height-1 for x,y in pts) or rr.contains(pts,*np.mean(pts,axis=0)) is not True:
        raise ValueError("raw_polygon_review")
    return pts


def shift(point,e,n):
    lat,lon=point;r=6371008.8
    if abs(lat)>=89.9:raise ValueError("local_polar_geometry_review")
    return lat+math.degrees(n/r),(lon+math.degrees(e/(r*math.cos(math.radians(lat))))+180)%360-180


def invert(model,point,burst_index):
    i,b=model
    candidates=ig.burst_priors(b,i,*point) if b else i.locate(*point)
    eligible=[q for q in candidates if q["status"]=="geographic_prior_candidate" and q.get("burst_index")==burst_index]
    if len(eligible)!=1:raise ValueError("target_polygon_support_review")
    q=eligible[0];xy=(q["source_x"],q["source_y"])
    # Enforce the original selected burst, not a neighboring alternate.
    if b:
        p,_=b.point(*xy)
        if p is None or p[0]!=burst_index:raise ValueError("target_polygon_support_review")
    return xy,q["roundtrip_residual_m"]


def geometry(job,source_model,target_model):
    t=job["transform"];r=job["row"];raw=job["raw"]
    pts=polygon(raw["raw_coordinates_json"],r["annotation_kind"],r["origin"],t["width_px"],t["height_px"])
    sp=[geo.source_xy(t,*p) for p in pts]
    sx,sy=map(float,np.mean(sp,axis=0));origin=cv.forward(source_model,sx,sy)
    # Corners, midpoints and center are all required to be supported; the
    # target box is a projected diagnostic footprint, never a corrected RBB.
    samples=sp+[(float((a[0]+b[0])/2),float((a[1]+b[1])/2)) for a,b in zip(sp,sp[1:]+sp[:1])]+[(sx,sy)]
    geographic=[cv.forward(source_model,*p) for p in samples]
    target_geographic=[shift(p,r["offset_east_m"],r["offset_north_m"]) for p in geographic]
    projected=[invert(target_model,p,r["burst_index"]) for p in target_geographic]
    tp=[q[0] for q in projected[:4]];tx,ty=projected[-1][0]
    if rr.contains(tp,tx,ty) is not True:raise ValueError("target_polygon_shape_review")
    relative=np.array([cv.en(p,origin) for p in geographic[:4]])
    r=dict(r,source_polygon_json=json.dumps(sp,separators=(",",":")),target_polygon_json=json.dumps(tp,separators=(",",":")),
        source_center_x=sx,source_center_y=sy,target_center_x=tx,target_center_y=ty,
        source_latitude=origin[0],source_longitude=origin[1],target_latitude=target_geographic[-1][0],target_longitude=target_geographic[-1][1],
        max_roundtrip_m=max(q[1] for q in projected),status="projected_localization_review")
    return r,relative


def sample_grid(array,model,x,y,half,burst_index):
    # Reuse the conservative 5 m sampled affine check of the v0.22 matcher;
    # only the sampling lattice changes. Validate the entire required span.
    _,inv,jac,_=cv.local_grid(model,x,y,math.ceil(half*STEP/cv.STEP))
    lattice=np.arange(-half,half+1)*STEP;e,n=np.meshgrid(lattice,lattice)
    xs=x+inv[0,0]*e+inv[0,1]*n;ys=y+inv[1,0]*e+inv[1,1]*n
    sx,sy=SMOOTH/np.linalg.norm(jac,axis=0);px,py=math.ceil(4*sx)+2,math.ceil(4*sy)+2
    x0,x1=math.floor(xs.min())-px,math.ceil(xs.max())+px+1
    y0,y1=math.floor(ys.min())-py,math.ceil(ys.max())+py+1
    require(0<=x0<x1<=array.shape[1] and 0<=y0<y1<=array.shape[0] and (x1-x0)*(y1-y0)<=4_000_000,"local_window_extent_review")
    burst=model[1]
    if burst:
        p,_=burst.point(x,y)
        require(p is not None and p[0]==burst_index and burst.window_valid(x0,y0,x1-x0,y1-y0),"local_window_burst_review")
    a=np.asarray(array[y0:y1,x0:x1]);a=np.abs(a.astype(np.complex64) if np.iscomplexobj(a) else a.astype(np.float32))
    require(np.isfinite(a).all(),"local_nonfinite_review")
    a=gaussian_filter(np.log1p(a),sigma=(sy,sx),mode="nearest")
    return map_coordinates(a,[ys-y0,xs-x0],order=1,prefilter=False)


def mask_for(poly,half):
    lattice=np.arange(-half,half+1)*STEP
    return np.array([[rr.contains(poly,e,n) is True for e in lattice] for n in lattice],dtype=bool)


def ncc(a,b):
    a=np.asarray(a,dtype=np.float64);b=np.asarray(b,dtype=np.float64)
    a=a-a.mean();b=b-b.mean();norm=np.linalg.norm(a)*np.linalg.norm(b)
    return float(np.clip(a@b/norm,-1,1)) if norm>1e-12 else None


def scores(r,poly,source,target,sm,tm):
    # Cardinal controls are disjoint translated copies of the source ROI.
    # They may contain other objects; they are not verified negative labels.
    half=max(2,math.ceil(float(np.max(np.abs(poly)))/STEP)+2)
    stride=2*half+1
    extent=half+stride
    if extent>MAX_HALF:return dict(r,status="local_roi_extent_review")
    mask=mask_for(poly,half);count=int(mask.sum())
    r=dict(r,roi_samples=count,control_shift_m=stride*STEP)
    if count<MIN_SAMPLES or not (~mask).any():return dict(r,status="local_roi_sample_review")
    try:
        s=sample_grid(source,sm,r["source_center_x"],r["source_center_y"],half,None)
        t=sample_grid(target,tm,r["target_center_x"],r["target_center_y"],extent,r["burst_index"])
    except ValueError as e:
        return dict(r,status=str(e) if str(e).endswith("_review") else "local_sampling_review")
    def get(dx,dy):
        return t[stride+dy:stride+dy+2*half+1,stride+dx:stride+dx+2*half+1]
    aligned=get(0,0);a=s[mask];b=aligned[mask]
    values=[ncc(a,ar[mask]) for ar in [aligned,get(stride,0),get(-stride,0),get(0,stride),get(0,-stride)]]
    r.update(source_inside_mean=float(a.mean()),target_inside_mean=float(b.mean()),source_surround_mean=float(s[~mask].mean()),
        target_surround_mean=float(aligned[~mask].mean()))
    if any(v is None for v in values):return dict(r,status="local_constant_score_review")
    z,e,w,n,south=values;control=max(e,w,n,south)
    return dict(r,localized_ncc=z,control_east_ncc=e,control_west_ncc=w,control_north_ncc=n,control_south_ncc=south,max_control_ncc=control,
        local_control_margin=z-control,status="local_controls_outscored_review" if z>control else "local_control_competition_review")


def make_jobs(units,nominations,bands,evidence,transforms,g):
    ni=sv.index(nominations,lambda r:r["nomination_id"]);bi=sv.index(bands,lambda r:(r["group_id"],r["polarization"]))
    raw=defaultdict(list)
    for e in evidence:raw[e["scene_id"],e["patch_id"],e["observation_id"],e["native_raster_id"],e["detection_id"],e["annotation_kind"],e["polarization"]].append(e)
    jobs=[];pol_by=defaultdict(set)
    for group,pol in bi:pol_by[group].add(pol)
    linked={r["scene_id"]:set(r["linked_canonical_scenes"]) for r in g.sup["rows"]}
    for u in units:
        for nid in (u["representative_nomination_ids"] or "").split(";"):
            if not nid:continue
            n=ni[nid]
            require(n["status"]==vp.CANDIDATE and all(n[k]==u[k] for k in ("observation_id","source_scene_id","target_scene_id"))
                and n["patch_id"]==u["representative_patch_id"] and n["native_raster_id"]==u["representative_native_raster_id"],"Representative nomination differs")
            pols=pol_by[n["native_group_id"]]
            require(pols in ({"VV","VH"},{"HH","HV"}),"Localization polarization roster differs")
            for pol in sorted(pols):
                a,b=bi[n["native_group_id"],pol],bi[n["ossdd_group_id"],pol];t=transforms[b["source_transform_id"]];nt=transforms[a["source_transform_id"]]
                e=raw[n["source_scene_id"],n["patch_id"],n["observation_id"],n["native_raster_id"],n["detection_id"],n["annotation_kind"],pol]
                require(len(e)==1,"Raw annotation witness roster differs");e=e[0]
                require(e["raw_zero_inside"] is True and e["raw_one_inside"] is True and e["annotation_sha256"]==n["annotation_sha256"],"Raw containment lineage differs")
                require(a["status"]==b["status"]=="exact_source_unique_context_candidate" and
                    all(a[k]==b[k] for k in ("source_measurement_id","source_measurement_sha256","target_measurement_id","target_measurement_sha256","target_annotation_sha256","burst_index")),
                    "Localized context measurement differs")
                require(t["dataset"]=="ossdd" and nt["dataset"]=="opensarship" and t["patch_id"]==n["patch_id"] and nt["observation_id"]==n["observation_id"]
                    and t["raster_id"]==b["source_raster_id"]==e["ossdd_raster_id"] and nt["raster_id"]==a["source_raster_id"]==e["native_raster_id"]
                    and t["measurement_id"]==nt["measurement_id"]==e["measurement_id"]==a["source_measurement_id"]
                    and t["measurement_sha256"]==nt["measurement_sha256"]==e["measurement_sha256"]==a["source_measurement_sha256"]
                    and t["exact_pixel_fraction"]==nt["exact_pixel_fraction"]==1,"Exact common-source transform differs")
                require(all(math.isfinite(e[k]) for k in ("patch_x","patch_y")) and
                    math.hypot(*(u-v for u,v in zip(geo.source_xy(t,e["patch_x"],e["patch_y"]),(a["source_x"],a["source_y"]))))<=1e-6,
                    "Raw containment source center differs")
                sm,tm=g.byid[a["source_measurement_id"]],g.byid[a["target_measurement_id"]]
                require(sm["scene_id"]==n["source_scene_id"] and tm["scene_id"]==n["target_scene_id"]
                    and sm["polarization"]==tm["polarization"]==pol and sm["measurement_sha256"]==a["source_measurement_sha256"]
                    and tm["measurement_sha256"]==a["target_measurement_sha256"] and tm["annotation_sha256"]==a["target_annotation_sha256"]
                    and n["source_scene_id"] in linked.get(n["target_scene_id"],set()),
                    "Localization original product lineage differs")
                for origin in (0,1):
                    for anchor,band in (("opensarship",a),("ossdd",b)):
                        r=dict({k:n[k] for k in ("nomination_id","observation_id","source_scene_id","target_scene_id","patch_id","native_raster_id","detection_id","annotation_kind","annotation_sha256")},
                            localization_id=digest(["d39-localization",nid,pol,origin,anchor]),unit_id=u["unit_id"],polarization=pol,
                            source_transform_id=t["transform_id"],native_transform_id=nt["transform_id"],origin=origin,context_anchor=anchor,
                            **{k:band[k] for k in ("source_measurement_id","source_measurement_sha256","target_measurement_id","target_measurement_sha256","target_annotation_sha256","burst_index","offset_east_m","offset_north_m")})
                        jobs.append(dict(row=r,transform=t,raw=e))
    sv.index(jobs,lambda j:j["row"]["localization_id"])
    return jobs


def shape(r):
    p=Polygon(json.loads(r["target_polygon_json"]))
    require(p.is_valid and p.area>0,"Invalid projected polygon")
    return p


def overlap_conflicts(rows):
    """Compare different observations within every same-frame scenario."""
    groups=defaultdict(list);out=[];competing=defaultdict(set)
    for r in rows:
        if r["target_polygon_json"] is not None:
            groups[r["target_measurement_id"],r["origin"],r["context_anchor"]].append(r)
    for key,rs in sorted(groups.items()):
        rs=sorted(rs,key=lambda r:r["localization_id"]);ps=[shape(r) for r in rs];tree=STRtree(ps)
        for i,(r,p) in enumerate(zip(rs,ps)):
            for j in sorted(map(int,tree.query(p,predicate="intersects"))):
                if j<=i:continue
                q=rs[j]
                if r["observation_id"]==q["observation_id"]:continue
                overlap=p.intersection(ps[j]).area
                if overlap<=0:continue
                competing[r["unit_id"]].add(q["observation_id"]);competing[q["unit_id"]].add(r["observation_id"])
                out.append(dict(localization_id_a=r["localization_id"],localization_id_b=q["localization_id"],
                    unit_id_a=r["unit_id"],unit_id_b=q["unit_id"],observation_id_a=r["observation_id"],observation_id_b=q["observation_id"],
                    target_measurement_id=key[0],origin=key[1],context_anchor=key[2],overlap_iou=float(overlap/(p.area+ps[j].area-overlap))))
    return out,competing


def unit_results(units,rows,scored,competing=None):
    competing=competing or {}

    by=defaultdict(list)
    for r in rows:by[r["unit_id"]].append(r)
    out=[]
    for u in units:
        a=by[u["unit_id"]];n=len((u["representative_nomination_ids"] or "").split(";")) if u["representative_nomination_ids"] else 0
        require(len(a)==8*n,"Localized witness coverage differs")
        valid=[r for r in a if r["localized_ncc"] is not None];wins=[r for r in valid if r["local_control_margin"]>0]
        geometry_count=sum(r["target_polygon_json"] is not None for r in a)
        status=("no_localized_witness_review" if not a else "local_geometry_support_review" if geometry_count!=len(a) else
            "projected_localization_review" if not scored else "local_scoring_support_review" if len(valid)!=len(a) else
            "all_local_controls_outscored_review" if len(wins)==len(a) else "local_control_competition_review")
        supported=[r for r in a if r["target_polygon_json"] is not None]
        witness=defaultdict(list);kinds=defaultdict(list)
        for r in supported:
            witness[r["nomination_id"]].append(r)
            kinds[r["target_measurement_id"],r["origin"],r["context_anchor"]].append(r)
        def distance(r,q):return geo.distance_m((r["target_latitude"],r["target_longitude"]),(q["target_latitude"],q["target_longitude"]))
        spread=[distance(r,q) for rs in witness.values() for i,r in enumerate(rs) for q in rs[i+1:]]
        overlaps=[];separations=[]
        for rs in kinds.values():
            for i,r in enumerate(rs):
                for q in rs[i+1:]:
                    if r["annotation_kind"]==q["annotation_kind"]:continue
                    p1,p2=shape(r),shape(q);inter=p1.intersection(p2).area
                    overlaps.append(float(inter/(p1.area+p2.area-inter)));separations.append(distance(r,q))
        count=len(competing.get(u["unit_id"],set()))
        if count:status="competing_target_observation_review"
        out.append(dict(unit_id=u["unit_id"],observation_id=u["observation_id"],source_scene_id=u["source_scene_id"],target_scene_id=u["target_scene_id"],
            representative_witnesses=n,localization_rows=len(a),geometry_supported=geometry_count,scored_rows=len(valid),all_controls_outscored=len(wins),
            minimum_local_ncc=min((r["localized_ncc"] for r in valid),default=None),minimum_control_margin=min((r["local_control_margin"] for r in valid),default=None),
            max_witness_centroid_spread_m=max(spread,default=None),cross_kind_comparisons=len(overlaps),cross_kind_min_iou=min(overlaps,default=None),
            cross_kind_max_centroid_separation_m=max(separations,default=None),competing_observations=count,status=status))
    return out


def scene_rows(g,jobs,source_products,target_products,scratch,reserve,scored):
    pairs=defaultdict(list);rows=[];projected_cache={}
    for j in jobs:
        r=j["row"];sid,tid=r["source_measurement_id"],r["target_measurement_id"]
        if sid not in g.models or tid not in g.models:
            rows.append(dict(r,status="local_geometry_unavailable_review"));continue
        # When the two prior translations agree, reuse the exact computation
        # while retaining a separate provenance row for each anchor.
        key=(r["nomination_id"],r["polarization"],r["origin"],r["offset_east_m"],r["offset_north_m"])
        try:
            if key not in projected_cache:projected_cache[key]=geometry(j,g.models[sid],g.models[tid])
            projected,poly=projected_cache[key];r=dict(projected,**r)
        except ValueError as exc:
            rows.append(dict(r,status=str(exc) if str(exc).endswith("_review") else "local_geometry_support_review"));continue
        if scored:pairs[sid,tid].append((r,poly))
        else:rows.append(r)
    # No archive exception is swallowed: completed scenes remain reusable,
    # but missing/corrupt source data must not be encoded as scientific failure.
    by=defaultdict(list)
    for (sid,tid),x in sorted(pairs.items()):by[sid].append((tid,x))
    for sid,targets in sorted(by.items()):
        sm=g.byid[sid];ss=sm["scene_id"]
        with reg.measurement_array(g.root,source_products[ss],sm,scratch,reserve,
                complex_source=g.roster[ss]["product_type"]=="SLC",archive_sha256=g.products[ss]["archive_sha256"]) as source:
            for tid,items in targets:
                tm=g.byid[tid];ts=tm["scene_id"]
                with reg.measurement_array(g.root,target_products[ts],tm,scratch,reserve,supplemental=True,
                    complex_source=g.roster[ts]["product_type"]=="SLC",archive_sha256=g.products[ts]["archive_sha256"]) as target:
                    scored_cache={}
                    for r,poly in items:
                        key=(r["nomination_id"],r["polarization"],r["origin"],r["offset_east_m"],r["offset_north_m"])
                        if key not in scored_cache:scored_cache[key]=scores(r,poly,source,target,g.models[sid],g.models[tid])
                        # Geometry is identical for a cache key; the status
                        # and numeric diagnostics are shared, not the anchor ID.
                        rows.append(dict(scored_cache[key],localization_id=r["localization_id"],context_anchor=r["context_anchor"]))
    return rec.typed(sorted(rows,key=lambda r:r["localization_id"]),ROW)


@counted_operation
def run(root,plan_path,*,scored=False,reserve=25_000_000_000):
    root=acq.filesystem_root(Path(root));p=ov.owned(root,plan_path,vp.FAMILY,direct=True);pm=bulk._plain_manifest(p,vp.SCHEMA)
    par=pm["identity"]["parents"];require(par["policy"]==vp.POLICY,"Validation plan policy differs")
    ep,em=exp.open_parent(root,par["enhanced_review"],er.FAMILY,er.SCHEMA,er.POLICY);epar=em["identity"]["parents"]
    nominations=tr.relation(ep,em,"tri_source_nominations")
    units,links=vp.plan(nominations)
    require(units==tr.relation(p,pm,"review_units") and links==tr.relation(p,pm,"nomination_links"),"Validation plan replay differs")
    g,cp,cm=rec.open_comparison(root,epar["comparison"]["path"])
    require(ov.ref(root,cp)==epar["comparison"] and g.graph.ref==epar["spatial_vtor"] and g.parents["review"]==epar["review"],"Localization comparison lineage differs")
    qp,qm=exp.open_parent(root,epar["review"],rr.FAMILY,rr.SCHEMA,rr.POLICY)
    transforms=sv.index(g.graph.read("transforms").to_pylist(),lambda t:t["transform_id"])
    jobs=make_jobs(units,nominations,tr.relation(ep,em,"context_bands"),tr.relation(qp,qm,"detection_evidence"),transforms,g)
    by=defaultdict(list)
    for j in jobs:by[j["row"]["target_scene_id"]].append(j)
    source_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.plan["rows"],g.plan["records"])}
    target_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.sup["rows"],g.sup["records"])}
    scratch=directory(root,"enhancements","sentinel1",create=True);family=directory(root,*SCENE_FAMILY,create=True)
    parents=dict(plan=ov.ref(root,p),enhanced_review=ov.ref(root,ep),comparison=ov.ref(root,cp),policy=POLICY,scored=scored)
    cache=defaultdict(list)
    for path in sorted(family.iterdir()):
        if not path.is_dir() or len(path.name)!=64:continue
        acq.check_plain(path);acq.check_plain(path/"manifest.json");m=read_json(path/"manifest.json");q=m["identity"]["parents"]
        if m["schema"]==SCENE_SCHEMA and q.get("scene") in by and q==dict(parents,scene=q["scene"]):cache[q["scene"]].append(path)
    result=[];scenes=[];refs=[];reused=0
    for scene in progress(sorted(by),desc="D39 localized evidence scenes",quiet=True):
        expected={j["row"]["localization_id"] for j in by[scene]};require(len(cache[scene])<=1,"Multiple localization checkpoints")
        if cache[scene]:
            path=cache[scene][0];m=bulk._plain_manifest(path,SCENE_SCHEMA);rows=tr.relation(path,m,"localization_evidence");reused+=1
        else:
            rows=scene_rows(g,by[scene],source_products,target_products,scratch,reserve,scored)
            require(len(rows)==len(expected) and {r["localization_id"] for r in rows}==expected,"Localization checkpoint coverage differs")
            path,_=snapshots.publish(root,SCENE_FAMILY,SCENE_SCHEMA,dict(parents,scene=scene),SCENE_SPECS,{"localization_evidence":rows},dict(rows=len(rows)))
        require(len(rows)==len(expected) and {r["localization_id"] for r in rows}==expected,"Localization checkpoint coverage differs")
        ref=ov.ref(root,path);refs.append(ref);result.extend(rows)
        scenes.append(dict(scene_id=scene,component_path=ref["path"],manifest_sha256=ref["sha256"],rows=len(rows),scored_rows=sum(r["localized_ncc"] is not None for r in rows)))
    conflicts,competing=overlap_conflicts(result)
    review=unit_results(units,result,scored,competing)
    summary=dict(review_units=len(review),localization_rows=len(result),geometry_supported=sum(r["geometry_supported"] for r in review),
        scored_rows=sum(r["scored_rows"] for r in review),competing_review_units=len(competing),overlap_conflict_rows=len(conflicts),unit_status=dict(Counter(r["status"] for r in review)),row_status=dict(Counter(r["status"] for r in result)),
        verified_vessel_associations=0,promoted_labels=0,downloaded_bytes=0)
    tables=dict(localization_evidence=result,unit_review=review,overlap_conflicts=conflicts,scenes=scenes)
    out,_=snapshots.publish(root,FAMILY,SCHEMA,dict(parents,scene_components=refs),SPECS,tables,summary,csv_tables=tuple(SPECS))
    require(all(sv.rows(out,k)==v for k,v in tables.items()),"Localization readback differs")
    return out,dict(summary,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(by)-reused)
