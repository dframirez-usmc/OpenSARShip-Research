#!/usr/bin/env python3
"""Prepare and validate the one supported OpenSARShip corpus."""
from pathlib import Path
import argparse
from opensarship.preparation import prepare_dataset

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--yes',action='store_true',help='Explicitly authorize missing/corrupt archive downloads')
    parser.add_argument('--offline',action='store_true',help='Refuse any network downloads')
    parser.add_argument('--canonical-only',action='store_true',help='Verify exact existing golden dataset and rebuild ETL only; no archives, source repair or migration')
    parser.add_argument('--sevenzip',help='Optional explicit 7-Zip executable path')
    args=parser.parse_args()
    prepare_dataset(Path(__file__).resolve().parents[1],assume_yes=args.yes,offline=args.offline,sevenzip=args.sevenzip,canonical_only=args.canonical_only)
