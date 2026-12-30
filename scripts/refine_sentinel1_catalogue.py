#!/usr/bin/env python3
"""Refine incomplete Sentinel-1 data-take catalogue scopes; metadata only."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enrichment_discovery as discovery

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory",type=Path,required=True)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--lookup",action="store_true")
    modes.add_argument("--replay",type=Path)
    p.add_argument("--workers",type=int,default=4)
    a=p.parse_args()
    try:
        path,s=discovery.run(Path(__file__).resolve().parents[1],a.inventory,lookup=a.lookup,replay=a.replay,workers=a.workers)
        print_metrics("Sentinel-1 independent family discovery",s,paths=[("Family inventory",acq.ordinary_path(path))] if path else [])
        return int(bool(s.get("incomplete_queries")))
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1

if __name__=="__main__":raise SystemExit(main())
