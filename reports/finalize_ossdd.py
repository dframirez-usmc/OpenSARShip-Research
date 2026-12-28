#!/usr/bin/env python3
"""Finalize offline OSSDD sensitivity, context and scene acquisition planning."""
import argparse
from pathlib import Path

from opensarship.ossdd.final_review import build
from opensarship.ossdd.console import print_metrics
from opensarship.split_exports import write_json


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidates",type=Path,required=True,help="Exact existing OSSDD candidate report")
    p.add_argument("--output",type=Path,help="Local machine-readable receipt")
    p.add_argument("--json",action="store_true",help="Print metrics as JSON instead of formatted counts")
    args=p.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.candidates)
    if args.output:
        write_json(args.output,result)
    print_metrics("OSSDD final research diagnostics",result["metrics"],json_output=args.json,
                  paths=[("Verified final review",result["local"]["final"]),("Review Markdown",result["local"]["report"]),("Offset sensitivity CSV",result["local"]["offsets"]),("Scene plan CSV",result["local"]["scene_plan"])])
    return 0


if __name__=="__main__":
    raise SystemExit(main())
