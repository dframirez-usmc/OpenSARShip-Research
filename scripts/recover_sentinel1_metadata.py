#!/usr/bin/env python3
"""Offline recover provenance-bound native Level-1 Sentinel-1 SAFE metadata."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import metadata


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan",type=Path,help="Existing exact canonical bulk plan")
    g.add_argument("--supplemental-plan",type=Path,help="Existing exact supplemental plan")
    p.add_argument("--scope",choices=("all","GRD","SLC"),default="all",help="Supplemental products to recover")
    args=p.parse_args(argv)
    try:
        path,summary=metadata.run(Path(__file__).resolve().parents[1],args.supplemental_plan or args.plan,supplemental=args.supplemental_plan is not None,scope=args.scope)
        print_metrics("Supplemental Sentinel-1 metadata evidence" if args.supplemental_plan else "Native Sentinel-1 metadata evidence",summary,
                      paths=[("Source metadata component",acq.ordinary_path(path))])
        return 0 if summary["products_review"]==0 else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
