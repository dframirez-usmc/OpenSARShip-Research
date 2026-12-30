#!/usr/bin/env python3
"""Offline same-take GRD/SLC image-context comparison, with scene checkpoint reuse."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import supplemental_verification as verification


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--projection",type=Path,required=True,help="Exact supplemental projection component")
    p.add_argument("--scene",help="Optional exact supplemental product name; full roster by default")
    p.add_argument("--reserve-bytes",type=int,default=25_000_000_000)
    p.add_argument("--recompute",action="store_true")
    a=p.parse_args(argv)
    if a.projection==Path("."):p.error("Supply exact projection directory")
    try:
        path,s=verification.run(Path(__file__).resolve().parents[1],a.projection,scene=a.scene,reserve=a.reserve_bytes,recompute=a.recompute)
        print_metrics("Supplemental independent image-context evidence",s,paths=[("Context comparison component",acq.ordinary_path(path))])
        return 0 if s["checkpoint_review_scenes"]==0 else 1
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
