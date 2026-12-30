#!/usr/bin/env python3
"""Offline v0.22 scientific closeout review, no annotation correction or label promotion."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import release_review


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--context",type=Path,required=True,help="Exact supplemental context batch component")
    a=p.parse_args(argv)
    if a.context==Path("."):p.error("Supply exact context directory")
    try:
        path,s=release_review.run(Path(__file__).resolve().parents[1],a.context)
        print_metrics("Sentinel-1 scientific closeout diagnostics",s,paths=[("Release review component",acq.ordinary_path(path))])
        return 0 if s["ready_for_scientific_review"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
