"""Staged SAFE extraction and strict file-level integrity replay (not geometry)."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
import zipfile

from .. import acquisition as acq
from ..ossdd.acquisition import directory, check_space
from ..products import SENTINEL1_PATTERN, POLARIZATION_MAP, PRODUCT_TYPE_MAP
from ..runtime import progress
from ..split_exports import digest, read_json, require, write_json
from .planning import RESERVE, stamp

SCHEMA = "opensarship-sentinel1-safe-v1"
MAX_MANIFEST_BYTES = 32 * 1024**2
MAX_MEMBERS = 10000
# Bounded pilot-only size. Authoritative uncompressed size is checked before extraction.
MAX_EXTRACT_BYTES = 20_000_000_000


def member_key(parts):
    return tuple(unicodedata.normalize("NFC", p).casefold() for p in parts)


def members(zf, product, *, max_bytes=MAX_EXTRACT_BYTES):
    """Reject unsafe names, special entries, duplicate/colliding paths and wrong SAFE root."""
    require(len(zf.infolist()) <= MAX_MEMBERS, "Too many SAFE ZIP members")
    kinds, spelling, files, explicit = {}, {}, {}, set()
    for entry in zf.infolist():
        require(entry.orig_filename == entry.filename and "\\" not in entry.filename,
                "Invalid ZIP member spelling")
        parts = acq.safe_parts(entry.filename)
        require(parts[0] == product.safe_name, "ZIP member outside exact expected SAFE root")
        key = member_key(parts)
        mode = stat.S_IFMT(entry.external_attr >> 16)
        require(mode in (0, stat.S_IFREG, stat.S_IFDIR) and not entry.flag_bits & 1,
                "Unsupported special/encrypted SAFE ZIP member")
        require(not (entry.is_dir() and mode == stat.S_IFREG or not entry.is_dir() and mode == stat.S_IFDIR),
                "Conflicting ZIP member type")
        require(key not in explicit, "Duplicate SAFE ZIP member")
        explicit.add(key)
        for n in range(1, len(parts)+1):
            prefix, raw = key[:n], parts[:n]
            require(spelling.setdefault(prefix, raw) == raw, "Case/Unicode collision in SAFE ZIP")
            kind = "directory" if n < len(parts) or entry.is_dir() else "file"
            require(kinds.setdefault(prefix, kind) == kind, "File/directory collision in SAFE ZIP")
        if not entry.is_dir():
            require(len(parts) > 1, "Expected SAFE directory")
            files["/".join(parts[1:])] = entry
    require("manifest.safe" in files and files["manifest.safe"].file_size <= MAX_MANIFEST_BYTES,
            "Missing or oversized manifest.safe")
    require(sum(i.file_size for i in files.values()) <= max_bytes, "SAFE uncompressed size exceeds configured bound")
    return dict(sorted(files.items()))


def file_hashes(path, algorithms=("sha256",)):
    h = {a: hashlib.new(a, usedforsecurity=False) for a in algorithms}
    with path.open("rb") as inp:
        for block in iter(lambda: inp.read(acq.CHUNK_SIZE), b""):
            for obj in h.values():
                obj.update(block)
    return {a: obj.hexdigest() for a, obj in h.items()}


def localname(element):
    return element.tag.rsplit("}", 1)[-1]


def children(element, name):
    return [e for e in element.iter() if localname(e) == name]


def texts(element, name):
    return {e.text.strip() for e in children(element, name) if e.text and e.text.strip()}


def direct_texts(element, name):
    return {e.text.strip() for e in element if localname(e) == name and e.text and e.text.strip()}


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    # SAFE timestamps without an explicit suffix are UTC by product convention.
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def parse_manifest_xml(raw):
    """Parse bounded SAFE manifest XML without resolving external references."""
    from defusedxml import ElementTree
    require(len(raw) <= MAX_MANIFEST_BYTES, "Oversized manifest.safe")
    try:
        xml = ElementTree.fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception:
        raise ValueError("Invalid or unsafe manifest.safe XML") from None
    require(localname(xml) == "XFDU", "Expected SAFE XFDU manifest")
    return xml


def manifest_identity(xml, product):
    """Validate packaging identity independently of local measurement files."""
    match = SENTINEL1_PATTERN.fullmatch(product.scene_id)
    require(match is not None, "Expected full product name")
    platform = children(xml, "platform")
    require(len(platform) == 1 and {v.upper() for v in direct_texts(platform[0], "familyName")} == {"SENTINEL-1"} and
            direct_texts(platform[0], "number") == {match["satellite"][-1]}, "SAFE platform identity mismatch")
    product_type = PRODUCT_TYPE_MAP[match["product_code"]]
    mode = match["acquisition_mode"]
    polarizations = list(POLARIZATION_MAP[match["polarization_code"]])
    require(texts(xml, "productType") == {product_type} and texts(xml, "mode") == {mode},
            "SAFE product type or acquisition mode mismatch")
    require(texts(xml, "transmitterReceiverPolarisation") == set(polarizations), "SAFE polarization mismatch")
    periods = children(xml, "acquisitionPeriod")
    require(len(periods) == 1, "Missing or ambiguous SAFE acquisition period")
    timing = {}
    for field, key in (("startTime","start_time"), ("stopTime","stop_time")):
        values = texts(periods[0], field)
        require(len(values) == 1, "Missing or ambiguous SAFE sensing time")
        try:
            dt = timestamp(next(iter(values)))
        except (ValueError, OverflowError):
            raise ValueError("Invalid SAFE sensing time") from None
        require(0 <= (dt-stamp(match[key])).total_seconds() < 1, "SAFE sensing time differs from exact name")
        timing[field] = dt.isoformat()
    orbits = {e.text.strip() for e in children(xml, "orbitNumber") if e.get("type") == "start" and e.text}
    require(len(orbits) == 1 and next(iter(orbits)).isdigit() and
            int(next(iter(orbits))) == int(match["absolute_orbit"]), "SAFE absolute orbit mismatch")
    take = texts(xml, "missionDataTakeID")
    if take:
        require(len(take) == 1 and next(iter(take)).isdigit() and
                int(next(iter(take))) == int(match["data_take_id"], 16), "SAFE data-take identity mismatch")
    return dict(platform=match["satellite"], product_type=product_type, mode=mode, polarizations=polarizations,
                absolute_orbit=int(match["absolute_orbit"]), mission_data_take_id=int(next(iter(take))) if take else None, **timing)


def manifest_evidence(data, product, inventory):
    """Validate packaging identity and each declared asset against extracted files."""
    path = data / "manifest.safe"
    require(path.stat().st_size <= MAX_MANIFEST_BYTES, "Oversized manifest.safe")
    xml = parse_manifest_xml(path.read_bytes())
    return inventory_evidence(xml, product, inventory,
                              lambda rel, alg: file_hashes(data.joinpath(*acq.safe_parts(rel)), (alg,))[alg])


def inventory_evidence(xml, product, inventory, read_hash=None):
    """Verify declared asset references against a local or archive-streamed inventory."""
    identity = manifest_identity(xml, product)
    indexed = {r["relative_path"]: r for r in inventory}
    refs = {}
    for stream in children(xml, "byteStream"):
        locations = children(stream, "fileLocation")
        require(len(locations) == 1, "Ambiguous SAFE byteStream location")
        href = locations[0].get("href", "")
        if href.startswith("./"):
            href = href[2:]
        require("\\" not in href, "Invalid SAFE asset path")
        rel = "/".join(acq.safe_parts(href))
        require(rel in indexed and rel not in refs and rel != "manifest.safe", "Missing or duplicate SAFE asset reference")
        row = indexed[rel]
        size = stream.get("size")
        if size is not None:
            require(size.isdigit() and int(size) == row["size_bytes"], "SAFE declared asset size mismatch")
        declared = []
        for c in children(stream, "checksum"):
            alg = (c.get("checksumName") or "").lower().replace("-", "")
            value = (c.text or "").strip().lower()
            require(alg in ("md5","sha1","sha256") and re.fullmatch("[0-9a-f]{%s}" % {"md5":32,"sha1":40,"sha256":64}[alg], value),
                    "Unsupported or invalid SAFE manifest checksum")
            actual = row.get("hashes", {}).get(alg)
            if actual is None:
                require(read_hash is not None, "Manifest checksum absent from inventory")
                actual = read_hash(rel, alg)
            require(actual == value, "SAFE manifest asset checksum mismatch")
            declared.append(dict(algorithm=alg, value=value))
        refs[rel] = dict(relative_path=rel, declared_size=int(size) if size is not None else None,
                         checksums=sorted(declared, key=lambda x:(x["algorithm"],x["value"])))
    # GRD has one measurement per polarization; SLC can have several
    # sub-swaths. Require every referenced measurement's matching annotations,
    # calibration and noise, with no missing expected polarization.
    measures = [r for r in refs if r.startswith("measurement/") and
                "/" not in r[len("measurement/"):] and r.lower().endswith((".tiff", ".tif"))]
    expected_pols = {p.lower() for p in identity["polarizations"]}
    by_pol = {p: [] for p in expected_pols}
    for rel in measures:
        stem = Path(rel).stem
        pols = [p for p in expected_pols if f"-{p}-" in stem.lower()]
        require(len(pols) == 1, "Unexpected or ambiguous SAFE measurement polarization")
        by_pol[pols[0]].append(rel)
        for companion in ("annotation/" + stem + ".xml",
                          "annotation/calibration/calibration-" + stem + ".xml",
                          "annotation/calibration/noise-" + stem + ".xml"):
            require(companion in refs and indexed[companion]["size_bytes"] > 0,
                    "Missing required SAFE measurement annotation/calibration/noise")
        require(indexed[rel]["size_bytes"] > 0, "Empty SAFE measurement")
    for pol, paths in by_pol.items():
        require(bool(paths) and (identity["product_type"] != "GRD" or len(paths) == 1),
                f"Missing or ambiguous required {pol.upper()} SAFE asset")
    return dict(**identity, references=[refs[k] for k in sorted(refs)],
                unreferenced_files=sorted(set(indexed)-set(refs)-{"manifest.safe"}))


def verify(dest, archive, product, archive_sha256, expected_inventory=None):
    acq.check_plain(dest)
    require({p.name for p in dest.iterdir()} == {product.safe_name, "manifest.json"}, "Unexpected SAFE artifact entries")
    mp = dest / "manifest.json"
    acq.check_plain(mp)
    manifest = read_json(mp)
    require(manifest["schema"] == SCHEMA and manifest["archive_sha256"] == archive_sha256 and
            manifest["scene_id"] == product.scene_id and manifest["uuid"] == product.uuid,
            "SAFE source identity mismatch")
    records = manifest["files"]
    inv = digest(records)
    require(manifest["inventory_sha256"] == inv and (expected_inventory is None or inv == expected_inventory),
            "SAFE inventory fingerprint mismatch")
    data = dest / product.safe_name
    acq.check_plain(data)
    actual = set()
    for folder, dirs, names in os.walk(data, followlinks=False):
        for name in dirs + names:
            acq.check_plain(Path(folder) / name)
        for name in names:
            actual.add((Path(folder)/name).relative_to(data).as_posix())
    with zipfile.ZipFile(archive) as zf:
        expected = members(zf, product)
    require(actual == set(expected) and [r["relative_path"] for r in records] == list(expected),
            "SAFE file coverage differs from archive")
    for row in progress(records, total=len(records), desc="Verify SAFE files"):
        rel = row["relative_path"]
        path = data.joinpath(*acq.safe_parts(rel))
        info = expected[rel]
        require(path.is_file() and path.stat().st_size == row["size_bytes"] == info.file_size and
                row["crc32"] == f"{info.CRC:08x}" and row["member_name"] == info.filename and
                file_hashes(path) == row["hashes"], "SAFE extracted file mismatch: " + rel)
    evidence = manifest_evidence(data, product, records)
    require(evidence == manifest["safe_evidence"], "SAFE manifest evidence changed")
    return manifest


def extract(root, archive, product, archive_sha256):
    """Verify CRC while extracting, then verify each published asset and manifest reference."""
    parent = directory(root, "enhancements", "sentinel1", "safe", create=True)
    dest = parent / archive_sha256
    with zipfile.ZipFile(archive) as zf:
        expected = members(zf, product)
        if dest.exists() or dest.is_symlink():
            return dest, verify(dest, archive, product, archive_sha256)
        check_space(parent, sum(i.file_size for i in expected.values()) + RESERVE)
        with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
            stage = Path(tmp) / archive_sha256
            data = stage / product.safe_name
            data.mkdir(parents=True)
            records = []
            for rel, info in progress(expected.items(), total=len(expected), desc="Extract SAFE files"):
                path = data.joinpath(*acq.safe_parts(rel))
                path.parent.mkdir(parents=True, exist_ok=True)
                h, count = hashlib.sha256(), 0
                with zf.open(info) as src, path.open("xb") as out:
                    for block in iter(lambda: src.read(acq.CHUNK_SIZE), b""):
                        count += len(block)
                        require(count <= info.file_size, "ZIP exceeds declared member size")
                        out.write(block)
                        h.update(block)
                require(count == info.file_size, "ZIP member length mismatch")
                records.append(dict(relative_path=rel, member_name=info.filename, size_bytes=count,
                                    crc32=f"{info.CRC:08x}", hashes={"sha256":h.hexdigest()}))
            evidence = manifest_evidence(data, product, records)
            manifest = dict(schema=SCHEMA, scene_id=product.scene_id, uuid=product.uuid,
                            archive_sha256=archive_sha256, files=records, inventory_sha256=digest(records),
                            safe_evidence=evidence)
            write_json(stage/"manifest.json", manifest)
            verify(stage, archive, product, archive_sha256)
            acq.publish_directory(stage, dest)
    return dest, manifest


MAX_ARCHIVE_AUDIT_BYTES = 50_000_000_000
ARCHIVE_INVENTORY_SCHEMA = "opensarship-sentinel1-archive-inventory-v1"


def audit_archive(archive, product, archive_sha256):
    """CRC and hash every uncompressed member in place, without extracting TIFFs."""
    records = []
    raw = None
    with zipfile.ZipFile(archive) as zf:
        expected = members(zf, product, max_bytes=MAX_ARCHIVE_AUDIT_BYTES)
        # Check the small original manifest first; compute only SHA-256 and
        # checksum algorithms declared for each member (avoids extra full-data
        # digest passes on large complex SLC measurement rasters).
        xml = parse_manifest_xml(zf.read(expected["manifest.safe"]))
        manifest_identity(xml, product)
        declared_algorithms = {}
        for stream in children(xml, "byteStream"):
            loc = children(stream, "fileLocation")
            if len(loc) != 1:
                continue
            href = loc[0].get("href", "")
            href = href[2:] if href.startswith("./") else href
            if href in expected:
                declared_algorithms[href] = {(c.get("checksumName") or "").lower().replace("-","")
                    for c in children(stream,"checksum")} & {"md5","sha1","sha256"}
        for rel, info in progress(expected.items(), total=len(expected), desc="Audit SAFE ZIP members"):
            algs = {a: hashlib.new(a, usedforsecurity=False) for a in sorted({"sha256"}|declared_algorithms.get(rel,set()))}
            count = 0
            manifest_bytes = bytearray() if rel == "manifest.safe" else None
            with zf.open(info) as src:
                for block in iter(lambda: src.read(acq.CHUNK_SIZE), b""):
                    count += len(block)
                    require(count <= info.file_size, "ZIP exceeds declared member size")
                    for h in algs.values():
                        h.update(block)
                    if manifest_bytes is not None:
                        manifest_bytes.extend(block)
            require(count == info.file_size, "ZIP member length mismatch")
            if manifest_bytes is not None:
                raw = bytes(manifest_bytes)
            records.append(dict(relative_path=rel, member_name=info.filename, size_bytes=count,
                                crc32=f"{info.CRC:08x}", hashes={a:h.hexdigest() for a,h in algs.items()}))
    require(raw is not None, "Missing manifest.safe")
    evidence = inventory_evidence(parse_manifest_xml(raw), product, records)
    return dict(schema=ARCHIVE_INVENTORY_SCHEMA, scene_id=product.scene_id, uuid=product.uuid,
                archive_sha256=archive_sha256, files=records, inventory_sha256=digest(records),
                safe_evidence=evidence)
