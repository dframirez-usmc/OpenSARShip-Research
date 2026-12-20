"""Consumer equivalence and terminal rendering without workstation data."""
import ntpath
import sys

import pandas as pd
import pytest

from opensarship import vtor_consumers as consumers, vqa
from test_vtor_build import RUN, publisher, runner, sample_report
from test_vtor_recovery import sample


def test_private_consumer_plan(tmp_path, monkeypatch):
    plan = runner.make_plan("vtor-consumers", tmp_path, parity_run=RUN)
    assert [step["name"] for step in plan] == ["pip-check", "pytest", "compile", "vtor-consumers-evidence"]
    assert plan[-1]["argv"][-2:] == ["--parity-run", RUN]
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile="vtor-consumers"))
    for extra in ([], ["--parity-run", "../"+RUN], ["--parity-run", RUN, "--publish"],
                  ["--parity-run", RUN, "--allow-new-split"]):
        monkeypatch.setattr(sys, "argv", ["runner", "--profile", "vtor-consumers", "--yes", *extra])
        with pytest.raises(SystemExit, match="2"):
            runner.main()


def test_projection_compares_answers_ids_and_singleton_suppression():
    row = sample()[0]["s"]
    keep = {"ais_taxonomy_type", "ais_speed_over_ground_knots"}
    row.update(split="all", label_omissions={k: {} for k in vqa.OBSERVED_FIELDS if k not in keep})
    row["reconstruction_record"]["taxonomy"] = {"completed": {
        "ais": dict(provenance="observed_source", classification={"type": "Cargo"})}}
    image = row["image_records"][0]
    image.update(path="source.tif", benchmark=dict(file_sha256="a"*64, image_representation="Patch_Uint8",
                 resolved_polarization="VV", product_type="SLC", flag_image_usable=True))
    def project(namespace="b"):
        return consumers.vqa_projection(pd.DataFrame([row]), namespace*64)
    result = project()
    assert result["samples"] == result["singleton_omissions"] == 1
    assert result == project() and result["payload"] != project("c")["payload"]
    row["ais_speed_over_ground_knots"] += 1
    changed = project()
    assert result["accounting"] == changed["accounting"] and result["payload"] != changed["payload"]


def test_terminal_progress_and_plain_log(tmp_path, monkeypatch, capsys):
    # Supply the same progress messages as the runtime without sleeping.
    cmd = """print('[VTOR 01] RUNNING | Decode')
print('@VTOR_PROGRESS ["Records", 1, 3, "", 1, false]')
print('@VTOR_PROGRESS ["Records", 2, 3, "", 2, false]')
print('@VTOR_PROGRESS ["Records", 3, 3, "", 3, true]')
print('[VTOR 01] PASSED | Decode | 3.0 s')
print('[VTOR 02] RUNNING | Read')
print('[VTOR 02] FAILED | Read | 0.1 s')
"""
    log = tmp_path/"run.log"
    assert runner.run_command([sys.executable, "-u", "-c", cmd, "vtor-consumers"], log,
                              root=tmp_path, color="always", progress="always") == 0
    out = capsys.readouterr().out
    assert "\r" in out and all(runner.status_text(k, "always") in out for k in ("RUNNING", "PASSED", "FAILED"))
    raw = log.read_bytes()
    assert b"\n\n[VTOR 02] RUNNING" in raw and b"\x1b" not in raw and b"\r" not in raw
    assert raw.count(b"Records") == 1 and b"@VTOR_PROGRESS" not in raw


def test_path_lines(monkeypatch, tmp_path):
    from types import SimpleNamespace
    path = tmp_path/"run with spaces"
    assert runner.stage_line(f"Snapshot: {path}\n".encode(), "[VTOR 01]").decode().splitlines() == [
        "[VTOR 01] INFO | Snapshot:", str(path)]
    monkeypatch.setattr(runner, "os", SimpleNamespace(path=ntpath))
    for original, expected in ((r"\\?\D:\Code Space\vt/one", r"D:\Code Space\vt\one"),
                               (r"\\?\UNC\host\share\test", r"\\host\share\test")):
        assert runner.stage_line(f"Product: {original}\n".encode(), "tag").decode() == f"tag INFO | Product:\n{expected}\n"
