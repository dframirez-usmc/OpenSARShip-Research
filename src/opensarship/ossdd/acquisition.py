"""Explicit acquisition of one pinned official OSSDD revision (no implicit network)."""
from __future__ import annotations

from contextlib import contextmanager
import getpass
import logging
import os
from pathlib import Path
import shutil
import warnings
import tempfile
import zipfile

from .. import acquisition as acq
from ..split_exports import read_json, write_json

REPO_ID = "sylviaHoch/OpenSARShip-Ship-Detection-Dataset"
ENDPOINT = "https://huggingface.co"
REVISION = "46cee3d9e4ff8b4716e2ea5bbe2934e13cb36460"
ARCHIVE = "ossdd.zip"
ARCHIVE_SHA256 = "a3954adc83680cef05ca5b5e534ea500f33b8512814a3ab5d47bdb6a3135e043"
# Publisher UI rounds to 14.4 GB. Use conservative space planning, not a byte-count assertion.
ARCHIVE_ESTIMATE = 15_000_000_000
LICENSE = "CC-BY-NC-SA-4.0"
SOURCE_URL = f"{ENDPOINT}/datasets/{REPO_ID}"
SOURCE_SCHEMA = "opensarship-ossdd-acquisition-v1"


def sha256(path):
    return acq.hash_file(path)


def directory(root, *parts, create=False):
    """Check each workspace-owned directory, rejecting symlinks/reparse points."""
    path = acq.filesystem_root(Path(root))
    for part in parts:
        path = path / part
        if path.exists() or path.is_symlink():
            acq.check_plain(path)
            if not path.is_dir():
                raise ValueError(f"Expected directory: {acq.ordinary_path(path)}")
        elif create:
            path.mkdir()
    return path


def check_file(path):
    if path.exists() or path.is_symlink():
        acq.check_plain(path)
        if not path.is_file():
            raise ValueError(f"Expected regular file: {acq.ordinary_path(path)}")


def token_for_download(*, anonymous=False, prompt=False, token=None):
    """Return a transient opt-in credential or explicit False for anonymous Hub calls."""
    if anonymous and (prompt or token is not None):
        raise ValueError("Choose either anonymous or authenticated download")
    if anonymous:
        return False
    if prompt:
        if token is not None:
            raise ValueError("Choose a supplied token or a prompt, not both")
        # Never accept an echoed token from a terminal lacking secure input.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return getpass.getpass("Hugging Face read token (blank for anonymous): ").strip() or False
            except (getpass.GetPassWarning, EOFError):
                raise ValueError("Secure prompt unavailable; use a Hugging Face login or HF_TOKEN") from None
    if token is not None:
        if not isinstance(token, str):
            raise ValueError("Expected a secret token string")
        return token.strip() or False
    from huggingface_hub import get_token
    # get_token reads HF_TOKEN or the standard locally stored Hugging Face credential.
    return get_token() or False


def check_space(path, required):
    if shutil.disk_usage(path).free < required:
        raise OSError(f"Insufficient free disk space: need at least {required / 1e9:.2f} GB")


def plan(root):
    """Read-only preview: no dependency import, credential lookup, network or writes."""
    dest = directory(root, "downloads", "ossdd")
    archive = dest / ARCHIVE
    check_file(archive)
    return dict(repository=REPO_ID, revision=REVISION, expected_sha256=ARCHIVE_SHA256,
                archive=acq.ordinary_path(archive), archive_present=archive.is_file(),
                approximate_download_bytes=ARCHIVE_ESTIMATE,
                license=LICENSE, source_url=SOURCE_URL)


def verified_archive(path):
    check_file(path)
    if not path.is_file():
        raise FileNotFoundError("OSSDD archive missing; run setup without --offline or place the official ZIP in downloads/ossdd/")
    if sha256(path) != ARCHIVE_SHA256:
        raise ValueError("OSSDD archive SHA-256 differs from the pinned official archive. Preserve or move the invalid file before retrying.")
    if not zipfile.is_zipfile(path):
        raise ValueError("Pinned OSSDD archive is not a valid ZIP")
    return path


class HubAccessError(RuntimeError):
    """Sanitized diagnostics: never expose an upstream exception or request."""


def failure_detail(exc):
    """Identify known failure categories without copying provider response text."""
    seen = set()
    chain = []
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        chain.append(exc)
        exc = exc.__cause__ or exc.__context__
    for item in chain:
        status = getattr(getattr(item, "response", None), "status_code", None)
        if isinstance(status, int) and 100 <= status <= 599:
            guidance = {
                401: "Unauthorized: token may be invalid, expired or revoked; check the read token.",
                403: "Forbidden: check token scope and dataset read permission.",
                404: "Not found: check the pinned revision/file and read permission.",
                429: "Rate limited: wait and retry; authenticated access may help.",
            }.get(status, "Hub service error; retry later." if status >= 500 else "Hub request rejected.")
            return f"HTTP {status}. {guidance}"
    names = {type(item).__name__ for item in chain}
    if "OfflineModeIsEnabled" in names or "LocalEntryNotFoundError" in names:
        return "Hub offline/cache lookup failed. Check HF_HUB_OFFLINE and connectivity."
    if "RevisionNotFoundError" in names or "EntryNotFoundError" in names or "RemoteEntryNotFoundError" in names:
        return "Pinned revision or file unavailable. Do not substitute a different revision."
    if "RepositoryNotFoundError" in names:
        return "Repository unavailable or access denied; check token scope."
    if names & {"Timeout", "TimeoutError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout", "ReadTimeoutError"}:
        return "Network timeout. Check connectivity and retry."
    if names & {"SSLError", "SSLCertVerificationError", "CertificateError"}:
        return "TLS certificate verification failed. Check system/trusted CA certificates; do not disable TLS verification."
    for item in chain:
        if isinstance(item, OSError):
            winerror = getattr(item, "winerror", None)
            errno = getattr(item, "errno", None)
            numbers = []
            if type(winerror) is int:
                numbers.append(f"WinError {winerror}")
            if type(errno) is int:
                numbers.append(f"errno {errno}")
            if numbers:
                return "Filesystem/OS error (" + ", ".join(numbers) + "). Check download path, permissions, free space and cache."
    if names & {"ConnectionError", "ConnectError", "ProxyError", "NetworkError", "ReadError", "RemoteProtocolError"}:
        return "Network/connection error. Check proxy, TLS trust and Internet connectivity."
    if names & {"TypeError", "HFValidationError", "ValueError"}:
        return "Hub client argument/validation error. Check installed huggingface_hub version and local path."
    return "Unclassified Hub client/transfer error. Check connectivity, Hub client installation and local cache."


@contextmanager
def quiet_hub(token):
    # HF_DEBUG can emit request traces; reject it before any authenticated call.
    if token and os.environ.get("HF_DEBUG", "").strip().upper() in {"1", "ON", "YES", "TRUE"}:
        raise ValueError("Disable HF_DEBUG before using authenticated OSSDD acquisition")
    loggers = [logging.getLogger(name) for name in ("huggingface_hub", "httpx", "httpcore", "urllib3")]
    levels = [logger.level for logger in loggers]
    try:
        for logger in loggers:
            logger.setLevel(logging.CRITICAL + 1)
        yield
    finally:
        for logger, level in zip(loggers, levels):
            logger.setLevel(level)


def check_access(token):
    """Verify token identity and pinned archive metadata, without downloading files.

    Identity verification and file access are separate on purpose: a valid token
    need not have permission for every dataset and a public file can be anonymous.
    """
    from huggingface_hub import HfApi, get_hf_file_metadata, hf_hub_url
    with quiet_hub(token):
        if token:
            print("Hugging Face authentication: checking token...", flush=True)
            try:
                identity = HfApi(endpoint=ENDPOINT).whoami(token=token)
            except Exception as exc:
                raise HubAccessError("Hugging Face authentication: FAILED. " + failure_detail(exc)) from None
            if not isinstance(identity, dict) or not identity.get("name"):
                raise HubAccessError("Hugging Face authentication: FAILED. Hub returned no verified account identity.")
            print("Hugging Face authentication: PASSED (token accepted by Hub)", flush=True)
        else:
            print("Hugging Face authentication: anonymous (no token sent)", flush=True)
        try:
            url = hf_hub_url(repo_id=REPO_ID, repo_type="dataset", revision=REVISION,
                             filename=ARCHIVE, endpoint=ENDPOINT)
            meta = get_hf_file_metadata(url, token=token, timeout=30)
        except Exception as exc:
            raise HubAccessError("OSSDD pinned archive access: FAILED. " + failure_detail(exc)) from None
        if meta.commit_hash != REVISION:
            raise HubAccessError("OSSDD pinned archive access: FAILED. Hub revision does not match the pinned revision.")
        if type(meta.size) is not int or meta.size <= 0:
            raise HubAccessError("OSSDD pinned archive access: FAILED. Hub returned no valid file size.")
        # LFS/Xet ETags are not universally SHA-256. The downloaded archive
        # must still independently match ARCHIVE_SHA256 before ingestion.
        print(f"OSSDD pinned archive access: PASSED ({meta.size / 1e9:.2f} GB)", flush=True)
    return meta.size


def hub_download(dest, filename, token):
    from huggingface_hub import hf_hub_download
    # The archive/extractor retains extended paths for filesystem safety. The
    # Hub SDK constructs cache paths internally; use a conventional absolute
    # Windows drive/UNC path at its API boundary, not the extended namespace.
    hub_dir = Path(acq.ordinary_path(dest))
    with quiet_hub(token):
        try:
            path = Path(hf_hub_download(
                repo_id=REPO_ID, repo_type="dataset", revision=REVISION,
                filename=filename, local_dir=hub_dir, token=token, endpoint=ENDPOINT,
            ))
        except Exception as exc:
            raise HubAccessError(f"OSSDD {filename} download unsuccessful. " + failure_detail(exc)) from None
    expected = dest / filename
    if Path(acq.ordinary_path(path.resolve())) != Path(acq.ordinary_path(expected.resolve())):
        raise ValueError("Hub returned unexpected download path")
    check_file(expected)
    if not expected.is_file():
        raise ValueError("Hub returned without creating the expected file")
    return expected


def acquire(root, *, offline=False, assume_yes=False, anonymous=False,
            prompt_token=False, token=None):
    """Verify cached archive or explicitly download; keep the source receipt local.

    The caller may supply a transient token programmatically. It is never a CLI
    argument, manifest field, log value, or saved by this function.
    """
    if offline and (prompt_token or token is not None):
        raise ValueError("Offline acquisition never uses credentials")
    if anonymous and (prompt_token or token is not None):
        raise ValueError("Conflicting authentication options")
    dest = directory(root, "downloads", "ossdd", create=not offline)
    archive = dest / ARCHIVE
    card = dest / "README.md"
    receipt = dest / "source_manifest.json"
    for path in (archive, card, receipt):
        check_file(path)
    if not archive.exists():
        if offline:
            raise FileNotFoundError("OSSDD archive is missing in offline mode")
        # Import lazily: standard canonical pipeline does not need Hugging Face.
        check_space(dest, ARCHIVE_ESTIMATE)
        print(f"Official OSSDD ZIP (~14.4 GB):\n\n{acq.ordinary_path(archive)}\n", flush=True)
        if not assume_yes:
            try:
                approved = input("Authorize OSSDD download? [y/N]: ").strip().lower() in {"y", "yes"}
            except EOFError:
                approved = False
            if not approved:
                raise PermissionError("OSSDD download not authorized")
        credential = token_for_download(anonymous=anonymous, prompt=prompt_token, token=token)
        archive_bytes = check_access(credential)
        check_space(dest, archive_bytes)
        if not card.exists():
            try:
                hub_download(dest, "README.md", credential)
            except HubAccessError as exc:
                if card.exists() or card.is_symlink():
                    raise ValueError("README transfer failed but left a file; preserve or move it before retrying") from None
                print(f"WARNING: {exc} Dataset card is optional; continuing with the same verified access mode.", flush=True)
        hub_download(dest, ARCHIVE, credential)
    # A manually placed official ZIP needs no credentials/network; a missing
    # README is recorded instead of fetching it behind the user's back.
    verified_archive(archive)
    record = dict(schema=SOURCE_SCHEMA, repository=REPO_ID, revision=REVISION,
                  source_url=SOURCE_URL, archive=ARCHIVE, archive_sha256=ARCHIVE_SHA256,
                  archive_bytes=archive.stat().st_size, annotation_license=LICENSE,
                  imagery_terms="Copernicus Sentinel Data Terms and Conditions",
                  card_sha256=sha256(card) if card.is_file() else None)
    if receipt.exists():
        previous = read_json(receipt)
        # Only allow supplementing a previously absent dataset card.
        old_card = previous.get("card_sha256")
        if {**previous, "card_sha256": record["card_sha256"]} != record or (
                old_card is not None and old_card != record["card_sha256"]):
            raise ValueError("Existing OSSDD source receipt does not match verified source")
    if not receipt.exists() or previous != record:
        # Stage under the owned directory, avoiding a predictable temporary file.
        with tempfile.TemporaryDirectory(dir=dest, prefix=".receipt-") as tmp:
            staged = Path(tmp) / receipt.name
            write_json(staged, record)
            staged.replace(receipt)
    return archive, record
