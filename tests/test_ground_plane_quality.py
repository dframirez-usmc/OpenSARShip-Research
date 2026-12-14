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
    assert p["kind"]=="rectangle" and p["aspect_ratio"]<=2 and mask.all()
    assert c.shape==tuple(p["shape"])
    assert np.allclose(np.asarray(p["transform"])[:2,:2],np.asarray(r["transform"])[:2,:2])
    assert np.allclose(transform_points(np.asarray(p["inverse"]),p["points"]["head"]),[30,20])

def test_small_target_accepted_if_border_valid():
    r,a,m=fixture(ends=((29,30),(31,30)))
    p=quality_plan(r,m)
    assert p["target_length_px"]<3 and min(p["context_margins_px"].values())>=2

def test_square_retained():
    r,a,m=fixture(ends=((25,30),(35,30)))
    p=quality_plan(r,m)
    assert p["shape"][1]==np.count_nonzero(m.any(axis=0)) and p["padding_fraction"]==0
    assert p["shape"][1]<=p["shape"][0]<=2*p["shape"][1]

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


@pytest.mark.parametrize("deep_root", [False, True], ids=["normal", "long"])
def test_quality_product_actual_tiff_and_reuse(tmp_path,monkeypatch,deep_root):
    import pandas as pd
    import tifffile
    from opensarship import ground_plane_quality as q, acquisition as acq
    # Simulate deeply nested Windows workspaces without changing the test runner or OS policy.
    root=tmp_path/("workspace-"+("x"*100)) if deep_root else tmp_path
    fsroot=acq.filesystem_path(root);fsroot.mkdir(parents=True,exist_ok=True)
    from opensarship.split_exports import digest,write_json,read_json,SCHEMA
    from opensarship.pipeline import sha256_file
    from opensarship.ground_plane_manifest import SCHEMA as GS,verify_ground_manifest
    identity={"fixture":"input"};inputs=fsroot/digest(identity);inputs.mkdir()
    (inputs/"all.parquet").write_bytes(b"synthetic")
    write_json(inputs/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":inputs.name,
               "files":{"all.parquet":sha256_file(inputs/"all.parquet")}})
    si={"input_manifest":sha256_file(inputs/"manifest.json")};source=fsroot/digest(si);source.mkdir();(source/"rasters").mkdir()
    records=[];rows=[]
    for iid,ends in (("good",((30,20),(30,40))),("small",((30,0),(30,60)))):
        r,a,m=fixture(ends=ends);name=digest({"image_id":iid})
        raster="rasters/"+name+".tif";mask="rasters/"+name+"_mask.tif"
        tifffile.imwrite(source/raster,a);tifffile.imwrite(source/mask,m.astype(np.uint8))
        r.update(image_id=iid,observation_id=iid,status="candidate",representation="Patch_Uint8",raster=raster,mask=mask,
                 derived_sha256=sha256_file(source/raster),mask_sha256=sha256_file(source/mask),derived_angles={},padding_fraction=float(1-m.mean()))
        records.append(r);rows.append({"observation_id":iid,"product_type":"SLC","image_records":[{"image_id":iid}]})
    write_json(source/"records.json",records);write_json(source/"summary.json",{"counts":{"candidate":2}})
    (source/"review_index.csv").write_text("image_id\ngood\nsmall\n")
    write_json(source/"manifest.json",{"schema":GS,"identity":si,"identity_sha256":source.name,
               "files":{p.relative_to(source).as_posix():sha256_file(p) for p in source.rglob("*") if p.is_file()}})
    before=sha256_file(source/"manifest.json")
    monkeypatch.setattr(q,"read_partition",lambda *a:(pd.DataFrame(rows),None))
    dest,s=q.build_quality(root,inputs,source)
    assert s["counts"]=={"candidate":1,"withheld":1} and s["crop_kinds"]=={"rectangle":1}
    verify_ground_manifest(dest)
    z,small=read_json(dest/"records.json")
    assert z["output_shape"]==list(tifffile.imread(dest/z["raster"]).shape)
    assert tifffile.imread(dest/z["mask"]).all() and z["padding_fraction"]==0.0
    assert q.verify_quality_pixels(dest)==1
    assert small["reason"]=="target_guard_outside_valid_mask" and "raster" not in small and small["native_fallback_retained"]
    assert not small["flag_compact_vqa_geometry_eligible"] and small["debug_raster"] and tifffile.imread(dest/small["debug_mask"]).all()
    assert s["debug_saved_images"]==1 and s["vqa_geometry_eligible_images"]==1
    assert q.build_quality(root,inputs,source)==(dest,s)
    if deep_root:
        assert acq.path_units(dest/small["debug_raster"])>260
    # Ordinary paths supplied by external callers must also verify correctly.
    from pathlib import Path
    assert q.verify_quality_pixels(Path(acq.ordinary_path(dest)))==1
    assert not list(dest.parent.glob(".stage-*"))
    assert sha256_file(source/"manifest.json")==before


def test_enhancements_opt_in_order(tmp_path,monkeypatch):
    from opensarship import enhancements as en, ground_plane_quality as q
    calls=[]
    for name in ("generate_vessel_taxonomy","generate_observation_reconstruction","build_orientation","build_omissions"):
        monkeypatch.setattr(en,name,lambda *a,_name=name,**kw:(calls.append(_name) or (tmp_path,{})))
    monkeypatch.setattr(q,"run",lambda root,version:(calls.append(version) or {"ground_plane_quality":(root,{})}))
    assert "ground_plane_quality" not in en.build_enhancements(tmp_path)
    assert len(calls)==4
    calls.clear()
    assert "ground_plane_quality" in en.build_enhancements(tmp_path,ground_plane=True,enhancement_version="unsplit_v1")
    assert calls==["generate_vessel_taxonomy","generate_observation_reconstruction","build_orientation","build_omissions","unsplit_v1"]


def test_strict_fractional_endpoint_border_and_no_padding():
    r,a,m=fixture(ends=((30,20),(30,40)))
    p=quality_plan(r,m);h,w=p["shape"]
    from opensarship.ground_plane_quality import endpoint_bounds
    lo,hi=endpoint_bounds(p["points"],2)
    assert np.all(lo>=0) and np.all(hi<[w,h])
    assert crop_rectangle(m,p).all() and p["padding_fraction"]==0
    assert h<=2*w
    # Legitimate zero-valued samples are allowed.
    assert not crop_rectangle(np.zeros_like(a),p).any()
    with pytest.raises(ValueError,match="outside source"):crop_rectangle(a,{"shape":[5,5],"start_xy":[-1,0]})

def test_exact_minimum_border_not_arbitrary_six_pixels():
    # Horizontal segment with integer y; a five-pixel height supplies exactly two real rows above and below.
    mask=np.zeros((21,21),bool);mask[8:13,5:16]=True
    r={"points":{"head":[8.,10.],"tail":[12.,10.],"center":[10.,10.]},"output_shape":[21,21],
       "native_shape":[21,21],"transform":np.eye(3).tolist(),"gsd_m":10}
    with pytest.raises(CropWithheld,match="aspect") as exc:quality_plan(r,mask)
    assert exc.value.plan["shape"]==[5,11] and crop_rectangle(mask,exc.value.plan).all()

def test_shift_to_avoid_mask_hole():
    mask=np.zeros((41,41),bool);mask[2:40,7:32]=True;mask[2:12,7]=False
    r={"points":{"head":[19.2,17.3],"tail":[20.8,23.7],"center":[20.,20.]},"output_shape":[41,41],
       "native_shape":[41,41],"transform":np.eye(3).tolist(),"gsd_m":10}
    p=quality_plan(r,mask)
    assert p["padding_fraction"]==0 and crop_rectangle(mask,p).all()
    assert p["shape"][1]==25 and p["start_xy"][1]>=12
    assert np.allclose(transform_points(np.asarray(p["inverse"]),p["points"]["head"]),r["points"]["head"])

def test_reject_even_if_one_pixel_border_available():
    mask=np.zeros((21,21),bool);mask[9:12,5:16]=True
    r={"points":{"head":[8.,10.],"tail":[12.,10.],"center":[10.,10.]},"output_shape":[21,21],
       "native_shape":[21,21],"transform":np.eye(3).tolist(),"gsd_m":10}
    with pytest.raises(CropWithheld,match="target_guard"):quality_plan(r,mask)

def test_no_rectangle_when_height_cap_cuts_target_border():
    mask=np.zeros((41,41),bool);mask[:,17:24]=True
    r={"points":{"head":[20.,13.],"tail":[20.,27.],"center":[20.,20.]},"output_shape":[41,41],
       "native_shape":[41,41],"transform":np.eye(3).tolist(),"gsd_m":10}
    with pytest.raises(CropWithheld,match="aspect"):quality_plan(r,mask)


def test_adaptive_full_width_large_square_and_small_rectangle():
    from opensarship.ground_plane_quality import desired_height
    for width,height in ((10,20),(64,64),(40,60)):
        n=160;mask=np.zeros((n,n),bool);x=(n-width)//2;mask[5:155,x:x+width]=True
        r={"points":{"head":[79.,77.],"tail":[81.,83.],"center":[80.,80.]},"output_shape":[n,n],"native_shape":[n,n],"transform":np.eye(3).tolist(),"gsd_m":10}
        p=quality_plan(r,mask)
        assert p["shape"]==[height,width] and p["shape"][0]==desired_height(width)
        assert min(p["context_margins_px"].values())>=2

def test_expand_square_to_preserve_target_border():
    n=160;mask=np.zeros((n,n),bool);mask[:,40:120]=True
    r={"points":{"head":[79.,30.],"tail":[81.,130.]},"output_shape":[n,n],"native_shape":[n,n],"transform":np.eye(3).tolist(),"gsd_m":10}
    p=quality_plan(r,mask)
    assert p["shape"]==[105,80] and min(p["context_margins_px"].values())>=2

def test_native_ground_angle_roundtrip():
    from opensarship.ground_plane_quality import angle_frames
    from opensarship.ground_plane import transform_angle
    t=np.diag([.4,1.4,1.]);native={"H":45.,"M":225.}
    rec={"transform":t.tolist(),"native_angles":native,"derived_angles":{k:transform_angle(t,v) for k,v in native.items()}}
    ca,na,ga=angle_frames(rec,{})
    assert na["M_star_conditional"]==pytest.approx(45.)
    assert ga["M_star_conditional"]==pytest.approx(ga["H"])
    assert ga["H"]!=na["H"]
