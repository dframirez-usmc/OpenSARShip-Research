#!/usr/bin/env python3
"""Offline provisional chip-center projection into same-take supplemental Level-1 products."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import supplemental_projection


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--supplemental-plan",type=Path,required=True)
    p.add_argument("--metadata",type=Path,required=True)
    a=p.parse_args(argv)
    if Path(".") in (a.supplemental_plan,a.metadata):p.error("Supply explicit component directories (check shell variables)")
    try:
        path,summary=supplemental_projection.run(Path(__file__).resolve().parents[1],a.supplemental_plan,a.metadata)
        print_metrics("Supplemental same-take geographic correspondence",summary,paths=[("Supplemental projection component",acq.ordinary_path(path))])
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
