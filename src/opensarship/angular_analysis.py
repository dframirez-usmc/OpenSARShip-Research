"""Observation-level circular agreement analysis; no label correction or TEST calibration."""
from __future__ import annotations
from pathlib import Path
import tempfile
import math
from collections import Counter
import numpy as np
import pandas as pd
from . import acquisition as acq, image_geometry as geo
from .pipeline import sha256_file
from .split_exports import SCHEMA as INPUT_SCHEMA, digest, plain, read_partition, verify_manifest, require, write_json
from .vqa import bow_orientation

VERSION="0.2.0"
SCHEMA="opensarship-angular-analysis-v1"
BINS=(0,15,45,75,105,135,165,180)
BUCKETS=("aligned_0_15","offset_15_45","offset_45_75","perpendicular_75_105",
         "offset_105_135","offset_135_165","reversed_165_180")
PAIRS=("true_course_heading","image_course_heading","image_manual_heading","image_manual_course")
COHORTS=("all","GRD_candidate","SLC_unverified_fit","rejected")
SPEEDS=("missing","0_to_0.5","0.5_to_2","2_to_5","5_to_10","10_plus")
GROUPS=("geometry_tier","product_type","orbit_pass","speed_bin","nav_group","time_offset_bin")
METRICS=("n","missing","median_abs_deg","median_axial_deg","median_reversed_deg",*BUCKETS)


def signed(a,b):
    return (a-b+180)%360-180 if a is not None and b is not None else None


def normalized(a,reference):
    """Place the reference bearing at 180 degrees; keep missing values missing."""
    delta=signed(a,reference)
    return delta+180 if delta is not None else None


def bucket(delta):
    if delta is None: return None
    d=abs(delta)
    require(0<=d<=180,"Circular difference out of range")
    return BUCKETS[min(len(BUCKETS)-1,int(np.searchsorted(BINS,d,side="right")-1))]


def speed_bin(v):
    if v is None or v<0: return "missing"
    return SPEEDS[1+int(np.searchsorted([.5,2,5,10],v,side="right"))]


def nav_group(code):
    if code in (1,5): return "anchored_or_moored"
    if code in (0,8): return "underway_engine_or_sail"
    if code in (2,3,4,6,7,9,10,11,12,13,14): return "other_status"
    return "unknown"


def time_bin(v):
    if v is None: return "missing"
    return ("0_to_30s","30_to_120s","120_to_600s","600s_plus")[int(np.searchsorted([30,120,600],abs(v),side="right"))]


def make_record(row,g):
    from .geometry_review import bearings, geometry_tier
    b=bearings(row,g)
    h,c,m=b["heading_image_deg"],b["course_image_deg"],b["manual_image_deg"]
    ht,ct=b["heading_true_deg"],b["course_true_deg"]
    speed=b["speed_knots"]; nav=geo.number(row.get("ais_navigation_status_code"))
    offset=geo.number(row.get("derived_ais_sar_time_offset_sec"))
    values={"observation_id":row["observation_id"],"split":row["split"],"scene_id":row["scene_id"],
            "product_type":row.get("product_type"),"orbit_pass":row.get("metadata_pass") or "unknown",
            "geometry_status":g["status"],"geometry_tier":geometry_tier(g),
            "speed_bin":speed_bin(speed),"nav_group":nav_group(nav),"navigation_status_code":nav,
            "ais_sar_time_offset_sec":offset,"time_offset_bin":time_bin(offset),
            "course_relative_true_heading_180_deg":normalized(ct,ht),
            "course_relative_image_heading_180_deg":normalized(c,h),
            "manual_relative_image_heading_180_deg":normalized(m,h),
            "heading_relative_manual_180_deg":normalized(h,m),
            "north_relative_image_heading_180_deg":normalized(b["north_image_deg"],h),**b}
    for pair,delta in zip(PAIRS,(signed(ct,ht),signed(c,h),signed(m,h),signed(m,c))):
        values[pair+"_delta_deg"]=delta
        values[pair+"_bucket"]=bucket(delta)
    return values


def summarize_group(rows,pair):
    ds=[r[pair+"_delta_deg"] for r in rows if r[pair+"_delta_deg"] is not None]
    counts=Counter(bucket(d) for d in ds)
    require(sum(counts.values())==len(ds),"Bucket count mismatch")
    absd=np.abs(ds)
    return {"n":len(ds),"missing":len(rows)-len(ds),
            "median_abs_deg":float(np.median(absd)) if ds else None,
            "median_axial_deg":float(np.median(np.minimum(absd,180-absd))) if ds else None,
            "median_reversed_deg":float(np.median(180-absd)) if ds else None,
            **{k:counts[k] for k in BUCKETS}}


def summarize(rows):
    output=[]
    for cohort in COHORTS:
        pop=rows if cohort=="all" else [r for r in rows if r["geometry_tier"]==cohort]
        # Always write fixed cohort totals (including zero-population cohorts).
        for pair in PAIRS:
            output.append({"cohort":cohort,"group_dimension":"all","group":"all","pair":pair,
                           "observations":len(pop),**summarize_group(pop,pair)})
        for dimension in GROUPS:
            if dimension=="geometry_tier": continue
            groups={}
            for row in pop: groups.setdefault(str(row.get(dimension) or "unknown"),[]).append(row)
            for key,items in sorted(groups.items()):
                for pair in PAIRS:
                    output.append({"cohort":cohort,"group_dimension":dimension,"group":key,
                                   "pair":pair,"observations":len(items),**summarize_group(items,pair)})
    return output


def public_metrics(summary):
    """Fixed keys only; no row IDs, scene IDs, paths or arbitrary category strings."""
    result={}
    for r in summary:
        if r["group_dimension"]=="all" and r["cohort"] in ("all","GRD_candidate","SLC_unverified_fit"):
            for k in METRICS:
                if r[k] is not None: result[f"angular_{r['cohort']}_{r['pair']}_{k}"]=r[k]
        if r["group_dimension"]=="speed_bin" and r["cohort"]=="all" and r["pair"]=="true_course_heading":
            for k in ("n",*BUCKETS):
                result[f"angular_speed_{r['group']}_{k}"]=r[k]
    return result


def allowed_metric_keys():
    return ({f"angular_{c}_{p}_{k}" for c in ("all","GRD_candidate","SLC_unverified_fit") for p in PAIRS for k in METRICS}
            |{f"angular_speed_{s}_{k}" for s in SPEEDS for k in ("n",*BUCKETS)})


def plot_reports(rows,summary,directory):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    edges=np.arange(0,181,10)
    labels=[f"{x}–{x+10}" for x in edges[:-1]]
    pairs=[("true_course_heading","AIS Course − Heading (True)","all"),
           ("image_manual_heading","Manual − AIS Heading (Image)","GRD_candidate"),
           ("image_manual_course","Manual − AIS Course (Image)","GRD_candidate")]
    fig=Figure(figsize=(13,8),layout="constrained");FigureCanvasAgg(fig)
    axs=fig.subplots(2,2)
    for ax,(pair,title,cohort) in zip(axs.flat,pairs):
        valid=[abs(r[pair+"_delta_deg"]) for r in rows if (cohort=="all" or r["geometry_tier"]==cohort) and r[pair+"_delta_deg"] is not None]
        counts=np.histogram(valid,bins=edges)[0]
        vals=100*counts/max(1,len(valid))
        ax.bar(edges[:-1],vals,width=10,align="edge",edgecolor="white")
        ax.set(xlim=(0,180),xticks=np.arange(0,181,30),title=f"{title}\\nN = {len(valid):,} observations",
               ylabel="Percentage per 10° bin",xlabel="Absolute circular difference (degrees)")
    ax=axs.flat[-1]
    grp=[r for r in rows if r["geometry_tier"]=="GRD_candidate"]
    for key,label in (("manual_relative_image_heading_180_deg","Manual"),("course_relative_image_heading_180_deg","Course")):
        values=[r[key] for r in grp if r[key] is not None]
        if values: ax.hist(values,bins=np.arange(0,361,10),weights=np.full(len(values),100/len(values)),histtype="step",linewidth=2,label=f"{label} (n={len(values):,})")
    ax.axvline(180,color="black",linestyle="--",label="Heading reference")
    ax.set(xlim=(0,360),xticks=[0,90,180,270,360],xlabel="Normalized Image Bearing (degrees)",ylabel="Percentage per 10° Bin",title="GRD Candidates: Heading Fixed at 180°")
    ax.legend(fontsize=8)
    fig.suptitle("OpenSARShip — Observation-Level Angular Agreement",fontsize=16)
    fig.savefig(directory/"angular_relationships.png",dpi=180,facecolor="white");fig.clear()
    fig=Figure(figsize=(16,5),layout="constrained");FigureCanvasAgg(fig);ax=fig.subplots()
    values=[];ns=[]
    plot_speeds=("missing","0–0.5","0.5–2","2–2.5","2.5–5","5–10","10+")
    def plot_speed(r):
        v=r.get("speed_knots")
        return plot_speeds[0] if v is None else plot_speeds[1+int(np.searchsorted([.5,2,2.5,5,10],v,side="right"))]
    for speed in plot_speeds:
        valid=[abs(r["true_course_heading_delta_deg"]) for r in rows if plot_speed(r)==speed and r["true_course_heading_delta_deg"] is not None]
        n=len(valid);ns.append(n)
        values.append(100*np.histogram(valid,bins=edges)[0]/n if n else np.full(len(labels),np.nan))
    values=np.array(values);im=ax.imshow(values,aspect="auto",vmin=0,vmax=100,cmap="viridis")
    ax.set(xticks=range(len(labels)),xticklabels=labels,yticks=range(len(plot_speeds)),
           yticklabels=[f"{s.replace('_to_','–').replace('_plus','+')} (n={n:,})" for s,n in zip(plot_speeds,ns)],
           xlabel="Absolute True Course − Heading (degrees)",ylabel="Speed over Ground (knots)",title="Course–Heading Agreement by Speed")
    for i in range(len(plot_speeds)):
        for j in range(len(labels)):
            if np.isfinite(values[i,j]): ax.text(j,i,f"{values[i,j]:.1f}%",ha="center",va="center",fontsize=6,color="white" if values[i,j]<55 else "black")
    fig.colorbar(im,ax=ax,label="Percentage within Speed Bin");fig.savefig(directory/"course_heading_by_speed.png",dpi=180,facecolor="white");fig.clear()


def build_angular_analysis(root,input_dir,geometry_dir,*,split="train"):
    import matplotlib
    import pyarrow.parquet as pq
    from . import geometry_review
    root=Path(root);input_dir=Path(input_dir);geometry_dir=Path(geometry_dir)
    require(split in ("train","test","all"),"Select one partition or unsplit all")
    im=verify_manifest(input_dir,INPUT_SCHEMA);gm=verify_manifest(geometry_dir,geo.SCHEMA)
    require(gm["candidate_only"] is True and gm["identity"]["input_identity_sha256"]==im["identity_sha256"]
            and gm["identity"]["input_manifest_sha256"]==sha256_file(input_dir/"manifest.json"),"Input geometry lineage mismatch")
    ident={"schema":SCHEMA,"version":VERSION,"split":split,"input_manifest_sha256":sha256_file(input_dir/"manifest.json"),
           "geometry_manifest_sha256":sha256_file(geometry_dir/"manifest.json"),"bins":list(BINS),
           "generator_sha256":sha256_file(Path(__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),"bearing_helper_sha256":sha256_file(Path(geometry_review.__file__)),
           "numpy_version":np.__version__,"pandas_version":pd.__version__,"matplotlib_version":matplotlib.__version__}
    parent=root/"reports/angular_analysis"/("v"+VERSION);parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(ident)
    if dest.exists(): verify_manifest(dest,SCHEMA);print("Existing angular analysis:",dest.resolve(),flush=True);return dest
    g=pq.read_table(geometry_dir/"geometry_candidates.parquet").to_pylist();lookup={r["observation_id"]:plain(r) for r in g}
    require(len(lookup)==len(g),"Duplicate geometry observations")
    frame,_=read_partition(input_dir,split)
    rows=[];excluded=0
    for r in frame.to_dict("records"):
        r=plain(r);candidate=lookup[r["observation_id"]]
        require(candidate["split"]==split and candidate["scene_id"]==r["scene_id"],"Geometry linkage mismatch")
        if r["reconstruction_record"]["object_status"]!="ship_candidate_not_independently_verified":
            excluded+=1;continue
        rows.append(make_record(r,candidate))
    require(len(rows)+excluded==len(frame) and bool(rows),"Angular population mismatch")
    summary=summarize(rows);metrics=public_metrics(summary)
    require(set(metrics)<=allowed_metric_keys(),"Unknown aggregate metric")
    for r in summary:
        require(r["n"]+r["missing"]==r["observations"] and sum(r[b] for b in BUCKETS)==r["n"],"Angular accounting failed")
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pd.DataFrame(rows).to_parquet(stage/"observation_angles.parquet",index=False,compression="zstd")
        pd.DataFrame(summary).to_csv(stage/"angular_buckets.csv",index=False)
        plot_reports(rows,summary,stage)
        require(pq.ParquetFile(stage/"observation_angles.parquet").metadata.num_rows==len(rows),"Angular row count mismatch")
        write_json(stage/"summary.json",{"split":split,"input_observations":len(frame),"included_observations":len(rows),
                   "excluded_nonvessel_or_ambiguous":excluded,"metrics":metrics,"candidate_only":True})
        from .report_guidance import write_report_guide
        write_report_guide(stage,"angular",ident)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":ident,"identity_sha256":dest.name,
                   "files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA);print("Angular analysis:",dest.resolve(),flush=True);return dest
