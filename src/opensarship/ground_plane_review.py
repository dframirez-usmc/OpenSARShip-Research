"""Read-only corpus analysis and actual raster comparisons; optional compact candidate product."""
import math
import tempfile
from collections import Counter,defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
import tifffile
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from . import acquisition as acq, image_geometry as geo
from .ground_plane_chips import chip_plan,crop_array,angular_distance,axial_distance
from .ground_plane_product import decode,PRODUCT_SCHEMA
from .ground_plane_manifest import verify_ground_manifest
from .ground_plane import transform_points,transform_angle
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .runtime import progress
from .split_exports import read_partition,plain,digest,read_json,write_json,require,verify_manifest
from .vqa import resolve_image_path
from .unsplit_geometry_report import build_unsplit_geometry
from .orientation_enhancements import POLICY as ORIENTATION_POLICY

SCHEMA="opensarship-ground-plane-review-v1"

def take_key(scene):
    p=parse_sentinel1_product(scene)
    if not p.get("scene_parse_success"): return None
    return tuple(p[k] for k in ("satellite","absolute_orbit","data_take_id","acquisition_mode"))

def valid_identity(row,k):
    identity=(row.get("reconstruction_record") or {}).get("identity",{})
    v=identity.get(k,row.get(k))
    if v is None: return None
    try:
        v=float(v)
        return str(int(v)) if math.isfinite(v) and v>0 and v==int(v) else None
    except (ValueError,TypeError,OverflowError): return None

def time_delta(a,b):
    a=pd.to_datetime(a,utc=True,errors="coerce");b=pd.to_datetime(b,utc=True,errors="coerce")
    return None if pd.isna(a) or pd.isna(b) else abs((a-b).total_seconds())

def pairing(rows):
    """Candidate same-take identity matches, not independent ground truth or donor approval."""
    groups=defaultdict(list); scenes={}
    for row in rows:
        key=take_key(row["scene_id"])
        if key is None: continue
        scenes[row["scene_id"]]=parse_sentinel1_product(row["scene_id"])
        if row["product_type"]=="GRD":
            for k in ("identity_mmsi","identity_imo"):
                v=valid_identity(row,k)
                if v is not None: groups[(key,k,v)].append(row)
    matches=[]
    for s in rows:
        if s["product_type"]!="SLC": continue
        key=take_key(s["scene_id"])
        if key is None: continue
        candidates={}
        for k in ("identity_mmsi","identity_imo"):
            v=valid_identity(s,k)
            if v is not None:
                for g in groups[(key,k,v)]: candidates[g["observation_id"]]=g
        for g in candidates.values():
            keys=("identity_mmsi","identity_imo")
            same=[k for k in keys if valid_identity(s,k) is not None and valid_identity(s,k)==valid_identity(g,k)]
            conflict=any(valid_identity(s,k) is not None and valid_identity(g,k) is not None and valid_identity(s,k)!=valid_identity(g,k) for k in keys)
            sp,gp=scenes[s["scene_id"]],scenes[g["scene_id"]]
            start=max(pd.to_datetime(sp["start_time"]),pd.to_datetime(gp["start_time"]))
            stop=min(pd.to_datetime(sp["stop_time"]),pd.to_datetime(gp["stop_time"]))
            overlap=(stop-start).total_seconds()
            coords=[geo.number(row.get(k)) for row in (s,g) for k in ("sar_latitude","sar_longitude")]
            sep=float(np.linalg.norm(geo.ecef(*coords[:2])-geo.ecef(*coords[2:]))) if all(v is not None for v in coords) else None
            sr,gr=(row.get("orientation_record") or {} for row in (s,g))
            # Identical AIS source messages are not independent observations.
            ais_dt=time_delta(s.get("ais_datetime_utc"),g.get("ais_datetime_utc"))
            msg_s,msg_g=s.get("ais_message_id"),g.get("ais_message_id")
            identity_conflict=any((row.get("reconstruction_record") or {}).get("identity",{}).get("flag_identity_conflict") is True for row in (s,g))
            matches.append({"slc_observation_id":s["observation_id"],"grd_observation_id":g["observation_id"],
                "slc_scene":s["scene_id"],"grd_scene":g["scene_id"],"take":"|".join(key),"identity_evidence":"+".join(same),
                "identity_conflict":bool(conflict or identity_conflict),"scene_overlap_seconds":overlap,"center_chord_distance_m":sep,
                "sar_time_difference_sec":time_delta(s.get("sar_datetime_utc"),g.get("sar_datetime_utc")),"ais_time_difference_sec":ais_dt,
                "same_ais_message_id":msg_s==msg_g if msg_s is not None and msg_g is not None else None,
                "slc_H":sr.get("ais_true_heading_deg"),"grd_H":gr.get("ais_true_heading_deg"),"slc_C":sr.get("ais_course_over_ground_deg"),"grd_C":gr.get("ais_course_over_ground_deg"),
                "heading_difference_deg":angular_distance(sr.get("ais_true_heading_deg"),gr.get("ais_true_heading_deg")),
                "course_difference_deg":angular_distance(sr.get("ais_course_over_ground_deg"),gr.get("ais_course_over_ground_deg")),
                "grd_H_eligible":gr.get("flag_heading_eligible") is True,"grd_C_eligible":gr.get("flag_course_eligible") is True,
                "near_simultaneous_candidate":bool(not conflict and not identity_conflict and overlap>0 and sep is not None and sep<=500),
                "donor_status":"review_only_no_copy"})
    return sorted(matches,key=lambda z:(z["slc_observation_id"],z["grd_observation_id"]))

def native_stats(row,im):
    c=im["characterization"];h,w=c["image_height_px"],c["image_width_px"]
    if not all(geo.number(row.get(k)) is not None for k in ("sar_head_x","sar_head_y","sar_tail_x","sar_tail_y")): return None
    d=np.array([float(row["sar_head_x"])-float(row["sar_tail_x"]),float(row["sar_head_y"])-float(row["sar_tail_y"])],float)
    n=float(np.linalg.norm(d))
    if n<=0:return None
    s=geo.sampling(row)
    if s is None:return None
    # geo.sampling returns local flat-sea ground spacings for SLC.
    length=float(np.linalg.norm(d*np.asarray(s)))
    if length<=0:return None
    expected=4*float(np.max(np.abs(d)))+1
    return {"observation_id":row["observation_id"],"scene_id":row["scene_id"],"product_type":row["product_type"],
        "dataset":row.get("dataset"),"native_width":w,"native_height":h,"target_length_native_px":n,
        "target_dominant_native_px":float(np.max(np.abs(d))),"inferred_native_side":expected,
        "exact_native_rule":bool(w==h and abs(w-expected)<1e-6),"endpoint_ground_length_m":length,
        "manual_length_m":geo.number(row.get("sar_manual_length_m")),"manual_apparent_m_per_native_px":geo.number(row.get("sar_manual_length_m"))/n if geo.number(row.get("sar_manual_length_m")) is not None else None,"ais_length_m":geo.number(row.get("ais_length_m")),
        "mt_length_m":geo.number(row.get("mt_length_overall_m")),"native_ground_range_m":float(s[0]),"native_azimuth_m":float(s[1]),
        "range_context_ratio":w*float(s[0])/length,"azimuth_context_ratio":h*float(s[1])/length}

def conditional_angles(rec,row):
    """Separate candidate M* from the previously adjudicated native label; no eligibility write."""
    d=dict(rec.get("derived_angles") or {})
    h,c,m=d.get("H"),d.get("C"),d.get("M")
    o=row.get("orientation_record") or {}
    speed=geo.number(row.get("ais_speed_over_ground_knots"))
    hc=angular_distance(o.get("ais_true_heading_deg"),o.get("ais_course_over_ground_deg"))
    hm,cm=axial_distance(h,m),axial_distance(c,m)
    proposed=None;reason="unavailable"
    if h is not None and m is not None:
        if hm<=ORIENTATION_POLICY["manual_tolerance_deg"]:
            proposed=m if angular_distance(h,m)<=90 else (m+180)%360
            reason="conditional_heading_manual"
        else: reason="conditional_manual_conflict"
    elif c is not None and m is not None and speed is not None and speed>=ORIENTATION_POLICY["course_support_min_knots"] and cm<=ORIENTATION_POLICY["manual_tolerance_deg"]:
        proposed=m if angular_distance(c,m)<=90 else (m+180)%360
        reason="conditional_course_manual"
    suspect=bool(speed is not None and speed>=2.5 and hc is not None and hc>45 and cm is not None and cm<=15)
    return {"H":h,"C":c,"M":m,"M_star_prior":d.get("M_star"),"M_star_conditional":proposed,
            "M_star_basis":reason,"H_M_axial_deg":hm,"C_M_axial_deg":cm,"true_H_C_deg":hc,"speed_knots":speed,
            "conditional_heading_conflict":suspect,"candidate_only":True}

def read_full(directory,rec):
    a=tifffile.imread(directory/rec["raster"]);m=tifffile.imread(directory/rec["mask"])
    require(list(a.shape)==rec["output_shape"] and m.shape==a.shape[:2] and np.isin(m,[0,1]).all(),"Full raster shape or mask mismatch")
    return a,m

def actual_crop(directory,rec,plan):
    a,m=read_full(directory,rec)
    c,mask=crop_array(a,plan),crop_array(m,plan)
    # Floating point boundary classification can differ by one column; the physical mask is authoritative.
    require(mask.any(),"Compact crop has no valid samples")
    for k in ("head","tail"):
        p=np.rint(plan["points"][k]).astype(int)
        require(np.all(p>=0) and np.all(p<plan["side"]) and bool(mask[p[1],p[0]]),"Registered endpoint outside actual valid mask")
    return c,mask

def publish_chips(root,source,records,plans,factor,basis):
    identity={"schema":PRODUCT_SCHEMA,"source_manifest_sha256":sha256_file(source/"manifest.json"),
              "generator_sha256":sha256_file(Path(__file__)),"crop_math_sha256":sha256_file(Path(__file__).with_name("ground_plane_chips.py")),
              "factor":factor,"basis":basis,"tifffile":tifffile.__version__}
    parent=root/"enhancements/imagery/slc_ground_plane_chipped/v0.1.0";parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():verify_ground_manifest(dest);return dest
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir();(stage/"rasters").mkdir()
        out=[];counts=Counter()
        for rec in progress(records,desc="Compact SLC image crops"):
            z=dict(rec);plan=plans.get(rec["image_id"])
            if rec["status"]=="candidate":
                try:
                    if plan is None:raise ValueError("Registered compact crop unavailable")
                    a,m=actual_crop(source,rec,plan)
                except ValueError as exc:
                    for k in ("raster","mask","derived_sha256","mask_sha256"):z.pop(k,None)
                    z.update(status="withheld",reason=str(exc))
                else:
                    tifffile.imwrite(stage/z["raster"],a,metadata={"axes":"YX" if a.ndim==2 else "YXS"},photometric="minisblack")
                    tifffile.imwrite(stage/z["mask"],m.astype(np.uint8),photometric="minisblack")
                    require(np.array_equal(tifffile.imread(stage/z["raster"]),a) and np.array_equal(tifffile.imread(stage/z["mask"]),m),"Compact raster readback mismatch")
                    z.update(full_footprint_sha256=rec["derived_sha256"],full_footprint_mask_sha256=rec["mask_sha256"],
                             crop_plan=plan,output_shape=list(a.shape),transform=plan["transform"],inverse=plan["inverse"],points=plan["points"],
                             padding_fraction=float(1-m.mean()),derived_sha256=sha256_file(stage/z["raster"]),mask_sha256=sha256_file(stage/z["mask"]))
            out.append(z);counts[z["status"]]+=1
        write_json(stage/"records.json",out)
        pd.DataFrame([{k:v for k,v in z.items() if not isinstance(v,(dict,list))} for z in out]).to_csv(stage/"review_index.csv",index=False)
        write_json(stage/"summary.json",{"counts":dict(counts),"reasons":dict(Counter(z.get("reason","candidate") for z in out)),"factor":factor,"basis":basis})
        write_json(stage/"manifest.json",{"schema":PRODUCT_SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":{p.relative_to(stage).as_posix():sha256_file(p) for p in progress(sorted(p for p in stage.rglob("*") if p.is_file()),desc="Fingerprint compact chips")}})
        verify_ground_manifest(stage);acq.publish_directory(stage,dest)
    verify_ground_manifest(dest);return dest

def figure(path,axes=(1,1),size=(10,6)):
    fig=Figure(figsize=size,layout="constrained");FigureCanvasAgg(fig)
    return fig,fig.subplots(*axes,squeeze=False)

def finish(fig,path):
    fig.savefig(path,dpi=160);fig.clear()

def display(ax,a,title,spacing,points=None,angles=None,mask=None,overlays=False):
    # Patch_Uint8 is a stored visual representation. Common 0-255 display avoids independent contrast stretch.
    a=np.asarray(a);require(a.ndim==2,"Single-channel review representation required")
    h,w=a.shape
    img=np.ma.masked_where(mask==0,a) if mask is not None else a
    ax.imshow(img,cmap="gray",vmin=0,vmax=255,origin="upper",interpolation="nearest")
    ax.set(title=title,xlim=(-.5,w-.5),ylim=(h-.5,-.5),xlabel=f"{w} px | {spacing[0]:.2f} m/px",ylabel=f"{h} px | {spacing[1]:.2f} m/px")
    if not overlays:return
    p=points or {};x,y=p.get("center",[(w-1)/2,(h-1)/2])
    for v in np.arange(x, w,100/spacing[0]):ax.axvline(v,color="white",alpha=.45,ls=":",lw=.7)
    for v in np.arange(x-100/spacing[0],-.5,-100/spacing[0]):ax.axvline(v,color="white",alpha=.45,ls=":",lw=.7)
    for v in np.arange(y,h,100/spacing[1]):ax.axhline(v,color="white",alpha=.45,ls=":",lw=.7)
    for v in np.arange(y-100/spacing[1],-.5,-100/spacing[1]):ax.axhline(v,color="white",alpha=.45,ls=":",lw=.7)
    ax.plot(x,y,"w+",ms=7)
    if "head" in p and "tail" in p:
        q=np.array([p["head"],p["tail"]]);ax.plot(q[:,0],q[:,1],"m:o",ms=4)
    for k,color,f in (("north","cyan",.42),("H","lime",.37),("C","orange",.32),("M","magenta",.27),("M_star","yellow",.23)):
        angle=(angles or {}).get(k)
        if angle is None:continue
        b=math.radians(angle);length=f*min(w,h);dx,dy=length*math.sin(b),-length*math.cos(b)
        ax.annotate("",xy=(x+dx,y+dy),xytext=(x,y),arrowprops={"arrowstyle":"->","color":color,"lw":1.5,"linestyle":"--"})
        replaced=k=="M" and (angles or {}).get("M_star") is not None and angular_distance(angle,angles["M_star"])>90
        label="M (held)" if replaced else "M* (candidate)" if k=="M_star" else ("N" if k=="north" else k)+" (candidate)"
        ax.text(x+dx,y+dy,label,color=color,fontsize=7)

def population_figures(stage,native,df):
    fig,axes=figure(stage,(2,2),(13,9))
    for typ,g in native.groupby("product_type"):
        axes[0,0].scatter(g.target_dominant_native_px,g.native_width,s=4,alpha=.3,label=typ)
        axes[0,1].scatter(g.manual_length_m,g.endpoint_ground_length_m,s=4,alpha=.3,label=typ)
        axes[1,0].scatter(g.endpoint_ground_length_m,g.native_width,s=4,alpha=.3,label=typ)
        axes[1,1].scatter(g.endpoint_ground_length_m,g.range_context_ratio,s=4,alpha=.3,label=typ)
    for ax,x,y in zip(axes.flat,("Dominant manual displacement (native px)","XML manual length (m)","Projected endpoint length (m)","Projected endpoint length (m)"),("Native chip side (px)","Projected endpoint length (m)","Native chip side (px)","Range footprint / length")):
        ax.set(xlabel=x,ylabel=y);ax.legend()
    finish(fig,stage/"native_chipping_rule.png")
    fig,axes=figure(stage,(2,2),(13,9))
    axes[0,0].scatter(df.incidence_deg,df.ground_range_m,s=4,alpha=.3);axes[0,0].set(xlabel="Incidence angle (degrees)",ylabel="Projected ground range (m)")
    axes[0,1].scatter(df.target_length_m,df.compact_side,s=4,alpha=.3);axes[0,1].set(xlabel="Projected endpoint length (m)",ylabel="Compact chip side (pixels)")
    axes[1,0].hist([df.full_padding.dropna()*100,df.compact_padding.dropna()*100],bins=np.linspace(0,100,21),label=["Full footprint","Compact"]);axes[1,0].set(xlabel="Padding (%)",ylabel="Observations");axes[1,0].legend()
    axes[1,1].scatter(df.full_side,df.compact_side,s=4,alpha=.3);axes[1,1].set(xlabel="Full square side (px)",ylabel="Compact square side (px)")
    finish(fig,stage/"ground_plane_sampling_and_crops.png")
    fig,axes=figure(stage,(1,2),(13,5))
    axes[0,0].scatter(df.target_length_m,df.target_error_px,s=4,alpha=.3);axes[0,0].set(xlabel="Projected target length (m)",ylabel="Held-out native position residual (px)")
    axes[0,1].scatter(df.target_length_m,df.position_error_upper_m/df.target_length_m*100,s=4,alpha=.3);axes[0,1].set(xlabel="Projected target length (m)",ylabel="Upper-bound position residual / target length (%)")
    finish(fig,stage/"position_error_relative_to_target.png")

def build(root,inputs,source,*,factor=4.,basis="dominant",samples=20,build_chips=False):
    root=Path(root).resolve();source=Path(source).resolve();inputs=Path(inputs).resolve()
    manifest=verify_ground_manifest(source)
    require(manifest["identity"]["input_manifest"]==sha256_file(inputs/"manifest.json"),"Ground-plane source does not match exact unsplit input")
    geometry=build_unsplit_geometry(root,inputs)
    require(manifest["identity"]["geometry_manifest"]==sha256_file(geometry/"manifest.json"),"Ground-plane geometry lineage differs")
    frame,_=read_partition(inputs,"all")
    rows=[plain(r) for r in frame.to_dict("records")];lookup={r["observation_id"]:r for r in rows}
    records=read_json(source/"records.json");byid={r["image_id"]:r for r in records}
    catalog={im["image_id"]:(r,im) for r in rows for im in r["image_records"]}
    require(set(byid)<=set(catalog),"Ground-plane source images not in verified input")
    plans={};errors={};analyses=[];native=[];directions=[]
    for row in progress(rows,desc="Native chipping and geometry measurements"):
        choices=[im for im in row["image_records"] if im["benchmark"]["image_representation"]=="Patch" and (im.get("crop_registration") or {}).get("crop_status")=="offset_candidate"]
        if choices:
            n=native_stats(row,choices[0])
            if n is not None:native.append(n)
    for rec in progress(records,desc="Compute target-proportional crop plans"):
        if rec["status"]!="candidate":continue
        row=lookup[rec["observation_id"]]
        try:plan=chip_plan(rec,factor,basis)
        except ValueError as exc:errors[rec["image_id"]]=str(exc);continue
        plans[rec["image_id"]]=plan
        a=conditional_angles(rec,row)
        if rec["representation"]=="Patch":
            directions.append({"observation_id":rec["observation_id"],"geometry_status":rec["geometry_status"],**a})
            e=rec.get("target_error_px");upper=e*max(rec["spacing_m"]) if e is not None else None
            analyses.append({"observation_id":rec["observation_id"],"scene_id":rec["scene_id"],"image_id":rec["image_id"],
                "full_side":rec["output_shape"][0],"compact_side":plan["side"],"native_side":rec["native_shape"][0],"target_length_m":plan["target_length_m"],
                "full_padding":rec["padding_fraction"],"compact_padding":plan["padding_fraction"],"ground_range_m":rec["spacing_m"][0],
                "azimuth_m":rec["spacing_m"][1],"gsd_m":rec["gsd_m"],"incidence_deg":rec["incidence_deg"],"target_error_px":e,
                "position_error_upper_m":upper,"endpoint_margin_px":plan["endpoint_margin_px"],"geometry_status":rec["geometry_status"],"direction":rec["direction"]})
    pairs=pairing(rows)
    identity={"schema":SCHEMA,"source_manifest_sha256":sha256_file(source/"manifest.json"),"input_manifest_sha256":sha256_file(inputs/"manifest.json"),
              "geometry_manifest_sha256":sha256_file(geometry/"manifest.json"),"generator_sha256":sha256_file(Path(__file__)),
              "crop_math_sha256":sha256_file(Path(__file__).with_name("ground_plane_chips.py")),"factor":factor,"basis":basis,"samples":samples}
    parent=root/"reports/ground_plane_review/v0.1.0";parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            ndf=pd.DataFrame(native);df=pd.DataFrame(analyses);adf=pd.DataFrame(directions)
            ndf.to_csv(stage/"native_chipping.csv",index=False);df.to_csv(stage/"compact_crop_observations.csv",index=False)
            adf.to_csv(stage/"conditional_directions.csv",index=False);pd.DataFrame(pairs).to_csv(stage/"same_take_pairs.csv",index=False)
            write_json(stage/"crop_plan_failures.json",errors)
            adf.loc[adf.conditional_heading_conflict].to_csv(stage/"conditional_heading_conflicts.csv",index=False)
            population_figures(stage,ndf,df)
            g=pd.read_parquet(geometry/"geometry_candidates.parquet");sweep=[]
            for typ,sub in g.groupby("product_type"):
                for pos in (3,4,5,7):
                    for local in (1,2,5):
                        for corner in (2,6,15):
                            ok=sub.target_error_px.notna()&sub.inner_outer_direction_error_deg.notna()&sub.corner_direction_error_deg.notna()
                            angular=ok&sub.inner_outer_direction_error_deg.le(local)&sub.corner_direction_error_deg.le(corner)
                            sweep.append({"product_type":typ,"position_px":pos,"local_deg":local,"corner_deg":corner,"observations":len(sub),
                                          "assessable_all_three":int(ok.sum()),"angular_pass_measured":int(angular.sum()),
                                          "position_and_angular_pass_measured":int((angular&sub.target_error_px.le(pos)).sum())})
            sw=pd.DataFrame(sweep);sw.to_csv(stage/"threshold_sensitivity.csv",index=False)
            f,axs=figure(stage,(1,2),(13,5))
            for ax,(typ,sub) in zip(axs.flat,sw.groupby("product_type")):
                for (loc,cor),z in sub.groupby(["local_deg","corner_deg"]):
                    if (loc,cor) in ((5,15),(2,6),(1,6),(2,2)):ax.plot(z.position_px,z.position_and_angular_pass_measured,marker="o",label=f"local {loc}°, corner {cor}°")
                ax.set(title=typ,xlabel="Position residual threshold (native px)",ylabel="Measured cases passing all three");ax.legend()
            finish(f,stage/"threshold_sensitivity.png")
            f,axs=figure(stage,(1,2),(13,5))
            for ax,field in zip(axs.flat,("inner_outer_direction_error_deg","corner_direction_error_deg")):
                for typ,sub in g.groupby("product_type"):
                    vals=np.sort(pd.to_numeric(sub[field],errors="coerce").dropna().to_numpy())
                    if len(vals):ax.step(vals,np.arange(1,len(vals)+1)/len(vals)*100,label=f"{typ}: n={len(vals)}")
                ax.set(xlabel=field+" (degrees)",ylabel="Cumulative measured %");ax.legend()
            finish(f,stage/"angular_gate_cdf.png")
            f,axs=figure(stage,(1,2),(13,5))
            for ax,field in zip(axs.flat,("H_M_axial_deg","C_M_axial_deg")):
                v=adf.dropna(subset=[field,"true_H_C_deg"]);v=v.loc[v.speed_knots.ge(2.5)]
                if len(v):ax.hexbin(v[field],v.true_H_C_deg,gridsize=30,mincnt=1,bins="log",extent=(0,90,0,180))
                ax.set(xlim=(0,90),ylim=(0,180),xlabel=field,ylabel="True H-C (degrees)",title=f"SLC moving candidates n={len(v)}")
            finish(f,stage/"conditional_angle_relationships.png")
            f,axs=figure(stage,(1,2),(13,5))
            count=pd.DataFrame(records).groupby(["representation","status"]).size().unstack(fill_value=0)
            count.plot.bar(ax=axs[0,0],stacked=True,rot=20);axs[0,0].set(ylabel="Images",title="Full-footprint processing coverage")
            axs[0,1].hist(df.gsd_m,bins=10);axs[0,1].set(xlabel="Target GSD (m)",ylabel="Observations",title="GRD-derived sampling")
            finish(f,stage/"transformation_coverage_and_gsd.png")
            # One uint8 representation per observation; deterministic extremes and seeded random.
            pool=defaultdict(list)
            for rec in records:
                if rec["representation"]=="Patch_Uint8" and rec["image_id"] in plans:pool[rec["observation_id"]].append(rec)
            reps={k:sorted(v,key=lambda z:z["image_id"])[0] for k,v in pool.items()}
            selected={}
            def add(z,reason):
                if z["observation_id"] not in selected and len(selected)<samples:selected[z["observation_id"]]=(z,reason)
            special="S1A_IW_SLC__1SDH_20141102T174053_20141102T174113_003106_003902_C1A4_x46746_y3641"
            if special in reps:add(next((z for z in pool[special] if z["image_id"]=="image|cb97fd5f03027995250c9474a294b733045060a2e01c01768f8ee86f6da4e664"),reps[special]),"historical sample 0153")
            for name,ascending in (("full_padding",False),("compact_padding",False),("target_length_m",True),("target_length_m",False),("target_error_px",False)):
                for oid in df.sort_values(name,ascending=ascending).observation_id.head(3):
                    if oid in reps:add(reps[oid],name+(" minimum" if ascending else " maximum"))
            for oid in adf.loc[adf.conditional_heading_conflict,"observation_id"].head(4):
                if oid in reps:add(reps[oid],"conditional heading conflict")
            for oid in sorted(reps,key=lambda x:digest({"seed":17,"observation":x})):
                add(reps[oid],"deterministic random")
                if len(selected)>=samples:break
            index=[];fail=[]
            for i,(rec,reason) in enumerate(progress(selected.values(),desc="Actual native/compact review pages"),1):
                row=lookup[rec["observation_id"]];plan=plans[rec["image_id"]]
                try:
                    path=resolve_image_path(rec["source_path"],root/"dataset");require(sha256_file(path)==rec["source_sha256"],"Native source hash differs")
                    a=decode(path.read_bytes(),rec["representation"]);c,m=actual_crop(source,rec,plan)
                    full_points=rec["points"];inv=np.array(rec["inverse"]);native_points={k:transform_points(inv,p).tolist() for k,p in full_points.items()}
                    angles=dict(rec["native_angles"]);dangles=dict(rec["derived_angles"]);ca=conditional_angles(rec,row);dangles["M_star"]=ca["M_star_conditional"] if ca["M_star_conditional"] is not None else dangles.get("M_star")
                    if dangles.get("M_star") is not None:angles["M_star"]=transform_angle(inv,dangles["M_star"])
                    fig,axes=figure(stage,(2,2),(12,11))
                    display(axes[0,0],a,"(a) Native SLC",rec["spacing_m"])
                    display(axes[0,1],a,"(b) Native annotations (conditional)",rec["spacing_m"],native_points,angles,overlays=True)
                    display(axes[1,0],c,"(c) Actual compact TIFF",[rec["gsd_m"]]*2,mask=m)
                    display(axes[1,1],c,"(d) Transformed annotations (conditional)",[rec["gsd_m"]]*2,plan["points"],dangles,m,True)
                    fig.suptitle(f"{reason} | target {plan['target_length_m']:.1f} m | padding {100*(1-m.mean()):.1f}% | {rec['geometry_status']}\n{rec['observation_id']}",fontsize=10)
                    name=f"comparison_{i:03d}";finish(fig,stage/(name+".png"))
                    full,fmask=read_full(source,rec)
                    f2,axs=figure(stage,(1,3),(15,6))
                    display(axs[0,0],a,"Native SLC",rec["spacing_m"])
                    display(axs[0,1],full,"Actual full-footprint square",[rec["gsd_m"]]*2,mask=fmask)
                    display(axs[0,2],c,"Actual proportional square",[rec["gsd_m"]]*2,mask=m)
                    f2.suptitle("Full versus compact actual raster; no contrast renormalization")
                    finish(f2,stage/(name+"_footprint.png"))
                    tifffile.imwrite(stage/(name+"_compact.tif"),c,photometric="minisblack");tifffile.imwrite(stage/(name+"_mask.tif"),m.astype(np.uint8),photometric="minisblack")
                    index.append({"page":name+".png","compact_tiff":name+"_compact.tif","compact_mask":name+"_mask.tif","selection":reason,"observation_id":rec["observation_id"],"image_id":rec["image_id"],"native_path":"dataset/"+rec["source_path"],"full_raster_path":str((source/rec["raster"]).relative_to(root)),"full_mask_path":str((source/rec["mask"]).relative_to(root)),"actual_compact_padding":float(1-m.mean())})
                except (ValueError,OSError,TypeError,RuntimeError) as exc:fail.append({"image_id":rec["image_id"],"reason":str(exc)})
            pd.DataFrame(index).to_csv(stage/"sample_paths.csv",index=False)
            # Same-polarization native GRD vs actual native and compact SLC.
            paired=[];seen=set();pair_fail=[]
            for pair in sorted((p for p in pairs if p["near_simultaneous_candidate"]),key=lambda p:(p["center_chord_distance_m"],p["slc_observation_id"],p["grd_observation_id"])):
                sid,gid=pair["slc_observation_id"],pair["grd_observation_id"]
                if sid in seen or sid not in pool:continue
                g=lookup[gid];options=[im for im in g["image_records"] if im["benchmark"]["image_representation"]=="Patch_Uint8"]
                found=None
                for srec in pool[sid]:
                    pol=catalog[srec["image_id"]][1]["benchmark"].get("resolved_polarization")
                    if pol is None:continue
                    for im in options:
                        if im["benchmark"].get("resolved_polarization")==pol:found=(srec,im,pol);break
                    if found:break
                if found is None:continue
                rec,im,pol=found;plan=plans[rec["image_id"]]
                try:
                    sp=resolve_image_path(rec["source_path"],root/"dataset");gp=resolve_image_path(im["path"],root/"dataset")
                    require(sha256_file(sp)==rec["source_sha256"] and sha256_file(gp)==im["benchmark"]["file_sha256"],"Paired native source hash mismatch")
                    sa=decode(sp.read_bytes(),"Patch_Uint8");ga=decode(gp.read_bytes(),"Patch_Uint8");ca,cm=actual_crop(source,rec,plan)
                    gs=geo.sampling(g)
                    if gs is None:raise ValueError("GRD sampling unavailable")
                    fig,axes=figure(stage,(1,3),(15,6))
                    display(axes[0,0],sa,"Native SLC",rec["spacing_m"])
                    display(axes[0,1],ca,"Compact SLC (10 m nominal)",[rec["gsd_m"]]*2,mask=cm)
                    display(axes[0,2],ga,"Native GRD",gs)
                    # Same centered metric display extent for both ground-sampled rasters; axes not geographically registered.
                    span=max(ca.shape[1]*rec["gsd_m"],ca.shape[0]*rec["gsd_m"],ga.shape[1]*gs[0],ga.shape[0]*gs[1])/2
                    for ax,img,spacing,valid in ((axes[0,1],ca,[rec["gsd_m"]]*2,cm),(axes[0,2],ga,gs,None)):
                        hh,ww=img.shape;ex=ww*spacing[0]/2;ey=hh*spacing[1]/2
                        ax.clear();ax.imshow(np.ma.masked_where(valid==0,img) if valid is not None else img,cmap="gray",vmin=0,vmax=255,extent=(-ex,ex,-ey,ey),origin="upper",interpolation="nearest")
                        ax.set(xlim=(-span,span),ylim=(-span,span),aspect="equal",xlabel="Centered range (m)",ylabel="Centered azimuth (m)",title="Compact SLC" if valid is not None else "Native GRD")
                    fig.suptitle(f"Same data-take candidate | {pol} | center distance {pair['center_chord_distance_m']:.1f} m | native axes not co-registered")
                    name=f"matched_pair_{len(paired)+1:03d}.png";finish(fig,stage/name)
                    paired.append({**pair,"page":name,"polarization":pol,"slc_path":"dataset/"+rec["source_path"],"grd_path":"dataset/"+im["path"],"slc_full_raster":str((source/rec["raster"]).relative_to(root))})
                    seen.add(sid)
                    if len(paired)>=min(samples,20):break
                except (ValueError,OSError,TypeError,RuntimeError) as exc:pair_fail.append({"slc_observation_id":sid,"grd_observation_id":gid,"reason":str(exc)})
            pd.DataFrame(paired).to_csv(stage/"matched_sample_paths.csv",index=False)
            write_json(stage/"render_failures.json",{"comparisons":fail,"pairs":pair_fail})
            summary={"candidate_only":True,"source_images":len(records),"crop_plans":len(plans),"crop_plan_failures":len(errors),
                     "native_sizing_by_product":plain(ndf.groupby("product_type").exact_native_rule.agg(["size","sum"]).reset_index().to_dict("records")),
                     "median_full_padding":float(df.full_padding.median()),"median_compact_padding_predicted":float(df.compact_padding.median()),
                     "same_take_identity_pairs":len(pairs),"near_simultaneous_pairs":sum(p["near_simultaneous_candidate"] for p in pairs),
                     "conditional_heading_conflicts":int(adf.conditional_heading_conflict.sum()),"conditional_M_star":int(adf.M_star_conditional.notna().sum()),
                     "rendered_comparisons":len(index),"rendered_pairs":len(paired),"render_failures":len(fail)+len(pair_fail)}
            write_json(stage/"summary.json",summary)
            write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
            acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA);print("Ground-plane scientific review:",dest,flush=True);print(read_json(dest/"summary.json"),flush=True)
    if build_chips:print("Compact candidate enhancement:",publish_chips(root,source,records,plans,factor,basis),flush=True)
    return dest

def resolve_source(root,inputs):
    h=sha256_file(Path(inputs)/"manifest.json")
    matches=[f.parent for f in (Path(root)/"enhancements/imagery/slc_ground_plane/v0.1.1").glob("*/manifest.json") if read_json(f)["identity"].get("input_manifest")==h]
    require(len(matches)==1,"Specify a unique existing ground-plane product; expected exactly one matching full-footprint manifest")
    return matches[0]
