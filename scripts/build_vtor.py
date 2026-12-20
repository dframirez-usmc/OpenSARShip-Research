#!/usr/bin/env python3
"""Build the verified local VTOR structural catalog; never generate a split."""
import argparse
from pathlib import Path
from opensarship.vtor import build

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enhancement-version",default="unsplit_v1")
    args=parser.parse_args()
    build(Path(__file__).resolve().parents[1],args.enhancement_version)
