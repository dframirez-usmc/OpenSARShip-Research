#!/usr/bin/env python3
"""Plan and recover unresolved native SLC registration using common-height priors."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import native_common_height_recovery as rec


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    stage=p.add_mutually_exclusive_group(required=True)
    stage.add_argument("--comparison",type=Path,help="Plan-only from exact full common-height context comparison")
    stage.add_argument("--plan",type=Path,help="Recover from immutable metadata-only plan")
    p.add_argument("--reserve-bytes",type=int,default=25_000_000_000)
    p.add_argument("--recompute",action="store_true")
    a=p.parse_args(argv);root=Path(__file__).resolve().parents[1]
    try:
        if a.comparison:
            if a.recompute:p.error("--recompute applies to scoring only")
            path,s=rec.plan(root,a.comparison)
        else:path,s=rec.score(root,a.plan,reserve=a.reserve_bytes,recompute=a.recompute)
        print_metrics("Native SLC common-height recovery",s,paths=[("Recovery component",acq.ordinary_path(path))])
        return 1 if s.get("checkpoint_review_scenes") else 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
