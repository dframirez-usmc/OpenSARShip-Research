"""Rehearse a private, self-contained restore. Never modify the source products."""
import gzip
import json
import os
from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile

from . import acquisition as acq, vtor_audit as audit, vtor_build as vb
from . import vtor_comparison as comparison, vtor_retirement as review
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, read_json, require


def proposal(root, version, run):
    report, step = vb.receipt(root, version, run, "vtor-retirement")
    local, hashes = step["local"], step["digests"]
    ledger = root/"reports/validation"/run/"inventory.json.gz"
    acq.check_plain(ledger)
    require(sha256_file(ledger) == hashes["inventory"], "Inventory checksum differs")
    with gzip.open(ledger, "rt", encoding="utf-8") as stream:
        data = json.load(stream)
    _, consumer = vb.receipt(root, version, local["consumer_run"], "vtor-consumers")
    original = []
    anchor, _, _ = comparison.audit(root, version, local["audit_run"], generated=original)
    require(data["baseline"] == hashes["baseline"] == digest(anchor)
            and all(hashes[k] == v for k,v in consumer["digests"].items())
            and local["audit_run"] == consumer["local"]["audit_run"]
            and local["cleanup_authorized"] is False and step["metrics"]["deletion_count"] == 0
            and not data["locks"] and not local["locks"]
            and set(data["archives"]) == set(audit.REQUIRED_ARCHIVES)
            and all(a["status"] == "verified" for a in data["archives"].values()),
            "Review binding, split locks or source archives require review")
    files = review.index(data["files"])
    require(len(files) == step["metrics"]["inventory_files"], "Inventory count differs")
    rows = review.compare_products(root, review.index(original), files, anchor["ground"])
    require(rows == local["products"], "Product review differs from receipt")
    selected = {r["path"]:r["retained"] for r in rows if r["disposition"] == "archive_review"}
    require(selected, "No historical product available for rehearsal")
    return report, step, selected, review.products(files)


def check_live(root, directory, run, selected, groups):
    """Refresh references and membership without repeating the entire disk hash pass."""
    skip = f"reports/validation/{run}/validation_report.json"
    def relevant(name):
        # The pinned preview lists its own proposals. It is already checked above.
        return name != skip and (name.endswith(("/manifest.json", "/preservation.json", "/validation_report.json"))
                                or name.split("/")[-1] in audit.LOCK_NAMES
                                or any(name.startswith(p+"/") for p in selected))
    entries, locks = audit.inventory(root, directory, include=relevant)
    current = review.index(entries)
    require(not locks, "New split lock requires review")
    candidates = {p:groups[p] for p in selected}
    require(not review.references(root, current, candidates), "New manifest reference requires review")
    live = review.products(current)
    expected = {}
    for path, retained in selected.items():
        require(live.get(path) == groups[path], "Historical product changed")
        base = acq.filesystem_path(root)
        for parent in (base/"enhancements", base/"enhancements/imagery", base/retained,
                       (base/retained).parent, (base/retained).parent.parent):
            acq.check_plain(parent)
        for name, value in progress(groups[path].items(), desc="Check retained counterparts"):
            expected[path+"/"+name] = value
            if name in review.CONTROLS:
                continue
            target = base/retained/name
            require(current[retained+"/manifest.json"] == groups[retained]["manifest.json"]
                    and target.stat().st_size == value[0] and sha256_file(target) == value[1],
                    "Retained imagery differs")
    return expected


def restore(archive, expected, stage):
    """Write only preverified relative ledger names into a fresh private workspace."""
    with ZipFile(archive) as reader:
        require(reader.namelist() == sorted(expected), "Archive membership differs")
        for name in progress(sorted(expected), desc="Restore and verify files"):
            size, sha = expected[name]
            require(vb.vtor.safe_relative(name) == name and reader.getinfo(name).file_size == size,
                    "Invalid archive member")
            target = stage/name
            target.parent.mkdir(parents=True, exist_ok=True)
            with reader.open(name) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, 1024*1024)
            require(target.stat().st_size == size and sha256_file(target) == sha, "Restored file differs")


def validate(root, version, run, directory):
    root = Path(root).resolve()
    directory = acq.filesystem_path(directory)
    stages = vb.Stages()
    with stages("Pinned retirement receipt and original audit"):
        report, step, selected, groups = proposal(root, version, run)
        size = sum(v[0] for p in selected for v in groups[p].values())
        require(shutil.disk_usage(directory).free >= 2*size + 2**30, "Need twice the proposed bytes plus 1 GiB free")
        print(f"Rehearse {len(selected)} product(s) | {size/2**30:.2f} GiB | No deletion", flush=True)
    with stages("Live references, locks and duplicate imagery"):
        expected = check_live(root, directory, run, selected, groups)
    with stages("Create private recovery ZIP"):
        archive = directory/"recovery.zip"
        base = acq.filesystem_path(root)
        with ZipFile(archive, "x") as writer:
            for name in progress(sorted(expected), desc="Archive historical files"):
                writer.write(base/name, name)
        archive_hash = sha256_file(archive)
        print("Recovery archive:", archive, flush=True)
    with stages("Isolated restore and SHA-256 verification"):
        with tempfile.TemporaryDirectory(dir=directory, prefix=".restore-") as tmp:
            restore(archive, expected, Path(tmp))
        require(sha256_file(archive) == archive_hash, "Archive changed during restore")
        plan = directory/"proposed_files.json.gz"
        with gzip.open(plan, "xt", encoding="utf-8") as stream:
            json.dump(dict(retirement_run=run, inventory=step["digests"]["inventory"], archive=archive_hash,
                           cleanup_authorized=False, products=selected,
                           files=[dict(path=k, bytes=n, sha256=h) for k,(n,h) in sorted(expected.items())]), stream)
        print(f"Verified {len(expected):,} restored files | Proposal only", flush=True)
        print("Private file list:", plan, flush=True)
    return dict(metrics=dict(restored_files=len(expected), restored_bytes=size, deletion_count=0),
                digests=dict(archive=archive_hash, proposal=sha256_file(plan), inventory=step["digests"]["inventory"]),
                local=dict(retirement_run=run, retirement_commit=report["commit"], audit_run=step["local"]["audit_run"],
                           proposed_products=selected, stage_seconds=stages.seconds, cleanup_authorized=False))


def verify_cleanup(root, version, run):
    """Verify a completed retirement without acquiring any deletion capability."""
    from . import vtor_consumers, vtor_parity

    root = Path(root).resolve()
    stages = vb.Stages()
    with stages("Completed cleanup and preserved recovery files"):
        _, step = vb.receipt(root, version, run, "vtor-rehearsal")
        local, hashes = step["local"], step["digests"]
        folder = root/"reports/validation"/run
        record = folder/"cleanup_receipt.json"
        acq.check_plain(record)
        done = read_json(record)
        require(done["state"] == "PASSED" and done["rehearsal_run"] == run
                and done["digests"] == hashes and done["deletion_count"] == step["metrics"]["restored_files"]
                and done["bytes"] == step["metrics"]["restored_bytes"]
                and {done["product"]:done["retained"]} == local["proposed_products"],
                "Incomplete or inconsistent cleanup receipt")
        for key, name in (("proposal", "proposed_files.json.gz"), ("archive", "recovery.zip")):
            acq.check_plain(folder/name)
            require(sha256_file(folder/name) == hashes[key], "Recovery artifact changed")
        base = acq.filesystem_path(root)
        target = base/vb.vtor.safe_relative(done["product"])
        require(not os.path.lexists(target) and not os.path.lexists(target.parent/vb.vtor.safe_relative(done["detached"]))
                and (base/vb.vtor.safe_relative(done["retained"])).is_dir(), "Unexpected post-cleanup layout")
        retirement, evidence = vb.receipt(root, version, local["retirement_run"], "vtor-retirement")
        require(retirement["commit"] == local["retirement_commit"]
                and hashes["inventory"] == evidence["digests"]["inventory"], "Retirement receipt changed")
        source = evidence["local"]
    result = vtor_parity.validate(root, version, source["candidate_run"], stages=stages)
    replay = vtor_consumers.replay(root, version, source["consumer_run"], stages)
    require(result["digests"]["candidate"] == replay["digests"]["snapshot"] == evidence["digests"]["snapshot"]
            and result["digests"]["baseline"] == replay["digests"]["baseline"] == evidence["digests"]["baseline"]
            and result["local"]["audit_run"] == local["audit_run"], "Rebuild and consumer lineage differ")
    result["metrics"].update(replay["metrics"], retired_files=done["deletion_count"], retired_bytes=done["bytes"])
    result["digests"].update(cleanup=sha256_file(record), proposal=hashes["proposal"],
                             vqa_rows=replay["digests"]["vqa_rows"], vqa_accounting=replay["digests"]["vqa_accounting"])
    result["local"].update(rehearsal_run=run, consumer_run=source["consumer_run"])
    return result
