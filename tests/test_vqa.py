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
    ("derived_ais_image_heading_deg",511,None),
    ("derived_ais_image_course_deg",359.96,"0.0 degrees"),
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
    context=vqa.collection_context(meta,vqa.image_metadata(row["image_records"][0]))
    assert "Sentinel-1A" in context and "35.5 degrees" in context
    assert "vertical transmit and vertical receive" in context
    assert "10.0 meters" in context and "310.4" not in context and SCENE not in context
    assert "squint_angle_deg" not in meta and "range_resolution_m" not in meta
    assert context.startswith("For this synthetic aperture radar image, ")
    assert "Patch_Uint8, PNG" in context and "in the ground range plane" not in context
    assert meta["derived_grazing_angle_deg"]==54.5
    assert meta["derived_ground_range_spacing_m"]==10.0
    assert meta["derived_ground_pixel_area_m2"]==100.0


def test_completed_label_policy_identical_for_both_partitions(tmp_path):
    row=make_observation(tmp_path,"a","train",other="b")
    for split in ("train","test"):
        row["split"]=split
        assert vqa.target(row,"ais_width_m",{"a"})[1]=="9.7 meters"
        value,answer,evidence,reason=vqa.target(row,"marinetraffic_taxonomy_type",{"a"})
        assert answer=="Bulk carrier" and reason is None
        assert evidence["donor_observation_ids"]==["b"]
        assert evidence["provenance"]=="same_vessel_observed_donors"
    assert vqa.target(row,"ais_aspect_ratio",{"a"})[1]=="32.0"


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
        assert all("range_resolution_m" not in r["collection_metadata"] for r in rows)
        assert all("metadata_radar_frequency_mhz" not in r["collection_metadata"] for r in rows)
        assert all("ground range plane" not in r["collection_context"] for r in rows)
    assert any(r["source_field"]=="ais_width_m" and r["provenance"]=="same_vessel_observed_donors" for r in pq.read_table(output/"train.parquet").to_pylist())
    assert not any(r["source_field"].startswith("recovered_") for split in ("train","test") for r in pq.read_table(output/(split+".parquet")).to_pylist())
    assert any(r["source_field"]=="ais_width_m" and r["donor_observation_ids"]==["a"] for r in pq.read_table(output/"test.parquet").to_pylist())
    assert not any(r["source_field"]=="derived_sar_image_orientation_deg" for part in ("train","test") for r in pq.read_table(output/(part+".parquet")).to_pylist())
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
    assert not list((tmp_path/"outputs/vqa/v0.6.0").glob("[0-9a-f]*"))


@pytest.mark.parametrize("path",["../x","/tmp/x","C:/outside.png","abc\\outside.png"])
def test_unsafe_image_path(tmp_path,path):
    with pytest.raises(ValueError,match="Unsafe image path"):
        vqa.resolve_image_path(path,tmp_path)



def test_geographic_angles_are_not_relabelled_as_image_angles(tmp_path):
    row=make_observation(tmp_path,"a","train")
    row.update(ais_true_heading_deg=80.,ais_course_over_ground_deg=81.,sar_north_direction_deg=10.)
    for field in ("derived_ais_image_heading_deg","derived_ais_image_course_deg"):
        assert vqa.target(row,field,{"a"})[-1]=="geographic_to_image_frame_unverified"
    assert vqa.target(row,"derived_sar_image_orientation_deg",{"a"})[-1]=="geographic_to_image_frame_unverified"
    from opensarship.vqa_audit import orientation_audit
    audit=orientation_audit(pd.DataFrame([row]))["GRD"]
    assert audit["square_grd_comparisons"]==1
    assert audit["plus_median_circular_error_deg"]==0.
    assert audit["minus_median_circular_error_deg"]==20.


def test_slant_range_projection(tmp_path):
    row=make_observation(tmp_path,"a","train")
    row["scene_id"]=SCENE.replace("GRDH","SLC_")
    row["range_pixel_spacing_m"]=2.5
    row["azimuth_pixel_spacing_m"]=15.
    row["sar_incidence_angle_deg"]=30.
    im=vqa.image_metadata(row["image_records"][0])
    im["product_type"]="SLC"
    meta=vqa.collection_metadata(row,im)
    assert meta["derived_ground_range_spacing_m"]==pytest.approx(5.)
    assert meta["derived_ground_pixel_area_m2"]==pytest.approx(75.)
    assert meta["derived_native_pixel_area_m2"]==37.5
    assert meta["derived_native_azimuth_to_range_spacing_ratio"]==6.
    assert "slant range pixel spacing" in vqa.collection_context(meta,im)


def test_metadata_cleanup_and_shared_schema(tmp_path):
    import pyarrow.parquet as pq
    source=input_fixture(tmp_path)
    dest=vqa.create_vqa_samples(tmp_path,source)
    report=sx.read_json(dest/"metadata_coverage.json")
    assert "collection_metadata.metadata_radar_frequency_mhz" in report["removed_all_null_fields"]
    assert "image.native_axes" not in report["removed_all_null_fields"]
    assert pq.read_schema(dest/"train.parquet")==pq.read_schema(dest/"test.parquet")
    for split,counts in report["per_split"].items():
        n=pq.ParquetFile(dest/(split+".parquet")).metadata.num_rows
        assert all(c["null"]+c["non_null"]==n for c in counts.values())


def test_vessel_questions_and_nonvessel_exclusion(tmp_path):
    assert "specific vessel type" in vqa.REGISTRY["ais_taxonomy_type"]["question"]
    assert "overall length" not in vqa.REGISTRY["mt_length_overall_m"]["question"]
    assert "extreme width" not in vqa.REGISTRY["mt_width_extreme_m"]["question"]
    assert "measured by manual annotation" in vqa.REGISTRY["sar_manual_length_m"]["question"]
    row=make_observation(tmp_path,"a","train")
    row["reconstruction_record"]["object_status"]="reported_non_vessel"
    assert all(vqa.target(row,field,{"a"})[-1]=="non_vessel_or_ambiguous_object" for field in vqa.OBSERVED_FIELDS)


def test_classification_support_independent_fields_and_completed_provenance(tmp_path):
    a=make_observation(tmp_path,"a","train")
    b=make_observation(tmp_path,"b","test")
    a["ais_taxonomy_type"]="Rare AIS type"
    a["reconstruction_record"]["taxonomy"]["completed"]["ais"]["classification"]["type"]="Rare AIS type"
    b["reconstruction_record"]["taxonomy"]["completed"]["marinetraffic"]["provenance"]="cross_standard_translation"
    a["image_records"].append({**a["image_records"][0],"image_id":"duplicate-view"})
    counts,report,omissions=vqa.classification_support(
        {"train":pd.DataFrame([a]),"test":pd.DataFrame([b])},("Patch_Uint8",),("VV",))
    assert counts["ais_taxonomy_type"]["Rare AIS type"]==1
    assert counts["ais_taxonomy_category"]["Special craft"]==2
    assert counts["marinetraffic_taxonomy_type"]["Bulk Carrier"]==2
    assert counts["marinetraffic_taxonomy_category"]["Cargo"]==2
    assert vqa.supported_target(a,"ais_taxonomy_type",{"a"},counts)[-1]=="singleton_removal"
    assert vqa.supported_target(a,"ais_taxonomy_category",{"a"},counts)[-1] is None
    assert vqa.supported_target(a,"ais_length_m",{"a"},counts)[1]=="310.4 meters"
    assert vqa.supported_target(b,"marinetraffic_taxonomy_type",{"b"},counts)[-1] is None
    assert {o["observation_id"] for o in omissions}=={"a","b"}
    assert all(o["effective_vqa_label"] is None and o["eligibility_provenance"]=="singleton_removal" for o in omissions)
    assert a["ais_taxonomy_type"]=="Rare AIS type"


def test_singleton_gate_full_product(tmp_path):
    import pyarrow.parquet as pq
    source=input_fixture(tmp_path)
    frame,m=sx.read_partition(source,"train")
    i=frame.index[frame.observation_id.eq("a")][0]
    c=frame.at[i,"reconstruction_record"]["taxonomy"]["completed"]["ais"]["classification"]
    c.update(type="Unique type",category="Unique category")
    frame.at[i,"ais_taxonomy_type"]="Unique type"
    frame.at[i,"ais_taxonomy_category"]="Unique category"
    table,cols=sx.parquet_table(frame)
    assert cols==m["json_columns"]
    pq.write_table(table,source/"train.parquet")
    m["files"]["train.parquet"]=sha256_file(source/"train.parquet")
    sx.write_json(source/"manifest.json",m)
    dest=vqa.create_vqa_samples(tmp_path,source,include_recovered_train=True)
    rows=pq.read_table(dest/"train.parquet").to_pylist()
    rare=[r for r in rows if r["observation_id"]=="a"]
    assert any(r["source_field"]=="ais_length_m" for r in rare)
    assert not any(r["source_field"] in ("ais_taxonomy_category","ais_taxonomy_type") for r in rare)
    assert any(r["source_field"]=="ais_taxonomy_type" for r in rows if r["observation_id"]=="b")
    omissions=sx.read_json(dest/"classification_label_omissions.json")
    assert {o["source_field"] for o in omissions if o["observation_id"]=="a"}=={"ais_taxonomy_type","ais_taxonomy_category"}
    coverage=sx.read_json(dest/"coverage.json")
    assert coverage["train"]["fields"]["ais_taxonomy_type"]["skipped"]["singleton_removal"]==1
    report=sx.read_json(dest/"classification_support.json")
    assert report["fields"]["ais_taxonomy_type"]["singleton_classes"]==1
    assert sx.verify_manifest(dest,vqa.SCHEMA)["identity"]["classification_support_policy"]["minimum_observations"]==2


def test_provisional_direction_requires_adjudication_and_native_shape(tmp_path):
    row=make_observation(tmp_path,"a","test")
    row["orientation_record"]={"geometry_status":"candidate","flag_orientation_candidate":True,
        "flag_heading_eligible":True,"flag_manual_orientation_eligible":True,"flag_course_eligible":False,"course_omission_reason":"course_low_speed","manual_corrected_deg":47.,"candidate_preferred_heading_deg":45.,"manual_proposed_deg":47.,"manual_reversal_proposed":True,
        "candidate_ais_image_course_deg":110.,"ais_sar_time_offset_sec":20.,"speed_knots":0.1}
    assert vqa.target(row,"derived_ais_image_heading_deg",set())[1]=="45.0 degrees"
    assert vqa.target(row,"derived_sar_image_orientation_deg",set())[2]["provenance"]=="provisional_manual_reversed"
    assert vqa.target(row,"derived_ais_image_course_deg",set())[-1]=="course_low_speed"
    image=row["image_records"][0]
    assert vqa.image_target_skip(vqa.REGISTRY["derived_ais_image_heading_deg"],image)=="orientation_frame_unverified"
    image["geometry"]={"flag_patch_shape_match":True,"xml_shape_status":"extent"}
    assert vqa.image_target_skip(vqa.REGISTRY["derived_ais_image_heading_deg"],image) is None
    row["orientation_record"]["flag_orientation_candidate"]=False
    row["orientation_record"]["flag_heading_eligible"]=False
    row["orientation_record"]["flag_course_eligible"]=True
    assert vqa.target(row,"derived_ais_image_heading_deg",set())[-1]=="directional_adjudication_pending"
    assert vqa.target(row,"derived_ais_image_course_deg",set())[1]=="110.0 degrees"


def test_tonnage_recovery_and_geometry_review(tmp_path):
    from opensarship import vqa_quality as q
    row=make_observation(tmp_path,"a","test",other="b")
    row["reconstruction_record"]["static_attributes"]["mt_gross_tonnage"]={
        "completed":{"value":9000.,"provenance":"same_vessel_observed_donors",
                     "donors":[{"observation_id":"b"}]}}
    row["mt_length_overall_m"]=20.
    row["mt_width_extreme_m"]=30.
    value,answer,evidence,reason=vqa.target(row,"mt_gross_tonnage")
    assert answer=="9000.0 gross tonnage" and evidence["donor_observation_ids"]==["b"]
    assert vqa.target(row,"mt_aspect_ratio")[0]==pytest.approx(2/3)
    assert "width_exceeds_length_review" in vqa.target(row,"mt_aspect_ratio")[2]["review_flags"]
    quality,tonnage,detail=q.build_quality_reports({"test":pd.DataFrame([row])},("Patch_Uint8",),("VV",),[])
    assert "mt_length_overall_m_shorter_than_mt_width_extreme_m" in quality["counts"]
    assert tonnage["observation_groups"][0]["mt_gross_tonnage_recovered"]==1
    assert tonnage["observation_groups"][0]["mt_gross_tonnage_selected_image_answers"]==1


def test_identity_label_omission_quarantines_manual_length(tmp_path):
    from opensarship.omitted_observations import identity_label_omissions
    row=make_observation(tmp_path,"a","train")
    row.update(sar_manual_length_m=100.,eligible_sar_manual_length=True)
    row["label_omissions"]=identity_label_omissions({"flag_identity_conflict":True})
    assert vqa.target(row,"ais_taxonomy_type")[-1]=="identity_conflict_label_omission"
    assert vqa.completed_class(row,"ais_taxonomy_type")[0] is None
    assert vqa.static_answer(row,"ais_length_m")[0] is None
    assert vqa.target(row,"sar_manual_length_m")[-1]=="identity_conflict_label_omission"


def test_unsplit_vqa_has_no_train_test_membership(tmp_path):
    import pyarrow.parquet as pq
    rows=[make_observation(tmp_path,"a","all",other="b"),make_observation(tmp_path,"b","all",other="a")]
    table,cols=sx.parquet_table(pd.DataFrame(rows))
    identity={"input_mode":"enhancements","enhancement_version":"v1"}
    dest=tmp_path/"inputs"/sx.digest(identity);dest.mkdir(parents=True)
    pq.write_table(table,dest/"all.parquet")
    sx.write_json(dest/"manifest.json",{"schema":sx.SCHEMA,"identity":identity,"identity_sha256":dest.name,
        "counts":{"all":{"observations":2,"images":4,"membership_sha256":sx.membership_digest(["a","b"])}},
        "json_columns":cols,"files":{"all.parquet":sha256_file(dest/"all.parquet")}})
    output=vqa.create_vqa_samples(tmp_path,dest,splits=("all",))
    manifest=sx.verify_manifest(output,vqa.SCHEMA)
    assert manifest["identity"]["input_mode"]=="enhancements"
    assert manifest["identity"]["test_membership_sha256"] is None
    assert manifest["identity"]["enhancement_version"]=="v1"
    assert set(manifest["counts"])=={"all"}
    assert set(pq.read_table(output/"all.parquet")["split"].to_pylist())=={"all"}
    assert not (output/"test.parquet").exists()
    with pytest.raises(ValueError):vqa.create_vqa_samples(tmp_path,dest,splits=("all","train"))


def test_uncorroborated_manual_native_only(tmp_path):
    row=make_observation(tmp_path,"a","train")
    row["orientation_record"]={"geometry_status":"slc_frame_unverified","orientation_status":"manual_uncorroborated",
        "flag_manual_orientation_eligible":True,"manual_corrected_deg":270.}
    value,answer,evidence,reason=vqa.target(row,"derived_sar_image_orientation_deg",{"a"})
    assert reason is None and value==270.
    assert evidence["provenance"]=="provisional_manual_uncorroborated"
    assert "manual_direction_uncorroborated" in evidence["review_flags"]
    for field in ("derived_ais_image_heading_deg","derived_ais_image_course_deg"):
        assert vqa.target(row,field,{"a"})[-1]=="geographic_to_image_frame_unverified"
    assert vqa.image_target_skip(vqa.REGISTRY["derived_sar_image_orientation_deg"],row["image_records"][0])=="orientation_frame_unverified"
    row["orientation_record"]["orientation_status"]="geometry_unverified"
    assert vqa.target(row,"derived_sar_image_orientation_deg",{"a"})[-1]=="geographic_to_image_frame_unverified"
