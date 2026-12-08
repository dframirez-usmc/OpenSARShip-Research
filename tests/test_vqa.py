"""Synthetic end-to-end VQA tests: no OpenSARShip corpus required."""
import json
from pathlib import Path

import pandas as pd
import pytest

from opensarship import vqa, split_exports as sx
from opensarship.pipeline import RunConfig, sha256_file
from opensarship import preparation as prep


SCENE="S1A_IW_GRDH_1SDV_20150823T221233_20150823T221258_007396_00A2CA_54D0"


def test_named_benchmark_does_not_touch_existing_output(tmp_path):
    from dataclasses import replace
    a=RunConfig(tmp_path/"dataset",tmp_path/"out")
    b=replace(a,benchmark_version="v2")
    assert a.checkpoint(10).parent==tmp_path/"out/benchmark"
    assert b.checkpoint(10).parent==tmp_path/"out/benchmark_versions/v2"
    assert a.checkpoint(7)==b.checkpoint(7)
    assert a.checkpoint(11)!=b.checkpoint(11)
    with pytest.raises(ValueError,match="Benchmark version"):
        replace(a,benchmark_version="../bad")


@pytest.mark.parametrize("head,tail,expected",[
    ((0,0),(0,1),0.),((1,0),(0,0),90.),((0,1),(0,0),180.),
    ((0,0),(1,0),270.),((1,1),(1,1),None)])
def test_orientation(head,tail,expected):
    assert vqa.bow_orientation(dict(sar_head_x=head[0],sar_head_y=head[1],
                                    sar_tail_x=tail[0],sar_tail_y=tail[1]))==expected


@pytest.mark.parametrize("field,value,expected",[
    ("ais_length_m",310.44,"310.4 meters"),
    ("ais_width_m",0,None),
    ("ais_speed_over_ground_knots",0,"0.0 knots"),
    ("ais_true_heading_deg",511,None),
    ("ais_course_over_ground_deg",359.96,"0.0 degrees"),
    ("ais_taxonomy_type","Search and rescue","Search and rescue vessel"),
    ("ais_taxonomy_type","Wing-in-ground craft","Wing-in-ground vessel"),
    ("marinetraffic_taxonomy_type","LNG Tanker","Liquefied natural gas tanker"),
    ("marinetraffic_taxonomy_type","Unknown",None)])
def test_canonical_answers(field,value,expected):
    assert vqa.format_answer(value,vqa.REGISTRY[field])[0]==expected


def make_observation(root,oid,split,*,missing=False,other="other"):
    static={k:{"completed":{"value":None,"provenance":"unavailable"}} for k in
            ("ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m")}
    static["ais_width_m"]={"completed":{"value":9.7,"provenance":"same_vessel_observed_donors",
                                          "donors":[{"observation_id":other}]}}
    observed={"classification":{"category":"Special craft","type":"Search and rescue"},
              "provenance":"observed_source"}
    recovered={"classification":{"category":"Cargo","type":"Bulk Carrier"},
               "provenance":"same_vessel_observed_donors","donor_observation_ids":[other]}
    rec={"object_status":"ship_candidate_not_independently_verified",
         "taxonomy":{"completed":{"ais":observed,"marinetraffic":recovered}},
         "static_attributes":static,"task_candidates":{"ais_width_m_completed":True},
         "image_ids":[oid+"-im",oid+"-excluded"]}
    path=root/"dataset"/(oid+".png")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(("image-"+oid).encode())
    im={"image_id":oid+"-im","path":path.name,
        "benchmark":{"image_representation":"Patch_Uint8","resolved_polarization":"VV",
                     "flag_image_usable":True,"file_sha256":sha256_file(path),"product_type":"GRD",
                     "source_image_id":oid+"-im","observation_id":oid,"split":split},
        "characterization":{"image_format":"PNG","image_width_px":8,"image_height_px":7,
                            "image_channel_count":1,"native_dtype":"uint8","array_dtype":"uint8","flag_complex_array":False}}
    excluded={**im,"image_id":oid+"-excluded","benchmark":{**im["benchmark"],"flag_image_usable":False}}
    return {"observation_id":oid,"split":split,"scene_id":SCENE,"data_take_group_id":"take",
            "ais_length_m":None if missing else 310.44,"ais_width_m":None,"eligible_ais_length":not missing,
            "eligible_ais_width":False,"ais_taxonomy_type":"Search and rescue","ais_taxonomy_category":"Special craft",
            "marinetraffic_taxonomy_type":"Bulk Carrier","marinetraffic_taxonomy_category":"Cargo",
            "sar_head_x":1,"sar_head_y":0,"sar_tail_x":0,"sar_tail_y":0,
            "range_pixel_spacing_m":10.,"azimuth_pixel_spacing_m":10.,
            "sar_incidence_angle_deg":35.5,"metadata_srgr_flag":True,
            "reconstruction_record":rec,"image_records":[im,excluded]}


def test_collection_context_excludes_label_and_identity(tmp_path):
    row=make_observation(tmp_path,"a","train")
    meta=vqa.collection_metadata(row,vqa.image_metadata(row["image_records"][0]))
    context=vqa.collection_context(meta)
    assert "Sentinel-1A" in context and "35.5 degrees" in context
    assert "vertical transmit and vertical receive" in context
    assert "10.0 meters" in context and "310.4" not in context and SCENE not in context
    assert meta["squint_angle_deg"] is None and meta["range_resolution_m"] is None


def test_recovered_train_donor_checks(tmp_path):
    row=make_observation(tmp_path,"a","train",other="b")
    assert vqa.target(row,"recovered_ais_width_m",{"a","b"})[1]=="9.7 meters"
    assert vqa.target(row,"recovered_marinetraffic_taxonomy_type",{"a","b"})[1]=="Bulk carrier"
    assert vqa.target(row,"recovered_ais_width_m",{"a"})[-1]=="recovery_not_train_disjoint"
    assert vqa.target(row,"marinetraffic_taxonomy_type",{"a","b"})[-1]=="unobserved_or_inferred_taxonomy"
    row["split"]="test"
    assert vqa.target(row,"recovered_ais_width_m",{"a","b"})[-1]=="recovery_not_train_disjoint"


def input_fixture(tmp_path):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    rows=[make_observation(tmp_path,"a","train",other="b"),
          make_observation(tmp_path,"b","train",missing=True,other="a"),
          make_observation(tmp_path,"c","test",other="a")]
    frame=pd.DataFrame(rows)
    table,cols=sx.parquet_table(frame)
    identity={"split_lock_sha256":"a"*64,"test_membership_sha256":sx.membership_digest(["c"])}
    key=sx.digest(identity)
    dest=tmp_path/"inputs"/key
    dest.mkdir(parents=True)
    counts={}
    for split in ("train","test"):
        sub=table.filter(pc.equal(table["split"],split))
        pq.write_table(sub,dest/(split+".parquet"),compression="zstd")
        assert pq.read_table(dest/(split+".parquet")).equals(sub)
        counts[split]={"observations":len(sub),"images":len(sub)*2,
                       "membership_sha256":sx.membership_digest(sub["observation_id"].to_pylist())}
    sx.write_json(dest/"manifest.json",{"schema":sx.SCHEMA,"identity":identity,"identity_sha256":key,
        "counts":counts,"json_columns":cols,"files":{p.name:sha256_file(p) for p in dest.iterdir()}})
    return dest


def test_end_to_end_parquet_vqa(tmp_path):
    import pyarrow.parquet as pq
    source=input_fixture(tmp_path)
    train,_=sx.read_partition(source,"train")
    assert len(train)==2 and train.iloc[0]["image_records"][0]["image_id"]=="a-im"
    output=vqa.create_vqa_samples(tmp_path,source,include_recovered_train=True)
    manifest=sx.verify_manifest(output,vqa.SCHEMA)
    coverage=sx.read_json(output/"coverage.json")
    for split in ("train","test"):
        rows=pq.read_table(output/(split+".parquet")).to_pylist()
        assert len(rows)==manifest["counts"][split]["samples"]==coverage[split]["preflight_predicted_samples"]
        assert coverage[split]["possible_samples"]==len(rows)+coverage[split]["skipped_samples"]
        assert len(set(r["sample_id"] for r in rows))==len(rows)
        assert all(r["split"]==split and r["image"]["image_id"].endswith("-im") for r in rows)
        assert all(r["collection_metadata"]["range_resolution_m"] is None for r in rows)
    assert any(r["source_field"]=="recovered_ais_width_m" for r in pq.read_table(output/"train.parquet").to_pylist())
    assert not any(r["source_field"].startswith("recovered_") for r in pq.read_table(output/"test.parquet").to_pylist())
    assert vqa.create_vqa_samples(tmp_path,source,include_recovered_train=True)==output
    sample=pq.read_table(output/"test.parquet").to_pylist()[0]
    rt=vqa.runtime_example(sample,tmp_path/"dataset")
    assert rt["image_path"].is_file() and rt["prompt"].endswith(sample["question"])
    assert rt["answer"]==sample["answer"]
    assert "c-im" not in rt["prompt"]


def test_single_partition_independent_and_corruption_refused(tmp_path):
    source=input_fixture(tmp_path)
    (source/"test.parquet").unlink()
    output=vqa.create_vqa_samples(tmp_path,source,splits=("train",))
    assert (output/"train.parquet").is_file() and not (output/"test.parquet").exists()
    with pytest.raises(ValueError,match="Artifact hash mismatch"):
        vqa.create_vqa_samples(tmp_path,source,splits=("test",))
    (source/"train.parquet").write_bytes(b"tampered")
    with pytest.raises(ValueError,match="Artifact hash mismatch"):
        sx.read_partition(source,"train")


def test_selected_image_hash_mismatch(tmp_path):
    source=input_fixture(tmp_path)
    (tmp_path/"dataset/a.png").write_bytes(b"changed")
    with pytest.raises(ValueError,match="Selected image hash"):
        vqa.create_vqa_samples(tmp_path,source,splits=("train",))
    assert not list((tmp_path/"enhancements/tasks/vqa/v0.1.0").glob("[0-9a-f]*"))


@pytest.mark.parametrize("path",["../x","/tmp/x","C:/outside.png","abc\\outside.png"])
def test_unsafe_image_path(tmp_path,path):
    with pytest.raises(ValueError,match="Unsafe image path"):
        vqa.resolve_image_path(path,tmp_path)
