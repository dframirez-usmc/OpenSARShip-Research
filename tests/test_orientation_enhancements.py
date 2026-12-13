"""Fixed policy tests and upstream enhancement lineage without a real corpus."""
import numpy as np
import pandas as pd
import pytest
from opensarship import orientation_enhancements as oe, metric_grid as mg
from opensarship import split_exports as sx
from test_geometry_review import fixture_row
from test_image_geometry import synthetic_rows


@pytest.mark.parametrize("manual,speed,course,offset,status,reversed_",[
    (90,8,90,20,"aligned_corroborated",False),
    (270,8,90,20,"reversed_corroborated",True),
    (270,0,180,20,"reversed_heading_manual",True),
    (0,8,90,20,"orientation_conflict",False),
    (270,8,180,20,"reversed_heading_manual",True),
    (270,8,90,121,"reversed_corroborated",True),
    (270,8,90,None,"reversed_corroborated",True),
])
def test_policy(tmp_path,manual,speed,course,offset,status,reversed_):
    row,g=fixture_row(tmp_path,"a","train")
    rad=np.deg2rad(manual)
    row.update(sar_head_x=float(np.sin(rad)),sar_head_y=float(-np.cos(rad)),sar_tail_x=0.,sar_tail_y=0.,
               ais_speed_over_ground_knots=speed,ais_course_over_ground_deg=course,
               derived_ais_sar_time_offset_sec=offset,ais_navigation_status_code=0)
    g["candidate_ais_image_course_deg"]=course
    result=oe.adjudicate(row,g)
    assert result["orientation_status"]==status
    assert result["manual_reversal_proposed"]==reversed_
    assert not result["flag_directional_vqa_eligible"]
    if status.startswith(("aligned","reversed")):
        assert result["manual_proposed_deg"]==pytest.approx(90.)
    else:
        assert result["manual_proposed_deg"] is None


def test_midpoint_nominal_grid(tmp_path):
    row,g=fixture_row(tmp_path,"a","train")
    row.update(range_pixel_spacing_m=10.,azimuth_pixel_spacing_m=10.,center_x=99999.)
    image=row["image_records"][0]
    assert oe.crop_diagnostic(row,image,12,10)=="center_outside_crop"
    assert mg.grid_transform(row,g,False)[0] is None
    j,basis=mg.grid_transform(row,g,False,nominal_supported=True)
    assert np.allclose(j,np.diag([10.,10.])) and "midpoint" in basis
    meta=mg.grid_info(row,g,41,41,20,20,False,100,nominal_supported=True)
    assert meta["grid_step_m"]==100 and meta["grid_j"] is not None


def test_build_before_split(tmp_path,monkeypatch):
    from opensarship import preparation, observation_reconstruction
    rows=synthetic_rows()
    images=[];chars=[];geometry=[];exclusions=[];reconstruction=[]
    for row in rows:
        oid=row["observation_id"];iid=oid+"-image"
        row.update(derived_ais_sar_time_offset_sec=20.,ais_speed_over_ground_knots=0.,
                   sar_upper_left_x=row["center_x"]-5,sar_upper_left_y=row["center_y"]-5,
                   sar_lower_right_x=row["center_x"]+5,sar_lower_right_y=row["center_y"]+5)
        images.append(dict(image_id=iid,observation_id=oid,image_representation="Patch_Uint8"))
        chars.append(dict(image_id=iid,decode_status="ok",image_width_px=10,image_height_px=10))
        geometry.append(dict(image_id=iid,flag_patch_shape_match=True,xml_shape_status="extent"))
        exclusions.append(dict(image_id=iid,flag_research_excluded=False))
        reconstruction.append(dict(observation_id=oid,object_status="ship_candidate_not_independently_verified"))
        row.pop("split");row.pop("image_records");row.pop("reconstruction_record")
    t7={"df_compiled":pd.DataFrame(rows),"df_compiled_images":pd.DataFrame(images)}
    t8={"df_image_characteristics":pd.DataFrame(chars),"df_image_geometry":pd.DataFrame(geometry),
        "df_image_research_eligibility":pd.DataFrame(exclusions)}
    cfg=object()
    monkeypatch.setattr(preparation,"latest_prepared",lambda root:(cfg,None,None))
    monkeypatch.setattr(observation_reconstruction,"load_observation_reconstruction",lambda root:pd.DataFrame(reconstruction))
    monkeypatch.setattr(oe,"load_tables",lambda c,phase,names:{7:t7,8:t8}[phase])
    ident={"fixture":"pre-split"}
    dest=tmp_path/"enhancements/metadata/vessel_orientation/v0.1.0"/sx.digest(ident)
    monkeypatch.setattr(oe,"product_path",lambda root,c:(dest,ident))
    path,summary=oe.build_orientation(tmp_path)
    assert path==dest and summary["observations"]==81 and summary["images"]==81
    assert summary["candidate_count"]>0 and summary["approved_directional_labels"]==0
    assert sum(summary["status_counts"].values())==81
    assert sum(summary["crop_status_counts"].values())==81
    assert "split" not in oe.load_orientation(tmp_path,cfg)[1]
    assert oe.build_orientation(tmp_path)==(path,summary)


def test_sorted_crop_bounds_and_independent_flags(tmp_path):
    row,g=fixture_row(tmp_path,"a","train")
    row.update(sar_upper_left_x=112,sar_lower_right_x=100,
               sar_upper_left_y=210,sar_lower_right_y=200,
               derived_ais_sar_time_offset_sec=400.)
    im=row["image_records"][0]
    crop=oe.crop_registration(row,im,12,10)
    assert crop["crop_status"]=="offset_candidate"
    assert crop["flag_crop_bounds_reordered"] and not crop["flag_crop_axes_verified"]
    assert (crop["crop_center_x_px"],crop["crop_center_y_px"])==(6,5)
    result=oe.adjudicate(row,g)
    assert result["orientation_status"]=="reversed_heading_manual"
    assert result["flag_motion_disagreement"] and result["flag_temporal_disagreement"]
    assert result["flag_heading_manual_disagreement"] is False
    row["ais_true_heading_deg"]=None
    g["status"]="invalid_control";g["candidate_ais_image_heading_deg"]=None
    result=oe.adjudicate(row,g)
    assert result["orientation_status"]=="geometry_unverified" and result["flag_geometry_unverified"]
    assert result["flag_heading_manual_disagreement"] is None

@pytest.mark.parametrize("heading,course,speed,manual,expected",[
    (90,90,2.49,0,(True,False,False)),
    (90,90,2.5,65,(True,True,True)),
    (90,90,2.5,245,(True,True,True)),
    (90,135,2.5,90,(True,True,True)),
    (90,136,2.5,90,(True,False,True)),
    (90,136,2.49,90,(True,False,True)),
    (None,90,2.5,270,(False,True,True)),
    (None,90,2.49,270,(False,False,True)),
    (90,None,None,90,(True,False,True)),
])
def test_independent_directional_policy(tmp_path,heading,course,speed,manual,expected):
    row,g=fixture_row(tmp_path,"a","train")
    rad=np.deg2rad(manual)
    row.update(ais_true_heading_deg=heading,ais_course_over_ground_deg=course,
               ais_speed_over_ground_knots=speed,derived_ais_sar_time_offset_sec=99999.,
               sar_head_x=float(np.sin(rad)),sar_head_y=float(-np.cos(rad)),sar_tail_x=0.,sar_tail_y=0.)
    g.update(candidate_ais_image_heading_deg=heading,candidate_ais_image_course_deg=course)
    result=oe.adjudicate(row,g)
    assert tuple(result[k] for k in ("flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible"))==expected
    assert result["flag_temporal_disagreement"]
    if heading is None and expected[2]: assert result["manual_reference"]==("course" if expected[1] else None)

@pytest.mark.parametrize("status",["candidate","slc_frame_unverified","control_residual"])
def test_manual_only_without_geographic_transform(tmp_path,status):
    row,g=fixture_row(tmp_path,"m","train")
    row.update(ais_true_heading_deg=None,ais_course_over_ground_deg=None)
    g.update(status=status,candidate_ais_image_heading_deg=None,candidate_ais_image_course_deg=None)
    result=oe.adjudicate(row,g)
    assert result["orientation_status"]=="manual_uncorroborated"
    assert result["flag_manual_orientation_eligible"] and result["manual_proposed_deg"]==270
    assert not result["manual_reversal_proposed"]

@pytest.mark.parametrize("heading,course,speed,manual,expected,reason,corrected",[
    (None,90,2.5,270,(False,True,True),None,90),
    (None,90,2.5,0,(False,False,True),"course_manual_conflict",0),
    (None,90,2.5,140,(False,False,True),"course_manual_conflict",140),
    (None,90,2.5,135,(False,True,False),None,None),
    (90,90,5,0,(True,False,False),"course_manual_conflict",None),
    (90,135,5,70,(True,False,True),"course_manual_conflict",70),
    (90,135,5,90,(True,True,True),None,90),
    (90,180,5,270,(True,False,True),"direction_motion_conflict",90),
    (None,90,2.49,270,(False,False,True),"course_low_speed",270),
])
def test_course_manual_veto(tmp_path,heading,course,speed,manual,expected,reason,corrected):
    row,g=fixture_row(tmp_path,"veto","train")
    rad=np.deg2rad(manual)
    row.update(ais_true_heading_deg=heading,ais_course_over_ground_deg=course,ais_speed_over_ground_knots=speed,
        sar_head_x=float(np.sin(rad)),sar_head_y=float(-np.cos(rad)),sar_tail_x=0.,sar_tail_y=0.)
    g.update(candidate_ais_image_heading_deg=heading,candidate_ais_image_course_deg=course)
    result=oe.adjudicate(row,g)
    assert tuple(result[k] for k in ("flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible"))==expected
    assert result["course_omission_reason"]==reason
    if corrected is None: assert result["manual_corrected_deg"] is None
    else: assert result["manual_corrected_deg"]==pytest.approx(corrected)
    if reason=="course_manual_conflict": assert result["flag_course_manual_disagreement"]
    if reason=="course_low_speed": assert result["flag_course_manual_disagreement"] is None
