#!/usr/bin/env python3
"""Create local PNG contact sheets for manual geographic-to-image geometry inspection."""
import argparse
from pathlib import Path
from opensarship.image_geometry import build_geometry
from opensarship.geometry_review import create_review
from opensarship.split_exports import latest_partition

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split-version",default="v1")
    p.add_argument("--input-dir",type=Path)
    p.add_argument("--geometry-dir",type=Path,help="Explicit existing geometry candidate directory")
    p.add_argument("--split",choices=("train","test","both"),default="train")
    p.add_argument("--seed",type=int,default=42)
    p.add_argument("--per-stratum",type=int,default=1)
    p.add_argument("--per-page",type=int,default=3)
    p.add_argument("--candidates-only",action="store_true")
    p.add_argument("--review-mode",choices=("all","aligned","reversed","quarantine"),default="all")
    p.add_argument("--grid-m",type=float,default=100.,help="Requested local metric grid spacing")
    p.add_argument("--slc-ground-preview",action="store_true",help="Separate approximate flat-sea SLC aspect PNGs")
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    inputs=a.input_dir or latest_partition(root,a.split_version)
    geometry=a.geometry_dir or build_geometry(root,inputs)
    create_review(root,inputs,geometry,split=a.split,seed=a.seed,per_stratum=a.per_stratum,
                  candidates_only=a.candidates_only,per_page=a.per_page,grid_m=a.grid_m,slc_ground_preview=a.slc_ground_preview,review_mode=a.review_mode)
