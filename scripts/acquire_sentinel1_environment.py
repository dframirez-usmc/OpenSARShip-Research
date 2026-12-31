#!/usr/bin/env python3
"""Preview, resume or assemble the complete historical environmental plan."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import environment_corpus as corpus


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",required=True,type=Path)
    p.add_argument("--provider",choices=("era5","globcurrent","both"),default="both")
    p.add_argument("--dataset-version",help="Exact GlobCurrent edition (required when selected)")
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--download",action="store_true")
    modes.add_argument("--assemble",action="store_true",help="Verified offline assembly; all subset receipts required")
    a=p.parse_args()
    try:
        path,s=corpus.run(Path(__file__).resolve().parents[1],a.plan,provider=a.provider,version=a.dataset_version,
            mode="download" if a.download else "assemble" if a.assemble else "preview")
        print_metrics("Historical environmental corpus",s,paths=[("Environmental corpus component",acq.ordinary_path(path))] if path else [])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
