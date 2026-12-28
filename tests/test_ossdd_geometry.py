"""Independent annotation geometry, uncertainty and durable replay."""
import math
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship.ossdd import geometry as g, vtor as ov, acquisition as source
from opensarship.split_exports import read_json, write_json
from test_ossdd_vtor import prepared


def box(kind, coords, center=(None,None), flags=()):
    return dict(detection_id="d",patch_id="p",file_id="f",source_line=2,instance_index=1,
                annotation_kind=kind,coordinates=coords,center_x=center[0],center_y=center[1],
                geometry_flags=list(flags))


def patch(**kw):
    return dict(dict(source_split="train",complete=True,pair_shape_agrees=True),**kw)


def test_aabb_extents_only():
    r=g.measure(box("aabb",[10,20,30,25]),patch(),10)
    assert (r["extent_x_px"],r["extent_y_px"],r["area_px2"])==(20,5,100)
    assert r["measurement_status"]=="image_space_candidate"
    assert r.get("major_px") is r.get("nominal_major_m") is None
    assert r["axis_status"]=="not_applicable_aabb"


def test_rotated_box_and_conditional_uncertainty():
    t=math.pi/6
    u=(20*math.cos(t),20*math.sin(t)); v=(-5*math.sin(t),5*math.cos(t))
    points=[(50,50),(50+u[0],50+u[1]),(50+v[0],50+v[1]),
            (50+u[0]+v[0],50+u[1]+v[1])]
    r=g.measure(box("rbb",[x for p in points for x in p]),patch(),10)
    assert r["shape_status"]=="rectangle_like"
    assert r["major_px"]==pytest.approx(20)
    assert r["minor_px"]==pytest.approx(5)
    assert r["axial_angle_image_deg"]==pytest.approx(30)
    assert r["aspect_ratio"]==pytest.approx(4)
    assert r["area_px2"]==pytest.approx(100)
    assert r["major_lower_px"]==pytest.approx(20-math.sqrt(2))
    assert r["aspect_lower"] < 4 < r["aspect_upper"]
    assert r["axis_sensitivity_deg"]==pytest.approx(math.degrees(math.asin(math.sqrt(2)/20)))
    assert r["nominal_major_m"]==pytest.approx(200)
    assert r["metric_status"]=="nominal_square_spacing_only"
    assert r.get("verified_major_m") is None


def test_ambiguous_invalid_and_flagged():
    r=g.measure(box("rbb",[0,0,10,0,10,9,0,9]),patch())
    assert r["axis_status"]=="ambiguous_near_square"
    assert r.get("axial_angle_image_deg") is None
    for coords in ([0,0,10,0,10,0,0,9],[0,0,10,0,10,9,5,1],[0,0,10,0,5,0,0,9]):
        r=g.measure(box("rbb",coords),patch())
        assert r["measurement_status"]=="invalid_geometry"
        assert r.get("major_px") is None
    r=g.measure(box("rbb",[0,0,20,0,30,5,10,5]),patch())
    assert r["measurement_status"]=="quadrilateral_diagnostic"
    assert r.get("major_px") is None
    r=g.measure(box("rbb",[0,0,20,0,20,5,0,5],(20,20),("outside",)),patch(complete=False),10)
    assert r["measurement_status"]=="flagged_candidate"
    assert set(r["quality_flags"])=={"incomplete_source_patch","source_geometry_flagged","source_center_disagrees_under_rounding_assumption"}
    assert r["major_px"]==20
    assert r.get("nominal_major_m") is None


def test_component_full_coverage_and_replay(tmp_path,monkeypatch):
    native=prepared(tmp_path,monkeypatch)
    component=Path(ov.run(tmp_path,native)["local"]["component"])
    digest=source.sha256(component/"manifest.json")
    result=g.build(tmp_path,component)
    assert result==g.build(tmp_path,component)
    assert result["metrics"]["detections"]==3
    assert result["metrics"]["verified_metric_measurements"]==result["metrics"]["accepted_vessel_labels"]==0
    dest=Path(result["local"]["geometry"])
    table=g.Catalog(tmp_path,dest).read()
    assert set(table["detection_id"].to_pylist())==set(ov.Component(tmp_path,component).read("detections")["detection_id"].to_pylist())
    assert table["verified_major_m"].null_count==3
    assert table["nominal_major_m"].null_count==3
    assert source.sha256(component/"manifest.json")==digest
    rows=table.to_pylist()
    rows[0]["extent_x_px"]=999999.
    file=dest/"measurements.parquet"
    pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),file)
    m=read_json(dest/"manifest.json")
    m["files"][file.name]=source.sha256(file)
    write_json(dest/"manifest.json",m)
    with pytest.raises(ValueError,match="Geometry replay differs"):
        g.build(tmp_path,component)


@pytest.mark.parametrize("spacing",[0,-1,float("inf"),float("nan"),True])
def test_nominal_spacing_rejection(tmp_path,spacing):
    with pytest.raises(ValueError,match="positive finite"):
        g.build(tmp_path,"unused",nominal_spacing=spacing)
