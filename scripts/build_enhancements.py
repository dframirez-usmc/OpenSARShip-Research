#!/usr/bin/env python3
"""Build all supplementary products after setup_dataset.py succeeds."""
import argparse
from pathlib import Path
from opensarship import build_enhancements

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true',help='All current stages are offline; no source downloads')
    args=parser.parse_args()
    for name,(path,summary) in build_enhancements(Path(__file__).resolve().parents[1],offline=True).items():
        print(name, path)
        print(f"Observations: {summary['observations']:,}; images: {summary['images']:,}")
