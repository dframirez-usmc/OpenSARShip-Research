#!/usr/bin/env python3
"""Build/reuse a frozen research split and export independent TRAIN/TEST Parquet files."""
import argparse
from pathlib import Path
from opensarship import experimental_split

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-version',default='v1',help='v1 = existing historical split; new named versions are isolated')
    parser.add_argument('--import-lock',type=Path,help='Explicit prior static_split_lock.json')
    parser.add_argument('--allow-new-split',action='store_true',help='Authorize a fresh solve only if no lock exists')
    parser.add_argument('--solver-time-limit-sec',type=float,help='New solves default to 1000 seconds')
    parser.add_argument('--no-export',action='store_true',help='Validate benchmark only; do not generate VQA input files')
    args=parser.parse_args()
    config,tables=experimental_split(Path(__file__).resolve().parents[1],import_lock=args.import_lock,
        split_version=args.split_version,allow_new_split=args.allow_new_split,
        solver_time_limit_sec=args.solver_time_limit_sec,export=not args.no_export)
    print('Frozen experimental split:',config.checkpoint(10).parent)
