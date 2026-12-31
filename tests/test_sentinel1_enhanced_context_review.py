"""D39 candidates require independent source, target and raw annotation evidence."""
from types import SimpleNamespace

from opensarship.sentinel1 import enhanced_context_review as er


def fixture():
    groups=[];bands=[]
    for dataset,entity,obs,patch in (("opensarship","n","o",None),("ossdd","p",None,"p")):
        gid=dataset
        groups.append(dict(group_id=gid,source_scene_id="s",target_scene_id="t",dataset=dataset,
            entity_id=entity,observation_id=obs,patch_id=patch,status="dual_band_same_target_support_candidate"))
        for pol in ("VV","VH"):
            bands.append(dict(group_id=gid,polarization=pol,source_measurement_id="s"+pol,source_measurement_sha256="sh"+pol,
                source_raster_id="n" if obs else "p"+pol,target_measurement_id="t"+pol,burst_index=1,
                offset_east_m=0.,offset_north_m=0.,status="exact_source_unique_context_candidate"))
    p=dict(scene_id="s",patch_id="p",observation_id="o",native_raster_id="n",detection_id="a",
        annotation_kind="aabb",stable_dual_band=True,band_rows=2)
    evidence=[dict(p,polarization=pol,measurement_id="s"+pol,measurement_sha256="sh"+pol,ossdd_raster_id="p"+pol,
        raw_zero_inside=True,raw_one_inside=True,annotation_sha256="raw") for pol in ("VV","VH")]
    return groups,bands,[p],[dict(p,stable_dual_band_detections=1)],evidence


def test_tri_source_requires_raw_lineage_and_same_target():
    g,b,p,o,e=fixture()
    result=er.tri_source(g,b,p,o,e)
    assert len(result)==1 and result[0]["status"]=="tri_source_localized_vessel_review_candidate"
    assert result[0]["raw_exact_source_bands"]==2
    e[0]["ossdd_raster_id"]="wrong"
    assert er.tri_source(g,b,p,o,e)[0]["status"]=="raw_source_lineage_review"
    e[0]["ossdd_raster_id"]="pVV";b[2]["burst_index"]=2
    assert er.tri_source(g,b,p,o,e)[0]["status"]=="target_measurement_or_offset_review"


def test_tri_source_competition_and_noneligible_groups():
    g,b,p,o,e=fixture()
    o[0]["stable_dual_band_detections"]=2
    assert er.tri_source(g,b,p,o,e)[0]["status"]=="competing_source_detection_review"
    g[0]["status"]="context_group_review";b.append(dict(b[0]))
    assert not er.tri_source(g,b,p,o,e)


def test_context_group_requires_independent_exact_source_and_same_burst():
    transforms=[];measures={};searches=[];cand=[];comp=[]
    for pol in ("VV","VH"):
        sm="source"+pol;tm="target"+pol;sid="search"+pol;pid="prior"+pol
        measures[sm]=dict(scene_id="s",measurement_sha256=sm,annotation_sha256=sm)
        measures[tm]=dict(scene_id="t",measurement_sha256=tm,annotation_sha256=tm,polarization=pol,swath="IW1")
        transforms.append(dict(transform_id=sm,measurement_id=sm,measurement_sha256=sm,scene_id="s",
            raster_id="r",polarization=pol,chip_sha256="chip",exact_complex=True,product_type="SLC"))
        s=dict(search_id=sid,source_transform_id=sm,source_scene_id="s",target_scene_id="t",dataset="opensarship",
            source_raster_id="r",source_chip_sha256="chip",observation_id="o",patch_id=None,polarization=pol,
            source_measurement_id=sm,source_measurement_sha256=sm,source_x=1.,source_y=2.,status="unique_context_candidate",
            chosen_prior_id=pid,geographic_priors=1,scored_priors=1,high_priors=1,offset_east_m=0.,offset_north_m=0.,
            refined_latitude=0.,refined_longitude=0.)
        searches.append(s);cand.append(dict(s,prior_id=pid,target_measurement_id=tm,target_measurement_sha256=tm,
            target_swath="IW1",burst_index=1,refined_x=1.,refined_y=2.,best_ncc=.98,peak_margin=.5,boundary=False,
            status="context_concordance_candidate"))
        comp.append(dict(search_id=sid,zero_projection_status="geographic_prior_candidate",transition="gained"))
    graph=SimpleNamespace(read=lambda name:SimpleNamespace(to_pylist=lambda:transforms))
    g=SimpleNamespace(byid=measures,graph=graph);consistency=list(er.cv.consistency(searches))
    groups,bands=er.context_groups(g,searches,cand,consistency,comp)
    assert groups[0]["status"]=="dual_band_same_target_support_candidate" and len(bands)==2
    cand[1]["burst_index"]=2
    assert er.context_groups(g,searches,cand,consistency,comp)[0][0]["status"]=="dual_band_target_swath_or_burst_review"
    transforms[0]["exact_complex"]=False
    assert er.context_groups(g,searches,cand,consistency,comp)[0][0]["status"]=="context_group_review"
