"""Review-only scientific diagnostics. No raster mutation or identity promotion."""
from collections import Counter
import math
import numpy as np
import pandas as pd
import tifffile
from . import image_geometry as geo
from .ground_plane_review import figure, finish, read_full
from .ground_plane import transform_angle
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import require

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
    groups=[("GRD",df[df.product_type.eq("GRD")]),("native SLC",df[df.product_type.eq("SLC")]),("compact SLC",df[df.compact_geometry_eligible])]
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
        for i,(y,label) in enumerate((("length_delta_m","SLC − GRD (m)"),("relative_length_error_pct","SLC − GRD / GRD (%)"))):
            a=ax[i,j];a.scatter(pg[k],pg[y],s=5,alpha=.2);a.axhline(0,ls=":")
            z=pg.groupby(pd.cut(pg[k],bins,include_lowest=True),observed=True)[y].agg(["median",lambda s:s.quantile(.25),lambda s:s.quantile(.75)])
            centers=np.array([b.mid for b in z.index]);a.plot(centers,z["median"],color="tab:orange")
            a.fill_between(centers,z.iloc[:,1].to_numpy(),z.iloc[:,2].to_numpy(),color="tab:orange",alpha=.2)
            a.set(title=("Absolute" if i==0 else "Relative")+" error vs "+name,xlabel=name,ylabel=label)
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
            ext.append(metric_panel(ax[0,1],ca,[z["gsd_m"]]*2,"(b) Compact SLC",z["points"],angles,mask))
            entry["slc_compact_path"]=(quality/z["raster"]).relative_to(root).as_posix()
        elif z and z.get("debug_raster"):
            ca=tifffile.imread(quality/z["debug_raster"]);mask=tifffile.imread(quality/z["debug_mask"])
            ext.append(metric_panel(ax[0,1],ca,[z["gsd_m"]]*2,"(b) Debug — VQA excluded",z["debug_crop_plan"]["points"],mask=mask))
            entry["slc_debug_path"]=(quality/z["debug_raster"]).relative_to(root).as_posix()
        else:
            ax[0,1].text(.5,.5,"Compact unavailable\n"+str(entry["compact_reason"] or "No compact record"),ha="center",va="center",transform=ax[0,1].transAxes,wrap=True)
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
