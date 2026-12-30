#!/usr/bin/env python3
"""Plan or explicitly authorize independent same-take supplemental acquisition."""
import argparse
from pathlib import Path
import sys
from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import bulk, supplemental, cdse
from opensarship.sentinel1.planning import free_space

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,help="Exact canonical plan (preparation only)")
    p.add_argument("--siblings",type=Path)
    p.add_argument("--spatial-vtor",type=Path)
    p.add_argument("--supplemental-plan",type=Path,help="Exact separate supplemental plan")
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--download",action="store_true")
    mode.add_argument("--offline",action="store_true",help="Rehash retained archive and SAFE inventory")
    mode.add_argument("--status",action="store_true")
    p.add_argument("--scope",choices=("GRD","SLC","all"),default="all")
    p.add_argument("--authorize-download",action="store_true")
    p.add_argument("--max-download-bytes",type=int)
    p.add_argument("--min-free-bytes",type=int,default=25_000_000_000)
    p.add_argument("--prompt-auth",action="store_true")
    p.add_argument("--restart-partial",action="store_true")
    a=p.parse_args(argv)
    for name in ("plan","siblings","spatial_vtor","supplemental_plan"):
        if getattr(a,name)==Path("."):
            p.error("--"+name.replace("_","-")+" requires an explicit component directory (check your shell variable)")
    if a.download:
        if not a.supplemental_plan or not a.authorize_download or not a.max_download_bytes or a.max_download_bytes<=0:p.error("Download requires exact --supplemental-plan, --authorize-download and positive --max-download-bytes")
    elif a.authorize_download or a.max_download_bytes is not None or a.prompt_auth or a.restart_partial:p.error("Transfer options require --download")
    root=Path(__file__).resolve().parents[1]
    try:
        if a.supplemental_plan:
            if a.plan or a.siblings or a.spatial_vtor:p.error("Specify only the exact supplemental plan for replay")
            result=bulk.run(root,a.supplemental_plan,mode="download" if a.download else "offline" if a.offline else "status",scope=a.scope,
                authorize_download=a.authorize_download,max_download_bytes=a.max_download_bytes,min_free_bytes=a.min_free_bytes,prompt_auth=a.prompt_auth,
                restart_partial=a.restart_partial,supplemental=True)
            print_metrics("Separate supplemental archive acquisition",result["metrics"],paths=[("Supplemental plan",result["local"]["plan"])])
            for row in result["records"]:print(row["scene_id"]+" | "+row["status"],flush=True)
            return 0 if not a.download and not a.offline or result["metrics"]["remaining_selected_products"]==0 else 1
        if not (a.plan and a.siblings and a.spatial_vtor) or a.status or a.offline:p.error("Preparation requires --plan, --siblings and --spatial-vtor; status/offline require --supplemental-plan")
        path,plan=supplemental.prepare(root,a.plan,a.siblings,a.spatial_vtor)
        metrics=dict(supplemental.summary(plan),free_bytes=free_space(root),archive_payload_bytes=0)
        print_metrics("Offline supplemental acquisition plan",metrics,paths=[("Supplemental plan",acq.ordinary_path(path))])
        for r,c in zip(plan["rows"],plan["records"]):print(r["scene_id"]+" | "+c["record"]["id"]+" | "+format(c["record"]["content_length"],",")+" bytes",flush=True)
        return 0
    except (ValueError,OSError,KeyError,cdse.ServiceError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr);return 1

if __name__=="__main__":
    raise SystemExit(main())
