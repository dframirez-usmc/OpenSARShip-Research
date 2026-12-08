#!/usr/bin/env python3
"""Estimate and audit geographic-to-raster geometry from local split metadata."""
import argparse
from pathlib import Path
from opensarship.image_geometry import build_geometry
from opensarship.split_exports import latest_partition

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split-version",default="v1")
    p.add_argument("--input-dir",type=Path)
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    build_geometry(root,a.input_dir or latest_partition(root,a.split_version))
