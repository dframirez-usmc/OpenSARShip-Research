"""Preview one rehearsed legacy imagery product. Apply only with off-volume backup and typed consent."""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

import validate_release as runner
from opensarship import acquisition as acq, vtor_rehearsal as vr
from opensarship.pipeline import sha256_file
from opensarship.runtime import progress
from opensarship.split_exports import require

VERSION = "unsplit_v1"


def plain(path):
    for item in (*reversed(path.parents), path):
        acq.check_plain(item)


def check_checkout(root, commit, product):
    sha, _, dirty, _ = runner.checkout(root)
    require(sha == commit and not dirty, "Expected a clean checkout at the exact requested revision")
    require(not runner.git("ls-files", "--", product, root=root), "Tracked files in proposed product")
    for name in ("setup_work", "fix_work", "rename_work", "prepare_work"):
        require(not os.path.lexists(root/name), "Unfinished or active preparation")


def load_plan(root, run, pin):
    """Derive names from the audited inventory. Require exact agreement with the pinned proposal."""
    _, step = vr.vb.receipt(root, VERSION, run, "vtor-rehearsal")
    local, hashes = step["local"], step["digests"]
    folder = root/"reports/validation"/run
    proposal = folder/"proposed_files.json.gz"
    archive = folder/"recovery.zip"
    for path in (proposal, archive):
        plain(path)
    require(pin == hashes["proposal"] == sha256_file(proposal), "Proposal fingerprint differs")
    with gzip.open(proposal, "rt", encoding="utf-8") as stream:
        plan = json.load(stream)
    require(sha256_file(archive) == hashes["archive"] == plan["archive"], "Recovery ZIP differs")
    prior = local["retirement_run"]
    retirement, evidence, selected, groups = vr.proposal(root, VERSION, prior)
    require(prior == plan["retirement_run"] and retirement["commit"] == local["retirement_commit"]
            and local["audit_run"] == evidence["local"]["audit_run"]
            and hashes["inventory"] == evidence["digests"]["inventory"] == plan["inventory"]
            and plan["cleanup_authorized"] is local["cleanup_authorized"] is False
            and selected == local["proposed_products"] == plan["products"] and len(selected) == 1,
            "Inconsistent rehearsal lineage or product selection")
    product, retained = next(iter(selected.items()))
    require(re.fullmatch(r"enhancements/imagery/slc_ground_plane/v0\.1\.0/[a-f0-9]{64}", product)
            and re.fullmatch(r"enhancements/imagery/slc_ground_plane/v0\.1\.1/[a-f0-9]{64}", retained),
            "Only superseded full imagery v0.1.0 is eligible")
    files = groups[product]
    require(vr.review.CONTROLS < files.keys() and all(
        re.fullmatch(r"rasters/[A-Za-z0-9_-]+\.tif", name) for name in files.keys()-vr.review.CONTROLS),
        "Unexpected historical file layout")
    expected = {product+"/"+name:value for name,value in files.items()}
    size = sum(n for n,_ in files.values())
    require(expected == vr.review.index(plan["files"]) and step["metrics"] ==
            dict(restored_files=len(files), restored_bytes=size, deletion_count=0), "Rehearsed file list differs")
    return product, retained, groups, prior, hashes, size


def check_volume(root, destination):
    require(destination.is_absolute() and destination.is_dir(), "Choose an existing absolute backup directory")
    plain(destination)
    destination = destination.resolve()
    require(not destination.is_relative_to(root) and destination.stat().st_dev != root.stat().st_dev,
            "Backup must reside on a different volume outside the repository")
    return destination


def backup(root, folder, hashes, destination):
    destination = check_volume(root, destination)
    out = destination/("OpenSARShip-"+folder.name)
    out.mkdir(exist_ok=True)
    plain(out)
    for name, fingerprint in (("recovery.zip", hashes["archive"]),
                              ("proposed_files.json.gz", hashes["proposal"]),
                              ("validation_report.json", sha256_file(folder/"validation_report.json"))):
        path = out/name
        if not os.path.lexists(path):
            with (folder/name).open("rb") as source, path.open("xb") as stream:
                shutil.copyfileobj(source, stream, 1024*1024)
                stream.flush()
                os.fsync(stream.fileno())
        acq.check_plain(path)
        require(path.is_file() and sha256_file(path) == fingerprint, "Off-volume copy differs. Use a fresh directory")
    return out


def remove_product(target, files, receipt, record):
    """Detach one directory, verify it again, and unlink only the reviewed names. Never recurse to delete."""
    base = target.with_name(".retiring-"+uuid.uuid4().hex)
    record.update(state="STARTED", detached=base.name, deletion_count=0)
    acq.atomic_json(receipt, record)
    try:
        acq.publish_directory(target, base)
        plain(base)
        acq.check_plain(base/"rasters")
        require({p.name for p in base.iterdir()} == vr.review.CONTROLS | {"rasters"}
                and {"rasters/"+p.name for p in (base/"rasters").iterdir()} == files.keys()-vr.review.CONTROLS,
                "Detached directory membership changed")
        for name, (size, sha) in progress(files.items(), desc="Verify isolated product"):
            path = base/name
            acq.check_plain(path)
            require(path.is_file() and path.stat().st_size == size and sha256_file(path) == sha,
                    "Isolated file differs from the rehearsal")
        for name in progress(sorted(files), desc="Remove approved files"):
            acq.check_plain(base)
            acq.check_plain(base/"rasters")
            path = base/name
            acq.check_plain(path)
            path.unlink()
            record["deletion_count"] += 1
        (base/"rasters").rmdir()
        base.rmdir()
        require(not os.path.lexists(target), "Historical directory reappeared during cleanup")
        record.update(state="PASSED", ended_utc=runner.utc())
    except BaseException:
        record["state"] = "INTERRUPTED"
        if not record["deletion_count"] and base.exists() and not os.path.lexists(target):
            acq.publish_directory(base, target)
        raise
    finally:
        acq.atomic_json(receipt, record)


def execute(root, args):
    base = root/"reports/validation"
    plain(base)
    guard = base/".run_lock"
    guard.mkdir()
    try:
        run, pin = args.rehearsal_run, args.proposal_sha256
        folder = base/run
        print(runner.status_text("RUNNING", args.color), "| Verify approved scope and live dependencies", flush=True)
        product, retained, groups, prior, hashes, size = load_plan(root, run, pin)
        files = groups[product]
        check_checkout(root, args.expect_commit, product)
        target = acq.filesystem_path(root/product)
        plain(target)
        require(target.stat().st_dev == root.stat().st_dev, "Product is on another volume")

        def refresh():
            # Exclude only the validated rehearsal receipt that lists its own proposal.
            vr.check_live(root, folder/"validation_report.json", prior, {product:retained}, groups)

        refresh()
        print(f"\n{runner.status_text('PASSED', args.color)} | Preview | {len(files):,} files | {size:,} bytes")
        print("Proposed directory", root/product, "Retained directory", root/retained,
              "Exact file list", folder/"proposed_files.json.gz", sep="\n")
        print("Proposal SHA-256", pin, flush=True)
        if not args.apply:
            print("Preview only | No files removed")
            return
        receipt = folder/"cleanup_receipt.json"
        require(not any(os.path.lexists(p) for p in (receipt, receipt.with_suffix(".json.tmp"))),
                "Cleanup record already exists. Inspect before proceeding")
        location = input("\nExisting backup folder on another volume (absolute path without quotes)\n").strip()
        out = backup(root, folder, hashes, Path(location))
        print("Verified backup", out, sep="\n")
        phrase = f"DELETE {len(files)} {pin[:12]}"
        require(input(f"To permanently remove only the proposed product, type {phrase}\n") == phrase,
                "Confirmation did not match. No deletion")
        print("\n"+runner.status_text("RUNNING", args.color), "| Recheck and remove the approved product", flush=True)
        refresh()
        check_checkout(root, args.expect_commit, product)
        require(sha256_file(folder/"recovery.zip") == hashes["archive"] == sha256_file(out/"recovery.zip")
                and sha256_file(folder/"proposed_files.json.gz") == pin == sha256_file(out/"proposed_files.json.gz"),
                "Backup changed since preview")
        plain(target)
        record = dict(commit=args.expect_commit, rehearsal_run=run, product=product, retained=retained,
                      digests=hashes, proposed_files=len(files), bytes=size, started_utc=runner.utc())
        print("Cleanup receipt", receipt, sep="\n", flush=True)
        remove_product(target, files, receipt, record)
        print(runner.status_text("PASSED", args.color), f"| Removed {record['deletion_count']:,} files")
    finally:
        guard.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--rehearsal-run", required=True)
    parser.add_argument("--proposal-sha256", required=True)
    parser.add_argument("--expect-commit", required=True)
    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    parser.add_argument("--apply", action="store_true", help="Back up, verify and ask for exact confirmation")
    args = parser.parse_args()
    if not Path(vr.__file__).resolve().is_relative_to(runner.ROOT/"src"):
        parser.error("Use the existing editable environment for this checkout")
    try:
        execute(runner.ROOT, args)
    except (Exception, KeyboardInterrupt) as exc:
        print(runner.status_text("FAILED", args.color), "|", str(exc) or "Interrupted", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
