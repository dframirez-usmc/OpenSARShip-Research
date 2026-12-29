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
    p.add_argument("--plan",type=Path,required=True,help="Existing exact canonical bulk plan")
    args=p.parse_args(argv)
    try:
        path,summary=metadata.run(Path(__file__).resolve().parents[1],args.plan)
        print_metrics("Native Sentinel-1 metadata evidence",summary,
                      paths=[("Source metadata component",acq.ordinary_path(path))])
        return 0 if summary["products_review"]==0 else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
