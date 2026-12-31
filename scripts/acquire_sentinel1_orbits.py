#!/usr/bin/env python3
"""Acquire verified POEORB nominations independently of retained Sentinel-1 imagery."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import precise_orbits as orbit, cdse, credentials


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory",type=Path,required=True)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--download",action="store_true")
    modes.add_argument("--offline",action="store_true")
    p.add_argument("--max-download-bytes",type=int)
    p.add_argument("--prompt-auth",action="store_true")
    p.add_argument("--restart-partial",action="store_true")
    a=p.parse_args()
    if a.download:
        if a.max_download_bytes is None or not 0<a.max_download_bytes<=orbit.MAX_STANDING_BUDGET:
            p.error("--download requires positive --max-download-bytes at most 100 GB")
    elif a.max_download_bytes is not None or a.prompt_auth or a.restart_partial:p.error("Transfer flags require --download")
    try:
        mode="download" if a.download else "offline" if a.offline else "preview"
        path,s=orbit.run(Path(__file__).resolve().parents[1],a.inventory,mode=mode,max_download_bytes=a.max_download_bytes,
                         prompt_auth=a.prompt_auth,restart_partial=a.restart_partial)
        print_metrics("Sentinel-1 precise orbit evidence",s,paths=[("Orbit component",acq.ordinary_path(path))] if path else [])
        return int(path is not None and s.get("source_coverage",{}).get("nominal_bracketed",0)!=s["source_products"])
    except (ValueError,OSError,KeyError,cdse.ServiceError,credentials.CredentialError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":raise SystemExit(main())
