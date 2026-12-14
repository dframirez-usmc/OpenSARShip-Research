import numpy as np
import pytest
from opensarship.ground_plane_quality import quality_plan,crop_rectangle,CropWithheld,geo_candidates
from opensarship.ground_plane import square_transform,transform_points,resample

def fixture(shape=(61,61),spacing=(4,14),ends=((20,30),(40,30))):
    t,n=square_transform(shape,spacing,10)
    a,m=resample(np.arange(np.prod(shape)).reshape(shape),t,n)
    center=[(shape[1]-1)/2,(shape[0]-1)/2]
    pts={k:transform_points(t,v).tolist() for k,v in zip(("head","tail","center"),[*ends,center])}
    return {"points":pts,"transform":t.tolist(),"inverse":np.linalg.inv(t).tolist(),"native_shape":list(shape),"output_shape":[n,n],"gsd_m":10},a,m

def test_square_or_rectangle_preserves_transform():
    r,a,m=fixture(ends=((30,20),(30,40)))
    p=quality_plan(r,m);c=crop_rectangle(a,p);mask=crop_rectangle(m,p)
    assert p["kind"]=="rectangle" and p["aspect_ratio"]<=2 and mask.mean()>=.9
    assert c.shape==tuple(p["shape"])
    assert np.allclose(np.asarray(p["transform"])[:2,:2],np.asarray(r["transform"])[:2,:2])
    assert np.allclose(transform_points(np.asarray(p["inverse"]),p["points"]["head"]),[30,20])

def test_small_target_withheld():
    r,a,m=fixture(ends=((29,30),(31,30)))
    with pytest.raises(CropWithheld,match="target_undersampled"):quality_plan(r,m)

def test_square_retained():
    r,a,m=fixture(ends=((25,30),(35,30)))
    p=quality_plan(r,m)
    assert p["kind"]=="square" and p["padding_fraction"]<=.1

def test_no_valid_guard():
    r,a,m=fixture(ends=((25,30),(35,30)))
    point=np.rint(r["points"]["head"]).astype(int);m[point[1],point[0]]=False
    with pytest.raises(CropWithheld,match="target_guard"):quality_plan(r,m)

def test_large_target_cannot_fit():
    r,a,m=fixture(ends=((30,0),(30,60)))
    with pytest.raises(CropWithheld):quality_plan(r,m)

def test_mask_integrity_is_not_scientific_withhold():
    r,a,m=fixture()
    with pytest.raises(ValueError,match="Invalid source mask"):quality_plan(r,m[:-1])

def test_location_only_not_donor_approval():
    s={"scene_id":"S1A_IW_SLC__1SDH_20141102T174053_20141102T174113_003106_003902_C1A4","product_type":"SLC","observation_id":"s","sar_latitude":22.,"sar_longitude":113.,"sar_datetime_utc":"2014-11-02T17:41:00Z"}
    g={**s,"scene_id":"S1A_IW_GRDH_1SDH_20141102T174053_20141102T174113_003106_003902_717C","product_type":"GRD","observation_id":"g"}
    p=geo_candidates([s,g])[0]
    assert p["location_review_candidate"] and p["identity_agreement"]=="" and p["donor_status"]=="review_only_no_copy"
    q=geo_candidates([{**s,"identity_mmsi":123456789},{**g,"identity_mmsi":987654321}])[0]
    assert q["identity_conflict"] and not q["location_review_candidate"]
