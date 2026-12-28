"""Synthetic source-mask concordance, restricted VQA and durable replay."""
from io import BytesIO
from pathlib import Path
import zipfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import tifffile

from opensarship import dataset_model
from opensarship.ossdd import acquisition as source, association, candidates as c, geometry, metadata, review, setup, vtor as ov
from opensarship.ossdd.console import print_metrics
from opensarship.split_exports import read_json, write_json, verify_manifest
from test_dataset_model import make_canonical
from test_vtor import fixture


def rectangle(x0,y0,x1,y1,i="d"):
    return dict(detection_id=i,coordinates=[x0,y0,x1,y0,x1,y1,x0,y1])


def patch():
    return dict(patch_id="p",source_split="train",complete=True,pair_shape_agrees=True,vv_file_id="vv",vh_file_id="vh")


@pytest.mark.parametrize("value",[1,255])
def test_binary_mask_and_native_rectangle_measurement(value):
    im=np.zeros((16,20),dtype=np.uint8)
    im[4:8,2:11]=value
    mask=c.binary(im)
    metrics,cs,links=c.evaluate_mask(patch(),[rectangle(2,4,10,7)],mask)
    assert metrics["union_iou"]==1 and metrics["foreground_pixels"]==36
    assert metrics["mask_only_pixels"]==metrics["rbb_only_pixels"]==0
    assert links[0]["status"]=="unique_mask_concordance"
    assert cs[0]["area_px2"]==36 and cs[0]["extent_x_px"]==9
    assert cs[0]["moment_axis_image_deg"]==0
    assert cs[0]["principal_extent_px"]==9 and cs[0]["perpendicular_extent_px"]==4


def test_nonbinary_is_not_thresholded():
    assert c.binary(np.array([[0,128]],dtype=np.uint8)) is None
    assert c.binary(np.array([[0.,np.nan]])) is None
    assert c.binary(np.array([[0,1,255]])) is None
    assert not c.binary(np.zeros((2,2))).any()


def test_fragmented_merged_and_mask_only_retained():
    m=np.zeros((20,20),bool)
    m[2:5,2:5]=True;m[2:5,7:10]=True;m[15:17,15:17]=True
    metrics,cs,links=c.evaluate_mask(patch(),[rectangle(2,2,9,4,"a"),rectangle(2,2,4,4,"b")],m)
    assert metrics["fragmented_rbbs"]==1 and metrics["merged_components"]==1
    assert metrics["mask_only_components"]==1
    assert {l["status"] for l in links}=={"merged_or_fragmented"}
    assert sum(x["area_px2"] for x in cs)==metrics["foreground_pixels"]


def test_empty_and_clipped_rasterization():
    m=np.zeros((6,6),bool)
    metrics,cs,links=c.evaluate_mask(patch(),[],m)
    assert metrics["union_iou"] is None and not cs and not links
    sl,footprint=c.polygon_pixels(rectangle(-2,-2,1,1)["coordinates"],m.shape)
    assert sl==(slice(0,2),slice(0,2)) and footprint.sum()==4
    assert c.polygon_pixels(rectangle(7,7,9,9)["coordinates"],m.shape) is None


def test_eligibility_no_promotion_cross_split_or_ambiguous_axis():
    p=patch()
    d=dict(detection_id="d")
    m=dict(measurement_status="image_space_candidate",axis_status="ambiguous_near_square",
           major_px=4.,minor_px=3.,derived_center_x_px=10.,derived_center_y_px=20.,axial_angle_image_deg=None)
    dr=dict(pair_status="unique_review_candidate")
    audit=dict(mask_status="verified_binary")
    link=dict(status="unique_mask_concordance",component_id="mask",iou=.9)
    files={k:dict(file_id=k,sha256="x") for k in ("vv","vh")}
    e=c.eligibility(p,d,m,dr,audit,[link],False,False,files)
    assert e["dimension_candidate"] and not e["axis_candidate"]
    qa=c.questions(p,d,m,e,files)
    assert len(qa)==2 and all(q["benchmark_status"]=="review_only_cross_corpus_leakage_unresolved" for q in qa)
    assert all("mask_file_id" not in q and "length" not in q["question"] for q in qa)
    e=c.eligibility(p,d,m,dr,audit,[link],True,False,files)
    assert not e["dimension_candidate"] and "cross_split_uid_prefix" in e["blockers"]
    assert not c.questions(p,d,m,e,files)


def test_full_mask_candidate_build_and_replay(tmp_path,monkeypatch):
    archive=tmp_path/"downloads/ossdd"/source.ARCHIVE
    archive.parent.mkdir(parents=True)
    mask=np.zeros((700,700),np.uint8);mask[20:27,10:31]=255
    def tiff(array):
        buf=BytesIO();tifffile.imwrite(buf,array);return buf.getvalue()
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("OSSDD/metadata.csv","file_name,split,class\n5cd4_7.tif,train,water\n")
        for band in ("VV","VH"):
            z.writestr(f"OSSDD/Chip_{band}/Chip_{band}_5cd4_7.tif",tiff(np.zeros_like(mask,dtype=np.float32)))
        z.writestr("OSSDD/Rotated_Masks/Rotated_Mask_5cd4_7.tif",tiff(mask))
        z.writestr("OSSDD/Metadata_aabb/Metadata_aabb_5cd4_7.txt","1\n1 10 20 30 26 20 23\n")
        z.writestr("OSSDD/Metadata_rbb/Metadata_rbb_5cd4_7.txt","1\n1 10 20 30 20 30 26 10 26 20 23\n")
    monkeypatch.setattr(source,"ARCHIVE_SHA256",source.sha256(archive))
    comp=Path(ov.run(tmp_path,setup(tmp_path,offline=True)["local"]["catalog"])["local"]["component"])
    records=fixture()
    records[0][0].update(sar_upper_left_x=100,sar_upper_left_y=150,
                         sar_lower_right_x=119,sar_lower_right_y=189,center_x=110,center_y=160)
    canonical,_=make_canonical(tmp_path,monkeypatch,records=records)
    model=dataset_model.publish(tmp_path,canonical)
    geom=Path(geometry.build(tmp_path,comp)["local"]["geometry"])
    assoc=Path(association.build(tmp_path,comp,model,max_patches=1)["local"]["association"])
    meta=Path(metadata.build(tmp_path,comp,model)["local"]["metadata"])
    rp=Path(review.build(tmp_path,comp,geom,assoc,meta,max_overlays=0)["local"]["review"])
    before={p:source.sha256(p/"manifest.json") for p in (comp,canonical,model,geom,assoc,meta,rp)}
    result=c.build(tmp_path,rp)
    dest=Path(result["local"]["candidates"])
    assert result==c.build(tmp_path,rp)
    m=result["metrics"]
    assert m["mask_patch_status"]=={"verified_binary":1}
    assert m["dimension_candidates"]==m["axis_candidates"]==1
    assert m["vqa_candidates"]==3 and m["published_benchmark_rows"]==0
    assert m["verified_metric_measurements"]==m["accepted_vessel_labels"]==0
    qa=pq.read_table(dest/"vqa_candidates.parquet").to_pylist()
    assert {q["answer_value"] for q in qa}=={20,6,0}
    assert verify_manifest(dest,c.SCHEMA)["counts"]["vqa_candidates"]==3
    assert before=={p:source.sha256(p/"manifest.json") for p in before}
    from opensarship.ossdd import final_review as final
    final_result=final.build(tmp_path,dest)
    assert final_result==final.build(tmp_path,dest)
    assert final_result["metrics"]["offset_evaluated_patches"]==1
    assert final_result["metrics"]["accepted_associations"]==0
    assert final_result["metrics"]["planned_products"]==0
    final_dir=Path(final_result["local"]["final"])
    shift=pq.read_table(final_dir/"offset_patches.parquet").to_pylist()
    assert len(shift)==9
    assert next(r for r in shift if r["dx"]==r["dy"]==0)["iou"]==1
    ctx=pq.read_table(final_dir/"rbb_context.parquet").to_pylist()
    assert len(ctx)==1 and ctx[0]["canonical_observation_id"] is None
    assert before=={p:source.sha256(p/"manifest.json") for p in before}
    # Logical replay rejects changed candidates even if the malicious receipt is rehashed.
    file=dest/"vqa_candidates.parquet"
    t=pq.read_table(file);rows=t.to_pylist();rows[0]["answer_value"]=1000
    pq.write_table(pa.Table.from_pylist(rows,schema=t.schema),file)
    receipt=read_json(dest/"manifest.json");receipt["files"][file.name]=source.sha256(file)
    write_json(dest/"manifest.json",receipt)
    with pytest.raises(ValueError,match="Candidate replay differs"):
        c.build(tmp_path,rp)
    with pytest.raises(ValueError,match="Candidate logical replay differs"):
        final.build(tmp_path,dest)


def test_console_structured_human_and_json(capsys,monkeypatch):
    monkeypatch.setenv("NO_COLOR","1")
    metrics={"patches":15161,"nested":{"count":1234}}
    print_metrics("OSSDD",metrics,paths=[("Artifact",r"D:\Data\example")])
    out=capsys.readouterr().out
    assert "15,161" in out and "1,234" in out and '\nD:\\Data\\example\n' in out and "\x1b" not in out
    print_metrics("OSSDD",metrics,json_output=True)
    import json
    assert json.loads(capsys.readouterr().out)==metrics


def test_validation_crop_boundary_mask_only_is_expected_candidate_not_proven_defect():
    m=np.zeros((20,20),bool);m[:3,3:8]=True;m[10:13,10:13]=True
    p=patch();p["source_split"]="val"
    stats,rows,links=c.evaluate_mask(p,[],m)
    assert stats["mask_only_components"]==2 and stats["mask_only_crop_boundary_components"]==1
    assert {x["status"] for x in rows}=={"mask_only","mask_only_crop_boundary_candidate"}
    assert not links
    p["source_split"]="train"
    assert c.evaluate_mask(p,[],m)[0]["mask_only_crop_boundary_components"]==0
