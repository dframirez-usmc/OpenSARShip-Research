#!/usr/bin/env python3
"""Generate local analytical reports; never solve a split or change annotations."""
import argparse
from pathlib import Path
from opensarship.diagnostic_cli import add_diagnostic_arguments, run_diagnostic

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split-version",default="v1")
    add_diagnostic_arguments(parser)
    args=parser.parse_args()
    if not args.diagnostic:parser.error("Specify --diagnostic")
    output=run_diagnostic(Path(__file__).resolve().parents[1],args,parser)
    print(f"Report directory:\n\n{Path(output).resolve()}\n",flush=True)
