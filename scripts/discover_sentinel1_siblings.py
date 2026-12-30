#!/usr/bin/env python3
"""Metadata-only discovery of same-take GRD/SLC download opportunities."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import siblings, cdse


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,required=True,help="Existing exact canonical bulk plan")
    p.add_argument("--workers",type=int,default=4)
    args=p.parse_args(argv)
    try:
        dest,summary=siblings.run(Path(__file__).resolve().parents[1],args.plan,workers=args.workers)
        print_metrics("Same-take Sentinel-1 download opportunities",summary,
                      paths=[("Sibling catalogue evidence",acq.ordinary_path(dest))])
        return 0 if summary["incomplete_groups"]==0 else 1
    except (ValueError,OSError,KeyError,cdse.ServiceError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
