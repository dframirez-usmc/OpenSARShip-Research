#!/usr/bin/env python3
"""Investigate original SAFE terrain-height functions and processor history."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import terrain_reconciliation as terrain


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--height-attribution",required=True,type=Path)
    a=p.parse_args()
    try:
        path,s=terrain.run(Path(__file__).resolve().parents[1],a.height_attribution)
        print_metrics("Sentinel-1 terrain reconciliation",s,paths=[("Terrain reconciliation component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
