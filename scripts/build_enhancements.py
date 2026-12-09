#!/usr/bin/env python3
"""Build all supplementary products after setup_dataset.py succeeds."""
import argparse
from pathlib import Path
from opensarship import build_enhancements

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true',help='All current stages are offline; no source downloads')
    parser.add_argument('--orientation-only',action='store_true',help='Verify/build only orientation using existing taxonomy and reconstruction')
    args=parser.parse_args()
    if args.orientation_only:
        from opensarship.orientation_enhancements import build_orientation
        path,summary=build_orientation(Path(__file__).resolve().parents[1])
        print(path,summary)
        raise SystemExit(0)
    for name,(path,summary) in build_enhancements(Path(__file__).resolve().parents[1],offline=True).items():
        print(name, path)
        print(f"Observations: {summary['observations']:,}; images: {summary['images']:,}")
