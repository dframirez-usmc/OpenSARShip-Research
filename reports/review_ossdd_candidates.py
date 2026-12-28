#!/usr/bin/env python3
"""Audit native rotated masks and build an isolated review-only VQA inventory."""
import argparse
from pathlib import Path

from opensarship.ossdd.candidates import build
from opensarship.ossdd.console import print_metrics
from opensarship.split_exports import write_json


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--review",type=Path,required=True,help="Exact existing OSSDD analytical review")
    p.add_argument("--output",type=Path,help="Local machine-readable receipt")
    p.add_argument("--json",action="store_true",help="Print metrics as JSON instead of formatted counts")
    args=p.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.review)
    if args.output:
        write_json(args.output,result)
    print_metrics("OSSDD mask and VQA candidate review",result["metrics"],json_output=args.json,
                  paths=[("Verified candidate review",result["local"]["candidates"]),("Review Markdown",result["local"]["report"])])
    return 0


if __name__=="__main__":
    raise SystemExit(main())
