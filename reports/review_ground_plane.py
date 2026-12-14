#!/usr/bin/env python3
"""Review an exact full-footprint SLC product and optionally export compact chips."""
import argparse
from pathlib import Path
from opensarship.ground_plane_review import build,resolve_source
from opensarship.unsplit_inputs import build_unsplit_inputs
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhancement-version",default="unsplit_v1")
    p.add_argument("--input-dir",type=Path)
    p.add_argument("--ground-dir",type=Path)
    p.add_argument("--samples",type=int,default=20)
    p.add_argument("--factor",type=float,default=4.0)
    p.add_argument("--basis",choices=("dominant","euclidean"),default="dominant")
    p.add_argument("--build-chips",action="store_true",help="Export strict v0.3.0 quality imagery (fixed factor/basis); legacy review is diagnostic only")
    a=p.parse_args()
    if not 1<=a.samples<=100:p.error("--samples must be in 1..100")
    if not 2<=a.factor<=8:p.error("--factor must be in 2..8")
    if a.build_chips and (a.factor!=4 or a.basis!="dominant"):p.error("Strict compact export requires factor 4 and dominant basis")
    root=Path(__file__).resolve().parents[1]
    inputs=a.input_dir or build_unsplit_inputs(root,a.enhancement_version)
    ground=a.ground_dir
    if ground is None:
        ground=resolve_source(root,inputs)
    build(root,inputs,ground,factor=a.factor,basis=a.basis,samples=a.samples,build_chips=a.build_chips)
