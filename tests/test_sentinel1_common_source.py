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
    assert o.band_candidates([a,b,dict(a,status="coarse_refinement_ambiguity_review")],ss)[0]==[]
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


def test_center_prior_exact_flip_and_full_patch_independent_evidence():
    rng=np.random.default_rng(19)
    source=rng.integers(1,65000,size=(120,130),dtype=np.uint16)
    chip=source[31:61,42:82][::-1,::-1].astype(float)*3+15
    idx=o.centered_index(source,[(60,45),(90,80)],chip.shape,4)
    proposals,info,status=o.centered_proposals(chip,idx)
    assert status=="center_search_completed" and info["coarse_hypotheses"]>0
    full=[(name,x,y,o.score(dict(o.orientations(chip))[name],source[y:y+30,x:x+40])) for name,x,y,_ in proposals]
    high=[r for r in full if r[-1]["status"]=="provisional_high_concordance"]
    assert len(high)==1 and high[0][:3]==("flip_xy",42,31)
    # Sparse features alone can be identical, yet full patch evidence rejects.
    altered=chip.copy()
    yy,xx=o.sample_positions(chip.shape)
    keep=np.zeros(chip.shape,dtype=bool);keep[yy,xx]=True
    altered[~keep]=rng.integers(0,100,size=np.count_nonzero(~keep))
    assert o.score(altered[::-1,::-1],source[31:61,42:82])["status"]=="search_candidate_review"


def test_center_prior_caps_and_no_valid_origins(monkeypatch):
    source=np.arange(10000).reshape(100,100)
    chip=source[20:50,20:50]
    no=o.centered_index(source,[],chip.shape,8)
    assert o.centered_proposals(chip,no)[2]=="center_no_valid_origins"
    monkeypatch.setitem(o.POLICY,"center_max_origins",1)
    cap=o.centered_index(source,[(34.5,34.5)],chip.shape,8)
    assert o.centered_proposals(chip,cap)[2]=="center_origin_cap_review"
    monkeypatch.setitem(o.POLICY,"center_max_origins",250_000)
    monkeypatch.setitem(o.POLICY,"max_proposals",2)
    idx=o.centered_index(source,[(34.5,34.5)],chip.shape,2)
    assert o.centered_proposals(chip,idx)[2]=="center_proposal_cap_review"


def terminal_grid():
    return [dict(line=y,pixel=x,status="review" if y==20 else "present",
                 review_reasons="geolocation_line_one_past_end" if y==20 else None)
            for y in (0,10,20) for x in (0,5,9)]


def test_complete_slc_terminal_boundary_preserved():
    p=terminal_grid();bursts=[dict(status="present")]*2
    assert metadata.classify_slc_terminal(p,10,20,10,10,bursts)==3
    assert [r["line"] for r in p if r["status"]=="slc_terminal_boundary_support"]==[20]*3
    assert all(r["review_reasons"] is None for r in p)
    # This is not an addressable raster coordinate or a generic GRD grid.
    with pytest.raises(ValueError):
        g.Grid([dict(r,latitude=0,longitude=0) for r in p],10,20)


@pytest.mark.parametrize("defect",["missing","duplicate","bad_reason","burst_size","bad_burst","bad_interior"])
def test_slc_terminal_boundary_rejects_other_defects(defect):
    p=terminal_grid();bursts=[dict(status="present")]*2;lines=10
    if defect=="missing":p.pop()
    elif defect=="duplicate":p.append(p[-1].copy())
    elif defect=="bad_reason":p[-1]["review_reasons"]+=";other"
    elif defect=="burst_size":lines=9
    elif defect=="bad_burst":bursts[0]=dict(status="review")
    elif defect=="bad_interior":p[0]["status"]="review"
    assert metadata.classify_slc_terminal(p,10,20,lines,10,bursts)==0
    assert not any(r["status"]=="slc_terminal_boundary_support" for r in p)


def test_transposed_source_transform_and_overlap():
    row=dict(scene_id="s",raster_id="r",polarization="VV",measurement_path="m",measurement_sha256="source",
             source_x0=20,source_y0=30,chip_width=5,chip_height=8,source_width_px=8,source_height_px=5,
             orientation="transpose_flip_xy",ncc=1.,exact_pixel_fraction=1.)
    m=dict(status="metadata_parsed",measurement_sha256="source",polarization="VV",width_px=28,height_px=35)
    t=o.source_transform(row,m)
    assert g.source_xy(t,0,0)==(27,34) and g.source_xy(t,4,7)==(20,30)
    assert (t["width_px"],t["height_px"],t["source_width_px"],t["source_height_px"])==(5,8,8,5)
    t["patch_id"]="p"
    native=dict(scene_id="s",polarization="VV",measurement_sha256="source",source_x0=26,source_y0=33,
                width_px=2,height_px=2,observation_id="obs",raster_id="native")
    overlap=list(o.overlap_rows([t],[native]))[0]
    assert overlap["intersection_pixels"]==4 and overlap["native_center_inside"]
    assert overlap["native_center_ossdd_x"]==overlap["native_center_ossdd_y"]==.5
    with pytest.raises(ValueError):o.source_transform(dict(row,source_width_px=5,source_height_px=8),m)


def test_transpose_first_exact_and_fallback():
    from opensarship.sentinel1 import ossdd_coarse as oc
    rng=np.random.default_rng(721)
    source=rng.integers(0,20000,(96,104),dtype=np.uint16)
    coarse=oc.block_means(source,4)
    chip=source[24:56,32:68].T.copy()
    rows,info,status=o.coarse_rows(chip,source,coarse,4,True)
    high=[r for r in rows if r["status"]=="provisional_high_concordance"]
    assert status=="adaptive_exact_transpose_completed" and info["orientations_indexed"]==1
    assert len(high)==1 and high[0]["orientation"]=="transpose" and high[0]["exact_pixel_fraction"]==1
    assert (high[0]["source_x0"],high[0]["source_y0"])==(32,24)
    rows,info,status=o.coarse_rows(chip.T,source,coarse,4,True)
    assert status=="coarse_search_completed" and info["orientations_indexed"]==8
    assert any(r["orientation"]=="identity" and r["exact_pixel_fraction"]==1 for r in rows)
