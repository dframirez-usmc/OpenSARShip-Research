"""Rebuild, compatibility and local-only regression checks."""
import sys

import pytest

from opensarship import unsplit_inputs as ui
from opensarship.pipeline import sha256_file
from opensarship.split_exports import SCHEMA, digest, verify_manifest, write_json
import validation_evidence as evidence
from test_vtor_build import RUN, publisher, runner, sample_report


@pytest.mark.parametrize("profile", ["vtor-replay"])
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


def test_rebuild_plan(tmp_path):
    plan = runner.make_plan("vtor-rebuild", tmp_path, enhancement_version="unsplit_v1")
    assert [x["name"] for x in plan] == ["pip-check", "pytest", "compile", "vtor-rebuild-evidence"]
    assert plan[-1]["argv"][-2:] == ["--enhancement-version", "unsplit_v1"]
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile="vtor-rebuild"))
    for name in ("vtor-rehearsal", "vtor-retirement", "vtor-post-cleanup"):
        with pytest.raises(ValueError):
            runner.make_plan(name, tmp_path)


@pytest.mark.parametrize("case", ["ok", "drift", "interrupted"])
def test_rebuild_scoped_checks(tmp_path, monkeypatch, case):
    from types import SimpleNamespace
    from opensarship import preparation as prep, vtor_build as vb
    cfg = SimpleNamespace(output_root=tmp_path/"out")
    source = dict(approved_reference_status="PASSED", counts=dict(files=5, images=3, observations=2, xml_files=1),
                  reference_differences=[], count_deltas={})
    source.update({k:dict(sha256=k) for k in evidence.FINGERPRINTS})
    def prepare(root, *, offline, canonical_only, _details):
        assert root == tmp_path and offline and canonical_only and _details
        return cfg, source, "rebuilt"
    def build(root, version, *, stages):
        assert version == "unsplit_v1" and vb.require_finalized_dataset(root) is cfg
        if case == "interrupted":
            raise KeyboardInterrupt
        return root
    def final(root, **kwargs):
        assert prep._reconstruction.get() is None
        return cfg, source if case == "ok" else dict(source, file_inventory=dict(sha256="changed"))
    index = dict(roster=dict(targets=2, native_images=3), cohort=dict(targets=1, images=2),
                 relations={"metadata.rows":dict(rows=2)}, components={"metadata":dict(sha256="test")})
    write_json(tmp_path/"manifest.json", dict(columns=["id"]))
    monkeypatch.setattr(prep, "prepare_dataset", prepare)
    monkeypatch.setattr(prep, "require_finalized_dataset", final)
    monkeypatch.setattr(vb, "build", build)
    monkeypatch.setattr(vb, "components", lambda *_:(index, {"measurements":tmp_path}))
    if case == "ok":
        result = evidence.rebuild(tmp_path, "unsplit_v1")
        assert result["metrics"]["relations_verified"] == 1
        assert result["local"]["preparation"] == "rebuilt"
        assert "Independent canonical integrity" in result["local"]["stage_seconds"]
    else:
        with pytest.raises(KeyboardInterrupt if case == "interrupted" else ValueError):
            evidence.rebuild(tmp_path, "unsplit_v1")
    assert prep._reconstruction.get() is None


def test_concise_rebuild_console(tmp_path, capsys):
    cmd = """print('[VTOR 01] RUNNING | Golden dataset and preparation')
print('Starting: Inventory')
print("Omission summary: {'retained_images': 1234, 'retained_observations': 12, 'extra': 5}")
print('[VTOR 01] PASSED | Golden dataset and preparation | 1.0 s')
"""
    log = tmp_path/"check.log"
    assert runner.run_command([sys.executable,"-u","-c",cmd,"vtor-rebuild"], log, root=tmp_path) == 0
    output = capsys.readouterr().out
    assert "12 observations | 1,234 images" in output and "extra" not in output
    assert "Starting:" not in output and "extra" in log.read_text()


def test_rebuild_defaults_and_repeat(tmp_path, monkeypatch):
    monkeypatch.setenv("MSYSTEM", "MINGW64")
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(sys, "argv", ["runner"])
    a, _, _ = runner.parse_options()
    assert a.profile == "vtor-rebuild" and a.enhancement_version == "unsplit_v1"
    assert a.yes and a.progress == a.color == "always" and not (a.publish or a.repeat or a.allow_new_split)
    monkeypatch.setenv("NO_COLOR", "1")
    sys.argv.extend(["--repeat", "--no-yes", "--progress", "never"])
    a, _, _ = runner.parse_options()
    assert a.repeat and not a.yes and a.progress == "never" and not runner.color_enabled(a.color)
    assert runner.make_plan(a.profile, tmp_path, repeat=True)[-1]["argv"][-1] == "--repeat"
    sys.argv.extend(["--profile", "full"])
    with pytest.raises(SystemExit, match="2"):
        runner.parse_options()
    monkeypatch.setattr(sys, "argv", ["runner", "--profile", "full"])
    assert not runner.parse_options()[0].yes


def test_two_verified_imagery_products(tmp_path, monkeypatch):
    from opensarship import vtor_build as vb, ground_plane_product as product, ground_plane_quality as quality
    from test_vtor_build import imagery
    inputs = tmp_path/"measurements"
    inputs.mkdir()
    write_json(inputs/"manifest.json", {})
    refs = imagery(tmp_path, vb.fingerprint(inputs), "unused")
    full, compact = [vb.select(tmp_path/"enhancements/imagery"/family, refs.manifests[k])
                     for k,family in vb.GROUND.items()]
    calls = []
    verify = vb.verify_ground_manifest
    def checked(path):
        calls.append(path)
        verify(path)
        return path
    monkeypatch.setattr(product, "build", lambda *_: checked(full))
    monkeypatch.setattr(quality, "quality_identity", lambda *_: vb.read_json(compact/"manifest.json")["identity"])
    monkeypatch.setattr(quality, "verify_quality_pixels", checked)
    monkeypatch.setattr(vb, "verify_ground_manifest", lambda *_: pytest.fail("Duplicate scan"))
    slc = {"r0": ("0", "a"*64)}
    assert len(vb.ground(tmp_path, inputs, slc, None)) == 2 and calls == [full, compact]
    (compact/"review_index.csv").write_text("changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        vb.ground(tmp_path, inputs, slc, None)
