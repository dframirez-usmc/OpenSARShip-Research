"""Native envelope review, non-promotion, actual source overlay and replay."""
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from PIL import Image

from opensarship import dataset_model
from opensarship.ossdd import acquisition as source, association, geometry, metadata, review as r, vtor as ov
from opensarship.split_exports import read_json, write_json, verify_manifest
from test_ossdd_vtor import prepared
from test_dataset_model import make_canonical
from test_vtor import fixture


def d(did,kind,c,index):
    return dict(detection_id=did,patch_id="p",annotation_kind=kind,instance_index=index,
                coordinates=c,geometry_flags=[])


def rect(x0,y0,x1,y1):
    return [x0,y0,x1,y0,x1,y1,x0,y1]


def compare(rows,flagged=(),complete=True):
    patch=dict(patch_id="p",source_split="train",complete=complete,pair_shape_agrees=True)
    measures={d["detection_id"]:dict(shape_status="aabb_extent" if d["annotation_kind"]=="aabb" else "rectangle_like",
              measurement_status="image_space_candidate",axis_status="not_applicable_aabb",
              source_center_residual_px=None,quality_flags=["source_geometry_flagged"] if d["detection_id"] in flagged else []) for d in rows}
    statuses={d["detection_id"]:dict(status="not_evaluated") for d in rows}
    return r.pair_annotations(patch,rows,measures,statuses)


def test_mutual_unique_overlap_ignores_indices_and_preserves_unmatched():
    rows=[d("a","aabb",[0,0,10,5],1),d("b","rbb",rect(0,0,10,5),9),
          d("c","aabb",[30,30,40,40],9)]
    edges,review=compare(rows)
    assert len(edges)==1
    e=edges[0]
    assert e["iou"]==1 and e["center_distance_px"]==0
    assert not e["same_source_index"]
    assert e["status"]=="unique_review_candidate"
    assert [x["pair_status"] for x in review]==["unique_review_candidate","unique_review_candidate","no_positive_overlap"]
    assert review[0]["unique_partner_id"]=="b" and review[1]["unique_partner_id"]=="a"
    assert compare(rows,flagged=("b",))[0][0]["status"]=="flagged_review_candidate"
    assert compare(rows,complete=False)[0][0]["status"]=="flagged_review_candidate"


def test_ties_and_below_threshold_alternatives_do_not_force_match():
    a=d("a","aabb",[0,0,10,10],1)
    b=d("b","rbb",rect(0,0,10,10),1)
    c=d("c","rbb",rect(0,0,10,10),2)
    es,rs=compare([a,b,c])
    assert len(es)==2 and all(e["status"]=="ambiguous_overlap_candidate" for e in es)
    assert all(x["unique_partner_id"] is None for x in rs)
    # Best >= .5 but a nonqualifying alternative is within the .1 margin.
    b["coordinates"]=rect(0,0,5,10)
    c["coordinates"]=rect(0,0,4.5,10)
    es,rs=compare([a,b,c])
    assert sorted(e["iou"] for e in es)==[.45,.5]
    assert rs[0]["pair_status"]=="ambiguous_overlap_candidate"
    assert rs[2]["pair_status"]=="below_iou_threshold"


def test_source_split_hashes_separate_mask_from_sar():
    p={"p":dict(patch_id="p",source_split="train"),"q":dict(patch_id="q",source_split="test")}
    m={k:dict(prefix="5cd4",candidate_scene_ids=["scene"]) for k in p}
    f=[dict(file_id=k+role,patch_id=k,role=role,sha256="same") for k in p for role in ("mask","vv")]
    prefixes,dupes=r.split_audit(p,f,m)
    assert prefixes[0]["cross_split_prefix"]
    assert {x["asset_scope"] for x in dupes}=={"mask","sar"}
    assert all(x["patch_count"]==2 for x in dupes)


def test_selection_deterministic_and_limit():
    patches=[dict(patch_id=str(i),patch_key=str(i),source_split="train" if i%2 else "test",
                  count_warning=i==1,center_disagreement=0,source_geometry_flagged=0,ambiguous_detections=0,
                  unmatched_detections=0,near_square_rbb=0,unique_review_pairs=0) for i in range(6)]
    files=[dict(file_id=p["patch_id"],patch_id=p["patch_id"],role="vv",sha256="a") for p in patches]
    x=r.select_overlays(patches,files,3)
    assert x==r.select_overlays(list(reversed(patches)),list(reversed(files)),3)
    assert len(x)==len({a["patch_id"] for a in x})==3
    assert x[0]["reason"]=="declared_count_warning"
    assert r.select_overlays(patches,files,0)==[]


def test_actual_review_generation_and_replay(tmp_path,monkeypatch):
    catalog=prepared(tmp_path,monkeypatch)
    comp=Path(ov.run(tmp_path,catalog)["local"]["component"])
    records=fixture()
    records[0][0].update(sar_upper_left_x=100,sar_upper_left_y=150,
                         sar_lower_right_x=119,sar_lower_right_y=189,center_x=110,center_y=160)
    canonical,_=make_canonical(tmp_path,monkeypatch,records=records)
    model=dataset_model.publish(tmp_path,canonical)
    geom=Path(geometry.build(tmp_path,comp)["local"]["geometry"])
    assoc=Path(association.build(tmp_path,comp,model,max_patches=1)["local"]["association"])
    meta=Path(metadata.build(tmp_path,comp,model)["local"]["metadata"])
    before={p:source.sha256(p/"manifest.json") for p in (comp,canonical,model,geom,assoc,meta)}
    result=r.build(tmp_path,comp,geom,assoc,meta,max_overlays=1)
    dest=Path(result["local"]["review"])
    assert result==r.build(tmp_path,comp,geom,assoc,meta,max_overlays=1)
    assert result["metrics"]["detections"]==3
    assert result["metrics"]["accepted_associations"]==result["metrics"]["verified_metric_comparisons"]==0
    assert result["metrics"]["overlay_examples"]==1
    assert verify_manifest(dest,r.SCHEMA)["counts"]["detection_review"]==3
    for f in ("coverage.png","geometry_distributions.png","annotation_agreement.png","overlay_001.png"):
        with Image.open(dest/f) as im:
            assert im.width>500 and im.height>400
            im.verify()
    assert before=={p:source.sha256(p/"manifest.json") for p in before}
    path=dest/"detection_review.parquet"
    table=pq.read_table(path);rows=table.to_pylist();rows[0]["pair_status"]="accepted"
    pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),path)
    manifest=read_json(dest/"manifest.json");manifest["files"][path.name]=source.sha256(path)
    write_json(dest/"manifest.json",manifest)
    with pytest.raises(ValueError,match="review replay differs"):
        r.build(tmp_path,comp,geom,assoc,meta,max_overlays=1)
