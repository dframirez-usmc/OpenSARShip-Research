#!/usr/bin/env python3
"""Review AIS motion under historical wind/current context, offline and diagnostic only."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import environment_motion_review as motion


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus",required=True,type=Path)
    a=p.parse_args()
    try:
        path,s=motion.run(Path(__file__).resolve().parents[1],a.corpus)
        print_metrics("Environmental vessel motion diagnostics",s,paths=[("Motion review component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as e:
        print("ERROR: "+str(e),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
