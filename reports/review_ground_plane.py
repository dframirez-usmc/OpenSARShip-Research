#!/usr/bin/env python3
"""Review an exact full-footprint SLC product and optionally export compact chips."""
import argparse
from pathlib import Path
from opensarship.ground_plane_review import build
from opensarship.unsplit_inputs import build_unsplit_inputs
from opensarship.pipeline import sha256_file
from opensarship.split_exports import read_json
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhancement-version",default="unsplit_v1")
    p.add_argument("--input-dir",type=Path)
    p.add_argument("--ground-dir",type=Path)
    p.add_argument("--samples",type=int,default=20)
    p.add_argument("--factor",type=float,default=4.0)
    p.add_argument("--basis",choices=("dominant","euclidean"),default="dominant")
    p.add_argument("--build-chips",action="store_true")
    a=p.parse_args()
    if not 1<=a.samples<=100:p.error("--samples must be in 1..100")
    if not 2<=a.factor<=8:p.error("--factor must be in 2..8")
    root=Path(__file__).resolve().parents[1]
    inputs=a.input_dir or build_unsplit_inputs(root,a.enhancement_version)
    ground=a.ground_dir
    if ground is None:
        h=sha256_file(inputs/"manifest.json")
        matches=[f.parent for f in (root/"enhancements/imagery/slc_ground_plane/v0.1.1").glob("*/manifest.json") if read_json(f)["identity"].get("input_manifest")==h]
        if len(matches)!=1:p.error("Specify --ground-dir: expected exactly one matching full-footprint product")
        ground=matches[0]
    build(root,inputs,ground,factor=a.factor,basis=a.basis,samples=a.samples,build_chips=a.build_chips)
