#!/usr/bin/env python3
"""Generate source-preserving vessel taxonomy labels after canonical validation."""
import argparse
from pathlib import Path
from opensarship import generate_vessel_taxonomy

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true',help='Prohibit archive downloads')
    parser.add_argument('--yes',action='store_true',help='Authorize necessary archive downloads')
    parser.add_argument('--sevenzip',help='Optional explicit 7-Zip executable path')
    args=parser.parse_args()
    path,summary=generate_vessel_taxonomy(Path(__file__).resolve().parents[1],offline=args.offline,assume_yes=args.yes,sevenzip=args.sevenzip)
    print(f"Observations: {summary['observations']:,}; image associations: {summary['images']:,}; product JSONs: {summary['products']:,}")
    for source in ('ais','marinetraffic'):
        print(source, 'completion provenance:', summary[source]['completion_provenance_counts'])
    print('Source disagreement diagnostics:', summary['source_disagreements'])
