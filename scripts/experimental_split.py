#!/usr/bin/env python3
"""Build/reuse the frozen research split without modifying source data."""
import argparse
from pathlib import Path
from opensarship import experimental_split

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--import-lock',type=Path,help='Explicit prior static_split_lock.json when historical memberships differ')
    args=parser.parse_args()
    config,tables=experimental_split(Path(__file__).resolve().parents[1],import_lock=args.import_lock)
    print('Frozen benchmark:', config.output_root/'benchmark')
