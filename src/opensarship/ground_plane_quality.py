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

POLICY={"factor":4.0,"basis":"dominant","max_padding_fraction":0.10,"max_aspect_ratio":2.0,
        "min_target_length_px":3.0,"min_chip_dimension_px":6,"guard_px":1}
VERSION="v0.2.0"
REPORT_SCHEMA="opensarship-ground-plane-quality-review-v1"

class CropWithheld(ValueError):
    """Expected scientific exclusion; IO and integrity exceptions must propagate."""

def _rect_plan(record, shape, start, mask, original, policy, kind):
    h,w=map(int,shape); x,y=map(int,start)
    H,W=mask.shape
    if min(h,w)<policy["min_chip_dimension_px"] or max(h,w)/min(h,w)>policy["max_aspect_ratio"]:
        raise CropWithheld("insufficient_context_or_aspect")
    # Candidate can extend beyond the original raster, but only within the permitted mask loss.
    dst=np.zeros((h,w),dtype=bool)
    x0,x1=max(0,x),min(W,x+w);y0,y1=max(0,y),min(H,y+h)
    if x1>x0 and y1>y0:dst[y0-y:y1-y,x0-x:x1-x]=mask[y0:y1,x0:x1]
    padding=float(1-dst.mean())
    if padding>policy["max_padding_fraction"]+1e-12:raise CropWithheld("excess_padding")
    p={k:(np.asarray(v,float)-[x,y]).tolist() for k,v in record["points"].items()}
    endpoints=np.asarray([p["head"],p["tail"],p["center"]],float)
    # Conservative rectangular guard around both endpoints and annotated center.
    g=policy["guard_px"]
    lo=np.floor(endpoints.min(axis=0)).astype(int)-g
    hi=np.ceil(endpoints.max(axis=0)).astype(int)+g
    if np.any(lo<0) or np.any(hi>=[w,h]) or not dst[lo[1]:hi[1]+1,lo[0]:hi[0]+1].all():
        raise CropWithheld("target_guard_outside_valid_mask")
    shift=np.eye(3);shift[:2,2]=[-x,-y]
    t=shift@np.asarray(record["transform"],float)
    return {"kind":kind,"shape":[h,w],"start_xy":[x,y],"transform":t.tolist(),
            "inverse":np.linalg.inv(t).tolist(),"points":p,"padding_fraction":padding,
            "target_length_px":original["target_length_px"],"target_length_m":original["target_length_m"],
            "requested_square_side":original["side"],"aspect_ratio":max(h,w)/min(h,w),
            "guard_px":g,"policy":dict(policy)}

def quality_plan(record,mask,policy=POLICY):
    """Try original square, then centered valid rectangle, with no further interpolation."""
    mask=np.asarray(mask)
    require(mask.ndim==2 and list(mask.shape)==record["output_shape"][:2] and np.isin(mask,[0,1]).all(),"Invalid source mask")
    mask=mask.astype(bool)
    try:orig=chip_plan(record,policy["factor"],policy["basis"],policy["guard_px"])
    except ValueError as exc:raise CropWithheld("registered_endpoints_unavailable") from exc
    if orig["target_length_px"]<policy["min_target_length_px"]:raise CropWithheld("target_undersampled")
    try:return _rect_plan(record,[orig["side"]]*2,[orig["start"]]*2,mask,orig,policy,"square")
    except CropWithheld as exc:square_reason=str(exc)
    if not mask.any():raise CropWithheld("no_valid_source_pixels")
    ys,xs=np.where(mask);H,W=mask.shape
    cx,cy=map(float,record["points"]["center"])
    # Largest centered footprint bounded by available source and requested context.
    def centered_size(c,lo,hi,total):
        n=min(orig["side"],math.floor(2*min(c-lo,hi-c)+1+1e-9))
        if n%2!=total%2:n-=1
        return n
    w=centered_size(cx,int(xs.min()),int(xs.max()),W)
    h=centered_size(cy,int(ys.min()),int(ys.max()),H)
    if min(w,h)<policy["min_chip_dimension_px"]:raise CropWithheld("insufficient_context_or_aspect")
    if h>policy["max_aspect_ratio"]*w:
        h=int(policy["max_aspect_ratio"]*w);h-=int(h%2!=H%2)
    if w>policy["max_aspect_ratio"]*h:
        w=int(policy["max_aspect_ratio"]*h);w-=int(w%2!=W%2)
    plan=_rect_plan(record,[h,w],[(W-w)//2,(H-h)//2],mask,orig,policy,"rectangle" if h!=w else "reduced_square")
    plan["original_square_rejection"]=square_reason
    return plan

def crop_rectangle(array,plan):
    a=np.asarray(array);h,w=plan["shape"];x,y=plan["start_xy"]
    out=np.zeros((h,w)+a.shape[2:],dtype=a.dtype)
    x0,x1=max(0,x),min(a.shape[1],x+w);y0,y1=max(0,y),min(a.shape[0],y+h)
    if x1>x0 and y1>y0:out[y0-y:y1-y,x0-x:x1-x]=a[y0:y1,x0:x1]
    return out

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
        verify_ground_manifest(dest);return dest,read_json(dest/"summary.json")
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
                    require(abs((1-float(mask.mean()))-plan["padding_fraction"])<1e-12,"Actual mask differs from plan")
                    tifffile.imwrite(stage/z["raster"],c,metadata={"axes":"YX" if c.ndim==2 else "YXS"},photometric="minisblack" if c.ndim==2 else None)
                    tifffile.imwrite(stage/z["mask"],mask.astype(np.uint8),photometric="minisblack")
                    require(np.array_equal(tifffile.imread(stage/z["raster"]),c) and np.array_equal(tifffile.imread(stage/z["mask"]),mask),"Compact readback mismatch")
                    angles=conditional_angles(rec,rows[rec["observation_id"]])
                    # Prior M* preserved separately; no automatic new orientation eligibility.
                    z.update(full_footprint_sha256=rec["derived_sha256"],full_footprint_mask_sha256=rec["mask_sha256"],
                             crop_plan=plan,output_shape=list(c.shape),transform=plan["transform"],inverse=plan["inverse"],
                             points=plan["points"],padding_fraction=plan["padding_fraction"],crop_kind=plan["kind"],
                             quality_width_px=plan["shape"][1],quality_height_px=plan["shape"][0],quality_aspect_ratio=plan["aspect_ratio"],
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
        verify_ground_manifest(stage);acq.publish_directory(stage,dest)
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
                "width_px":z.get("quality_width_px"),"height_px":z.get("quality_height_px"),"aspect_ratio":z.get("quality_aspect_ratio")})
        df=pd.DataFrame(data);df.to_csv(stage/"quality_observations.csv",index=False)
        accepted=df.loc[df.status.eq("candidate")]
        f,ax=figure(stage,(2,2),(13,9))
        df.reason.value_counts().plot.barh(ax=ax[0,0]);ax[0,0].set(title="One native uint8 per observation",xlabel="Observations")
        ax[0,1].hist([df.old_padding.dropna()*100,accepted.padding.dropna()*100],bins=np.linspace(0,100,21),label=["Old squares (all)","New candidates"]);ax[0,1].legend();ax[0,1].set(xlabel="Padding (%)",ylabel="Observations")
        for status,g in df.groupby("status"):ax[1,0].hist(g.target_length_px.dropna(),bins=np.arange(0,55,2),alpha=.6,label=status)
        ax[1,0].legend();ax[1,0].set(xlabel="Target endpoint length (10 m pixels)",ylabel="Observations")
        ax[1,1].scatter(accepted.width_px,accepted.height_px,s=5,alpha=.3);ax[1,1].set(xlabel="Width (px)",ylabel="Height (px)",title="Candidate dimensions")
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
