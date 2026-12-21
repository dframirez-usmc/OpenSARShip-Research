"""Isolation, raster namespace reconciliation and line-oriented validation logs."""
from pathlib import Path
import sys

import pytest

from opensarship import preparation, runtime, vtor_parity as vp
from opensarship.split_exports import write_json
from test_vtor_build import RUN, publisher, runner, sample_report, vb


def test_isolation_is_scoped_even_on_error(tmp_path, monkeypatch):
    work = tmp_path/"scratch"
    work.mkdir()
    monkeypatch.setattr(preparation, "load_preparation_manifest", lambda *_: {})
    monkeypatch.setattr(preparation, "inspect_width_dataset", lambda *_: ({"exact_matches": True}, {}, []))
    monkeypatch.setattr(preparation, "_prepare_etl", lambda *_: ("cfg", {}, None))
    monkeypatch.setattr(preparation, "validate_scientific_audit", lambda *_: dict(
        approved_reference_status="PASSED", inventory={"sha256":"same"}))
    with pytest.raises(ValueError, match="fingerprints"):
        with preparation.isolated_preparation(tmp_path, work, fingerprints={}):
            pytest.fail("empty fingerprint set admitted")
    with pytest.raises(RuntimeError, match="stop"):
        with preparation.isolated_preparation(tmp_path, work, fingerprints={"inventory":"same"}):
            assert vb.require_finalized_dataset(work) == "cfg"
            assert preparation.latest_prepared(work) == ("cfg", None, None)
            raise RuntimeError("stop")
    assert preparation._reconstruction.get() is None
    with pytest.raises(ValueError, match="empty"):
        with preparation.isolated_preparation(tmp_path, work, fingerprints={"inventory":"same"}):
            pytest.fail("nonempty workspace admitted")


def test_only_verified_debug_parent_changes(tmp_path):
    def products(root, full, mask):
        full_id = vp.digest({"producer": full})
        items = []
        refs = {}
        for key, family in vb.GROUND.items():
            compact = key == "ground_plane_compact"
            rel = Path(family)/(vp.digest({"producer": "compact"}) if compact else full_id)
            directory = root/rel
            directory.mkdir(parents=True)
            row = dict(image_id="id")
            if compact:
                row["debug_source_full_raster"] = str(Path(items[0][1])/"rasters/image.tif")
            else:
                row["raster"] = "rasters/image.tif"
            write_json(directory/"records.json", [row])
            (directory/"review_index.csv").write_text(row.get("debug_source_full_raster", "full"))
            files = {p.name:vp.sha256_file(p) for p in directory.iterdir()}
            files["rasters/image_mask.tif"] = mask
            write_json(directory/"manifest.json", dict(identity={"producer": "compact" if compact else full}, files=files))
            refs[key] = (directory, vb.fingerprint(directory))
            items.append((key, rel.as_posix(), vb.fingerprint(directory), [row]))
        return items, refs

    reviewed, refs = products(tmp_path/"original", "a"*64, "same")
    rebuilt, _ = products(tmp_path/"scratch", "b"*64, "same")
    mapping = {}
    assert vp.reconcile_imagery(tmp_path/"scratch", rebuilt, refs, mapping) == reviewed
    assert mapping["ground_plane_compact"]["rebuilt"] != mapping["ground_plane_compact"]["reviewed"]
    altered, _ = products(tmp_path/"bad", "b"*64, "changed")
    with pytest.raises(ValueError, match="masks"):
        vp.reconcile_imagery(tmp_path/"bad", altered, refs, {})


def test_stage_lines_and_reset(monkeypatch, capsys):
    times = iter(range(0, 200, 16))
    monkeypatch.setattr(runtime, "monotonic", lambda: next(times))
    stages = vb.Stages()
    with stages("Outer"):
        bar = runtime.progress([1, 2], desc="Images")
        for i in bar:
            bar.set_postfix(candidate=i)
            list(runtime.progress([1], desc="Inner"))
    with pytest.raises(ValueError), stages("Compare"):
        raise ValueError()
    with pytest.raises(KeyboardInterrupt), stages("Stop"):
        raise KeyboardInterrupt()
    out = capsys.readouterr().out
    assert runtime.STAGE.get() is None and "\r" not in out and "\x1b" not in out
    assert "[VTOR 01] PROGRESS | Images | 2/2 | candidate 2" in out
    assert "[VTOR 01] PASSED | Outer" in out and "[VTOR 02] FAILED | Compare" in out
    assert "[VTOR 03] CANCELLED | Stop" in out


def test_heartbeat_uses_current_stage_and_complete_lines(tmp_path):
    code = ("import time; print('[VTOR 01] RUN', end=''); time.sleep(.02); print('NING | Verify'); "
            "print('Detail'); time.sleep(.3); print('[VTOR 01] PASSED | Verify | 0.3 s')")
    log = tmp_path/"stage.log"
    assert runner.run_command([sys.executable, "-u", "-c", code, "vtor-rebuild"], log,
                              root=tmp_path, silence_seconds=.05, color="always") == 0
    data = log.read_bytes()
    assert b"[VTOR 01] INFO | Detail\n" in data and b" s elapsed\n" in data
    assert data.count(b"[VTOR 01] RUNNING | Verify") >= 2
    assert b"\r" not in data and b"\x1b" not in data
