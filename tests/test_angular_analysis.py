"""Circular agreement, physical grids and candidate-only report regression tests."""
import math
import numpy as np
import pandas as pd
import pytest
from opensarship import angular_analysis as aa, metric_grid as mg
from opensarship import split_exports as sx
from opensarship import image_geometry as geo
from test_geometry_review import fixture_row


@pytest.mark.parametrize("a,h,expected",[(350,10,160),(10,350,200),(180,0,0),(0,180,0),(90,90,180),(None,90,None)])
def test_normalization(a,h,expected):
    assert aa.normalized(a,h)==expected


@pytest.mark.parametrize("angle,expected",[(0,"aligned_0_15"),(-14.9,"aligned_0_15"),(15,"offset_15_45"),(45,"offset_45_75"),(90,"perpendicular_75_105"),(105,"offset_105_135"),(135,"offset_135_165"),(165,"reversed_165_180"),(-180,"reversed_165_180"),(None,None)])
def test_buckets(angle,expected):
    assert aa.bucket(angle)==expected


def test_metrics_do_not_duplicate_images(tmp_path):
    row,g=fixture_row(tmp_path,"a","train")
    row["ais_speed_over_ground_knots"]=.2
    row["ais_navigation_status_code"]=1
    row["derived_ais_sar_time_offset_sec"]=-100
    record=aa.make_record(row,g)
    assert record["manual_relative_image_heading_180_deg"]==0
    assert record["true_course_heading_bucket"]=="perpendicular_75_105"
    assert record["image_manual_heading_bucket"]=="reversed_165_180"
    assert record["speed_bin"]=="0_to_0.5"
    assert record["nav_group"]=="anchored_or_moored"
    assert record["time_offset_bin"]=="30_to_120s"
    g["status"]="control_residual"
    rejected=aa.make_record(row,g)
    assert rejected["image_manual_heading_delta_deg"] is None
    assert rejected["true_course_heading_delta_deg"]==90
    summary=aa.summarize([record,rejected])
    metrics=aa.public_metrics(summary)
    assert set(metrics)<=aa.allowed_metric_keys()
    assert metrics["angular_all_true_course_heading_n"]==2
    assert metrics["angular_GRD_candidate_image_manual_heading_n"]==1


def test_metric_grid_spacing_and_refusal():
    j=np.array([[10,0],[0,-10.]])
    lines,step=mg.grid_segments(j,41,41,20,20,100)
    assert step==100
    assert len(lines)==10
    for a,b in lines:
        u,v=j@(a-[20,20]),j@(b-[20,20])
        assert any(abs(u[i]-v[i])<1e-8 and abs(u[i]/100-round(u[i]/100))<1e-8 for i in (0,1))
    j=np.array([[3.,2.],[1.,-16.]])
    lines,_=mg.grid_segments(j,80,80,40,40,100)
    assert lines
    for a,b in lines:
        u,v=j@(a-[40,40]),j@(b-[40,40])
        assert min(abs(u-v))<1e-7
        assert all(-.500001<=x<=79.500001 for x in [*a,*b])
    row={"product_type":"SLC","range_pixel_spacing_m":2.5,"azimuth_pixel_spacing_m":15,"sar_incidence_angle_deg":30}
    g={"status":"control_residual"}
    assert mg.grid_transform(row,g,False)[0] is None
    transform,basis=mg.grid_transform(row,g,True)
    assert np.allclose(transform,np.diag([5.,15.]))
    assert "flat-sea" in basis


def test_local_angular_artifact(tmp_path):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    a,ga=fixture_row(tmp_path,"a","train")
    b,gb=fixture_row(tmp_path,"b","test")
    table,cols=sx.parquet_table(pd.DataFrame([a,b]))
    identity={"fixture":"angular-review"}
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
    dest=aa.build_angular_analysis(tmp_path,inputs,gd)
    report=sx.read_json(dest/"summary.json")
    assert report["input_observations"]==1 and report["split"]=="train"
    assert pq.read_table(dest/"observation_angles.parquet")["observation_id"].to_pylist()==["a"]
    assert report["metrics"]["angular_GRD_candidate_image_manual_heading_reversed_165_180"]==1
    from PIL import Image
    for p in dest.glob("*.png"):
        with Image.open(p) as im: im.verify()
    assert aa.build_angular_analysis(tmp_path,inputs,gd)==dest
