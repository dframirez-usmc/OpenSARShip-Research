"""Offline metadata, exact catalogue lookup, and real TIFF/VTOR replay tests."""
from io import BytesIO
import json
from pathlib import Path
import zipfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import tifffile

from opensarship import dataset_model
from opensarship.ossdd import metadata as m, georeference as g, cdse, vtor as ov, setup, acquisition as source
from opensarship.split_exports import read_json,write_json
from test_dataset_model import make_canonical
from test_vtor import fixture

SCENE="S1A_IW_GRDH_1SDV_20170101T123456_20170101T123521_012345_012ABC_5CD4"
SCENE2="S1B_IW_GRDH_1SDV_20180101T123456_20180101T123521_012346_012ABD_5CD4"


def tags(epsg=32631,typ=1):
    geographic=epsg==4326
    return {"34735":[1,1,0,3,1024,0,1,2 if geographic else 1,1025,0,1,typ,
                     2048 if geographic else 3072,0,1,epsg],
            "33550":[.001,.002,0] if geographic else [10.,20.,0.],
            "33922":[0,0,0,12,40,0] if geographic else [2,3,0,400000,5000000,0]}


def raster(t,role="vv",rid="r"):
    return dict(raster_id=rid,patch_id="p",file_id=rid,role=role,width_px=10,height_px=8,
                geotiff_tags_json=json.dumps(t) if t is not None else None)


def test_affine_area_point_origin_and_units():
    r=g.inspect(raster(tags()))
    assert r["status"]=="header_affine_candidate"
    assert r["model_units"]=="projected_grid_m"
    assert r["affine_center"]==[10.,0.,399985.,0.,-20.,5000050.]
    assert r["grid_step_x"]==10 and r["grid_step_y"]==20
    assert r["grid_area_per_pixel"]==pytest.approx(200)
    assert r["outer_corners_xy"][:2]==[399980.,5000060.]
    point=g.inspect(raster(tags(typ=2)))
    assert point["affine_center"]==[10.,0.,399980.,0.,-20.,5000060.]
    geo=g.inspect(raster(tags(4326)))
    assert geo["model_units"]=="degrees"
    assert geo["center_x"]==pytest.approx(12.005)
    assert geo["center_y"]==pytest.approx(39.992)
    assert geo["inverse_residual_px"]<1e-6


@pytest.mark.parametrize("change,reason",[
    ({"34735":[1,1,0,1,1024,0,1,1]},"missing_or_unsupported_raster_type"),
    ({"33550":[0,20,0]},"invalid_scale_or_tiepoints"),
    ({"33922":[2,3,0,400000,5000000,0,3,3,0,400011,5000000,0]},"inconsistent_tiepoints"),
    ({"34264":[1]*16},"competing_transform_encodings"),
    ({"34735":[1,1,0,3,1024,0,1,1,1025,0,1,1,3072,0,1,3857]},"unsupported_or_missing_crs"),
])
def test_reject_incomplete_or_conflicting_header(change,reason):
    r=g.inspect(raster(dict(tags(),**change)))
    assert r["status"]=="unresolved_georeference"
    assert r["reason"]==reason
    assert r["affine_center"] is None


def test_matrix_and_no_mask_propagation():
    t=tags()
    del t["33922"];del t["33550"]
    t["34264"]=[0,10,0,500000,20,0,0,4000000,0,0,0,0,0,0,0,1]
    r=g.inspect(raster(t))
    assert r["affine_center"]==[0,10,500005,20,0,4000010]
    b=g.inspect(raster(t,"vh","b"))
    assert g.patch_transform([r,b],True)==("dual_band_header_agreement_candidate","r")
    b["outer_corners_xy"][0]+=1
    assert g.patch_transform([r,b],True)==("dual_band_header_conflict",None)
    mask=g.inspect(raster(t,"mask","mask"))
    assert g.patch_transform([mask,g.inspect(raster({},"vh","b"))],True)==("no_sar_affine_candidate",None)
    assert g.patch_transform([r,g.inspect(raster({},"vh","b")),mask],True)==("single_band_header_candidate",None)
    assert g.inspect(raster({"42113":"0"}))["status"]=="non_georeference_tags_only"


def canonical_rows(*names):
    class C:
        def read(self,relation):
            assert relation=="source_products"
            return pa.Table.from_pylist([dict(scene_id=n,metadata_json="{}") for n in names])
    return C()


def test_uid_never_resolves_product_and_explicit_claim_conflicts():
    p=dict(patch_id="p",patch_key="5cd4_1",source_split="train",metadata_json="{}")
    ctx,edges,names,_=m.candidate_context([p],[],canonical_rows(SCENE,SCENE2))
    assert ctx[0]["source_product_status"]=="ambiguous_local_uid_candidates"
    assert ctx[0]["resolved_source_product_id"] is None
    assert set(names)=={SCENE,SCENE2}
    assert len(edges)==2
    p["metadata_json"]=json.dumps({"product_id":SCENE+".SAFE"})
    r=raster({"42112":f'<GDALMetadata><Item name="scene_id">{SCENE2}</Item></GDALMetadata>'})
    ctx,_,_,_=m.candidate_context([p],[r],canonical_rows(SCENE,SCENE2))
    assert ctx[0]["source_product_status"]=="conflicting_or_unsupported_source_claim"
    ctx,_,_,_=m.candidate_context([p],[],canonical_rows(SCENE))
    assert ctx[0]["source_product_status"]=="explicit_full_name_claim_unverified"
    assert ctx[0]["resolved_source_product_id"] is None


def response(scene=SCENE,attrs=None):
    return {"Name":scene+".SAFE","Id":"catalogue-id","ContentDate":{"Start":"2017-01-01T12:34:56.123Z","End":"2017-01-01T12:35:21.999Z"},
            "Attributes":attrs if attrs is not None else [{"Name":"orbitDirection","Value":"ASCENDING","ValueType":"String"},
                {"Name":"relativeOrbitNumber","Value":5,"ValueType":"Integer"},
                {"Name":"orbitNumber","Value":12345,"ValueType":"Integer"},
                {"Name":"secretUrl","Value":"https://example.invalid?secret=1"}],
            "S3Path":"not persisted"}


def payload(*rows,**kw):
    return json.dumps(dict(value=list(rows),**kw)).encode()


def test_catalogue_exact_name_and_time_evidence():
    from urllib.parse import parse_qs,urlsplit
    assert parse_qs(urlsplit(cdse.query(SCENE)).query)["$filter"]==[f"Collection/Name eq 'SENTINEL-1' and Name eq '{SCENE}.SAFE'"]
    with pytest.raises(ValueError):
        cdse.query("5cd4")
    assert cdse.normalize(SCENE,payload(response(SCENE2)))["status"]=="nonexact_response"
    assert cdse.normalize(SCENE,payload(response(),response()))["status"]=="multiple_exact_names"
    assert cdse.normalize(SCENE,payload(response(),**{"@odata.nextLink":"https://invalid"}))["status"]=="incomplete_paginated_response"
    result=cdse.normalize(SCENE,payload(response()))
    assert result["status"]=="exact_name_unique"
    assert "secretUrl" not in str(result) and "S3Path" not in str(result)
    prods,fields=m.product_rows([SCENE],{SCENE:{"metadata_json":json.dumps({"metadata_pass":"DESCENDING"})}},{SCENE:result})
    by={r["field"]:r for r in fields}
    assert prods[0]["catalogue_time_status"]=="name_time_consistent"
    assert by["metadata_relative_orbit"]["missing_canonical_catalogue_candidate"]
    assert by["metadata_pass"]["comparison_status"]=="conflict"
    assert not by["range_pixel_spacing_m"]["missing_canonical_catalogue_candidate"]
    result["matches"][0]["attributes"].append(dict(name="platformSerialIdentifier",value="B"))
    products_,fields=m.product_rows([SCENE],{},{SCENE:result})
    assert products_[0]["catalogue_identity_status"]=="catalogue_identity_attributes_conflict"
    assert not any(r["missing_canonical_catalogue_candidate"] for r in fields)
    result["matches"][0]["attributes"].pop()
    result["matches"][0]["content_start"]="2018-01-01T00:00:00Z"
    _,fields=m.product_rows([SCENE],{},{SCENE:result})
    assert not any(r["missing_canonical_catalogue_candidate"] for r in fields)


def test_retry_failure_status_hides_exception():
    from urllib.error import URLError
    calls=[]
    def bad(url):
        calls.append(url);raise URLError("credential-like private error")
    result=cdse.lookup(SCENE,bad,sleep=lambda x:None)
    assert result["status"]=="network_unavailable" and len(calls)==2
    assert "private error" not in str(result)


def test_real_tagged_tiff_and_canonical_snapshot_replay(tmp_path,monkeypatch):
    def tiff(role):
        buf=BytesIO()
        extra=[(33550,"d",3,(10.,20.,0.),False),(33922,"d",6,(0.,0.,0.,400000.,5000000.,0.),False),
               (34735,"H",16,tuple(tags()["34735"]),False)]
        tifffile.imwrite(buf,np.zeros((8,10),dtype=np.uint8 if role=="mask" else np.float32),
                         extratags=extra if role=="vv" else [])
        return buf.getvalue()
    archive=tmp_path/"downloads/ossdd"/source.ARCHIVE
    archive.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("OSSDD/metadata.csv","file_name,split,class\n5cd4_1.tif,train,water\n")
        for role in ("VV","VH"):
            z.writestr(f"OSSDD/Chip_{role}/Chip_{role}_5cd4_1.tif",tiff(role.lower()))
        z.writestr("OSSDD/Rotated_Masks/Rotated_Mask_5cd4_1.tif",tiff("mask"))
        z.writestr("OSSDD/Metadata_aabb/Metadata_aabb_5cd4_1.txt","1\n1 1 2 7 5\n")
        z.writestr("OSSDD/Metadata_rbb/Metadata_rbb_5cd4_1.txt","1\n1 1 2 7 2 7 5 1 5 4 4\n")
    monkeypatch.setattr(source,"ARCHIVE_SHA256",source.sha256(archive))
    comp=Path(ov.run(tmp_path,setup(tmp_path,offline=True)["local"]["catalog"])["local"]["component"])
    records=fixture()
    obs,images,raw,scenes,*_=records
    for row in (obs[0],raw[0],scenes[0]):
        row["scene_id"]=SCENE
    images[0]["relative_path"]=SCENE+"/Patch/a.tif"
    scenes[0].update(range_pixel_spacing_m=10.,metadata_pass="DESCENDING")
    canonical,_=make_canonical(tmp_path,monkeypatch,records=records)
    base=dataset_model.publish(tmp_path,canonical)
    before={p:source.sha256(p/"manifest.json") for p in (comp,canonical,base)}
    monkeypatch.setattr(cdse,"fetch",lambda _:pytest.fail("unexpected network"))
    result=m.build(tmp_path,comp,base)
    assert result==m.build(tmp_path,comp,base)
    assert result["metrics"]["affine_candidates_by_role"]=={"vv":1}
    assert result["metrics"]["patch_transform_status"]=={"single_band_header_candidate":1}
    assert result["metrics"]["resolved_ossdd_products"]==0
    assert result["metrics"]["native_measurement_transforms"]==0
    cat=m.Catalog(tmp_path,result["local"]["metadata"])
    assert cat.read("products").num_rows==1
    assert cat.read("patch_metadata").to_pylist()[0]["resolved_source_product_id"] is None
    monkeypatch.setattr(cdse,"fetch",lambda url:payload(response()))
    online=m.build(tmp_path,comp,base,lookup_cdse=True)
    monkeypatch.setattr(cdse,"fetch",lambda _:pytest.fail("unexpected network"))
    assert online==m.build(tmp_path,comp,base,cdse_snapshot=online["local"]["cdse_snapshot"])
    assert online["metrics"]["catalogue_status"]=={"exact_name_unique":1}
    assert online["metrics"]["missing_canonical_catalogue_candidates"]>=1
    assert before=={p:source.sha256(p/"manifest.json") for p in before}
    dest=Path(online["local"]["metadata"])
    path=dest/"patch_metadata.parquet"
    table=pq.read_table(path);rows=table.to_pylist();rows[0]["resolved_source_product_id"]=SCENE
    pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),path)
    manifest=read_json(dest/"manifest.json");manifest["files"][path.name]=source.sha256(path)
    write_json(dest/"manifest.json",manifest)
    with pytest.raises(ValueError,match="metadata replay differs"):
        m.build(tmp_path,comp,base,cdse_snapshot=online["local"]["cdse_snapshot"])
