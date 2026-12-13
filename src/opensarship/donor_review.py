"""Read-only numeric donor audit and counterfactual sensitivity; no label mutation."""
from collections import defaultdict
from statistics import median
import json
import pandas as pd
from . import observation_reconstruction as rec
from .split_exports import plain,require

def audit_donors(reconstruction, omissions):
    """Reproduce the current recovery gate for each missing original numeric field.

    Compare active one-take policy to legacy two-take support and a
    hypothetical double tolerance. Neither changes identity, object, or validity gates.
    """
    groups=defaultdict(list); originals={}; objects={}
    for raw in reconstruction.to_dict("records"):
        row=plain(raw);oid=row["observation_id"]
        item={"observation_id":oid,"data_take_group_id":row["data_take_group_id"],
              "sar_datetime_utc":row["observation_attributes"].get("sar_datetime_utc"),**row["identity"],
              **{k:v["original"] for k,v in row["static_attributes"].items()}}
        originals[oid]=(row,item);groups[row["vessel_candidate_group_id"]].append(item)
        objects[oid]=row["object_status"]
    status=omissions.set_index("observation_id").to_dict("index")
    records=[]
    for oid,(row,item) in sorted(originals.items()):
        group=groups[row["vessel_candidate_group_id"]];s=status[oid]
        for field,entry in row["static_attributes"].items():
            if entry["original"] is not None:continue
            candidate,reason=rec.static_candidate(item,group,field,objects)
            require(reason==entry["recovery_status"],"Donor audit differs from stored recovery status: "+oid+"/"+field)
            require((candidate is not None)==(entry["completed"]["provenance"]=="same_vessel_observed_donors"),"Donor audit differs from completed provenance")
            by_take=defaultdict(list);donors=[]
            blocked=reason in ("object_review","identity_unavailable_or_conflict","recipient_take_unavailable")
            if not blocked:
                for donor in group:
                    if donor["observation_id"]==oid or donor["data_take_group_id"] in (None,item["data_take_group_id"]):continue
                    basis=rec.direct_identity(item,donor)
                    if not basis:continue
                    value=rec.valid_value(donor,field,recipient=item)
                    if value is None:continue
                    by_take[donor["data_take_group_id"]].append(value)
                    donors.append({"observation_id":donor["observation_id"],"data_take_group_id":donor["data_take_group_id"],
                                   "observed_value":value,"identity_match_basis":basis})
            values=[v for vs in by_take.values() for v in vs]
            center=median([median(vs) for vs in by_take.values()]) if values else None
            spread=max(values)-min(values) if values else None
            tolerance=rec.tolerance(field,center) if center is not None else None
            within=spread is not None and spread<=tolerance
            twice=spread is not None and spread<=2*tolerance
            # Year-built tolerance remains exact even in the relaxed scenario.
            records.append({"observation_id":oid,"vessel_candidate_group_id":row["vessel_candidate_group_id"],
                "identity_history_status":s.get("identity_history_status","unknown"),
                "flag_observation_omitted":bool(s["flag_observation_omitted"]),
                "field":field,"recovery_status":reason,"donor_observations":len(donors),"donor_takes":len(by_take),
                "donor_min":min(values) if values else None,"donor_max":max(values) if values else None,
                "median_of_take_medians":center,"donor_spread":spread,"current_tolerance":tolerance,
                "current_recovery":candidate is not None,
                "one_take_counterfactual":bool(len(by_take)>=1 and within),
                "legacy_two_take_recovery":bool(len(by_take)>=2 and within),
                "double_tolerance_counterfactual":bool(len(by_take)>=rec.MINIMUM_INDEPENDENT_DONOR_TAKES and twice),
                "donors_json":json.dumps(donors,sort_keys=True)})
    return pd.DataFrame(records)

def write_donor_review(stage,reconstruction,omissions):
    from .curation_review import matrix
    detail=audit_donors(reconstruction,omissions)
    detail.to_csv(stage/"static_donor_review.csv",index=False)
    retained=detail.loc[~detail.flag_observation_omitted].copy()
    counts=detail.groupby(["identity_history_status","flag_observation_omitted","field","recovery_status"],dropna=False).size().rename("missing_fields").reset_index()
    counts.to_csv(stage/"static_donor_summary.csv",index=False)
    retained["one_take_additional"]=retained.current_recovery&~retained.legacy_two_take_recovery
    retained["double_tolerance_additional"]=retained.double_tolerance_counterfactual&~retained.current_recovery
    sweep=retained.groupby(["identity_history_status","field"]).agg(missing_fields=("field","size"),
        current_recovered=("current_recovery","sum"),one_take_additional=("one_take_additional","sum"),
        double_tolerance_additional=("double_tolerance_additional","sum")).reset_index()
    sweep.to_csv(stage/"static_donor_sensitivity.csv",index=False)
    matrix(stage,"static_donor_summary.png","Retained observations: missing numeric fields by recovery status",
           pd.crosstab(retained.field,retained.recovery_status),"Current recovery status")
    matrix(stage,"static_donor_sensitivity.png","Active single-take recoveries versus hypothetical wider tolerance",
           sweep.groupby("field")[["one_take_additional","double_tolerance_additional"]].sum(),"Single-take gain / hypothetical extra gain")
    # Classification is categorical and governed separately from numerical consensus.
    cat=[]
    for row in reconstruction.to_dict("records"):
        for source,entry in row["taxonomy"]["completed"].items():
            original=row["taxonomy"]["original"][source]
            cat.append({"observation_id":row["observation_id"],"source":source,
                        "original_informative":bool(original["informative"]),"completed_provenance":entry["provenance"]})
    pd.DataFrame(cat).groupby(["source","original_informative","completed_provenance"]).size().rename("observations").reset_index().to_csv(stage/"taxonomy_completion_summary.csv",index=False)
