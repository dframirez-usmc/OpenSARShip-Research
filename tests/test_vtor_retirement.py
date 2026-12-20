"""Read-only inventory, compatibility and local-only regression checks."""
import gzip
import json
import sys

import pytest

from opensarship import unsplit_inputs as ui, vtor_retirement as vr
from opensarship.pipeline import sha256_file
from opensarship.split_exports import SCHEMA, digest, verify_manifest, write_json
from test_vtor_build import RUN, imagery, publisher, runner, sample_report


@pytest.mark.parametrize("profile", ["vtor-replay", "vtor-retirement"])
def test_private_profiles(tmp_path, monkeypatch, profile):
    plan = runner.make_plan(profile, tmp_path, consumer_run=RUN)
    assert plan[-1]["argv"][-2:] == ["--consumer-run", RUN]
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile=profile))
    for extra in ([], ["--consumer-run", "../"+RUN], ["--consumer-run", RUN, "--publish"],
                  ["--consumer-run", RUN, "--allow-new-split"]):
        monkeypatch.setattr(sys, "argv", ["runner", "--profile", profile, "--yes", *extra])
        with pytest.raises(SystemExit, match="2"):
            runner.main()


def test_compatibility_export_and_prior_namespace(tmp_path, monkeypatch):
    version = "unsplit_v1"
    source = dict(schema=SCHEMA, enhancement_version=version, input_mode="enhancements",
                  phase_checkpoints={}, reference_sha256="r", pyarrow="test",
                  generators={"split_exports.py":"a", "research_catalog.py":"b"})
    for key in ("orientation", "omissions", "taxonomy", "reconstruction"):
        source[key+"_manifest_sha256"] = key
    native = tmp_path/digest(source)
    native.mkdir()
    data = native/"all.parquet"
    data.write_bytes(b"measurement")
    write_json(native/"manifest.json", dict(schema=SCHEMA, identity=source, identity_sha256=native.name,
               counts={"all":{"observations":1}}, columns=[], json_columns=[], files={data.name:sha256_file(data)}))
    monkeypatch.setattr(ui, "latest_prepared", lambda *_:(None, None, None))
    monkeypatch.setattr(ui.measurements, "build", lambda *_:native)
    monkeypatch.setattr(ui.measurements, "load_omissions", lambda *_:(None, [0, 1], None))
    dest = ui.build_unsplit_inputs(tmp_path, version)
    manifest = verify_manifest(dest, SCHEMA)
    assert manifest["export_omitted_observations"] == 1
    assert ui.build_unsplit_inputs(tmp_path, version) == dest
    manifest["identity"].pop("measurement_manifest")
    manifest["identity"]["generator_sha256"] = ui._LEGACY[1]
    manifest["identity_sha256"] = digest(manifest["identity"])
    prior = dest.rename(dest.parent/manifest["identity_sha256"])
    write_json(prior/"manifest.json", manifest)
    assert ui.build_unsplit_inputs(tmp_path, version) == prior and not dest.exists()
    (prior/data.name).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash mismatch"):
        ui.build_unsplit_inputs(tmp_path, version)
    assert data.read_bytes() == b"measurement"


def test_historical_subset_and_reference_holds(tmp_path):
    paths = {}
    ground = imagery(tmp_path, "source", "payload").manifests
    for key, family in vr.vb.GROUND.items():
        paths[key] = vr.vb.select(tmp_path/"enhancements/imagery"/family, ground[key])
    current = paths["ground_plane_full"]
    old = current.parent/("1"*64)
    (old/"rasters").mkdir(parents=True)
    for name in vr.CONTROLS:
        (old/name).write_bytes(b"historical")
    for folder in (current, old):
        (folder/"rasters/image.tiff").write_bytes(b"equal")
    (current/"rasters/extra.tif").write_bytes(b"additional")

    def inventory():
        return vr.index(vr.vtor_audit.inventory(tmp_path, tmp_path/"unused")[0])

    original = inventory()

    def review():
        return vr.compare_products(tmp_path, original, inventory(), ground)[0]

    assert review()["disposition"] == "archive_review" and review()["matched_bytes"] == 5
    report = tmp_path/"reports/manifest.json"
    report.parent.mkdir()
    write_json(report, dict(parent=sha256_file(old/"manifest.json")))
    assert review()["disposition"] == "retain_referenced"
    (old/"unknown").write_text("later")
    assert review()["disposition"] == "retain_changed"
    (current/"rasters/image.tiff").write_bytes(b"modified")
    with pytest.raises(ValueError, match="retained imagery"):
        review()


def test_preview_writes_only_private_ledger(tmp_path, monkeypatch):
    run = tmp_path/"reports/validation"/RUN
    run.mkdir(parents=True)
    anchor = dict(ground=imagery(tmp_path, "source", "payload").manifests, unsplit="manifest")
    entries, _ = vr.vtor_audit.inventory(tmp_path, run)
    def audit(*args, generated):
        generated.extend(entries)
        return anchor, None, RUN

    monkeypatch.setattr(vr.vtor_consumers, "replay", lambda *_:dict(metrics={}, local=dict(audit_run=RUN),
                        digests=dict(baseline=digest(anchor), input_namespace="sample")))
    monkeypatch.setattr(vr.vtor_comparison, "audit", audit)
    monkeypatch.setattr(vr.vb, "select", lambda *_:tmp_path)
    monkeypatch.setattr(vr, "verify_manifest", lambda *_:{"identity_sha256":"sample"})
    source = dict(approved_reference_status="PASSED", counts=dict(files=1))
    monkeypatch.setattr(vr.preparation, "require_finalized_dataset", lambda *a, **kw:(None, source))
    monkeypatch.setattr(vr.vtor_parity, "verify_prepared", lambda *_:None)
    result = vr.validate(tmp_path, "unsplit_v1", RUN, run)
    ledger = run/"inventory.json.gz"
    assert result["digests"]["inventory"] == sha256_file(ledger)
    assert result["metrics"]["deletion_count"] == result["metrics"]["archives_verified"] == 0
    assert result["local"]["cleanup_authorized"] is False
    assert list(run.iterdir()) == [ledger]
    with gzip.open(ledger, "rt") as f:
        assert json.load(f)["files"] == entries
    assert vr.vtor_audit.inventory(tmp_path, run)[0] == entries
    with pytest.raises(FileExistsError):
        vr.validate(tmp_path, "unsplit_v1", RUN, run)
    source["approved_reference_status"] = "REVIEW"
    with pytest.raises(ValueError, match="Scientific reference"):
        vr.validate(tmp_path, "unsplit_v1", RUN, run)
