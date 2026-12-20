"""Local retirement preview. Only write the new validation inventory."""
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re

from . import preparation, vtor_audit, vtor_build as vb, vtor_comparison, vtor_consumers, vtor_parity
from .split_exports import SCHEMA, digest, require, verify_manifest

PRODUCT = re.compile(r"(enhancements/imagery/(slc_ground_plane(?:_chipped)?)/v\d+\.\d+\.\d+/[a-f0-9]{64})/(.+)")
CONTROLS = {"manifest.json", "records.json", "summary.json", "review_index.csv"}


def index(entries):
    files = {}
    for item in entries:
        name = item["path"]
        require(name not in files and name == vb.vtor.safe_relative(name), "Duplicate or invalid inventory path")
        files[name] = (item["bytes"], item["sha256"])
    return files


def products(files):
    groups = defaultdict(dict)
    for name, value in files.items():
        match = PRODUCT.fullmatch(name)
        if match:
            groups[match[1]][match[3]] = value
    return dict(groups)


def references(root, live, candidates):
    """Look for exact IDs and manifest hashes in other generated control files."""
    tokens = defaultdict(set)
    for path, files in candidates.items():
        tokens[path.split("/")[-1].encode()].add(path)
        if "manifest.json" in files:
            tokens[files["manifest.json"][1].encode()].add(path)
    refs = defaultdict(set)
    for name, (_, expected) in live.items():
        if not name.endswith(("/manifest.json", "/preservation.json", "/validation_report.json")):
            continue
        raw = (vb.acq.filesystem_path(root)/name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, "Control file changed during review")
        for token in re.finditer(rb"(?<![a-f0-9])[a-f0-9]{64}(?![a-f0-9])", raw):
            for path in tokens.get(token[0], ()):
                if not name.startswith(path+"/"):
                    refs[path].add(name)
    return refs


def compare_products(root, original, live, ground):
    """Only classify products from the original audit. Preserve all newer products."""
    prior, now = products(original), products(live)
    selected = {}
    for key, family in vb.GROUND.items():
        prefix = "enhancements/imagery/"+family+"/"
        matches = [p for p,files in prior.items() if p.startswith(prefix)
                   and files.get("manifest.json", (0, None))[1] == ground[key]]
        require(len(matches) == 1 and now.get(matches[0]) == prior[matches[0]],
                "Missing, ambiguous or changed retained imagery for "+key)
        selected[family.split("/")[0]] = matches[0]
    candidates = {p:files for p,files in prior.items() if p not in selected.values()}
    refs = references(root, live, candidates)
    review = []
    for path, files in sorted(candidates.items()):
        retained = selected[path.split("/")[2]]
        other = now[retained]
        tiffs = {k for k in files if k.startswith("rasters/") and k.lower().endswith((".tif", ".tiff"))}
        equal = [k for k in tiffs if files[k] == other.get(k) == now.get(path, {}).get(k)]
        if now.get(path) != files:
            status = "retain_changed"
        elif not tiffs or len(equal) != len(tiffs) or files.keys()-tiffs != CONTROLS:
            status = "retain_unmatched"
        elif refs[path]:
            status = "retain_referenced"
        else:
            status = "archive_review"
        review.append(dict(path=path, retained=retained, disposition=status, references=sorted(refs[path]),
                           matched_tiffs=len(equal), matched_bytes=sum(files[k][0] for k in equal),
                           differing_controls=sorted(k for k in CONTROLS if files.get(k) != other.get(k))))
    return review


def validate(root, version, run, directory=None):
    root = Path(root).resolve()
    stages = vb.Stages()
    result = vtor_consumers.replay(root, version, run, stages)
    if directory is None:
        return result
    local, hashes, metrics = result["local"], result["digests"], result["metrics"]
    with stages("Original audit and retained unsplit comparator"):
        recorded = []
        anchor, _, _ = vtor_comparison.audit(root, version, local["audit_run"], generated=recorded)
        require(digest(anchor) == hashes["baseline"], "Consumer audit differs")
        old = vb.select(root/"enhancements/vqa_inputs"/version, anchor["unsplit"])
        require(verify_manifest(old, SCHEMA)["identity_sha256"] == hashes["input_namespace"],
                "Historical sample namespace differs")
        original = index(recorded)
        del recorded
    with stages("Canonical hashes and prepared checkpoints"):
        cfg, source = preparation.require_finalized_dataset(root, return_scientific_audit=True)
        vtor_parity.verify_prepared(root, cfg, source, anchor)
        require(source["approved_reference_status"] == "PASSED", "Scientific reference requires review")
        metrics["canonical_files_verified"] = source["counts"]["files"]
    with stages("Source archive availability"):
        archives = vtor_audit.archive_status(root)
        verified = sum(a["status"] == "verified" for a in archives.values())
        metrics["archives_missing"] = len(archives)-verified
        print(f"Verified {verified}/{len(archives)} archives", flush=True)
        if verified < len(archives):
            print("Missing archives require recovery review", flush=True)
    with stages("Generated files and split locks"):
        entries, locks = vtor_audit.inventory(root, directory)
        live = index(entries)
        metrics.update(inventory_files=len(live), added=len(live.keys()-original.keys()),
                       missing=len(original.keys()-live.keys()), archives_verified=verified, locks=len(locks),
                       changed=sum(live[k] != original[k] for k in live.keys() & original.keys()))
    with stages("Historical imagery and manifest dependencies"):
        review = compare_products(root, original, live, anchor["ground"])
        metrics.update(duplicate_tiffs=sum(r["matched_tiffs"] for r in review),
                       duplicate_tiff_bytes=sum(r["matched_bytes"] for r in review), deletion_count=0)
        local.update(products=review, locks=locks, archives=archives, cleanup_authorized=False)
        ledger = directory/"inventory.json.gz"
        with gzip.open(ledger, "xt", encoding="utf-8", compresslevel=1) as stream:
            json.dump(dict(files=entries, locks=locks, archives=archives, baseline=hashes["baseline"]),
                      stream, separators=(",", ":"))
        hashes["inventory"] = vb.sha256_file(ledger)
        print(f"Matched {metrics['duplicate_tiffs']:,} historical TIFFs | Preview only", flush=True)
        print("Private inventory:", ledger, flush=True)
    return result
