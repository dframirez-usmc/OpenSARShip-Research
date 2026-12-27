#!/usr/bin/env python3
"""Build and independently replay a structural OSSDD VTOR component offline."""
import argparse
import json
from pathlib import Path

from opensarship.ossdd.vtor import run
from opensarship.split_exports import write_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True, help="Exact existing OSSDD catalog directory")
    parser.add_argument("--base-model", type=Path, help="Optional exact existing canonical/enhanced VTOR model")
    parser.add_argument("--verify-source", action="store_true", help="Also rehash pinned archive and every extracted source file")
    parser.add_argument("--output", type=Path, help="Local JSON receipt for validation")
    args = parser.parse_args(argv)
    result = run(Path(__file__).resolve().parents[1], args.catalog, base_model=args.base_model,
                 verify_source=args.verify_source)
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result["metrics"], indent=2, ensure_ascii=False), flush=True)
    print("\nVerified OSSDD VTOR component:\n\n" + result["local"]["component"] + "\n")
    if "model" in result["local"]:
        print("Composed VTOR model:\n\n" + result["local"]["model"] + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
