import pandas as pd
from opensarship.donor_review import audit_donors
from opensarship import observation_reconstruction as rec

def test_donor_sensitivity_distinguishes_one_take_and_conflict():
    records=[];omissions=[]
    for group,values,reason in [("one",[None,100.],"filled"),
        ("near",[None,100.,103.],"donor_value_conflict"),("far",[None,100.,140.],"donor_value_conflict")]:
        for i,value in enumerate(values):
            oid=group+str(i)
            fields={"ais_length_m":{"original":value,"completed":{"provenance":"unavailable" if value is None else "observed_source"},
                        "recovery_status":reason if value is None else "not_missing"}}
            if group=="one" and value is None: fields["ais_length_m"]["completed"]["provenance"]="same_vessel_observed_donors"
            records.append({"observation_id":oid,"data_take_group_id":oid,"vessel_candidate_group_id":group,
                "identity":{"identity_mmsi":group,"identity_imo":None,"flag_has_identity_evidence":True,"flag_identity_conflict":False},
                "object_status":"ship_candidate_not_independently_verified","observation_attributes":{"sar_datetime_utc":"2015-01-01"},
                "static_attributes":fields})
            omissions.append({"observation_id":oid,"flag_observation_omitted":False,"identity_history_status":"plausible_registration_history"})
    audit=audit_donors(pd.DataFrame(records),pd.DataFrame(omissions)).set_index("observation_id")
    assert bool(audit.loc["one0","one_take_counterfactual"])
    assert bool(audit.loc["one0","double_tolerance_counterfactual"])
    assert not bool(audit.loc["one0","legacy_two_take_recovery"])
    assert bool(audit.loc["near0","double_tolerance_counterfactual"])
    assert not bool(audit.loc["far0","double_tolerance_counterfactual"])
    assert audit.current_recovery.sum()==1 and bool(audit.loc["one0","current_recovery"])
