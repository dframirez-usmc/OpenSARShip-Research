#!/usr/bin/env python3
"""Derive provisional native GRD pixel transforms and SAFE grid geolocation."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import geolocation

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","metadata","registration"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args(argv)
    try:
        path,s=geolocation.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,a.registration)
        print_metrics("Native GRD geolocation candidates",s,paths=[("Geolocation component",acq.ordinary_path(path))])
        return 0 if s["pixel_transform_candidates"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
