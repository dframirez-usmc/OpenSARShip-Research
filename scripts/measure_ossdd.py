#!/usr/bin/env python3
"""Measure original OSSDD bounding-box geometry without promoting vessel labels."""
import argparse
import json
from pathlib import Path
from opensarship.ossdd.geometry import build
from opensarship.split_exports import write_json


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component",type=Path,required=True)
    parser.add_argument("--nominal-spacing-m",type=float,
                        help="Optional explicit square pixel spacing; nominal values only, never verified")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.component,nominal_spacing=args.nominal_spacing_m)
    if args.output:
        write_json(args.output,result)
    print(json.dumps(result["metrics"],indent=2),flush=True)
    print("\nVerified OSSDD geometry evidence:\n\n"+result["local"]["geometry"]+"\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
