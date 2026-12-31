#!/usr/bin/env python3
"""Review exact v0.22 inputs and optionally query additional product catalogue metadata."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enrichment_inventory as inv


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release-review",type=Path,required=True)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--lookup",action="store_true",help="Explicit public metadata-only catalogue discovery")
    modes.add_argument("--replay",type=Path,help="Offline verify/reproduce existing inventory tables")
    p.add_argument("--workers",type=int,default=4)
    a=p.parse_args(argv)
    if a.release_review==Path(".") or a.replay==Path("."):p.error("Supply exact component directory")
    try:
        path,s=inv.run(Path(__file__).resolve().parents[1],a.release_review,mode="lookup" if a.lookup else "replay" if a.replay else "preview",replay=a.replay,workers=a.workers)
        print_metrics("Sentinel-1 additional product inventory",s,paths=[("Inventory component",acq.ordinary_path(path))] if path else [])
        return 1 if s.get("incomplete_queries",0) else 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
