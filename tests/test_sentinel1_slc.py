"""Synthetic SLC time-domain and I/Q tests; no external imagery."""
from collections import defaultdict
from contextlib import contextmanager
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import tifffile

from opensarship import acquisition as acq, dataset_model, vtor_canonical
from opensarship.sentinel1 import bulk, metadata, registration, slc_geometry as g, slc_registration as s, snapshots, ossdd_registration as o
from opensarship.split_exports import digest, read_json, write_json
from test_sentinel1_bulk import model, SLC, lookup

T=g.stamp("2016-03-28T09:54:21+00:00")


def geometry(pol="VV",swath="IW1",height=80,width=80):
    m=dict(scene_id=SLC,measurement_path=f"{swath}-{pol}.tiff",measurement_sha256=f"source-{swath}-{pol}",
           annotation_path=f"{swath}-{pol}.xml",annotation_sha256=f"annotation-{swath}-{pol}",polarization=pol,swath=swath,
           width_px=width,height_px=height,azimuth_time_interval_s=.1,bursts=2,status="metadata_parsed")
    base=dict(scene_id=SLC,measurement_path=m["measurement_path"],member_path=m["annotation_path"],member_sha256=m["annotation_sha256"])
    n=height//2
    # Burst 2 begins before burst 1 ends: concatenated row 40 is not time=4s.
    start=(T,T+3)
    bursts=[dict(**base,burst_index=i,azimuth_time_utc=g.iso(t),first_valid_samples_json=json.dumps([0]*n),
                 last_valid_samples_json=json.dumps([width-1]*n),status="present") for i,t in enumerate(start)]
    pts=[dict(**base,line=y,pixel=x,latitude=10+(t-T)*.01,longitude=20+x*.001,
              azimuth_time_utc=g.iso(t),status="slc_terminal_boundary_support" if y==height else "present")
         for y,t in zip((0,n,height),(T,T+3,T+7)) for x in (0,width-1)]
    return m,bursts,pts


def test_burst_time_overlap_and_terminal():
    m,b,p=geometry();burst=g.BurstGeometry(m,b);grid=g.TimeGrid(m,p)
    first=g.locate(burst,grid,10,35);second=g.locate(burst,grid,10,45)
    assert first["latitude"]==pytest.approx(second["latitude"]) # same physical azimuth time
    assert first["burst_index"]==0 and second["burst_index"]==1
    assert second["burst_local_line"]==5 and first["azimuth_time_utc"]==second["azimuth_time_utc"]
    assert list(burst.rows())[0]["overlap_next_s"]==pytest.approx(1)
    assert g.locate(burst,grid,10,39.5)["status"]=="fractional_cross_burst_review"
    assert g.locate(burst,grid,10,80)["status"]=="outside_raster_support"
    assert not burst.window_valid(10,39,3,3)
    assert g.locate(burst,grid,10,79)["status"]=="slc_time_grid_interpolation_candidate"


def test_burst_validity_and_no_time_extrapolation():
    m,b,p=geometry();first=[0]*40;last=[79]*40;first[6]=12;last[6]=20
    b[0].update(first_valid_samples_json=json.dumps(first),last_valid_samples_json=json.dumps(last))
    burst=g.BurstGeometry(m,b);grid=g.TimeGrid(m,p)
    assert g.locate(burst,grid,10,5.5)["status"]=="outside_burst_valid_samples"
    assert not burst.window_valid(10,4,4,4)
    assert grid.interpolate(10,T-1)["status"]=="outside_time_grid_support"
    with pytest.raises(ValueError):g.TimeGrid(m,p[:-1])
    with pytest.raises(ValueError):g.TimeGrid(m,[dict(p[0],member_sha256="bad"),*p[1:]])
    with pytest.raises(ValueError):g.BurstGeometry(m,[dict(b[0],member_sha256="wrong"),b[1]])


def test_time_grid_independent_column_times_and_antimeridian():
    m,b,p=geometry()
    for r in p:
        r["longitude"]=179 if r["pixel"]==0 else -179
        if r["pixel"]>0:r["azimuth_time_utc"]=g.iso(g.stamp(r["azimuth_time_utc"])+.2)
    grid=g.TimeGrid(m,p)
    assert abs(grid.interpolate(39.5,T+1)["longitude"])==pytest.approx(180)
    assert grid.interpolate(10,T+.1)["status"]=="outside_time_grid_support"


def complex_sources():
    rng=np.random.default_rng(42)
    return {pol:(rng.integers(-16000,16000,(80,80))+1j*rng.integers(-16000,16000,(80,80))).astype(np.complex64) for pol in ("VV","VH")}


@pytest.mark.parametrize("layout",["complex","scalar"])
def test_independent_complex_and_scrambled_scalar_channels(layout):
    src=complex_sources();vv,vh=[src[p][12:21,25:36][:,::-1] for p in ("VV","VH")]
    a=np.stack([vh,vv],axis=-1) if layout=="complex" else np.stack([vh.imag,vv.real,vh.real,vv.imag],axis=-1)
    records=[]
    for pol,source in src.items():
        m,b,p=geometry(pol)
        records.extend(dict(swath=m["swath"],polarization=pol,measurement_sha256=m["measurement_sha256"],native_polarization=None,**r)
                       for r in s.compare(source,a,g.BurstGeometry(m,b),30,16,3))
    chosen,status=s.select(records,a.shape[-1])
    assert status=="provisional_dual_band_complex_transform"
    assert len(chosen)==2
    assert all(r["source_x0"]==25 and r["source_y0"]==12 and r["orientation"]=="flip_x" for pair in chosen for r in pair)
    assert all(r["exact_pixel_fraction"]==1 for pair in chosen for r in pair)
    assert s.select(records,a.shape[-1],False)[0]==[]
    assert s.select(records+[dict(chosen[0][0],swath="IW2")],a.shape[-1])[0]==[]


def test_high_correlation_invalid_burst_rejected():
    src=complex_sources()["VV"];m,b,p=geometry()
    a=src[37:44,10:17,None]
    rows=list(s.compare(src,a,g.BurstGeometry(m,b),13,40,3))
    assert all(r["status"]=="high_concordance_burst_window_review" for r in rows)


def test_packed_complex_int_tiff_decoding(tmp_path,monkeypatch):
    """Real packed CINT TIFF: never reinterpret signed I/Q as float bytes."""
    import hashlib,zipfile
    root=acq.filesystem_root(tmp_path);path=root/"packed.tiff"
    raw=np.empty((8,8),dtype="<i4");parts=raw.view("<i2").reshape(8,8,2);parts[:,:,0]=np.arange(64).reshape(8,8);parts[:,:,1]=-123
    expected=parts[:,:,0].astype(np.float32)+1j*parts[:,:,1]
    tifffile.imwrite(path,raw,byteorder="<",metadata=None)
    with tifffile.TiffFile(path,mode="r+b") as tf:tf.pages[0].tags["SampleFormat"].overwrite(5)
    data=path.read_bytes();archive=root/"src.zip"
    with zipfile.ZipFile(archive,"w") as z:z.writestr("packed.tiff",data)
    m=dict(width_px=8,height_px=8,measurement_path="packed.tiff",measurement_sha256=hashlib.sha256(data).hexdigest(),polarization="VV")
    record=dict(member_name="packed.tiff",size_bytes=len(data),hashes={"sha256":m["measurement_sha256"]})
    @contextmanager
    def verified(*args):yield archive,None,None,{"packed.tiff":record},None
    monkeypatch.setattr(metadata,"verified_zip",verified)
    from test_sentinel1_bulk import product
    with registration.measurement_array(root,product(SLC),m,root,1,complex_source=True) as a:
        assert isinstance(a,np.memmap) and np.array_equal(a,expected)


def test_global_prefix_filter_matches_full_ordinal_scan():
    rng=np.random.default_rng(88)
    src=rng.integers(0,65535,(61,81),dtype=np.uint16);src[20:40,20:40]=2
    keys=set(int(x) for x in o.field(src).ravel()[::5] if x!=o.INVALID)
    hits,capped=o.scan(src,keys,tile=13)
    expected=defaultdict(list)
    for j,row in enumerate(o.field(src)):
        for i,k in enumerate(row):
            if int(k) in keys:expected[int(k)].append((i,j))
    assert not capped and {k:set(r) for k,r in hits.items()}=={k:set(r) for k,r in expected.items()}


def test_slc_component_end_to_end(tmp_path,model,monkeypatch):
    root=acq.filesystem_root(tmp_path)
    original=root/read_json(model/"manifest.json")["identity"]["components"]["canonical"]["path"]
    ident=dict(schema=vtor_canonical.SCHEMA,fixture="slc-registration")
    cp=original.parent/digest(ident);cp.mkdir()
    src=complex_sources();path=root/"dataset"/"slc.tiff";path.parent.mkdir()
    vv,vh=[src[p][12:21,25:36] for p in ("VV","VH")]
    tifffile.imwrite(path,np.stack([vh.imag,vv.real,vh.real,vv.imag],axis=0),metadata={"axes":"CYX"},photometric="minisblack")
    files={};counts={}
    for name in (*bulk.RELATIONS,"rasters","position_evidence"):
        if name=="rasters":
            values=[dict(raster_id="slc",observation_id="b",kind="native",representation="Patch",polarization=None,width_px=11,height_px=9,
                         channel_count=4,relative_path=path.relative_to(root).as_posix(),sha256=acq.hash_file(path))]
        elif name=="position_evidence":
            values=[dict(position_id="sar-b",observation_id="b",kind="sar_center",frame="reported_geographic",status="available",latitude=10.016,longitude=20.03),
                    dict(position_id="ais-b",observation_id="b",kind="ais_reported",frame="reported_geographic",status="available",latitude=0.,longitude=0.)]
        else:
            values=pq.read_table(original/(name+".parquet")).to_pylist()
            if name=="observations":
                for r in values:r["evidence_json"]=json.dumps(dict(center_x=25077,center_y=16))
        f=cp/(name+".parquet");pq.write_table(pa.Table.from_pylist(values),f);files[f.name]=acq.hash_file(f);counts[name]=len(values)
    write_json(cp/"manifest.json",dict(schema=vtor_canonical.SCHEMA,identity=ident,identity_sha256=cp.name,files=files,counts=counts))
    plan,_=bulk.discover(root,dataset_model.publish(root,cp),lookup=lookup)
    p=bulk.open_plan(root,plan);parent=bulk._plan_ref(root,p)
    relations={k:[] for k in ("measurements","bursts","geolocation_points")}
    for pol in src:
        m,b,k=geometry(pol);relations["measurements"].append(m);relations["bursts"].extend(b);relations["geolocation_points"].extend(k)
    mp,_=snapshots.publish(root,("enhancements","sentinel1","metadata"),metadata.SCHEMA,dict(plan=parent),
        {k:metadata.SPECS[k] for k in relations},relations,{})
    dest,sm=g.run(root,plan,mp)
    assert sm["time_grid_candidates"]==2 and sm["burst_geometry_candidates"]==4
    @contextmanager
    def materialize(root,product,m,scratch,reserve,*,complex_source=False):
        assert complex_source;yield src[m["polarization"]]
    monkeypatch.setattr(registration,"measurement_array",materialize)
    dest,sm=s.run(root,plan,mp,pilot=True,radius=3,reserve=1_000_000_000)
    assert sm["native_rasters"]==1 and sm["pixel_transform_candidates"]==2 and sm["geolocation_candidates"]==10
    assert sm["verified_registrations"]==sm["labels_transferred"]==0
    assert s.run(root,plan,mp,pilot=True,radius=3,reserve=1_000_000_000)[0]==dest

    assert sm["search_prior_candidates"]==2
    assert sm["window_comparisons_scored"]==16
    priors=pq.read_table(dest/"search_priors.parquet").to_pylist()
    assert all(r["prior_position_id"]=="sar-b" and r["prior_center_x"]==pytest.approx(30) and r["prior_center_y"]==pytest.approx(16) for r in priors)
    legacy,ls=s.run(root,plan,mp,pilot=True,radius=3,strategy="reported",reserve=1_000_000_000)
    assert legacy!=dest and ls["pixel_transform_candidates"]==ls["scored_candidates"]==0
    assert ls["raster_no_scored_component_hypotheses"]==1
    from opensarship.sentinel1 import slc_batch
    residuals=pq.read_table(dest/"center_residuals.parquet").to_pylist()
    assert len(residuals)==2 and all(r["exact_i_fraction"]==r["exact_q_fraction"]==1 for r in residuals)
    assert all(r["reported_to_source_dx"]==30-25077 and r["reported_to_grid_m"]<.01 for r in residuals)
    assert all(r["band_center_separation_m"]==0 for r in residuals)
    offsets=pq.read_table(dest/"scene_offsets.parquet").to_pylist()
    assert len(offsets)==2 and all(r["supporting_observations"]==1 and r["status"]=="insufficient_independent_observations" for r in offsets)
    cold,cs=slc_batch.run(root,plan,mp,radius=4,reserve=1_000_000_000)
    assert cs["computed_scene_checkpoints"]==1 and cs["checkpoint_complete_scenes"]==1 and cs["exact_complex_transforms"]==2
    def no_materialize(*args,**kwargs):
        raise AssertionError("Verified checkpoint replay should not reopen source pixels")
    monkeypatch.setattr(registration,"measurement_array",no_materialize)
    warm,ws=slc_batch.run(root,plan,mp,radius=4,reserve=1_000_000_000)
    assert cold==warm and ws["reused_scene_checkpoints"]==1 and ws["computed_scene_checkpoints"]==0
    row=pq.read_table(cold/"scenes.parquet").to_pylist()[0]
    assert row["scene_id"]==SLC and row["exact_complex_transforms"]==2
    from opensarship.sentinel1 import slc_recovery
    recovery,rs=slc_recovery.run(root,plan,mp,cold,radius=4,reserve=1_000_000_000,plan_only=True)
    assert rs["baseline_transform_rasters"]==1 and rs["unresolved_rasters"]==0
    assert rs["new_exact_candidate_rasters"]==0
    checkpoint=root/row["component_path"]
    (checkpoint/"summary.json").write_text("{}")
    with pytest.raises(ValueError,match="hash mismatch"):
        slc_batch.run(root,plan,mp,radius=4,reserve=1_000_000_000)



def test_geographic_inverse_overlapping_bursts():
    from opensarship.sentinel1 import inverse_grid as ig
    m,b,p=geometry()
    grid=g.TimeGrid(m,p);burst=g.BurstGeometry(m,b);inv=ig.TimeInverse(grid)
    point=grid.interpolate(10,T+3.5)
    hits=ig.burst_priors(burst,inv,point["latitude"],point["longitude"])
    assert [h["burst_index"] for h in hits]==[0,1]
    assert [h["source_y"] for h in hits]==pytest.approx([35,45])
    assert all(h["roundtrip_residual_m"]<=ig.ROUNDTRIP_M for h in hits)
    assert not inv.locate(0,0)
    b[0]["first_valid_samples_json"]=json.dumps([11]*40)
    assert ig.burst_priors(g.BurstGeometry(m,b),inv,point["latitude"],point["longitude"])[0]["status"]=="outside_burst_valid_samples"


def test_inverse_unequal_time_knots_and_antimeridian():
    from opensarship.sentinel1 import inverse_grid as ig
    m,b,p=geometry()
    for row in p:
        row["longitude"]=179 if row["pixel"]==0 else -179
        if row["pixel"]>0:row["azimuth_time_utc"]=g.iso(g.stamp(row["azimuth_time_utc"])+.2)
    grid=g.TimeGrid(m,p);inv=ig.TimeInverse(grid)
    for x,t in ((39.5,T+1),(15,T+3.1),(50,T+5.5)):
        q=grid.interpolate(x,t);hits=inv.locate(q["latitude"],q["longitude"])
        assert len(hits)==1 and hits[0]["source_x"]==pytest.approx(x) and hits[0]["azimuth_time_s"]==pytest.approx(t,abs=1e-6)
    assert not inv.locate(-20,180)
    assert ig.coefficients([(0,0),(1,1),(1,0),(0,1)]) is None


def test_prior_never_substitutes_ais():
    row=dict(kind="sar_center",status="available",frame="reported_geographic",latitude=10,longitude=20)
    assert s.reported_position([row])==row
    assert s.reported_position([row,row]) is None
    assert s.reported_position([dict(row,kind="ais_reported")]) is None
    assert s.reported_position([dict(row,latitude=float("nan"))]) is None


def test_single_anchor_diagnostics_distinguish_no_hits_disagreement():
    sets={"identity":[(1,0,0),(2,3,4),(3,5,6)]}
    diag={}
    assert o.proposals(sets,{1:[(10,10)],2:[(25,25)]},set(),(80,80),(20,20),diagnostics=diag)==([],0)
    assert diag==dict(anchors_with_hits=2,anchor_occurrences=2,max_anchor_votes=1,voted_origins=2)
    proposals,_=o.proposals(sets,{1:[(10,10)],2:[(25,25)]},set(),(80,80),(20,20),minimum_votes=1)
    assert proposals==[("identity",10,10,1),("identity",22,21,1)]
    assert o.raster_profile(np.array([[0.,1.25,2.,np.nan]]),"chip")["chip_sample_integer_fraction"]==pytest.approx(2/3)

def test_distinct_high_burst_hypotheses_are_ambiguous():
    source=complex_sources()["VV"]
    # Identical content at two distinct valid burst locations.
    source[44:51,10:17]=source[14:21,10:17]
    a=source[14:21,10:17,None]
    m,b,p=geometry();burst=g.BurstGeometry(m,b)
    priors=[dict(prior_method="geographic",prior_index=i,prior_burst_index=i,prior_center_x=13,prior_center_y=y)
            for i,y in enumerate((17,47))]
    rows,detail=s.compare_windows(source,a,burst,priors,13,17,2)
    assert len(rows)==2 and len(detail)==4
    assert all(r["status"]=="geographic_prior_ambiguous" for r in rows)
    assert s.select([dict(r,swath="IW1",polarization="VV",measurement_sha256="src") for r in rows],1)[0]==[]

def test_reported_offsets_count_independent_observations_and_conflicts():
    from opensarship.sentinel1 import slc_diagnostics as d
    rows=[]
    for oid in ("a","b","c","a"):
        rid=str(len(rows))
        for pol in ("VV","VH"):
            rows.append(dict(scene_id="s",swath="IW2",raster_id=rid,observation_id=oid,polarization=pol,
                 latitude=10.,longitude=20.,burst_index=6,reported_to_source_dx=-19914.,reported_to_source_dy=149.,
                 status="exact_complex_center_candidate"))
    groups=d.summarize(rows)
    assert len(groups)==2 and all(r["supporting_observations"]==3 and r["max_residual_px"]==0 and r["status"]=="consistent_exact_translation_candidate" for r in groups)
    rows[-1]["reported_to_source_dx"]=-19913.
    groups=d.summarize(rows)
    assert all(r["supporting_observations"]==2 and r["conflicting_observations"]==1 and r["status"]=="offset_conflict_review" for r in groups)


def test_coarse_scene_search_transposed_non_square_patch():
    from opensarship.sentinel1 import ossdd_coarse as oc
    rng=np.random.default_rng(991)
    src=rng.integers(1,65535,(139,163),dtype=np.uint16)
    x,y=37,29;h,w=35,44
    native=src[y:y+h,x:x+w][:,::-1].T.copy()
    coarse=oc.block_means(src,4)
    props,info,state=oc.coarse_proposals(native,coarse,4)
    assert state=="coarse_index_completed" and info["orientations_indexed"]==8
    candidates=[]
    for orientation,cx,cy,score in props:
        img=dict(oc.orientations(native))[orientation]
        r=oc.refine(src,img,cx,cy,4)
        if r:candidates.append((orientation,r))
    exact=[r for o,r in candidates if o=="transpose_flip_x" and r["refine_ncc"]>0.999999]
    assert len(exact)==1 and exact[0]["source_x0"]==x and exact[0]["source_y0"]==y
    row=dict(source_x0=x,source_y0=y,chip_width=native.shape[1],chip_height=native.shape[0],orientation="transpose_flip_x")
    t=oc.affine(row)
    from opensarship.sentinel1 import geolocation as geo
    assert geo.source_xy(t,0,0)==(x+w-1,y)
    assert geo.source_xy(t,native.shape[1]-1,native.shape[0]-1)==(x,y+h-1)


def test_coarse_ncc_rejects_nonfinite_and_constant():
    from opensarship.sentinel1 import ossdd_coarse as oc
    src=np.arange(100,dtype=float).reshape(10,10)**2
    chip=src[2:6,3:7].copy()
    src[0,0]=np.nan
    scores=oc.ncc_map(src,chip)
    assert scores[2,3]==pytest.approx(1.) and not np.isfinite(scores[0,0])
    assert not oc.ncc_map(src,np.ones((4,4))).size
    assert not np.isfinite(oc.ncc_map(np.ones((10,10)),chip)).any()


def test_leave_one_observation_out_burst_priors_and_conflicts():
    from opensarship.sentinel1 import slc_recovery as r
    m,b,p=geometry();burst=g.BurstGeometry(m,b)
    centers=[]
    for oid in ("a","b","c","target"):
        for pol in ("HH","HV"):
            centers.append(dict(scene_id="s",raster_id=oid,observation_id=oid,swath="IW2",burst_index=0,
                polarization=pol,status="exact_complex_center_candidate",exact_i_fraction=1.,exact_q_fraction=1.,
                reported_to_source_dx=3.,reported_to_source_dy=5.))
    groups=r.independent_groups(centers)
    priors=r.prior_candidates(groups,burst,"IW2","target",7.,15.)
    assert len(priors)==1 and priors[0]["supporting_observations"]==3
    assert (priors[0]["prior_center_x"],priors[0]["prior_center_y"])==(10.,20.)
    assert r.offset(groups["IW2",0],"target")["median_dx"]==3.
    groups["IW2",0]["b"].add((4.,5.))
    assert r.offset(groups["IW2",0],"target") is None
    assert r.offset({"a":{(3.,5.)},"b":{(3.,5.)},"target":{(3.,5.)}},"target") is None
    base=dict(measurement_path="m",native_channel_index=0,native_component="I",source_component="I",source_y0=1,
        orientation="identity",status="provisional_high_concordance",exact_pixel_fraction=1.,ncc=1.)
    old=dict(base,source_x0=2);new=dict(base,source_x0=3)
    combined,error=r.combine([old],[new],[old])
    assert not combined and error=="conflicting_prior_high_review"


def test_recovery_combines_real_raw_components_without_promoting_wrong_prior():
    from opensarship.sentinel1 import slc_recovery as r
    src=complex_sources()
    vv,vh=[src[p][12:21,25:36] for p in ("VV","VH")]
    chip=np.stack([vh.imag,vv.real,vh.real,vv.imag],axis=-1)
    old=[];windows=[];new=[]
    for pol,source in src.items():
        m,b,_=geometry(pol);burst=g.BurstGeometry(m,b)
        base=dict(measurement_path=m["measurement_path"],measurement_sha256=m["measurement_sha256"],swath="IW1",polarization=pol,native_polarization=None)
        wrong=[dict(prior_method="geographic",prior_center_x=60.,prior_center_y=16.,prior_burst_index=0)]
        correct=[dict(prior_method="leave_one_observation_out_burst_offset",prior_center_x=30.,prior_center_y=16.,prior_burst_index=0)]
        initial,all_initial=s.compare_windows(source,chip,burst,wrong,25077,16,4)
        recovered,_=s.compare_windows(source,chip,burst,correct,25077,16,4)
        old.extend(dict(**base,**q) for q in initial);windows.extend(dict(**base,**q) for q in all_initial)
        new.extend(dict(**base,**q) for q in recovered)
    assert not s.select(old,4)[0]
    combined,err=r.combine(old,new,windows)
    assert err is None
    chosen,status=s.select(combined,4)
    assert status=="provisional_dual_band_complex_transform" and len(chosen)==2
    assert all(q["exact_pixel_fraction"]==1 and q["prior_method"]=="leave_one_observation_out_burst_offset" for pair in chosen for q in pair)
