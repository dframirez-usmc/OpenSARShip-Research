"""Local structural diagnostics; no identity promotion or measurement mutation."""
from pathlib import Path
import tempfile
import pandas as pd
from . import acquisition as acq
from .pipeline import sha256_file
from .split_exports import digest, read_json, require, verify_manifest, write_json
from .vtor import VERSION, verify

SCHEMA="opensarship-vtor-review-v1"


def build_report(root,product):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    root=Path(root).resolve(); product=Path(product)
    verify(product)
    identity={"schema":SCHEMA,"version":VERSION,"product_manifest":sha256_file(product/"manifest.json"),
              "generator":sha256_file(Path(__file__)),"matplotlib":matplotlib.__version__}
    parent=acq.filesystem_path(root/"reports/vtor"/VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA)
        return dest
    def read(name,columns=None):
        return pd.read_parquet(product/(name+".parquet"),columns=columns)
    o=read("observations",["observation_id","vessel_candidate_id","time_candidate_id","product_type","omitted"])
    v=read("vessels"); t=read("vessel_times"); p=read("temporal_candidates")
    a=read("ais_records",["message_code","navigation_status","payload_sha256","ais_datetime_utc"])
    r=read("rasters",["raster_id","observation_id","kind","representation","polarization","eligible"])
    e=read("vessel_attributes",["field","numeric_value","text_value","normalization_status"])
    pos=read("position_evidence",["kind","status"])
    elig=read("eligibility")
    import json
    reasons=[]
    for row in elig.itertuples(index=False):
        payload=json.loads(row.evidence_json)
        values=payload.get("omission_reasons") or []
        if payload.get("reason"):values.append(payload["reason"])
        for reason in set(values):reasons.append((row.entity_type,row.scope,reason,row.entity_id))
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        def counts(df,keys,name):
            df.groupby(keys,dropna=False).size().rename("count").reset_index().to_csv(stage/(name+".csv"),index=False)
        counts(v,["status"],"vessel_status")
        counts(t,["status"],"time_status")
        counts(t,["member_count"],"observations_per_time")
        counts(v,["member_count"],"observations_per_vessel_candidate")
        counts(t.groupby("vessel_id").size().rename("events").reset_index(),["events"],"events_per_vessel_candidate")
        counts(r.groupby("observation_id").size().rename("rasters").reset_index(),["rasters"],"rasters_per_observation")
        counts(r,["kind","representation","polarization","eligible"],"raster_population")
        counts(a,["message_code","navigation_status"],"ais_message_navigation_population")
        counts(pos,["kind","status"],"position_availability")
        counts(p,["status","same_take","same_mmsi","same_imo","identifier_conflict"],"temporal_association_counts")
        counts(e.assign(available=e.numeric_value.notna()|e.text_value.notna()),["field","available","normalization_status"],"static_attribute_availability")
        counts(pd.DataFrame(reasons,columns=["entity_type","scope","reason","entity_id"]),["entity_type","scope","reason"],"overlapping_omission_reasons")
        counts(o.groupby("time_candidate_id").product_type.agg(lambda x:"+".join(sorted(set(x)))).rename("products").reset_index(),["products"],"event_product_composition")
        cols=["observation_id_a","observation_id_b","time_difference_seconds","distance_m","length_difference_m","width_difference_m","status","same_take","same_mmsi","same_imo","identifier_conflict"]
        p[cols].to_csv(stage/"temporal_pair_diagnostics.csv",index=False)
        s=read_json(product/"summary.json")
        pd.DataFrame([(k,v) for k,v in s.items()],columns=["metric","value"]).to_csv(stage/"population_accounting.csv",index=False)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,series,title,xlabel in zip(axes.flat,(v.member_count,t.member_count,t.groupby("vessel_id").size(),r.groupby("observation_id").size()),
                ("Observations per vessel candidate","Observations per Time candidate","Time candidates per vessel candidate","Rasters per observation"),
                ("Observations","Observations","Time candidates","Rasters")):
            distribution=series.value_counts().sort_index()
            ax.bar(distribution.index,distribution.values)
            from matplotlib.ticker import MaxNLocator
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
            if title=="Observations per Time candidate":
                for x,y in distribution.items():
                    ax.annotate(f"{y:,} ({100*y/len(series):.1f}%)",(x,y),xytext=(0,4),textcoords="offset points",ha="center")
                ax.set_ylim(0,max(distribution.values)*1.15 if len(distribution) else 1)
                ax.set(title=f"{title} (N={len(series):,})",xlabel=xlabel,ylabel="Entity count")
            else:
                ax.set_yscale("log")
                ax.set(title=f"{title} (N={len(series):,})",xlabel=xlabel,ylabel="Entity count (log)")
        fig.suptitle("VTOR structural population — provisional groups, not verified vessels")
        fig.savefig(stage/"hierarchy_population.png",dpi=150);plt.close(fig)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,col,title,unit in zip(axes.flat,("time_difference_seconds","distance_m","length_difference_m","width_difference_m"),
                ("SAR timestamp separation","Reported SAR-center separation","AIS length disagreement","AIS width disagreement"),("s","m","m","m")):
            x=p[col].dropna().sort_values().to_numpy()
            if len(x):
                import numpy as np
                ax.step(x,np.arange(1,len(x)+1)/len(x),where="post")
            if col=="time_difference_seconds":
                ax.text(.98,.04,"1200 s upper bound (off scale)" if not len(x) or max(x)<1200 else "1200 s upper bound",transform=ax.transAxes,ha="right",fontsize=9)
                if len(x) and max(x)>=1200:ax.axvline(1200,color="tab:red",linestyle="--")
            ax.set(title=f"{title} (available {len(x):,}/{len(p):,})",xlabel=f"Absolute difference ({unit})",ylabel="Empirical cumulative fraction")
        fig.suptitle("Temporal association candidate evidence — no new matches accepted")
        fig.savefig(stage/"temporal_similarity.png",dpi=150);plt.close(fig)
        write_json(stage/"summary.json",s)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "files":{p.name:sha256_file(p) for p in sorted(stage.iterdir())}})
        verify_manifest(stage,SCHEMA);acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print("VTOR reports:",dest,flush=True)
    return dest
