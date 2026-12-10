"""Synthetic coordinate-frame tests, without local images or network."""
import math
import numpy as np
import pandas as pd
import pytest
from opensarship import image_geometry as g
from opensarship import split_exports as sx


@pytest.mark.parametrize("bearing,j,expected",[
    (0,[[10,0],[0,-10]],0),
    (90,[[10,0],[0,-10]],90),
    (180,[[10,0],[0,-10]],180),
    (270,[[10,0],[0,-10]],270),
    (0,[[0,10],[10,0]],90),
    (90,[[0,10],[10,0]],180),
    (90,[[-10,0],[0,-10]],270),
    (45,[[5,0],[0,-10]],math.degrees(math.atan2(2,1))),
])
def test_direction(bearing,j,expected):
    assert g.circular_error(g.geographic_to_image(bearing,j),expected)<1e-9


def test_invalid_transform():
    with pytest.raises(ValueError,match="Singular"):
        g.geographic_to_image(0,[[1,2],[2,4]])
    with pytest.raises(ValueError,match="Invalid geographic"):
        g.geographic_to_image(511,np.eye(2))


def synthetic_rows():
    # Small equatorial raster, 10m square pixels, x east, y south.
    w=h=10001
    lat_m=math.pi/180*6335439.327
    lon_m=math.pi/180*6378137.
    def ll(x,y): return (-(y-5000)*10/lat_m,(x-5000)*10/lon_m)
    corner={}
    for key,(x,y) in zip(g.CORNERS,[(0,0),(w-1,0),(0,h-1),(w-1,h-1)]):
        lat,lon=ll(x,y)
        corner.update({f"metadata_{key}_lat_deg":lat,f"metadata_{key}_long_deg":lon})
    rows=[]
    for x in range(3000,7001,500):
        for y in range(3000,7001,500):
            lat,lon=ll(x,y)
            rows.append(dict(observation_id=f"{x}_{y}",split="test" if x==5000 else "train",scene_id="synthetic",
                product_type="GRD",center_x=x,center_y=y,sar_latitude=lat,sar_longitude=lon,
                metadata_raster_width_px=w,metadata_raster_height_px=h,
                range_pixel_spacing_m=10.,azimuth_pixel_spacing_m=10.,sar_incidence_angle_deg=35.,
                sar_north_direction_deg=0.,ais_true_heading_deg=90.,ais_course_over_ground_deg=180.,
                sar_head_x=1,sar_head_y=0,sar_tail_x=0,sar_tail_y=0,
                reconstruction_record={"object_status":"ship_candidate_not_independently_verified"},
                image_records=[{"benchmark":{"image_representation":"Patch_Uint8","flag_image_usable":True},
                                "geometry":{"flag_patch_shape_match":True,"xml_shape_status":"extent"}}],
                **corner))
    return rows


def test_local_candidate_and_target_independence():
    rows=synthetic_rows()
    result,scenes=g.analyze(pd.DataFrame(rows))
    target=next(r for r in result if r["observation_id"]=="5000_5000")
    assert scenes[0]["corner_model_resolved"]
    assert target["status"]=="candidate"
    assert target["target_error_px"]<.01
    assert g.circular_error(target["candidate_north_image_deg"],0)<.01
    assert g.circular_error(target["candidate_ais_image_heading_deg"],90)<.01
    assert g.circular_error(target["candidate_ais_image_course_deg"],180)<.01
    assert "manual_heading_error_deg" not in target
    assert target["candidate_heading_images"]==1
    for row in rows:
        row["ais_true_heading_deg"]=270.
        row["sar_head_x"]=-1
    updated,_=g.analyze(pd.DataFrame(rows))
    assert [r["status"] for r in result]==[r["status"] for r in updated]
    assert [r.get("candidate_north_image_deg") for r in result]==[r.get("candidate_north_image_deg") for r in updated]
    assert g.circular_error(next(r for r in updated if r["observation_id"]=="5000_5000")["candidate_ais_image_heading_deg"],270)<.01


def test_rejection_and_slc_holdback():
    rows=synthetic_rows()
    # Preserve ground scale after SLC projection; SLC must still be withheld.
    for row in rows:
        row.update(product_type="SLC",range_pixel_spacing_m=10*math.sin(math.radians(35)))
    records,_=g.analyze(pd.DataFrame(rows))
    target=next(r for r in records if r["observation_id"]=="5000_5000")
    assert target["status"]=="slc_frame_unverified"
    assert "candidate_ais_image_heading_deg" not in target
    sparse,_=g.analyze(pd.DataFrame(rows[:8]))
    assert all(r["status"]=="too_few_neighbors" for r in sparse)
    rows=synthetic_rows()
    target=next(r for r in rows if r["observation_id"]=="5000_5000")
    target["sar_latitude"]+=.001
    records,_=g.analyze(pd.DataFrame(rows))
    assert next(r for r in records if r["observation_id"]=="5000_5000")["status"]=="control_residual"


def test_build_candidate_artifact(tmp_path):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    table,cols=sx.parquet_table(pd.DataFrame(synthetic_rows()))
    identity={"test":"geometry-fixture"}
    dest=tmp_path/"inputs"/sx.digest(identity)
    dest.mkdir(parents=True)
    counts={}
    for split in ("train","test"):
        sub=table.filter(pc.equal(table["split"],split))
        pq.write_table(sub,dest/(split+".parquet"))
        counts[split]={"observations":len(sub),"images":len(sub),
                       "membership_sha256":sx.membership_digest(sub["observation_id"].to_pylist())}
    sx.write_json(dest/"manifest.json",{"schema":sx.SCHEMA,"identity":identity,"identity_sha256":dest.name,
        "counts":counts,"json_columns":cols,"files":{p.name:g.sha256_file(p) for p in dest.iterdir()}})
    out=g.build_geometry(tmp_path,dest)
    manifest=sx.verify_manifest(out,g.SCHEMA)
    assert manifest["candidate_only"]
    report=sx.read_json(out/"summary.json")
    assert report["scene_count"]==1
    assert report["partitions"]["test"]["metrics"]["candidate_geometry"]>0
    assert pq.read_table(out/"geometry_candidates.parquet").num_rows==81
    assert g.build_geometry(tmp_path,dest)==out
