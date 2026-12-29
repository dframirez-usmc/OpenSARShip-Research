"""Synthetic original-scene registration and geolocation, no external imagery."""
import numpy as np
import pytest

from opensarship.sentinel1 import geolocation as g, ossdd_registration as o, metadata


def knot(y,x,lat,lon,status="present"):
    return dict(line=y,pixel=x,latitude=lat,longitude=lon,status=status)


def test_safe_grid_antimeridian_and_no_extrapolation():
    grid=g.Grid([knot(0,0,10,179),knot(0,10,10,-179),knot(10,0,11,179),knot(10,10,11,-179)],11,11)
    r=grid.interpolate(5,5)
    assert r["status"]=="grid_interpolation_candidate"
    assert r["latitude"]==pytest.approx(10.5) and abs(r["longitude"])==pytest.approx(180)
    assert r["interpolation_sensitivity_m"]==pytest.approx(0)
    assert grid.interpolate(-.1,5)["status"]=="outside_grid_support"
    assert grid.interpolate(10,10)["latitude"]==11


def test_grid_incomplete_duplicate_and_review_fail_closed():
    p=[knot(0,0,0,0),knot(0,10,0,1),knot(10,0,1,0),knot(10,10,1,1)]
    for bad in (p[:-1],p+[p[0]],p[:3]+[dict(p[3],status="review")]):
        with pytest.raises(ValueError):g.Grid(bad,11,11)


def test_grid_sensitivity_nonplanar():
    grid=g.Grid([knot(0,0,10,10),knot(0,10,10,11),knot(10,0,11,10),knot(10,10,12,12)],11,11)
    assert grid.interpolate(5,5)["interpolation_sensitivity_m"]>0


def test_source_affine_flips_and_coordinates():
    t=dict(source_x0=20,source_y0=30,chip_width=5,chip_height=9,orientation="flip_xy")
    a=g.affine(t)
    assert g.source_xy(a,0,0)==(24,38)
    assert g.source_xy(a,4,8)==(20,30)
    assert g.source_xy(a,2,4)==(22,34)


def row(i,p,high=True,**kw):
    r=dict(native_channel_index=i,polarization=p,native_channel_count=2,native_polarization=None,
           status="provisional_high_concordance" if high else "search_candidate_review",ncc=1 if high else .2,
           source_x0=10,source_y0=12,orientation="identity",chip_width=20,chip_height=20)
    r.update(kw);return r


def test_native_selection_requires_complete_independent_geometry():
    rows=[row(0,"VH"),row(0,"VV",False),row(1,"VV"),row(1,"VH",False)]
    chosen,status=g.choose(rows,["VV","VH"])
    assert len(chosen)==2 and status=="provisional_dual_band_transform"
    assert g.choose(rows[:-1],["VV","VH"])[1]=="incomplete_band_search"
    assert g.choose(rows[:2]+[row(1,"VV",orientation="flip_x"),rows[-1]],["VV","VH"])[1]=="independent_transform_disagreement"
    assert g.choose([row(0,"VV",native_channel_count=1,native_polarization="VV")],["VV","VH"])[1]=="provisional_single_band_transform"


def test_full_source_tiled_ordinal_search_and_radiometry():
    rng=np.random.default_rng(5)
    source=rng.choice(np.arange(10000),size=(81,92),replace=False)
    # Cross tile boundaries, flip two axes, arbitrary positive affine scale.
    chip=source[19:42,23:52][::-1,::-1].astype(float)*2.5+17
    sets={name:o.anchors(x) for name,x in o.orientations(chip)}
    hits,capped=o.scan(source,{k for pts in sets.values() for k,_,_ in pts},tile=16)
    ps,cc=o.proposals(sets,hits,capped,source.shape,chip.shape)
    assert cc==0
    assert ("flip_xy",23,19,len(sets["flip_xy"])) in ps
    scores=[(name,x,y,o.score(dict(o.orientations(chip))[name],source[y:y+chip.shape[0],x:x+chip.shape[1]])) for name,x,y,_ in ps]
    best=[r for r in scores if r[-1]["status"]=="provisional_high_concordance"]
    assert len(best)==1 and best[0][:3]==("flip_xy",23,19)
    assert best[0][-1]["gain"]==pytest.approx(2.5) and best[0][-1]["intercept"]==pytest.approx(17)
    assert best[0][-1]["exact_pixel_fraction"]==0


def test_anchor_occurrence_cap_and_proposal_rejection(monkeypatch):
    rng=np.random.default_rng(6)
    a=rng.choice(np.arange(3000),size=(24,24),replace=False)
    pattern=o.anchors(a)[0]
    source=np.tile(a,(2,2))
    monkeypatch.setitem(o.POLICY,"max_occurrences",2)
    hits,capped=o.scan(source,[pattern[0]],tile=15)
    assert pattern[0] in capped and pattern[0] not in hits
    assert o.proposals({"identity":[pattern]},hits,capped,source.shape,a.shape)==([],1)


def test_ossdd_band_consensus_and_overlap():
    a=dict(polarization="VV",scene_id="s",source_x0=10,source_y0=20,orientation="identity",chip_width=20,chip_height=20,status="provisional_high_concordance")
    b=dict(a,polarization="VH")
    ss=[dict(status="search_completed")]*2
    assert o.band_candidates([a,b],ss)[1]=="provisional_dual_band_transform"
    assert o.band_candidates([a,dict(b,source_x0=11)],ss)[1]=="independent_band_transform_disagreement"
    assert o.band_candidates([a,b],[ss[0],dict(status="search_completed_with_limits")])[0]==[]
    t=dict(patch_id="p",raster_id="r",scene_id="s",polarization="VV",measurement_sha256="x",
        source_x0=10,source_y0=20,width_px=20,height_px=20,affine_a=-1,affine_c=29,affine_e=1,affine_f=20)
    n=dict(t,observation_id="o",raster_id="n",source_x0=15,source_y0=25,width_px=5,height_px=5)
    rows=list(o.overlap_rows([t],[n,dict(n,measurement_sha256="different")]))
    assert len(rows)==1 and rows[0]["intersection_pixels"]==25
    assert rows[0]["native_center_ossdd_x"]==12 and rows[0]["native_center_ossdd_y"]==7


def test_metadata_precise_grid_review_reasons():
    node=metadata.parse_xml(b"""<product><geolocationGrid><geolocationGridPointList count="2">
    <geolocationGridPoint><line>10</line><pixel>12</pixel><latitude>91</latitude><longitude>5</longitude></geolocationGridPoint>
    </geolocationGridPointList></geolocationGrid></product>""")
    r=metadata.point_rows(node,{},12,10)[0]
    assert set(r["review_reasons"].split(";"))=={"geolocation_list_count_or_empty","geolocation_line_one_past_end",
        "geolocation_pixel_one_past_end","geolocation_latitude_out_of_bounds"}
    assert r["status"]=="review"
