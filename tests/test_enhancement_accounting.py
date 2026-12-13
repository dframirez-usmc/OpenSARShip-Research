import importlib.util
from pathlib import Path
import pandas as pd
import pytest
from opensarship.observation_reconstruction import STATIC_FIELDS

spec=importlib.util.spec_from_file_location("evidence",Path(__file__).resolve().parents[1]/"tools/validation_evidence.py")
evidence=importlib.util.module_from_spec(spec);spec.loader.exec_module(evidence)

def test_dynamic_completion_counts_and_inconsistent_summary():
    taxonomy=pd.DataFrame({"observation_id":["a"],"ais_taxonomy_provenance":["observed_source"],
        "marinetraffic_taxonomy_provenance":["cross_standard_translation"],
        "source_disagreement":[{"legacy_family_disagreement":False}]})
    fields={k:{"original":None,"completed":{"provenance":"unavailable","value":None}} for k in STATIC_FIELDS}
    fields["ais_length_m"]["completed"]={"provenance":"same_vessel_observed_donors","value":100.,"donor_data_take_count":2,"donor_support":"multiple_independent_takes",
        "donors":[{"data_take_group_id":"b"},{"data_take_group_id":"c"}]}
    reconstruction=pd.DataFrame({"observation_id":["a"],"static_attributes":[fields]})
    ts={"ais":{"completion_provenance_counts":{"observed_source":1}},
        "marinetraffic":{"completion_provenance_counts":{"cross_standard_translation":1}},"source_disagreements":0}
    os={"static_recovery_support_counts":{"multiple_independent_takes":1},"static_attribute_provenance":{k:{entry["completed"]["provenance"]:1} for k,entry in fields.items()}}
    evidence.verify_completion_accounting(taxonomy,reconstruction,ts,os)
    completed=fields["ais_length_m"]["completed"]
    completed.update(donor_data_take_count=1,donor_support="single_independent_take",donors=[{"data_take_group_id":"b"}])
    os["static_recovery_support_counts"]={"single_independent_take":1}
    evidence.verify_completion_accounting(taxonomy,reconstruction,ts,os)
    completed["donor_support"]="multiple_independent_takes"
    with pytest.raises(ValueError,match="Static donor support tier"):
        evidence.verify_completion_accounting(taxonomy,reconstruction,ts,os)
    completed["donor_support"]="single_independent_take"
    os["static_attribute_provenance"]["ais_length_m"]={"same_vessel_observed_donors":2}
    with pytest.raises(ValueError,match="Static completion accounting"):
        evidence.verify_completion_accounting(taxonomy,reconstruction,ts,os)
