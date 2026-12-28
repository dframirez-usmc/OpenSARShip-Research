#!/usr/bin/env python3
"""Read-only analytical OSSDD review of exact, previously verified artifacts."""
import argparse
from pathlib import Path

from opensarship.ossdd.review import build
from opensarship.split_exports import write_json
from opensarship.ossdd.console import print_metrics


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("component","geometry","association","metadata"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--max-overlays",type=int,default=24)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--json",action="store_true",help="Print metrics as JSON")
    args=parser.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.component,args.geometry,args.association,args.metadata,
                 max_overlays=args.max_overlays)
    if args.output:
        write_json(args.output,result)
    paths=[("Verified OSSDD analytical review",result["local"]["review"])]
    if "report" in result["local"]:
        paths.append(("Review Markdown",result["local"]["report"]))
    print_metrics("OSSDD analytical review",result["metrics"],json_output=args.json,paths=paths)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
