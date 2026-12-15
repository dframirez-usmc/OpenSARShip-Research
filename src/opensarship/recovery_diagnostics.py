"""Review-only scientific diagnostics. No raster mutation or identity promotion."""
from collections import Counter
from pathlib import Path
import math
import numpy as np
import pandas as pd
import tifffile
from . import acquisition as acq, image_geometry as geo
from .ground_plane_review import figure, finish, read_full
from .ground_plane import transform_angle, transform_points
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import require, read_json

def fold_axis(a):
    """Unsigned physical angle from image azimuth, modulo 180 degrees."""
    return np.abs((a+90)%180-90)

def heading_population(stage,df):
    records=[]
    for typ,g in df.groupby("product_type"):
        for speed,sub in g.groupby(pd.cut(g.speed_knots,[-np.inf,.5,2.5,5,10,np.inf],right=False),observed=True):
            for k in ("H","C"):
                valid=sub["geographic_"+k].notna()
                zero=sub["geographic_"+k].eq(0)
                records.append(dict(product_type=typ,speed_bin=str(speed),annotation=k,observations=len(sub),
                    available=int(valid.sum()),exact_zero=int(zero.sum()),zero_conflicts=int((zero&sub.heading_conflict).sum()),
                    near90_HC=int(sub.H_C_true_deg.between(75,105).sum())))
    pd.DataFrame(records).to_csv(stage/"zero_bearing_by_speed.csv",index=False)
    scene=df.assign(H_available=df.geographic_H.notna(),C_available=df.geographic_C.notna())
    scene.groupby(["product_type","scene_id"])[["H_available","C_available","H_exact_zero","C_exact_zero","heading_conflict","H_zero_conflict"]].sum().to_csv(stage/"zero_bearing_by_scene.csv")
    f,ax=figure(stage,(2,2),(12,8))
    for a,k in zip(ax[0],("H","C")):
        for typ,g in df.groupby("product_type"):
            a.hist(g["geographic_"+k].dropna(),bins=np.arange(0,361,5),histtype="step",label=typ)
        a.set(title=f"Raw geographic {k}: 5° bins",xlabel="Bearing (°)",ylabel="Observations");a.legend()
    for a,(name,g) in zip(ax[1],[("SOG < 2.5 kt",df[df.speed_knots.lt(2.5)]),("SOG ≥ 2.5 kt",df[df.speed_knots.ge(2.5)])]):
        for typ,z in g.groupby("product_type"):
            a.hist(z.H_C_true_deg.dropna(),bins=np.arange(0,181,5),histtype="step",label=typ)
        a.axvspan(75,105,alpha=.12);a.set(title=name,xlabel="True H–C circular error (°)",ylabel="Observations");a.legend()
    f.suptitle("AIS heading/course population and near-perpendicular disagreements");finish(f,stage/"heading_course_population.png")
    f,ax=figure(stage,(1,2),(12,5))
    for a,(name,g) in zip(ax.flat,[("H = 0°",df[df.H_exact_zero]),("H ≠ 0°",df[df.geographic_H.notna()&~df.H_exact_zero])]):
        g=g[g.speed_knots.ge(2.5)]
        a.scatter(g.H_M_ground_axial_deg,g.H_C_true_deg,s=6,alpha=.3,label="H vs M")
        a.scatter(g.C_M_ground_axial_deg,g.H_C_true_deg,s=6,alpha=.3,label="C vs M")
        a.set(title=name+"; SOG ≥ 2.5 kt",xlabel="Ground-plane axial error (°)",ylabel="True H–C error (°)");a.legend()
    f.suptitle("Conditional heading conflict: zero versus nonzero H");finish(f,stage/"heading_zero_conflicts.png")

def manual_population(stage,df):
    rows=[]
    groups=[("GRD",df[df.product_type.eq("GRD")]),("native SLC",df[df.product_type.eq("SLC")]),("Ground-plane SLC",df[df.compact_geometry_eligible])]
    for name,g in groups:
        for basis,b in g.groupby("M_star_basis"):
            rows.append(dict(representation=name,basis=basis,observations=len(b),population=len(g),
                fraction=len(b)/len(g),flipped=int(b.M_star_flipped.sum()),star_available=int(b.native_M_star.notna().sum())))
    table=pd.DataFrame(rows);table.to_csv(stage/"manual_star_proportions.csv",index=False)
    f,ax=figure(stage,(1,1),(11,5))
    table.pivot(index="representation",columns="basis",values="fraction").fillna(0).mul(100).plot.bar(stacked=True,ax=ax[0,0],rot=0)
    ax[0,0].set(title="M* provenance, not separate VQA tasks",ylabel="Percentage of observations",xlabel="Image representation")
    ax[0,0].legend(fontsize=8);finish(f,stage/"manual_star_proportions.png")

def matched_population(stage,pg):
    err=pg.get("ground_frame_max_error_deg",pd.Series(dtype=float)).dropna()
    f,ax=figure(stage,(1,3),(15,5))
    if len(err):
        upper=max(2.,math.ceil(float(err.max())*10)/10)
        # Cap bins only for pathological populations, retaining all samples.
        ax[0,0].hist(err,bins=np.linspace(0,upper,min(1801,int(upper*10)+1)))
        x=np.sort(err.to_numpy());ax[0,1].step(x,np.arange(1,len(x)+1)/len(x)*100,where="post")
        ax[0,2].scatter(pg.ground_frame_max_error_deg,pg.ground_manual_axial_error_deg,s=5,alpha=.3)
    ax[0,0].set(title="(a) Frame error distribution",xlabel="Maximum cardinal-vector error (°)",ylabel="Pairs")
    ax[0,1].set(title="(b) Cumulative distribution",xlabel="Frame error (°)",ylabel="Pairs passing (%)")
    ax[0,2].set(title="(c) Manual axis versus frame",xlabel="Frame error (°)",ylabel="Manual axial error (°)")
    ax[0,2].axhline(30,ls="--");f.suptitle("Matched GRD/SLC ground-frame validation (measurable subset)")
    finish(f,stage/"matched_frame_validation.png")
    pg=pg.copy()
    pg["slc_axis_acute_deg"]=fold_axis(pg.slc_ground_axis_deg)
    pg["relative_length_error_pct"]=100*pg.length_delta_m/pg.grd_length_m.where(pg.grd_length_m.gt(0))
    pg.to_csv(stage/"matched_length_relative_error.csv",index=False)
    f,ax=figure(stage,(2,3),(15,9))
    for j,(k,name,bins) in enumerate((("slc_incidence_deg","Incidence angle (°)",np.arange(25,51,2)),("slc_axis_acute_deg","Acute angle from azimuth (°)",np.arange(0,101,10)),("grd_length_m","GRD endpoint length (m)",np.arange(0,701,50)))):
        for i,(y,label) in enumerate((("length_delta_m","SLC − GRD (m)"),("relative_length_error_pct","(SLC − GRD) / GRD (%)"))):
            a=ax[i,j];a.scatter(pg[k],pg[y],s=5,alpha=.2);a.axhline(0,ls=":")
            z=pg.groupby(pd.cut(pg[k],bins,include_lowest=True),observed=True)[y].agg(n="count",median="median",q25=lambda s:s.quantile(.25),q75=lambda s:s.quantile(.75))
            z=z.reindex(pd.IntervalIndex(pd.cut(pd.Series([],dtype=float),bins,include_lowest=True).cat.categories))
            centers=np.array([b.mid for b in z.index]);supported=z.n.ge(20)
            a.plot(centers,z["median"].where(supported),color="tab:orange")
            a.fill_between(centers,z.q25.where(supported).to_numpy(),z.q75.where(supported).to_numpy(),color="tab:orange",alpha=.2)
            z.assign(supported=supported).to_csv(stage/f"length_trend_{k}_{y}.csv")
            a.set(title=("Signed length difference" if i==0 else "Relative length difference")+" vs "+name,xlabel=name,ylabel=label)
            if k=="slc_axis_acute_deg":a.set_xlim(0,90)
    f.suptitle("Matched manual endpoint length differences — median and interquartile range")
    finish(f,stage/"matched_length_diagnostics.png")
    f,ax=figure(stage,(2,2),(12,9))
    for a,(typ,source) in zip(ax.flat,[(t,s) for t in ("slc","grd") for s in ("ais","mt")]):
        x=pg[f"{typ}_{source}_length_m"];y=pg[f"{typ}_length_m"];a.scatter(x,y-x,s=5,alpha=.25);a.axhline(0,ls=":")
        a.set(title=f"{typ.upper()} versus {source.upper()}",xlabel="Metadata length (m)",ylabel="Endpoint − metadata length (m)")
    f.suptitle("Endpoint measurement agreement with AIS and MarineTraffic");finish(f,stage/"matched_length_vs_ais_mt.png")
    changed=pg.assign(timestamp_changed=pg.ais_time_difference_sec.gt(0),heading_changed=pg.heading_difference_deg.gt(0),
                      course_changed=pg.course_difference_deg.gt(0))
    changed["any_changed"]=changed[["timestamp_changed","heading_changed","course_changed"]].any(axis=1)&changed.same_ais_message_id.eq(True)
    changed[changed.any_changed].to_csv(stage/"ais_message_conflict_details.csv",index=False)
    changed["heading_gt10"]=changed.heading_difference_deg.gt(10)
    changed["course_gt10"]=changed.course_difference_deg.gt(10)
    changed["timestamp_gt120"]=changed.ais_time_difference_sec.gt(120)
    summary=changed.groupby("take").agg(pairs=("take","size"),same_message=("same_ais_message_id","sum"),
        discrepancies=("any_changed","sum"),timestamp_disagreements=("timestamp_changed","sum"),
        heading_disagreements=("heading_changed","sum"),course_disagreements=("course_changed","sum"),
        heading_gt10=("heading_gt10","sum"),course_gt10=("course_gt10","sum"),timestamp_gt120=("timestamp_gt120","sum"),
        median_center_separation_m=("center_chord_distance_m","median"))
    summary["discrepancy_fraction"]=summary.discrepancies/summary.pairs
    summary.sort_values("discrepancies",ascending=False).to_csv(stage/"ais_message_conflict_summary.csv")

def metric_panel(ax,a,spacing,title,pts=None,angles=None,mask=None):
    """Plot local metric axes centered on raster center; not geographic registration."""
    h,w=a.shape[:2];sx,sy=map(float,spacing);cx,cy=(w-1)/2,(h-1)/2
    x=lambda p:(p-cx)*sx
    y=lambda p:(cy-p)*sy
    img=np.ma.masked_where(mask==0,a) if mask is not None else a
    extent=(-w*sx/2,w*sx/2,-h*sy/2,h*sy/2)
    ax.imshow(img,cmap="gray",vmin=0,vmax=255,extent=extent,origin="upper",interpolation="nearest",aspect="equal")
    ax.set(title=title,xlabel="Local range (m)",ylabel="Local azimuth (m)")
    pts=pts or {};angles=angles or {}
    if "head" in pts and "tail" in pts:
        a0,b0=pts["head"],pts["tail"];ax.plot([x(a0[0]),x(b0[0])],[y(a0[1]),y(b0[1])],"m:o",ms=3)
        length=math.hypot((a0[0]-b0[0])*sx,(a0[1]-b0[1])*sy);ax.set_title(title+f"\nEndpoint length {length:.1f} m")
    if "center" in pts:
        c=pts["center"];xx,yy=x(c[0]),y(c[1]);ax.plot(xx,yy,"w+",ms=6)
        for k,color in (("north","cyan"),("H","lime"),("C","orange"),("M","magenta"),("M_star","yellow")):
            a0=angles.get(k)
            if a0 is None:continue
            rad=math.radians(a0);dx=sx*math.sin(rad);dy=sy*math.cos(rad)
            n=math.hypot(dx,dy);scale=.29*min(w*sx,h*sy)/n
            ax.annotate("",xy=(xx+dx*scale,yy+dy*scale),xytext=(xx,yy),arrowprops={"arrowstyle":"->","color":color,"lw":1.3})
            ax.text(xx+dx*scale,yy+dy*scale,"M*" if k=="M_star" else "N" if k=="north" else k,color=color,fontsize=7)
    return extent

def native_angles(p):
    return {"north":p["native_north"],"H":p["native_H_raw_candidate"],"C":p["native_C_raw_candidate"],
            "M":p["native_M"],"M_star":p["native_M_star"]}

def render_pair(stage,page,p,rows,root,quality,qmap,native_points,resolve,decode,lookup):
    s,g=rows[p["slc_observation_id"]],rows[p["grd_observation_id"]]
    def ims(row):
        return [im for im in row.get("image_records",[]) if im["benchmark"]["image_representation"]=="Patch_Uint8"]
    si,gi=ims(s),ims(g)
    match=next(((a,b) for a in si for b in gi if a["benchmark"].get("resolved_polarization") is not None and a["benchmark"].get("resolved_polarization")==b["benchmark"].get("resolved_polarization")),None)
    common=match is not None
    if match is None and si and gi:match=(si[0],gi[0])
    entry={**p,"page":None,"slc_native_path":None,"grd_native_path":None,"slc_compact_path":None,
           "slc_debug_path":None,"render_status":"uint8_unavailable","same_polarization":common,"compact_status":"unavailable","compact_reason":None}
    if match is None:return entry
    a,b=match;paths=[resolve(im["path"],root/"dataset") for im in (a,b)]
    for path,im in zip(paths,(a,b)):require(sha256_file(path)==im["benchmark"]["file_sha256"],"Donor source hash mismatch")
    entry.update(slc_native_path="dataset/"+a["path"],grd_native_path="dataset/"+b["path"])
    try:
        sa,ga=[decode(path.read_bytes(),"Patch_Uint8") for path in paths]
        ss,gg=geo.sampling(s),geo.sampling(g)
        if ss is None or gg is None:raise ValueError("Missing physical spacing")
        f,ax=figure(stage,(1,3),(15,6))
        ext=[metric_panel(ax[0,0],sa,ss,"(a) Native SLC, metric display",native_points(s,a),native_angles(lookup[s["observation_id"]])),
             metric_panel(ax[0,2],ga,gg,"(c) Native GRD",native_points(g,b),native_angles(lookup[g["observation_id"]]))]
        z=qmap.get(a["image_id"])
        if z is not None:
            entry["compact_status"]=z["status"];entry["compact_reason"]=z.get("reason")
        if z and z["flag_compact_vqa_geometry_eligible"]:
            ca,mask=read_full(quality,z)
            angles={k:transform_angle(np.asarray(z["transform"],float),v) if v is not None else None for k,v in native_angles(lookup[s["observation_id"]]).items()}
            ext.append(metric_panel(ax[0,1],ca,[z["gsd_m"]]*2,"(b) Ground-plane SLC (10 m)",z["points"],angles,mask))
            entry["slc_compact_path"]=(quality/z["raster"]).relative_to(root).as_posix()
        elif z and z.get("debug_raster"):
            ca=tifffile.imread(quality/z["debug_raster"]);mask=tifffile.imread(quality/z["debug_mask"])
            ext.append(metric_panel(ax[0,1],ca,[z["gsd_m"]]*2,"(b) Debug — VQA excluded",z["debug_crop_plan"]["points"],mask=mask))
            entry["slc_debug_path"]=(quality/z["debug_raster"]).relative_to(root).as_posix()
        else:
            ax[0,1].text(.5,.5,"Ground-plane SLC unavailable\n"+str(entry["compact_reason"] or "No compact record"),ha="center",va="center",transform=ax[0,1].transAxes,wrap=True)
        # All axes have identical physical extents and equal units. Blank area
        # is figure background, never synthetic image pixels.
        mx=max(max(abs(e[0]),abs(e[1])) for e in ext);my=max(max(abs(e[2]),abs(e[3])) for e in ext)
        for q in ax.flat:
            q.set_xlim(-mx,mx);q.set_ylim(-my,my);q.set_aspect("equal",adjustable="box")
            q.set_xticks(np.arange(-math.floor(mx/100)*100,mx+1,100));q.set_yticks(np.arange(-math.floor(my/100)*100,my+1,100));q.grid(alpha=.22)
        sep=p.get("distance_m",p.get("center_chord_distance_m"));f.suptitle(f"{page} | center separation {sep if sep is None else round(sep,1)} m | {'same polarization' if common else 'polarization differs or unknown'}\nCentered local metric frames — not co-registered; H/C raw candidates; review only",fontsize=10)
        finish(f,stage/page);entry.update(page=page,render_status="rendered")
    except Exception as exc:
        entry.update(render_status="render_error",render_error=f"{type(exc).__name__}: {exc}")
        print(f"{page}: {entry['render_error']}",flush=True)
    return entry

def render_manual_outliers(stage,pg,rows,root,quality,qrecords,native_points,resolve,decode,lookup):
    qmap={z["image_id"]:z for z in qrecords}
    out=pg.loc[pg.get("ground_manual_axial_error_deg",pd.Series(index=pg.index,dtype=float)).gt(30)]
    index=[render_pair(stage,f"matched_manual_axis_outlier_{i:03d}.png",p,rows,root,quality,qmap,native_points,resolve,decode,lookup)
           for i,p in enumerate(progress(out.to_dict("records"),desc="Render matched manual-axis outliers"),1)]
    pd.DataFrame(index,columns=list(index[0]) if index else ["slc_observation_id","grd_observation_id","page","render_status"]).to_csv(stage/"matched_manual_axis_outlier_paths.csv",index=False)

def render_locations(stage,unknown,rows,root,quality,qrecords,native_points,resolve,decode,lookup,gs,jacobian,frame_comparison):
    qmap={z["image_id"]:z for z in qrecords};index=[]
    for i,p in enumerate(progress(unknown,desc="Render unconfirmed geographic donors at common scale"),1):
        sid,gid=p["slc_observation_id"],p["grd_observation_id"];s,g=rows[sid],rows[gid]
        metrics=frame_comparison(s,g,jacobian(s,gs[sid]),jacobian(g,gs[gid]))
        entry=render_pair(stage,f"location_donor_{i:03d}.png",{**p,**metrics},rows,root,quality,qmap,native_points,resolve,decode,lookup)
        index.append(entry)
    pd.DataFrame(index,columns=list(dict.fromkeys(k for r in index for k in r)) if index else ["slc_observation_id","grd_observation_id","page","render_status"]).to_csv(stage/"location_donor_sample_paths.csv",index=False)
    return index

def paired_provenance(stage,pg,df):
    """Compare provenance on the same paired sample and account for donor opportunities."""
    cols=["observation_id","M_star_basis","M_star_flipped","direction_frame_candidate","geographic_H","geographic_C"]
    z=pg.copy()
    for typ in ("slc","grd"):
        z=z.merge(df[cols].rename(columns={k:f"{typ}_{k}" for k in cols}),on=f"{typ}_observation_id",how="left",validate="many_to_one")
    records=[]
    for name,g in [("all_identity_pairs",z),("strict_donor_pairs",z[z.strict_donor_candidate]),
                   ("measurable_frame_pairs",z[z.get("ground_frame_agrees",pd.Series(False,index=z.index)).eq(True)])]:
        for typ in ("slc","grd"):
            for basis,b in g.groupby(f"{typ}_M_star_basis",dropna=False):
                records.append(dict(population=name,product=typ,basis=basis,pairs=len(b),denominator=len(g),fraction=len(b)/len(g),
                                    flipped=int(b[f"{typ}_M_star_flipped"].eq(True).sum())))
    pd.DataFrame(records).to_csv(stage/"matched_manual_star_proportions.csv",index=False)
    rows=[]
    for name,g in [("all_identity_pairs",z),("strict_donor_pairs",z[z.strict_donor_candidate])]:
        for k in ("H","C"):
            s,g0=g[f"slc_geographic_{k}"],g[f"grd_geographic_{k}"]
            rows.append(dict(population=name,annotation=k,pairs=len(g),
                both_available=int((s.notna()&g0.notna()).sum()),both_missing=int((s.isna()&g0.isna()).sum()),
                slc_missing_grd_available=int((s.isna()&g0.notna()).sum()),grd_missing_slc_available=int((g0.isna()&s.notna()).sum())))
    pd.DataFrame(rows).to_csv(stage/"directional_donor_opportunities.csv",index=False)


def zero_speed_rates(df):
    """One-knot conditional exact-zero rates; denominator is available H or C."""
    records=[]
    for typ,g in [("all",df),*list(df.groupby("product_type"))]:
        for k in ("H","C"):
            q=g.loc[g["geographic_"+k].notna() & g.speed_knots.ge(0) & np.isfinite(g.speed_knots)].copy()
            q["speed_bin"]=np.floor(q.speed_knots).astype(int)
            baseline=float(q["geographic_"+k].eq(0).mean()) if len(q) else np.nan
            for i,b in q.groupby("speed_bin"):
                n=len(b);zero=int(b["geographic_"+k].eq(0).sum());p=zero/n
                # Wilson interval: descriptive, not independent-vessel inference.
                d=1+1.96**2/n; center=(p+1.96**2/(2*n))/d
                half=1.96*math.sqrt(p*(1-p)/n+1.96**2/(4*n*n))/d
                records.append(dict(product_type=typ,annotation=k,speed_bin_start_knots=int(i),
                    speed_bin_end_knots=int(i)+1,available=n,exact_zero=zero,rate=p,
                    baseline_rate=baseline,rate_ratio=p/baseline if baseline>0 else np.nan,
                    wilson_low=max(0.,center-half),wilson_high=min(1.,center+half)))
    return pd.DataFrame(records,columns=["product_type","annotation","speed_bin_start_knots","speed_bin_end_knots","available","exact_zero","rate","baseline_rate","rate_ratio","wilson_low","wilson_high"])


def endpoint_transfer(native, stored, transform, spacing, gsd):
    """Compare transformed stored endpoints, not a second human annotation."""
    a=np.asarray([native["head"],native["tail"]],float)
    b=np.asarray([stored["head"],stored["tail"]],float)
    predicted=transform_points(np.asarray(transform,float),a)
    residual=np.linalg.norm(predicted-b,axis=1)*gsd
    v=(a[0]-a[1])*np.asarray(spacing,float);w=(b[0]-b[1])*gsd
    length0=float(np.linalg.norm(v));length1=float(np.linalg.norm(w))
    angle=lambda x:math.degrees(math.atan2(x[0],-x[1]))%360
    err=geo.circular_error(angle(v),angle(w)) if min(length0,length1)>0 else None
    return dict(head_residual_m=float(residual[0]),tail_residual_m=float(residual[1]),
        native_ground_length_m=length0,ground_plane_length_m=length1,length_delta_m=length1-length0,
        directed_angle_error_deg=err,axial_angle_error_deg=min(err,180-err) if err is not None else None)


def load_omission_inventory(root,inputs):
    """Read ETL eligibility with ordinary paths and verify exact unsplit lineage.

    Extended Windows paths are appropriate for long raster/report filenames,
    but ETL checkpoints compare their original ordinary absolute paths.
    Do not relax the checkpoint relocation guard or rewrite its metadata.
    """
    from .preparation import latest_prepared
    from .omitted_observations import load_omissions
    etl_root=Path(acq.ordinary_path(root))
    cfg,_,_=latest_prepared(etl_root)
    omission_path,obs,images=load_omissions(etl_root,cfg)
    expected=read_json(inputs/"manifest.json")["identity"]["omissions_manifest_sha256"]
    require(sha256_file(omission_path/"manifest.json")==expected,
            "Report omission inventory differs from unsplit input lineage")
    return obs,images


def final_quality_reports(stage,root,inputs,rows,df,md,pg,qrecords,native_points):
    """Final review products; no production label, raster, split or identity mutation."""
    obs,images=load_omission_inventory(root,inputs)
    # Conditional rate denominator is available H/C with valid SOG, not all
    # observations; exact zero is a valid bearing. See final decision register.
    rates=zero_speed_rates(df);rates.to_csv(stage/"zero_bearing_1kt.csv",index=False)
    f,ax=figure(stage,(2,2),(13,8))
    for col,k in enumerate(("H","C")):
        for typ,z in rates.loc[rates.annotation.eq(k)].groupby("product_type"):
            x=z.speed_bin_start_knots+.5
            ax[0,col].plot(x,100*z.rate,marker="o",ms=3,label=typ)
            ax[1,col].plot(x,z.available,marker=".",label=typ)
            if typ=="all":
                ax[0,col].axhline(100*z.baseline_rate.iloc[0],ls="--",color="gray",label="Overall rate")
                ax[0,col].fill_between(x.to_numpy(),100*z.wilson_low.to_numpy(),100*z.wilson_high.to_numpy(),alpha=.12)
        ax[0,col].set(title=f"({chr(97+col)}) P({k}=0° | speed, available)",ylabel="Exact-zero rate (%)",xlabel="Speed (kt; 1-kt bins)")
        ax[1,col].set(title=f"({chr(99+col)}) {k} sample support",ylabel="Available observations",xlabel="Speed (kt; 1-kt bins)",yscale="log")
        ax[0,col].legend();ax[1,col].legend()
    f.suptitle("Conditional AIS exact-zero rates by vessel speed");finish(f,stage/"zero_bearing_1kt.png")
    lookup={oid:{im["image_id"]:im for im in row.get("image_records",[])} for oid,row in rows.items()}
    # Native-to-ground endpoint transfer checks the same human annotation;
    # it is numerical consistency, not a second independent measurement.
    transfers=[]
    for z in qrecords:
        if not z["flag_compact_vqa_geometry_eligible"]:continue
        oid=z["observation_id"];im=lookup.get(oid,{}).get(z["image_id"])
        p=native_points(rows[oid],im) if im is not None else {}
        rec=dict(observation_id=oid,image_id=z["image_id"],status="not_assessed")
        if p and all(k in z.get("points",{}) for k in ("head","tail")):
            spacing=geo.sampling(rows[oid])
            if spacing is not None:
                rec.update(endpoint_transfer(p,z["points"],z["transform"],spacing,float(z["gsd_m"])),status="compared")
        transfers.append(rec)
    transfer=pd.DataFrame(transfers,columns=["observation_id","image_id","status","head_residual_m","tail_residual_m",
        "native_ground_length_m","ground_plane_length_m","length_delta_m","directed_angle_error_deg","axial_angle_error_deg"])
    transfer.to_csv(stage/"native_ground_plane_endpoint_transfer.csv",index=False)
    # Separate numerical agreement from cross-product annotation disagreement.
    f,ax=figure(stage,(1,3),(14,4))
    for a,k,title,unit in zip(ax.flat,("head_residual_m","length_delta_m","directed_angle_error_deg"),
        ("(a) Head endpoint transfer residual","(b) Signed endpoint length difference","(c) Directed angular difference"),
        ("Residual (m)","Ground-plane minus native metric length (m)","Angular difference (degrees)")):
        v=transfer[k].dropna()
        if len(v):a.hist(v,bins=30)
        a.set(title=title,xlabel=unit,ylabel="Image records")
    f.suptitle("Native to ground-plane SLC endpoint transfer — same annotation, not independent evidence")
    finish(f,stage/"native_ground_plane_endpoint_transfer.png")
    crop=pd.DataFrame([dict(observation_id=z["observation_id"],image_id=z["image_id"],
        representation=z.get("representation"),status=z.get("status"),reason=z.get("reason"),
        ground_plane_geometry_eligible=z["flag_compact_vqa_geometry_eligible"]) for z in qrecords])
    crop.to_csv(stage/"ground_plane_image_eligibility.csv",index=False)
    crop.groupby(["representation","status","reason"],dropna=False).size().rename("image_records").to_csv(stage/"ground_plane_image_eligibility_counts.csv")
    # Raw source codes are not assumed to be standard message types.
    msg=pd.DataFrame([dict(product_type=row["product_type"],source_message_code=row.get("ais_message_id"),
        navigation_status_code=row.get("ais_navigation_status_code"),speed_knots=geo.number(row.get("ais_speed_over_ground_knots")),
        geographic_H=geo.valid_angle(row.get("ais_true_heading_deg")),geographic_C=geo.valid_angle(row.get("ais_course_over_ground_deg")))
        for row in rows.values()])
    msg["H_exact_zero"]=msg.geographic_H.eq(0);msg["C_exact_zero"]=msg.geographic_C.eq(0)
    msg.groupby(["product_type","source_message_code","navigation_status_code"],dropna=False).agg(
        observations=("product_type","size"),H_available=("geographic_H","count"),C_available=("geographic_C","count"),
        H_exact_zero=("H_exact_zero","sum"),C_exact_zero=("C_exact_zero","sum"),median_speed_knots=("speed_knots","median")).to_csv(stage/"ais_message_navigation_population.csv")
    # Independent annotations come from the two native products, not from a resampling of one.
    m=pg.copy()
    m["frame_status"]=np.select([~m.slc_direction_frame_available & ~m.grd_direction_frame_available,
        ~m.slc_direction_frame_available,~m.grd_direction_frame_available,
        m.ground_frame_max_error_deg.isna(),m.ground_frame_agrees.eq(True)],
        ["both_unavailable","slc_unavailable","grd_unavailable","comparison_unavailable","agrees"],default="disagrees")
    m["manual_axis_review_gt30"]=m.ground_manual_axial_error_deg.gt(30)
    m["slc_axis_acute_deg"]=fold_axis(m.slc_ground_axis_deg)
    m["same_local_message_code"]=m.same_ais_message_id
    m["timestamp_and_H_C_agree"]=m.ais_time_difference_sec.eq(0)&m.heading_difference_deg.eq(0)&m.course_difference_deg.eq(0)
    m.to_csv(stage/"matched_measurement_quality.csv",index=False)
    m.groupby("frame_status").size().rename("pairs").to_csv(stage/"matched_frame_status.csv")
    z=m.merge(df[["observation_id","M_star_basis"]],left_on="slc_observation_id",right_on="observation_id").rename(columns={"M_star_basis":"slc_basis"}).drop(columns="observation_id")
    z=z.merge(df[["observation_id","M_star_basis"]],left_on="grd_observation_id",right_on="observation_id").rename(columns={"M_star_basis":"grd_basis"})
    pd.crosstab(z.slc_basis,z.grd_basis).to_csv(stage/"matched_manual_provenance_transitions.csv")
    # One row per withheld field; separate raw availability, geometry and conflict.
    ledger=[]
    for k in ("H","C","M","M_star"):
        for row in df.loc[df["native_"+k].isna(),["observation_id","product_type",k+"_withheld_reason"]].to_dict("records"):
            ledger.append(dict(observation_id=row["observation_id"],product_type=row["product_type"],field=k,reason=row[k+"_withheld_reason"]))
    for row in md.loc[md.flag_manual_length_inconsistent].to_dict("records"):
        ledger.append(dict(observation_id=row["observation_id"],product_type=row["product_type"],field="manual_length",reason=row["measurement_status"]))
    l=pd.DataFrame(ledger,columns=["observation_id","product_type","field","reason"])
    l.to_csv(stage/"candidate_withheld_measurements.csv",index=False)
    l.groupby(["product_type","field","reason"],dropna=False).size().rename("observations").to_csv(stage/"candidate_withheld_counts.csv")
    # Existing canonical observation/image omission inventory; no new exclusions.
    obs.to_csv(stage/"etl_observation_eligibility.csv",index=False)
    images.to_csv(stage/"etl_image_eligibility.csv",index=False)
    inventory=[]
    for product,g in df.groupby("product_type"):
        inventory.append(dict(level="observation",representation=product,count=len(g)))
    for product in sorted(df.product_type.unique()):
        counts=Counter(im["benchmark"]["image_representation"] for row in rows.values() if row["product_type"]==product for im in row.get("image_records",[]))
        inventory.extend(dict(level="research_image",representation=product+" / "+k,count=v) for k,v in sorted(counts.items()))
    inventory.extend([dict(level="observation",representation="canonical",count=len(obs)),
        dict(level="observation",representation="ETL omitted",count=int(obs.flag_observation_omitted.sum())),
        dict(level="image",representation="canonical catalog",count=len(images)),
        dict(level="image",representation="ETL omitted",count=int(images.flag_image_omitted.sum())),
        dict(level="observation",representation="Ground-plane SLC eligible",count=int(df.compact_geometry_eligible.sum())),
        dict(level="image",representation="Ground-plane SLC eligible",count=sum(z["flag_compact_vqa_geometry_eligible"] for z in qrecords))])
    pd.DataFrame(inventory).to_csv(stage/"data_taxonomy_inventory.csv",index=False)
    # Temporal candidate links remain pair evidence, not a new identity grouping.
    # Static vessel attributes and timestamped dynamic measurements must not
    # be conflated by future vessel-centric reconstruction.
    m.loc[m.strict_donor_candidate].to_csv(stage/"temporal_vessel_candidate_links.csv",index=False)
