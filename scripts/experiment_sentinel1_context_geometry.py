#!/usr/bin/env python3
"""Offline controlled common-height Sentinel-1 supplemental correspondence experiment."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import context_geometry_experiment as exp


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    stage=p.add_mutually_exclusive_group(required=True)
    stage.add_argument("--terrain-reconciliation",type=Path,help="Create metadata-only common-height projection")
    stage.add_argument("--projection",type=Path,help="Score exact common-height projection against baseline")
    p.add_argument("--scene",help="Optional supplemental scene for image-context comparison")
    p.add_argument("--reserve-bytes",type=int,default=25_000_000_000)
    p.add_argument("--recompute",action="store_true")
    a=p.parse_args(argv);root=Path(__file__).resolve().parents[1]
    try:
        if a.terrain_reconciliation:
            if a.scene or a.recompute:p.error("Scene and recompute options apply to scoring only")
            path,s=exp.project(root,a.terrain_reconciliation)
        else:path,s=exp.score(root,a.projection,scene=a.scene,reserve=a.reserve_bytes,recompute=a.recompute)
        print_metrics("Sentinel-1 common-height context experiment",s,paths=[("Experiment component",acq.ordinary_path(path))])
        return 1 if s.get("checkpoint_review_scenes") else 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":
    raise SystemExit(main())
