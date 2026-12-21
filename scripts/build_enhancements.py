#!/usr/bin/env python3
"""Build the enhanced VTOR model on top of the canonical catalog; optional legacy diagnostics."""
import argparse
from pathlib import Path
from opensarship import build_enhancements

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true',help='All current stages are offline; no source downloads')
    parser.add_argument('--orientation-only',action='store_true',help='Verify/build only orientation using existing taxonomy and reconstruction')
    parser.add_argument('--ground-plane',action='store_true',help='Opt-in candidate SLC imagery and quality review; no VQA label changes')
    parser.add_argument('--directional-recovery',action='store_true',help='Opt-in independent directional recovery and matched-product review')
    parser.add_argument('--enhancement-version',default='unsplit_v1')
    args=parser.parse_args()
    if args.orientation_only and (args.ground_plane or args.directional_recovery):parser.error('Choose orientation-only or imagery/recovery stages, not both')
    if args.orientation_only:
        from opensarship.orientation_enhancements import build_orientation
        path,summary=build_orientation(Path(__file__).resolve().parents[1])
        print(path,summary)
        raise SystemExit(0)
    if not (args.ground_plane or args.directional_recovery):
        from opensarship.dataset_model import run
        result=run(Path(__file__).resolve().parents[1],mode="enhanced",catalog_only=True,
                   enhancement_version=args.enhancement_version)
        print(result["local"]["model"])
        raise SystemExit(0)
    # Explicit historical diagnostics; not the v0.20 dataset pipeline.
    for name,(path,summary) in build_enhancements(Path(__file__).resolve().parents[1],offline=True,ground_plane=args.ground_plane,directional_recovery=args.directional_recovery,enhancement_version=args.enhancement_version).items():
        print(name, path)
        if 'observations' in summary and 'images' in summary:print(f"Observations: {summary['observations']:,}; images: {summary['images']:,}")
        else:print(summary)
