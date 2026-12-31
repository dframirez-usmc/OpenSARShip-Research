#!/usr/bin/env python3
"""Review native polarization tie-grid and optional precise-orbit trajectory discrepancy."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import enrichment_geometry as geometry

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory",type=Path,required=True)
    p.add_argument("--orbits",type=Path,help="Exact independently verified orbit component; omit for offline tie-grid review only")
    a=p.parse_args()
    try:
        path,s=geometry.run(Path(__file__).resolve().parents[1],a.inventory,orbit_path=a.orbits)
        print_metrics("Sentinel-1 independent geometry review",s,paths=[("Geometry component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":raise SystemExit(main())
