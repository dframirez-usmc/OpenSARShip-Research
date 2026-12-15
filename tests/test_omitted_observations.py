"""Regression coverage for observation quality omissions and export gates."""
import pandas as pd
from opensarship import omitted_observations as om, split_exports as sx, vqa
from test_geometry_review import fixture_row

def test_singletons_do_not_remove_observations():
    # f has two singleton labels after g is quarantined, but remains usable.
    pairs=[("a","A","X"),("b","A","Y"),("c","B","Y"),("d","B","Y"),
           ("e","B","Y"),("f","C","Z"),("g","C","Z"),("h",None,None)]
    obs=pd.DataFrame([{"observation_id":k,"flag_identity_conflict":k=="g",
                       "flag_canonical_component_conflict":False} for k,_,_ in pairs])
    tax=pd.DataFrame([{"observation_id":k,"ais_taxonomy_type":a,"marinetraffic_taxonomy_type":m,
                      "ais_taxonomy_provenance":"observed_source","marinetraffic_taxonomy_provenance":"observed_source"} for k,a,m in pairs])
    rec=pd.DataFrame([{"observation_id":k,"object_status":"reported_non_vessel" if k=="e" else "ship_candidate_not_independently_verified",
                       "native_patch_candidate":True} for k,_,_ in pairs])
    images=pd.DataFrame([{"image_id":k+rep,"observation_id":k,"image_representation":rep} for k,_,_ in pairs for rep in ("Patch_Uint8","Patch_RGB")])
    q=pd.DataFrame({"image_id":images.image_id,"flag_research_excluded":False})
    rows,ims,summary=om.classify(obs,tax,rec,images,q)
    assert {r["observation_id"] for r in rows if not r["flag_observation_omitted"]}=={"a","b","c","d","f","h"}
    assert summary["singleton_rounds"]==0
    assert summary["identity_label_review_observations"]==1
    assert summary["observation_reason_counts"]["identity_conflict"]==1
    g=next(r for r in rows if r["observation_id"]=="g")
    assert g["flag_identity_label_review"] and g["flag_observation_omitted"]
    assert "sar_manual_length_m" in __import__("json").loads(g["label_omissions_json"])
    assert summary["omitted_images"]==10
    assert all(r["flag_image_omitted"] for r in ims if r["representation"]=="Patch_RGB")
    assert summary["source_type_support_after"]["marinetraffic"]["X"]==1
    assert summary["source_type_support_after"]["ais"]["A"]==2

def test_export_removes_observations_and_images(tmp_path):
    a,_=fixture_row(tmp_path,"a","train")
    b,_=fixture_row(tmp_path,"b","test")
    for row in (a,b):
        rgb=dict(row["image_records"][0],image_id=row["observation_id"]+"-rgb")
        rgb["benchmark"]=dict(rgb["benchmark"],image_representation="Patch_RGB")
        row["image_records"].append(rgb);row["dual_view_records"]=[]
    frame=pd.DataFrame([a,b])
    o=pd.DataFrame({"observation_id":["a","b"],"flag_observation_omitted":[True,False]})
    im=pd.DataFrame({"image_id":["a-image","a-rgb","b-image","b-rgb"],"flag_image_omitted":[True,True,False,True]})
    out=sx.filter_omitted(frame,o,im)
    assert out.observation_id.tolist()==["b"]
    assert [r["image_id"] for r in out.image_records.iloc[0]]==["b-image"]
    assert len(frame.image_records.iloc[1])==2
    assert "Patch_RGB" not in vqa.REPRESENTATIONS
    assert list(vqa.select_images(b,["Patch_RGB"],["VV"]))[-1][1]=="patch_rgb_mothballed"


def test_completed_taxonomies_are_preserved_for_vqa_support():
    pairs=[("a","A","X","observed_source","observed_source"),
           ("b","A","Y","same_vessel_observed_donors","cross_standard_translation"),
           ("c","C","Z","cross_standard_translation","observed_source"),
           ("d","D","Z","observed_source","same_vessel_observed_donors"),
           ("e","E","W","cross_standard_translation","same_vessel_observed_donors"),
           ("f",None,"Q","unavailable","observed_source"),
           ("g","G",None,"observed_source","unavailable")]
    obs=pd.DataFrame([{"observation_id":k} for k,*_ in pairs])
    tax=pd.DataFrame([{"observation_id":k,"ais_taxonomy_type":a,"marinetraffic_taxonomy_type":m,
                       "ais_taxonomy_provenance":ap,"marinetraffic_taxonomy_provenance":mp} for k,a,m,ap,mp in pairs])
    rec=pd.DataFrame([{"observation_id":k,"object_status":"ship_candidate_not_independently_verified",
                       "native_patch_candidate":True} for k,*_ in pairs])
    images=pd.DataFrame([{"observation_id":k,"image_id":k,"image_representation":"Patch_Uint8"} for k,*_ in pairs])
    q=pd.DataFrame({"image_id":images.image_id,"flag_research_excluded":False})
    rows,_,summary=om.classify(obs,tax,rec,images,q)
    by_id={r["observation_id"]:r for r in rows}
    assert not any(r["flag_observation_omitted"] for r in by_id.values())
    assert by_id["b"]["ais_type_support_before"]==2
    assert by_id["b"]["ais_taxonomy_provenance"]=="same_vessel_observed_donors"
    assert by_id["c"]["marinetraffic_type_support_after"]==2
    assert by_id["f"]["ais_type_support_before"] is None
    assert summary["singleton_rounds"]==0

def test_reviewed_multi_target_observation_suppressed_before_export():
    bad=next(iter(om.REVIEWED_BAD_CHIPS))
    ids=[bad,"valid"]
    obs=pd.DataFrame({"observation_id":ids})
    tax=pd.DataFrame({"observation_id":ids,"ais_taxonomy_type":["A","A"],"marinetraffic_taxonomy_type":["X","X"]})
    rec=pd.DataFrame({"observation_id":ids,"object_status":["ship_candidate_not_independently_verified"]*2,"native_patch_candidate":[True]*2})
    images=pd.DataFrame({"observation_id":ids,"image_id":["a","b"],"image_representation":["Patch_Uint8"]*2})
    q=pd.DataFrame({"image_id":["a","b"],"flag_research_excluded":[False,False]})
    rows,im,s=om.classify(obs,tax,rec,images,q)
    assert [r["observation_id"] for r in rows if r["flag_observation_omitted"]]==[bad]
    assert next(r for r in rows if r["observation_id"]==bad)["omission_reasons"]==["native_patch_quality"]
    assert [r["image_id"] for r in im if r["flag_image_omitted"]]==["a"]
    assert s["retained_observations"]==1
