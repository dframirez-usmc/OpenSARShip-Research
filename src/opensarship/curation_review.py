"""Local, read-only curation diagnostics. No scientific gates are changed here."""
from pathlib import Path
import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

def figure(stage,name,title,series,xlabel="Observations"):
    s=series.sort_values().tail(30)
    fig=Figure(figsize=(11,max(4,.32*len(s)+2)),layout="constrained");FigureCanvasAgg(fig)
    ax=fig.subplots()
    if len(s): ax.barh([str(x) for x in s.index],s.to_numpy());ax.bar_label(ax.containers[0],fmt="%g",fontsize=8);ax.margins(x=.18)
    else: ax.text(.5,.5,"No records in this population",ha="center",transform=ax.transAxes)
    ax.set(title=title,xlabel=xlabel);fig.savefig(stage/name,dpi=170);fig.clear()

def matrix(stage,name,title,table,xlabel):
    fig=Figure(figsize=(max(9,.65*len(table.columns)+4),max(4,.45*len(table)+2)),layout="constrained");FigureCanvasAgg(fig)
    ax=fig.subplots()
    if not table.empty:
        im=ax.imshow(table.to_numpy(dtype=float),aspect="auto",cmap="Blues")
        ax.set(xticks=range(len(table.columns)),xticklabels=table.columns,yticks=range(len(table)),yticklabels=table.index)
        ax.tick_params(axis="x",labelrotation=40)
        for i in range(len(table)):
            for j in range(len(table.columns)): ax.text(j,i,f"{table.iloc[i,j]:g}",ha="center",va="center",fontsize=8)
        fig.colorbar(im,ax=ax)
    else: ax.text(.5,.5,"No records",ha="center",transform=ax.transAxes)
    ax.set(title=title,xlabel=xlabel);fig.savefig(stage/name,dpi=170);fig.clear()

def build_diagnostics(stage,obs,ang,geometry,crop):
    keys=["observation_id","ais_true_heading_raw","status_ais_true_heading_raw","ais_message_id","status_ais_message_id","ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m","sar_manual_length_m","match_length_error_m","match_length_error_rate","ais_vessel_name","ais_mmsi","ais_imo","sar_datetime_utc","ais_datetime_utc","vessel_group_accepted_mmsi_count","vessel_group_accepted_imo_count"]
    d=ang.merge(obs[[k for k in keys if k in obs and (k=="observation_id" or k not in ang)]],on="observation_id",validate="one_to_one")
    d["raw_HCM"]=["".join(k if ok else "-" for k,ok in zip("HCM",bits)) for bits in zip(d.ais_true_heading_deg.notna(),d.ais_course_over_ground_deg.notna(),d.manual_original_deg.notna())]
    d["effective_HCM"]=["".join(k if ok and not omitted else "-" for k,ok in zip("HCM",bits)) for *bits,omitted in zip(d.flag_heading_eligible,d.flag_course_eligible,d.flag_manual_orientation_eligible,d.flag_observation_omitted)]
    d["heading_source_state"]=d.get("status_ais_true_heading_raw",pd.Series("unknown",index=d.index)).fillna("unknown").astype(str)
    raw=pd.to_numeric(d.get("ais_true_heading_raw",pd.Series(np.nan,index=d.index)),errors="coerce")
    d.loc[raw.eq(511),"heading_source_state"]="AIS_511_unavailable"
    d.loc[raw.ge(360)&raw.lt(511),"heading_source_state"]="AIS_reserved_or_invalid"
    d.loc[d.ais_true_heading_deg.notna(),"heading_source_state"]="valid_normalized"
    d["heading_final_reason"]=np.where(d.flag_observation_omitted,"observation_quarantined",np.where(d.flag_heading_eligible,"eligible",d.heading_omission_reason.fillna("unknown")))
    d.to_csv(stage/"directional_curation.csv",index=False)
    availability=d.groupby(["flag_observation_omitted","raw_HCM","effective_HCM"]).size().rename("observations").reset_index()
    availability.to_csv(stage/"directional_availability.csv",index=False)
    matrix(stage,"directional_availability.png","Retained observations: raw versus effective H/C/M",pd.crosstab(d.loc[~d.flag_observation_omitted,"raw_HCM"],d.loc[~d.flag_observation_omitted,"effective_HCM"]),"Effective availability")
    heading=d.groupby(["product_type","heading_source_state","heading_final_reason"]).size().rename("observations").reset_index()
    heading.to_csv(stage/"heading_loss_breakdown.csv",index=False)
    source_groups=["product_type","heading_source_state"]+(["ais_message_id"] if "ais_message_id" in d else [])
    d.groupby(source_groups,dropna=False).size().rename("observations").reset_index().to_csv(stage/"heading_source_missingness.csv",index=False)
    d.loc[d.ais_true_heading_deg.isna() & d.ais_course_over_ground_deg.notna() & d.manual_original_deg.notna()].to_csv(stage/"course_manual_without_heading.csv",index=False)
    valid_h=d.loc[d.ais_true_heading_deg.notna()]
    figure(stage,"valid_heading_loss_breakdown.png","Only observations with valid original H: eligibility and loss",valid_h.heading_final_reason.value_counts())
    figure(stage,"course_manual_without_heading.png","C and M present, original H missing",d.loc[d.raw_HCM.eq("-CM"),"heading_source_state"].value_counts())
    figure(stage,"heading_loss_breakdown.png","Available and withheld image-relative H (all observations)",d.heading_final_reason.value_counts())
    figure(stage,"heading_source_missingness.png","Source heading normalization states",d.heading_source_state.value_counts())
    m=d.loc[d.heading_course_true_error_deg.le(15)&d.heading_manual_axial_error_deg.gt(45)&~d.flag_observation_omitted].copy()
    m.to_csv(stage/"suspect_manual_axes.csv",index=False)
    figure(stage,"suspect_manual_axes.png","H–C corroborated manual-axis review by product",m.product_type.value_counts())
    fig=Figure(figsize=(10,6),layout="constrained");FigureCanvasAgg(fig);ax=fig.subplots()
    pair=d.loc[~d.flag_observation_omitted].dropna(subset=["heading_manual_axial_error_deg","heading_course_true_error_deg"])
    if len(pair):
        h=ax.hexbin(pair.heading_manual_axial_error_deg,pair.heading_course_true_error_deg,gridsize=30,mincnt=1,bins="log",extent=(0,90,0,180))
        fig.colorbar(h,ax=ax,label="Observations (log color)")
    ax.axvline(45,color="red",ls="--");ax.axhline(15,color="orange",ls="--")
    ax.set(xlim=(0,90),ylim=(0,180),xlabel="H–M axial disagreement (degrees)",ylabel="True H–C circular disagreement (degrees)",title=f"Manual-axis review: H–C ≤15°, H–M >45° (n={len(m)})")
    fig.savefig(stage/"heading_course_vs_manual.png",dpi=170);fig.clear()
    conflicts=d.loc[d.flag_identity_conflict.fillna(False)].copy()
    conflicts.to_csv(stage/"identity_conflict_details.csv",index=False)
    groups=conflicts.groupby("vessel_candidate_group_id").agg(observations=("observation_id","size"),mmsis=("identity_mmsi","nunique"),imos=("identity_imo","nunique"),scenes=("scene_id","nunique")).reset_index()
    groups.insert(0,"review_group",range(1,len(groups)+1))
    groups.to_csv(stage/"identity_conflict_groups.csv",index=False)
    figure(stage,"identity_conflict_groups.png","Quarantined observations per identity group",groups.set_index("review_group").observations)
    matrix(stage,"identity_identifier_conflicts.png","Conflicting identifier counts by review group",groups.set_index("review_group")[["mmsis","imos","scenes"]],"Distinct identifiers / scenes")
    dims=[k for k in ("ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m","sar_manual_length_m") if k in d]
    dim=d[["observation_id","flag_observation_omitted","flag_identity_conflict","heading_manual_axial_error_deg",*dims]].copy()
    pairs=[("ais_length_m","mt_length_overall_m"),("ais_width_m","mt_width_extreme_m"),("ais_length_m","sar_manual_length_m"),("mt_length_overall_m","sar_manual_length_m"),("ais_width_m","sar_manual_length_m"),("mt_width_extreme_m","sar_manual_length_m")]
    fig=Figure(figsize=(14,9),layout="constrained");FigureCanvasAgg(fig)
    for ax,(x,y) in zip(fig.subplots(2,3).flat,pairs):
        if x not in dim or y not in dim: continue
        a=pd.to_numeric(dim[x],errors="coerce");b=pd.to_numeric(dim[y],errors="coerce");ok=a.gt(0)&b.gt(0)
        dim[x+"_vs_"+y+"_symmetric_error"]=2*(a-b).abs()/(a+b)
        for mask,label,color in ((ok&~dim.flag_identity_conflict,"Other","#4279ac"),(ok&dim.flag_identity_conflict,"Identity conflict","#c23b34")):
            ax.scatter(a[mask],b[mask],s=7,alpha=.35,label=label,c=color)
        if ok.any():
            lo=min(a[ok].min(),b[ok].min());hi=max(a[ok].max(),b[ok].max());ax.plot([lo,hi],[lo,hi],"k--",lw=1)
        ax.set(xscale="log",yscale="log",xlabel=x+" (m)",ylabel=y+" (m)",title=f"N={int(ok.sum()):,}");ax.legend(fontsize=7)
    fig.savefig(stage/"dimension_agreement.png",dpi=170);fig.clear();dim.to_csv(stage/"dimension_agreement.csv",index=False)
    g=geometry.copy();g.to_csv(stage/"geometry_sensitivity.csv",index=False)
    angular=g.get("flag_angular_checks_passed",pd.Series(False,index=g.index)).eq(True)
    sensitivity=g.assign(angular_checks_passed=angular).groupby(["product_type","status","angular_checks_passed"],dropna=False).size().rename("observations").reset_index()
    sensitivity.to_csv(stage/"geometry_sensitivity_summary.csv",index=False)
    matrix(stage,"geometry_sensitivity_summary.png","Position rejection versus passed angular checks (conditional)",pd.crosstab(g.status,angular),"Angular checks passed")
    figure(stage,"geometry_rejection_reasons.png","Geographic transform status",g.status.value_counts())
    fig=Figure(figsize=(12,5),layout="constrained");FigureCanvasAgg(fig)
    for ax,y in zip(fig.subplots(1,2),("inner_outer_direction_error_deg","corner_direction_error_deg")):
        if y in g and "target_error_px" in g:
            for k,s in g.groupby("product_type"):
                ax.scatter(s.target_error_px,s[y],s=5,alpha=.2,label=k)
            ax.set_xscale("symlog",linthresh=1);ax.axvline(3,color="red",ls="--");ax.axhline(5 if y.startswith("inner") else 15,color="orange",ls="--");ax.legend()
        ax.set(xlabel="Held-out position residual (pixels)",ylabel=y+" (degrees)",title="Conditional fit diagnostics")
    fig.savefig(stage/"geometry_position_vs_angle.png",dpi=170);fig.clear()
    # A companion summary for the full row ledger, distinct from raw/effective cross-tab.
    figure(stage,"directional_curation.png","Effective directional combinations (retained only)",d.loc[~d.flag_observation_omitted,"effective_HCM"].value_counts())
    figure(stage,"identity_conflict_details.png","Quarantined observations by source product",conflicts.groupby(["dataset","product_type"]).size())

def csv_counts(stage,filename,columns,title,weight=None):
    data=pd.read_csv(stage/filename)
    keys=[k for k in columns if k in data]
    if not keys: return
    s=data.groupby(keys,dropna=False)[weight].sum() if weight and weight in data else data.groupby(keys,dropna=False).size()
    figure(stage,filename.replace(".csv",".png"),title,s,"Count (top 30 groups)")

def population_csv_figures(stage):
    for file,cols,weight in [
        ("angular_availability.csv",["heading_manual_availability"],"observations"),
        ("identity_label_omissions.csv",["flag_identity_label_review"],None),
        ("temporal_review.csv",["orientation_status"],None),("heading_manual_review.csv",["orientation_status"],None),
        ("motion_review.csv",["orientation_status"],None),("identity_review.csv",["orientation_status"],None),
        ("crop_registration_detail.csv",["crop_status"],None),("crop_registration_summary.csv",["crop_status"],"images"),
        ("classification_group_disagreements.csv",["source","level"],None),("classification_group_summary.csv",["source","level"],"disagreement_groups"),
        ("classification_cross_source.csv",["standard_crosswalk_disagreement"],None),("native_patch_failures.csv",["decode_status"],None)]:
        csv_counts(stage,file,cols,file.replace("_"," ").replace(".csv","").title(),weight)

def eligibility_csv_figures(stage):
    for file,cols,weight in [
        ("classification_populations.csv",["source_field","label"],"completed_selected"),
        ("classification_observations.csv",["split"],None),("singleton_observations.csv",["split"],None),
        ("omitted_observations_detail.csv",["omission_reasons"],None),("identity_conflicts.csv",["dataset","product_type"],None),
        ("angular_observations.csv",["orientation_status"],None),("angular_availability_by_status.csv",["orientation_status"],"observations"),
        ("crop_coordinate_detail.csv",["crop_status"],None),("crop_coordinate_summary.csv",["crop_status"],"images")]:
        csv_counts(stage,file,cols,file.replace("_"," ").replace(".csv","").title(),weight)

def vqa_csv_figures(stage):
    for file,key in (("skip_reasons.csv","reason"),("answer_provenance.csv","provenance")):
        d=pd.read_csv(stage/file)
        tab=d.pivot_table(index="source_field",columns=key,values="samples",aggfunc="sum",fill_value=0)
        matrix(stage,file.replace(".csv",".png"),file.replace("_"," ").replace(".csv","").title()+" (image-question pairs)",tab,key)
    csv_counts(stage,"field_coverage.csv",["source_field"],"Emitted VQA samples by source field","created")
