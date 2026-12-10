"""Synthetic, local-only geometry review and native decoding regression tests."""
from io import BytesIO
import math
import numpy as np
import pandas as pd
import pytest
import tifffile
from PIL import Image
from opensarship import geometry_review as review
from opensarship import image_geometry as geo
from opensarship import split_exports as sx


def png_bytes():
    buffer=BytesIO()
    Image.fromarray(np.arange(120,dtype=np.uint8).reshape(10,12)).save(buffer,format="PNG")
    return buffer.getvalue()


def test_display_formats_and_axes():
    a,note=review.decode_display(png_bytes(),"PNG","Patch_Uint8")
    assert a.shape==(10,12) and a[0,0]==0 and a[-1,-1]==pytest.approx(119/255)
    buffer=BytesIO()
    rgb=np.zeros((10,12,3),dtype=np.uint8);rgb[0,0]=[255,10,30]
    Image.fromarray(rgb).save(buffer,format="PNG")
    displayed,note=review.decode_display(buffer.getvalue(),"PNG","Patch_RGB")
    assert np.array_equal(displayed,rgb)
    buffer=BytesIO()
    values=np.arange(120,dtype=np.float32).reshape(10,12)
    tifffile.imwrite(buffer,(values+1j*values).astype(np.complex64),metadata={"axes":"YX"})
    displayed,note=review.decode_display(buffer.getvalue(),"TIFF","Patch")
    assert displayed.shape==(10,12) and "complex magnitude" in note
    assert displayed[0,0]==0 and displayed[-1,-1]==1
    buffer=BytesIO()
    tifffile.imwrite(buffer,np.stack([values,2*values]),metadata={"axes":"SYX"},photometric="minisblack")
    displayed,note=review.decode_display(buffer.getvalue(),"TIFF","Patch_Cal")
    assert displayed.shape==(10,12) and "band RMS" in note
    with pytest.raises(ValueError,match="signature"):
        review.decode_display(png_bytes(),"TIFF","Patch_RGB")


def fixture_row(root,oid,split):
    path=root/"dataset"/(oid+".tif");path.parent.mkdir(exist_ok=True)
    path.write_bytes(png_bytes()) # deliberately misleading extension
    b={"image_representation":"Patch_Uint8","resolved_polarization":"VV","flag_image_usable":True,
       "source_dataset":"OpenSARShip-1","file_sha256":geo.sha256_file(path)}
    image={"image_id":oid+"-image","path":path.name,"benchmark":b,
           "characterization":{"image_format":"PNG","decode_status":"ok","image_width_px":12,"image_height_px":10},
           "geometry":{"flag_patch_shape_match":True,"xml_shape_status":"extent"}}
    scene="S1A_IW_GRDH_1SDV_20150823T221233_20150823T221258_007396_00A2CA_54D0"
    row={"observation_id":oid,"scene_id":scene,"split":split,"product_type":"GRD","metadata_pass":"ASCENDING",
         "center_x":106,"center_y":205,"sar_upper_left_x":100,"sar_upper_left_y":200,
         "sar_lower_right_x":112,"sar_lower_right_y":210,"sar_head_x":103,"sar_head_y":205,
         "sar_tail_x":109,"sar_tail_y":205,"ais_true_heading_deg":90.,"ais_course_over_ground_deg":180.,
         "ais_speed_over_ground_knots":5.,"sar_north_direction_deg":0.,"sar_chip_direction_deg":-90.,
         "reconstruction_record":{"object_status":"ship_candidate_not_independently_verified"},"image_records":[image]}
    g={"observation_id":oid,"scene_id":scene,"split":split,"status":"candidate",
       "j_east_per_x":10.,"j_east_per_y":0.,"j_north_per_x":0.,"j_north_per_y":-10.,
       "candidate_north_image_deg":0.,"candidate_ais_image_heading_deg":90.,
       "candidate_ais_image_course_deg":180.,"target_error_px":.3}
    return row,g


def test_bearings_reversal_and_anchor(tmp_path):
    row,g=fixture_row(tmp_path,"a","train")
    b=review.bearings(row,g)
    assert b["heading_manual_directed_error_deg"]==180
    assert b["heading_manual_axial_error_deg"]==0
    assert b["heading_plus_180_error_deg"]==0
    assert b["course_minus_heading_image_deg"]==90
    assert review.direction_vector(90,3)==pytest.approx((3,0))
    assert review.direction_vector(0,3)==pytest.approx((0,-3))
    assert review.anchor(row,row["image_records"][0],12,10)[:2]==(6,5)
    row["image_records"][0]["benchmark"]["image_representation"]="Standalone_Uint8"
    assert review.anchor(row,row["image_records"][0],12,10)[:2]==(5.5,4.5)
    g["status"]="slc_frame_unverified"
    assert "withheld" in review.bearings(row,g)["geometry_basis"]
    g["status"]="control_residual"
    assert review.bearings(row,g)["heading_image_deg"] is None
    assert review.bearings(row,g)["heading_true_deg"]==90


def test_stratification_reproducible(tmp_path):
    rows=[];gs={}
    for i in range(4):
        row,g=fixture_row(tmp_path,str(i),"train");rows.append(row);gs[str(i)]=g
    groups=review.strata(rows,gs)
    assert len(groups)==1
    a,c=review.stratified_sample(groups,42,2)
    b,_=review.stratified_sample(review.strata(list(reversed(rows)),gs),42,2)
    assert [r[1]["observation_id"] for r in a]==[r[1]["observation_id"] for r in b]
    assert len({r[1]["observation_id"] for r in a})==2 and c[0]["eligible_images"]==4


def test_end_to_end_local_png_review(tmp_path):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    a,ga=fixture_row(tmp_path,"a","train")
    b,gb=fixture_row(tmp_path,"b","test")
    table,cols=sx.parquet_table(pd.DataFrame([a,b]))
    identity={"fixture":"visual-review"}
    inputs=tmp_path/"inputs"/sx.digest(identity);inputs.mkdir(parents=True)
    counts={}
    for split in ("train","test"):
        sub=table.filter(pc.equal(table["split"],split));pq.write_table(sub,inputs/(split+".parquet"))
        counts[split]={"observations":len(sub),"membership_sha256":sx.membership_digest(sub["observation_id"].to_pylist())}
    sx.write_json(inputs/"manifest.json",{"schema":sx.SCHEMA,"identity":identity,"identity_sha256":inputs.name,
        "counts":counts,"json_columns":cols,"files":{p.name:geo.sha256_file(p) for p in inputs.iterdir()}})
    gi={"input_identity_sha256":inputs.name,"input_manifest_sha256":geo.sha256_file(inputs/"manifest.json")}
    gd=tmp_path/"geom"/sx.digest(gi);gd.mkdir(parents=True)
    pd.DataFrame([ga,gb]).to_parquet(gd/"geometry_candidates.parquet",index=False)
    sx.write_json(gd/"manifest.json",{"schema":geo.SCHEMA,"identity":gi,"identity_sha256":gd.name,
        "candidate_only":True,"files":{p.name:geo.sha256_file(p) for p in gd.iterdir()}})
    dest=review.create_review(tmp_path,inputs,gd)
    summary=sx.read_json(dest/"summary.json")
    assert summary["selected_images"]==summary["rendered_images"]==summary["pages"]==1
    index=pd.read_csv(dest/"review_index.csv")
    assert index.observation_id.tolist()==["a"] and index.heading_plus_180_error_deg.tolist()==[0.]
    assert summary["grid_images"]==1
    assert index.flag_directional_vqa_eligible.tolist()==[False]
    assert index.grid_step_m.tolist()==[100.]
    assert index.manual_relative_image_heading_180_deg.tolist()==[0.]
    with Image.open(dest/"geometry_review_001.png") as im: im.verify()
    assert review.create_review(tmp_path,inputs,gd)==dest
    sx.verify_manifest(dest,review.SCHEMA)
    assert geo.sha256_file(inputs/"manifest.json")==gi["input_manifest_sha256"]



def test_flat_sea_preview(tmp_path):
    row,g=fixture_row(tmp_path,"a","train")
    a=np.arange(120,dtype=np.float32).reshape(10,12)/119
    out=tmp_path/"slc.png"
    review.render_ground_preview([(a,{"sample_number":1},np.array([5.,15.]),2.5)],out)
    with Image.open(out) as im: im.verify()
