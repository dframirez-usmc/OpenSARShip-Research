#!/usr/bin/env python3
"""Build a separate, provisional Sentinel-1 spatial VTOR component offline."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import spatial_vtor

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","grd-geolocation","slc-batch","slc-recovery","ossdd-batch"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args(argv)
    try:
        path,s=spatial_vtor.run(Path(__file__).resolve().parents[1],a.plan,a.grd_geolocation,a.slc_batch,a.slc_recovery,a.ossdd_batch)
        print_metrics("Independent Sentinel-1 spatial VTOR evidence",s,paths=[("Spatial VTOR component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
