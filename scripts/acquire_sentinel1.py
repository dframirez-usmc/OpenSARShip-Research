#!/usr/bin/env python3
"""Plan, check, explicitly acquire or independently verify the approved GRD pilot."""
import argparse
import json
from pathlib import Path
import sys
import zipfile

from opensarship import acquisition as acq
from opensarship.ossdd.acquisition import directory
from opensarship.ossdd.console import print_metrics
from opensarship.sentinel1 import access, acquisition, cdse, credentials, planning


def receipt_output(root, path, result):
    root = acq.filesystem_root(root)
    path = acq.filesystem_path(root/Path(path))
    relative = path.relative_to(root)
    if (len(relative.parts) < 3 or relative.parts[:2] not in
            (("reports","validation"),("reports","sentinel1")) or path.suffix != ".json"):
        raise ValueError("Receipt output must be a new JSON file under reports/validation or reports/sentinel1")
    parent = directory(root, *relative.parts[:-1], create=True)
    with (parent/path.name).open("x", encoding="utf-8") as out:
        json.dump(result,out,indent=2,ensure_ascii=False,allow_nan=False)
        out.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene-plan", type=Path, help="Exact manifest-bound v0.21 final scene_plan.csv")
    parser.add_argument("--selection", choices=("first","pilot"), default="first",
                        help="First approved scene (default) or all three, in approved order")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="Default: offline read-only preview")
    modes.add_argument("--catalogue", action="store_true", help="Explicit public metadata-only exact-name lookup")
    modes.add_argument("--probe-access", action="store_true", help="Fetch only exact SAFE manifest XML (2 MiB cap per scene); no imagery or full archives")
    modes.add_argument("--save-auth", action="store_true", help="Verify and save password-only CDSE credentials in the local OS vault")
    modes.add_argument("--forget-auth", action="store_true", help="Remove the saved CDSE account from the local OS vault")
    modes.add_argument("--check-auth", action="store_true", help="Check CDSE authentication only; no imagery")
    modes.add_argument("--download", action="store_true", help="Explicit acquisition; also requires separate authorization and byte budget")
    modes.add_argument("--offline", action="store_true", help="Rehash and validate complete published acquisition; no network or credentials")
    parser.add_argument("--authorize-download", action="store_true", help="Explicitly consent to the selected large transfer")
    parser.add_argument("--max-download-bytes", type=int, help="Required positive payload byte budget for this invocation")
    parser.add_argument("--prompt-auth", action="store_true", help="Hidden interactive credentials instead of local environment or OS vault")
    parser.add_argument("--restart-partial", action="store_true", help="Preserve prior staged bytes in an abandoned directory and start over")
    parser.add_argument("--output", type=Path, help="New local JSON receipt under reports/validation or reports/sentinel1")
    parser.add_argument("--json", action="store_true", help="Print aggregate machine-readable metrics")
    args = parser.parse_args(argv)
    if args.download:
        if not args.authorize_download or args.max_download_bytes is None or args.max_download_bytes <= 0:
            parser.error("--download requires --authorize-download and positive --max-download-bytes")
    elif args.authorize_download or args.max_download_bytes is not None or args.restart_partial:
        parser.error("Transfer authorization, budget and restart require --download")
    if args.prompt_auth and not (args.download or args.check_auth or args.probe_access):
        parser.error("--prompt-auth requires --download, --check-auth or --probe-access")
    if args.check_auth or args.save_auth or args.forget_auth:
        if args.output or args.scene_plan:
            parser.error("Authentication commands do not accept a scene plan or receipt")
    elif args.scene_plan is None:
        parser.error("Specify an exact --scene-plan")
    preview = not (args.catalogue or args.download or args.offline or args.check_auth or args.probe_access or args.save_auth or args.forget_auth)
    if preview and args.output:
        parser.error("Dry-run is read-only; no receipt writes")
    root = Path(__file__).resolve().parents[1]
    try:
        if args.save_auth:
            cdse.save_auth()
            print("CDSE authentication: PASSED; credentials saved to the local OS vault",flush=True)
            return 0
        if args.forget_auth:
            removed = credentials.forget()
            print("Saved CDSE credentials removed" if removed else "No saved CDSE credentials",flush=True)
            return 0
        if args.check_auth:
            tokens = cdse.Tokens(prompt=args.prompt_auth)
            tokens.get()
            if not tokens.service_token_issued:
                print("CDSE authentication: NOT VERIFIED (loaded supplied access token locally; use --prompt-auth to test service issuance)",flush=True)
                return 1
            print("CDSE authentication: PASSED (service issued token; no product access or download tested)",flush=True)
            return 0
        if preview:
            plan = planning.preview(root, args.scene_plan, args.selection)
            print_metrics("Sentinel-1 acquisition plan",
                          {k:v for k,v in plan.items() if k not in ("products","parent")},
                          json_output=args.json)
            for p in plan["products"]:
                print(f"{p['scene_id']}\nUUID: {p['uuid']} | catalogue estimate: {p['snapshot_bytes']:,} bytes"
                      f" | candidate links: {p['candidate_patches']:,}\n\n{p['archive']}\n",flush=True)
            return 0
        if args.probe_access:
            result = access.run(root,args.scene_plan,selection=args.selection,prompt_auth=args.prompt_auth)
            if args.output:
                receipt_output(root,args.output,result)
            print_metrics("Sentinel-1 metadata-only access probe", result["metrics"],json_output=args.json,
                          paths=[("Access probe",result["local"]["access_probe"]),("Catalogue",result["local"]["catalogue"])])
            for r in result["records"]:
                code = f" (HTTP {r['http_status']})" if r["http_status"] is not None else ""
                print(r["scene_id"] + " | " + r["status"] + code,flush=True)
            return 0 if result["metrics"]["manifest_access_confirmed"] == result["metrics"]["selected_products"] else 1
        result = acquisition.run(root,args.scene_plan,selection=args.selection,
            mode="download" if args.download else "catalogue" if args.catalogue else "offline",
            authorize_download=args.authorize_download,max_download_bytes=args.max_download_bytes,
            prompt_auth=args.prompt_auth,restart_partial=args.restart_partial)
        if args.output:
            receipt_output(root,args.output,result)
        paths = [(k.replace("_"," ").title(), p) for k,v in result["local"].items() for p in (v if isinstance(v,list) else [v])]
        print_metrics("Sentinel-1 acquisition evidence", result["metrics"],json_output=args.json,paths=paths)
        if args.catalogue:
            for r in result["records"]:
                print(r["scene_id"] + " | " + r["status"] + (" | "+", ".join(r["reasons"]) if r["reasons"] else ""),flush=True)
            return 0 if result["metrics"]["eligible_products"] == result["metrics"]["selected_products"] else 1
        return 0
    except (cdse.ServiceError, credentials.CredentialError, ValueError, OSError, zipfile.BadZipFile, KeyError) as exc:
        # All authenticated transport exceptions are sanitized at the network boundary.
        print(f"ERROR: {exc}",file=sys.stderr,flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
