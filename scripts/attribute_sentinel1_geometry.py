#!/usr/bin/env python3
"""Investigate fixed-coordinate height closure, exact IPF lineage and optional geoid."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import height_attribution


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--range-doppler",required=True,type=Path)
    p.add_argument("--geoid",type=Path,help="Exact locally verified EGM96 receipt; omit for no geoid hypothesis")
    a=p.parse_args()
    try:
        path,s=height_attribution.run(Path(__file__).resolve().parents[1],a.range_doppler,geoid_path=a.geoid)
        print_metrics("Sentinel-1 height attribution",s,paths=[("Height attribution component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
