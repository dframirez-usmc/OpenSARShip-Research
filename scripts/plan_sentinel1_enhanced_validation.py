#!/usr/bin/env python3
"""Build a deduplicated D39 review queue; never promote automatically."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enhanced_validation_plan as validation


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhanced-review",required=True,type=Path)
    a=p.parse_args()
    try:
        path,s=validation.run(Path(__file__).resolve().parents[1],a.enhanced_review)
        print_metrics("Enhanced localization validation plan",s,paths=[("Validation plan component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as e:
        print("ERROR: "+str(e),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
