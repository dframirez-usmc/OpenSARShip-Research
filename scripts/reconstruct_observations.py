#!/usr/bin/env python3
"""Build the supplementary observation graph and static metadata evidence."""
import argparse
from pathlib import Path
from opensarship import generate_observation_reconstruction

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--offline',action='store_true',help='Prohibit archive downloads')
    p.add_argument('--yes',action='store_true',help='Authorize necessary archive downloads')
    p.add_argument('--sevenzip',help='Optional explicit 7-Zip executable path')
    a=p.parse_args()
    path,summary=generate_observation_reconstruction(Path(__file__).resolve().parents[1],offline=a.offline,assume_yes=a.yes,sevenzip=a.sevenzip)
    print(f"Observations: {summary['observations']:,}; images: {summary['images']:,}; products: {summary['products']:,}")
    print('Review cohorts:',summary['cohorts'])
    print('Static metadata recovery:',summary['static_attribute_provenance'])
    print('Output:',path)
