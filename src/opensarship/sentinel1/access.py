"""Explicit bounded access probe: only the original SAFE manifest XML, never imagery.

Metadata evidence is separate from acquired archives and cannot establish
measurement access, file integrity, registration, or scientific acceptance.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
from pathlib import Path
import tempfile

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..split_exports import digest, read_json, require, write_json, verify_manifest
from . import acquisition, cdse, safe
from .planning import parse_plan

SCHEMA = "opensarship-sentinel1-access-v1"
# Hard application-level body cap per selected scene. A response reaching this
# cap is rejected because completeness cannot be established without more I/O.
MAX_METADATA_BYTES = 2 * 1024**2
CHUNK_BYTES = 64 * 1024


def _status(code):
    if code == 401:
        return "unauthorized"
    if code == 403:
        return "forbidden"
    if code == 404:
        return "manifest_endpoint_not_found"
    if code == 429:
        return "rate_limited"
    if code >= 500:
        return "service_error"
    return "unexpected_http_status"


def _read(response, row):
    """Read at most the fixed cap, never inspect untrusted HTTP error bodies."""
    if response.status_code != 200:
        row["status"] = _status(response.status_code)
        return None
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        row["status"] = "unsupported_content_encoding"
        return None
    try:
        expected = acquisition.length(response.headers.get("Content-Length"))
    except ValueError:
        row["status"] = "invalid_content_length"
        return None
    row["http_content_length"] = expected
    if expected is not None and not 0 < expected < MAX_METADATA_BYTES:
        row["status"] = "metadata_size_rejected"
        return None
    buf = bytearray()
    while len(buf) < MAX_METADATA_BYTES:
        count = min(CHUNK_BYTES, MAX_METADATA_BYTES - len(buf))
        try:
            block = response.raw.read(count)
        except Exception:
            # Do not copy an HTTP/transport exception (could contain a signed URL).
            row["status"] = "metadata_stream_failed"
            return None
        if not block:
            break
        require(len(block) <= count, "Metadata stream exceeded requested read size")
        buf.extend(block)
        row["metadata_payload_bytes"] = len(buf)
        if expected is not None and len(buf) > expected:
            row["status"] = "metadata_length_mismatch"
            return None
    if len(buf) >= MAX_METADATA_BYTES:
        row["status"] = "metadata_byte_cap_reached"
        return None
    if not buf or (expected is not None and len(buf) != expected):
        row["status"] = "metadata_length_mismatch"
        return None
    return bytes(buf)


def _new_record(product):
    return dict(scene_id=product.scene_id, uuid=product.uuid, checked_utc=cdse.now(),
                provider="CDSE", endpoint=cdse.manifest_url(product),
                status="not_checked", http_status=None, http_content_length=None,
                metadata_payload_bytes=0, metadata_sha256=None, metadata_file=None,
                identity=None, identity_status="not_checked")


def probe_one(product, tokens, opener=cdse.open_manifest):
    row = _new_record(product)
    raw = None
    for attempt in range(2):
        try:
            token = tokens.get(force=attempt > 0)
        except cdse.ServiceError:
            row["status"] = "authentication_failed"
            return row, None
        try:
            with opener(product, token) as response:
                row["http_status"] = response.status_code
                if response.status_code == 401 and attempt == 0:
                    continue
                raw = _read(response, row)
                break
        except cdse.ServiceError:
            row["status"] = "transport_failed"
            return row, None
    if raw is None:
        return row, None
    try:
        xml = safe.parse_manifest_xml(raw)
    except ValueError:
        row["status"] = "invalid_safe_manifest"
        return row, None
    # Preserve valid XFDU bytes even if our provisional schema/identity checks
    # cannot yet accept them. This is valuable review evidence, not ground truth.
    row["metadata_sha256"] = hashlib.sha256(raw).hexdigest()
    row["metadata_file"] = product.uuid + ".manifest.safe"
    try:
        row["identity"] = safe.manifest_identity(xml, product)
    except ValueError:
        row["status"] = "manifest_identity_unverified"
        row["identity_status"] = "requires_review"
    else:
        row["status"] = "manifest_access_confirmed"
        row["identity_status"] = "consistent"
    return row, raw


def _publish(root, parent, selected, catalogue, rows, payloads):
    ident = dict(schema=SCHEMA, parent=parent, products=[asdict(p) for p in selected],
                 catalogue=acquisition.snapshot_ref(root, catalogue), records_sha256=digest(rows))
    folder = directory(root, "enhancements", "sentinel1", "access", create=True)
    dest = folder / digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=folder, prefix=".stage-") as tmp:
            stage = Path(tmp) / dest.name
            stage.mkdir()
            write_json(stage / "records.json", rows)
            for name, raw in payloads.items():
                with (stage / name).open("xb") as out:
                    out.write(raw)
            files = {p.name: acq.hash_file(p) for p in stage.iterdir()}
            write_json(stage / "manifest.json", dict(schema=SCHEMA, identity=ident,
                       identity_sha256=dest.name, files=files))
            verify_manifest(stage, SCHEMA)
            acq.publish_directory(stage, dest)
    acq.check_plain(dest)
    for p in dest.iterdir():
        acq.check_plain(p)
    m = verify_manifest(dest, SCHEMA)
    require(m["identity"] == ident and read_json(dest / "records.json") == rows,
            "Access probe snapshot differs")
    for row in rows:
        if row["metadata_file"] is not None:
            require(m["files"][row["metadata_file"]] == row["metadata_sha256"],
                    "Probe SAFE manifest digest mismatch")
    return dest


def run(root, source, *, selection="first", prompt_auth=False, tokens=None,
        lookup=cdse.lookup, opener=cdse.open_manifest):
    """Explicit metadata-only access probe; no archive path or imagery transfer."""
    root = acq.filesystem_root(Path(root))
    parent, selected, _ = parse_plan(root, source, selection)
    catalogue, catalogue_rows = acquisition.snapshot(root, parent, selected, lookup)
    rows, payloads = [], {}
    for product, cr in zip(selected, catalogue_rows):
        if cr["status"] != "eligible":
            row = _new_record(product)
            row["status"] = "catalogue_blocked"
            raw = None
        else:
            if tokens is None:
                tokens = cdse.Tokens(prompt=prompt_auth)
            row, raw = probe_one(product, tokens, opener)
        rows.append(row)
        if raw is not None:
            payloads[row["metadata_file"]] = raw
    dest = _publish(root, parent, selected, catalogue, rows, payloads)
    return dict(metrics=dict(selected_products=len(selected),
                             catalogue_eligible_products=sum(r["status"] == "eligible" for r in catalogue_rows),
                             valid_xfdu_manifests=sum(r["metadata_sha256"] is not None for r in rows),
                             manifest_access_confirmed=sum(r["status"] == "manifest_access_confirmed" for r in rows),
                             metadata_payload_bytes=sum(r["metadata_payload_bytes"] for r in rows),
                             metadata_byte_cap_per_product=MAX_METADATA_BYTES,
                             verified_archive_products=0, verified_registrations=0,
                             archive_payload_bytes=0),
                digests=dict(scene_plan=parent["scene_plan_sha256"],
                             access_probe=acq.hash_file(dest / "manifest.json")),
                local=dict(access_probe=acq.ordinary_path(dest),
                           catalogue=acq.ordinary_path(catalogue)),
                records=rows)
