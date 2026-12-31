"""Common-height native recovery independently validates exact complex data."""
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from opensarship import acquisition as acq
from opensarship.sentinel1 import native_common_height_recovery as r
from test_sentinel1_context_geometry_experiment import target_geometry


def fixture(tmp_path):
    m=dict(scene_id="s",measurement_path="s.tif",measurement_sha256="s-hash",annotation_sha256="s-ann",
        annotation_path="s.xml",polarization="VV",swath="IW1",width_px=200,height_px=200,bursts=1,azimuth_time_interval_s=1.)
    mid=r.sv.measurement_id(m);model=target_geometry(m)
    e=dict(scene_id="s",raster_id="r",observation_id="o",chip_sha256="chip",baseline_status="old",
        recovery_status="old_review",selected_bands=0)
    c=dict(raster_id="r",observation_id="o",sha256="chip",channel_count=1,polarization="VV")
    position=dict(position_id="pos",latitude=0.,longitude=0.)
    g=SimpleNamespace(root=acq.filesystem_root(tmp_path),roster={"s":dict(scope="canonical",polarizations="VV")},models={mid:model},
        measures=[m],plan=dict(rows=[dict(scene_id="s")],records=[{}]),products={"s":dict(archive_sha256="archive")})
    return g,m,e,c,position


def test_common_height_prior_and_no_ais_fallback(tmp_path):
    g,m,e,c,pos=fixture(tmp_path)
    t,ps=r.prior_rows(g,e,c,pos,[m])
    assert t["valid_priors"]==1 and t["status"]=="common_height_native_prior_planned"
    assert ps[0]["prior_center_x"]==pytest.approx(100) and ps[0]["prior_center_y"]==pytest.approx(100)
    assert ps[0]["prior_burst_index"]==0 and ps[0]["prior_position_id"]=="pos"
    t,ps=r.prior_rows(g,e,c,None,[m])
    assert t["status"]=="no_unique_reported_sar_center" and t["valid_priors"]==0
    g.models={};t,ps=r.prior_rows(g,e,c,pos,[m])
    assert t["status"]=="incomplete_common_height_geometry"


def test_exact_raw_complex_recovery_and_previous_conflict(tmp_path,monkeypatch):
    g,m,e,c,pos=fixture(tmp_path);t,ps=r.prior_rows(g,e,c,pos,[m])
    a=np.random.default_rng(7).integers(-100,100,(200,200))+1j*np.random.default_rng(3).integers(-100,100,(200,200))
    chip=a[94:107,94:107,None]
    monkeypatch.setattr(r.bulk,"_product",lambda row,cat:row)
    monkeypatch.setattr(r.slc,"read_chip",lambda root,c:chip)
    @contextmanager
    def read(*args,**kwargs):
        assert kwargs["archive_sha256"]=="archive" and kwargs["complex_source"] is True
        yield a
    monkeypatch.setattr(r.reg,"measurement_array",read)
    obs={"o":dict(evidence_json='{"center_x":101,"center_y":101}')}
    out=r.scene_tables(g,"s",[t],ps,{"r":c},obs,{},8,1)
    assert out["raster_evidence"][0]["status"]=="provisional_exact_common_height_recovery"
    assert r.score_summary(out)["new_exact_candidate_rasters"]==1
    assert len(out["coordinates"])==5 and out["transforms"][0]["source_x0"]==94
    chosen=[x for x in out["window_comparisons"] if x["status"]=="provisional_high_concordance"]
    assert len(chosen)==2
    old=dict(chosen[0],source_x0=95)
    out=r.scene_tables(g,"s",[t],ps,{"r":c},obs,{"r":[old]},8,1)
    assert out["raster_evidence"][0]["status"]=="previous_high_peak_conflict_review" and not out["transforms"]
    # Positive old peak at the identical location does not invalidate new evidence.
    out=r.scene_tables(g,"s",[t],ps,{"r":c},obs,{"r":chosen},8,1)
    assert out["raster_evidence"][0]["selected_bands"]==1
    # High NCC is not equivalent to raw equality.
    chip=chip*1.001
    out=r.scene_tables(g,"s",[t],ps,{"r":c},obs,{},8,1)
    assert out["raster_evidence"][0]["status"]=="nonexact_or_invalid_window_review" and not out["transforms"]


def test_plan_and_scene_roundtrip(tmp_path,monkeypatch):
    g,m,e,c,pos=fixture(tmp_path);t,ps=r.prior_rows(g,e,c,pos,[m])
    out={"targets":[t],"priors":ps,"review_followup":[]}
    out={k:r.exp.typed(v,r.PLAN_SPECS[k]) for k,v in out.items()}
    dest,_=r.snapshots.publish(g.root,r.FAMILY,r.SCHEMA,dict(policy=r.POLICY),r.PLAN_SPECS,out,r.plan_summary(out))
    manifest=r.bulk._plain_manifest(dest,r.SCHEMA)
    assert r.tr.relation(dest,manifest,"priors")==out["priors"]
    assert r.tr.relation(dest,manifest,"targets")==out["targets"]


def test_plan_and_score_open_versioned_canonical_component(tmp_path,monkeypatch):
    """Exercise the actual canonical component layout and both public stages."""
    g,m,e,c,pos=fixture(tmp_path)
    specs=dict(observations="observation_id:s scene_id:s evidence_json:s",
        rasters="raster_id:s observation_id:s sha256:s channel_count:i polarization:s kind:s representation:s",
        position_evidence="position_id:s observation_id:s kind:s frame:s status:s latitude:f longitude:f")
    tables=dict(observations=[dict(observation_id="o",scene_id="s",evidence_json='{"center_x":101,"center_y":101}')],
        rasters=[dict(c,kind="native",representation="Patch")],
        position_evidence=[dict(pos,observation_id="o",kind="sar_center",frame="reported_geographic",status="available"),
            dict(pos,position_id="ais",observation_id="o",kind="ais_reported",latitude=1.,longitude=1.,
                frame="reported_geographic",status="available")])
    cp,_=r.snapshots.publish(g.root,("enhancements","vtor","canonical",r.vtor_canonical.VERSION),
        r.vtor_canonical.SCHEMA,{},specs,tables,{})
    cr=r.ov.ref(g.root,cp)
    g.plan["parent"]=dict(canonical_path=cr["path"],canonical_manifest_sha256=cr["sha256"])
    evidence=[dict(e,dataset="opensarship",product_type="SLC"),dict(e,raster_id="resolved",selected_bands=1,
        dataset="opensarship",product_type="SLC")]
    g.graph=SimpleNamespace(manifest=dict(identity=dict(parents=dict(canonical=cr))),
        ref=dict(path="spatial",sha256="spatial-hash"),
        read=lambda name:SimpleNamespace(to_pylist=lambda:evidence))
    queue=[dict(dataset="opensarship",product_type="SLC",scene_id="s",raster_id="r",observation_id="o",
        patch_id=None,reason="native_registration_unresolved"),
        dict(dataset="ossdd",product_type="GRD",scene_id="other",raster_id=None,observation_id=None,
            patch_id="p",reason="ossdd_no_product_hypothesis")]
    rp,_=r.snapshots.publish(g.root,r.review.FAMILY,r.review.SCHEMA,dict(policy=r.review.POLICY),
        dict(review_queue=r.review.SPECS["review_queue"]),dict(review_queue=queue),{})
    comp,_=r.snapshots.publish(g.root,r.exp.SCORE_FAMILY,r.exp.SCORE_SCHEMA,{}, {}, {}, {})
    g.parents=dict(review=r.ov.ref(g.root,rp));g.terrain_ref=dict(path="terrain",sha256="terrain")
    g.rd_ref=dict(path="rd",sha256="rd")
    monkeypatch.setattr(r,"open_comparison",lambda root,path:(g,comp,{}))
    # Real path ownership, manifest verification, relation reads, roster and
    # planning. Only the upstream experiment loader and source imagery are
    # synthetic here.
    plan,summary=r.plan(g.root,comp)
    assert summary["targeted_slc_rasters"]==1 and summary["review_rows_preserved"]==2
    assert summary["valid_priors"]==1
    assert r.sv.rows(plan,"targets")[0]["reported_position_id"]=="pos"
    assert r.sv.rows(plan,"review_followup")[1]["disposition"]=="retained_for_separate_followup"
    assert r.plan(g.root,comp)[0]==plan

    a=np.random.default_rng(7).integers(-100,100,(200,200))+1j*np.random.default_rng(3).integers(-100,100,(200,200))
    @contextmanager
    def materialize(*args,**kwargs):
        yield a
    monkeypatch.setattr(r,"old_positives",lambda g,targets:({},8))
    monkeypatch.setattr(r.bulk,"_product",lambda row,cat:row)
    monkeypatch.setattr(r.slc,"read_chip",lambda root,chip:a[94:107,94:107,None])
    monkeypatch.setattr(r.reg,"measurement_array",materialize)
    result,stats=r.score(g.root,plan,reserve=1_000_000_000)
    assert stats["new_exact_candidate_rasters"]==1 and stats["checkpoint_review_scenes"]==0
    assert stats["review_rows_preserved"]==2
    assert r.score(g.root,plan,reserve=1_000_000_000)[0]==result

    # A valid but unrelated component cannot be substituted through either
    # lineage, nor may an artifact in the model-wrapper family be substituted.
    g.plan["parent"]["canonical_manifest_sha256"]="different"
    with pytest.raises(ValueError,match="Canonical plan and spatial VTOR"):
        r.canonical(g)
    g.plan["parent"]["canonical_manifest_sha256"]=cr["sha256"]
    wrong,_=r.snapshots.publish(g.root,("enhancements","vtor","models","canonical"),
        r.vtor_canonical.SCHEMA,{},specs,tables,{})
    wr=r.ov.ref(g.root,wrong)
    g.graph.manifest["identity"]["parents"]["canonical"]=wr
    g.plan["parent"]=dict(canonical_path=wr["path"],canonical_manifest_sha256=wr["sha256"])
    with pytest.raises(ValueError,match="outside expected artifact family"):
        r.canonical(g)
    g.graph.manifest["identity"]["parents"]["canonical"]=cr
    g.plan["parent"]=dict(canonical_path=cr["path"],canonical_manifest_sha256=cr["sha256"])
    (cp/"rasters.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError,match="Artifact hash mismatch"):
        r.score(g.root,plan,reserve=1_000_000_000)
