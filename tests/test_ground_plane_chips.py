import numpy as np
import pytest
from opensarship.ground_plane_chips import chip_plan,crop_array,angular_distance,axial_distance
from opensarship.ground_plane import square_transform,transform_points,resample
from opensarship.ground_plane_review import conditional_angles,pairing

def record():
    t,n=square_transform((101,101),[4,14],10)
    a,m=resample(np.ones((101,101)),t,n)
    p={k:transform_points(t,v).tolist() for k,v in {"head":[37,48],"tail":[62,52],"center":[50,50]}.items()}
    return {"points":p,"transform":t.tolist(),"inverse":np.linalg.inv(t).tolist(),"native_shape":[101,101],
            "output_shape":[n,n],"gsd_m":10,"derived_angles":{"H":300,"C":120,"M":120}},a,m

def test_compact_crop():
    r,a,m=record();p=chip_plan(r);c=crop_array(a,p);mask=crop_array(m,p)
    assert p["side"]<a.shape[0] and c.shape==mask.shape==(p["side"],p["side"])
    assert np.allclose(p["points"]["center"],[(p["side"]-1)/2]*2)
    assert np.allclose(np.asarray(p["transform"])[:2,:2],np.asarray(r["transform"])[:2,:2])
    assert p["padding_fraction"]==pytest.approx(1-mask.mean())
    assert np.allclose(transform_points(np.array(p["inverse"]),p["points"]["head"]),[37,48])
    assert mask.any() and p["endpoint_margin_px"]>=1

def test_crop_parity_and_padding():
    a=np.arange(36).reshape(6,6);p={"start":-1,"side":8}
    out=crop_array(a,p);assert np.array_equal(out[1:-1,1:-1],a)
    assert np.all(out[[0,-1]]==0)
    r,_,_=record();q=chip_plan(r,basis="euclidean")
    assert q["side"]>=chip_plan(r)["side"]
    r["points"].pop("head")
    with pytest.raises(ValueError,match="Registered endpoints"):chip_plan(r)

def test_conditional_manual_not_accepted():
    r,_,_=record();row={"orientation_record":{"ais_true_heading_deg":300,"ais_course_over_ground_deg":120},"ais_speed_over_ground_knots":5}
    a=conditional_angles(r,row)
    assert a["M_star_conditional"]==300 and a["conditional_heading_conflict"] and a["candidate_only"]
    assert angular_distance(359,1)==2 and axial_distance(0,179)==1

def test_pairing_overlap_and_identity():
    s={"scene_id":"S1A_IW_SLC__1SDH_20141102T174053_20141102T174113_003106_003902_C1A4","product_type":"SLC","observation_id":"s","identity_mmsi":123456789,"sar_latitude":22.,"sar_longitude":113.}
    g={**s,"scene_id":"S1A_IW_GRDH_1SDH_20141102T174053_20141102T174113_003106_003902_717C","product_type":"GRD","observation_id":"g"}
    p=pairing([s,g]);assert len(p)==1 and p[0]["near_simultaneous_candidate"] and p[0]["scene_overlap_seconds"]==20
    assert p[0]["donor_status"]=="review_only_no_copy"
    assert pairing([s,{**g,"identity_mmsi":987654321}])==[]


def test_registered_native_sizing_rule():
    from opensarship.ground_plane_review import native_stats
    row={"observation_id":"s","scene_id":"scene","product_type":"SLC","sar_head_x":10,"sar_head_y":2,"sar_tail_x":0,"sar_tail_y":0,"range_pixel_spacing_m":2.,"azimuth_pixel_spacing_m":14.,"sar_incidence_angle_deg":30.,"sar_manual_length_m":50.}
    im={"characterization":{"image_width_px":41,"image_height_px":41}}
    result=native_stats(row,im)
    assert result["exact_native_rule"] and result["inferred_native_side"]==41
    assert result["endpoint_ground_length_m"]==pytest.approx(np.hypot(40,28))
