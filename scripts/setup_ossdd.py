#!/usr/bin/env python3
"""Acquire the pinned OSSDD archive and build a verified, standalone source catalog."""
import argparse
import json
from pathlib import Path

from opensarship.ossdd import setup
from opensarship.ossdd.acquisition import plan
from opensarship.split_exports import write_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Read-only local plan; no network, token lookup or writes")
    parser.add_argument("--offline", action="store_true", help="Verify and ingest the local official ZIP; never contact Hugging Face")
    parser.add_argument("--yes", action="store_true", help="Explicitly authorize the large download")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--prompt-token", action="store_true", help="Hidden token input (blank = anonymous)")
    auth.add_argument("--anonymous", action="store_true", help="Do not use any saved or environment credential")
    parser.add_argument("--output", type=Path, help="Local JSON receipt for validation")
    args = parser.parse_args(argv)
    if args.offline and args.prompt_token:
        parser.error("--offline cannot prompt for a token")
    root = Path(__file__).resolve().parents[1]
    result = plan(root) if args.dry_run else setup(root, offline=args.offline,
                    assume_yes=args.yes, anonymous=args.anonymous, prompt_token=args.prompt_token)
    if args.output and not args.dry_run:
        write_json(args.output, result)
    print(json.dumps(result.get("metrics", result), indent=2, ensure_ascii=False))
    if not args.dry_run:
        print("\nVerified OSSDD catalog:\n\n" + result["local"]["catalog"] + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
