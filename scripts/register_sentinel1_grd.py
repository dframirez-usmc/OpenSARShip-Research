#!/usr/bin/env python3
"""Offline independent native-GRD registration candidates, no label changes."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import registration


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--metadata",type=Path,required=True,help="Exact source metadata component")
    p.add_argument("--scene",help="Optional exact canonical GRD scene; default all")
    p.add_argument("--search-radius",type=int,default=64)
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    args=p.parse_args(argv)
    try:
        path,summary=registration.run(Path(__file__).resolve().parents[1],args.plan,args.metadata,
            scene=args.scene,radius=args.search_radius,reserve=args.min_free_bytes)
        print_metrics("Native GRD registration candidates",summary,
                      paths=[("Registration component",acq.ordinary_path(path))])
        if not summary["scored_candidates"]:
            print("ERROR: No pixel comparisons yielded a score; inspect source_groups.csv and registrations.csv.",file=sys.stderr)
            return 1
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
