#!/usr/bin/env python3
"""Independently register OSSDD native patch bands to verified original GRD scenes."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import ossdd_registration

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","metadata","ossdd-metadata","geolocation"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--scene",help="Exact canonical scene for a bounded pilot")
    p.add_argument("--strategy",choices=("centered","global","coarse"),default="centered",help="Measured native-center prior (default), wide ordinal scan, or scene-wide block-mean coarse-to-native search")
    p.add_argument("--center-radius",type=int,default=8,help="Bounded radius in source pixels around native chip-center prior")
    p.add_argument("--global-min-votes",type=int,choices=(1,2,3),default=3,help="Minimum exact ordinal anchors per global proposal (1 for diagnosis; full-patch criteria unchanged)")
    p.add_argument("--coarse-factor",type=int,choices=(4,8,16,32),default=16,help="Block factor for coarse strategy; full-patch criteria unchanged")
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    a=p.parse_args(argv)
    try:
        path,s=ossdd_registration.run(Path(__file__).resolve().parents[1],a.plan,a.metadata,a.ossdd_metadata,a.geolocation,scene=a.scene,reserve=a.min_free_bytes,strategy=a.strategy,center_radius=a.center_radius,global_min_votes=a.global_min_votes,coarse_factor=a.coarse_factor)
        print_metrics("Independent OSSDD original GRD registration",s,paths=[("OSSDD source registration component",acq.ordinary_path(path))])
        return 0 if s["scored_candidates"] else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
