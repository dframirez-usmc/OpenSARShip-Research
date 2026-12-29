#!/usr/bin/env python3
"""Offline independent I/Q registration of native SLC chips to original SAFE."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import slc_registration, slc_batch


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--metadata",type=Path,required=True)
    select=p.add_mutually_exclusive_group()
    select.add_argument("--scene",help="Exact canonical SLC scene")
    select.add_argument("--pilot",action="store_true",help="Smallest nonempty canonical SLC scene by observation count")
    select.add_argument("--batch",action="store_true",help="All canonical SLC scenes, immutable scene checkpoints with resume")
    p.add_argument("--recompute",action="store_true",help="Recompute all scene checkpoints instead of replaying exact matches (batch only)")
    p.add_argument("--strategy",choices=("geographic","reported"),default="geographic",help="SAR-reported geographic inverse prior (default) or legacy pixel center prior")
    p.add_argument("--search-radius",type=int,default=64)
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    a=p.parse_args(argv)
    if a.recompute and not a.batch:p.error("--recompute requires --batch")
    try:
        if a.batch:
            path,s=slc_batch.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,strategy=a.strategy,radius=a.search_radius,reserve=a.min_free_bytes,recompute=a.recompute)
            print_metrics("Canonical SLC registration batch",s,paths=[("SLC registration batch index",acq.ordinary_path(path))])
            return 0 if s["scored_candidates"] and not s["checkpoint_review_scenes"] else 1
        path,s=slc_registration.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,scene=a.scene,pilot=a.pilot,
                                    radius=a.search_radius,strategy=a.strategy,reserve=a.min_free_bytes)
        print_metrics("Native SLC I/Q registration candidates",s,paths=[("SLC registration component",acq.ordinary_path(path))])
        return 0 if s["scored_candidates"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":
    raise SystemExit(main())
