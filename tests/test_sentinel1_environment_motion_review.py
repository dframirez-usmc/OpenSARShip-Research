"""Motion vector convention, diagnostic gates, lineage and deterministic replay."""
import json
import math
import pytest

from opensarship import vtor_canonical
from opensarship.sentinel1 import environment_motion_review as m, environment_context as e, environment_corpus as c, snapshots, spatial_vtor as sv
from test_sentinel1_environment_corpus import fixture


def inputs():
    o=dict(observation_id="o",scene_id="s",omitted=False,evidence_json=json.dumps(dict(flag_identity_conflict=False)))
    a=dict(ais_record_id="a",ais_datetime_utc="2015-01-01T00:00:00Z",heading_deg=0.,course_deg=60.,speed_knots=6.)
    t=dict(position_id="p",time_basis="reported_sar_within_sensing",sar_time_utc=a["ais_datetime_utc"],sample_time_utc=a["ais_datetime_utc"])
    w=dict(status="same_cell_temporal_interpolation",speed_m_s=5.,direction_deg=270.)
    c=dict(status="same_cell_temporal_interpolation",eastward_m_s=2.,northward_m_s=0.,speed_m_s=2.,direction_deg=90.,max_vector_delta_4h_m_s=.1)
    return o,a,t,w,c


def test_vector_subtraction_and_excursion():
    o,a,t,w,c=inputs();r=m.evaluate(o,a,t,w,c)
    assert r["status"]=="water_relative_course_diagnostic"
    assert r["ground_heading_difference_deg"]==60.
    assert r["relative_heading_difference_deg"]<45
    assert r["transition"]=="conflict_reduced_below_gate"
    assert r["sensitivity"]=="below_gate_across_excursion"
    assert r["wind_relative_to_heading_deg"]==-90.
    assert r["relative_eastward_m_s"]==pytest.approx(6*m.KNOT_M_S*math.sin(math.radians(60))-2)
    assert m.evaluate(o,a,t,w,dict(c,max_vector_delta_4h_m_s=4.))["sensitivity"]=="gate_sensitive_to_excursion"
    assert m.evaluate(o,dict(a,heading_deg=511.),t,w,c)["status"]=="reported_ais_motion_unavailable"
    assert m.evaluate(o,dict(a,speed_knots=1.),t,w,c)["status"]=="low_ground_speed_review"
    assert m.evaluate(o,a,dict(t,time_basis="catalogue_scene_midpoint"),w,c)["status"]=="time_support_review"
    assert m.evaluate(o,dict(a,ais_datetime_utc="2015-01-01T00:02:01Z"),t,w,c)["status"]=="time_support_review"
    assert m.evaluate(dict(o,evidence_json="{}"),a,t,w,c)["status"]=="identity_conflict_or_unavailable_review"
    assert m.evaluate(dict(o,omitted=None),a,t,w,c)["omission_status"]=="canonical_eligibility_unevaluated"
    assert m.evaluate(dict(o,omitted=None),a,t,w,c)["status"]=="water_relative_course_diagnostic"
    assert m.evaluate(dict(o,omitted=True),a,t,w,c)["status"]=="explicit_omission_review"
    assert m.evaluate(o,a,t,w,dict(c,status="only_within_4h_review"))["status"]=="primary_current_unavailable"


def test_motion_review_roster_and_replay(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    _,t=m.pilot.read_plan(root,plan)
    obs=[dict(observation_id=r["observation_id"],scene_id=r["scene_id"],xml_record_id=r["observation_id"],
        omitted=None,evidence_json='{"flag_identity_conflict":false}') for r in t["observation_targets"]]
    ais=[dict(observation_id=r["observation_id"],xml_record_id=r["observation_id"],ais_record_id=r["observation_id"],
        ais_datetime_utc=r["sar_time_utc"],heading_deg=0.,course_deg=60.,speed_knots=10.) for r in t["observation_targets"]]
    specs=dict(observations="observation_id:s scene_id:s xml_record_id:s omitted:b evidence_json:s",
        ais_records="observation_id:s xml_record_id:s ais_record_id:s ais_datetime_utc:s heading_deg:f course_deg:f speed_knots:f")
    canonical,_=snapshots.publish(root,("enhancements","vtor","canonical",vtor_canonical.VERSION),
        vtor_canonical.SCHEMA,{},specs,dict(observations=obs,ais_records=ais),{})
    # Publish the fixture plan with real canonical parent, then use real corpus acquisition.
    plan,_=snapshots.publish(root,e.PLAN_FAMILY,e.PLAN_SCHEMA,dict(policy=e.PLAN_POLICY,canonical=m.ov.ref(root,canonical)),
        e.PLAN_SPECS,t,{})
    out,_=c.run(root,plan,version="202611",mode="download",downloader=fake)
    result,s=m.run(root,out)
    assert s["observations"]==2 and s["diagnostic_rows"]==1
    assert s["omission_status"]=={"canonical_eligibility_unevaluated":2}
    assert s["diagnostic_omission_status"]=={"canonical_eligibility_unevaluated":1}
    assert s["status"]["primary_current_unavailable"]==1
    assert m.run(root,out)==(result,s)
    assert len(sv.rows(result,"motion_review"))==2 and s["promoted_labels"]==0
    (canonical/"ais_records.parquet").write_bytes(b"tamper")
    with pytest.raises(ValueError):m.run(root,out)
