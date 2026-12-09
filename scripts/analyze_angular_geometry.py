#!/usr/bin/env python3
"""Build local observation-level circular agreement reports."""
import argparse
from pathlib import Path
from opensarship.angular_analysis import build_angular_analysis
from opensarship.image_geometry import build_geometry
from opensarship.split_exports import latest_partition

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split-version",default="v1")
    p.add_argument("--input-dir",type=Path)
    p.add_argument("--geometry-dir",type=Path)
    p.add_argument("--split",choices=("train","test"),default="train")
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    inputs=a.input_dir or latest_partition(root,a.split_version)
    build_angular_analysis(root,inputs,a.geometry_dir or build_geometry(root,inputs),split=a.split)
