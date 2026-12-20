"""Audit existing files without generating replacements or publishing private evidence."""
import json
from pathlib import Path
import sys

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import vtor_audit as audit, vtor_vessel, pipeline, omitted_observations
from opensarship.storage import write_checkpoint
from test_vtor_vessel import make_parents, example

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
import validate_release as runner
import validation_evidence as evidence
import publish_validation as publisher
from test_local_validation import lock, sample_report


def test_audit_profile(tmp_path):
    plan = runner.make_plan("vtor-audit", tmp_path, enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan] == ["pip-check", "pytest", "compile", "vtor-audit-evidence"]
    assert plan[-1]["argv"][-2:] == ["--enhancement-version", "unsplit_v1"]
    assert not list(tmp_path.iterdir())
    for name in ("vtor-vessel", "vtor-audit"):
        report = dict(sample_report(), profile=name)
        with pytest.raises(ValueError, match="publication"):
            publisher.public_payloads(report)


def test_inventory_locks_and_live_run(tmp_path):
    active = tmp_path/"reports/validation/run"
    active.mkdir(parents=True)
    (active/"log").write_text("live")
    path = lock(tmp_path/"outputs/prepared/run-0/benchmark/static_split_lock.json", ["a","b"])
    lock(tmp_path/"archived/older/import_split_lock.json", ["b","a"])
    files, locks = audit.inventory(tmp_path, active)
    assert len(files) == len(locks) == 2
    assert locks[0]["membership_sha256"] == locks[1]["membership_sha256"]
    assert locks[0]["sha256"] != locks[1]["sha256"]
    assert audit.inventory(tmp_path, active) == (files, locks)
    path.write_text(path.read_text().replace('["a", "b"]', '["a", "a"]'))
    with pytest.raises(ValueError, match="Invalid frozen"):
        audit.inventory(tmp_path, active)


def test_no_archive_download_or_replacement(tmp_path):
    assert all(x["status"] == "missing" for x in audit.archive_status(tmp_path).values())
    assert not (tmp_path/"downloads").exists()
    (tmp_path/"downloads").mkdir()
    path = tmp_path/"downloads"/audit.REQUIRED_ARCHIVES[0]
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum mismatch"):
        audit.archive_status(tmp_path)
    assert path.read_bytes() == b"corrupt"


def test_read_only_parents_and_roster(tmp_path, monkeypatch):
    f = example()
    parents = make_parents(tmp_path, f)
    with pytest.raises(ValueError, match="Missing matching vessel"):
        audit.audit_vessel(tmp_path, parents)
    assert not (tmp_path/"enhancements/metadata/vtor_vessel").exists()
    product = vtor_vessel.build(tmp_path, parents)
    before = audit.inventory(tmp_path, tmp_path/"run")
    directory, schemas = audit.audit_vessel(tmp_path, parents)
    assert directory.samefile(audit.acq.filesystem_path(product))
    assert len(schemas) == 50
    assert schemas["vessel.review_history"]["rows"] == 0
    assert schemas["identity.blocking_audit"] != schemas["graph.blocking_audit"]
    assert schemas["vessel.associations"]["rows"] == 4
    assert audit.inventory(tmp_path, tmp_path/"run") == before
    monkeypatch.setattr(pipeline, "load_tables", lambda *a: dict(
        df_compiled=pd.DataFrame(f[0]), df_compiled_images=pd.DataFrame(f[1])))
    monkeypatch.setattr(omitted_observations, "load_omissions",
                        lambda *a: (tmp_path, pd.DataFrame(f[8]), pd.DataFrame(f[9])))
    assert audit.check_roster(tmp_path, parents.structural, None)["targets"] == 2
    f[1][0]["observation_id"] = "1"
    with pytest.raises(ValueError, match="association"):
        audit.check_roster(tmp_path, parents.structural, None)


def test_checkpoint_and_nested_fields(tmp_path):
    df = pd.DataFrame({"v": [0., None]})
    path = tmp_path/"example.json.gz"
    write_checkpoint(dict(dataframes={"a": df}, reports={"a": df}), path)
    tables = audit.checkpoint_tables(path)
    assert list(tables) == ["dataframes.a", "reports.a"]
    assert tables["dataframes.a"]["fields"][0]["nulls"] == 1
    (tmp_path/"manifest.json").write_text(json.dumps(dict(json_columns=["items"])))
    pq.write_table(pa.table({"items": [None, '[{"code":0},{"code":null}]', '[]']}), tmp_path/"all.parquet")
    (tmp_path/"products").mkdir()
    (tmp_path/"products/s.json").write_text('{"observations":[{"withheld":false}]}')
    fields = audit.legacy_fields(tmp_path, {"source": tmp_path})
    assert fields["unsplit/items/[]/code"] == {"int": 1, "NoneType": 1}
    assert fields["source/withheld"] == {"bool": 1}


def test_audit_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "integrity", lambda root: {"metrics": {"observations": 2}})
    monkeypatch.setattr(evidence, "enhancements", lambda root: {"metrics": {}})
    monkeypatch.setattr(audit, "capture", lambda *a: dict(
        baseline_sha256="a"*64, checkpoints={}, relations={}, nested_fields={}, locks=[],
        generated_files=[dict(path="sensitive", bytes=15)], warnings=["partial"]))
    result = evidence.audit_evidence(tmp_path, "unsplit_v1", tmp_path)
    assert result["metrics"]["generated_bytes"] == 15
    assert "sensitive" not in json.dumps(result)
    assert result["digests"]["audit_file"] == audit.sha256_file(tmp_path/"vtor-baseline.json")
    with pytest.raises(ValueError, match="already exists"):
        evidence.audit_evidence(tmp_path, "unsplit_v1", tmp_path)


def test_complete_capture_existing_products_only(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from opensarship import preparation, orientation_enhancements

    run = tmp_path/"reports/validation/local"
    run.mkdir(parents=True)
    for name in (audit.MANIFEST, audit.REFERENCE, audit.LEGACY_REFERENCE):
        path = tmp_path/name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"fixture")
    f = example()
    parents = make_parents(tmp_path, f)
    vtor_vessel.build(tmp_path, parents)
    monkeypatch.setattr(vtor_vessel, "resolve", lambda *args: parents)
    monkeypatch.setattr(vtor_vessel, "build", lambda *args: pytest.fail("Builder called"))
    path = tmp_path/"prepared.json.gz"
    write_checkpoint({"dataframes": {"observations": pd.DataFrame(f[0])}}, path)
    cfg = SimpleNamespace(checkpoint=lambda phase: path)
    monkeypatch.setattr(preparation, "latest_prepared", lambda root: (cfg, None, {}))
    monkeypatch.setattr(audit, "_verify_checkpoint", lambda *a: {"checkpoint_sha256": audit.sha256_file(path)})
    monkeypatch.setattr(audit, "_receipt", lambda *a: path)
    monkeypatch.setattr(pipeline, "load_tables", lambda *a: dict(
        df_compiled=pd.DataFrame(f[0]), df_compiled_images=pd.DataFrame(f[1])))
    monkeypatch.setattr(omitted_observations, "load_omissions",
                        lambda *a: (tmp_path, pd.DataFrame(f[8]), pd.DataFrame(f[9])))
    for module in (omitted_observations, orientation_enhancements):
        monkeypatch.setattr(module, "product_path", lambda *a: (tmp_path, None))
    inputs = tmp_path/"enhancements/vqa_inputs/unsplit_v1/product"
    inputs.mkdir(parents=True)
    pq.write_table(pa.table({"observation_id": ["0"], "split": ["all"]}), inputs/"all.parquet")
    manifest = dict(identity=dict(input_mode="enhancements", taxonomy_manifest_sha256="approved",
                                  reference_sha256=audit.sha256_file(tmp_path/audit.REFERENCE)),
                    json_columns=[], counts={"all": {"observations": 1, "membership_sha256": audit.membership_digest(["0"])}})
    (inputs/"manifest.json").write_text(json.dumps(manifest))
    # The synthetic structural parent lacks real prepared receipts. Substitute the
    # resolver's validated identity here without changing the actual fixture on disk.
    read = audit.read_json
    def read_fixture(p):
        m = read(p)
        if p == parents.structural/"manifest.json":
            m["identity"]["unsplit_manifest"] = audit.sha256_file(inputs/"manifest.json")
        return m
    monkeypatch.setattr(audit, "read_json", read_fixture)
    before = audit.inventory(tmp_path, run)
    source = dict(metrics=dict(scientific_reference_verified=True), digests={})
    result = audit.capture(tmp_path, "unsplit_v1", run, source, {"digests": {"taxonomy_manifest": "approved"}})
    assert len(result["relations"]) == 50 and len(result["checkpoints"]) == 8
    assert result["baseline"]["roster"]["targets"] == 2
    assert result["warnings"] and not result["cleanup_authorized"]
    assert before == audit.inventory(tmp_path, run)
    json.dumps(result, allow_nan=False)
    with pytest.raises(ValueError, match="Stale unsplit dependency"):
        audit._input(tmp_path, "unsplit_v1", parents.structural, {"taxonomy_manifest": "different"})
    pq.write_table(pa.table({"observation_id": ["1"], "split": ["all"]}), inputs/"all.parquet")
    manifest["counts"]["all"]["membership_sha256"] = audit.membership_digest(["1"])
    (inputs/"manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="omitted target"):
        audit._input(tmp_path, "unsplit_v1", parents.structural, {})
