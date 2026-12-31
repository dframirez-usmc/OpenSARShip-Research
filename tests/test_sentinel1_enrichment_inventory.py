"""Synthetic catalogue / diagnostic tests, no external requests or payloads."""
from datetime import datetime, timezone
import json
from urllib.parse import urlencode
from uuid import UUID

import pytest
from opensarship.sentinel1 import enrichment_inventory as inv, enrichment_review as review
from opensarship.sentinel1 import snapshots, spatial_vtor as sv

UID1=str(UUID(int=1))
UID2=str(UUID(int=2))
UID3=str(UUID(int=3))
UID4=str(UUID(int=4))
S1="S1A_IW_GRDH_1SDV_20150101T235950_20150102T000015_004000_000ABC_A001"
S2="S1A_IW_SLC__1SDV_20150101T235950_20150102T000015_004000_000ABC_A002"
ORBIT="S1A_OPER_AUX_POEORB_OPOD_20210317T121444_V20150101T225936_20150103T005939.EOF"
OCN="S1A_IW_OCN__2SDV_20150101T235950_20150102T000015_004000_000ABC_A003.SAFE"
ETA="S1A_IW_ETA__AXDV_20150101T235950_20150102T000015_004000_000ABC_A004.SAFE"
POLY={"type":"Polygon","coordinates":[[[179,1],[-179,1],[-179,2],[179,2],[179,1]]]}


def sources():
    return [dict(scene_id=sid,uuid=uid,scope=scope,platform="S1A",mode="IW",orbit="004000",take="000ABC",product_type=typ,
        product_code=code,polarizations="VH,VV",start_utc="2015-01-01T23:59:50Z",stop_utc="2015-01-02T00:00:15Z",footprint_json=json.dumps(POLY))
        for sid,uid,scope,typ,code in ((S1,UID1,"canonical","GRD","GRDH"),(S2,UID2,"supplemental","SLC","SLC_"))]


def item(name,uid=UID3,size=123):
    return dict(Name=name,Id=uid,Online=True,ContentLength=size,ContentDate={"Start":"2015-01-01T23:59:50Z","End":"2015-01-02T00:00:15Z"},
                GeoFootprint=POLY,DownloadLink="https://example.invalid/?token=secret")


def data(items,**kw):
    return json.dumps(dict(value=items,**kw)).encode()


def results(specs,items):
    return [inv.lookup(s,fetcher=lambda url:data(items(s)),sleep=lambda _:None) for s in specs]


def test_inventory_cross_midnight_and_replay(tmp_path):
    roster=sources();specs=inv.query_specs(roster)
    assert len([s for s in specs if s["kind"]=="take"])==1
    assert {s["scope"] for s in specs if s["kind"]=="orbit"}=={"20141230","20141231","20150101","20150102"}
    rs=results(specs,lambda s:[item(ORBIT)] if s["scope"]=="20150101" else [item(OCN,UID4)] if s["kind"]=="take" else [])
    tables,summary=inv.build(roster,specs,rs)
    assert summary["incomplete_queries"]==0 and summary["nominations"]==2 and summary["nominated_catalogue_bytes"]==246
    assert all(r["linked_products"]==2 for r in tables["acquisition_nominations"])
    assert "secret" not in json.dumps(rs)
    path,_=snapshots.publish(tmp_path,inv.FAMILY,inv.SCHEMA,{"fixture":True},inv.SPECS,tables,summary)
    assert all(sv.rows(path,k)==v for k,v in tables.items())
    assert inv.build(roster,specs,rs)==(tables,summary)


def test_paginated_partial_and_unsafe_nextlink():
    spec=inv.query_specs(sources())[-1]
    link=inv.prior.ENDPOINT+"?"+urlencode({"$filter":spec["clause"],"$skip":"1"})
    r=inv.lookup(spec,fetcher=lambda url:data([item(OCN)],**{"@odata.nextLink":link}) if "$skip" not in url and "%24skip" not in url else data([]),sleep=lambda _:None)
    assert r["status"]=="complete" and len(r["pages"])==2
    r=inv.lookup(spec,fetcher=lambda _:data([item(OCN)],**{"@odata.nextLink":"https://example.invalid?token=secret"}),sleep=lambda _:None)
    assert r["status"]=="incomplete_pagination" and "secret" not in json.dumps(r)


def test_ambiguous_and_incomplete_orbit_not_nominated():
    specs=inv.query_specs(sources())
    other=ORBIT.replace("20210317","20210318")
    rs=results(specs,lambda s:[item(ORBIT),item(other,UID4)] if s["scope"]=="20150101" else [])
    tables,summary=inv.build(sources(),specs,rs)
    assert summary["nominations"]==0
    assert {r["status"] for r in tables["source_coverage"] if r["kind"]=="AUX_POEORB"}=={"multiple_candidates_review"}
    rs=results(specs,lambda s:[item(ORBIT)] if s["scope"]=="20150101" else [])
    rs[0]["status"]="network_unavailable"
    tables,summary=inv.build(sources(),specs,rs)
    assert summary["nominations"]==0
    assert {r["status"] for r in tables["source_coverage"] if r["kind"]=="AUX_POEORB"}=={"incomplete_query_scope"}


def test_dateline_footprint_and_etad_never_nominated():
    assert inv.footprint_overlap(POLY,{"type":"Polygon","coordinates":[[[-179.9,1.2],[-179.5,1.2],[-179.5,1.5],[-179.9,1.5],[-179.9,1.2]]]}) is True
    assert inv.footprint_overlap(POLY,{"type":"Polygon","coordinates":[[[0,0],[1,0],[1,1],[0,1],[0,0]]]}) is False
    specs=inv.query_specs(sources());rs=results(specs,lambda s:[item(ETA)] if s["kind"]=="take" else [])
    tables,summary=inv.build(sources(),specs,rs)
    assert summary["nominations"]==0
    assert {r["status"] for r in tables["product_links"]}=={"etad_lineage_review","not_applicable_grd"}


def test_unknown_size_conflicting_dates_and_uuid():
    specs=inv.query_specs(sources())
    rs=results(specs,lambda s:[item(OCN,UID1)] if s["kind"]=="take" else [])
    tables,summary=inv.build(sources(),specs,rs)
    assert summary["nominations"]==0 and tables["product_inventory"][0]["status"]=="catalogue_conflict"
    rs=results(specs,lambda s:[item(OCN,UID3,None)] if s["kind"]=="take" else [])
    tables,summary=inv.build(sources(),specs,rs)
    assert summary["nominations"]==0 and tables["product_inventory"][0]["status"]=="catalogue_access_or_size_review"


def test_read_only_review_strata_and_queue():
    import pyarrow as pa
    class Graph:
        def read(self,name):
            return pa.Table.from_pylist(tables[name])
    measurement=dict(measurement_id="m",scene_id=S1,polarization="VV",swath="IW")
    tables=dict(raster_evidence=[dict(raster_id="r",dataset="opensarship",scene_id=S1,product_type="GRD",baseline_status="review",recovery_status=None,selected_bands=0,geographic_point_reviews=0,component_path="a",band_center_separation_m=None)],
                patch_evidence=[],transforms=[],measurements=[measurement],coordinates=[])
    q=dict(dataset="opensarship",product_type="GRD",scene_id=S1,raster_id="r",observation_id="o",patch_id=None,reason="native_registration_unresolved")
    s=dict(search_id="s",source_scene_id=S1,target_scene_id=S2,source_measurement_id="m",target_product_type="SLC",dataset="opensarship",polarization="VV",observation_id="o",patch_id=None,geographic_priors=1,scored_priors=1,best_ncc=.4,status="context_score_review")
    c=dict(s,target_swath="IW1",peak_margin=.05,boundary=True,source_affine_error_m=1.,target_affine_error_m=2.)
    out,summary=review.diagnostics(Graph(),[q],dict(searches=[s],candidates=[c]),sources())
    assert summary["review_rows_preserved"]==1 and summary["context_searches"]==1
    assert summary["SLC"]=={"searches":1,"unique_searches":0}
    assert len(out["context_search_strata"])==2 and out["context_prior_strata"][0]["boundary_peaks"]==1
    assert out["review_followup"][0]["reason"]==q["reason"]


def test_run_preview_and_verified_offline_replay(tmp_path,monkeypatch):
    monkeypatch.setattr(inv,"open_inputs",lambda root,path:(tmp_path,sources(),{"fixture":True},None,None,None))
    def refuse(_):raise AssertionError("No network expected")
    path,summary=inv.run(tmp_path,"ignored",fetcher=refuse)
    assert path is None and summary["source_products"]==2 and not (tmp_path/"enhancements").exists()
    path,summary=inv.run(tmp_path,"ignored",mode="lookup",fetcher=lambda _:data([]))
    assert summary["nominations"]==0 and summary["incomplete_queries"]==0
    assert inv.run(tmp_path,"ignored",mode="replay",replay=path,fetcher=refuse)==(path,summary)
    (path/"summary.json").write_text("{}")
    with pytest.raises(ValueError,match="Artifact hash mismatch"):
        inv.run(tmp_path,"ignored",mode="replay",replay=path,fetcher=refuse)


def test_slc_outlier_lineage_kept():
    import pyarrow as pa
    class Graph:
        def read(self,name):return pa.Table.from_pylist(tables[name])
    raster=dict(raster_id="r",observation_id="o",dataset="opensarship",scene_id=S2,product_type="SLC",selected_bands=2,
                geographic_point_reviews=0,component_path="source",band_center_separation_m=201.608)
    measurements=[];transforms=[];coordinates=[]
    for i,pol in enumerate(("VV","VH")):
        m=dict(measurement_id=pol,scene_id=S2,polarization=pol,swath="IW1",measurement_sha256="a"*64,annotation_sha256="b"*64)
        t=dict(transform_id=pol,measurement_id=pol,raster_id="r",polarization=pol,exact_complex=True,i_ncc=1.,q_ncc=1.,
               method="slc_geographic",orientation="identity",ncc=1.,peak_margin=.1,component_path="source")
        p=dict(transform_id=pol,measurement_id=pol,dataset="opensarship",scene_id=S2,raster_id="r",observation_id="o",point_kind="chip_center",
               burst_index=1,burst_local_line=10.,azimuth_time_utc="2015-01-01T23:59:55Z",source_x=20.,source_y=30.+i,latitude=1.,longitude=2.+i*.001,
               interpolation_sensitivity_m=0.,tie_time_span_max_s=1.,status="slc_time_grid_interpolation_candidate")
        measurements.append(m);transforms.append(t);coordinates.append(p)
    tables=dict(raster_evidence=[raster],patch_evidence=[],transforms=transforms,measurements=measurements,coordinates=coordinates)
    out,s=review.diagnostics(Graph(),[],dict(searches=[],candidates=[]),sources())
    assert s["slc_max_band_center_separation_m"]==201.608
    assert {r["polarization"] for r in out["slc_outlier_bands"]}=={"VV","VH"}
    assert all(r["annotation_sha256"]=="b"*64 for r in out["slc_outlier_bands"])
