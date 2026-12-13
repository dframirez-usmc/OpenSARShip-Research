import pandas as pd
from opensarship.curation_review import build_diagnostics

def test_curation_diagnostics_render(tmp_path):
    obs=pd.DataFrame({"observation_id":["a","b","c"],"ais_true_heading_raw":[90,511,90],
        "status_ais_true_heading_raw":["valid"]*3,"ais_message_id":[1,18,1],
        "ais_length_m":[100,120,150],"ais_width_m":[20,25,30],"mt_length_overall_m":[101,123,155],
        "mt_width_extreme_m":[20,24,33],"sar_manual_length_m":[102,24,149]})
    ang=pd.DataFrame({"observation_id":["a","b","c"],"scene_id":["s","s","t"],"dataset":["OSS1"]*3,
        "product_type":["GRD","GRD","SLC"],"geometry_status":["candidate","control_residual","slc_frame_unverified"],"speed_knots":[5.,2.,6.],"sar_datetime_utc":["2015-01-01","2015-06-01","2016-01-01"],"vessel_candidate_group_id":["g1","g2","g1"],
        "identity_mmsi":["123","234","345"],"identity_imo":["456","567","456"],"flag_identity_conflict":[True,False,True],
        "flag_observation_omitted":[True,False,True],"ais_true_heading_deg":[90,None,90],
        "ais_course_over_ground_deg":[90,90,90],"manual_original_deg":[90,90,180],
        "flag_heading_eligible":[False,False,False],"flag_course_eligible":[False,True,False],
        "flag_manual_orientation_eligible":[False,True,False],"heading_omission_reason":["identity_conflict","heading_unavailable","identity_conflict"],
        "heading_course_true_error_deg":[0,None,0],"heading_manual_axial_error_deg":[0,None,90]})
    geometry=pd.DataFrame({"status":["candidate","control_residual","slc_frame_unverified"],
        "product_type":["GRD","GRD","SLC"],"target_error_px":[1,4,1],"inner_outer_direction_error_deg":[1,2,1],
        "corner_direction_error_deg":[2,3,2],"flag_angular_checks_passed":[True,True,True]})
    build_diagnostics(tmp_path,obs,ang,geometry,None)
    assert pd.read_csv(tmp_path/"course_manual_without_heading.csv").observation_id.tolist()==["b"]
    loss=pd.read_csv(tmp_path/"heading_loss_breakdown.csv")
    assert loss.observations.sum()==3 and "AIS_511_unavailable" in set(loss.heading_source_state)
    groups=pd.read_csv(tmp_path/"identity_conflict_groups.csv")
    assert groups.observations.tolist()==[2] and groups.mmsis.tolist()==[2]
    for name in ("heading_loss_breakdown.png","heading_course_vs_manual.png","identity_identifier_conflicts.png",
                 "dimension_agreement.png","geometry_position_vs_angle.png","geometry_sensitivity_summary.png","identity_chronology.png","motion_threshold_sensitivity.png"):
        assert (tmp_path/name).stat().st_size>0
