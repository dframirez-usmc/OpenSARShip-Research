"""Independent geometry hypotheses, unchanged matcher and paired checkpoints."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from opensarship import acquisition as acq
from opensarship.sentinel1 import context_geometry_experiment as e, geolocation as geo, inverse_grid as ig, slc_geometry as sg
from test_sentinel1_supplemental_verification import image, grid


def test_exact_knot_provenance_and_no_mixed_height_fallback():
    m=dict(scene_id="s",measurement_path="m",annotation_sha256="hash",annotation_path="ann",
           swath="IW1",polarization="VV")
    q=dict(scene_id="s",measurement_path="m",member_sha256="hash",member_path="ann",
        xpath="/a",line=0,pixel=0,azimuth_time_utc="2015-01-01T00:00:00Z",slant_range_time_s=.005,
        latitude=2.,longitude=3.,height_m=120.,status="present")
    r=dict({k:m[k] for k in ("scene_id","measurement_path","annotation_sha256","swath","polarization")},
        **{k:q[k] for k in ("xpath","line","pixel","azimuth_time_utc","slant_range_time_s")},
        solution_id=e.digest(["rd-knot","s","m","hash","/a"]),asset_id="asset",eof_sha256="eof",
        annotation_latitude=2.,annotation_longitude=3.,above_sea_height_m=120.,latitude=2.001,longitude=3.001,
        range_closure_m=0.,height_closure_m=0.,range_rate_m_s=0.,status="zero_ellipsoid_solution_diagnostic")
    z,n,asset=e.corrected_points(m,[q],[r]);assert n==1 and asset==("asset","eof")
    assert z[0]["latitude"]==2.001 and q["latitude"]==2.
    assert e.corrected_points(m,[q],[dict(r,status="review")])[0]==[]
    with pytest.raises(ValueError,match="provenance"):e.corrected_points(m,[q],[dict(r,annotation_sha256="bad")])
    with pytest.raises(ValueError,match="closure"):e.corrected_points(m,[q],[dict(r,range_closure_m=1.)])
    with pytest.raises(ValueError,match="coverage"):e.corrected_points(m,[q],[])


class Graph:
    def __init__(self,t,c):self.t=t;self.c=c
    def read(self,name,**kw):
        return SimpleNamespace(to_pylist=lambda:[self.t if name=="transforms" else self.c])


def target_geometry(m):
    start=datetime(2015,1,1,tzinfo=timezone.utc)
    ps=[dict(line=y,pixel=x,latitude=(y-100)*10/111195.08,longitude=(x-100)*10/111195.08,
             status="present",azimuth_time_utc=(start+timedelta(seconds=y)).isoformat(),
             member_path=m["annotation_path"],member_sha256=m["annotation_sha256"])
        for x in (0,199) for y in (0,199)]
    b=[dict(burst_index=0,status="present",azimuth_time_utc=start.isoformat(),member_path=m["annotation_path"],
            member_sha256=m["annotation_sha256"],first_valid_samples_json=str([0]*200),last_valid_samples_json=str([199]*200))]
    return ig.TimeInverse(sg.TimeGrid(m,ps)),sg.BurstGeometry(m,b)


def fixture(root):
    s=dict(scene_id="s",measurement_path="s.tif",measurement_sha256="s-hash",annotation_sha256="s-ann",
           annotation_path="s.xml",polarization="VV",swath="IW")
    t=dict(scene_id="t",measurement_path="t.tif",measurement_sha256="t-hash",annotation_sha256="t-ann",
           annotation_path="t.xml",polarization="VV",swath="IW1",width_px=200,height_px=200,bursts=1,azimuth_time_interval_s=1.)
    sm,tm=e.sv.measurement_id(s),e.sv.measurement_id(t)
    z=grid();old_source=(ig.PixelInverse(geo.Grid([dict(line=y,pixel=x,
        latitude=(y-100)*10/111195.08,longitude=(x-100+18)*10/111195.08,status="present")
        for x in (0,199) for y in (0,199)],200,200)),None)
    tg=target_geometry(t)
    transform=dict(transform_id="transform",measurement_id=sm,measurement_sha256=s["measurement_sha256"],scene_id="s",
        raster_id="r",chip_sha256="chip",dataset="opensarship",observation_id="o",patch_id=None,polarization="VV",
        product_type="GRD",exact_pixel_fraction=1.)
    lat,lon=e.cv.forward(old_source,100.,100.)
    center=dict(transform_id="transform",source_x=100.,source_y=100.,latitude=lat,longitude=lon,status="grid_interpolation_candidate")
    roster={"s":dict(scene_id="s",scope="canonical",product_type="GRD"),
            "t":dict(scene_id="t",scope="supplemental",product_type="SLC")}
    products={k:dict(scene_id=k,archive_sha256=k+"-archive",product_type=v["product_type"],status="metadata_parsed") for k,v in roster.items()}
    baseline,ps=next(e.sp.project(roster["t"],products["t"],[transform],{"transform":center},[t],{e.sv.key(t):tg}))
    assert len(ps)==1 and ps[0]["target_x"]==pytest.approx(118,abs=1e-5)
    original=image();target=np.roll(original,(2,4),axis=(0,1)).astype(np.complex64)
    oldcand=e.cv.compare(ps[0],original,target,old_source,tg)
    search=e.cv.summarize_search(baseline,[oldcand])
    qual=[dict(scene_id=m["scene_id"],measurement_path=m["measurement_path"],measurement_sha256=m["measurement_sha256"],
        annotation_sha256=m["annotation_sha256"],polarization=m["polarization"],swath=m["swath"],
        status="geometry_candidate",original_knots=4,solved_knots=4,usable_cells=1,skipped_cells=0,
        orbit_asset_id="asset",eof_sha256="orbit") for m in (s,t)]
    return SimpleNamespace(root=acq.filesystem_root(root),terrain_ref=dict(path="terrain",sha256="hash"),
        rd_ref=dict(path="rd",sha256="hash"),parents=dict(projection=dict(path="old",sha256="old"),
        context=dict(path="context",sha256="old")),graph=Graph(transform,center),roster=roster,products=products,
        measures=[s,t],byid={sm:s,tm:t},geometry={e.sv.key(s):z,e.sv.key(t):tg},models={sm:z,tm:tg},quality=qual,
        plan=dict(rows=[dict(scene_id="s")],records=[{}]),sup=dict(rows=[dict(scene_id="t",linked_canonical_scenes=["s"])],records=[{}]),
        original=[baseline],baseline={search["search_id"]:e.typed([search],e.cv.SPECS["searches"])[0]},oldpriors=ps,
        oldcandidates=e.typed([oldcand],e.cv.SPECS["candidates"]),source_array=original,target_array=target)


def test_projection_and_context_score_checkpoint(tmp_path,monkeypatch):
    g=fixture(tmp_path)
    monkeypatch.setattr(e,"load",lambda *_:g)
    monkeypatch.setattr(e.bulk,"_product",lambda r,c:r)
    reads=[]
    @contextmanager
    def read(*args,**kwargs):
        reads.append(kwargs.get("supplemental",False))
        yield g.target_array if kwargs.get("supplemental") else g.source_array
    monkeypatch.setattr(e.cv.reg,"measurement_array",read)
    p,s=e.project(tmp_path,"terrain")
    assert s["searches"]==1 and s["paired_prior_shift_median_m"]==pytest.approx(180,abs=.01)
    assert not reads
    assert e.project(tmp_path,"terrain")== (p,s)
    prior=e.sv.rows(p,"priors")[0]
    assert prior["target_x"]==pytest.approx(100,abs=1e-5)
    assert prior["burst_index"]==0 and prior["source_latitude"]==pytest.approx(0.)
    path,summary=e.score(tmp_path,p)
    assert summary["unique_context_searches"]==1 and summary["verified_registrations"]==0 and len(reads)==2
    comp=e.sv.rows(path,"search_comparison")[0]
    assert comp["transition"]=="gained" and comp["zero_best_ncc"]==pytest.approx(1.,abs=1e-5)
    assert summary["comparison_by_type"]["SLC"]["gained"]==1
    path2,s2=e.score(tmp_path,p)
    assert path2==path and s2["reused_scene_checkpoints"]==1 and len(reads)==2
    assert g.original[0]["source_longitude"]!=0


def test_unsupported_source_no_fallback_and_ambiguity(tmp_path):
    g=fixture(tmp_path);g.models={}
    t=e.projection_tables(g)
    assert t["searches"][0]["status"]=="source_center_review" and not t["priors"]
    assert t["search_comparison"][0]["zero_longitude"] is None
    g=fixture(tmp_path);t=e.projection_tables(g);p=t["priors"][0]
    r=e.displacement(p,g.oldpriors+g.oldpriors,g.models[p["target_measurement_id"]])
    assert r["status"]=="multiple_original_priors" and "original_prior_id" not in r


def test_retained_is_not_necessarily_same_target():
    base=dict(search_id="s",source_scene_id="a",target_scene_id="b",target_product_type="SLC",
        dataset="opensarship",polarization="VV",status="unique_context_candidate",geographic_priors=1,
        scored_priors=1,best_ncc=.9,chosen_prior_id="old")
    a=dict(prior_id="old",target_measurement_id="a",burst_index=0,refined_x=10.,refined_y=20.,boundary=False)
    b=dict(a,prior_id="new",refined_x=12.,refined_y=21.)
    proj=dict(original_projection_status="geographic_prior_candidate",zero_projection_status="partial_target_geometry_review")
    new=dict(base,chosen_prior_id="new")
    r=e.comparison(base,new,[a],[b],proj)
    assert r["transition"]=="retained" and r["chosen_target_relation"]=="same_measurement_and_burst"
    assert r["refined_pixel_dx"]==2 and r["refined_pixel_dy"]==1
    q=e.comparison(base,new,[a],[dict(b,burst_index=1)],proj)
    assert q["transition"]=="retained" and q["chosen_target_relation"]=="different_measurement_or_burst"
    assert q["refined_pixel_dx"] is None
    s=e.strata([r,q])[0]
    assert s["retained"]==2 and s["retained_same_target"]==s["retained_different_target"]==1
    assert s["zero_partial_geometry_unique"]==2


def test_load_exact_parent_chain(tmp_path,monkeypatch):
    """Exercise real artifact manifests and knot mapping, with miniature metadata/plan readers."""
    g=fixture(tmp_path);root=g.root
    def publish(fam,schema,parents,specs,tables):
        return e.snapshots.publish(root,fam,schema,parents,specs,
                    {k:e.typed(v,specs[k]) for k,v in tables.items()}, {})[0]
    def ref(path):return e.ov.ref(root,path)
    oldproj=publish(e.sp.FAMILY,e.sp.SCHEMA,dict(policy=e.sp.POLICY),e.sp.SPECS,
        dict(searches=g.original,priors=g.oldpriors,measurement_geometry=[],product_quality=[]))
    baseline=publish(e.cv.BATCH_FAMILY,e.cv.BATCH_SCHEMA,dict(policy=e.cv.POLICY,projection=ref(oldproj)),e.cv.BATCH_SPECS,
        dict(searches=list(g.baseline.values()),candidates=g.oldcandidates,band_consistency=[],measurement_pairs=[],scenes=[]))
    parents=dict(review=dict(path="review",sha256="rev"),projection=ref(oldproj),context=ref(baseline),
        canonical_plan=dict(path="canonical",sha256="can"),supplemental_plan=dict(path="supplemental",sha256="sup"))
    inv=publish(e.discovery.inv.FAMILY,e.discovery.inv.SCHEMA,parents,{}, {})
    roster=list(g.roster.values())
    monkeypatch.setattr(e.discovery,"open_inventory",lambda *_:(inv,e.read_json(inv/"manifest.json"),roster,[],[]))
    monkeypatch.setattr(e.discovery.inv,"open_inputs",lambda *_:(root,roster,parents,g.graph,None,baseline))
    m,n=g.measures
    for x in (m,n):x.update(width_px=200,height_px=200,status="metadata_parsed")
    start=datetime(2015,1,1,tzinfo=timezone.utc)
    pts={};solutions=[]
    for meas in (m,n):
        key=e.sv.key(meas);pts[key]=[]
        for xi in (0,199):
            for yi in (0,199):
                q=dict(scene_id=key[0],measurement_path=key[1],line=yi,pixel=xi,xpath=f"/p/{xi}/{yi}",
                    member_sha256=meas["annotation_sha256"],member_path=meas["annotation_path"],status="present",
                    latitude=(yi-100)*10/111195.08,longitude=(xi-100)*10/111195.08,height_m=0.,
                    azimuth_time_utc=(start+timedelta(seconds=yi)).isoformat(),slant_range_time_s=.005)
                pts[key].append(q)
                solutions.append(dict(e.rd.base(g.roster[key[0]],meas,"asset","eof"),
                    solution_id=e.digest(["rd-knot",key[0],key[1],meas["annotation_sha256"],q["xpath"]]),
                    xpath=q["xpath"],line=yi,pixel=xi,azimuth_time_utc=q["azimuth_time_utc"],slant_range_time_s=.005,
                    above_sea_height_m=0.,annotation_latitude=q["latitude"],annotation_longitude=q["longitude"],
                    status="zero_ellipsoid_solution_diagnostic",latitude=q["latitude"],longitude=q["longitude"],
                    range_closure_m=0.,range_rate_m_s=0.,height_closure_m=0.))
    b=dict(scene_id="t",measurement_path=n["measurement_path"],burst_index=0,member_sha256=n["annotation_sha256"],
        member_path=n["annotation_path"],status="present",azimuth_time_utc=start.isoformat(),first_valid_samples_json=str([0]*200),
        last_valid_samples_json=str([199]*200))
    specs={"bursts":"scene_id:s measurement_path:s burst_index:i member_sha256:s member_path:s status:s azimuth_time_utc:s first_valid_samples_json:s last_valid_samples_json:s"}
    md=publish(("fixture_metadata",),"fixture",{},specs,{"bursts":[b]})
    refs=[ref(md)]
    monkeypatch.setattr(e.geo,"metadata_inputs",lambda *_:(refs,g.products,{"s":[m],"t":[n]},pts,{}))
    rp=publish(e.rd.FAMILY,e.rd.SCHEMA,dict(policy=e.rd.POLICY,inventory=ref(inv),metadata=refs),
        {"knot_solutions":e.rd.SPECS["knot_solutions"]},{"knot_solutions":solutions})
    hp=publish(e.ha.FAMILY,e.ha.SCHEMA,dict(policy=e.ha.POLICY,range_doppler=ref(rp)),{}, {})
    tp=publish(e.tr.FAMILY,e.tr.SCHEMA,dict(policy=e.tr.POLICY,height_attribution=ref(hp)),
        {"terrain_profile_summary":"n:i"},{"terrain_profile_summary":[{"n":1},{"n":2}]})
    monkeypatch.setattr(e.bulk,"open_plan",lambda *_:g.plan)
    monkeypatch.setattr(e.supplemental,"open_plan",lambda *_:g.sup)
    monkeypatch.setattr(e.bulk,"_plan_ref",lambda root,plan:parents["canonical_plan"] if plan is g.plan else parents["supplemental_plan"])
    loaded=e.load(root,tp)
    assert len(loaded.models)==2 and all(q["status"]=="geometry_candidate" for q in loaded.quality)
    assert len(loaded.original)==1
    assert e.project_summary(e.projection_tables(loaded))["zero_valid_priors"]==1
