#!/usr/bin/env python3
"""Acquire only the exact PROJ/NGA EGM96 grid, with provider SHA-256 and bounded bytes."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import geoid_context


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--download",action="store_true",required=True,help="Explicitly allow the single bounded grid and catalogue fetch")
    p.parse_args()
    try:
        path,s=geoid_context.acquire(Path(__file__).resolve().parents[1])
        print_metrics("EGM96 geoid context",s,paths=[("Geoid receipt directory",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":raise SystemExit(main())
