"""Controlled cleanup exercises synthetic products and isolated temporary backup storage."""
import json
import sys
from types import SimpleNamespace

import pytest

from test_vtor_rehearsal import RUN, VERSION, historical, publisher, runner, sample_report, vr, write_json
import retire_vtor as cleanup

REHEARSAL = RUN[:-1]+"c"


@pytest.fixture
def ready(tmp_path, historical, monkeypatch):
    retirement, directory, old, full, _ = historical
    directory = directory.rename(directory.parent/REHEARSAL)
    result = vr.validate(tmp_path, VERSION, retirement, directory)
    write_json(directory/"validation_report.json", dict(run_id=REHEARSAL, profile="vtor-rehearsal", state="PASSED",
               commit_verified=True, commit="c"*40, enhancement_version=VERSION,
               steps=[dict(name="vtor-rehearsal-evidence", state="PASSED", **result)]))
    args = SimpleNamespace(rehearsal_run=REHEARSAL, expect_commit="d"*40, color="never",
                           proposal_sha256=result["digests"]["proposal"], apply=False)
    monkeypatch.setattr(runner, "checkout", lambda root: ("d"*40, "test", "", True))
    monkeypatch.setattr(runner, "git", lambda *a, **kw: "")
    return args, directory, old, full


def consent(root, args, monkeypatch, *, phrase=None):
    args.apply = True
    backup = root/"external"
    backup.mkdir(exist_ok=True)
    monkeypatch.setattr(cleanup, "check_volume", lambda *_:backup)
    responses = iter([str(backup), phrase or "DELETE 5 "+args.proposal_sha256[:12]])
    monkeypatch.setattr("builtins.input", lambda _:next(responses))
    return backup/("OpenSARShip-"+REHEARSAL)


def test_preview_and_volume(tmp_path, ready, monkeypatch):
    args, directory, old, _ = ready
    cleanup.execute(tmp_path, args)
    assert old.exists() and not (directory/"cleanup_receipt.json").exists()
    args.apply = True
    monkeypatch.setattr("builtins.input", lambda _: str(tmp_path))
    with pytest.raises(ValueError, match="different volume"):
        cleanup.execute(tmp_path, args)
    assert old.exists() and not (directory.parent/".run_lock").exists()


def test_confirm_backup_and_remove(tmp_path, ready, monkeypatch):
    args, directory, old, full = ready
    backup = consent(tmp_path, args, monkeypatch, phrase="DELETE")
    with pytest.raises(ValueError, match="Confirmation"):
        cleanup.execute(tmp_path, args)
    assert old.exists()
    for file in ("recovery.zip", "proposed_files.json.gz", "validation_report.json"):
        assert (backup/file).read_bytes() == (directory/file).read_bytes()
    consent(tmp_path, args, monkeypatch)
    cleanup.execute(tmp_path, args)
    assert not old.exists() and (full/"rasters/one.tif").read_bytes() == b"pixels"
    record = json.loads((directory/"cleanup_receipt.json").read_text())
    assert record["state"] == "PASSED" and record["deletion_count"] == 5
    assert not list(old.parent.glob(".retiring-*"))
    from opensarship import vtor_consumers, vtor_parity
    report = directory.parent/record["rehearsal_run"]/"validation_report.json"
    retirement = json.loads(report.read_text())["steps"][0]["local"]["retirement_run"]
    previous = directory.parent/retirement/"validation_report.json"
    data = json.loads(previous.read_text())
    step = data["steps"][0]
    step["local"]["candidate_run"] = RUN
    step["digests"]["snapshot"] = "snapshot"
    write_json(previous, data)
    monkeypatch.setattr(vtor_parity, "validate", lambda *a,**kw: dict(metrics={},local=dict(audit_run=RUN),
                        digests=dict(candidate="snapshot", baseline=step["digests"]["baseline"])))
    monkeypatch.setattr(vtor_consumers, "replay", lambda *a:dict(metrics={"vqa_samples_equal":1},
                        digests=dict(step["digests"], vqa_rows="rows", vqa_accounting="counts")))
    result = vr.verify_cleanup(tmp_path, VERSION, REHEARSAL)
    assert result["metrics"]["retired_files"] == 5 and result["metrics"]["vqa_samples_equal"] == 1
    (directory/"recovery.zip").write_bytes(b"bad")
    with pytest.raises(ValueError, match="Recovery artifact"):
        vr.verify_cleanup(tmp_path, VERSION, REHEARSAL)


@pytest.mark.parametrize("change", ["archive", "proposal", "dirty", "tracked", "reference", "lock", "link",
                                     "extra", "backup", "active"])
def test_blocked_cleanup(tmp_path, ready, monkeypatch, change):
    args, directory, old, full = ready
    out = consent(tmp_path, args, monkeypatch)
    if change == "archive":
        (directory/"recovery.zip").write_bytes(b"tampered")
    elif change == "proposal":
        args.proposal_sha256 = "0"*64
    elif change == "dirty":
        monkeypatch.setattr(runner, "checkout", lambda root: ("d"*40, "test", "dirty", True))
    elif change == "tracked":
        monkeypatch.setattr(runner, "git", lambda *a, **kw:"tracked")
    elif change == "reference":
        write_json(tmp_path/"reports/manifest.json", dict(product=old.name))
    elif change == "lock":
        (directory.parent/".run_lock").mkdir()
    elif change == "link":
        try:
            (old/"new").symlink_to(full, target_is_directory=True)
        except OSError:
            pytest.skip("Symlink permission unavailable")
    elif change == "extra":
        (old/"empty").mkdir()
    elif change == "backup":
        out.mkdir()
        (out/"recovery.zip").write_bytes(b"wrong")
    else:
        (tmp_path/"prepare_work").mkdir()
    with pytest.raises((ValueError, FileExistsError)):
        cleanup.execute(tmp_path, args)
    assert (old/"rasters/one.tif").read_bytes() == (full/"rasters/one.tif").read_bytes() == b"pixels"
    if change == "lock":
        assert (directory.parent/".run_lock").exists()


def test_post_cleanup_private(tmp_path, monkeypatch):
    profile = "vtor-post-cleanup"
    step = runner.make_plan(profile, tmp_path, rehearsal_run=RUN)[-1]
    assert step["argv"][-2:] == ["--rehearsal-run", RUN]
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile=profile))
    for extra in ([], ["--rehearsal-run", RUN, "--publish"], ["--rehearsal-run", RUN, "--allow-new-split"]):
        monkeypatch.setattr(sys, "argv", ["runner", "--profile", profile, "--yes", *extra])
        with pytest.raises(SystemExit, match="2"):
            runner.main()
