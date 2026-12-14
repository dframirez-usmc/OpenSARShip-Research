"""Strict recursive manifest for the ground-plane raster product only."""
import re
from pathlib import Path
from . import acquisition as acq
from .pipeline import sha256_file
from .split_exports import digest, read_json, require
from .runtime import progress

SCHEMA="opensarship-ground-plane-candidate-v1"
ROOT_FILES={"records.json","summary.json","review_index.csv"}
RASTER=re.compile(r"rasters/[0-9a-f]{64}(?:_mask)?\.tif")

def verify_ground_manifest(directory):
    directory=Path(directory)
    acq.check_plain(directory)
    acq.check_plain(directory/"manifest.json")
    m=read_json(directory/"manifest.json")
    require(m["schema"]==SCHEMA,"Unexpected ground-plane schema")
    require(m["identity_sha256"]==digest(m["identity"])==directory.name,"Ground-plane identity mismatch")
    files=m["files"]
    require(isinstance(files,dict) and ROOT_FILES<=set(files),"Missing ground-plane manifest files")
    for name,expected in files.items():
        require(name in ROOT_FILES or RASTER.fullmatch(name) is not None,"Unsafe ground-plane manifest path")
        require(isinstance(expected,str) and re.fullmatch(r"[0-9a-f]{64}",expected) is not None,"Invalid artifact digest")
    require({p.name for p in directory.iterdir()}==ROOT_FILES|{"manifest.json","rasters"},"Unexpected/missing ground-plane files")
    rasters=directory/"rasters"
    acq.check_plain(rasters)
    require(rasters.is_dir(),"Missing raster directory")
    actual=set()
    for p in rasters.iterdir():
        acq.check_plain(p)
        require(p.is_file(),"Unexpected raster directory or special entry")
        actual.add("rasters/"+p.name)
    require(actual==set(files)-ROOT_FILES,"Unexpected/missing raster files")
    for name,expected in progress(files.items(),total=len(files),desc='Verify ground-plane file hashes'):
        p=directory/name
        acq.check_plain(p)
        require(p.is_file() and sha256_file(p)==expected,f"Artifact hash mismatch: {name}")
    records=read_json(directory/"records.json")
    require(isinstance(records,list),"Invalid ground-plane records")
    ids=set(); used=set()
    from collections import Counter
    counts=Counter()
    for row in records:
        iid=row["image_id"]
        require(iid not in ids,"Duplicate ground-plane image ID")
        ids.add(iid)
        state=row["status"]
        require(state in ("candidate","withheld"),"Invalid ground-plane status")
        counts[state]+=1
        if state=="withheld":
            require(not any(k in row for k in ("raster","mask","derived_sha256","mask_sha256")),"Withheld record references raster")
            continue
        name=digest({"image_id":iid})
        for key,expected_path,hash_key in (("raster","rasters/"+name+".tif","derived_sha256"),("mask","rasters/"+name+"_mask.tif","mask_sha256")):
            p=row[key]
            require(p==expected_path and p not in used and p in files and files[p]==row[hash_key],"Raster record/hash association mismatch")
            used.add(p)
    require(used==actual,"Unassociated raster files")
    require(dict(counts)==read_json(directory/"summary.json")["counts"],"Ground-plane count mismatch")
    return m
