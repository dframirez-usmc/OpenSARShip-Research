#!/usr/bin/env python3
"""Search native OSSDD and canonical GRD pixels for reviewable registration evidence."""
import argparse
from pathlib import Path

from opensarship.ossdd.association import build
from opensarship.split_exports import write_json
from opensarship.ossdd.console import print_metrics


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--component", required=True, type=Path)
    p.add_argument("--base-model", required=True, type=Path)
    p.add_argument("--max-patches", type=int, help="Deterministic prefix/split pilot; omit for all patches")
    p.add_argument("--output", type=Path)
    p.add_argument("--json",action="store_true",help="Print metrics as JSON")
    args = p.parse_args(argv)
    if args.max_patches is not None and args.max_patches <= 0:
        p.error("--max-patches must be positive")
    result = build(Path(__file__).resolve().parents[1], args.component, args.base_model,
                   max_patches=args.max_patches)
    if args.output:
        write_json(args.output,result)
    paths=[("Verified OSSDD association candidates",result["local"]["association"])]
    print_metrics("OSSDD registration candidates",result["metrics"],json_output=args.json,paths=paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
