#!/usr/bin/env python3
"""Offline review of existing Sentinel-1 geographic and context evidence."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enrichment_review


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release-review",type=Path,required=True)
    a=p.parse_args(argv)
    if a.release_review==Path("."):p.error("Supply exact release review directory")
    try:
        path,s=enrichment_review.run(Path(__file__).resolve().parents[1],a.release_review)
        print_metrics("Sentinel-1 enrichment review",s,paths=[("Enrichment review component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
