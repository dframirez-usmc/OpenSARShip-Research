#!/usr/bin/env python3
"""Retrieve one bounded historical environment subset, or replay its local samples."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import environment_pilot as pilot


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",required=True,type=Path)
    p.add_argument("--provider",required=True,choices=("era5","globcurrent"))
    p.add_argument("--request-id")
    p.add_argument("--dataset-version",help="Exact GlobCurrent version returned by official describe")
    p.add_argument("--download",action="store_true")
    a=p.parse_args()
    try:
        path,s=pilot.run(Path(__file__).resolve().parents[1],a.plan,a.provider,request_id=a.request_id,
            version=a.dataset_version,acquire=a.download)
        print_metrics("Historical environmental pilot",s,paths=[("Environmental pilot component",acq.ordinary_path(path))] if path else [])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":raise SystemExit(main())
