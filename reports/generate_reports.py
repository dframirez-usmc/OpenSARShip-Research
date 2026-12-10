#!/usr/bin/env python3
"""Generate local analytical reports; never solve a split or change annotations."""
import argparse
from pathlib import Path
from opensarship.diagnostic_cli import add_diagnostic_arguments, run_diagnostic

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split-version",help="Existing experimental split (default v1 when no other input is selected)")
    add_diagnostic_arguments(parser)
    args=parser.parse_args()
    if not args.diagnostic:parser.error("Specify --diagnostic")
    output=run_diagnostic(Path(__file__).resolve().parents[1],args,parser)
    if isinstance(output,dict):
        print(f"Completed {len(output)} analytical reports.",flush=True)
        for name,path in output.items():
            print(f"{name}:\n\n{path.resolve()}\n",flush=True)
    else:
        print(f"Report directory:\n\n{Path(output).resolve()}\n",flush=True)
