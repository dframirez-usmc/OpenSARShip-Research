#!/usr/bin/env python3
"""Offline burst geometry and time-grid support from verified SLC SAFE metadata."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import slc_geometry


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--metadata",type=Path,required=True)
    p.add_argument("--scene",help="Optional exact canonical SLC scene")
    a=p.parse_args(argv)
    try:
        path,s=slc_geometry.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,scene=a.scene)
        print_metrics("SLC burst and time-grid geometry",s,paths=[("SLC geometry component",acq.ordinary_path(path))])
        return 0 if s["time_grid_candidates"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":
    raise SystemExit(main())
