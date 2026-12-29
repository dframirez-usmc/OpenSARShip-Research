"""Offline synthetic sibling, native metadata and GRD registration evidence."""
import hashlib
import io
import json
import zipfile

import numpy as np
import pyarrow.parquet as pq
import pytest
import tifffile

from opensarship import acquisition as acq
from opensarship.sentinel1 import bulk, cdse, metadata, registration, siblings, planning
from test_sentinel1_acquisition import Response, Token, opener, safe_bytes
from test_sentinel1_bulk import GRD, SLC, model, plan, product, raw_catalogue, revalidate, archive


def test_sibling_query_exact_group_and_only_metadata():
    row=dict(scene_id=GRD,product_type="GRD")
    key=siblings.group_key(GRD)
    from urllib.parse import unquote_plus
    query=unquote_plus(siblings.query(key,[row]))
    assert "Collection/Name eq 'SENTINEL-1'" in query
    assert "contains(Name,'_010568_00FB64_')" in query
    assert "ContentDate/Start lt" in query


def test_group_candidates_duplicate_and_pagination(tmp_path,plan):
    p=bulk.open_plan(tmp_path,plan)
    key=siblings.group_key(GRD)
    new=SLC[:-4]+"1234"
    row=json.loads(raw_catalogue(SLC))["value"][0]
    row.update(Name=new+".SAFE",Id="00000000-1111-2222-3333-444444444444")
    raw=json.dumps({"value":[row]}).encode()
    g=siblings.normalize_group(key,raw)
    result=siblings.propose(p,[dict(group_key=list(key),**g)])
    c=result["candidates"][0]
    assert c["scene_id"]==new and c["priority"]=="high" and not c["canonical_member"]
    assert all(l["label_transfer_status"]=="unverified" for l in result["candidate_links"])
    dup=siblings.normalize_group(key,json.dumps({"value":[row,row]}).encode())
    assert dup["records"][0]["status"]=="multiple_exact_names"
    incomplete=siblings.normalize_group(key,json.dumps({"value":[row],"@OData.nextLink":"https://invalid.example"}).encode())
    result=siblings.propose(p,[dict(group_key=list(key),**incomplete)])
    assert result["candidates"][0]["priority"]=="blocked"
    assert "invalid.example" not in json.dumps(incomplete)


def test_sibling_snapshot(tmp_path,plan):
    def lookup(key,rows):
        g=siblings.normalize_group(key,json.dumps({"value":[json.loads(raw_catalogue(GRD))["value"][0],
                                                               json.loads(raw_catalogue(SLC))["value"][0]]}).encode())
        return dict(group_key=list(key),**g)
    path,summary=siblings.run(tmp_path,plan,lookup=lookup)
    assert summary["complete_groups"]==1 and summary["new_candidates"]==0
    assert pq.read_table(path/"candidates.parquet").num_rows==2
    assert (path/"candidate_links.csv").is_file()


def annotation_xml(pol="VV",product_type="GRD",swath="IW",burst=False):
    swath_timing="""<swathTiming><linesPerBurst>2</linesPerBurst><samplesPerBurst>8</samplesPerBurst>
    <burstList count="1"><burst><azimuthTime>2016-03-28T09:54:21</azimuthTime><azimuthAnxTime>4</azimuthAnxTime>
    <firstValidSample>0 -1</firstValidSample><lastValidSample>7 -1</lastValidSample></burst></burstList></swathTiming>""" if burst else ""
    return f"""<product><adsHeader><missionId>S1A</missionId><productType>{product_type}</productType><polarisation>{pol}</polarisation>
    <mode>IW</mode><swath>{swath}</swath><absoluteOrbitNumber>10568</absoluteOrbitNumber><missionDataTakeId>64356</missionDataTakeId>
    </adsHeader><generalAnnotation><productInformation><radarFrequency>5405000000</radarFrequency><pass>ASCENDING</pass></productInformation>
    <orbitList count="1"><orbit><time>2016-03-28T09:54:21</time><position><x>1</x><y>2</y><z>3</z></position>
    <velocity><x>4</x><y>5</y><z>6</z></velocity></orbit></orbitList></generalAnnotation>
    <imageAnnotation><imageInformation><numberOfSamples>8</numberOfSamples><numberOfLines>8</numberOfLines>
    <rangePixelSpacing>10</rangePixelSpacing><azimuthPixelSpacing>10</azimuthPixelSpacing><pixelValue>Detected</pixelValue></imageInformation></imageAnnotation>
    <geolocationGrid><geolocationGridPointList count="1"><geolocationGridPoint><line>0</line><pixel>0</pixel><latitude>32</latitude><longitude>120</longitude>
    <height>0</height><incidenceAngle>35</incidenceAngle><elevationAngle>31</elevationAngle><azimuthTime>2016-03-28T09:54:21</azimuthTime>
    <slantRangeTime>0.005</slantRangeTime></geolocationGridPoint></geolocationGridPointList></geolocationGrid>{swath_timing}</product>""".encode()


def test_authoritative_annotation_fields_geometry_bursts():
    raw=annotation_xml(product_type="SLC",swath="IW1",burst=True)
    p=product(SLC)
    v,fields,points,orbits,bursts,status=metadata.annotation(raw,p,"measurement/s1a-iw1-slc-vv-example.tiff","annotation/a.xml","abc")
    assert status=="metadata_parsed"
    assert v["width_px"]==8 and v["polarization"]=="VV"
    assert [f for f in fields if f["field"]=="range_pixel_spacing_m"][0]["raw_value"]=="10"
    assert points[0]["pixel"]==points[0]["line"]==0 and points[0]["status"]=="present"
    assert orbits[0]["velocity_z_m_s"]==6
    assert bursts[0]["status"]=="present" and bursts[0]["first_valid_samples_json"]=="[0, -1]"
    assert all(r["member_sha256"]=="abc" for r in fields+points+orbits+bursts)


def test_metadata_conflict_and_malformed_xml():
    raw=annotation_xml(pol="VH")
    assert metadata.annotation(raw,product(GRD),"measurement/s1a-iw-grd-vv-example.tiff","a.xml","sha")[-1]=="annotation_identity_conflict"
    with pytest.raises(ValueError):
        metadata.parse_xml(b'<!DOCTYPE x [<!ENTITY x "x">]><product>&x;</product>')


def native_grd_archive(p):
    raw=safe_bytes(p)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assets={name.split("/",1)[1]:z.read(name) for name in z.namelist()}
    manifest=assets.pop("manifest.safe").decode()
    for name in list(assets):
        if name.startswith("measurement/"):
            out=io.BytesIO()
            tifffile.imwrite(out,np.arange(64,dtype=np.uint16).reshape(8,8))
            assets[name]=out.getvalue()
        elif name.startswith("annotation/calibration/"):
            assets[name]=b'<calibration><calibrationVectorList count="0"/></calibration>'
        elif name.startswith("annotation/"):
            assets[name]=annotation_xml("VV" if "-vv-" in name else "VH")
    refs="".join(f'<dataObject ID="a{i}"><byteStream size="{len(b)}"><fileLocation href="./{n}"/><checksum checksumName="MD5">{hashlib.md5(b,usedforsecurity=False).hexdigest()}</checksum></byteStream></dataObject>' for i,(n,b) in enumerate(assets.items()))
    assets["manifest.safe"]=(manifest.split("<dataObjectSection>")[0]+"<dataObjectSection>"+refs+"</dataObjectSection></xfdu:XFDU>").encode()
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for n,b in assets.items():
            z.writestr(p.safe_name+"/"+n,b)
    return out.getvalue()


def test_verified_zip_metadata_and_measurement_scratch(tmp_path,plan):
    raw=native_grd_archive(product(GRD))
    r=bulk.run(tmp_path,plan,mode="download",scope="GRD",authorize_download=True,max_download_bytes=100000,
               min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,opener=opener([Response(raw)],[]))
    assert r["metrics"]["verified_this_run"]==1
    path,summary=metadata.run(tmp_path,plan)
    assert summary["products_with_verified_metadata_source"]==1 and summary["products_metadata_parsed"]==1
    m=pq.read_table(path/"measurements.parquet").to_pylist()[0]
    root=acq.filesystem_root(tmp_path)
    scratch=root/"enhancements/sentinel1"
    with registration.measurement_array(root,product(GRD),m,scratch,1) as a:
        assert np.array_equal(a,np.arange(64).reshape(8,8))
    assert not list(scratch.glob(".grd-registration-*"))
    assert summary["verified_registrations"]==0


def test_grd_matching_exact_offset_flip_independent():
    rng=np.random.default_rng(42)
    a=rng.integers(0,65535,(80,90),dtype=np.uint16)
    chip=a[30:39,40:51].copy()
    r=registration.match(a,chip,44.,32.,radius=10)
    assert r["source_x0"]==40 and r["source_y0"]==30
    assert r["offset_x"]==1 and r["offset_y"]==2
    assert r["orientation"]=="identity" and r["status"]=="provisional_high_concordance" and r["exact_pixel_fraction"]==1
    flipped=registration.match(a,chip[:,::-1],44.,32.,radius=10)
    assert flipped["orientation"]=="flip_x" and flipped["source_x0"]==40


def test_grd_match_constant_and_ambiguous():
    r=registration.match(np.ones((40,40)),np.ones((5,5)),20,20)
    assert r["status"]=="nonfinite_or_constant_patch_review"
    rng=np.random.default_rng(42)
    a=rng.integers(0,255,(80,80),dtype=np.uint8)
    chip=a[20:27,20:27].copy()
    a[35:42,35:42]=chip
    r=registration.match(a,chip,30,30,20)
    assert r["status"]=="search_candidate_review" and r["peak_margin"]<1e-8


def test_registration_component_end_to_end(tmp_path,model):
    from opensarship import dataset_model, vtor_canonical
    from opensarship.split_exports import read_json, write_json, digest
    from test_sentinel1_bulk import lookup
    import pyarrow as pa
    root=acq.filesystem_root(tmp_path)
    model_ref=read_json(model/"manifest.json")["identity"]["components"]["canonical"]["path"]
    original=root/model_ref
    ident=dict(schema=vtor_canonical.SCHEMA,fixture="native-grd-registration")
    canonical=original.parent/digest(ident);canonical.mkdir()
    raster_rows=[]
    for pol in ("VV","VH"):
        path=root/"dataset"/f"native-{pol}.tiff"
        path.parent.mkdir(exist_ok=True)
        tifffile.imwrite(path,np.arange(64,dtype=np.uint16).reshape(8,8)[2:5,2:5].copy())
        raster_rows.append(dict(raster_id=pol,observation_id="a",kind="native",representation="Patch",
            polarization=pol,width_px=3,height_px=3,channel_count=1,relative_path=path.relative_to(root).as_posix(),sha256=acq.hash_file(path)))
    # Real numeric native patches need not have a filename polarization.
    path=root/"dataset"/"native-unlabelled.tiff"
    a=np.arange(64,dtype=np.uint16).reshape(8,8)[2:5,2:5].copy()
    tifffile.imwrite(path,np.stack([a,a],axis=0),metadata={"axes":"CYX"})
    raster_rows.append(dict(raster_id="unlabelled",observation_id="c",kind="native",representation="Patch",
        polarization=None,width_px=3,height_px=3,channel_count=2,relative_path=path.relative_to(root).as_posix(),sha256=acq.hash_file(path)))
    files={};counts={}
    for name in bulk.RELATIONS:
        values=pq.read_table(original/(name+".parquet")).to_pylist()
        if name=="observations":
            for x in values:
                x["evidence_json"]=json.dumps(dict(center_x=3,center_y=3))
        f=canonical/(name+".parquet")
        pq.write_table(pa.Table.from_pylist(values),f)
        files[f.name]=acq.hash_file(f);counts[name]=len(values)
    f=canonical/"rasters.parquet"
    pq.write_table(pa.Table.from_pylist(raster_rows),f)
    files[f.name]=acq.hash_file(f);counts["rasters"]=len(raster_rows)
    write_json(canonical/"manifest.json",dict(schema=vtor_canonical.SCHEMA,identity=ident,
        identity_sha256=canonical.name,files=files,counts=counts))
    native_model=dataset_model.publish(root,canonical)
    plan_path,_=bulk.discover(root,native_model,lookup=lookup)
    r=bulk.run(root,plan_path,mode="download",scope="GRD",authorize_download=True,max_download_bytes=100000,
               min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,
               opener=opener([Response(native_grd_archive(product(GRD)))],[]))
    assert r["metrics"]["verified_this_run"]==1
    dest,_=metadata.run(root,plan_path)
    dest,s=registration.run(root,plan_path,dest,scene=GRD,radius=1,reserve=1_000_000_000)
    assert s["candidate_rows"]==6 and s["native_patch_rasters"]==3 and s["verified_registrations"]==0
    assert s["scored_candidates"]==6 and s["source_measurement_groups_opened"]==2
    rows=pq.read_table(dest/"registrations.parquet").to_pylist()
    assert {r["polarization"] for r in rows}=={"VV","VH"}
    assert all(r["source_x0"] is not None and r["source_y0"] is not None for r in rows)
    assert pq.read_table(dest/"polarization_consistency.parquet").num_rows==2
    assert {(r["native_channel_index"],r["polarization"]) for r in rows if r["raster_id"]=="unlabelled"}=={(0,"VV"),(1,"VV"),(0,"VH"),(1,"VH")}


def test_catalogue_footprint_bounded_and_antimeridian():
    def polygon(x):
        return {"GeoFootprint":{"type":"Polygon","coordinates":[[[x,0],[x+2,0],[x+2,2],[x,2],[x,0]]]}}
    a=siblings.catalogue_footprint(polygon(0))
    b=siblings.catalogue_footprint(polygon(1))
    c=siblings.catalogue_footprint(polygon(10))
    assert siblings.envelope_overlap(a,b) is True
    assert siblings.envelope_overlap(a,c) is False
    assert siblings.catalogue_footprint(polygon(200)) is None
    assert siblings.envelope_overlap(a,None) is None


def test_channel_hypotheses_and_independent_evidence():
    c={"channel_count":2,"polarization":None}
    h,error=registration.channel_hypotheses(c,["VV","VH"])
    assert error is None and len(h)==4
    h,error=registration.channel_hypotheses({"channel_count":1,"polarization":None},["HH"])
    assert h==[(0,"HH","pixel_content_candidate_only")]
    assert registration.channel_hypotheses({"channel_count":1,"polarization":"HV"},["HH"])[1]
    def row(i,p,high):
        return dict(scene_id="s",observation_id="o",raster_id="r",native_channel_index=i,polarization=p,
            status="provisional_high_concordance" if high else "search_candidate_review",ncc=1 if high else .3,
            source_center_x=20,source_center_y=30)
    rows=[row(0,"VH",True),row(0,"VV",False),row(1,"VV",True),row(1,"VH",False)]
    assert registration.polarization_consistency(rows)[0]["status"]=="provisional_consistent"
    assert registration.polarization_consistency(rows[:1]+[row(0,"VV",True)]+rows[2:])[0]["status"]=="polarization_ambiguity_review"
    assert registration.polarization_consistency(rows[:1]+[dict(rows[1],ncc=None)]+rows[2:])[0]["status"]=="insufficient_independent_evidence"


def test_metadata_review_reasons():
    raw=annotation_xml(product_type="SLC",swath="IW1",burst=True).replace(b"<line>0</line>",b"<line>8</line>").replace(b"<lastValidSample>7 -1</lastValidSample>",b"<lastValidSample>8 -1</lastValidSample>")
    v,*_,status=metadata.annotation(raw,product(SLC),"measurement/s1a-iw1-slc-vv-example.tiff","a.xml","sha")
    assert status=="partial_metadata"
    assert set(v["review_reasons"].split(";"))=={"geolocation_bounds_values_or_count","burst_valid_samples_or_count"}

def test_reversed_unlabelled_channels_match_independently(tmp_path):
    root=acq.filesystem_root(tmp_path)
    (root/"dataset").mkdir()
    path=root/"dataset"/"reversed.tiff"
    rng=np.random.default_rng(24)
    vv,vh=(rng.integers(0,60000,(80,80),dtype=np.uint16) for _ in range(2))
    tifffile.imwrite(path,np.stack([vh[25:34,30:39],vv[25:34,30:39]],axis=0),metadata={"axes":"CYX"})
    chip=dict(relative_path="dataset/reversed.tiff",sha256=acq.hash_file(path),
        width_px=9,height_px=9,channel_count=2,polarization=None)
    obs=dict(evidence_json=json.dumps(dict(center_x=33,center_y=29)))
    evidence=[]
    for pol,src in (("VV",vv),("VH",vh)):
        outcomes=registration.register_channels(root,src,obs,chip,[0,1],3)
        for i,r in outcomes.items():
            evidence.append(dict(scene_id="s",observation_id="o",raster_id="r",native_channel_index=i,polarization=pol,**r))
    assert {(r["native_channel_index"],r["polarization"]) for r in evidence if r["status"]=="provisional_high_concordance"}=={(0,"VH"),(1,"VV")}
    assert registration.polarization_consistency(evidence)[0]["status"]=="provisional_consistent"
