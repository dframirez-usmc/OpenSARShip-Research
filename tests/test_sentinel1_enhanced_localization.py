"""D39 local geometry and image controls, raw witnesses, checkpoints and conflicts."""
from contextlib import contextmanager
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from opensarship.sentinel1 import (enhanced_localization as loc, enhanced_validation_plan as vp,
    enhanced_context_review as er, geolocation as geo, inverse_grid as ig, release_review as rr,
    native_common_height_recovery as rec, snapshots, spatial_vtor as sv)
from opensarship.ossdd import vtor as ov


def model():
    degree=math.degrees(10/6371008.8)
    points=[dict(pixel=x,line=y,latitude=y*degree,longitude=x*degree,status="present") for x in (0,299) for y in (0,299)]
    return ig.PixelInverse(geo.Grid(points,300,300)),None


def transform(id,dataset,pol):
    return dict(transform_id=id,dataset=dataset,patch_id="p" if dataset=="ossdd" else None,
        observation_id="o" if dataset=="opensarship" else None,raster_id="p"+pol if dataset=="ossdd" else "n",
        measurement_id="s"+pol,measurement_sha256="s"+pol,exact_pixel_fraction=1.,
        width_px=50,height_px=50,affine_a=1,affine_b=0,affine_c=120,affine_d=0,affine_e=1,affine_f=120)


def test_geometry_both_origins_and_target_support():
    m=model();t=transform("p","ossdd","VV")
    row=dict(annotation_kind="aabb",origin=0,offset_east_m=10.,offset_north_m=-20.,burst_index=None)
    job=dict(row=row,transform=t,raw=dict(raw_coordinates_json="[15,15,25,25]",patch_x=20.,patch_y=20.))
    a,poly=loc.geometry(job,m,m)
    assert a["source_center_x"]==140 and a["target_center_x"]==pytest.approx(141,abs=.001)
    assert a["target_center_y"]==pytest.approx(138,abs=.001)
    b,_=loc.geometry(dict(job,row=dict(row,origin=1)),m,m)
    assert b["source_center_x"]==139 and b["target_center_x"]==pytest.approx(140,abs=.001)
    assert loc.mask_for(poly,8).sum()>=4
    # Ordered valid polygon preserved; crossing vertices and origin bounds rejected.
    with pytest.raises(ValueError,match="raw_polygon_review"):
        loc.polygon("[1,1,4,4,4,1,1,4]","rbb",0,50,50)
    with pytest.raises(ValueError,match="raw_polygon_review"):
        loc.polygon("[0,0,10,10]","aabb",1,50,50)
    with pytest.raises(ValueError,match="target_polygon_support_review"):
        loc.geometry(dict(job,row=dict(row,offset_east_m=5000.)),m,m)


def test_local_scores_matched_and_competing_controls():
    m=model();r=dict(source_center_x=140.,source_center_y=140.,target_center_x=140.,target_center_y=140.,burst_index=None)
    y,x=np.mgrid[:300,:300]
    rng=np.random.default_rng(1)
    a=1.+rng.random((300,300))*.1+np.exp(-((x-139)**2+(y-142)**2)/8)*25
    poly=np.array([[-50,-50],[50,-50],[50,50],[-50,50]])
    result=loc.scores(r,poly,a,a,m,m)
    assert result["status"]=="local_controls_outscored_review"
    assert result["localized_ncc"]==pytest.approx(1.) and result["local_control_margin"]>0
    # Deliberately shifted image should favor one of the displaced controls.
    shift=int(result["control_shift_m"]/loc.STEP)
    b=np.roll(a,shift,axis=1)
    bad=loc.scores(r,poly,a,b,m,m)
    assert bad["status"]=="local_control_competition_review" and bad["control_east_ncc"]>bad["localized_ncc"]
    tiny=np.array([[-1,-1],[1,-1],[1,1],[-1,1]])
    assert loc.scores(r,tiny,a,a,m,m)["status"]=="local_roi_sample_review"
    assert loc.scores(r,poly,np.ones_like(a),np.ones_like(a),m,m)["status"]=="local_constant_score_review"


def test_overlap_distinct_observation_only():
    a=dict(localization_id="a",unit_id="u",observation_id="o",target_measurement_id="m",origin=0,context_anchor="ossdd",
        target_polygon_json="[[0,0],[5,0],[5,5],[0,5]]")
    b=dict(a,localization_id="b",unit_id="v",observation_id="q",target_polygon_json="[[4,0],[9,0],[9,5],[4,5]]")
    c=dict(a,localization_id="c",context_anchor="opensarship")
    d=dict(a,localization_id="d") # same observation, no competing association
    conflicts,by=loc.overlap_conflicts([a,b,c,d])
    assert len(conflicts)==2 and by["u"]=={"q"} and by["v"]=={"o"}
    assert conflicts[0]["overlap_iou"]==pytest.approx(1/9)


def fixture(tmp_path,monkeypatch):
    # Real immutable review/plan/checkpoints; replace the full 113-scene
    # geometry loader and archive reader with verified-shaped local fixtures.
    from test_sentinel1_enhanced_context_review import fixture as context
    groups,bands,pairs,observations,evidence=context()
    transforms={};measures={}
    for b in bands:
        pol=b["polarization"];dataset="opensarship" if b["group_id"]=="opensarship" else "ossdd"
        tid=b["group_id"]+pol;transforms[tid]=transform(tid,dataset,pol)
        b.update(source_transform_id=tid,source_measurement_sha256="s"+pol,target_measurement_sha256="t"+pol,
                 target_annotation_sha256="ta"+pol,burst_index=None,source_x=140.,source_y=140.)
        measures["s"+pol]=dict(scene_id="s",polarization=pol,measurement_sha256="s"+pol)
        measures["t"+pol]=dict(scene_id="t",polarization=pol,measurement_sha256="t"+pol,annotation_sha256="ta"+pol)
    for e in evidence:e.update(measurement_sha256="s"+e["polarization"],raw_coordinates_json="[15,15,25,25]",patch_x=20.,patch_y=20.)
    nom=er.tri_source(groups,bands,pairs,observations,evidence)
    assert nom[0]["status"]==vp.CANDIDATE
    qp,_=snapshots.publish(tmp_path,rr.FAMILY,rr.SCHEMA,dict(policy=rr.POLICY),
        {"detection_evidence":rr.SPECS["detection_evidence"]},{"detection_evidence":rec.typed(evidence,rr.SPECS["detection_evidence"])},{})
    cp,_=snapshots.publish(tmp_path,loc.exp.SCORE_FAMILY,loc.exp.SCORE_SCHEMA,{},{"placeholder":"i:i"},{"placeholder":[]},{})
    graph=SimpleNamespace(ref=dict(path="fixture",sha256="fixture"),read=lambda _:SimpleNamespace(to_pylist=lambda:list(transforms.values())))
    g=SimpleNamespace(root=tmp_path,graph=graph,parents={"review":ov.ref(tmp_path,qp)},sup=dict(rows=[dict(scene_id="t",linked_canonical_scenes=["s"])],records=[{}]),
        plan=dict(rows=[dict(scene_id="s")],records=[{}]),byid=measures,models={k:model() for k in measures},
        roster={k:dict(product_type="GRD") for k in ("s","t")},products={k:dict(archive_sha256=k) for k in ("s","t")})
    ep,_=snapshots.publish(tmp_path,er.FAMILY,er.SCHEMA,dict(policy=er.POLICY,comparison=ov.ref(tmp_path,cp),spatial_vtor=graph.ref,review=ov.ref(tmp_path,qp)),
        {"context_bands":er.BAND,"tri_source_nominations":er.LINK},{"context_bands":rec.typed(bands,er.BAND),"tri_source_nominations":rec.typed(nom,er.LINK)},{})
    plan,_=vp.run(tmp_path,ep)
    monkeypatch.setattr(rec,"open_comparison",lambda *args:(g,cp,{}))
    monkeypatch.setattr(loc.bulk,"_product",lambda row,record:row)
    calls=[]
    @contextmanager
    def array(root,product,measurement,*args,**kwargs):
        calls.append((product["scene_id"],measurement["polarization"]))
        rng=np.random.default_rng(12);a=rng.random((300,300))+np.exp(-((np.arange(300)[None,:]-139)**2+(np.arange(300)[:,None]-142)**2)/10)*20
        yield a
    monkeypatch.setattr(loc.reg,"measurement_array",array)
    return plan,calls


def test_manifest_plan_geometry_score_replay(tmp_path,monkeypatch):
    plan,calls=fixture(tmp_path,monkeypatch)
    p,s=loc.run(tmp_path,plan)
    assert s["review_units"]==1 and s["localization_rows"]==8 and s["geometry_supported"]==8
    assert not calls and s["promoted_labels"]==0
    replay,r=loc.run(tmp_path,plan)
    assert p==replay and r["reused_scene_checkpoints"]==1
    q,t=loc.run(tmp_path,plan,scored=True)
    assert q!=p and t["scored_rows"]==8 and t["verified_vessel_associations"]==0
    assert len(calls)==4
    u=sv.rows(q,"unit_review")[0]
    assert u["status"]=="all_local_controls_outscored_review"
    assert loc.run(tmp_path,plan,scored=True)[0]==q and len(calls)==4
    (plan/"review_units.parquet").write_bytes(b"tamper")
    with pytest.raises(ValueError):loc.run(tmp_path,plan)
