"""Cleanup plan never touches active preparation or raw source data."""
import importlib.util
import json
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location("destructive_cleanup",Path(__file__).resolve().parents[1]/"scripts/destructive_cleanup.py")
clean=importlib.util.module_from_spec(spec);spec.loader.exec_module(clean)

def fixture(root):
    for d in ("dataset","downloads","archived","reports/preparation/run-active/final_audit","reports/preparation/run-old/final_audit",
              "enhancements/outputs/prepared/run-active/compiled","enhancements/outputs/prepared/run-active/benchmark_versions/v2",
              "enhancements/outputs/prepared/run-old/benchmark","enhancements/metadata","enhancements/tasks","enhancements/vqa_inputs","outputs/experimental_split","outputs/vqa","reports/validation",
              "reports/geometry_review","reports/angular_analysis","reports/custom"):
        (root/d).mkdir(parents=True,exist_ok=True)
    p=root/"enhancements/outputs/latest_prepared.json"
    p.write_text(json.dumps({"complete":True,"output_root":"enhancements/outputs/prepared/run-active",
                             "audit_root":"reports/preparation/run-active/final_audit"}))

def test_scope_plans(tmp_path):
    fixture(tmp_path)
    def rel(scope,**kwargs):return {p.relative_to(tmp_path).as_posix() for p in clean.plan(tmp_path,scope,**kwargs)}
    reports=rel("reports")
    assert reports=={"reports/validation","reports/geometry_review","reports/angular_analysis"}
    down=rel("downstream")
    assert reports<down and {"enhancements/tasks","enhancements/vqa_inputs","outputs/experimental_split","outputs/vqa"}<=down and "enhancements/metadata" not in down
    full=rel("enhancements",prune_prepared=True)
    assert "enhancements/metadata" in full and "enhancements/outputs/prepared/run-old" in full
    assert "reports/preparation/run-old" in full
    for safe in ("dataset","downloads","archived","reports/preparation/run-active","enhancements/outputs/prepared/run-active/compiled","reports/custom"):
        assert not any((tmp_path/safe).is_relative_to(tmp_path/p) for p in full)
    assert (tmp_path/"enhancements/tasks").is_dir() # preview only

def test_active_run_refused(tmp_path):
    fixture(tmp_path);(tmp_path/"reports/validation/.run_lock").mkdir()
    with pytest.raises(ValueError,match="Active or incomplete"):clean.plan(tmp_path,"enhancements")

def test_symlink_refused(tmp_path):
    fixture(tmp_path)
    try: (tmp_path/"reports/geometry_review/link").symlink_to(tmp_path/"dataset",target_is_directory=True)
    except OSError: pytest.skip("Symlink unavailable")
    with pytest.raises(ValueError,match="symbolic link or reparse"):clean.plan(tmp_path,"enhancements")


def test_nested_audit_preserved_and_inventory(tmp_path):
    fixture(tmp_path)
    protected=tmp_path/"reports/preparation/run-active/final_audit/manifest.json"
    protected.write_text("audit")
    old=tmp_path/"reports/preparation/run-old/final_audit/report.json"
    old.write_text("old")
    report=tmp_path/"reports/geometry_review/figure.png"
    report.write_bytes(b"1234")
    paths=clean.plan(tmp_path,"enhancements",prune_prepared=True)
    entries=clean.inventory(tmp_path,paths)
    names={x[0] for x in entries}
    assert protected.relative_to(tmp_path).as_posix() not in names
    assert old.relative_to(tmp_path).as_posix() in names
    assert report.relative_to(tmp_path).as_posix() in names
    assert sum(x[2] for x in entries)==7
    assert protected.read_text()=="audit"
    report.write_bytes(b"changed")
    assert entries!=clean.inventory(tmp_path,paths)

def test_audit_escape_refused(tmp_path):
    fixture(tmp_path)
    p=tmp_path/"enhancements/outputs/latest_prepared.json"
    d=json.loads(p.read_text())
    d["audit_root"]="reports/preparation/run-active/../../custom"
    p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match="Invalid active preparation audit_root"):
        clean.plan(tmp_path,"enhancements",prune_prepared=True)
