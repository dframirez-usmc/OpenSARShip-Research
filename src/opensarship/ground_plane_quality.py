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
from .ground_plane_manifest import fingerprint_files, verify_ground_manifest, SCHEMA as RASTER_SCHEMA
from .ground_plane_review import (read_full, display, figure, finish, conditional_angles,
    pairing, take_key, valid_identity, time_delta, native_stats)
from .ground_plane_product import build as build_full, decode
from .ground_plane import transform_points, transform_angle
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .runtime import ordered_map, progress
from .split_exports import digest, read_json, write_json, verify_manifest, read_partition, plain, require, SCHEMA as INPUT_SCHEMA
from .vqa import resolve_image_path

POLICY={"width_policy":"entire_valid_width","max_padding_fraction":0.0,"min_height_width_ratio":1.0,
        "max_height_width_ratio":2.0,"small_width_px":16,"large_width_px":64,"guard_px":2}
VERSION="v0.4.0"
REPORT_SCHEMA="opensarship-ground-plane-quality-review-v1"

class CropWithheld(ValueError):
    """Scientific exclusion, optionally retaining a real-pixel debug crop."""
    def __init__(self,reason,plan=None):
        super().__init__(reason);self.plan=plan

def endpoint_bounds(points,guard):
    """Inclusive integer bounds enclosing fractional endpoints and real context."""
    if not all(k in points for k in ("head","tail")):raise CropWithheld("registered_endpoints_unavailable")
    ends=np.asarray([points["head"],points["tail"]],float)
    if ends.shape!=(2,2) or not np.isfinite(ends).all():raise CropWithheld("registered_endpoints_unavailable")
    ends=np.where(np.abs(ends-np.rint(ends))<1e-9,np.rint(ends),ends)
    return np.floor(ends.min(axis=0)).astype(int)-guard,np.ceil(ends.max(axis=0)).astype(int)+guard

def desired_height(width,policy=POLICY):
    """Small widths prefer 2W; large widths W; interpolate ratio between."""
    f=np.clip((width-policy["small_width_px"])/(policy["large_width_px"]-policy["small_width_px"]),0,1)
    return int(math.ceil(width*(2-f)))

def _plan(record,shape,start,source_width,policy):
    h,w=map(int,shape);x,y=map(int,start)
    shift=np.eye(3);shift[:2,2]=[-x,-y]
    t=shift@np.asarray(record["transform"],float)
    points={k:(np.asarray(v,float)-[x,y]).tolist() for k,v in record.get("points",{}).items()}
    length=None;box=None;margins=None
    try:
        lo,hi=endpoint_bounds(points,0)
        length=float(np.linalg.norm(np.asarray(points["head"])-points["tail"]))
        margins={"left":int(lo[0]),"right":int(w-1-hi[0]),"top":int(lo[1]),"bottom":int(h-1-hi[1])}
        g=policy["guard_px"];box=[(lo-g).tolist(),(hi+g).tolist()]
    except CropWithheld:pass
    return {"kind":"square" if h==w else "rectangle","shape":[h,w],"start_xy":[x,y],
            "transform":t.tolist(),"inverse":np.linalg.inv(t).tolist(),"points":points,"padding_fraction":0.0,
            "target_length_px":length,"target_length_m":None if length is None else length*float(record["gsd_m"]),
            "source_valid_width_px":source_width,"preferred_height_px":desired_height(source_width,policy),
            "aspect_ratio":max(h,w)/min(h,w),"height_width_ratio":h/w,"guard_px":policy["guard_px"],
            "minimum_context_box_xy":box,"context_margins_px":margins,"policy":dict(policy)}

def quality_plan(record,mask,policy=POLICY):
    """Keep every valid source column; choose height and shift for the endpoint guard."""
    mask=np.asarray(mask)
    require(mask.ndim==2 and list(mask.shape)==record["output_shape"][:2] and np.isin(mask,[0,1]).all(),"Invalid source mask")
    mask=mask.astype(bool);H,W=mask.shape
    cols=np.flatnonzero(mask.any(axis=0))
    if not len(cols):raise CropWithheld("no_valid_source_pixels")
    x0,x1=int(cols[0]),int(cols[-1]);w=x1-x0+1
    fullrows=mask[:,x0:x1+1].all(axis=1)
    changes=np.flatnonzero(np.diff(np.r_[False,fullrows,False].astype(np.int8)))
    runs=[(int(a),int(b)) for a,b in zip(changes[::2],changes[1::2])]
    if not runs:raise CropWithheld("no_full_width_valid_rows")
    points=record.get("points",{})
    try:
        lo,hi=endpoint_bounds(points,policy["guard_px"])
        end=np.asarray([points["head"],points["tail"]],float)
        center=float(end[:,1].mean())
        nondegenerate=bool(np.linalg.norm(end[0]-end[1])>0)
    except CropWithheld:
        lo=hi=None;center=(H-1)/2;nondegenerate=False
    preferred=desired_height(w,policy);maxh=int(math.floor(policy["max_height_width_ratio"]*w))
    minh=int(math.ceil(policy["min_height_width_ratio"]*w))
    good=[];debug=[]
    for top,bottom in runs:
        avail=bottom-top
        dh=min(preferred,maxh,avail)
        dy=min(bottom-dh,max(top,int(round(center-(dh-1)/2))))
        dp=_plan(record,[dh,w],[x0,dy],w,policy)
        margins=dp["context_margins_px"]
        margin=min(margins.values()) if margins is not None else -H-W
        debug.append(((margin,dh,-abs(dy+(dh-1)/2-center),-dy),dp))
        if lo is None or not nondegenerate or lo[0]<x0 or hi[0]>x1 or lo[1]<top or hi[1]>=bottom:continue
        h=min(avail,maxh,max(preferred,minh,int(hi[1]-lo[1]+1)))
        if h<minh or h<hi[1]-lo[1]+1:continue
        ymin=max(top,int(hi[1])-h+1);ymax=min(int(lo[1]),bottom-h)
        if ymin>ymax:continue
        y=min(ymax,max(ymin,int(round(center-(h-1)/2))))
        p=_plan(record,[h,w],[x0,y],w,policy)
        require(min(p["context_margins_px"].values())>=policy["guard_px"],"Internal crop border failure")
        good.append(((abs(h-preferred),-h,abs(y+(h-1)/2-center),y),p))
    if good:return min(good,key=lambda q:q[0])[1]
    dp=max(debug,key=lambda q:q[0])[1]
    if lo is None or not nondegenerate:reason="registered_endpoints_unavailable"
    elif lo[0]<x0 or hi[0]>x1 or not any(lo[1]>=a and hi[1]<b for a,b in runs):reason="target_guard_outside_valid_mask"
    else:reason="insufficient_context_or_aspect"
    raise CropWithheld(reason,dp)

def crop_rectangle(array,plan):
    """Strict in-bounds array slice. Never synthesize padding."""
    a=np.asarray(array);h,w=plan["shape"];x,y=plan["start_xy"]
    require(a.ndim in (2,3) and min(h,w)>0 and x>=0 and y>=0 and x+w<=a.shape[1] and y+h<=a.shape[0],"Crop outside source raster")
    return a[y:y+h,x:x+w].copy()

def angle_frames(rec,row):
    """Preserve native pixel bearings and ground-plane bearings separately."""
    ca=conditional_angles(rec,row);native=dict(rec.get("native_angles") or {});ground=dict(rec.get("derived_angles") or {})
    t=np.asarray(rec["transform"]);inv=np.linalg.inv(t)
    for k,v in native.items():
        if v is not None and k in ground:
            require(abs((transform_angle(t,v)-ground[k]+180)%360-180)<1e-7,"Native/ground angular transform mismatch")
    if ca["M_star_conditional"] is not None:
        ground["M_star_conditional"]=ca["M_star_conditional"]
        native["M_star_conditional"]=transform_angle(inv,ca["M_star_conditional"])
    return ca,native,ground

def verify_quality_pixels(directory):
    """Verify accepted pixels, endpoint margins, full width and debug isolation."""
    directory=acq.filesystem_path(directory);manifest=verify_ground_manifest(directory)
    require(manifest["identity"]["policy"]==POLICY,"Unexpected strict crop policy")
    def check(z):
        if z["status"]!="candidate":
            require(z["flag_compact_vqa_geometry_eligible"] is False,"Withheld crop marked eligible")
            if z.get("debug_raster"):
                a=tifffile.imread(directory/z["debug_raster"]);m=tifffile.imread(directory/z["debug_mask"])
                require(list(a.shape)==z["debug_output_shape"] and m.shape==a.shape[:2] and np.all(m==1) and np.isfinite(a).all(),"Invalid debug crop")
            return "debug" if z.get("debug_raster") else "withheld"
        a,m=read_full(directory,z);h,w=m.shape
        require(z["flag_compact_vqa_geometry_eligible"] is True and np.all(m==1) and z["padding_fraction"]==0.0,"Invalid/artificial pixel in compact chip")
        require(w==z["crop_plan"]["source_valid_width_px"] and w<=h<=2*w,"Compact full-width/height ratio violated")
        lo,hi=endpoint_bounds(z["points"],POLICY["guard_px"])
        require(np.all(lo>=0) and np.all(hi<[w,h]),"Compact endpoint border violated")
        length=float(np.linalg.norm(np.asarray(z["points"]["head"])-z["points"]["tail"]))
        require(length>0 and math.isclose(length,z["target_length_px"],rel_tol=1e-12,abs_tol=1e-9) and math.isclose(length*z["gsd_m"],z["target_length_m"],rel_tol=1e-12,abs_tol=1e-9),"Compact target measurement mismatch")
        require(np.isfinite(a).all(),"Nonfinite compact raster")
        return "candidate"

    records = read_json(directory/"records.json")
    totals = Counter(progress(ordered_map(check, records), total=len(records), desc="Verify full-width valid-pixel crops"))
    count, debug = totals["candidate"], totals["debug"]
    s=read_json(directory/"summary.json")
    require(count==s["counts"].get("candidate",0) and debug==s["debug_saved_images"],"Strict crop verification population mismatch")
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
    root=acq.filesystem_root(Path(root));inputs=Path(inputs);source=acq.filesystem_path(source)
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
        out=[];counts=Counter();reasons=Counter();shapes=Counter();obs=set();visual_obs=set();debug_count=0
        def crop(rec):
            z=dict(rec);z["quality_candidate_only"]=True
            z["native_fallback_retained"]=True
            z["flag_compact_vqa_geometry_eligible"]=False
            z["full_footprint_padding_fraction"]=rec.get("padding_fraction")
            if rec["status"]=="candidate":
                a,m=read_full(source,rec)
                angles,native_angles,ground_angles=angle_frames(rec,rows[rec["observation_id"]])
                z.update(conditional_orientation=angles,native_slant_image_angles=native_angles,ground_plane_image_angles=ground_angles)
                try:plan=quality_plan(rec,m)
                except CropWithheld as exc:
                    z.update(status="withheld",reason=str(exc))
                    for k in ("raster","mask","derived_sha256","mask_sha256"):z.pop(k,None)
                    z["debug_source_full_raster"]=str((source/rec["raster"]).relative_to(root))
                    if exc.plan is not None:
                        dp=exc.plan;d,dm=crop_rectangle(a,dp),crop_rectangle(m,dp)
                        require(np.all(dm==1),"Debug crop contains invalid pixels")
                        name=digest({"image_id":rec["image_id"]});dr="rasters/"+name+"_debug.tif";mp="rasters/"+name+"_debug_mask.tif"
                        tifffile.imwrite(stage/dr,d,metadata={"axes":"YX" if d.ndim==2 else "YXS"},photometric="minisblack" if d.ndim==2 else None)
                        tifffile.imwrite(stage/mp,dm.astype(np.uint8),photometric="minisblack")
                        z.update(debug_raster=dr,debug_mask=mp,debug_sha256=sha256_file(stage/dr),debug_mask_sha256=sha256_file(stage/mp),debug_output_shape=list(d.shape),debug_crop_plan=dp)
                else:
                    c,mask=crop_rectangle(a,plan),crop_rectangle(m,plan)
                    require(mask.all() and plan["padding_fraction"]==0.0,"Invalid/artificial pixel in compact chip")
                    tifffile.imwrite(stage/z["raster"],c,metadata={"axes":"YX" if c.ndim==2 else "YXS"},photometric="minisblack" if c.ndim==2 else None)
                    tifffile.imwrite(stage/z["mask"],mask.astype(np.uint8),photometric="minisblack")
                    require(np.array_equal(tifffile.imread(stage/z["raster"]),c) and np.array_equal(tifffile.imread(stage/z["mask"]),mask),"Compact readback mismatch")
                    require(plan["shape"][1]==int(np.flatnonzero(m.any(axis=0))[-1]-np.flatnonzero(m.any(axis=0))[0]+1),"Full source width was not preserved")
                    # Prior M* preserved separately; no automatic new orientation eligibility.
                    z.update(full_footprint_sha256=rec["derived_sha256"],full_footprint_mask_sha256=rec["mask_sha256"],
                             crop_plan=plan,output_shape=list(c.shape),transform=plan["transform"],inverse=plan["inverse"],
                             points=plan["points"],padding_fraction=plan["padding_fraction"],crop_kind=plan["kind"],
                             quality_width_px=plan["shape"][1],quality_height_px=plan["shape"][0],quality_aspect_ratio=plan["aspect_ratio"],quality_height_width_ratio=plan["height_width_ratio"],
                             target_length_px=plan["target_length_px"],target_length_m=plan["target_length_m"],
                             flag_compact_vqa_geometry_eligible=True,conditional_orientation=angles,derived_sha256=sha256_file(stage/z["raster"]),mask_sha256=sha256_file(stage/z["mask"]))
            else:z["reason"]="source_withheld: "+str(rec.get("reason","unknown"))
            return z

        bar=progress(ordered_map(crop,records),total=len(records),desc="Mask-aware SLC chip candidates")
        for z in bar:
            if z["status"]=="candidate":
                shapes[z["crop_kind"]]+=1;obs.add(z["observation_id"])
                if z["representation"]=="Patch_Uint8":visual_obs.add(z["observation_id"])
            if z.get("debug_raster"):
                debug_count+=1
            out.append(z);counts[z["status"]]+=1
            if z["status"]=="withheld":reasons[z["reason"]]+=1
            bar.set_postfix(candidate=counts["candidate"],withheld=counts["withheld"],refresh=False)
        write_json(stage/"records.json",out)
        pd.DataFrame([{k:v for k,v in z.items() if not isinstance(v,(dict,list))} for z in out]).to_csv(stage/"review_index.csv",index=False)
        summary={"counts":dict(counts),"reasons":dict(reasons),"crop_kinds":dict(shapes),"policy":POLICY,
                 "observations_with_candidate":len(obs),"observations_with_uint8_candidate":len(visual_obs),
                 "source_images":len(records),"source_candidate_images":sum(z["status"]=="candidate" for z in records),
                 "native_fallback_retained":True,"candidate_only":True,"debug_saved_images":debug_count,"vqa_geometry_eligible_images":counts["candidate"]}
        write_json(stage/"summary.json",summary)
        write_json(stage/"manifest.json",{"schema":RASTER_SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "files":fingerprint_files(stage,"Fingerprint quality chips")})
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
    root=acq.filesystem_root(Path(root));inputs=Path(inputs)
    source,quality=map(acq.filesystem_path,(source,quality))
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
                "vqa_geometry_eligible":z["flag_compact_vqa_geometry_eligible"],"debug_saved":bool(z.get("debug_raster")),
                "source_valid_width_px":(z.get("crop_plan") or z.get("debug_crop_plan") or {}).get("source_valid_width_px"),
                "context_margins_px":str((z.get("crop_plan") or z.get("debug_crop_plan") or {}).get("context_margins_px")),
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
            d,native_angles,ground_angles=angle_frames(full[z["image_id"]],lookup[oid])
            directions.append({"observation_id":oid,"quality_status":z["status"],**d,**{"native_slant_"+k:v for k,v in native_angles.items()},**{"ground_plane_"+k:v for k,v in ground_angles.items()}})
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
            na=dict(z.get("native_slant_image_angles",rec["native_angles"]))
            if na.get("M_star_conditional") is not None:na["M_star"]=na["M_star_conditional"]
            display(axs[0,0],native,"(a) Native SLC pixel bearings (conditional)",rec["spacing_m"],pts,na,overlays=True)
            display(axs[0,1],a,"(b) Full footprint (10 m)",[rec["gsd_m"]]*2,mask=m)
            if z["status"]=="candidate":
                c,cm=read_full(quality,z);angles=dict(z["derived_angles"])
                ca=z["conditional_orientation"]["M_star_conditional"]
                if ca is not None:angles["M_star"]=ca
                display(axs[1,0],c,"(c) "+z["crop_kind"]+" candidate",[rec["gsd_m"]]*2,mask=cm)
                display(axs[1,1],c,"(d) Transformed annotations",[rec["gsd_m"]]*2,z["points"],angles,cm,True)
            else:
                if z.get("debug_raster"):
                    d=tifffile.imread(quality/z["debug_raster"]);dm=tifffile.imread(quality/z["debug_mask"])
                    display(axs[1,0],d,"(c) Debug crop — VQA excluded",[rec["gsd_m"]]*2,mask=dm)
                    display(axs[1,1],d,"(d) Debug annotations — "+z["reason"],[rec["gsd_m"]]*2,z["debug_crop_plan"]["points"],rec["derived_angles"],dm,True)
                else:
                    axs[1,0].axis("off");axs[1,0].text(.5,.5,"Derived chip withheld\n"+z["reason"],ha="center",va="center",transform=axs[1,0].transAxes)
                    display(axs[1,1],a,"(d) Full footprint annotations (review only)",[rec["gsd_m"]]*2,rec["points"],rec["derived_angles"],m,True)
            fig.suptitle(oid+"\n"+z["status"]+" | "+str(z.get("crop_kind",z.get("reason"))),fontsize=10)
            page=f"quality_comparison_{i:03d}.png";finish(fig,stage/page)
            index.append({"page":page,"observation_id":oid,"image_id":z["image_id"],"status":z["status"],"native_path":"dataset/"+z["source_path"],
                          "quality_raster":str((quality/z["raster"]).relative_to(root)) if z["status"]=="candidate" else None,
                          "debug_raster":str((quality/z["debug_raster"]).relative_to(root)) if z.get("debug_raster") else None})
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
    print("Quality SLC candidates:",acq.ordinary_path(quality),summary,flush=True)
    print("Quality scientific review:",acq.ordinary_path(review),rs,flush=True)
    return {"ground_plane_quality":(quality,summary),"ground_plane_quality_review":(review,rs)}
