"""Independent image-context synthetic geometry, evidence conservation and ambiguity."""
from contextlib import contextmanager

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter

from opensarship.sentinel1 import supplemental_verification as v, geolocation as geo, inverse_grid as ig


def grid(nx=200,ny=200):
    # Local zero-origin equatorial coordinates: ten metres per pixel.
    points=[dict(line=y,pixel=x,latitude=(y-100)*10/111195.08,longitude=(x-100)*10/111195.08,status="present")
            for y in (0,ny-1) for x in (0,nx-1)]
    return (ig.PixelInverse(geo.Grid(points,nx,ny)),None)


def image():
    return np.exp(gaussian_filter(np.random.default_rng(1).normal(size=(200,200)),1)*4+4)


def prior(**kw):
    return dict(dict(prior_id="p",search_id="s",source_x=100.,source_y=100.,target_x=100.,target_y=100.,
        source_latitude=0.,source_longitude=0.,burst_index=None,source_measurement_id="a",target_measurement_id="b"),**kw)


def test_shifted_complex_context_and_nonidentity():
    source=image();target=np.roll(source,(2,4),axis=(0,1))*np.exp(1j*.3)
    r=v.compare(prior(),source,target,grid(),grid())
    assert r["status"]=="context_concordance_candidate"
    assert r["best_ncc"]==pytest.approx(1.,abs=1e-5)
    assert r["offset_east_m"]==40 and r["offset_north_m"]==20
    assert r["refined_x"]==pytest.approx(104,abs=1e-5)
    assert r["refined_y"]==pytest.approx(102,abs=1e-5)
    assert r["zero_lag_ncc"]<r["best_ncc"]
    assert r["source_affine_error_m"]<.01 and r["target_affine_error_m"]<.01


def test_edge_constant_and_boundary_reviews():
    source=image();m=grid()
    assert v.compare(prior(source_x=1),source,source,m,m)["status"]!="context_concordance_candidate"
    assert v.compare(prior(source_latitude=.1),source,source,m,m)["status"]=="prior_center_provenance_review"
    assert v.compare(prior(),np.ones_like(source),source,m,m)["status"]=="constant_source_context_review"
    r=v.compare(prior(),source,np.roll(source,10,axis=1),m,m)
    assert r["boundary"] is True and r["status"]=="context_score_review"


def test_search_ambiguity_and_independent_polarizations():
    c=dict(prior_id="a",status="context_concordance_candidate",best_ncc=.95,offset_east_m=20.,offset_north_m=0.,
           refined_latitude=0.,refined_longitude=0.)
    assert v.summarize_search({},[c])["status"]=="unique_context_candidate"
    assert v.summarize_search({},[c,dict(c,prior_id="b")])["status"]=="multiple_context_candidates"
    assert v.summarize_search({},[c,dict(prior_id="b",status="context_extent_review")])["status"]=="partial_context_review"
    assert v.summarize_search({},[c,dict(c,prior_id="b",status="context_score_review",best_ncc=.92)])["status"]=="competing_context_review"
    a=dict(v.summarize_search({},[c]),target_scene_id="t",source_scene_id="s",dataset="opensarship",source_raster_id="r",polarization="VV")
    b=dict(a,polarization="VH")
    assert list(v.consistency([a,b]))[0]["status"]=="dual_band_context_consistency_candidate"
    assert list(v.consistency([a,dict(b,offset_east_m=-100.)]))[0]["status"]=="dual_band_context_disagreement_review"


def test_scene_read_failure_and_checkpoint_conservation(tmp_path,monkeypatch):
    @contextmanager
    def read(*args,**kwargs):
        if kwargs.get("supplemental"):raise OSError("fake target read")
        yield image()
    monkeypatch.setattr(v.reg,"measurement_array",read)
    search=dict(search_id="s",target_scene_id="t",source_scene_id="s",source_raster_id="r",dataset="opensarship",
                observation_id="o",patch_id=None,polarization="VV")
    m=dict(scene_id="s")
    t=v.run_scene(tmp_path,"t",[search],[prior()],{"a":grid()},{"b":grid()},{"a":m},{"b":{"scene_id":"t"}},
        {"s":object()},{"t":object()},{"s":dict(product_type="GRD",archive_sha256="x")},{"t":dict(product_type="SLC",archive_sha256="y")},tmp_path,1)
    s=v.metrics(t);assert s["measurement_pair_reviews"]==1 and s["valid_geographic_priors"]==1
    assert t["searches"][0]["status"]=="context_unscored_review"
    from opensarship.sentinel1 import snapshots
    p,_=snapshots.publish(tmp_path,v.FAMILY,v.SCHEMA,{"scene":"t"},v.SPECS,t,s)
    assert v.checkpoint(tmp_path,p,{"scene":"t"},[search],[prior()])[1]==s
    with pytest.raises(ValueError):v.checkpoint(tmp_path,p,{"scene":"t"},[search],[])


def test_raw_annotation_origin_sensitivity_and_nonconvex_review():
    from opensarship.sentinel1 import release_review as r
    a=dict(annotation_kind="aabb",coordinates=[1.,1.,8.,8.],center_x=None,center_y=None)
    assert r.raw_test(a,4,4,10,10,0)==(True,None)
    assert r.raw_test(a,4,4,10,10,1)==(True,None)
    assert r.raw_test(a,0,0,10,10,0)[0] is False
    assert r.raw_test(a,0,0,10,10,1)[0] is True
    b=dict(a,annotation_kind="rbb",coordinates=[1.,1.,8.,8.,1.,8.,8.,1.])
    assert r.raw_test(b,4,4,10,10,0)==(None,None)
    c=dict(b,coordinates=[1.,1.,8.,1.,8.,8.,1.,8.])
    assert r.raw_test(c,4,4,10,10,0)[0] is True
