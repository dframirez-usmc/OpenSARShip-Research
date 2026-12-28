#!/usr/bin/env python3
"""Discover and bulk acquire the exact original OpenSARShip v1/v2 source products."""
import argparse
from pathlib import Path
import sys

from opensarship import acquisition as acq
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import bulk, cdse
from acquire_sentinel1 import receipt_output


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical-model",type=Path,help="Exact canonical-only VTOR model; auto-select only if unique")
    parser.add_argument("--plan",type=Path,help="Exact existing enhancements/sentinel1/bulk_plans/<identity>")
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--catalogue",action="store_true",help="Discover exact CDSE UUIDs and publish immutable metadata plan")
    modes.add_argument("--download",action="store_true",help="Acquire verified native ZIPs; discover first if plan omitted")
    modes.add_argument("--status",action="store_true",help="Read-only check of existing receipts/size (no archive rehash)")
    modes.add_argument("--offline",action="store_true",help="Fully rehash native ZIPs and audit all members; no network")
    parser.add_argument("--scope",choices=("all","GRD","SLC"),default="all")
    parser.add_argument("--authorize-download",action="store_true",help="Explicitly enable bulk imagery transfer")
    parser.add_argument("--max-download-bytes",type=int,help="Maximum application-level payload bytes for invocation")
    parser.add_argument("--min-free-bytes",type=int,default=bulk.MIN_FREE_BYTES,help="Preserve this free-space reserve")
    parser.add_argument("--prompt-auth",action="store_true",help="Hidden local credentials instead of local environment or OS vault")
    parser.add_argument("--restart-partial",action="store_true",help="Preserve abandoned partials and restart their transfers")
    parser.add_argument("--output",type=Path,help="New local JSON receipt under reports/validation or reports/sentinel1")
    args=parser.parse_args(argv)
    if args.plan and args.canonical_model:
        parser.error("Use exact --plan or --canonical-model, not both")
    if args.catalogue and args.plan:
        parser.error("Catalogue discovery requires canonical model, not an existing plan")
    if (args.offline or args.status) and not args.plan:
        parser.error("Status/offline require an exact --plan")
    if args.download:
        if not args.authorize_download or args.max_download_bytes is None or args.max_download_bytes<=0:
            parser.error("--download requires --authorize-download and positive --max-download-bytes")
    elif args.authorize_download or args.max_download_bytes is not None or args.prompt_auth or args.restart_partial:
        parser.error("Transfer options require --download")
    root=Path(__file__).resolve().parents[1]
    try:
        if not (args.catalogue or args.download or args.status or args.offline):
            if args.output:
                parser.error("Default roster preview is read-only")
            if args.plan:
                plan=bulk.open_plan(root,args.plan)
                print_metrics("Verified OpenSARShip source plan",bulk.summary(plan),
                              paths=[("Bulk plan",acq.ordinary_path(plan["path"]))])
            else:
                _, rows=bulk.roster(root,args.canonical_model)
                counts=dict(canonical_source_products=len(rows),grd_products=sum(r["product_type"]=="GRD" for r in rows),
                            slc_products=sum(r["product_type"]=="SLC" for r in rows))
                print_metrics("OpenSARShip canonical original source roster",counts)
                for row in rows:
                    print(row["scene_id"]+" | "+", ".join(row["datasets"]),flush=True)
            return 0
        if not args.plan:
            plan_path,plan=bulk.discover(root,args.canonical_model)
            print_metrics("OpenSARShip exact CDSE bulk plan",bulk.summary(plan),
                          paths=[("Bulk plan",acq.ordinary_path(plan_path))])
            for row,cat in zip(plan["rows"],plan["records"]):
                if cat["status"]!="eligible":
                    print(row["scene_id"]+" | "+cat["status"]+" | "+", ".join(cat["reasons"]),flush=True)
            if args.catalogue:
                if args.output:
                    receipt_output(root,args.output,dict(metrics=bulk.summary(plan),records=plan["records"],
                                                         local=dict(plan=acq.ordinary_path(plan_path))))
                return 0 if bulk.summary(plan)["blocked_products"]==0 else 1
        else:
            plan_path=args.plan
        result=bulk.run(root,plan_path,mode="download" if args.download else "offline" if args.offline else "status",
                        scope=args.scope,authorize_download=args.authorize_download,max_download_bytes=args.max_download_bytes,
                        min_free_bytes=args.min_free_bytes,prompt_auth=args.prompt_auth,restart_partial=args.restart_partial,
                        fresh=args.download and args.plan is None)
        if args.output:
            receipt_output(root,args.output,result)
        print_metrics("OpenSARShip original archive acquisition",result["metrics"],paths=[("Bulk plan",result["local"]["plan"])])
        for row in result["records"]:
            print(row["scene_id"]+" | "+row["status"],flush=True)
        good={"verified_archive","cached_receipt_not_rehashed","existing_pilot_verified"}
        return 0 if all(r["status"] in good for r in result["records"]) else 1
    except (ValueError, OSError, KeyError, cdse.ServiceError) as exc:
        print("ERROR: "+str(exc),file=sys.stderr,flush=True)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
