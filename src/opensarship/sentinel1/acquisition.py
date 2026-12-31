"""Bounded, explicitly authorized GRD acquisition and immutable offline replay."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

from .. import acquisition as acq
from ..ossdd.acquisition import directory, check_file, check_space
from ..split_exports import digest, read_json, require, write_json, verify_manifest
from . import cdse, safe
from .planning import parse_plan, paths, RESERVE, free_space

RECEIPT_SCHEMA = "opensarship-sentinel1-acquisition-v1"
CATALOGUE_SCHEMA = "opensarship-sentinel1-catalogue-v1"
PART_SCHEMA = "opensarship-sentinel1-partial-v1"
CHECKPOINT_BYTES = 64 * 1024**2


def atomic_json(path, data):
    check_file(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".json-", mode="w",
                                     encoding="utf-8", delete=False) as fp:
        temporary = Path(fp.name)
        try:
            json.dump(data, fp, sort_keys=True, indent=2, allow_nan=False)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        except BaseException:
            fp.close()
            temporary.unlink()
            raise
    try:
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def snapshot(root, parent, products, lookup=cdse.lookup):
    """Explicit public network operation; immutable sanitized result including failures."""
    rows = [lookup(p) for p in products]
    require([(r["scene_id"], r["expected_uuid"]) for r in rows] ==
            [(p.scene_id, p.uuid) for p in products], "Catalogue response roster differs")
    ident = dict(schema=CATALOGUE_SCHEMA, parent=parent, products=[asdict(p) for p in products],
                 records_sha256=digest(rows))
    folder = directory(root, "enhancements", "sentinel1", "catalogue", create=True)
    dest = folder / digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=folder, prefix=".stage-") as tmp:
            stage = Path(tmp)/dest.name
            stage.mkdir()
            write_json(stage/"records.json", rows)
            write_json(stage/"manifest.json", dict(schema=CATALOGUE_SCHEMA, identity=ident,
                       identity_sha256=dest.name, files={"records.json":acq.hash_file(stage/"records.json")}))
            verify_manifest(stage, CATALOGUE_SCHEMA)
            acq.publish_directory(stage, dest)
    acq.check_plain(dest)
    m = verify_manifest(dest, CATALOGUE_SCHEMA)
    require(m["identity"] == ident and read_json(dest/"records.json") == rows, "Catalogue snapshot differs")
    return dest, rows


def snapshot_ref(root, dest):
    return dict(path=dest.relative_to(root).as_posix(), manifest_sha256=acq.hash_file(dest/"manifest.json"))


class Budget:
    """Application payload budget shared by the complete invocation, including retries."""
    def __init__(self, maximum):
        require(type(maximum) is int and maximum > 0, "Expected positive download byte budget")
        self.maximum, self.used = maximum, 0

    @property
    def remaining(self):
        return self.maximum - self.used

    def admit(self, size):
        require(size <= self.remaining, "Download byte budget exhausted; no further bytes will be written")

    def consume(self, size):
        self.admit(size)
        self.used += size


class RestartRequired(cdse.ServiceError):
    pass


def strong_etag_hash(response):
    value = response.headers.get("ETag", "")
    if re.fullmatch(r'"[\x21\x23-\x7e]{1,512}"', value):
        return hashlib.sha256(value.encode("ascii")).hexdigest()
    return None


def length(header):
    if header is None:
        return None
    require(isinstance(header, str) and header.isascii() and header.isdigit(),
            "Invalid HTTP Content-Length")
    return int(header)


def part_state(part, state_path, product):
    check_file(part)
    check_file(state_path)
    if not part.exists() and not state_path.exists():
        return None
    if not part.exists() or not state_path.exists():
        raise RestartRequired("Incomplete transfer checkpoint; use --restart-partial to preserve and restart")
    require(part.stat().st_nlink == 1, "Partial transfer is hard-linked")
    state = read_json(state_path)
    require(state.get("schema") == PART_SCHEMA and state.get("scene_id") == product.scene_id and
            state.get("uuid") == product.uuid, "Partial transfer identity mismatch")
    if (type(state.get("bytes")) is not int or part.stat().st_size != state["bytes"] or
            acq.hash_file(part) != state.get("sha256")):
        raise RestartRequired("Partial bytes differ from checkpoint; use --restart-partial to preserve and restart")
    require(type(state.get("complete")) is bool and
            (state.get("total") is None or type(state["total"]) is int and state["total"] >= state["bytes"]),
            "Invalid transfer checkpoint")
    if state["complete"]:
        require(state["bytes"] > 0 and state["total"] == state["bytes"], "Invalid completed transfer checkpoint")
    return state


def transfer(part, state_path, product, tokens, budget, *, opener=cdse.open_download, sleep=time.sleep, reserve_bytes=RESERVE, show_progress=True):
    """Resume only after verifying prefix hash, strong ETag and exact range response.

    For a server that ignores Range (common for CDSE ZIP delivery), fail before
    reading the new body. Explicit restart preserves the existing partial directory.
    A checkpoint records durable bytes; an unclean interruption beyond it is
    refused instead of blindly appending. No anonymous downloads.
    """
    import requests
    from urllib3.exceptions import HTTPError as StreamError
    from tqdm.auto import tqdm
    refresh = False
    for attempt in range(4):
        state = part_state(part, state_path, product)
        if state and state["complete"]:
            return state
        offset = state["bytes"] if state else 0
        if offset and (not state.get("etag_sha256") or state.get("total") is None):
            raise RestartRequired("Remote representation lacks a strong resumable identity; use --restart-partial")
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            with opener(product, tokens.get(force=refresh), headers) as response:
                refresh = False
                code = response.status_code
                if code == 401:
                    if attempt == 3:
                        raise cdse.AuthenticationError("CDSE download authorization rejected after renewal attempts (HTTP 401)")
                    refresh = True
                    raise cdse.TransientError("CDSE authorization expired")
                if code in cdse.RETRYABLE:
                    retry = response.headers.get("Retry-After", "")
                    delay = int(retry) if retry.isascii() and retry.isdigit() else None
                    if delay is not None and delay > 120:
                        raise cdse.ServiceError("CDSE requested a longer retry interval; rerun later")
                    raise cdse.TransientError(f"CDSE transient HTTP {code}", delay)
                if offset and code != 206:
                    if code in (200, 416):
                        raise RestartRequired("CDSE did not honor the partial byte range; use --restart-partial")
                    raise cdse.ServiceError(f"CDSE range request rejected (HTTP {code})")
                if not offset and code != 200:
                    raise cdse.ServiceError(f"CDSE download rejected (HTTP {code})")
                require(response.headers.get("Content-Encoding", "identity").lower() == "identity",
                        "Unexpected encoded HTTP body")
                etag = strong_etag_hash(response)
                count = length(response.headers.get("Content-Length"))
                if offset:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match:
                        raise RestartRequired("CDSE did not return a valid Content-Range")
                    start, stop, total = map(int, match.groups())
                    if (start != offset or stop != total-1 or total != state["total"] or
                            etag != state["etag_sha256"] or count is not None and count != stop-start+1):
                        raise RestartRequired("CDSE range or remote representation changed; use --restart-partial")
                    count = total-offset
                else:
                    require(response.headers.get("Content-Range") is None, "Unexpected partial HTTP response")
                    total = count
                    require(total is None or total > 0, "Empty HTTP body")
                if count is not None:
                    budget.admit(count)
                    check_space(part.parent, count+reserve_bytes)
                else:
                    check_space(part.parent, min(budget.remaining, product.snapshot_bytes)+reserve_bytes)
                # Rebuild SHA state from the verified prefix; do not serialize a
                # platform-dependent hashlib object.
                h = hashlib.sha256()
                if offset:
                    with part.open("rb") as inp:
                        for block in iter(lambda: inp.read(acq.CHUNK_SIZE), b""):
                            h.update(block)
                    require(h.hexdigest() == state["sha256"], "Partial file changed during resume")
                current = offset
                last = offset
                record = dict(schema=PART_SCHEMA, scene_id=product.scene_id, uuid=product.uuid,
                              etag_sha256=etag, total=total, bytes=offset, sha256=h.hexdigest(), complete=False)
                mode = "ab" if offset else "xb" if not part.exists() else "wb"
                with part.open(mode) as out, tqdm(total=total, initial=offset, unit="B", unit_scale=True,
                                                 desc="Download " + product.scene_id[-4:], ncols=96, mininterval=2, disable=None if show_progress else True) as bar:
                    def checkpoint(complete=False):
                        out.flush()
                        os.fsync(out.fileno())
                        atomic_json(state_path, dict(record, bytes=current, sha256=h.hexdigest(),
                                                    total=current if complete else total, complete=complete))
                    checkpoint()
                    try:
                        while total is None or current < total:
                            # Bound each read by the remaining authorized payload.
                            # For an unknown-length stream, reaching the limit
                            # before EOF is deliberately treated as incomplete.
                            limit = min(acq.CHUNK_SIZE, budget.remaining,
                                        total-current if total is not None else acq.CHUNK_SIZE)
                            require(limit > 0, "Download byte budget exhausted before confirmed EOF")
                            chunk = response.raw.read(limit)
                            if not chunk:
                                break
                            require(len(chunk) <= limit, "HTTP reader exceeded requested byte bound")
                            budget.consume(len(chunk))
                            require(total is None or current+len(chunk) <= total,
                                    "HTTP body exceeds declared length")
                            check_space(part.parent, len(chunk)+reserve_bytes)
                            out.write(chunk)
                            h.update(chunk)
                            current += len(chunk)
                            bar.update(len(chunk))
                            if current-last >= CHECKPOINT_BYTES:
                                checkpoint()
                                last = current
                        if current == 0 or total is not None and current != total:
                            raise cdse.TransientError("CDSE response was truncated")
                        checkpoint(complete=True)
                    except BaseException:
                        checkpoint()
                        raise
                return part_state(part, state_path, product)
        except (requests.RequestException, StreamError):
            error = cdse.TransientError("CDSE streaming connection interrupted")
        except cdse.TransientError as exc:
            error = exc
        if attempt == 3:
            raise error from None
        sleep(max(2**attempt, error.retry_after or 0))
    raise AssertionError("Unreachable transfer state")


@contextmanager
def product_lock(root, product):
    lock_parent = directory(root, "downloads", "sentinel1", "locks", create=True)
    lock = lock_parent / product.uuid
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Sentinel-1 product is locked; check for another process or recover a stale lock manually") from None
    try:
        yield
    finally:
        lock.rmdir()


def archive_hashes(path, provider_checksums):
    algorithms = {"sha256"} | {c["algorithm"] for c in provider_checksums}
    actual = safe.file_hashes(path, sorted(algorithms))
    # The provider catalogue does not specify this checksum's representation
    # for $value re-packaged ZIPs. Match if possible; retain mismatch explicitly
    # rather than silently interpreting it as the ZIP's expected digest.
    compared = [dict(c, actual_archive_digest=actual[c["algorithm"]],
                     status="matches_downloaded_bytes" if actual[c["algorithm"]] == c["value"]
                     else "different_representation_or_mismatch") for c in provider_checksums]
    return actual["sha256"], compared


def verify_published(root, folder, product, parent, *, staged=False):
    acq.check_plain(folder)
    manifest_path = folder/"receipt.json"
    check_file(manifest_path)
    receipt = read_json(manifest_path)
    require(receipt["schema"] == RECEIPT_SCHEMA and receipt["product"] == asdict(product) and
            receipt["parent"] == parent and receipt["stage"] == "verified" and
            receipt["receipt_sha256"] == digest({k:v for k,v in receipt.items() if k != "receipt_sha256"}),
            "Acquisition receipt identity differs")
    archive = folder/product.archive_name
    # Recover an interruption between writing the verified receipt and renaming
    # the part file only during an explicit acquisition invocation.
    if staged and not archive.exists():
        archive = folder/(product.archive_name+".part")
    check_file(archive)
    check_file(folder/"transfer.json")
    require({p.name for p in folder.iterdir()} == {archive.name,"receipt.json","transfer.json"},
            "Unexpected acquisition artifact entries")
    state = read_json(folder/"transfer.json")
    require(state["schema"] == PART_SCHEMA and state["complete"] is True and state["scene_id"] == product.scene_id and
            state["uuid"] == product.uuid and state["bytes"] == state["total"] == receipt["archive_bytes"] and
            state["sha256"] == receipt["archive_sha256"] and
            digest(state) == receipt["transfer_sha256"], "Completed transfer checkpoint differs")
    require(archive.is_file() and archive.stat().st_size == receipt["archive_bytes"], "Archive size differs")
    cat = receipt["catalogue"]
    catalogue_path = directory(root, *acq.safe_parts(cat["path"]))
    require(catalogue_path.parent == directory(root, "enhancements", "sentinel1", "catalogue"), "Catalogue outside expected family")
    acq.check_plain(catalogue_path)
    for p in catalogue_path.iterdir():
        acq.check_plain(p)
    require(acq.hash_file(catalogue_path/"manifest.json") == cat["manifest_sha256"], "Catalogue snapshot hash differs")
    cm = verify_manifest(catalogue_path, CATALOGUE_SCHEMA)
    rows = read_json(catalogue_path/"records.json")
    require(cm["identity"]["parent"] == parent and cm["identity"]["records_sha256"] == digest(rows) and
            asdict(product) in cm["identity"]["products"], "Catalogue snapshot lineage differs")
    matches = [r for r in rows if r["scene_id"] == product.scene_id and r["expected_uuid"] == product.uuid]
    require(len(matches) == 1 and matches[0]["status"] == "eligible" and
            matches[0]["record"]["id"] == product.uuid and matches[0]["record"]["name"] == product.safe_name,
            "Catalogue snapshot does not authorize exact source")
    sha, compared = archive_hashes(archive, matches[0]["record"]["provider_checksums"])
    require(sha == receipt["archive_sha256"] and compared == receipt["provider_checksum_comparison"],
            "Archive byte hash or provider checksum evidence differs")
    safe_dir = directory(root, "enhancements", "sentinel1", "safe", sha)
    verified = safe.verify(safe_dir, archive, product, sha, receipt["inventory_sha256"])
    require(acq.hash_file(safe_dir/"manifest.json") == receipt["safe_manifest_sha256"],
            "SAFE manifest hash differs")
    return receipt, verified


def acquire_one(root, product, parent, cat_path, record, tokens, budget, restart_partial, opener, sleep):
    with product_lock(root, product):
        directory(root, "downloads", "sentinel1", "grd", create=True)
        final, partial = paths(root, product)
        if final.exists():
            return verify_published(root, final, product, parent)
        if partial.exists() and (partial/"receipt.json").exists():
            receipt, verified = verify_published(root, partial, product, parent, staged=True)
            part = partial/(product.archive_name+".part")
            if part.exists():
                part.rename(partial/product.archive_name)
            acq.publish_directory(partial, final)
            return receipt, verified
        if restart_partial and partial.exists():
            # Retain the abandoned bytes; do not delete or truncate evidence.
            partial.rename(partial.with_name(".abandoned-"+product.uuid+"-"+uuid4().hex))
        partial.mkdir(exist_ok=True)
        part, state_path = partial/(product.archive_name+".part"), partial/"transfer.json"
        require({p.name for p in partial.iterdir()} <= {part.name,state_path.name},
                "Unexpected staged transfer entries; inspect before recovery")
        state = transfer(part, state_path, product, tokens, budget, opener=opener, sleep=sleep)
        sha, compared = archive_hashes(part, record["provider_checksums"])
        require(sha == state["sha256"] and part.stat().st_size == state["bytes"], "Completed archive differs from checkpoint")
        safe_path, manifest = safe.extract(root, part, product, sha)
        receipt = dict(schema=RECEIPT_SCHEMA, product=asdict(product), parent=parent,
                       catalogue=snapshot_ref(root, cat_path), endpoint=cdse.download_url(product),
                       stage="verified", verified_utc=cdse.now(), archive_bytes=state["bytes"],
                       archive_sha256=sha, transfer_sha256=digest(state), catalogue_content_bytes=record["content_length"],
                       provider_checksum_comparison=compared, inventory_sha256=manifest["inventory_sha256"],
                       safe_manifest_sha256=acq.hash_file(safe_path/"manifest.json"))
        receipt["receipt_sha256"] = digest(receipt)
        atomic_json(partial/"receipt.json", receipt)
        part.rename(partial/product.archive_name)
        acq.publish_directory(partial, final)
        return receipt, manifest


def result(root, parent, selected, receipts, manifests, *, transferred=0):
    metrics = dict(selected_products=len(selected), verified_products=len(receipts),
                   selected_candidate_links=sum(p.candidate_patches for p in selected),
                   verified_archive_bytes=sum(r["archive_bytes"] for r in receipts),
                   extracted_files=sum(len(m["files"]) for m in manifests),
                   extracted_bytes=sum(f["size_bytes"] for m in manifests for f in m["files"]),
                   transferred_payload_bytes=transferred, verified_registrations=0,
                   accepted_associations=0, accepted_vessel_labels=0, published_benchmark_rows=0)
    return dict(metrics=metrics, digests=dict(scene_plan=parent["scene_plan_sha256"],
                   acquisition=digest([r["receipt_sha256"] for r in receipts]),
                   safe_inventory=digest([m["inventory_sha256"] for m in manifests])),
                local=dict(receipts=[acq.ordinary_path(paths(root,p)[0]/"receipt.json") for p in selected],
                           safe=[acq.ordinary_path(directory(root,"enhancements","sentinel1","safe",r["archive_sha256"]))
                                 for r in receipts]))


def storage_preflight(root, estimate):
    d = directory(root,"downloads","sentinel1")
    e = directory(root,"enhancements","sentinel1")
    def nearest(path):
        while not path.exists():
            path = path.parent
        return path
    same = nearest(d).stat().st_dev == nearest(e).stat().st_dev
    require(free_space(d) >= (3 if same else 1)*estimate+RESERVE and
            free_space(e) >= 2*estimate+RESERVE,
            "Insufficient storage estimate for missing archives and SAFE extraction")


def run(root, source, *, selection="first", mode="offline", authorize_download=False, max_download_bytes=None,
        prompt_auth=False, restart_partial=False, lookup=cdse.lookup, tokens=None, opener=cdse.open_download,
        sleep=time.sleep):
    """No network by default. Ordinary validation is strictly offline/read-only."""
    root = acq.filesystem_root(Path(root))
    require(mode in ("offline","catalogue","download"), "Unknown Sentinel-1 acquisition mode")
    if mode != "download":
        require(not (authorize_download or max_download_bytes is not None or prompt_auth or restart_partial or tokens is not None),
                "Download options require explicit download mode")
    else:
        require(authorize_download is True, "Actual transfer requires separate explicit authorization")
        budget = Budget(max_download_bytes)
    parent, selected, _ = parse_plan(root, source, selection)
    if mode == "offline":
        pairs = [verify_published(root, paths(root,p)[0], p, parent) for p in selected]
        return result(root,parent,selected,[r for r,m in pairs],[m for r,m in pairs])
    if mode == "catalogue":
        cat, rows = snapshot(root, parent, selected, lookup)
        return dict(metrics=dict(selected_products=len(selected), eligible_products=sum(r["status"]=="eligible" for r in rows),
                                 selected_candidate_links=sum(p.candidate_patches for p in selected),
                                 catalogue_bytes=sum(r["record"]["content_length"] for r in rows if r["status"]=="eligible")),
                    digests=dict(scene_plan=parent["scene_plan_sha256"], catalogue=acq.hash_file(cat/"manifest.json")),
                    local=dict(catalogue=acq.ordinary_path(cat)), records=rows)
    # Verify immutable cached products before touching network or secrets.
    # Missing products require fresh catalogue revalidation; no silent substitution.
    cached = {}
    missing = []
    for p in selected:
        folder, _ = paths(root, p)
        if folder.exists():
            cached[p.uuid] = verify_published(root, folder, p, parent)
        else:
            missing.append(p)
    if missing:
        # Conservative free-space preflight before authentication or transfer.
        estimate = sum(p.snapshot_bytes for p in missing)
        storage_preflight(root, estimate)
        cat, rows = snapshot(root, parent, missing, lookup)
        require(all(r["status"] == "eligible" for r in rows),
                "Fresh catalogue identity/availability check failed; inspect saved catalogue snapshot")
        live_size = sum(r["record"]["content_length"] for r in rows)
        budget.admit(live_size)
        storage_preflight(root, live_size)
        if tokens is None:
            tokens = cdse.Tokens(prompt=prompt_auth)
        for p, row in zip(missing, rows):
            cached[p.uuid] = acquire_one(root,p,parent,cat,row["record"],tokens,budget,restart_partial,opener,sleep)
    pairs = [cached[p.uuid] for p in selected]
    return result(root,parent,selected,[r for r,m in pairs],[m for r,m in pairs],transferred=budget.used)
