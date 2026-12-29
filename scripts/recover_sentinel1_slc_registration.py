#!/usr/bin/env python3
"""Recover unresolved SLC registrations from independent burst-offset evidence."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import slc_recovery

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","metadata","batch"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--search-radius",type=int,default=4)
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    p.add_argument("--plan-only",action="store_true",help="Generate independent priors without opening source TIFFs")
    a=p.parse_args(argv)
    try:
        path,s=slc_recovery.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,a.batch,radius=a.search_radius,reserve=a.min_free_bytes,plan_only=a.plan_only)
        print_metrics("Independent SLC burst-offset recovery",s,paths=[("SLC recovery component",acq.ordinary_path(path))])
        return 1 if s.get("raster_recovery_source_or_chip_review",0) else 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
