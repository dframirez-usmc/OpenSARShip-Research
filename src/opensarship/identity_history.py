"""Enhancement-only identity-history screening; preserve Phase 6 evidence and groups."""
import pandas as pd
import numpy as np

POLICY={"max_length_spread_m":10.0,"max_length_relative_spread":0.10,
        "require_complete_imo_and_mmsi":True,"require_nonoverlapping_observed_mmsi_dates":True}

def review_identity_history(observations):
    out=observations[["observation_id","flag_identity_conflict"]].copy()
    out["flag_effective_identity_conflict"]=out.flag_identity_conflict.fillna(False).astype(bool)
    out["identity_history_status"]=np.where(out.flag_effective_identity_conflict,"identity_conflict_unresolved","no_group_conflict")
    out["identity_history_reason"]=np.where(out.flag_effective_identity_conflict,"insufficient_history_evidence","")
    required={"vessel_candidate_group_id","identity_imo","identity_mmsi","sar_datetime_utc","ais_length_m","canonical_observation_id"}
    if not required<=set(observations): return out
    flagged=observations.loc[observations.flag_identity_conflict.fillna(False),"vessel_candidate_group_id"]
    for _,g in observations.loc[observations.vessel_candidate_group_id.isin(flagged)].groupby("vessel_candidate_group_id",dropna=False):
        why=[]
        if g.identity_imo.isna().any() or g.identity_imo.nunique()!=1: why.append("imo_missing_or_conflicting")
        if g.identity_mmsi.isna().any() or g.identity_mmsi.nunique()<2: why.append("mmsi_history_incomplete")
        if g.get("flag_canonical_component_conflict",pd.Series(False,index=g.index)).fillna(False).any() or g.groupby("canonical_observation_id").identity_mmsi.nunique().gt(1).any(): why.append("canonical_identity_conflict")
        times=pd.to_datetime(g.sar_datetime_utc,errors="coerce",utc=True)
        if times.isna().any(): why.append("acquisition_time_missing")
        else:
            intervals=g.assign(_time=times).groupby("identity_mmsi")._time.agg(["min","max"]).sort_values("min")
            if len(intervals)>1 and any(intervals.iloc[j]["min"]<=intervals.iloc[:j]["max"].max() for j in range(1,len(intervals))): why.append("overlapping_observed_mmsi_ranges")
        lengths=pd.to_numeric(g.ais_length_m,errors="coerce")
        if lengths.isna().any() or (lengths<=0).any(): why.append("ais_length_evidence_incomplete")
        else:
            spread=float(lengths.max()-lengths.min())
            if spread>POLICY["max_length_spread_m"] and 2*spread/(lengths.max()+lengths.min())>POLICY["max_length_relative_spread"]: why.append("ais_length_inconsistent")
        mask=out.observation_id.isin(g.observation_id)
        out.loc[mask,"flag_effective_identity_conflict"]=bool(why)
        out.loc[mask,"identity_history_status"]="identity_conflict_unresolved" if why else "plausible_registration_history"
        out.loc[mask,"identity_history_reason"]=";".join(why) if why else "same_imo_disjoint_dates_consistent_length"
    return out

def effective_observations(observations):
    if "flag_identity_conflict" not in observations: return observations.copy()
    decisions=review_identity_history(observations).set_index("observation_id")
    out=observations.copy()
    out["flag_original_identity_conflict"]=out.flag_identity_conflict
    out["flag_identity_conflict"]=out.observation_id.map(decisions.flag_effective_identity_conflict)
    return out
