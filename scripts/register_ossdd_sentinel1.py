#!/usr/bin/env python3
"""Independently register OSSDD native patch bands to verified original GRD scenes."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import ossdd_registration, ossdd_batch

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","metadata","ossdd-metadata","geolocation"):
        p.add_argument("--"+name,type=Path,required=True)
    scope=p.add_mutually_exclusive_group()
    scope.add_argument("--scene",help="Exact canonical scene for a bounded pilot")
    scope.add_argument("--batch",action="store_true",help="Resume all linked canonical GRD scenes using immutable checkpoints")
    p.add_argument("--recompute",action="store_true",help="Ignore existing scene checkpoints (batch only)")
    p.add_argument("--strategy",choices=("centered","global","coarse","adaptive"),default=None,help="Measured native-center prior (default), wide ordinal scan, eight-orientation coarse search, or transpose-first exact search with coarse fallback (batch default)")
    p.add_argument("--center-radius",type=int,default=8,help="Bounded radius in source pixels around native chip-center prior")
    p.add_argument("--global-min-votes",type=int,choices=(1,2,3),default=3,help="Minimum exact ordinal anchors per global proposal (1 for diagnosis; full-patch criteria unchanged)")
    p.add_argument("--coarse-factor",type=int,choices=(4,8,16,32),default=16,help="Block factor for coarse strategy; full-patch criteria unchanged")
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    a=p.parse_args(argv)
    try:
        strategy=a.strategy or ("adaptive" if a.batch else "centered")
        if a.recompute and not a.batch:p.error("--recompute requires --batch")
        if a.batch:
            if a.center_radius!=8 or a.global_min_votes!=3:p.error("Batch uses only coarse/adaptive settings")
            path,s=ossdd_batch.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,a.ossdd_metadata,a.geolocation,strategy=strategy,coarse_factor=a.coarse_factor,reserve=a.min_free_bytes,recompute=a.recompute)
            print_metrics("Resumable OSSDD original GRD registration",s,paths=[("OSSDD registration batch component",acq.ordinary_path(path))])
            return 0 if s["checkpoint_review_scenes"]==0 and s["scored_candidates"] else 1
        path,s=ossdd_registration.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,a.ossdd_metadata,a.geolocation,scene=a.scene,reserve=a.min_free_bytes,strategy=strategy,center_radius=a.center_radius,global_min_votes=a.global_min_votes,coarse_factor=a.coarse_factor)
        print_metrics("Independent OSSDD original GRD registration",s,paths=[("OSSDD source registration component",acq.ordinary_path(path))])
        return 0 if s["scored_candidates"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
