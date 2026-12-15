import io
import numpy as np
import pytest
import tifffile
from opensarship.ground_plane_manifest import verify_ground_manifest, SCHEMA
from opensarship.ground_plane_product import decode
from opensarship.split_exports import digest, write_json, read_json, verify_manifest
from opensarship.pipeline import sha256_file

def fixture_product(tmp_path):
    identity={"test":1}
    dest=tmp_path/digest(identity); dest.mkdir()
    (dest/"rasters").mkdir()
    iid="image"; name=digest({"image_id":iid})
    raster="rasters/"+name+".tif"; mask="rasters/"+name+"_mask.tif"
    for p in (raster,mask): (dest/p).write_bytes(p.encode())
    write_json(dest/"records.json",[{"image_id":iid,"status":"candidate","raster":raster,"mask":mask,
                                    "derived_sha256":sha256_file(dest/raster),"mask_sha256":sha256_file(dest/mask)}])
    write_json(dest/"summary.json",{"counts":{"candidate":1}})
    (dest/"review_index.csv").write_text("image_id,status\nimage,candidate\n")
    write_json(dest/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
        "files":{p.relative_to(dest).as_posix():sha256_file(p) for p in dest.rglob("*") if p.is_file()}})
    return dest,raster

def test_nested_manifest(tmp_path):
    dest,raster=fixture_product(tmp_path)
    assert verify_ground_manifest(dest)["schema"]==SCHEMA
    with pytest.raises(ValueError,match="Unsafe manifest file name"): verify_manifest(dest,SCHEMA)

@pytest.mark.parametrize("defect",["changed","missing","extra","traversal","record"])
def test_manifest_refuses_defects(tmp_path,defect):
    dest,raster=fixture_product(tmp_path)
    if defect=="changed": (dest/raster).write_bytes(b"changed")
    elif defect=="missing": (dest/raster).unlink()
    elif defect=="extra": (dest/"rasters/extra.tif").write_bytes(b"extra")
    elif defect=="traversal":
        m=read_json(dest/"manifest.json"); m["files"]["rasters/../escape.tif"]="0"*64
        write_json(dest/"manifest.json",m)
    else:
        rows=read_json(dest/"records.json"); rows[0]["raster"]=rows[0]["mask"]
        write_json(dest/"records.json",rows)
        m=read_json(dest/"manifest.json"); m["files"]["records.json"]=sha256_file(dest/"records.json")
        write_json(dest/"manifest.json",m)
    with pytest.raises(ValueError): verify_ground_manifest(dest)

@pytest.mark.parametrize("byteorder",["<",">"])
@pytest.mark.parametrize("bigtiff",[False,True])
def test_complex_tiff_dispatch(byteorder,bigtiff):
    a=np.arange(12,dtype=np.float32).reshape(3,4)*(1+2j)
    out=io.BytesIO(); tifffile.imwrite(out,a,byteorder=byteorder,bigtiff=bigtiff)
    assert np.array_equal(decode(out.getvalue(),"Patch"),a)
