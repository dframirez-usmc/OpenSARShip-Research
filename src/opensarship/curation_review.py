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

def matrix(stage,name,title,table,xlabel,ylabel=None):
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
    ax.set(title=title,xlabel=xlabel,ylabel=ylabel or "");fig.savefig(stage/name,dpi=170);fig.clear()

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
    retained=d.loc[~d.flag_observation_omitted]
    for product,subset in [("all",retained),*retained.groupby("product_type")]:
        suffix="" if product=="all" else "_"+str(product)
        tab=pd.crosstab(subset.raw_HCM,subset.effective_HCM)
        matrix(stage,"directional_availability"+suffix+".png","Directional availability before and after curation: "+str(product),tab,"Provisionally eligible H/C/M (M includes M*)","Raw source H/C/M")
        pct=tab.div(tab.sum(axis=1),axis=0).mul(100).round(1)
        matrix(stage,"directional_availability_percent"+suffix+".png","Percentage within raw combination: "+str(product),pct,"Provisionally eligible H/C/M (M includes M*)","Raw source H/C/M")
        totals=tab.copy();totals["Total"]=totals.sum(axis=1);totals.loc["Total"]=totals.sum(axis=0)
        totals.to_csv(stage/("directional_availability_totals"+suffix+".csv"))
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
    pair=d.loc[~d.flag_observation_omitted].dropna(subset=["heading_manual_axial_error_deg","heading_course_true_error_deg"])
    speed=pd.to_numeric(pair.get("speed_knots",pd.Series(np.nan,index=pair.index)),errors="coerce")
    fig=Figure(figsize=(17,5.5),layout="constrained");FigureCanvasAgg(fig)
    for ax,(title,subset) in zip(fig.subplots(1,3),[("All",pair),("SOG <2.5 kt",pair.loc[speed.lt(2.5)]),("SOG ≥2.5 kt",pair.loc[speed.ge(2.5)])]):
        if len(subset):
            h=ax.hexbin(subset.heading_manual_axial_error_deg,subset.heading_course_true_error_deg,gridsize=30,mincnt=1,bins="log",extent=(0,90,0,180))
            fig.colorbar(h,ax=ax,label="Observations (log color)")
        ax.plot([0,90],[0,90],color="cyan",ls="--",lw=1.2,label="C and M axial agreement (approx.)")
        ax.plot([0,90],[180,90],color="cyan",ls="--",lw=1.2)
        ax.legend(fontsize=7,loc="upper right")
        for x in (30,45): ax.axvline(x,color="red",ls="--" if x==30 else ":")
        for y in (15,30,45): ax.axhline(y,color="orange",ls="--" if y==45 else ":")
        ax.set(xlim=(0,90),ylim=(0,180),xlabel="H–M axial disagreement (degrees)",ylabel="True H–C circular disagreement (degrees)",title=f"{title}: N={len(subset):,}")
    fig.savefig(stage/"heading_course_vs_manual.png",dpi=170);fig.clear()
    motion=d.loc[~d.flag_observation_omitted].copy()
    sog=pd.to_numeric(motion.get("speed_knots",pd.Series(np.nan,index=motion.index)),errors="coerce")
    moving=motion.loc[sog.ge(2.5)&motion.heading_course_true_error_deg.notna()]
    cm_axial=pd.to_numeric(moving.get('course_manual_axial_error_deg',pd.Series(np.nan,index=moving.index)),errors='coerce')
    suspect=moving.loc[moving.heading_course_true_error_deg.gt(45)&cm_axial.le(15)].copy()
    suspect.to_csv(stage/"conditional_heading_conflicts.csv",index=False)
    figure(stage,"conditional_heading_conflicts.png","Moving H-C conflict >45°; C-M axial ≤15° (review only)",suspect.product_type.value_counts())
    sweep=pd.DataFrame([{"threshold_deg":t,"moving_assessable":len(moving),"course_withheld":int(moving.heading_course_true_error_deg.gt(t).sum()),"geometry_candidate_course_withheld":int((moving.heading_course_true_error_deg.gt(t)&moving.geometry_status.eq("candidate")).sum())} for t in (15,30,45)])
    sweep.to_csv(stage/"motion_threshold_sensitivity.csv",index=False)
    figure(stage,"motion_threshold_sensitivity.png","Moving H/C pairs exceeding course threshold",sweep.set_index("threshold_deg").course_withheld)
    conflicts=d.loc[d.flag_identity_conflict.fillna(False)].copy()
    conflicts.to_csv(stage/"identity_conflict_details.csv",index=False)
    groups=conflicts.groupby("vessel_candidate_group_id").agg(observations=("observation_id","size"),mmsis=("identity_mmsi","nunique"),imos=("identity_imo","nunique"),scenes=("scene_id","nunique")).reset_index()
    groups.insert(0,"review_group",range(1,len(groups)+1))
    if "identity_history_status" in conflicts:
        groups=groups.merge(conflicts.groupby("vessel_candidate_group_id")[["identity_history_status","identity_history_reason"]].first().reset_index(),on="vessel_candidate_group_id")
    if "sar_datetime_utc" in conflicts:
        history=conflicts.merge(groups[["vessel_candidate_group_id","review_group"]],on="vessel_candidate_group_id",validate="many_to_one")
        history.to_csv(stage/"identity_chronology.csv",index=False)
        history["_date"]=pd.to_datetime(history.sar_datetime_utc,errors="coerce",utc=True)
        fig=Figure(figsize=(15,max(5,.65*len(groups)+2)),layout="constrained");FigureCanvasAgg(fig);ax=fig.subplots()
        for (group,mmsi),h in history.groupby(["review_group","identity_mmsi"]):
            valid=h.dropna(subset=["_date"]).sort_values("_date")
            if len(valid):
                ax.scatter(valid._date,[group]*len(valid),s=24)
                ax.plot(valid._date,[group]*len(valid),lw=1,alpha=.65)
                ax.annotate(str(mmsi), (valid._date.iloc[0],group),xytext=(3,3),textcoords="offset points",fontsize=6)
        ax.set(xlabel="Observed acquisition date (not continuous registration)",ylabel="Review group",title="Temporal vessel identity history",yticks=groups.review_group)
        fig.autofmt_xdate();fig.savefig(stage/"identity_chronology.png",dpi=170);fig.clear()
    groups.to_csv(stage/"identity_conflict_groups.csv",index=False)
    figure(stage,"identity_conflict_groups.png","Historically flagged observations per identity group",groups.set_index("review_group").observations)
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
    # Separate native position and angular diagnostics; do not infer a missing metric.
    cols=("inner_outer_direction_error_deg","corner_direction_error_deg")
    fig=Figure(figsize=(13,9),layout="constrained");FigureCanvasAgg(fig)
    for i,product in enumerate(("GRD","SLC")):
        s=g.loc[g.product_type.eq(product)]
        if i==0: axes=fig.subplots(2,2)
        for j,y in enumerate(cols):
            ax=axes[i,j]
            if y in s and "target_error_px" in s:
                ax.scatter(s.target_error_px,s[y],s=5,alpha=.22)
                ax.axvline(3,color="red",ls="--",label="Current position gate 3 px")
                ax.axhline(5 if j==0 else 15,color="orange",ls="--",label="Current angular gate")
                ax.axhline(2 if j==0 else 6,color="green",ls=":",label="Proposed angular gate")
                ax.legend(fontsize=7)
            ax.set(xlabel="Held-out position residual (native px, linear)",ylabel=y+" (degrees)",title=product+" | conditional diagnostic")
    fig.savefig(stage/"geometry_position_vs_angle.png",dpi=170);fig.clear()
    fig=Figure(figsize=(12,5),layout="constrained");FigureCanvasAgg(fig)
    for ax,y in zip(fig.subplots(1,2),cols):
        for product,s in g.groupby("product_type"):
            if y in s:
                v=np.sort(pd.to_numeric(s[y],errors="coerce").dropna().to_numpy())
                if len(v): ax.step(v,np.arange(1,len(v)+1)/len(v)*100,label=f"{product} N={len(v)}")
        for t in ((1,2,5) if y==cols[0] else (2,6,15)): ax.axvline(t,ls=":" if t in (1,2,6) else "--",color="gray")
        ax.set(xlabel=y+" (degrees)",ylabel="Cumulative % of measured cases",title="Measured metrics only; missing excluded")
        ax.legend()
    fig.savefig(stage/"geometry_angular_thresholds.png",dpi=170);fig.clear()
    # A companion summary for the full row ledger, distinct from raw/effective cross-tab.
    figure(stage,"directional_curation.png","Effective directional combinations (retained only)",d.loc[~d.flag_observation_omitted,"effective_HCM"].value_counts())
    figure(stage,"identity_conflict_details.png","Historically flagged observations by source product",conflicts.groupby(["dataset","product_type"]).size())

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
