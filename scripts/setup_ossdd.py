#!/usr/bin/env python3
"""Acquire the pinned OSSDD archive and build a verified, standalone source catalog."""
import argparse
import json
from pathlib import Path

from opensarship.ossdd import setup
from opensarship.ossdd.catalog import check_annotations
from opensarship.ossdd.acquisition import HubAccessError, check_access, plan, token_for_download
from opensarship.split_exports import write_json
from opensarship.ossdd.console import print_metrics


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only local plan; no network, token lookup or writes")
    mode.add_argument("--offline", action="store_true", help="Verify and ingest the local official ZIP; never contact Hugging Face")
    mode.add_argument("--check-auth", action="store_true", help="Check authentication and pinned archive access without downloading")
    mode.add_argument("--check-annotations", action="store_true", help="Read-only local ZIP annotation check; no network or full source hash scan")
    parser.add_argument("--yes", action="store_true", help="Explicitly authorize the large download")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--prompt-token", action="store_true", help="Hidden token input (blank = anonymous)")
    auth.add_argument("--anonymous", action="store_true", help="Do not use any saved or environment credential")
    parser.add_argument("--output", type=Path, help="Local JSON receipt for validation")
    parser.add_argument("--json",action="store_true",help="Print metrics as JSON")
    args = parser.parse_args(argv)
    if args.offline and args.prompt_token:
        parser.error("--offline cannot prompt for a token")
    if args.check_annotations and (args.prompt_token or args.anonymous or args.yes or args.output):
        parser.error("--check-annotations is read-only and does not accept credentials, transfer approval or receipt output")
    if args.check_auth and args.output:
        parser.error("--check-auth does not create a validation receipt")
    root = Path(__file__).resolve().parents[1]
    try:
        if args.check_annotations:
            report = check_annotations(root)
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0 if report["status"] in ("PASSED", "PASSED_WITH_WARNINGS") else 1
        if args.check_auth:
            credential = token_for_download(anonymous=args.anonymous, prompt=args.prompt_token)
            check_access(credential)
            print("Access check complete. No dataset files downloaded.")
            return 0
        result = plan(root) if args.dry_run else setup(root, offline=args.offline,
                        assume_yes=args.yes, anonymous=args.anonymous, prompt_token=args.prompt_token)
    except HubAccessError as exc:
        import sys
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1
    if args.output and not args.dry_run:
        write_json(args.output, result)
    if args.dry_run:
        print(json.dumps(result,indent=2,ensure_ascii=False))
    else:
        print_metrics("OSSDD source catalog",result["metrics"],json_output=args.json,
                      paths=[("Verified OSSDD catalog",result["local"]["catalog"])])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
