import pandas as pd
from opensarship.identity_history import review_identity_history,effective_observations
from opensarship.observation_reconstruction import direct_identity

def test_identity_history_releases_only_consistent_groups():
    rows=[]
    for group,dates,lengths,imos in [("ok",["2015-01-01","2016-01-01"],[95,96],["1234567"]*2),
        ("overlap",["2015-01-01","2015-01-01"],[95,95],["1234567"]*2),
        ("length",["2015-01-01","2016-01-01"],[65,80],["1234567"]*2),
        ("imo",["2015-01-01","2016-01-01"],[95,95],["1234567","1234568"])]:
        for i in range(2):
            rows.append(dict(observation_id=group+str(i),canonical_observation_id=group+str(i),
                vessel_candidate_group_id=group,flag_identity_conflict=True,flag_has_identity_evidence=True,
                identity_imo=imos[i],identity_mmsi=str(i),sar_datetime_utc=dates[i],ais_length_m=lengths[i]))
    frame=pd.DataFrame(rows)
    out=review_identity_history(frame)
    assert out.flag_effective_identity_conflict.tolist()==[False,False,True,True,True,True,True,True]
    eff=effective_observations(frame)
    assert frame.flag_identity_conflict.all()
    assert direct_identity(*eff.iloc[:2].to_dict("records"))==["identity_imo"]
    assert not direct_identity(*eff.iloc[2:4].to_dict("records"))
