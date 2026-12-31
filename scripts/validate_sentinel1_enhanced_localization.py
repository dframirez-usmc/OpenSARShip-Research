#!/usr/bin/env python3
"""Project raw D39 localization footprints; optionally score original imagery."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enhanced_localization as loc


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--validation-plan",required=True,type=Path)
    p.add_argument("--score",action="store_true",help="Read verified original SAFE measurements and compare local image controls")
    a=p.parse_args()
    try:
        path,s=loc.run(Path(__file__).resolve().parents[1],a.validation_plan,scored=a.score)
        print_metrics("Enhanced vessel-localized evidence",s,paths=[("Localization component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as e:
        print("ERROR: "+str(e),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
