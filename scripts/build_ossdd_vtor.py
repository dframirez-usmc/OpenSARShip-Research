#!/usr/bin/env python3
"""Build and independently replay a structural OSSDD VTOR component offline."""
import argparse
from pathlib import Path

from opensarship.ossdd.vtor import run
from opensarship.split_exports import write_json
from opensarship.ossdd.console import print_metrics


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True, help="Exact existing OSSDD catalog directory")
    parser.add_argument("--base-model", type=Path, help="Optional exact existing canonical/enhanced VTOR model")
    parser.add_argument("--verify-source", action="store_true", help="Also rehash pinned archive and every extracted source file")
    parser.add_argument("--output", type=Path, help="Local JSON receipt for validation")
    parser.add_argument("--json",action="store_true",help="Print metrics as JSON")
    args = parser.parse_args(argv)
    result = run(Path(__file__).resolve().parents[1], args.catalog, base_model=args.base_model,
                 verify_source=args.verify_source)
    if args.output:
        write_json(args.output, result)
    paths=[("Verified OSSDD VTOR component",result["local"]["component"])]
    if "model" in result["local"]:
        paths.append(("Composed VTOR model",result["local"]["model"]))
    print_metrics("OSSDD VTOR structural evidence",result["metrics"],json_output=args.json,paths=paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
