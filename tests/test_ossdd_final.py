"""Offset sign/clipping, contextual evidence and exact-name scene planning."""
import json
import numpy as np
import pytest

from opensarship.ossdd import candidates as c, final_review as f
from test_ossdd_candidates import rectangle


@pytest.mark.parametrize("dx,dy",f.OFFSETS)
def test_offset_sign_and_no_wrap(dx,dy):
    d=rectangle(-1,2,3,6)
    shape=(8,8)
    mask=np.zeros(shape,bool)
    translated=[x+(dx if i%2==0 else dy) for i,x in enumerate(d["coordinates"])]
    sl,footprint=c.polygon_pixels(translated,shape)
    mask[sl] |= footprint
    rows=f.offset_counts(mask,[d])
    best=next(r for r in rows if (r["dx"],r["dy"])==(dx,dy))
    assert best["iou"]==1 and best["rbb_pixels"]==mask.sum()
    for r in rows:
        moved=[x+(r["dx"] if i%2==0 else r["dy"]) for i,x in enumerate(d["coordinates"])]
        independent=np.zeros(shape,bool)
        sl,footprint=c.polygon_pixels(moved,shape)
        independent[sl] |= footprint
        assert r["intersection_pixels"]==np.count_nonzero(mask&independent)
        assert r["union_pixels"]==np.count_nonzero(mask|independent)


def test_empty_union_and_paired_stats():
    rows=f.offset_counts(np.zeros((3,4),bool),[])
    assert all(r["iou"] is None and r["delta_from_zero"] is None for r in rows)
    stats=f.offset_summary([dict(r,source_split="test") for r in rows])
    assert len(stats)==18 and all(r["pooled_iou"] is None and r["paired_patches"]==0 for r in stats)


def test_scene_plan_retains_unverified_products_and_unique_snapshot_uuid():
    name="S1A_IW_GRDH_1SDV_20170101T123456_20170101T123521_012345_012ABC_5CD4"
    product=dict(scene_id=name,platform="S1A",product_code="GRDH",expected_polarizations=["VV","VH"],
                 catalogue_status="exact_name_unique",catalogue_identity_status="name_time_and_available_identity_fields_consistent",
                 catalogue_time_status="name_time_consistent")
    match=dict(id="fe98ef25-68fe-43a2-95ae-5fe52cb07479",name=name+".SAFE",content_length=1024,online=True)
    product["catalogue_evidence_json"]=json.dumps(dict(matches=[match]))
    plan=f.scene_plan([product],[dict(scene_id=name,patch_id="p")])[0]
    assert plan["plan_status"]=="exact_catalogue_product_planned"
    assert plan["snapshot_content_bytes"]==1024 and plan["candidate_patches"]==1
    assert f.scene_plan([dict(product,catalogue_status="not_requested")],[])[0]["cdse_uuid"] is None
    for value,expect in [("wrong","invalid_catalogue_uuid_or_name"),(match["id"],"exact_catalogue_product_planned")]:
        p=dict(product,catalogue_evidence_json=json.dumps(dict(matches=[dict(match,id=value)])))
        assert f.scene_plan([p],[])[0]["plan_status"]==expect


def test_context_not_vessel_identity():
    def row(i):
        return dict(detection_id=i,patch_id="p",source_split="train",mask_status="no_unique_concordance",
                    dimension_candidate=False,axis_candidate=False)
    measurements={i:dict(derived_center_x_px=x,derived_center_y_px=0.) for i,x in (("a",1.),("b",4.),("c",8.))}
    comps={"m":dict(overlapping_rbbs=2,touches_boundary=True),"n":dict(overlapping_rbbs=1,touches_boundary=False)}
    links=[dict(detection_id=i,component_id=j,status="merged_or_fragmented",iou=.5) for i,j in (("a","m"),("b","m"),("a","n"))]
    rows,centers=f.context_rows([row("a"),row("b"),row("c")],comps,links,measurements)
    assert not centers and len(rows)==3
    assert rows[0]["merged_component"] and rows[0]["fragmented_rbb"] and rows[0]["nearest_rbb_center_px"]==3
    assert rows[1]["merged_component"] and not rows[1]["fragmented_rbb"]
    assert rows[2]["positive_component_links"]==0 and rows[2]["nearest_rbb_center_px"]==4
    assert all(r["canonical_observation_id"] is None for r in rows)
