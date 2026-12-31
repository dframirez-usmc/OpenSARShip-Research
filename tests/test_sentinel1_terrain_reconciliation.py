"""Nested SAFE lineage, terrain function and reconstruction roundtrip."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib

import numpy as np

from opensarship.sentinel1 import terrain_reconciliation as tr, enrichment_geometry as geo, height_attribution as ha, range_doppler as rd, spatial_vtor as sv, metadata
from test_sentinel1_precise_orbits import fixture_inventory, fixture_acquire_orbit, eof
from test_sentinel1_enrichment_inventory import sources

MANIFEST=b"""<XFDU><metadataSection><metadataObject ID="processing"><metadataWrap><xmlData>
<processing name="SLC Post Processing" start="2016-01-01T00:00:00"><facility name="UPA"><software name="Sentinel-1 IPF" version="002.82"/></facility>
<processing name="Level 0"><facility><software name="Sentinel-1 IPF" version="001.00"/></facility></processing>
</processing></xmlData></metadataWrap></metadataObject></metadataSection></XFDU>"""

ANNOTATION=b"""<product><generalAnnotation><terrainHeightList count="2">
<terrainHeight><azimuthTime>2015-01-01T23:58:59</azimuthTime><value>50</value></terrainHeight>
<terrainHeight><azimuthTime>2015-01-01T23:59:01</azimuthTime><value>150</value></terrainHeight>
</terrainHeightList></generalAnnotation></product>"""


def test_outer_processor_not_nested():
    product=dict(scene_id="test",scope="canonical",uuid="test",archive_sha256="a",manifest_sha256="b")
    selected,rows=tr.processors(MANIFEST,product)
    assert selected["software_version"]=="002.82" and selected["status"]=="verified_outer_ipf_manifest"
    assert selected["outer_ipf_candidates"]==selected["nested_ipf_candidates"]==1
    assert rows[1]["software_version"]=="001.00" and rows[1]["processing_depth"]==1
    assert rows[1]["role"]=="nested_or_indirect_ipf"
    ambiguous=MANIFEST.replace(b'version="002.82"/>',b'version="002.82"/><software name="Sentinel-1 IPF" version="003.00"/>')
    assert tr.processors(ambiguous,product)[0]["status"]=="outer_ipf_ambiguous"
    no_outer=MANIFEST.replace(b'name="Sentinel-1 IPF" version="002.82"',b'name="other" version="002.82"')
    assert tr.processors(no_outer,product)[0]["status"]=="outer_ipf_unavailable"


def test_profile_linear_exact_no_extrapolation():
    m=dict(scene_id="x",measurement_path="m",scope="canonical",swath="IW1",polarization="VV",annotation_sha256="hash")
    summary,rows=tr.profile(ANNOTATION,m)
    assert summary["status"]=="terrain_profile_valid" and summary["samples"]==2
    p=tr.Profile(summary,rows,["2015-01-01T23:58:58Z","2015-01-01T23:59:02Z"])
    assert p.sample("2015-01-01T23:59:00Z")[:2]==("linear_terrain_interpolation",100.)
    assert p.sample("2015-01-01T23:58:59Z")[:2]==("exact_terrain_sample",50.)
    assert p.sample("2015-01-01T23:59:02Z")[0]=="terrain_time_outside_support"
    invalid,rs=tr.profile(ANNOTATION.replace(b'count="2"',b'count="3"'),m)
    assert invalid["status"]=="terrain_profile_review"
    assert tr.Profile(invalid,rs,[]).sample("2015-01-01T23:59:00Z")[1] is None
    single=tr.Profile(dict(summary,status="terrain_profile_valid"),rows[:1],["2015-01-01T23:58:58Z","2015-01-01T23:59:02Z"])
    assert single.sample("2015-01-01T23:59:01Z")[:2]==("singleton_constant_hypothesis",50.)
    assert single.sample("2015-01-01T23:59:03Z")[1] is None


def test_reported_height_independently_recovers_annotation():
    p=np.array([geo.WGS84_A+700000.,0,0]);v=np.array([0.,0.,7500.])
    point=geo.ecef(0,4,100.);tau=2*np.linalg.norm(point-p)/geo.C
    class Orbit:
        def evaluate(self,t):return p,v
    m=dict(scene_id="x",measurement_path="m",scope="canonical",swath="IW1",polarization="VV",annotation_sha256="hash")
    ps,rs=tr.profile(ANNOTATION,m);pf=tr.Profile(ps,rs,[])
    r=dict(status="zero_ellipsoid_solution_diagnostic")
    h=dict(m,solution_id="x",line=1,pixel=1,azimuth_time_utc="2015-01-01T23:59:00Z",slant_range_time_s=tau,
        reported_above_sea_height_m=100.,implied_ellipsoid_height_m=100.,annotation_latitude=0.,annotation_longitude=4.,zero_ellipsoid_offset_m=100.)
    out=tr.recon(r,h,pf,Orbit(),{})
    assert out["reported_annotation_offset_m"]<1e-5
    assert out["terrain_annotation_offset_m"]<1e-5 and out["terrain_minus_reported_m"]==0
    center=dict(h,raster_id="r",observation_id="o",original_band_separation_m=200.,
                reported_above_sea_height_m=None)
    out=tr.recon(r,center,pf,Orbit(),{},center=True)
    assert out["reported_reconstruction_status"]=="height_unavailable"
    assert out["reported_solution_latitude"] is None and out["terrain_minus_reported_m"] is None
    assert out["terrain_annotation_offset_m"]<1e-5 and out["original_band_separation_m"]==200.


def test_terrain_component_roundtrip(tmp_path,monkeypatch):
    inv=fixture_inventory(tmp_path,monkeypatch,eof());orb,_,_=fixture_acquire_orbit(tmp_path,inv,eof())
    ms=defaultdict(list);ks=defaultdict(list);products={}
    sha=hashlib.sha256(ANNOTATION).hexdigest();msha=hashlib.sha256(MANIFEST).hexdigest()
    for s in sources():
        sid=s["scene_id"];products[sid]=dict(archive_sha256="arc",inventory_sha256="inv")
        for pol in ("VH","VV"):
            m=dict(scene_id=sid,swath="IW1",polarization=pol,measurement_path=pol,annotation_sha256=sha,annotation_path=pol+".xml")
            ms[sid].append(m)
            ks[sid,pol]=[dict(line=1,pixel=1,latitude=-4.,longitude=4. if pol=="VH" else 4.02,height_m=100.,
                slant_range_time_s=.0055,azimuth_time_utc="2015-01-01T23:59:00Z",status="present",xpath="/fixture")]
    monkeypatch.setattr(geo,"metadata_inputs",lambda *_:([],products,ms,ks,{}))
    @contextmanager
    def verified(*args,**kwargs):
        yield None,dict(archive_sha256="arc"),dict(inventory_sha256="inv"),{"manifest.safe":{"hashes":{"sha256":msha}}},lambda name:MANIFEST if name=="manifest.safe" else ANNOTATION
    monkeypatch.setattr(metadata,"verified_zip",verified)
    rd_path,_=rd.run(tmp_path,inv,orbit_path=orb);ha_path,_=ha.run(tmp_path,rd_path)
    dest,s=tr.run(tmp_path,ha_path)
    assert s["knots"]==4 and s["terrain_samples"]==8 and s["processor_versions"]=={"002.82":2}
    assert s["processor_candidates"]==4 and s["reported_reconstructed_knots"]==4 and s["grid_pairs"]==1
    assert s["median_abs_terrain_minus_reported_m"]==0
    assert sv.rows(dest,"grid_reconstruction_pairs")[0]["software_version"]=="002.82"
    assert tr.run(tmp_path,ha_path)==(dest,s)
