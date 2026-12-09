"""Synthetic regression tests for read-only eligibility diagnostics."""
import argparse
import pandas as pd
from opensarship import eligibility_review as er, diagnostic_cli, split_exports


def record(oid,a,m,ap="observed_source",mp="observed_source"):
    def cls(v):
        return {"category":"Cargo","type":v} if v is not None else None
    return {"observation_id":oid,"taxonomy":{
        "original":{"ais":{"classification":cls(a) if ap=="observed_source" else None},
                    "marinetraffic":{"classification":cls(m) if mp=="observed_source" else None}},
        "completed":{"ais":{"classification":cls(a),"provenance":ap},
                     "marinetraffic":{"classification":cls(m),"provenance":mp}}}}


def test_classification_populations_and_joint_singletons():
    records=[record("a","A","X"),record("b","A","Y","same_vessel_observed_donors"),
             record("c","B","Z"),record("d","C","W"),record("e","B","Z")]
    rows,counts,lookup=er.classification_tables(records,{"a","b","c","d"},
                                                  {"a":"train","b":"test","c":"train","d":"train"})
    by_id={r["observation_id"]:r for r in rows}
    assert not by_id["a"]["dual_fine_singleton_selected"]
    assert not by_id["b"]["dual_fine_singleton_selected"]
    assert by_id["c"]["dual_fine_singleton_selected"]
    assert not by_id["c"]["dual_fine_singleton_all"]
    assert by_id["d"]["dual_fine_singleton_all"]
    assert by_id["e"]["split"]=="omitted"
    assert lookup["ais_taxonomy_type","original","selected"]["A"]==1
    assert lookup["ais_taxonomy_type","completed","selected"]["A"]==2
    assert lookup["ais_taxonomy_category","completed","selected"]["Cargo"]==4
    x=next(r for r in counts if r["source_field"]=="ais_taxonomy_type" and r["label"]=="A")
    assert x["selected_same_vessel_observed_donors"]==1 and x["completed_selected_test"]==1


def test_crop_signed_bounds_are_hypotheses():
    obs=pd.DataFrame([{"observation_id":"a","sar_upper_left_x":110,"sar_upper_left_y":200,
                        "sar_lower_right_x":100,"sar_lower_right_y":220,"center_x":106,"center_y":207}])
    g=pd.DataFrame([{"observation_id":"a","image_width_px":10,"image_height_px":20,
                    "image_representation":"Patch_Uint8","flag_patch_shape_match":True},
                    {"observation_id":"a","image_width_px":10,"image_height_px":20,
                    "image_representation":"Standalone_Uint8","flag_patch_shape_match":True}])
    out=er.crop_hypotheses(g,obs)
    assert out.x_order.tolist()==["decreasing","decreasing"]
    assert out.y_order.tolist()==["increasing","increasing"]
    assert out.absolute_extent_match.tolist()==[True,True]
    assert out.swapped_extent_match.tolist()==[False,False]
    assert out.min_origin_x_px.tolist()==[6.,6.]
    assert out.signed_origin_x_px.tolist()==[4.,4.]
    assert out.sorted_bounds_translation_candidate.tolist()==[True,False]


def test_angular_availability_uses_raw_and_candidate_separately():
    rows=[]
    for oid,h,m,ch in (("a",90.,90.,None),("b",None,90.,None),("c",90.,None,90.),("d",None,None,None)):
        rows.append({"observation_id":oid,"ais_true_heading_deg":h,"ais_course_over_ground_deg":None,
                     "manual_original_deg":m,"candidate_ais_image_heading_deg":ch,
                     "candidate_ais_image_course_deg":None,"candidate_north_image_deg":None,
                     "flag_directional_vqa_eligible":False,"flag_course_vqa_eligible":False})
    orientation=pd.DataFrame(rows)
    obs=pd.DataFrame([{"observation_id":r["observation_id"],"product_type":"GRD","metadata_pass":"ASCENDING"} for r in rows])
    out=er.angular_rows(orientation,obs,{"a":"train","b":"test"})
    assert out.heading_manual_availability.tolist()==["both","manual_only","heading_only","neither"]
    assert out.candidate_heading_available.tolist()==[False,False,True,False]
    assert out.split.tolist()==["train","test","omitted","omitted"]


def test_diagnostic_dispatch_without_geometry(tmp_path,monkeypatch):
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v3")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","eligibility"])
    seen=[]
    monkeypatch.setattr(split_exports,"latest_partition",lambda root,version:root/"input")
    monkeypatch.setattr(er,"build_eligibility_review",lambda root,inputs:seen.append(inputs) or root/"output")
    assert diagnostic_cli.run_diagnostic(tmp_path,args,parser)==tmp_path/"output"
    assert seen==[tmp_path/"input"]
