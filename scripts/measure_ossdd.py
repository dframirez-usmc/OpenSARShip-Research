#!/usr/bin/env python3
"""Measure original OSSDD bounding-box geometry without promoting vessel labels."""
import argparse
from pathlib import Path
from opensarship.ossdd.geometry import build
from opensarship.split_exports import write_json
from opensarship.ossdd.console import print_metrics


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component",type=Path,required=True)
    parser.add_argument("--nominal-spacing-m",type=float,
                        help="Optional explicit square pixel spacing; nominal values only, never verified")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--json",action="store_true",help="Print metrics as JSON")
    args=parser.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.component,nominal_spacing=args.nominal_spacing_m)
    if args.output:
        write_json(args.output,result)
    paths=[("Verified OSSDD geometry evidence",result["local"]["geometry"])]
    print_metrics("OSSDD native annotation geometry",result["metrics"],json_output=args.json,paths=paths)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
