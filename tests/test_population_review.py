import pandas as pd
from opensarship import population_review as pr

def test_group_disagreement_is_not_identity_conflict():
    def record(oid,a,m):
        def label(v):return {"informative":True,"classification":{"category":"Cargo","type":v}}
        return {"observation_id":oid,"canonical_observation_id":"c","vessel_candidate_group_id":"v",
                "taxonomy":{"original":{"ais":label(a),"marinetraffic":label(m)}}}
    frame=pr.group_disagreements([record("a","A","X"),record("b","B","X")])
    assert frame.loc[frame.disagreement,"source"].tolist()==["ais","ais"]
    assert frame.loc[frame.disagreement,"level"].tolist()==["type","type"]

def test_temporal_sweep_does_not_relax_other_gates():
    rows=[dict(ais_sar_time_offset_sec=t,angular_mode=mode,geometry_status="candidate",
               flag_vessel_ineligible=False,flag_motion_disagreement=False)
          for t,mode in ((30,"aligned"),(150,"reversed"),(600,"aligned"),(10,"conflict"),(None,"aligned"))]
    sweep=pr.temporal_sweep(pd.DataFrame(rows)).set_index("window_seconds")
    assert sweep.loc[120,"otherwise_eligible_within_window"]==1
    assert sweep.loc[600,"otherwise_eligible_within_window"]==3
    assert sweep.loc[600,"all_known_within_window"]==4
    assert sweep.loc[120,"time_unavailable"]==1

def test_population_dispatch_without_split(tmp_path,monkeypatch):
    import argparse
    from opensarship import diagnostic_cli, split_exports
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v4")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","population"])
    def forbidden(*a,**k):raise AssertionError("No split access")
    monkeypatch.setattr(split_exports,"latest_partition",forbidden)
    monkeypatch.setattr(pr,"build_population_review",lambda root:root/"report")
    assert diagnostic_cli.run_diagnostic(tmp_path,args,parser)==tmp_path/"report"
