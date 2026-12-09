"""Regression coverage for observation-level singleton pruning and export gates."""
import pandas as pd
from opensarship import omitted_observations as om, split_exports as sx, vqa
from test_geometry_review import fixture_row

def test_iterative_singletons_and_nonvessels():
    # a's unique MT type removes a; then b's AIS type loses its only peer.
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
    assert {r["observation_id"] for r in rows if not r["flag_observation_omitted"]}=={"c","d","h"}
    assert summary["singleton_rounds"]==2
    assert summary["observation_reason_counts"]["identity_conflict"]==1
    assert summary["omitted_images"]==13
    assert all(r["flag_image_omitted"] for r in ims if r["representation"]=="Patch_RGB")
    assert all(n>=2 for counts in summary["source_type_support_after"].values() for n in counts.values())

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
