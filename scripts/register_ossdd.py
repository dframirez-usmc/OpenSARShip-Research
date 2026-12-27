#!/usr/bin/env python3
"""Search native OSSDD and canonical GRD pixels for reviewable registration evidence."""
import argparse
import json
from pathlib import Path

from opensarship.ossdd.association import build
from opensarship.split_exports import write_json


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--component", required=True, type=Path)
    p.add_argument("--base-model", required=True, type=Path)
    p.add_argument("--max-patches", type=int, help="Deterministic prefix/split pilot; omit for all patches")
    p.add_argument("--output", type=Path)
    args = p.parse_args(argv)
    if args.max_patches is not None and args.max_patches <= 0:
        p.error("--max-patches must be positive")
    result = build(Path(__file__).resolve().parents[1], args.component, args.base_model,
                   max_patches=args.max_patches)
    if args.output:
        write_json(args.output,result)
    print(json.dumps(result["metrics"],indent=2),flush=True)
    print("\nVerified OSSDD association candidates:\n\n"+result["local"]["association"]+"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
