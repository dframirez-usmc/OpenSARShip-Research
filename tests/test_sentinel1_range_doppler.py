"""Independent analytic support, look-side, provenance and immutable roundtrip."""
from collections import defaultdict

import numpy as np
import pytest

from opensarship.sentinel1 import range_doppler as rd, enrichment_geometry as geo, spatial_vtor as sv
from test_sentinel1_precise_orbits import fixture_inventory, fixture_acquire_orbit, eof
from test_sentinel1_enrichment_inventory import sources


@pytest.mark.parametrize("latitude,longitude,height",[(0,0,0),(35,179.9,100),(-37,-179.5,-100),(89,60,30),(-90,0,10)])
def test_ecef_geodetic_roundtrip(latitude,longitude,height):
    p=geo.ecef(latitude,longitude,height)
    result=rd.geodetic(p)
    assert np.linalg.norm(geo.ecef(*result)-p)<1e-5


@pytest.mark.parametrize("direction,lon",[(1,4.),(-1,-4.)])
def test_right_looking_known_solution(direction,lon):
    p=np.array([geo.WGS84_A+700000,0.,0.])
    v=np.array([0.,0.,direction*7500.])
    for h in (-100.,0.,100.):
        ground=geo.ecef(0,lon,h)
        tau=2*np.linalg.norm(ground-p)/geo.C
        result=rd.solve(p,v,tau,h)
        assert result["latitude"]==pytest.approx(0.,abs=1e-9)
        assert result["longitude"]==pytest.approx(lon,abs=1e-9)
        assert result["range_closure_m"]<rd.RANGE_CLOSURE_M
        assert result["height_closure_m"]<rd.HEIGHT_CLOSURE_M
        assert abs(result["range_rate_m_s"])<rd.RATE_CLOSURE_M_S
    # No right-looking solution at or below nadir.
    assert rd.solve(p,v,2*700000/geo.C) is None
    assert rd.solve(p,v,2*600000/geo.C) is None
    with pytest.raises(ValueError):rd.solve(p,np.zeros(3),.005)


class Orbit:
    def __init__(self,p,v):self.state=p,v;self.calls=0
    def evaluate(self,time):self.calls+=1;return self.state


def test_identical_timing_independent_of_annotation_and_height():
    p=np.array([geo.WGS84_A+700000,0.,0.]);v=np.array([0.,0.,7500.])
    o=Orbit(p,v);cache={};t="2015-01-01T23:59:00Z"
    tau=2*np.linalg.norm(geo.ecef(0,4,0)-p)/geo.C
    a=rd.invert(o,t,tau,(0,4),cache);b=rd.invert(o,t,tau,(0,4.02),cache)
    assert o.calls==1 and a["longitude"]==b["longitude"]
    assert a["annotation_offset_m"]<1e-5 and b["annotation_offset_m"]>2000
    assert a["height_sensitivity_status"]=="both_hypotheses_solved"
    assert a["plus_100m_shift_m"]>0 and a["minus_100m_shift_m"]>0
    assert rd.invert(o,t,-1,(0,4),cache)["status"]=="timing_input_review"
    assert rd.invert(None,t,tau,(0,4),cache)["status"]=="no_verified_precise_orbit"


def test_center_checks_valid_support_range_and_time():
    p=np.array([geo.WGS84_A+700000,0.,0.]);v=np.array([0.,0.,7500.])
    o=Orbit(p,v);t="2015-01-01T23:59:00+00:00"
    tau=2*np.linalg.norm(geo.ecef(0,4,0)-p)/geo.C
    m=dict(scene_id="s",measurement_path="m",annotation_sha256="a",annotation_path="m.xml",
           polarization="VH",swath="IW1",width_px=10,height_px=3,bursts=1,
           azimuth_time_interval_s=.1,slant_range_time_s=tau,range_pixel_spacing_m=2.)
    b=dict(burst_index=0,status="present",member_path="m.xml",member_sha256="a",azimuth_time_utc=t,
           first_valid_samples_json="[0,0,-1]",last_valid_samples_json="[9,9,-1]")
    q=dict(raster_id="r",observation_id="o",transform_id="t",measurement_id="m",measurement_sha256="b",source_x=1.,source_y=0.,
           burst_index=0,burst_local_line=0.,azimuth_time_utc=t,latitude=0.,longitude=4.,band_center_separation_m=200.)
    knots=[dict(status="present",pixel=5,slant_range_time_s=tau+2*5*2/geo.C)]
    s=dict(scene_id="s",scope="canonical")
    def run(x=q,ps=knots):return rd.center_row(s,m,x,ps,[b],"aid","sha",o,{})
    assert rd.solved(run())
    assert run()["range_axis_max_residual_m"]<1e-6
    assert run(dict(q,source_y=2.))["status"]=="outside_burst_valid_samples"
    assert run(dict(q,azimuth_time_utc="2015-01-01T23:59:01Z"))["status"]=="center_timing_review"
    assert run(ps=[dict(knots[0],slant_range_time_s=tau)])["status"]=="slc_range_axis_review"


def test_component_roundtrip(tmp_path,monkeypatch):
    raw=eof();inventory=fixture_inventory(tmp_path,monkeypatch,raw)
    orbit,_,_=fixture_acquire_orbit(tmp_path,inventory,raw)
    ms=defaultdict(list);ks=defaultdict(list)
    for s in sources():
        sid=s["scene_id"]
        for pol in ("VH","VV"):
            m=dict(scene_id=sid,swath="IW1",polarization=pol,measurement_path=pol,annotation_sha256=pol)
            ms[sid].append(m)
            # Fixture orbit at [7000000,450000,0] and moves east; right side is south.
            ground=geo.ecef(-4,0,0);ground[1]=450000.
            tau=2*np.linalg.norm(ground-np.array([7e6,450000,0]))/geo.C
            ks[sid,pol]=[dict(line=1,pixel=1,latitude=-4.,longitude=4. if pol=="VH" else 4.02,
                height_m=0.,slant_range_time_s=tau,azimuth_time_utc="2015-01-01T23:59:00Z",
                status="present",xpath="/fixture")]
    monkeypatch.setattr(geo,"metadata_inputs",lambda *_:([],{},ms,ks,{}))
    dest,s=rd.run(tmp_path,inventory,orbit_path=orbit)
    assert s["knots"]==4 and s["knot_status"]=={"zero_ellipsoid_solution_diagnostic":4}
    assert s["grid_pairs"]==1 and s["grid_equal_timing_knots"]==1 and s["max_grid_solution_separation_m"]==0
    assert s["grid_pairs_with_annotation_separation_over_50m"]==1
    assert s["promoted_labels"]==s["verified_registrations"]==s["downloaded_bytes"]==0
    assert len(sv.rows(dest,"knot_solutions"))==4
    assert rd.run(tmp_path,inventory,orbit_path=orbit)==(dest,s)


def test_review_lineage_and_native_center_roundtrip(tmp_path,monkeypatch):
    from opensarship.sentinel1 import enrichment_review as er, snapshots
    from opensarship.split_exports import read_json

    raw=eof();inventory=fixture_inventory(tmp_path,monkeypatch,raw)
    orbit,_,_=fixture_acquire_orbit(tmp_path,inventory,raw)
    source=next(s for s in sources() if s["product_type"]=="SLC")
    sid=source["scene_id"]
    ms=defaultdict(list);ks=defaultdict(list);bursts=[];bands=[]
    t="2015-01-01T23:59:00Z";tau=.0055
    for pol,lon in (("VH",3.),("VV",3.02)):
        m=dict(scene_id=sid,swath="IW1",polarization=pol,measurement_path=pol,measurement_sha256=pol.lower(),
               annotation_sha256=pol,annotation_path=pol+".xml",width_px=10,height_px=3,bursts=1,
               azimuth_time_interval_s=.1,slant_range_time_s=tau,range_pixel_spacing_m=2.)
        ms[sid].append(m)
        ks[sid,pol]=[dict(line=1,pixel=1,latitude=-4.,longitude=lon,height_m=0.,slant_range_time_s=tau+4/geo.C,
                azimuth_time_utc=t,status="present",xpath="/fixture")]
        bursts.append(dict(scene_id=sid,measurement_path=pol,member_sha256=pol,member_path=m["annotation_path"],
            burst_index=0,status="present",azimuth_time_utc=t,first_valid_samples_json="[0,0,-1]",last_valid_samples_json="[9,9,-1]"))
        bands.append(dict(scene_id=sid,raster_id="r",observation_id="o",transform_id=pol,measurement_id=sv.measurement_id(m),
            measurement_sha256=m["measurement_sha256"],annotation_sha256=pol,swath="IW1",polarization=pol,
            source_x=1.,source_y=0.,burst_index=0,burst_local_line=0.,azimuth_time_utc=t,latitude=-4.,longitude=lon,band_center_separation_m=200.))
    keys="scene_id:s measurement_path:s member_sha256:s member_path:s burst_index:i status:s azimuth_time_utc:s first_valid_samples_json:s last_valid_samples_json:s"
    meta,_=snapshots.publish(tmp_path,("metadata",),"fixture",{},{"bursts":keys},{"bursts":bursts},{})
    refs=[geo.ov.ref(tmp_path,meta)]
    monkeypatch.setattr(geo,"metadata_inputs",lambda *_:(refs,{},ms,ks,{}))
    parent={k:v for k,v in read_json(inventory/"manifest.json")["identity"]["parents"].items() if k not in ("policy","query_specs_sha256")}
    tables={k:[] for k in er.SPECS};tables["slc_outlier_bands"]=bands
    rev,_=snapshots.publish(tmp_path,er.FAMILY,er.SCHEMA,dict(parent,policy=er.POLICY),er.SPECS,tables,{"outlier_band_rows":2})
    dest,s=rd.run(tmp_path,inventory,orbit_path=orbit,review_path=rev)
    assert s["center_rows"]==2 and s["center_pairs"]==1
    assert s["center_status"]=={"zero_ellipsoid_solution_diagnostic":2}
    assert s["max_center_solution_separation_m"]==0
    assert sv.rows(dest,"center_inversion_pairs")[0]["original_band_separation_m"]==200
    assert rd.run(tmp_path,inventory,orbit_path=orbit,review_path=rev)==(dest,s)
    wrong,_=snapshots.publish(tmp_path,er.FAMILY,er.SCHEMA,dict(parent,policy="wrong"),er.SPECS,tables,{"outlier_band_rows":2})
    with pytest.raises(ValueError,match="lineage"):rd.run(tmp_path,inventory,orbit_path=orbit,review_path=wrong)


def test_context_strata_conserve_priors_and_distinguish_unknown_grid():
    rows=[dict(target_type="SLC",target_scene=s,target_swath="IW2",priors=n,scored=n,boundary_peaks=1,
               status_counts_json='{"context_concordance_candidate": 1, "context_score_review": '+str(n-1)+'}')
          for s,n in (("bad",4),("clean",5),("unknown",6))]
    grid=[dict(scene_id=s,swath="IW1",max_annotation_separation_m=v) for s,v in (("bad",120.),("clean",0.))]
    pooled=[r for r in rd.context_strata(rows,grid) if r["stratum"]=="pooled_swath"]
    assert sum(r["priors"] for r in pooled)==15
    assert len(pooled)==3 and sum(r["concordance_candidates"] for r in pooled)==3
    assert {r["iw1_grid_status"] for r in pooled}=={"iw1_annotation_separation_over_50m","iw1_comparable_no_separation_over_50m","iw1_grid_comparison_unavailable"}
