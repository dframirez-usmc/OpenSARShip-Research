#!/usr/bin/env python3
"""Plan historical wind/current subsets and discover nearby Sentinel-1 OCN."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import environment_context as env


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory",type=Path,required=True)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--lookup-ocn",action="store_true")
    mode.add_argument("--replay-ocn",type=Path)
    p.add_argument("--workers",type=int,default=4)
    a=p.parse_args();root=Path(__file__).resolve().parents[1]
    try:
        if a.lookup_ocn or a.replay_ocn:
            path,s=env.discover_ocn(root,a.inventory,lookup=a.lookup_ocn,replay=a.replay_ocn,workers=a.workers)
            title="Nearby Sentinel-1 OCN inventory"
        else:
            path,s=env.plan(root,a.inventory);title="Historical wind/current request plan"
        print_metrics(title,s,paths=[("Environment component",acq.ordinary_path(path))])
        return int(bool(s.get("incomplete_queries")))
    except (ValueError,OSError,KeyError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
