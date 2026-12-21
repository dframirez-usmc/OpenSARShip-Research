"""Strict recursive manifest for the ground-plane raster product only."""
import re
from pathlib import Path
from . import acquisition as acq
from .pipeline import sha256_file
from .split_exports import digest, read_json, require
from .runtime import ordered_map, progress

SCHEMA="opensarship-ground-plane-candidate-v1"
ROOT_FILES={"records.json","summary.json","review_index.csv"}
RASTER=re.compile(r"rasters/[0-9a-f]{64}(?:_mask)?\.tif")
DEBUG_RASTER=re.compile(r"rasters/[0-9a-f]{64}_debug(?:_mask)?\.tif")

def fingerprint_files(directory, label):
    paths = sorted(p for p in directory.rglob("*") if p.is_file())
    hashes = progress(ordered_map(sha256_file, paths), total=len(paths), desc=label)
    return {p.relative_to(directory).as_posix():h for p,h in zip(paths, hashes, strict=True)}


def verify_ground_manifest(directory):
    directory=acq.filesystem_path(directory)
    acq.check_plain(directory)
    acq.check_plain(directory/"manifest.json")
    m=read_json(directory/"manifest.json")
    require(m["schema"]==SCHEMA,"Unexpected ground-plane schema")
    require(m["identity_sha256"]==digest(m["identity"])==directory.name,"Ground-plane identity mismatch")
    files=m["files"]
    debug_allowed=m["identity"].get("policy",{}).get("width_policy")=="entire_valid_width"
    require(isinstance(files,dict) and ROOT_FILES<=set(files),"Missing ground-plane manifest files")
    for name,expected in files.items():
        require(name in ROOT_FILES or RASTER.fullmatch(name) is not None or (debug_allowed and DEBUG_RASTER.fullmatch(name) is not None),"Unsafe ground-plane manifest path")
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
    def check(item):
        name, expected = item
        p=directory/name
        acq.check_plain(p)
        require(p.is_file() and sha256_file(p)==expected,f"Artifact hash mismatch: {name}")
    for _ in progress(ordered_map(check,files.items()),total=len(files),desc='Verify ground-plane file hashes'):
        pass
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
            if any(k in row for k in ("debug_raster","debug_mask","debug_sha256","debug_mask_sha256")):
                require(debug_allowed and row.get("flag_compact_vqa_geometry_eligible") is False,"Unexpected debug crop")
                name=digest({"image_id":iid})
                for key,expected_path,hash_key in (("debug_raster","rasters/"+name+"_debug.tif","debug_sha256"),("debug_mask","rasters/"+name+"_debug_mask.tif","debug_mask_sha256")):
                    p=row[key];require(p==expected_path and p not in used and p in files and files[p]==row[hash_key],"Debug raster association mismatch");used.add(p)
            continue
        require(not any(k in row for k in ("debug_raster","debug_mask","debug_sha256","debug_mask_sha256")),"Candidate has debug raster")
        name=digest({"image_id":iid})
        for key,expected_path,hash_key in (("raster","rasters/"+name+".tif","derived_sha256"),("mask","rasters/"+name+"_mask.tif","mask_sha256")):
            p=row[key]
            require(p==expected_path and p not in used and p in files and files[p]==row[hash_key],"Raster record/hash association mismatch")
            used.add(p)
    require(used==actual,"Unassociated raster files")
    require(dict(counts)==read_json(directory/"summary.json")["counts"],"Ground-plane count mismatch")
    return m
