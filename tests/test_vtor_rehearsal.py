"""Small, offline archive rehearsal with real pinned inventories and receipts."""
import gzip
import json
import sys
from zipfile import ZipFile

import pytest

from opensarship import vtor_rehearsal as vr
from opensarship.split_exports import digest, write_json
from test_vtor_build import RUN, imagery, publisher, runner, sample_report

VERSION = "unsplit_v1"


def test_local_rehearsal_only(tmp_path, monkeypatch):
    profile = "vtor-rehearsal"
    step = runner.make_plan(profile, tmp_path, retirement_run=RUN)[-1]
    assert step["argv"][-2:] == ["--retirement-run", RUN]
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile=profile))
    for args in ([], ["--retirement-run", "../"+RUN], ["--retirement-run", RUN, "--publish"],
                 ["--retirement-run", RUN, "--allow-new-split"]):
        monkeypatch.setattr(sys, "argv", ["runner", "--profile", profile, "--yes", *args])
        with pytest.raises(SystemExit, match="2"):
            runner.main()


@pytest.fixture
def historical(tmp_path):
    parent = tmp_path/"reports/validation"
    (parent/RUN).mkdir(parents=True)
    (parent/"rehearsal").mkdir()
    anchor = dict(ground=imagery(tmp_path, "source", "payload").manifests)
    full = vr.vb.select(tmp_path/"enhancements/imagery"/vr.vb.GROUND["ground_plane_full"],
                        anchor["ground"]["ground_plane_full"])
    old = full.parent.parent/"v0.1.0"/("2"*64)
    (old/"rasters").mkdir(parents=True)
    for name in vr.review.CONTROLS:
        (old/name).write_bytes(b"old")
    for path in (full, old):
        (path/"rasters/one.tif").write_bytes(b"pixels")

    def receipt(run, profile, **step):
        path = parent/run
        path.mkdir(exist_ok=True)
        write_json(path/"validation_report.json", dict(run_id=run, profile=profile, state="PASSED",
                   commit_verified=True, commit="c"*40, enhancement_version=VERSION,
                   steps=[dict(name=profile+"-evidence", state="PASSED", **step)]))

    original, _ = vr.audit.inventory(tmp_path, parent/RUN)
    baseline = parent/RUN/"vtor-baseline.json"
    write_json(baseline, dict(schema="opensarship-vtor-audit-v1", baseline=anchor,
                              baseline_sha256=digest(anchor), generated_files=original))
    hashes = dict(baseline=digest(anchor), audit_file=vr.sha256_file(baseline))
    write_json(parent/RUN/"vtor-audit-evidence.json", dict(digests=hashes))
    receipt(RUN, "vtor-audit", digests=hashes)
    consumer, retirement = RUN[:-1]+"a", RUN[:-1]+"b"
    receipt(consumer, "vtor-consumers", digests=dict(baseline=digest(anchor)), local=dict(audit_run=RUN))
    directory = parent/retirement
    directory.mkdir()
    files, locks = vr.audit.inventory(tmp_path, directory)
    rows = vr.review.compare_products(tmp_path, vr.review.index(original), vr.review.index(files), anchor["ground"])
    ledger = directory/"inventory.json.gz"
    with gzip.open(ledger, "wt") as stream:
        json.dump(dict(files=files, locks=locks, baseline=digest(anchor),
                       archives={k:dict(status="verified") for k in vr.audit.REQUIRED_ARCHIVES}), stream)
    receipt(retirement, "vtor-retirement", digests=dict(baseline=digest(anchor), inventory=vr.sha256_file(ledger)),
            local=dict(consumer_run=consumer, audit_run=RUN, cleanup_authorized=False, locks=[], products=rows),
            metrics=dict(inventory_files=len(files), deletion_count=0))
    return retirement, parent/"rehearsal", old, full, ledger


def test_restore(tmp_path, historical):
    retirement, directory, old, full, _ = historical
    result = vr.validate(tmp_path, VERSION, retirement, directory)
    assert result["metrics"] == dict(restored_files=5, restored_bytes=18, deletion_count=0)
    assert not result["local"]["cleanup_authorized"] and not list(directory.glob(".restore-*"))
    with gzip.open(directory/"proposed_files.json.gz") as stream:
        plan = json.load(stream)
    with ZipFile(directory/"recovery.zip") as archive:
        assert plan["archive"] == vr.sha256_file(directory/"recovery.zip")
        assert archive.namelist() == [row["path"] for row in plan["files"]]
        for name in archive.namelist():
            source = vr.acq.filesystem_path(tmp_path)/name
            assert old in source.parents and archive.read(name) == source.read_bytes()
    assert (full/"rasters/one.tif").read_bytes() == b"pixels"
    with pytest.raises(FileExistsError):
        vr.validate(tmp_path, VERSION, retirement, directory)


@pytest.mark.parametrize("change", ["ledger", "reference", "original", "retained"])
def test_stale_preview(tmp_path, historical, change):
    retirement, directory, old, full, ledger = historical
    if change == "reference":
        write_json(tmp_path/"reports/manifest.json", dict(parent=old.name))
    elif change == "ledger":
        ledger.write_bytes(b"changed")
    else:
        ((old if change == "original" else full)/"rasters/one.tif").write_bytes(b"change")
    with pytest.raises(ValueError, match="differs|reference|changed"):
        vr.validate(tmp_path, VERSION, retirement, directory)
    assert not list(directory.iterdir())


def test_reject_unlisted_archive_member(tmp_path):
    path = tmp_path/"bad.zip"
    with ZipFile(path, "x") as writer:
        writer.writestr("../escape", "unexpected")
    with pytest.raises(ValueError, match="membership"):
        vr.restore(path, {}, tmp_path/"stage")
    assert not (tmp_path/"escape").exists()
