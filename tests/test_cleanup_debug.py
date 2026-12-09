"""Cleanup plan never touches active preparation or raw source data."""
import importlib.util
import json
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location("cleanup_debug",Path(__file__).resolve().parents[1]/"scripts/cleanup_debug.py")
clean=importlib.util.module_from_spec(spec);spec.loader.exec_module(clean)

def fixture(root):
    for d in ("dataset","downloads","archived","reports/preparation/run-active","reports/preparation/run-old",
              "enhancements/outputs/prepared/run-active/compiled","enhancements/outputs/prepared/run-active/benchmark_versions/v2",
              "enhancements/outputs/prepared/run-old/benchmark","enhancements/metadata","enhancements/tasks","reports/validation",
              "reports/geometry_review","reports/angular_analysis","reports/custom"):
        (root/d).mkdir(parents=True,exist_ok=True)
    p=root/"enhancements/outputs/latest_prepared.json"
    p.write_text(json.dumps({"complete":True,"output_root":"enhancements/outputs/prepared/run-active",
                             "audit_root":"reports/preparation/run-active"}))

def test_scope_plans(tmp_path):
    fixture(tmp_path)
    def rel(scope,**kwargs):return {p.relative_to(tmp_path).as_posix() for p in clean.plan(tmp_path,scope,**kwargs)}
    reports=rel("reports")
    assert reports=={"reports/validation","reports/geometry_review","reports/angular_analysis"}
    down=rel("downstream")
    assert reports<down and "enhancements/tasks" in down and "enhancements/metadata" not in down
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
