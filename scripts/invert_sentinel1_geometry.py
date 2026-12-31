#!/usr/bin/env python3
"""Independently invert verified Sentinel-1 range/Doppler timing to diagnostic coordinates."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import range_doppler


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory",type=Path,required=True)
    p.add_argument("--orbits",type=Path,required=True)
    p.add_argument("--enrichment-review",type=Path,help="Exact v0.23 enrichment review for native SLC outlier centers")
    a=p.parse_args()
    try:
        path,s=range_doppler.run(Path(__file__).resolve().parents[1],a.inventory,orbit_path=a.orbits,review_path=a.enrichment_review)
        print_metrics("Sentinel-1 range-Doppler inversion",s,paths=[("Range-Doppler component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
