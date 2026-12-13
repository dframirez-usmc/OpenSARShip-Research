#!/usr/bin/env python3
"""Build conditional SLC ground-plane candidate imagery."""
import argparse
from pathlib import Path
from opensarship.unsplit_inputs import build_unsplit_inputs
from opensarship.ground_plane_product import build
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhancement-version",default="unsplit_v1")
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    print("Ground-plane candidate product:",build(root,build_unsplit_inputs(root,a.enhancement_version)))
