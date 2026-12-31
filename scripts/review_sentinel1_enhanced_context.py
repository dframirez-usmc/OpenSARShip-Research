#!/usr/bin/env python3
"""Audit same-take dual-band and tri-source evidence for future D39 promotion."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enhanced_context_review as review


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--comparison",required=True,type=Path)
    a=p.parse_args(argv)
    try:
        path,s=review.run(Path(__file__).resolve().parents[1],a.comparison)
        print_metrics("Sentinel-1 Enhanced context review",s,paths=[("Enhanced review component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
