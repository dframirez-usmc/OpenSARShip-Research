"""Local evidence reports for candidate-only VTOR identity diagnostics."""
from pathlib import Path
import tempfile
import numpy as np
import pandas as pd
from . import acquisition as acq, vtor_identity as identity
from .pipeline import sha256_file
from .split_exports import digest, read_json, write_json, verify_manifest

SCHEMA="opensarship-vtor-identity-report-v1"


def quantiles(frame,fields,cohort):
    rows=[]
    for label,g in frame.groupby(cohort,dropna=False,sort=True):
        for f in fields:
            x=g[f].dropna().astype(float)
            row=dict(cohort=label,field=f,total=len(g),available=len(x),exact_zero=int((x==0).sum()))
            for q in (0,.25,.5,.75,.9,.95,.99,1):
                row["p"+str(int(q*100))]=float(x.quantile(q)) if len(x) else None
            rows.append(row)
    return rows


def static_support_percentages(support):
    """Original and potential availability, with explicit column selection."""
    avail=support.groupby("field")["observed"].mean()*100
    potential=support.assign(potential=support["observed"]|support["has_other_take"]).groupby("field")["potential"].mean()*100
    return avail,potential


def build_report(root,product,structural):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    identity.verify(product,structural)
    root=Path(root).resolve();product=Path(product);structural=Path(structural)
    key={"schema":SCHEMA,"product_manifest":sha256_file(product/"manifest.json"),
         "generator":sha256_file(Path(__file__)),"matplotlib":matplotlib.__version__}
    parent=acq.filesystem_path(root/"reports/vtor_identity"/identity.VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(key)
    if dest.exists():verify_manifest(dest,SCHEMA);return dest
    def read(name,cols=None):return pd.read_parquet(product/(name+".parquet"),columns=cols)
    numeric=[f+"_relative" for f in identity.FIELDS]+[f+"_abs" for f in identity.FIELDS]
    pair_fields=numeric+["sar_dt_s","ais_dt_s","sar_distance_m","ais_distance_m","projected_distance_m",
        "ais_implied_speed_knots","name_similarity","ais_ratio_relative","mt_ratio_relative",
        "cross_ais_mt_length_ab_relative","cross_ais_mt_length_ba_relative",
        "cross_ais_mt_width_ab_relative","cross_ais_mt_width_ba_relative"]
    p=read("identity_pairs",["observation_id_a","observation_id_b","vessel_id_a","vessel_id_b","same_vessel","same_time",
        "same_take","same_scene","blocks","mmsi_state","imo_state","name_state","callsign_state","identity_cohort",
        "ais_type_state","mt_type_state","flag_state","same_dynamic_payload","simultaneous_ais_position_difference",*pair_fields])
    p["population"]=np.where(p.same_vessel,"within_legacy_group","between_legacy_groups")
    p["comparison_cohort"]=p.population+":"+p.identity_cohort
    r=read("position_residuals")
    g=read("group_profiles")
    support=read("static_support")
    temporal=p[p.blocks.str.contains(r"(?:^|;)legacy_temporal(?:;|$)",regex=True)]
    geo=p[p.blocks.str.contains(r"(?:^|;)same_take_geography(?:;|$)",regex=True)]
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        def csv(name,frame):frame.to_csv(stage/(name+".csv"),index=False)
        def counts(name,frame,keys):csv(name,frame.groupby(keys,dropna=False).size().rename("count").reset_index())
        csv("population_accounting",pd.DataFrame(read_json(product/"summary.json").items(),columns=["metric","value"]))
        csv("blocking_audit",read("blocking_audit"))
        counts("identity_cohort_counts",p,["population","mmsi_state","imo_state","identity_cohort"])
        counts("text_identity_agreement",p,["population","identity_cohort","name_state","callsign_state"])
        counts("classification_agreement",p,["population","identity_cohort","ais_type_state","mt_type_state"])
        counts("group_identity_counts",g,["status","distinct_imo","distinct_mmsi","overlapping_mmsi_intervals"])
        counts("geographic_candidate_counts",geo,["population","identity_cohort","same_scene","same_time"])
        counts("temporal_membership_reconciliation",temporal,["same_vessel","same_time","same_scene","identity_cohort"])
        counts("simultaneous_ais_disagreement",p[p.ais_dt_s.eq(0)],["population","identity_cohort","simultaneous_ais_position_difference"])
        csv("identity_similarity_quantiles",pd.DataFrame(quantiles(p,pair_fields,"comparison_cohort")))
        legacy=temporal.assign(cohort="legacy_temporal")
        csv("legacy_temporal_quantiles",pd.DataFrame(quantiles(legacy,["sar_dt_s","sar_distance_m","ais_length_m_abs","ais_width_m_abs"],"cohort")))
        geo=geo.assign(cohort=geo.population+":"+geo.identity_cohort)
        csv("geographic_candidate_quantiles",pd.DataFrame(quantiles(geo,["sar_dt_s","sar_distance_m","ais_dt_s","ais_distance_m","projected_distance_m"],"cohort")))
        r["speed_band"]=pd.cut(r.sog_knots,[-np.inf,0,1,5,10,20,np.inf],labels=["zero","0–1","1–5","5–10","10–20",">20"]).astype("string").fillna("missing")
        r["cohort"]=r.product_type+":"+r.navigation_status.astype("string").fillna("missing")+":"+r.speed_band
        distances=["original_to_projected_m","projected_to_sar_m","original_to_sar_m","match_distance_m","ais_to_sar_dt_s"]
        csv("geographic_residual_quantiles",pd.DataFrame(quantiles(r,distances,"cohort")))
        counts("dynamic_payload_availability",r,["product_type","dynamic_payload_complete"])
        complete=r[r.dynamic_payload_complete]
        dup=complete.groupby("time_id",dropna=False).dynamic_payload_sha256.agg(records="size",distinct_payloads="nunique").reset_index()
        # Include events without complete evidence; do not silently drop them.
        all_times=r.groupby("time_id").size().rename("source_records").reset_index()
        dup=all_times.merge(dup,on="time_id",how="left").fillna({"records":0,"distinct_payloads":0})
        counts("dynamic_payloads_per_time",dup,["source_records","records","distinct_payloads"])
        support["has_other_take"]=support.other_take_support.gt(0)
        counts("static_support_availability",support,["field","observed","has_other_take"])
        counts("static_support_consistency",support[~support.observed],["field","other_take_support","other_take_distinct_values"])
        # Local candidate review rows. No raw IDs or positions are published.
        csv("conflicting_group_review",g[(g.distinct_imo>1)|(g.distinct_mmsi>1)|(g.same_scene_pairs>0)])
        csv("geographic_identity_review",geo[(~geo.same_vessel)|geo.identity_cohort.str.contains("conflict")][
            ["observation_id_a","observation_id_b","vessel_id_a","vessel_id_b","identity_cohort","same_scene","sar_dt_s","sar_distance_m","ais_dt_s","ais_distance_m","projected_distance_m","blocks"]])
        def ecdf(ax,values,label=None,nonzero=False,percent=False):
            x=np.sort(values.dropna().to_numpy(dtype=float))
            if nonzero:x=x[x>0]
            if percent:x=x*100
            if len(x):
                # Compress ties without changing empirical cumulative mass.
                xx,nn=np.unique(x,return_counts=True)
                ax.step(np.r_[xx[0],xx],np.r_[0,np.cumsum(nn)/len(x)],where="post",label=f"{label} (n={len(x):,})" if label else None)
            return len(x)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,field,title in zip(axes.flat,("ais_length_m_relative","ais_width_m_relative","mt_length_overall_m_relative","mt_width_extreme_m_relative"),
                ("AIS length","AIS width","MT length overall","MT width extreme")):
            for mask,label in ((p.same_vessel&p.identity_cohort.eq("both_agree"),"Within, both IDs agree"),
                              (~p.same_vessel&p.identity_cohort.eq("identifier_conflict"),"Between, conflicting ID"),
                              (~p.same_vessel&p.identity_cohort.eq("no_identifier_agreement"),"Between, no ID agreement")):
                ecdf(ax,p.loc[mask,field],label,nonzero=True,percent=True)
            ax.set(title=title,xlabel="Symmetric relative difference (%) — nonzero only",ylabel="Conditional ECDF")
            if ax.lines:ax.legend(fontsize=8)
        fig.suptitle("Candidate dimensional disagreement — conditional on nonzero values")
        fig.savefig(stage/"intrinsic_similarity.png",dpi=150);plt.close(fig)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,field,title in zip(axes.flat,("mt_gross_tonnage_relative","mt_deadweight_t_relative","mt_year_built_abs","name_similarity"),
                ("Gross tonnage","Deadweight","Year built","Normalized name similarity")):
            for label,frame in (("Within legacy group",p[p.same_vessel]),("Between legacy groups",p[~p.same_vessel])):
                ecdf(ax,frame[field],label,percent=field.endswith("_relative"))
            ax.set(title=title,xlabel="Symmetric relative difference (%)" if field.endswith("_relative") else "Years" if field.endswith("_abs") else "String similarity",ylabel="ECDF")
            if ax.lines:ax.legend(fontsize=8)
        fig.suptitle("Physical and textual evidence — selected candidate pairs, not random negatives")
        fig.savefig(stage/"physical_identity_similarity.png",dpi=150);plt.close(fig)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,field,title,unit in zip(axes.flat,("sar_dt_s","sar_distance_m","ais_length_m_abs","ais_width_m_abs"),
                ("SAR time separation — observed range","SAR center separation","AIS length nonzero disagreement","AIS width nonzero disagreement"),("s","m","m","m")):
            for label,frame in (("Legacy temporal",temporal),("Geographic block",geo)):
                ecdf(ax,frame[field],label,nonzero=field.endswith("_abs"))
            ax.set(title=title,xlabel=f"Absolute difference ({unit})",ylabel="ECDF")
            if ax.lines:ax.legend(fontsize=8)
        fig.savefig(stage/"temporal_similarity_zoom.png",dpi=150);plt.close(fig)
        fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
        for ax,field,title in zip(axes.flat,distances[:4],("Original AIS → source projection","Source projection → SAR center","Original AIS → SAR center","Source match distance")):
            for label,frame in r.groupby("product_type"):
                ecdf(ax,frame[field],label)
            ax.set(title=title,xlabel="Geographic distance (m)",ylabel="ECDF",xscale="symlog")
            if ax.lines:ax.legend(fontsize=8)
        fig.suptitle("Geographic consistency — source projection semantics unresolved")
        fig.savefig(stage/"geographic_consistency.png",dpi=150);plt.close(fig)
        fig,axes=plt.subplots(1,2,figsize=(12,5),constrained_layout=True)
        valid=r[["sog_knots","projected_to_sar_m"]].dropna()
        axes[0].scatter(valid.sog_knots,valid.projected_to_sar_m,s=3,alpha=.2)
        axes[0].set(xlabel="Reported SOG (knots)",ylabel="Projected AIS–SAR residual (m)",yscale="symlog",title=f"Source residual vs SOG (n={len(valid):,})")
        valid=geo[["sar_dt_s","sar_distance_m"]].dropna()
        axes[1].scatter(valid.sar_dt_s,valid.sar_distance_m,s=3,alpha=.2)
        axes[1].set(xlabel="SAR timestamp separation (s)",ylabel="SAR center separation (m)",xscale="symlog",yscale="symlog",title=f"Geographic block (n={len(valid):,})")
        fig.savefig(stage/"geographic_motion_context.png",dpi=150);plt.close(fig)
        fig,ax=plt.subplots(figsize=(11,5),constrained_layout=True)
        # GroupBy.observed is a pandas configuration flag, not the column.
        avail,potential=static_support_percentages(support)
        xx=np.arange(len(avail));ax.bar(xx,avail.values,label="Original normalized availability")
        ax.bar(xx,(potential-avail).values,bottom=avail.values,label="Missing with other-take evidence (not recovered)")
        ax.set_xticks(xx,avail.index,rotation=35,ha="right");ax.set(ylabel="Observations (%)",ylim=(0,105))
        ax.legend();fig.savefig(stage/"static_support.png",dpi=150);plt.close(fig)
        write_json(stage/"summary.json",read_json(product/"summary.json"))
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":key,"identity_sha256":dest.name,
            "files":{p.name:sha256_file(p) for p in sorted(stage.iterdir())}})
        verify_manifest(stage,SCHEMA);acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA);print("VTOR identity reports:",dest,flush=True);return dest
