#!/usr/bin/env python3
"""Prepare an offline, manifest-bound D39 visual review packet (no promotion)."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enhanced_review_packet as packet


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--localization",required=True,type=Path,help="Completed scored D39 localization component")
    p.add_argument("--all",action="store_true",help="Prepare every review unit instead of the diagnostic pilot")
    p.add_argument("--metadata-only",action="store_true",help="Prepare the review queue and population diagnostics without opening SAFE imagery")
    a=p.parse_args()
    try:
        path,s=packet.run(Path(__file__).resolve().parents[1],a.localization,all_units=a.all,metadata_only=a.metadata_only)
        print_metrics("D39 visual review packet",s,paths=[("Review packet",acq.ordinary_path(path)),("Open in browser",acq.ordinary_path(path/"index.html")),("Copy and complete",acq.ordinary_path(path/"review_decisions_template.csv"))])
        return 0
    except (ValueError,OSError,KeyError) as e:
        print("ERROR: "+str(e),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
