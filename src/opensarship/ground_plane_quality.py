"""Mask-aware compact SLC candidate selection. No changes to native eligibility."""
from collections import Counter, defaultdict
from pathlib import Path
import math
import tempfile
import numpy as np
import pandas as pd
import tifffile
from scipy.spatial import cKDTree
from . import acquisition as acq, image_geometry as geo
from .ground_plane_chips import chip_plan
from .ground_plane_manifest import verify_ground_manifest, SCHEMA as RASTER_SCHEMA
from .ground_plane_review import (read_full, display, figure, finish, conditional_angles,
    pairing, take_key, valid_identity, time_delta, native_stats)
from .ground_plane_product import build as build_full, decode
from .ground_plane import transform_points, transform_angle
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .runtime import progress
from .split_exports import digest, read_json, write_json, verify_manifest, read_partition, plain, require, SCHEMA as INPUT_SCHEMA
from .vqa import resolve_image_path

POLICY={"factor":4.0,"basis":"dominant","max_padding_fraction":0.0,"max_height_width_ratio":2.0,
        "min_target_length_px":3.0,"guard_px":2}
VERSION="v0.3.0"
REPORT_SCHEMA="opensarship-ground-plane-quality-review-v1"

class CropWithheld(ValueError):
    """Expected scientific exclusion; IO and integrity exceptions must propagate."""

def endpoint_bounds(points,guard):
    """Inclusive integer sample bounds enclosing both fractional endpoints plus real context."""
    ends=np.asarray([points["head"],points["tail"]],float)
    if ends.shape!=(2,2) or not np.isfinite(ends).all():raise CropWithheld("registered_endpoints_unavailable")
    # Snap roundoff only, not real fractional coordinates.
    ends=np.where(np.abs(ends-np.rint(ends))<1e-9,np.rint(ends),ends)
    return np.floor(ends.min(axis=0)).astype(int)-guard,np.ceil(ends.max(axis=0)).astype(int)+guard

def _rect_plan(record, shape, start, mask, original, policy, kind):
    h,w=map(int,shape);x,y=map(int,start);H,W=mask.shape
    if min(h,w)<=0 or h/w>policy["max_height_width_ratio"]:
        raise CropWithheld("insufficient_context_or_aspect")
    if x<0 or y<0 or x+w>W or y+h>H or not mask[y:y+h,x:x+w].all():
        raise CropWithheld("invalid_source_coverage")
    p={k:(np.asarray(v,float)-[x,y]).tolist() for k,v in record["points"].items()}
    lo,hi=endpoint_bounds(p,policy["guard_px"])
    if np.any(lo<0) or np.any(hi>=[w,h]):
        raise CropWithheld("target_guard_outside_valid_mask")
    shift=np.eye(3);shift[:2,2]=[-x,-y]
    t=shift@np.asarray(record["transform"],float)
    length=float(np.linalg.norm(np.asarray(p["head"])-p["tail"]))
    require(math.isclose(length,original["target_length_px"],rel_tol=1e-12,abs_tol=1e-9),"Crop changed endpoint length")
    return {"kind":kind,"shape":[h,w],"start_xy":[x,y],"transform":t.tolist(),
            "inverse":np.linalg.inv(t).tolist(),"points":p,"padding_fraction":0.0,
            "target_length_px":length,"target_length_m":length*float(record["gsd_m"]),
            "requested_square_side":original["side"],"aspect_ratio":max(h,w)/min(h,w),
            "height_width_ratio":h/w,"guard_px":policy["guard_px"],
            "minimum_context_box_xy":[lo.tolist(),hi.tolist()],"policy":dict(policy)}

def _best_valid_rectangle(mask,lo,hi,side,center,max_ratio):
    """Maximize real context within requested side lengths, with square and centering tie-breaks.

    The full-footprint affine mask is normally one rectangle. For masks with holes,
    intersect contiguous valid row spans containing the entire required target box.
    No rotation, padding, interpolation or artificial pixel synthesis is performed.
    """
    H,W=mask.shape;lx,ly=map(int,lo);hx,hy=map(int,hi)
    minw,minh=hx-lx+1,hy-ly+1
    cx,cy=map(float,center)
    best=None;score=None
    def consider(left,right,top,bottom):
        nonlocal best,score
        w=min(side,right-left+1);h=min(side,bottom-top+1,int(math.floor(max_ratio*w)))
        if w<minw or h<minh:return
        # A crop can shift away from original center to retain all real pixels and endpoints.
        xmin=max(left,hx-w+1);xmax=min(lx,right-w+1)
        ymin=max(top,hy-h+1);ymax=min(ly,bottom-h+1)
        if xmin>xmax or ymin>ymax:return
        x=min(xmax,max(xmin,int(round(cx-(w-1)/2))))
        y=min(ymax,max(ymin,int(round(cy-(h-1)/2))))
        rank=(w*h,-abs(w-h),-((x+(w-1)/2-cx)**2+(y+(h-1)/2-cy)**2),-y,-x)
        if score is None or rank>score:score=rank;best=([h,w],[x,y])
    ys,xs=np.where(mask)
    left,right,top,bottom=int(xs.min()),int(xs.max()),int(ys.min()),int(ys.max())
    if mask[top:bottom+1,left:right+1].all():
        consider(left,right,top,bottom)
        return best
    # Only rows with a contiguous valid span containing the required x interval can participate.
    spans={}
    for y in range(max(top,hy-side+1),min(bottom,ly+side-1)+1):
        row=mask[y]
        if not row[lx:hx+1].all():continue
        invalid_left=np.flatnonzero(~row[:lx]);invalid_right=np.flatnonzero(~row[hx+1:])
        spans[y]=(int(invalid_left[-1])+1 if len(invalid_left) else 0,
                  hx+int(invalid_right[0]) if len(invalid_right) else W-1)
    left=max(spans[y][0] for y in range(ly,hy+1));right=min(spans[y][1] for y in range(ly,hy+1))
    for top in range(ly,max(-1,hy-side),-1):
        if top not in spans:break
        left=max(left,spans[top][0]);right=min(right,spans[top][1])
        l,r=left,right
        for bottom in range(hy,min(H,top+side)):
            if bottom not in spans:break
            l=max(l,spans[bottom][0]);r=min(r,spans[bottom][1])
            consider(l,r,top,bottom)
    return best

def quality_plan(record,mask,policy=POLICY):
    """Prefer requested square; otherwise maximize valid rectangular context, or withhold."""
    mask=np.asarray(mask)
    require(mask.ndim==2 and list(mask.shape)==record["output_shape"][:2] and np.isin(mask,[0,1]).all(),"Invalid source mask")
    mask=mask.astype(bool)
    try:orig=chip_plan(record,policy["factor"],policy["basis"],policy["guard_px"])
    except ValueError as exc:raise CropWithheld("registered_endpoints_unavailable") from exc
    if orig["target_length_px"]<policy["min_target_length_px"]:raise CropWithheld("target_undersampled")
    lo,hi=endpoint_bounds(record["points"],policy["guard_px"]);H,W=mask.shape
    if np.any(lo<0) or np.any(hi>=[W,H]) or not mask[lo[1]:hi[1]+1,lo[0]:hi[0]+1].all():
        raise CropWithheld("target_guard_outside_valid_mask")
    try:return _rect_plan(record,[orig["side"]]*2,[orig["start"]]*2,mask,orig,policy,"square")
    except CropWithheld as exc:square_reason=str(exc)
    result=_best_valid_rectangle(mask,lo,hi,orig["side"],record["points"]["center"],policy["max_height_width_ratio"])
    if result is None:raise CropWithheld("insufficient_context_or_aspect")
    shape,start=result
    plan=_rect_plan(record,shape,start,mask,orig,policy,"rectangle" if shape[0]!=shape[1] else "reduced_square")
    plan["original_square_rejection"]=square_reason
    return plan

def crop_rectangle(array,plan):
    """Strict in-bounds array slice. Never allocate or synthesize padding."""
    a=np.asarray(array);h,w=plan["shape"];x,y=plan["start_xy"]
    require(a.ndim in (2,3) and min(h,w)>0 and x>=0 and y>=0 and x+w<=a.shape[1] and y+h<=a.shape[0],"Crop outside source raster")
    return a[y:y+h,x:x+w].copy()

def verify_quality_pixels(directory):
    """Independent semantic check of all published raster/mask pairs, including on reuse."""
    directory=Path(directory)
    manifest=verify_ground_manifest(directory)
    require(manifest["identity"]["policy"]==POLICY,"Unexpected strict crop policy")
    count=0
    for z in progress(read_json(directory/"records.json"),desc="Verify strict valid-pixel crops"):
        if z["status"]!="candidate":continue
        a,m=read_full(directory,z);h,w=m.shape
        require(m.all() and z["padding_fraction"]==0.0 and z["crop_plan"]["padding_fraction"]==0.0,"Invalid/artificial pixel in compact chip")
        require(h/w<=POLICY["max_height_width_ratio"],"Compact height/width ratio exceeded")
        lo,hi=endpoint_bounds(z["points"],POLICY["guard_px"])
        require(np.all(lo>=0) and np.all(hi<[w,h]),"Compact endpoint border violated")
        length=float(np.linalg.norm(np.asarray(z["points"]["head"])-z["points"]["tail"]))
        require(length>=POLICY["min_target_length_px"] and math.isclose(length,z["target_length_px"],rel_tol=1e-12,abs_tol=1e-9) and math.isclose(length*z["gsd_m"],z["target_length_m"],rel_tol=1e-12,abs_tol=1e-9),"Compact target measurement mismatch")
        require(np.isfinite(a).all(),"Nonfinite compact raster")
        count+=1
    require(count==read_json(directory/"summary.json")["counts"].get("candidate",0),"Strict crop verification population mismatch")
    return count

def quality_identity(source,inputs):
    return {"schema":RASTER_SCHEMA,"source_manifest_sha256":sha256_file(source/"manifest.json"),
            "input_manifest_sha256":sha256_file(inputs/"manifest.json"),"policy":POLICY,
            "generator_sha256":sha256_file(Path(__file__)),
            "crop_math_sha256":sha256_file(Path(__file__).with_name("ground_plane_chips.py")),
            "review_math_sha256":sha256_file(Path(__file__).with_name("ground_plane_review.py")),
            "tifffile":tifffile.__version__,"numpy":np.__version__}

def resolve_or_build_full(root,inputs):
    h=sha256_file(inputs/"manifest.json")
    matches=[f.parent for f in (root/"enhancements/imagery/slc_ground_plane/v0.1.1").glob("*/manifest.json")
             if read_json(f)["identity"].get("input_manifest")==h]
    require(len(matches)<=1,"Ambiguous full-footprint products for this input")
    return matches[0] if matches else build_full(root,inputs)

def build_quality(root,inputs,source):
    root,inputs,source=map(Path,(root,inputs,source))
    verify_manifest(inputs,INPUT_SCHEMA)
    manifest=verify_ground_manifest(source)
    require(manifest["identity"]["input_manifest"]==sha256_file(inputs/"manifest.json"),"Full footprint lineage differs")
    identity=quality_identity(source,inputs)
    parent=root/"enhancements/imagery/slc_ground_plane_chipped"/VERSION
    parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():
        print("Reusing strict compact imagery:",dest,flush=True)
        verify_quality_pixels(dest);return dest,read_json(dest/"summary.json")
    records=read_json(source/"records.json")
    frame,_=read_partition(inputs,"all")
    rows={r["observation_id"]:plain(r) for r in frame.to_dict("records")}
    expected={im["image_id"]:row["observation_id"] for row in rows.values() if row["product_type"]=="SLC" for im in row["image_records"]}
    require({z["image_id"]:z["observation_id"] for z in records}==expected,"Full footprint source population differs from current SLC catalog")
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir();(stage/"rasters").mkdir()
        out=[];counts=Counter();reasons=Counter();shapes=Counter();obs=set();visual_obs=set()
        bar=progress(records,desc="Mask-aware SLC chip candidates")
        for rec in bar:
            z=dict(rec);z["quality_candidate_only"]=True
            z["native_fallback_retained"]=True
            z["full_footprint_padding_fraction"]=rec.get("padding_fraction")
            if rec["status"]=="candidate":
                a,m=read_full(source,rec)
                try:plan=quality_plan(rec,m)
                except CropWithheld as exc:
                    z.update(status="withheld",reason=str(exc))
                    for k in ("raster","mask","derived_sha256","mask_sha256"):z.pop(k,None)
                else:
                    c,mask=crop_rectangle(a,plan),crop_rectangle(m,plan)
                    require(mask.all() and plan["padding_fraction"]==0.0,"Invalid/artificial pixel in compact chip")
                    tifffile.imwrite(stage/z["raster"],c,metadata={"axes":"YX" if c.ndim==2 else "YXS"},photometric="minisblack" if c.ndim==2 else None)
                    tifffile.imwrite(stage/z["mask"],mask.astype(np.uint8),photometric="minisblack")
                    require(np.array_equal(tifffile.imread(stage/z["raster"]),c) and np.array_equal(tifffile.imread(stage/z["mask"]),mask),"Compact readback mismatch")
                    angles=conditional_angles(rec,rows[rec["observation_id"]])
                    # Prior M* preserved separately; no automatic new orientation eligibility.
                    z.update(full_footprint_sha256=rec["derived_sha256"],full_footprint_mask_sha256=rec["mask_sha256"],
                             crop_plan=plan,output_shape=list(c.shape),transform=plan["transform"],inverse=plan["inverse"],
                             points=plan["points"],padding_fraction=plan["padding_fraction"],crop_kind=plan["kind"],
                             quality_width_px=plan["shape"][1],quality_height_px=plan["shape"][0],quality_aspect_ratio=plan["aspect_ratio"],quality_height_width_ratio=plan["height_width_ratio"],
                             target_length_px=plan["target_length_px"],target_length_m=plan["target_length_m"],
                             conditional_orientation=angles,derived_sha256=sha256_file(stage/z["raster"]),mask_sha256=sha256_file(stage/z["mask"]))
                    shapes[plan["kind"]]+=1;obs.add(z["observation_id"])
                    if z["representation"]=="Patch_Uint8":visual_obs.add(z["observation_id"])
            else:z["reason"]="source_withheld: "+str(rec.get("reason","unknown"))
            out.append(z);counts[z["status"]]+=1
            if z["status"]=="withheld":reasons[z["reason"]]+=1
            bar.set_postfix(candidate=counts["candidate"],withheld=counts["withheld"],refresh=False)
        write_json(stage/"records.json",out)
        pd.DataFrame([{k:v for k,v in z.items() if not isinstance(v,(dict,list))} for z in out]).to_csv(stage/"review_index.csv",index=False)
        summary={"counts":dict(counts),"reasons":dict(reasons),"crop_kinds":dict(shapes),"policy":POLICY,
                 "observations_with_candidate":len(obs),"observations_with_uint8_candidate":len(visual_obs),
                 "source_images":len(records),"source_candidate_images":sum(z["status"]=="candidate" for z in records),
                 "native_fallback_retained":True,"candidate_only":True}
        write_json(stage/"summary.json",summary)
        write_json(stage/"manifest.json",{"schema":RASTER_SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "files":{p.relative_to(stage).as_posix():sha256_file(p) for p in progress(sorted(p for p in stage.rglob("*") if p.is_file()),desc="Fingerprint quality chips")}})
        verify_quality_pixels(stage);acq.publish_directory(stage,dest)
    verify_ground_manifest(dest);return dest,summary

def geo_candidates(rows):
    """Same-take mutual-nearest location links; no identity or label assignment."""
    groups=defaultdict(lambda:{"GRD":[],"SLC":[]})
    for row in rows:
        typ=row.get("product_type");key=take_key(row["scene_id"])
        lat,lon=geo.number(row.get("sar_latitude")),geo.number(row.get("sar_longitude"))
        if key and typ in ("GRD","SLC") and lat is not None and lon is not None and abs(lat)<=90 and abs(lon)<=180:
            groups[key][typ].append((row,geo.ecef(lat,lon)))
    result=[]
    for key,g in sorted(groups.items()):
        s,t=g["SLC"],g["GRD"]
        if not s or not t:continue
        sp=np.array([x[1] for x in s]);tp=np.array([x[1] for x in t])
        ds,js=cKDTree(tp).query(sp,k=2);dt,jt=cKDTree(sp).query(tp,k=2)
        for i,(dist,second) in enumerate(ds):
            j=int(js[i,0])
            if dist>500:continue
            a,b=s[i][0],t[j][0];pa,pb=map(parse_sentinel1_product,(a["scene_id"],b["scene_id"]))
            overlap=(min(pd.to_datetime(pa["stop_time"]),pd.to_datetime(pb["stop_time"]))-max(pd.to_datetime(pa["start_time"]),pd.to_datetime(pb["start_time"]))).total_seconds()
            td=time_delta(a.get("sar_datetime_utc"),b.get("sar_datetime_utc"))
            same=[];conflict=False
            for k in ("identity_mmsi","identity_imo"):
                va,vb=valid_identity(a,k),valid_identity(b,k)
                if va is not None and vb is not None:
                    if va==vb:same.append(k)
                    else:conflict=True
            conflict|=any((v.get("reconstruction_record") or {}).get("identity",{}).get("flag_identity_conflict") is True for v in (a,b))
            mutual=int(jt[j,0])==i
            gap=min(second-dist,dt[j,1]-dist)
            result.append({"slc_observation_id":a["observation_id"],"grd_observation_id":b["observation_id"],
                "take":"|".join(key),"distance_m":float(dist),"mutual_nearest":bool(mutual),
                "runner_up_gap_m":float(gap) if np.isfinite(gap) else None,"identity_agreement":"+".join(same),
                "identity_conflict":bool(conflict),"scene_overlap_seconds":float(overlap),"sar_time_difference_sec":td,
                "location_review_candidate":bool(mutual and not conflict and dist<=100 and gap>=50 and overlap>0 and td is not None and td<=30),
                "donor_status":"review_only_no_copy"})
    return result

def build_review(root,inputs,source,quality,samples=20):
    root,inputs,source,quality=map(Path,(root,inputs,source,quality))
    qm=verify_ground_manifest(quality)
    require(qm["identity"]["source_manifest_sha256"]==sha256_file(source/"manifest.json") and qm["identity"]["input_manifest_sha256"]==sha256_file(inputs/"manifest.json"),"Quality lineage differs")
    identity={"schema":REPORT_SCHEMA,"quality_manifest":sha256_file(quality/"manifest.json"),"samples":samples,"generator":sha256_file(Path(__file__))}
    parent=root/"reports/ground_plane_quality"/VERSION;parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():verify_manifest(dest,REPORT_SCHEMA);return dest,read_json(dest/"summary.json")
    full={z["image_id"]:z for z in read_json(source/"records.json")}
    records=read_json(quality/"records.json")
    frame,_=read_partition(inputs,"all");rows=[plain(r) for r in frame.to_dict("records")]
    lookup={r["observation_id"]:r for r in rows}
    reps={}
    for z in sorted(records,key=lambda z:z["image_id"]):
        if z["representation"]=="Patch_Uint8" and full[z["image_id"]]["status"]=="candidate":
            prior=reps.get(z["observation_id"])
            if prior is None or (prior["status"]!="candidate" and z["status"]=="candidate"):reps[z["observation_id"]]=z
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        data=[]
        for oid,z in reps.items():
            f=full[z["image_id"]]
            try:p=chip_plan(f)
            except ValueError:p={}
            data.append({"observation_id":oid,"image_id":z["image_id"],"status":z["status"],"reason":z.get("reason","candidate"),
                "crop_kind":z.get("crop_kind"),"target_length_px":p.get("target_length_px"),"target_length_m":p.get("target_length_m"),
                "old_padding":p.get("padding_fraction"),"padding":z["padding_fraction"] if z["status"]=="candidate" else None,
                "width_px":z.get("quality_width_px"),"height_px":z.get("quality_height_px"),"aspect_ratio":z.get("quality_aspect_ratio"),"height_width_ratio":z.get("quality_height_width_ratio")})
        df=pd.DataFrame(data);df.to_csv(stage/"quality_observations.csv",index=False)
        accepted=df.loc[df.status.eq("candidate")]
        f,ax=figure(stage,(2,2),(13,9))
        df.reason.value_counts().plot.barh(ax=ax[0,0]);ax[0,0].set(title="One native uint8 per observation",xlabel="Observations")
        ax[0,1].hist([df.old_padding.dropna()*100,accepted.padding.dropna()*100],bins=np.linspace(0,100,21),label=["Old squares (all)","New 100% valid candidates"]);ax[0,1].legend();ax[0,1].set(xlabel="Artificial / invalid padding (%)",ylabel="Observations")
        for status,g in df.groupby("status"):ax[1,0].hist(g.target_length_px.dropna(),bins=np.arange(0,55,2),alpha=.6,label=status)
        ax[1,0].legend();ax[1,0].set(xlabel="Target endpoint length (10 m pixels)",ylabel="Observations")
        ax[1,1].scatter(accepted.width_px,accepted.height_px,s=5,alpha=.3);ax[1,1].set(xlabel="Width (px)",ylabel="Height (px)",title="Candidate dimensions (no artificial padding)")
        if len(accepted):
            lim=max(accepted.width_px.max(),accepted.height_px.max());ax[1,1].plot([0,lim],[0,lim],ls=":",color="gray",label="Square");ax[1,1].plot([0,lim/2],[0,lim],ls="--",color="gray",label="Maximum height = 2 × width");ax[1,1].legend()
        finish(f,stage/"quality_population.png")
        pairs=pairing(rows);loc=geo_candidates(rows)
        pd.DataFrame(pairs).to_csv(stage/"same_take_pairs.csv",index=False)
        pd.DataFrame(loc).to_csv(stage/"location_donor_candidates.csv",index=False)
        lengths={}
        for row in rows:
            ims=[im for im in row["image_records"] if im["benchmark"]["image_representation"]=="Patch" and (im.get("crop_registration") or {}).get("crop_status")=="offset_candidate"]
            if ims:
                st=native_stats(row,ims[0])
                if st is not None:lengths[row["observation_id"]]=st
        native=pd.DataFrame(lengths.values())
        if len(native):
            native["absolute_manual_error_m"]=(native.endpoint_ground_length_m-native.manual_length_m).abs()
            native.loc[native.absolute_manual_error_m.gt(10)].to_csv(stage/"manual_length_outliers.csv",index=False)
        geom=[]
        for p in pairs:
            a,b=lengths.get(p["slc_observation_id"]),lengths.get(p["grd_observation_id"])
            if a and b:
                delta=a["endpoint_ground_length_m"]-b["endpoint_ground_length_m"]
                geom.append({**p,"slc_length_m":a["endpoint_ground_length_m"],"grd_length_m":b["endpoint_ground_length_m"],
                             "length_delta_m":delta,"absolute_relative_length_delta":abs(delta)/b["endpoint_ground_length_m"]})
        pg=pd.DataFrame(geom);pg.to_csv(stage/"pair_geometry.csv",index=False)
        f,ax=figure(stage,(1,2),(12,5))
        if len(pg):
            ax[0,0].scatter(pg.grd_length_m,pg.slc_length_m,s=5,alpha=.3)
            lim=max(pg.grd_length_m.max(),pg.slc_length_m.max());ax[0,0].plot([0,lim],[0,lim],ls="--",color="gray")
            ax[0,1].scatter(pg.center_chord_distance_m,pg.length_delta_m,s=5,alpha=.3)
        ax[0,0].set(xlabel="GRD endpoint length (m)",ylabel="Projected SLC endpoint length (m)")
        ax[0,1].set(xlabel="Center separation (m)",ylabel="SLC minus GRD length (m)")
        finish(f,stage/"paired_geometry.png")
        directions=[]
        for oid,z in reps.items():
            d=conditional_angles(full[z["image_id"]],lookup[oid])
            directions.append({"observation_id":oid,"quality_status":z["status"],**d})
        dd=pd.DataFrame(directions);dd.to_csv(stage/"conditional_orientation_observations.csv",index=False)
        dd.loc[dd.conditional_heading_conflict].to_csv(stage/"conditional_heading_conflicts.csv",index=False)
        selected={}
        for oid in ("S1A_IW_SLC__1SDH_20141102T174053_20141102T174113_003106_003902_C1A4_x46746_y3641",
                    "S1A_IW_SLC__1SDV_20151129T095422_20151129T095449_008818_00C950_A7B3_x58755_y5523",
                    "S1A_IW_SLC__1SDV_20151129T095422_20151129T095449_008818_00C950_A7B3_x64392_y2626"):
            if oid in reps:selected[oid]=reps[oid]
        for oid in dd.loc[dd.conditional_heading_conflict,"observation_id"].head(3):
            if len(selected)<samples:selected[oid]=reps[oid]
        for _,g in df.groupby(["status","reason","crop_kind"],dropna=False):
            for oid in sorted(g.observation_id,key=lambda x:digest({"seed":17,"id":x}))[:3]:
                if len(selected)<samples:selected[oid]=reps[oid]
        for oid in sorted(reps,key=lambda x:digest({"seed":18,"id":x})):
            if len(selected)>=samples:break
            selected.setdefault(oid,reps[oid])
        index=[]
        for i,(oid,z) in enumerate(progress(list(selected.items())[:samples],desc="Quality chip review figures"),1):
            rec=full[z["image_id"]];p=resolve_image_path(rec["source_path"],root/"dataset")
            require(sha256_file(p)==rec["source_sha256"],"Native source hash differs")
            native=decode(p.read_bytes(),"Patch_Uint8");a,m=read_full(source,rec)
            fig,axs=figure(stage,(2,2),(12,11))
            inv=np.asarray(rec["inverse"]);pts={k:transform_points(inv,v).tolist() for k,v in rec["points"].items()}
            display(axs[0,0],native,"(a) Native SLC (retained)",rec["spacing_m"],pts,rec["native_angles"],overlays=True)
            display(axs[0,1],a,"(b) Full footprint (10 m)",[rec["gsd_m"]]*2,mask=m)
            if z["status"]=="candidate":
                c,cm=read_full(quality,z);angles=dict(z["derived_angles"])
                ca=z["conditional_orientation"]["M_star_conditional"]
                if ca is not None:angles["M_star"]=ca
                display(axs[1,0],c,"(c) "+z["crop_kind"]+" candidate",[rec["gsd_m"]]*2,mask=cm)
                display(axs[1,1],c,"(d) Transformed annotations",[rec["gsd_m"]]*2,z["points"],angles,cm,True)
            else:
                axs[1,0].axis("off");axs[1,0].text(.5,.5,"Derived chip withheld\n"+z["reason"],ha="center",va="center",transform=axs[1,0].transAxes)
                display(axs[1,1],a,"(d) Full footprint annotations (review only)",[rec["gsd_m"]]*2,rec["points"],rec["derived_angles"],m,True)
            fig.suptitle(oid+"\n"+z["status"]+" | "+str(z.get("crop_kind",z.get("reason"))),fontsize=10)
            page=f"quality_comparison_{i:03d}.png";finish(fig,stage/page)
            index.append({"page":page,"observation_id":oid,"image_id":z["image_id"],"status":z["status"],"native_path":"dataset/"+z["source_path"],
                          "quality_raster":str((quality/z["raster"]).relative_to(root)) if z["status"]=="candidate" else None})
        pd.DataFrame(index).to_csv(stage/"sample_paths.csv",index=False)
        # Cross-product physical endpoint comparison, using the actual matched source coordinates and same polarization.
        paired=[];used=set()
        for pair in sorted((p for p in pairs if p["near_simultaneous_candidate"]),key=lambda p:(p["center_chord_distance_m"],p["slc_observation_id"],p["grd_observation_id"])):
            sid,gid=pair["slc_observation_id"],pair["grd_observation_id"]
            if sid in used or sid not in reps or reps[sid]["status"]!="candidate":continue
            z=reps[sid];sr=lookup[sid];gr=lookup[gid]
            sim=next(im for im in sr["image_records"] if im["image_id"]==z["image_id"])
            pol=sim["benchmark"].get("resolved_polarization")
            gim=next((im for im in gr["image_records"] if im["benchmark"]["image_representation"]=="Patch_Uint8" and pol is not None and im["benchmark"].get("resolved_polarization")==pol),None)
            gs=geo.sampling(gr)
            if gim is None or gs is None:continue
            gp=resolve_image_path(gim["path"],root/"dataset")
            require(sha256_file(gp)==gim["benchmark"]["file_sha256"],"GRD source hash differs")
            ga=decode(gp.read_bytes(),"Patch_Uint8");ca,cm=read_full(quality,z)
            fig,axs=figure(stage,(1,2),(12,6));span=max(ca.shape[1]*z["gsd_m"],ca.shape[0]*z["gsd_m"],ga.shape[1]*gs[0],ga.shape[0]*gs[1])/2
            for ax,img,spacing,mask,title in ((axs[0,0],ca,[z["gsd_m"]]*2,cm,"Quality SLC"),(axs[0,1],ga,gs,None,"Native GRD")):
                hh,ww=img.shape;ex=ww*spacing[0]/2;ey=hh*spacing[1]/2
                ax.imshow(np.ma.masked_where(mask==0,img) if mask is not None else img,cmap="gray",vmin=0,vmax=255,extent=(-ex,ex,-ey,ey),origin="upper")
                ax.set(title=title,xlim=(-span,span),ylim=(-span,span),aspect="equal",xlabel="Centered range (m)",ylabel="Centered azimuth (m)")
            fig.suptitle(f"Same-take {pol}; center separation {pair['center_chord_distance_m']:.1f} m; not co-registered")
            page=f"quality_matched_pair_{len(paired)+1:03d}.png";finish(fig,stage/page)
            paired.append({**pair,"page":page,"polarization":pol,"quality_raster":str((quality/z["raster"]).relative_to(root)),"grd_path":"dataset/"+gim["path"]})
            used.add(sid)
            if len(paired)>=samples:break
        pd.DataFrame(paired).to_csv(stage/"matched_sample_paths.csv",index=False)
        summary={"candidate_only":True,"quality_observations":len(df),"candidate_observations":len(accepted),
                 "location_review_candidates":sum(x["location_review_candidate"] for x in loc),
                 "location_review_without_identity_agreement":sum(x["location_review_candidate"] and not x["identity_agreement"] for x in loc),
                 "rendered_comparisons":len(index),"rendered_pairs":len(paired)}
        write_json(stage/"summary.json",summary)
        write_json(stage/"manifest.json",{"schema":REPORT_SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        verify_manifest(stage,REPORT_SCHEMA);acq.publish_directory(stage,dest)
    verify_manifest(dest,REPORT_SCHEMA);return dest,summary

def run(root,enhancement_version="unsplit_v1"):
    from .unsplit_inputs import build_unsplit_inputs
    root=Path(root).resolve();inputs=build_unsplit_inputs(root,enhancement_version)
    source=resolve_or_build_full(root,inputs)
    quality,summary=build_quality(root,inputs,source)
    review,rs=build_review(root,inputs,source,quality)
    print("Quality SLC candidates:",quality,summary,flush=True)
    print("Quality scientific review:",review,rs,flush=True)
    return {"ground_plane_quality":(quality,summary),"ground_plane_quality_review":(review,rs)}
