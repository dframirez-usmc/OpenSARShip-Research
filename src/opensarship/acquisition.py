#!/usr/bin/env python3
"""Acquire and normalize OpenSARShip ZIP/RAR distributions (Python 3.9+).

Default sources: parts 1 and 2, and standalone uint8 JPEGs. RAR extraction
requires rarfile >= 4.2 plus a working decompression backend (e.g. 7-Zip).
Original downloads are retained. All selected sources must succeed before
publication. Run from any working directory; use a fresh dataset/report directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import gzip
import subprocess
import tempfile
import json
import os
import re
import shutil
import stat
import sys
import unicodedata
import zlib
from contextlib import contextmanager
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath, PureWindowsPath
from tqdm.auto import tqdm

def progress(iterable, **kwargs):
    return tqdm(iterable, unit="item", mininterval=1, leave=True, **kwargs)

BASE_URL = "https://opensar.sjtu.edu.cn/openSAR/"
ARCHIVES = (
    "OpenSARShip_1.zip",
    "OpenSARShip_2.zip",
    "OpenSARShip_original_zip.zip",
    "OpenSARShip_uint8.zip",
)
CHUNK_SIZE = 1024 * 1024
VERSION = "0.7.0"
# Empirical local reference, not publisher-authenticated hashes.
REFERENCE = {'OpenSARShip_1.zip': {'sha256': '26dc49802b25a9ef3a07b0c52a1f9d5634788b3908c2ee9df8cbc8caf282531b', 'files': 34161, 'nested': 41}, 'OpenSARShip_2.zip': {'sha256': '79d6746ae31bc34284064737d3347597962c77a31e83cf8d1936421f801433d8', 'files': 58860, 'nested': 46}, 'OpenSARShip_uint8.zip': {'sha256': '8f1e2dcfa4d40cd3a1b24491d0713a9a4b1e09804b9ed1ca6095eef315204fcf', 'files': 26679, 'nested': 0}, 'OpenSARShip_original_zip.zip': {'sha256': 'c55e5596788bff619723b94ed7b717277d9e7883e3366c400a53503cf4eaa276', 'files': 93021, 'nested': 87}}



def windows_extended_path(path):
    """Convert a normalized absolute Windows path to the extended namespace.

    PureWindowsPath makes the conversion independently testable on Linux.
    Call only on a resolved root, never on untrusted ZIP member strings.
    """
    p = PureWindowsPath(path)
    value = str(p)
    if value.startswith('\\\\?\\'):
        return value
    if value.startswith('\\\\.\\') or not p.is_absolute() or '..' in p.parts:
        raise ValueError(f"Expected a normalized absolute Windows path: {path}")
    if value.startswith('\\\\'):
        return '\\\\?\\UNC\\' + value[2:]
    return '\\\\?\\' + value


def filesystem_root(path):
    resolved = path.resolve()
    return Path(windows_extended_path(resolved)) if os.name == 'nt' else resolved


def filesystem_path(path):
    """Use extended-length Windows paths for trusted filesystem operations.

    Do not resolve symlinks: manifest validation must still see reparse points.
    Call with a trusted local path, not an unchecked archive member.
    """
    path=Path(path).absolute()
    return Path(windows_extended_path(path)) if os.name=="nt" else path



def resolved_within(path, parent):
    """Compare resolved filesystem locations in the same path namespace.

    Windows resolve() can preserve the extended-length prefix on one operand
    but omit it on another. Normalize both resolved Windows paths before
    comparing components; do not resolve by string prefix or bypass symlinks.
    The original paths remain available for extended-length filesystem I/O.
    """
    def comparable(value):
        resolved = value.resolve()
        if isinstance(resolved, PureWindowsPath):
            return PureWindowsPath(windows_extended_path(resolved))
        return resolved

    return comparable(path).is_relative_to(comparable(parent))


def ordinary_path(path):
    """Strip the Windows API namespace from display-only paths."""
    value = str(path)
    if value.startswith('\\\\?\\UNC\\'):
        return '\\\\' + value[8:]
    if value.startswith('\\\\?\\'):
        return value[4:]
    return value


def path_units(path):
    return len(ordinary_path(path).encode('utf-16-le', errors='surrogatepass')) // 2


def log(message):
    print(message, flush=True)


def atomic_json(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def check_zip(path):
    # Validate the central directory. Member CRCs are checked while extracting.
    with zipfile.ZipFile(path) as zf:
        zf.infolist()


def confirm_download(names, *, assume_yes=False):
    """Confirm once for the selected missing archives, never for cached/offline runs."""
    if not names:
        return True
    log('\nWARNING: You are about to download original OpenSARShip data from the Shanghai Jiao Tong University website.')
    log(f'Source: {BASE_URL}')
    log('Archives to download: ' + ', '.join(names))
    log('This is a large download which may take an hour or more, depending on your connection.')
    if assume_yes:
        log('Download explicitly authorized by --yes.')
        return True
    try:
        return input('Proceed with download? [y/N]: ').strip().casefold() in ('y', 'yes')
    except EOFError:
        log('No interactive confirmation received. Use --yes for an authorized unattended download.')
        return False


def download(name, downloads, offline=False, attempts=3, *, expected_sha256=None):
    path = downloads / name
    if path.exists():
        check_zip(path)
        log(f"Existing download: {name}")
        log(f"Archive size: {path.stat().st_size:,} bytes")
        return path
    if offline:
        raise FileNotFoundError(f"Required local archive missing: {name}")
    temp_dir = downloads / "temp"
    temp_dir.mkdir(exist_ok=True); check_plain(temp_dir)
    partial = temp_dir / (name + ".part")
    if partial.exists() or partial.is_symlink():
        check_plain(partial)
        if not partial.is_file(): raise ValueError(f"Unexpected partial archive path: {partial}")
        partial.unlink()
    for attempt in range(1, attempts + 1):
        try:
            log(f"Downloading: {name} (attempt {attempt} of {attempts})")
            request = urllib.request.Request(BASE_URL + name, headers={
                "User-Agent": "OpenSARShip-research-setup/1.0",
                "Accept-Encoding": "identity",
            })
            with urllib.request.urlopen(request, timeout=90) as response:
                length = response.headers.get("Content-Length")
                total = int(length) if length and length.isdigit() else None
                received = 0
                with partial.open("wb") as f, tqdm(total=total,unit="B",unit_scale=True,desc=name,mininterval=1) as bar:
                    while True:
                        block = response.read(CHUNK_SIZE)
                        if not block:
                            break
                        f.write(block)
                        received += len(block)
                        bar.update(len(block))
                if total is not None and received != total:
                    raise IOError(f"Incomplete response: {received:,} of {total:,} bytes")
            check_zip(partial)
            if expected_sha256 and hash_file(partial) != expected_sha256:
                raise IOError(f"Downloaded archive does not match pinned SHA-256: {name}")
            partial.replace(path)
            log(f"Download complete: {name}")
            log(f"Bytes downloaded: {received:,}")
            return path
        except Exception as exc:
            partial.unlink(missing_ok=True)
            log(f"Download attempt failed: {exc}")
            if attempt == attempts:
                raise
            time.sleep(2 ** attempt)


def safe_member(info):
    """Return path components, rejecting traversal, links and special files."""
    raw = info.orig_filename.replace("\\", "/")
    p = PurePosixPath(raw)
    if (not raw or not p.parts or p.is_absolute() or "\x00" in raw
            or any(part == ".." for part in p.parts)
            or any(":" in part for part in p.parts)):
        raise ValueError(f"Unsafe ZIP member path: {info.orig_filename!r}")
    mode = (info.external_attr >> 16) & 0xFFFF
    kind = stat.S_IFMT(mode) if info.create_system == 3 else 0
    if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ValueError(f"Unsupported ZIP member type: {info.filename!r}")
    if os.name == "nt":
        for part in p.parts:
            if (part.endswith((".", " ")) or re.search(r'[<>"|?*\x00-\x1f]', part)
                    or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", part.split(".")[0])):
                raise ValueError(f"Windows-incompatible ZIP member: {info.filename!r}")
    return p.parts


def fingerprint(path):
    s = path.stat()
    return {"size_bytes": s.st_size, "mtime_ns": s.st_mtime_ns}


def sha256_archive(path, verbose=True):
    """Hash the complete compressed archive, without loading it into memory."""
    before = fingerprint(path)
    digest = hashlib.sha256()
    read = 0
    last = time.monotonic()
    if verbose:
        log(f"Calculating SHA-256: {path.name}")
    with path.open("rb") as f:
        while True:
            block = f.read(CHUNK_SIZE)
            if not block:
                break
            digest.update(block)
            read += len(block)
            if verbose and time.monotonic() - last >= 10:
                log(f"Bytes hashed: {read:,} of {before['size_bytes']:,}")
                last = time.monotonic()
    if read != before["size_bytes"] or fingerprint(path) != before:
        raise IOError(f"Archive changed while hashing: {path.name}")
    value = digest.hexdigest()
    if verbose:
        log(f"SHA-256: {value}")
    return {"archive": path.name, **before, "sha256": value}


def write_checksums(reports, records):
    """Standard sha256sum format and a machine-readable CSV."""
    output = reports / "download_checksums.sha256"
    temp = output.with_suffix(".sha256.tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as f:
        for record in records:
            f.write(f"{record['sha256']}  {record['archive']}\n")
    temp.replace(output)
    output = reports / "download_checksums.csv"
    temp = output.with_suffix(".csv.tmp")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["archive", "size_bytes", "mtime_ns", "sha256"])
        writer.writeheader()
        writer.writerows(records)
    temp.replace(output)


def cleanup_owned(path):
    """Best-effort cleanup, never mask the original extraction exception."""
    for attempt in range(3):
        try:
            if path.exists():
                shutil.rmtree(path)
            return True
        except OSError as exc:
            if attempt == 2:
                log(f"Cleanup warning: temporary or incomplete directory retained: {path}")
                log(f"Reason: {exc}")
                return False
            time.sleep(1 + attempt)
    return False


def walk_sorted(root, onerror=None, exclude_root_temp=False):
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=onerror):
        if exclude_root_temp and Path(folder) == root:
            dirs[:] = [name for name in dirs if name.casefold() != "temp"]
        dirs.sort(key=lambda x: (x.casefold(), x))
        files.sort(key=lambda x: (x.casefold(), x))
        yield Path(folder), dirs, files


def write_inventory(dataset, reports, final_dataset=None):
    """Stream every discovered directory and file to CSV; do not load into RAM."""
    output = reports / "dataset_inventory.csv"
    temp = output.with_suffix(".csv.tmp")
    counts = Counter()
    extensions = Counter()
    sources = {}
    errors = []
    max_path_units = long_paths = 0
    rar_archives = []
    zip_archives = []
    def walk_error(exc):
        errors.append(str(exc))
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "relative_path", "parent_path", "name", "entry_type", "extension",
            "size_bytes", "depth", "source_archive", "status", "absolute_path_utf16_units",
        ])
        writer.writeheader()
        for folder, dirs, files in progress(walk_sorted(dataset, walk_error, exclude_root_temp=False), desc="Inventory directories"):
            for name in dirs + files:
                path = folder / name
                rel = path.relative_to(dataset)
                length = path_units((final_dataset or dataset) / rel)
                max_path_units = max(max_path_units, length)
                long_paths += length >= 260
                ext = ""
                size = ""
                status = "ok"
                try:
                    st = path.lstat()
                    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                        kind = "symlink"
                    elif stat.S_ISDIR(st.st_mode):
                        kind = "directory"
                    elif stat.S_ISREG(st.st_mode):
                        kind = "file"
                        size = st.st_size
                        ext = path.suffix.lower()
                    else:
                        kind = "other"
                except OSError as exc:
                    kind, status = "unknown", str(exc)
                    errors.append(str(exc))
                source = rel.parts[0] if len(rel.parts) > 1 or kind == "directory" else "(dataset root)"
                writer.writerow({
                    "relative_path": rel.as_posix(),
                    "parent_path": rel.parent.as_posix(), "name": name,
                    "entry_type": kind, "extension": ext, "size_bytes": size,
                    "depth": len(rel.parts), "source_archive": source, "status": status,
                    "absolute_path_utf16_units": length,
                })
                counts[kind] += 1
                bucket = sources.setdefault(source, Counter())
                bucket[kind] += 1
                if kind == "file":
                    counts["file_bytes"] += size
                    bucket["file_bytes"] += size
                    extensions[ext or "(no extension)"] += 1
                    if ext in (".rar", ".zip"):
                        (rar_archives if ext == ".rar" else zip_archives).append({"relative_path": rel.as_posix(), "size_bytes": size})
                entries = sum(counts[k] for k in ("file", "directory", "symlink", "other", "unknown"))
            # Prune Windows directory junctions/reparse points as well as symlinks.
            for name in dirs[:]:
                try:
                    if is_link(folder / name):
                        dirs.remove(name)
                except OSError as exc:
                    dirs.remove(name)
                    errors.append(str(exc))
    temp.replace(output)
    return {"counts": dict(counts), "files_by_extension": dict(sorted(extensions.items())),
            "by_source_archive": {k: dict(v) for k, v in sources.items()}, "inventory_errors": errors,
            "max_absolute_path_utf16_units": max_path_units, "paths_at_least_260_units": long_paths,
            "remaining_rar_archives": rar_archives, "remaining_zip_archives": zip_archives}




DEFAULT_SOURCES = ('1', '2', 'uint8')
SOURCE_NAMES = dict(zip(('1', '2', 'original', 'uint8'), ARCHIVES))
ARCHIVE_EXTS = {'.zip', '.rar'}
LAYOUT = 'normalized-v1.4'
SCENE = re.compile(r'^S1[ABCD]_[A-Z0-9_]+_\d{8}T\d{6}_\d{8}T\d{6}_\d{6}_[A-F0-9]{6}_[A-F0-9]{4}$', re.I)
COPY_SUFFIX = re.compile(r'\s*\(\d+\)\s*$')
CANONICAL = {
    'opensarship1': 'OpenSARShip_1', 'opensarship2': 'OpenSARShip_2',
    'opensarshipuint8': 'OpenSARShip_uint8', 'opensarship': 'OpenSARShip',
    'opensarshiporiginalzip': 'OpenSARShip_original_zip',
    'patch': 'Patch', 'patchcal': 'Patch_Cal', 'patchrgb': 'Patch_RGB',
    'patchuint8': 'Patch_Uint8',
}


def normalize_dir(name):
    """Normalize directory names only; preserve Sentinel-1 identifier syntax."""
    name = COPY_SUFFIX.sub('', unicodedata.normalize('NFC', name).strip())
    if SCENE.fullmatch(name):
        return name.upper()
    key = re.sub(r'[\s_]+', '', name).casefold()
    if key in CANONICAL:
        return CANONICAL[key]
    # Deliberately preserve punctuation and non-Latin text; normalize whitespace/case.
    name = re.sub(r'\s+', '_', name)
    name = '_'.join(token[:1].upper() + token[1:].lower() for token in name.split('_'))
    if not name or name in ('.', '..'):
        raise ValueError('Directory normalization produced an empty or unsafe name')
    return name


def safe_parts(raw):
    """Portable path validation, also on Linux so archives remain Windows-safe."""
    if not isinstance(raw, str):
        raise ValueError('Non-text archive member name')
    raw = raw.replace('\\', '/')
    parts = raw.rstrip('/').split('/')
    if not raw or raw.startswith('/') or any(p in ('', '.', '..') for p in parts):
        raise ValueError(f'Unsafe archive path: {raw!r}')
    for p in parts:
        if (p.endswith(('.', ' ')) or re.search(r'[<>:"|?*\x00-\x1f]', p)
                or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', p.split('.')[0])):
            raise ValueError(f'Windows-incompatible archive member: {raw!r}')
    return tuple(parts)


def is_link(path):
    st = path.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def check_plain(path):
    if is_link(path):
        raise ValueError(f'Symbolic link or reparse point is not permitted: {ordinary_path(path)}')


def hash_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(CHUNK_SIZE), b''):
            h.update(b)
    return h.hexdigest()


@contextmanager
def open_archive(path, sevenzip=None):
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as f:
            members = []
            for info in f.infolist():
                safe_member(info)
                members.append((info, info.orig_filename, info.is_dir() or info.filename.endswith('\\'), info.file_size, info.CRC))
            yield f, members
    else:
        try:
            import rarfile
        except ImportError as exc:
            raise RuntimeError('RAR support requires: python -m pip install "rarfile>=4.2,<5" and 7-Zip or UnRAR') from exc
        if not sevenzip:
            raise RuntimeError('RAR encountered without verified 7-Zip backend')
        rarfile.SEVENZIP_TOOL = sevenzip
        rarfile.tool_setup(unrar=False, unar=False, bsdtar=False, sevenzip=True, sevenzip2=False, force=True)
        with rarfile.RarFile(str(path), errors='strict', crc_check=True) as f:
            if f.needs_password() or len(f.volumelist()) != 1:
                raise ValueError('Encrypted or multipart RAR archives require separate review')
            members = []
            for info in f.infolist():
                if info.is_symlink() or getattr(info, 'file_redir', None) or not (info.is_file() or info.is_dir()):
                    raise ValueError(f'Unsupported RAR member type: {info.filename!r}')
                members.append((info, info.filename, info.is_dir(), info.file_size, info.CRC))
            yield f, members


def plan_members(members, target, primary=False):
    """Remove only a single common wrapper that corresponds to the target.

    A single representation directory (e.g. Patch) is not a redundant wrapper.
    The combined archive's two independent branches are retained.
    """
    raw = [(info, safe_parts(name), is_dir, size, crc) for info, name, is_dir, size, crc in members]
    roots = {parts[0] for _, parts, _, _, _ in raw}
    strip = False
    if len(roots) == 1 and raw:
        wrapper = next(iter(roots))
        root_is_dir = all(len(p) > 1 or d for _, p, d, _, _ in raw)
        aliases = {target.name}
        if primary and target.name == 'OpenSARShip_uint8':
            aliases.add('OpenSARShip')
        strip = root_is_dir and normalize_dir(wrapper) in aliases
    planned, dirs, kinds, original_dirs = [], {}, {}, {}
    for info, parts, is_dir, size, crc in raw:
        relative = parts[1:] if strip else parts
        if not relative:
            continue
        dparts = relative if is_dir else relative[:-1]
        norm = tuple(normalize_dir(p) for p in dparts)
        for p in norm:
            safe_parts(p)
        # Detect multiple raw directory spellings collapsing to the same path.
        for n in range(1, len(norm)+1):
            canonical = tuple(p.casefold() for p in norm[:n])
            original = relative[:n]
            if canonical in original_dirs and original_dirs[canonical] != original:
                raise ValueError(f'Directory normalization collision: {original_dirs[canonical]} versus {original}')
            original_dirs[canonical] = original
            if kinds.get(canonical) == 'file':
                raise ValueError(f'File/directory collision: {relative}')
            kinds[canonical] = 'directory'
            source_prefix = parts[:n + int(strip)]
            dirs['/'.join(source_prefix)] = '/'.join(norm[:n])
        out = norm if is_dir else norm + (relative[-1],)
        key = tuple(p.casefold() for p in out)
        if not is_dir:
            if key in kinds:
                raise ValueError(f'Duplicate or conflicting archive member: {relative}')
            kinds[key] = 'file'
        planned.append((info, '/'.join(parts), out, is_dir, size, crc))
    return planned, dirs, next(iter(roots)) if strip else None


def csv_report(path, fields, rows):
    temp = path.with_suffix(path.suffix + '.tmp')
    with temp.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
    temp.replace(path)


def sevenzip_install_candidates():
    """Known CLI installation locations; never install software or edit user PATH."""
    if os.name == 'nt':
        system_drive = os.environ.get('SystemDrive', 'C:')
        roots = [os.environ.get(k) for k in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)')]
        roots += [system_drive + r'\Program Files', system_drive + r'\Program Files (x86)']
        if os.environ.get('LOCALAPPDATA'):
            roots.append(str(Path(os.environ['LOCALAPPDATA']) / 'Programs'))
        for root in filter(None, roots):
            yield Path(root) / '7-Zip' / '7z.exe'
    else:
        # Homebrew (Apple Silicon and Intel), MacPorts, and common Linux locations.
        for root in ('/opt/homebrew/bin', '/usr/local/bin', '/opt/local/bin', '/usr/bin', '/bin'):
            for name in ('7zz', '7z'):
                yield Path(root) / name


def check_sevenzip(explicit=None):
    """Discover a RAR-capable CLI, validate it, and register it for this process."""
    try:
        import rarfile
    except ImportError as exc:
        raise RuntimeError('Install repository dependencies: python -m pip install -r requirements.txt') from exc
    if explicit:
        candidates = [('explicit --sevenzip', explicit)]
    else:
        candidates = [('PATH', shutil.which(n)) for n in ('7z', '7zz', '7z.exe')]
        candidates += [('standard installation', p) for p in sevenzip_install_candidates()]
    checked, errors = set(), []
    for origin, candidate in candidates:
        if not candidate:
            continue
        try:
            path = Path(candidate).expanduser().resolve()
            exe = str(path)
            key = os.path.normcase(exe)
            if key in checked:
                continue
            checked.add(key)
            if not path.is_file():
                errors.append(f'{exe}: executable not found')
                continue
            log(f'Checking 7-Zip ({origin}): {exe}')
            result = subprocess.run([exe, 'i'], capture_output=True, text=True, errors='replace', timeout=30)
            if result.returncode:
                raise RuntimeError(f'7-Zip information command returned exit code {result.returncode}')
            if not re.search(r'(?im)^.*\bRar(?:5)?\b.*$', result.stdout):
                raise RuntimeError('7-Zip does not advertise RAR support')
            rarfile.SEVENZIP_TOOL = exe
            rarfile.tool_setup(unrar=False, unar=False, bsdtar=False, sevenzip=True, sevenzip2=False, force=True)
            # Modify only this Python process (and its children). No shell/profile/registry edits.
            directory = str(path.parent)
            current_path = os.environ.get('PATH', '')
            path_entries = {os.path.normcase(os.path.normpath(x.strip('"'))) for x in current_path.split(os.pathsep) if x}
            if os.path.normcase(os.path.normpath(directory)) not in path_entries:
                os.environ['PATH'] = directory + (os.pathsep + current_path if current_path else '')
                log(f'Added 7-Zip directory to process PATH: {directory}')
            log(f'7-Zip RAR backend: {exe} — PASSED')
            return exe
        except Exception as exc:
            errors.append(f'{candidate}: {exc}')
    detail = '\n'.join('  - ' + error for error in errors) or '  - No executable found on PATH or in standard locations.'
    raise RuntimeError('7-Zip with RAR support is required. Install from https://www.7-zip.org/; '
                       'standard installation locations are searched automatically. '
                       'For custom locations, supply --sevenzip /absolute/path/to/7z or add its directory to PATH. '
                       'Then run python scripts/setup_data.py (optionally with --sevenzip PATH).\n'
                       'Discovery/validation results:\n' + detail)


class Setup:
    def __init__(self, root, dataset, final_dataset, reports, args):
        self.root, self.dataset, self.final_dataset, self.reports, self.args = root, dataset, final_dataset, reports, args
        self.records = {}
        self.results = []

    def rel(self, path):
        if path == self.dataset or self.dataset in path.parents:
            return (self.final_dataset / path.relative_to(self.dataset)).relative_to(self.root).as_posix()
        return path.relative_to(self.root).as_posix()

    def extract(self, source, target, primary=False):
        check_plain(source)
        hashed = sha256_archive(source, verbose=False)
        signature = fingerprint(source)
        owned = False
        try:
            with open_archive(source, self.args.sevenzip) as (archive, members):
                planned, dirs, wrapper = plan_members(members, target, primary)
                if not any(not item[3] for item in planned):
                    raise ValueError(f'Archive has no regular file members: {source.name}')
                total = sum(size for _, _, _, d, size, _ in planned if not d)
                lengths = [path_units(target.joinpath(*out)) for _, _, out, _, _, _ in planned]
                longest = max(lengths, default=path_units(target))
                long_count = sum(x >= 260 for x in lengths)
                log(f'Extracting: {source.name}')
                log(f'Archive entries: {len(members):,}')
                log(f'Uncompressed size: {total:,} bytes')
                if wrapper:
                    log(f'Redundant root wrapper removed: {wrapper}')
                if long_count:
                    log(f'WARNING — {long_count:,} destination paths reach/exceed Windows MAX_PATH (260 UTF-16 units).')
                    log(f'Maximum destination path length: {longest:,}; extended paths remain enabled on Windows.')
                if total > shutil.disk_usage(target.parent).free:
                    raise OSError('Insufficient free disk space for archive')
                target.mkdir(exist_ok=False)
                owned = True
                files = []
                for i, (info, raw, out, is_dir, size, crc) in enumerate(progress(planned, desc=f"Extracting {source.name}"), 1):
                    dest = target.joinpath(*out)
                    if is_dir:
                        dest.mkdir(parents=True, exist_ok=True)
                    else:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        digest = hashlib.sha256()
                        written = checksum = 0
                        with archive.open(info) as inp, dest.open('xb') as f:
                            for b in iter(lambda: inp.read(CHUNK_SIZE), b''):
                                f.write(b)
                                digest.update(b)
                                checksum = zlib.crc32(b, checksum)
                                written += len(b)
                        if written != size or dest.stat().st_size != size or (crc is not None and checksum & 0xffffffff != crc):
                            raise IOError(f'Extracted member size/CRC mismatch: {raw}')
                        files.append({'member': raw, 'path': '/'.join(out), 'size_bytes': size, 'sha256': digest.hexdigest()})
            if fingerprint(source) != signature or hashed['size_bytes'] != signature['size_bytes'] or hashed['mtime_ns'] != signature['mtime_ns']:
                raise IOError('Source archive changed during extraction')
            record = {'layout': LAYOUT, 'source': self.rel(source), 'target': self.rel(target),
                      'format': source.suffix.lower(), 'primary': primary, **hashed,
                      'removed_wrapper': wrapper, 'directories': dirs, 'files': files,
                      'max_destination_path_units': longest, 'long_path_member_count': long_count}
        except BaseException:
            if owned:
                cleanup_owned(target)
            raise
        log(f'Extraction complete: {source.name}')
        return record

    def process(self, source, target, primary=False, expected=None):
        if source.suffix.lower() == '.rar' and not self.args.sevenzip:
            self.args.sevenzip = check_sevenzip()
        if expected and hash_file(source) != expected['sha256']:
            raise IOError(f'Nested archive hash mismatch: {source}')
        record = self.extract(source, target, primary)
        if expected and record['sha256'] != expected['sha256']:
            raise IOError(f'Nested archive changed: {source}')
        key = self.rel(source)
        if key in self.records:
            raise ValueError(f'Duplicate archive path: {key}')
        self.records[key] = record
        children = []
        for item in record['files']:
            path = target.joinpath(*safe_parts(item['path']))
            if path.suffix.lower() in ARCHIVE_EXTS:
                children.append((path, item))
        targets = [p.parent / normalize_dir(p.stem) for p, _ in children]
        if len({str(t).casefold() for t in targets}) != len(targets):
            raise ValueError('Nested archive destination collision')
        for (path, item), dest in zip(children, targets):
            self.process(path, dest, expected=item)
        if not primary and not self.args.keep_nested:
            if hash_file(source) != record['sha256']:
                raise IOError(f'Archive changed before deletion: {source}')
            source.unlink()
        self.results.append({'archive': key, 'target': record['target'], 'format': record['format'],
                             'primary': primary, 'status': 'extracted', 'decompression_complete': True,
                             'sha256': record['sha256'], 'archive_retained': source.exists(),
                             'removed_wrapper': record['removed_wrapper'], 'files': len(record['files'])})

    def write_reports(self):
        nested = [r for r in self.records.values() if not r['primary']]
        counts = Counter(r['sha256'] for r in nested)
        csv_report(self.reports/'nested_archive_checksums.csv',
                   ['relative_path','archive','format','size_bytes','mtime_ns','sha256','identical_archive_count','archive_retained','target'],
                   ({**r,'relative_path':r['source'],'identical_archive_count':counts[r['sha256']],
                     'archive_retained':self.args.keep_nested} for r in nested))
        csv_report(self.reports/'directory_normalization.csv',
                   ['archive','original_member_directory','normalized_directory','operation'],
                   ({'archive':r['source'],'original_member_directory':old,
                     'normalized_directory':r['target']+'/'+new if new else r['target'],
                     'operation':'wrapper_removed' if not new else 'normalized' if old != new else 'preserved'}
                    for r in self.records.values()
                    for old,new in ([(r['removed_wrapper'],'')] if r['removed_wrapper'] else []) + list(r['directories'].items())))
        # One compressed provenance table replaces the per-archive JSON directory.
        # Paths are final dataset-relative; no staging names leak into the reports.
        expected = {}
        with gzip.open(self.reports/'extraction_manifest.csv.gz','wt',encoding='utf-8',newline='') as f:
            w = csv.DictWriter(f,fieldnames=['archive','original_member','relative_path','size_bytes','sha256','retained'])
            w.writeheader()
            for r in self.records.values():
                for item in r['files']:
                    full = r['target']+'/'+item['path']
                    rel = PurePosixPath(full).relative_to(self.final_dataset.relative_to(self.root).as_posix()).as_posix()
                    retained = self.args.keep_nested or Path(item['path']).suffix.lower() not in ARCHIVE_EXTS
                    w.writerow({'archive':r['source'],'original_member':item['member'],'relative_path':rel,
                                'size_bytes':item['size_bytes'],'sha256':item['sha256'],'retained':retained})
                    if retained:
                        if rel in expected: raise ValueError(f'Duplicate output: {rel}')
                        expected[rel] = (item['size_bytes'],item['sha256'])
        # Independently compare filesystem against every planned retained member.
        # CRC and SHA-256 were calculated on extraction; optional full disk reread.
        actual = {}
        def fail(exc): raise exc
        for folder, dirs, files in walk_sorted(self.dataset, fail):
            for name in dirs + files:
                check_plain(folder/name)
            for name in files:
                path = folder/name
                rel = path.relative_to(self.dataset).as_posix()
                actual[rel] = path.stat().st_size
                if self.args.verify_existing and rel in expected and hash_file(path)!=expected[rel][1]:
                    raise IOError(f'Extracted file hash mismatch: {rel}')
        if actual != {k:v[0] for k,v in expected.items()}:
            raise IOError('Staged output file set or sizes differ from archive members')
        return {'hashed_archives':len(nested),'unique_sha256':len(counts),
                'duplicate_content_groups':sum(n>1 for n in counts.values()),
                'redundant_archive_copies':sum(n-1 for n in counts.values())}


def publish_directory(source, target):
    """Single same-volume rename. Never copy a partial dataset into the final path."""
    for attempt in range(5):
        if target.exists() or target.is_symlink():
            raise FileExistsError(f'Publication destination exists: {target}')
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == 4: raise
            log('WARNING — directory publication blocked; retrying')
            time.sleep(2**attempt)


def main(argv=None):
    p=argparse.ArgumentParser(description='OpenSARShip transactional dataset acquisition and extraction')
    p.add_argument('--version',action='version',version=f'OpenSARShip setup v{VERSION}')
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--sources',nargs='+',choices=tuple(SOURCE_NAMES)+('all',),default=list(DEFAULT_SOURCES))
    p.add_argument('--dataset-dir',default='dataset')
    p.add_argument('--reports-dir',default='reports')
    p.add_argument('--offline',action='store_true')
    p.add_argument('--yes',action='store_true',help='Explicitly authorize downloading missing archives without an interactive prompt')
    p.add_argument('--checksum-only',action='store_true')
    p.add_argument('--check-dependencies',action='store_true')
    p.add_argument('--hash-nested',action='store_true',help='Compatibility flag; always enabled')
    p.add_argument('--keep-nested',action='store_true',help='Keep all verified nested archives (debugging only)')
    p.add_argument('--verify-hashes','--verify-existing',dest='verify_existing',action='store_true',help='Reread and hash staged output before publication; does not reuse existing datasets')
    p.add_argument('--sevenzip',help='Override automatic PATH and standard-location discovery with an absolute 7z/7zz path')
    args=p.parse_args(argv)
    for value in (args.dataset_dir,args.reports_dir):
        if len(safe_parts(value))!=1 or value.casefold() in ('downloads','scripts','src','notebooks','tests','docs','temp','.git','.github','setup_work'):
            p.error('Dataset and reports must be separate safe directory names under --root')
    if args.dataset_dir.casefold()==args.reports_dir.casefold(): p.error('Dataset and reports directories must differ')
    selected=list(SOURCE_NAMES) if 'all' in args.sources else list(dict.fromkeys(args.sources))
    names=[SOURCE_NAMES[k] for k in selected]
    log(f'OpenSARShip setup version {VERSION}; selected sources: {", ".join(names)}')
    # Known sources 2 and original contain RARs. Check BEFORE download/extraction.
    if args.check_dependencies or (not args.checksum_only and ('2' in selected or 'original' in selected)):
        args.sevenzip=check_sevenzip(args.sevenzip)
    if args.check_dependencies: return 0
    root=filesystem_root(args.root)
    downloads,dataset,reports=root/'downloads',root/args.dataset_dir,root/args.reports_dir
    root.mkdir(parents=True,exist_ok=True)
    for folder in (downloads,reports):
        folder.mkdir(exist_ok=True); check_plain(folder)
    if not args.checksum_only:
        if dataset.exists() or dataset.is_symlink():
            check_plain(dataset)
            if not dataset.is_dir() or any(dataset.iterdir()):
                raise FileExistsError('Dataset must be absent or empty. Move existing data aside; no existing dataset was modified.')
        # Permit checksums and failure diagnostics from previous attempts, not old successful reports.
        permitted={'download_checksums.csv','download_checksums.sha256','setup_failure.json'}
        if any(p.name not in permitted or p.is_dir() or is_link(p) for p in reports.iterdir()):
            raise FileExistsError('Use a fresh reports directory; old successful reports are not overwritten.')
    missing=[name for name in names if not (downloads/name).exists()]
    if args.offline and missing:
        raise FileNotFoundError('Required local archive missing: ' + ', '.join(missing))
    if missing and not confirm_download(missing, assume_yes=args.yes):
        log('Download cancelled. No network requests or dataset extraction performed.')
        return 1
    start=time.monotonic(); checksums=[]; available=[]
    log('Step 1 of 4: Acquire and hash selected original archives')
    # Keep original downloads on any failure; no extracted files exist yet.
    write_checksums(reports,checksums)
    for name in names:
        source=download(name,downloads,args.offline); check_plain(source)
        checksums.append(sha256_archive(source)); available.append(source); write_checksums(reports,checksums)
    if args.checksum_only: return 0
    # Lock is also the staging area, outside dataset. A hard kill leaves only this
    # directory, not a partially published dataset. Never delete somebody else's lock.
    work=root/'setup_work'
    work.mkdir(exist_ok=False)
    committed=False; published=[]
    try:
        staged=work/args.dataset_dir; staged_reports=work/args.reports_dir
        staged.mkdir(); staged_reports.mkdir()
        run=Setup(root,staged,dataset,staged_reports,args)
        log('Step 2 of 4: Extract all selected sources into private staging directory')
        for source in available:
            run.process(source,staged/source.stem,primary=True)
        log('Step 3 of 4: Verify retained members and write provenance')
        hashes=run.write_reports()
        log('Step 4 of 4: Inventory and publish complete dataset')
        inventory=write_inventory(staged,staged_reports,final_dataset=dataset)
        if inventory['inventory_errors'] or any(inventory['counts'].get(k,0) for k in ('symlink','other','unknown')):
            raise IOError('Staged filesystem inventory failed')
        remaining=inventory['remaining_zip_archives']+inventory['remaining_rar_archives']
        for item in checksums:
            ref=REFERENCE.get(item['archive'])
            if not ref or ref['sha256']!=item['sha256']:
                log(f"WARNING — {item['archive']} differs from research reference hash; all archive members verified, reference counts not enforced")
                continue
            source=Path(item['archive']).stem
            n_nested=sum(not r['primary'] and r['archive'].startswith(args.dataset_dir+'/'+source+'/') for r in run.results)
            n_files=inventory['by_source_archive'].get(source,{}).get('file',0)
            if n_nested!=ref['nested'] or n_files!=ref['files']+(n_nested if args.keep_nested else 0):
                raise IOError(f'Reference population mismatch for {source}: {n_nested} nested, {n_files} files')
        if remaining and not args.keep_nested: raise IOError('Unprocessed compressed archives remain')
        summary={'script_version':VERSION,'layout':LAYOUT,'complete':True,'selected_archives':names,
                 'available_original_archives':[x.name for x in available],'completion_scope':'selected_sources',
                 'all_archive_formats_processed':True,'zip_extraction_complete':True,
                 'nested_zip_count':sum(not r['primary'] and r['format']=='.zip' for r in run.results),
                 'nested_rar_count':sum(not r['primary'] and r['format']=='.rar' for r in run.results),
                 'extraction_results':run.results,'failures':[],'download_checksums':checksums,
                 'nested_archive_hash_summary':hashes,'keep_nested':args.keep_nested,**inventory,
                 'elapsed_seconds':round(time.monotonic()-start,2)}
        atomic_json(staged_reports/'dataset_inventory_summary.json',summary)
        # Reports can be rolled back before final publication; dataset is committed last.
        for report in staged_reports.iterdir():
            dest=reports/report.name
            if dest.exists(): raise FileExistsError(dest)
            report.rename(dest); published.append(dest)
        if dataset.exists(): dataset.rmdir() # empty only
        publish_directory(staged,dataset)
        committed=True
    except BaseException as exc:
        for report in published:
            report.unlink(missing_ok=True)
        atomic_json(reports/'setup_failure.json',{'complete':False,'error':str(exc),'exception_type':type(exc).__name__})
        if isinstance(exc, OSError) and (getattr(exc,'winerror',None)==206 or path_units(getattr(exc,'filename',None) or '')>=260):
            log('WARNING — suspected Windows filepath restriction; consider a shorter repository root.')
        log(f'Data check: FAILED — no dataset published: {exc}')
        raise
    finally:
        cleanup_owned(work)
        if work.exists(): log(f'WARNING — staging cleanup incomplete; remove {ordinary_path(work)} after checking no process is running.')
    if committed:
        (reports/'setup_failure.json').unlink(missing_ok=True)
        if inventory['paths_at_least_260_units']:
            log(f'WARNING — {inventory["paths_at_least_260_units"]} final paths reach/exceed Windows MAX_PATH')
        log(f'Files recorded: {inventory["counts"].get("file",0):,}; nested ZIPs: {summary["nested_zip_count"]}; RARs: {summary["nested_rar_count"]}')
        log('Data check: PASSED — complete selected dataset published')
    return 0


if __name__=='__main__':
    sys.exit(main())
