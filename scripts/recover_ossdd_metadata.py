#!/usr/bin/env python3
"""Recover satellite and GeoTIFF metadata candidates; no full scene download."""
import argparse
import json
from pathlib import Path

from opensarship.ossdd.metadata import build
from opensarship.split_exports import write_json


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component",type=Path,required=True)
    parser.add_argument("--base-model",type=Path,required=True)
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--lookup-cdse",action="store_true",help="Explicit public exact-name metadata-only network queries")
    group.add_argument("--cdse-snapshot",type=Path,help="Replay an exact previous local CDSE snapshot offline")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args(argv)
    result=build(Path(__file__).resolve().parents[1],args.component,args.base_model,
                 cdse_snapshot=args.cdse_snapshot,lookup_cdse=args.lookup_cdse)
    if args.output:
        write_json(args.output,result)
    print(json.dumps(result["metrics"],indent=2),flush=True)
    print("\nVerified OSSDD metadata evidence:\n\n"+result["local"]["metadata"]+"\n")
    if "cdse_snapshot" in result["local"]:
        print("Verified CDSE metadata snapshot:\n\n"+result["local"]["cdse_snapshot"]+"\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
