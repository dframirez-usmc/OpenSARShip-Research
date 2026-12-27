"""Safe, immutable extraction with byte-level source inventory."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unicodedata
import zipfile

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, read_json, write_json, require
from .acquisition import directory, check_space, sha256

SCHEMA = "opensarship-ossdd-extracted-v1"


def member_key(parts):
    return tuple(unicodedata.normalize("NFC", p).casefold() for p in parts)


def members(zf):
    """Validate all members before extraction; keep native path spelling and names."""
    kinds, spelling, files = {}, {}, {}
    for info in zf.infolist():
        parts = acq.safe_parts(info.filename)
        key = member_key(parts)
        mode = stat.S_IFMT(info.external_attr >> 16)
        if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or info.flag_bits & 1:
            raise ValueError("Unsupported link, special or encrypted OSSDD ZIP member")
        if info.is_dir() and mode == stat.S_IFREG or not info.is_dir() and mode == stat.S_IFDIR:
            raise ValueError("Conflicting OSSDD ZIP member type")
        for n in range(1, len(parts) + 1):
            prefix, raw = key[:n], parts[:n]
            require(spelling.setdefault(prefix, raw) == raw, "Case/Unicode collision in OSSDD archive")
            kind = "directory" if n < len(parts) or info.is_dir() else "file"
            require(kinds.setdefault(prefix, kind) == kind, "File/directory collision in OSSDD archive")
        if not info.is_dir():
            rel = "/".join(parts)
            require(rel not in files, "Duplicate OSSDD archive member")
            files[rel] = info
    require(bool(files), "Empty OSSDD ZIP")
    return dict(sorted(files.items()))


def verify_extracted(dest, archive_sha, expected):
    acq.check_plain(dest)
    require({p.name for p in dest.iterdir()} == {"files", "manifest.json"}, "Unexpected extracted artifact entries")
    path = dest / "manifest.json"
    acq.check_plain(path)
    manifest = read_json(path)
    require(manifest["schema"] == SCHEMA and manifest["archive_sha256"] == archive_sha,
            "Extracted OSSDD archive identity mismatch")
    records = manifest["files"]
    require(manifest["inventory_sha256"] == digest(records), "Extracted inventory fingerprint mismatch")
    require(len(records) == len(expected), "Extracted inventory count mismatch")
    root = dest / "files"
    acq.check_plain(root)
    actual = set()
    for folder, dirs, names in os.walk(root):
        for name in dirs + names:
            acq.check_plain(Path(folder) / name)
        for name in names:
            actual.add((Path(folder) / name).relative_to(root).as_posix())
    require(actual == set(expected), "Unexpected/missing OSSDD source files")
    require([r["relative_path"] for r in records] == list(expected), "Extracted ordered member coverage differs")
    for row in progress(records, total=len(records), desc="Verify OSSDD source files"):
        rel = row["relative_path"]
        info = expected[rel]
        target = root.joinpath(*acq.safe_parts(rel))
        require(target.is_file() and row["member_name"] == info.filename and
                target.stat().st_size == row["size_bytes"] == info.file_size and
                row["crc32"] == f"{info.CRC:08x}" and sha256(target) == row["sha256"],
                f"Extracted OSSDD source differs: {rel}")
    return manifest


def extract(root, archive, source):
    """Only publish a fully verified extraction; no overwrite or source tree edits."""
    parent = directory(root, "enhancements", "ossdd", "source", create=True)
    archive_sha = source["archive_sha256"]
    dest = parent / archive_sha
    with zipfile.ZipFile(archive) as zf:
        expected = members(zf)
        if dest.exists() or dest.is_symlink():
            return dest, verify_extracted(dest, archive_sha, expected)
        check_space(parent, sum(i.file_size for i in expected.values()) + 32 * 1024**2)
        with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
            stage = Path(tmp) / archive_sha
            data = stage / "files"
            data.mkdir(parents=True)
            records = []
            for rel, info in progress(expected.items(), total=len(expected), desc="Extract OSSDD source"):
                target = data.joinpath(*acq.safe_parts(rel))
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                count = 0
                with zf.open(info) as src, target.open("xb") as out:
                    for block in iter(lambda: src.read(acq.CHUNK_SIZE), b""):
                        count += len(block)
                        require(count <= info.file_size, "Extracted member exceeds declared size")
                        h.update(block)
                        out.write(block)
                require(count == info.file_size, "Truncated ZIP member")
                records.append(dict(relative_path=rel, member_name=info.filename, size_bytes=count,
                                    crc32=f"{info.CRC:08x}", sha256=h.hexdigest()))
            manifest = dict(schema=SCHEMA, archive_sha256=archive_sha, files=records,
                            inventory_sha256=digest(records))
            write_json(stage / "manifest.json", manifest)
            verify_extracted(stage, archive_sha, expected)
            acq.publish_directory(stage, dest)
    return dest, manifest
