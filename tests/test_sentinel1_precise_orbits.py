"""Synthetic orbit acquisitions and independent geometry; no live network."""
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import io
import json
from urllib.parse import parse_qs,urlsplit
import zipfile

import numpy as np
import pytest

from opensarship.sentinel1 import enrichment_inventory as inv, enrichment_discovery as discovery, precise_orbits as po, enrichment_geometry as geo, metadata, spatial_vtor as sv
from test_sentinel1_enrichment_inventory import sources,item,data,results,ORBIT,OCN,UID3,UID4,S1,S2

COG=S1[:-4]+"A009_COG.SAFE"


def eof(name=ORBIT,quality="NOMINAL",frame="EARTH_FIXED",bad_units=False):
    sat,_,start,stop=inv.ORBIT.fullmatch(name).groups()
    fmt=lambda d:d.strftime("%Y-%m-%dT%H:%M:%S")
    ts=inv.utc("2015-01-01T23:58:00Z")
    vectors=[]
    for i in range(30):
        t=ts+timedelta(seconds=i*10)
        vectors.append(f'<OSV><UTC>UTC={fmt(t)}</UTC><Absolute_Orbit>+4000</Absolute_Orbit><X unit="{"km" if bad_units else "m"}">7000000</X><Y unit="m">{i*75000}</Y><Z unit="m">0</Z><VX unit="m/s">0</VX><VY unit="m/s">7500</VY><VZ unit="m/s">0</VZ><Quality>{quality}</Quality></OSV>')
    return (f'<Earth_Explorer_File><Earth_Explorer_Header><Fixed_Header><File_Name>{name.removesuffix(".EOF")}</File_Name>'
            f'<Mission>Sentinel-1{sat[-1]}</Mission><File_Type>AUX_POEORB</File_Type><Validity_Period>'
            f'<Validity_Start>UTC={fmt(inv.stamp(start))}</Validity_Start><Validity_Stop>UTC={fmt(inv.stamp(stop))}</Validity_Stop>'
            f'</Validity_Period></Fixed_Header><Variable_Header><Ref_Frame>{frame}</Ref_Frame><Time_Reference>UTC</Time_Reference>'
            f'</Variable_Header></Earth_Explorer_Header><Data_Block><List_of_OSVs count="{len(vectors)}">{"".join(vectors)}</List_of_OSVs></Data_Block></Earth_Explorer_File>').encode()


def catalogue_orbit(raw):
    r=item(ORBIT,UID3,len(raw));r["Checksum"]=[{"Algorithm":"SHA-256","Value":hashlib.sha256(raw).hexdigest()}]
    return r


def fixture_inventory(tmp_path,monkeypatch,raw):
    monkeypatch.setattr(inv,"open_inputs",lambda root,path:(tmp_path,sources(),{"review":{"path":"fixture"}},None,None,None))
    def fetch(url):
        clause=parse_qs(urlsplit(url).query)["$filter"][0]
        if "_V20150101T" in clause:return data([catalogue_orbit(raw)])
        if "_000ABC_" in clause:return data([item(COG,UID4)])
        return data([])
    p,s=inv.run(tmp_path,"fixture",mode="lookup",fetcher=fetch)
    assert s["incomplete_queries"]==1 and s["AUX_POEORB"]["coverage"]=={"single_nomination":2}
    return p


def test_family_scope_and_legacy_replay(tmp_path,monkeypatch):
    p=fixture_inventory(tmp_path,monkeypatch,eof())
    _,s=discovery.run(tmp_path,p)
    assert s["pending_queries"]==3 and s["reused_orbit_queries"]==4
    seen=[]
    def fetch(url):
        clause=parse_qs(urlsplit(url).query)["$filter"][0];seen.append(clause)
        assert "_AUX_POEORB_" not in clause
        if "_OCN_" in clause:return data([item(OCN,UID4)])
        return data([])
    dest,s=discovery.run(tmp_path,p,lookup=True,fetcher=fetch)
    assert s["incomplete_queries"]==0 and s["OCN"]["coverage"]=={"single_nomination":2}
    assert s["legacy_row_dispositions"]=={"known_cog_representation":1}
    assert len(seen)==3 and all("_GRDH_" not in q for q in seen if "GRDM_" in q)
    assert discovery.run(tmp_path,p,replay=dest,fetcher=lambda _:pytest.fail("network"))==(dest,s)
    assert inv.run(tmp_path,"fixture",mode="replay",replay=p)[1]["incomplete_queries"]==1


def test_targeted_unknown_family_stays_incomplete():
    roster=sources();specs=discovery.targeted_specs(roster,inv.query_specs(roster))
    rs=results(specs,lambda s:[item("S1A_IW_OCN_UNRECOGNIZED")] if s["kind"]=="OCN" else [])
    _,s=inv.build(roster,specs,rs)
    assert s["incomplete_queries"]==1 and s["OCN"]["coverage"]=={"incomplete_query_scope":2}
    assert s["ETAD"]["coverage"]=={"no_catalogue_match":1,"not_applicable_GRD":1}


def test_eof_and_zip_validation(tmp_path):
    raw=eof();h,rows=po.parse_eof(raw,ORBIT)
    assert h["osv_count"]==30 and h["max_gap_s"]==10 and h["frame"]=="EARTH_FIXED"
    path=tmp_path/"payload.bin";path.write_bytes(raw)
    assert po.read_payload(path,ORBIT)[1]=="raw_eof"
    with zipfile.ZipFile(path,"w") as z:z.writestr(ORBIT,raw)
    assert po.read_payload(path,ORBIT)[1]=="single_eof_zip"
    with zipfile.ZipFile(path,"w") as z:z.writestr("../"+ORBIT,raw)
    with pytest.raises(ValueError,match="roster"):po.read_payload(path,ORBIT)
    with pytest.raises(ValueError,match="coordinate"):po.parse_eof(eof(frame="INERTIAL"),ORBIT)
    with pytest.raises(ValueError,match="units"):po.parse_eof(eof(bad_units=True),ORBIT)
    with pytest.raises(ValueError):po.parse_eof(b'<!DOCTYPE a [<!ENTITY x "bad">]><a>&x;</a>',ORBIT)


def test_interpolation_quality_and_holdout():
    h,rows=po.parse_eof(eof(),ORBIT);o=po.Orbit(h,rows)
    t=inv.utc("2015-01-01T23:58:05Z")
    p,v=o.evaluate(t)
    assert np.allclose(p,[7e6,37500.,0]) and np.allclose(v,[0,7500,0])
    assert o.evaluate(t-timedelta(seconds=6)) is None
    h,rows_bad=po.parse_eof(eof(quality="DEGRADED"),ORBIT)
    assert po.Orbit(h,rows_bad).evaluate(t) is None
    assert max(r["position_residual_m"] for r in geo.holdout("a","hash",o))<1e-7
    p,v=po.hermite(np.array([0.]),np.array([0.]),np.array([8.]),np.array([12.]),2,1)
    assert np.allclose(p,[1.]) and np.allclose(v,[3.])


def fixture_acquire_orbit(tmp_path,p,raw):
    """Real retained EOF, receipt and precise-orbit component; mock only HTTP."""
    class Tokens:
        def get(self,force=False):return "secret"
    class Response:
        status_code=200
        headers={"Content-Length":str(len(raw)),"ETag":'"stable"'}
        def __init__(self):self.raw=io.BytesIO(raw)
    @contextmanager
    def opener(product,token,headers):
        assert product.uuid==UID3 and token=="secret"
        yield Response()
    tokens=Tokens()
    dest,s=po.run(tmp_path,p,mode="download",max_download_bytes=2*len(raw),tokens=tokens,
        fetcher=lambda _:data([catalogue_orbit(raw)]),opener=opener)
    return dest,s,tokens


def test_acquire_verify_reuse_and_tamper(tmp_path,monkeypatch):
    raw=eof();p=fixture_inventory(tmp_path,monkeypatch,raw)
    dest,s,tokens=fixture_acquire_orbit(tmp_path,p,raw)
    assert s["downloaded_bytes"]==len(raw) and s["source_coverage"]=={"nominal_bracketed":2}
    assert s["orbit_status"]=={"locally_verified_eof":1}
    assert len(sv.rows(dest,"orbit_vectors"))==30
    assert po.run(tmp_path,p,mode="offline",fetcher=lambda _:pytest.fail("network"),opener=lambda *_:pytest.fail("network"))[0]==dest
    assert po.run(tmp_path,p,mode="download",max_download_bytes=2*len(raw),tokens=tokens,fetcher=lambda _:pytest.fail("network"))[1]["downloaded_bytes"]==0
    assert "secret" not in (tmp_path/"downloads/sentinel1/enrichment/poeorb"/UID3/"receipt.json").read_text()
    root=po.acq.filesystem_root(tmp_path)
    inventory_ref=geo.ov.ref(root,p)
    ref,orbits,hashes,links=geo.open_orbits(root,dest,inventory_ref)
    assert ref==geo.ov.ref(root,dest) and len(orbits)==len(hashes)==1
    assert set(links)=={S1,S2}
    file=tmp_path/"downloads/sentinel1/enrichment/poeorb"/UID3/"payload.bin";file.write_bytes(raw.replace(b"7000000",b"7000001"))
    # Geometry must not consume a stale locally verified component after a byte mutation.
    with pytest.raises(ValueError):geo.open_orbits(root,dest,inventory_ref)
    _,s=po.run(tmp_path,p,mode="offline")
    assert s["orbit_status"]=={"payload_or_verification_review":1}
    assert s["source_coverage"]=={"payload_or_verification_review":2}


def test_grid_and_explicit_frame():
    a=dict(scene_id=S2,swath="IW1",polarization="VH",measurement_path="a",annotation_sha256="a"*64)
    b=dict(a,polarization="VV",measurement_path="b",annotation_sha256="b"*64)
    base=dict(line=5,pixel=10,latitude=30.,longitude=120.,height_m=0.,incidence_deg=30.,slant_range_time_s=.005,
              azimuth_time_utc="2015-01-01T23:59:50Z",status="present",xpath="/fixture",member_sha256="a"*64)
    pair,rows=geo.grid_comparison(sources()[1],a,b,[base],[dict(base,latitude=30.001,member_sha256="b"*64)])
    assert 110<pair["max_separation_m"]<112 and pair["comparable_knots"]==1 and rows[0]["slant_delta_s"]==0
    with pytest.raises(ValueError,match="Duplicate"):geo.grid_comparison(sources()[1],a,b,[base,base],[base])
    v=dict(time_utc="2015-01-01T23:58:05Z",status="present",
           position_x_m=7e6,position_y_m=37500.,position_z_m=0.,velocity_x_m_s=0.,velocity_y_m_s=7500.,velocity_z_m_s=0.)
    h,vec=po.parse_eof(eof(),ORBIT);o=po.Orbit(h,vec)
    assert geo.compare_vector(v,None,o)["status"]=="embedded_frame_review"
    assert geo.compare_vector(v,"Earth Fixed",o)["position_delta_m"]<1e-6


def test_zero_ellipsoid_range_doppler_residual():
    pos=np.array([geo.WGS84_A+700000,0.,0.]);vel=np.array([0.,7500.,0.])
    r=geo.range_doppler_residual(0,0,2*700000/geo.C,pos,vel)
    assert abs(r["zero_ellipsoid_range_residual_m"])<1e-8
    assert r["zero_ellipsoid_range_rate_m_s"]==0
    assert r["plus_100m_range_change_m"]==-100 and r["minus_100m_range_change_m"]==100
    assert np.allclose(geo.ecef(0,90,0),[0,geo.WGS84_A,0],atol=1e-8)


def test_geometry_component_roundtrip(tmp_path,monkeypatch):
    p=fixture_inventory(tmp_path,monkeypatch,eof())
    raw=b'<product><generalAnnotation><orbitList count="1"><orbit><time>2015-01-01T23:59:00</time><frame>Earth Fixed</frame><position><x>7000000</x><y>450000</y><z>0</z></position><velocity><x>0</x><y>7500</y><z>0</z></velocity></orbit></orbitList></generalAnnotation></product>'
    sha=hashlib.sha256(raw).hexdigest()
    from collections import defaultdict
    meas=defaultdict(list);pts=defaultdict(list);vec=defaultdict(list);products={}
    for source in sources():
        sid=source["scene_id"];products[sid]={"archive_sha256":"hash"}
        for pol in ("VH","VV"):
            m=dict(scene_id=sid,swath="IW1",polarization=pol,measurement_path=pol,annotation_path=pol+".xml",annotation_sha256=sha)
            meas[sid].append(m)
            pts[sid,pol]=[dict(line=1,pixel=1,latitude=0.,longitude=0.,height_m=0.,incidence_deg=30.,slant_range_time_s=.005,
                azimuth_time_utc="2015-01-01T23:59:00Z",status="present",xpath="/fixture",member_sha256=sha)]
            vec[sid,pol]=metadata.orbit_rows(metadata.parse_xml(raw),metadata.provenance(sid,pol,m["annotation_path"],sha))
    monkeypatch.setattr(geo,"metadata_inputs",lambda *args: ([],products,meas,pts,vec))
    first,s=geo.run(tmp_path,p)
    assert s["grid_pairs"]==1 and s["grid_knots"]==1 and s["embedded_vectors"]==0
    assert geo.run(tmp_path,p)==(first,s)
    orbit_path,_,_=fixture_acquire_orbit(tmp_path,p,eof())
    # Do not mock open_orbits: verify the actual manifest, receipt, payload,
    # EOF parse, trajectory reconstruction and scene coverage at the boundary.
    @contextmanager
    def fakezip(*args,**kwargs):yield None,{"archive_sha256":"hash"},None,None,lambda _:raw
    monkeypatch.setattr(metadata,"verified_zip",fakezip)
    second,s=geo.run(tmp_path,p,orbit_path=orbit_path)
    assert s["compared_vectors"]==4 and s["range_doppler_knot_status"]=={"zero_ellipsoid_diagnostic":4}
    assert s["max_position_delta_m"]<1e-6 and second!=first
    assert s["holdout_samples"]>0 and s["holdout_max_position_residual_m"]<1e-6
    assets=sv.rows(orbit_path,"orbit_assets")
    assert {r["asset_id"] for r in sv.rows(second,"embedded_comparisons")}=={assets[0]["asset_id"]}
    assert {r["eof_sha256"] for r in sv.rows(second,"range_doppler_knots")}=={assets[0]["eof_sha256"]}
    assert geo.run(tmp_path,p,orbit_path=orbit_path)== (second,s)


@pytest.mark.parametrize("ordinary", [r"D:\Code\OpenSARShip\OpenSARShip-Research", r"\\server\share\OpenSARShip"])
def test_family_discovery_normalizes_windows_root_before_lineage(monkeypatch,ordinary):
    """Reproduce mixed ordinary/extended paths with Windows pathlib semantics on any OS."""
    from pathlib import PureWindowsPath
    from opensarship import acquisition as acq
    normalized=PureWindowsPath(acq.windows_extended_path(ordinary))
    artifact=normalized.joinpath(*inv.FAMILY,"a"*64)
    roster=sources()
    specs=inv.query_specs(roster)
    # Actual v1 query result structure, with complete precise-orbit scopes.
    rs=results(specs,lambda _:[])
    monkeypatch.setattr(discovery.acq,"filesystem_root",lambda root:normalized)
    monkeypatch.setattr(discovery.acq,"filesystem_path",lambda path:PureWindowsPath(acq.windows_extended_path(path)))
    monkeypatch.setattr(discovery,"open_inventory",lambda root,path:(artifact,{},roster,specs,rs))
    # Preserve the production relative_to() logic; mock only filesystem I/O.
    monkeypatch.setattr(discovery.ov.source,"check_file",lambda path:None)
    monkeypatch.setattr(discovery.ov.source,"sha256",lambda path:"hash")
    path,summary=discovery.run(ordinary,artifact)
    assert path is None
    assert summary["reused_orbit_queries"]==4
    assert summary["pending_queries"]==3
    assert summary["downloaded_bytes"]==0
