"""Synthetic EGM96 grid/receipt and fixed-annotation height closure."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json

import numpy as np
import pytest
import tifffile

from opensarship.sentinel1 import enrichment_geometry as geo, geoid_context as gc, height_attribution as ha, range_doppler as rd, spatial_vtor as sv, metadata
from test_sentinel1_precise_orbits import fixture_inventory, fixture_acquire_orbit, eof
from test_sentinel1_enrichment_inventory import sources


def grid_bytes(tmp_path):
    f=tmp_path/"fixture.tif"
    tags=[(33550,"d",3,(.25,.25,0),False),(33922,"d",6,(0,0,0,-180,90,0),False),
          (34735,"H",16,(1,1,0,3,1024,0,1,2,1025,0,1,2,2048,0,1,4326),False)]
    values=np.full((721,1440),40,dtype="float32")
    values[360,0]=20.;values[360,-1]=30.
    tifffile.imwrite(f,values,extratags=tags,metadata=None,compression="deflate")
    return f.read_bytes()


def acquired(tmp_path):
    raw=grid_bytes(tmp_path)
    cat=json.dumps(dict(type="FeatureCollection",features=[dict(properties=dict(name=gc.NAME,url=gc.URL,
        file_size=len(raw),sha256sum=hashlib.sha256(raw).hexdigest()))])).encode()
    def fetcher(url,cap):return cat if url==gc.CATALOG else raw
    path,s=gc.acquire(tmp_path,fetcher)
    assert s["downloaded_payload_bytes"]==len(raw)
    assert gc.acquire(tmp_path,fetcher)[1]["downloaded_payload_bytes"]==0
    return path


def test_geoid_acquisition_and_seam(tmp_path):
    path=acquired(tmp_path)
    _,g=gc.verify(tmp_path,path)
    assert g.sample(0,0)==40.
    assert g.sample(0,-180)==g.sample(0,180)==20.
    assert g.sample(0,179.875)==25.
    assert g.sample(-90,5)==40.
    with pytest.raises(ValueError):g.sample(91,0)
    (path/gc.NAME).write_bytes(b"corrupt")
    with pytest.raises(ValueError,match="checksum or size"):gc.verify(tmp_path,path)


def test_fixed_height_closure_and_geoid_sign():
    s=np.array([geo.WGS84_A+700000.,0.,0.]);v=np.array([0.,0.,7500.])
    x=geo.ecef(0,4,100.)
    tau=2*np.linalg.norm(x-s)/geo.C
    r=ha.fixed_height(s,v,tau,0,4,60.,40.)
    assert r["implied_ellipsoid_height_m"]==pytest.approx(100.,abs=1e-7)
    assert r["implied_minus_reported_height_m"]==pytest.approx(40.,abs=1e-7)
    assert abs(r["reported_plus_geoid_range_residual_m"])<1e-7
    assert abs(r["implied_height_range_rate_m_s"])<1e-9
    assert abs(r["implied_minus_reported_plus_geoid_m"])<1e-7
    # Height can fit range while residual range rate exposes timing/along-track mismatch.
    y=ha.fixed_height(s,v,tau,.01,4,60.,40.)
    assert abs(y["implied_height_range_closure_m"])<1e-7
    assert abs(y["implied_height_range_rate_m_s"])>1.


RAW=b"""<XFDU><metadataSection><metadataObject ID="processing"><metadataWrap><xmlData>
<processing name="S1 Level 1 IPF" start="2016-01-01T00:00:00"><facility><software name="Sentinel-1 IPF" version="002.82"/></facility></processing>
</xmlData></metadataWrap></metadataObject></metadataSection></XFDU>"""


def test_processor_metadata_exact_scope():
    assert ha.extract_processing(RAW)["software_version"]=="002.82"
    assert ha.extract_processing(RAW)["software_xpath"].endswith("/facility[1]/software[1]")
    assert ha.extract_processing(RAW.replace(b'ID="processing"',b'ID="other"'))["status"]=="processing_unavailable"
    assert ha.extract_processing(RAW.replace(b'</facility>',b'<software name="IPF" version="2.83"/></facility>'))["status"]=="processing_ambiguous"


def test_end_to_end_height_component(tmp_path,monkeypatch):
    inv=fixture_inventory(tmp_path,monkeypatch,eof());orb,_,_=fixture_acquire_orbit(tmp_path,inv,eof())
    ms=defaultdict(list);ks=defaultdict(list);products={}
    for s in sources():
        sid=s["scene_id"];products[sid]=dict(archive_sha256="arc",inventory_sha256="inv")
        for pol in ("VH","VV"):
            m=dict(scene_id=sid,swath="IW1",polarization=pol,measurement_path=pol,annotation_sha256=pol)
            ms[sid].append(m)
            # Fixture orbit moves linearly; this supported range brackets a solution.
            ks[sid,pol]=[dict(line=1,pixel=1,latitude=-4.,longitude=4. if pol=="VH" else 4.02,height_m=100.,
                slant_range_time_s=.0055,azimuth_time_utc="2015-01-01T23:59:00Z",status="present",xpath="/fixture")]
    monkeypatch.setattr(geo,"metadata_inputs",lambda *_:([],products,ms,ks,{}))
    @contextmanager
    def verified(*args,**kwargs):
        yield None,dict(archive_sha256="arc"),dict(inventory_sha256="inv"),{"manifest.safe":{"hashes":{"sha256":hashlib.sha256(RAW).hexdigest()}}},lambda path:RAW
    monkeypatch.setattr(metadata,"verified_zip",verified)
    inversion,_=rd.run(tmp_path,inv,orbit_path=orb)
    path,s=ha.run(tmp_path,inversion,geoid_path=acquired(tmp_path))
    assert s["knots"]==4 and s["geoid_hypothesis_knots"]==4 and s["processor_versions"]=={"002.82":2}
    assert s["grid_pairs"]==1 and s["promoted_labels"]==0
    assert sv.rows(path,"knot_height_evidence")[0]["reported_above_sea_height_m"]==100.
    assert sv.rows(path,"grid_height_pairs")[0]["reported_height_compared"]==1
    geoid=tmp_path.joinpath(*gc.FAMILY)
    g=next(geoid.iterdir())
    assert ha.run(tmp_path,inversion,geoid_path=g)==(path,s)
    other,ss=ha.run(tmp_path,inversion)
    assert other!=path and ss["geoid_hypothesis_knots"]==0


def test_center_height_evidence_uses_recomputed_timing_and_no_reported_height():
    s=np.array([geo.WGS84_A+700000.,0.,0.]);v=np.array([0.,0.,7500.])
    x=geo.ecef(0,4,30.);tau=2*np.linalg.norm(x-s)/geo.C
    class Orbit:
        def evaluate(self,t):
            assert t==geo.inv.utc("2015-01-01T00:00:00Z")
            return s,v
    row={k.split(":")[0]:"fixture" for k in ha.BASE.split()}
    row.update(status="zero_ellipsoid_solution_diagnostic",annotation_latitude=0.,annotation_longitude=4.,
               annotation_offset_m=40.,slant_range_time_s=tau,recomputed_azimuth_time_utc="2015-01-01T00:00:00Z",
               raster_id="r",observation_id="o",original_band_separation_m=201.)
    got=ha.evidence(row,Orbit(),None,center=True)
    assert got["implied_ellipsoid_height_m"]==pytest.approx(30.,abs=1e-7)
    assert got["reported_above_sea_height_m"] is None and got["geoid_undulation_m"] is None
    assert got["original_band_separation_m"]==201.
