"""Regression tests for the offline snapshot and private audit gate."""
from pathlib import Path
import sys
import shutil

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import measurement_inputs as mi, vtor_build as vb, vtor_comparison as vc
from opensarship import omitted_observations, pipeline, vtor_vessel as vv
from opensarship.ground_plane_manifest import SCHEMA as GROUND_SCHEMA
from opensarship.pipeline import sha256_file
from opensarship.split_exports import digest, read_json, write_json, verify_manifest
from test_vtor_vessel import example

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
import validate_release as runner
import publish_validation as publisher
from test_local_validation import sample_report

RUN = "20260101T000000Z-01234567"


def test_build_is_local_and_pinned(tmp_path):
    plan = runner.make_plan("vtor-build", tmp_path, enhancement_version="unsplit_v1", baseline_run=RUN)
    assert [s["name"] for s in plan] == ["pip-check", "pytest", "compile", "vtor-build-evidence"]
    assert plan[-1]["argv"][-4:] == ["--enhancement-version", "unsplit_v1", "--baseline-run", RUN]
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="publication"):
        publisher.public_payloads(dict(sample_report(), profile="vtor-build"))


def test_pinned_audit_requires_receipts(tmp_path):
    run = tmp_path/"reports/validation"/RUN
    run.mkdir(parents=True)
    path = run/"vtor-baseline.json"
    anchor = {"synthetic": True}
    write_json(path, dict(schema="opensarship-vtor-audit-v1", baseline=anchor, baseline_sha256=digest(anchor)))
    hashes = dict(baseline=digest(anchor), audit_file=sha256_file(path))
    write_json(run/"vtor-audit-evidence.json", dict(digests=hashes))
    report = dict(profile="vtor-audit", state="PASSED", run_id=RUN, enhancement_version="unsplit_v1",
                  commit_verified=True, commit="c"*40,
                  steps=[dict(name="vtor-audit-evidence", state="PASSED", digests=hashes)])
    write_json(run/"validation_report.json", report)
    assert vc.audit(tmp_path, "unsplit_v1") == (anchor, report["commit"], RUN)
    with pytest.raises(ValueError, match="incompatible"):
        vc.audit(tmp_path, "v2", RUN)
    with pytest.raises(ValueError, match="Invalid audit"):
        vc.audit(tmp_path, "unsplit_v1", "../"+RUN)
    other = run.parent/"other"
    other.mkdir()
    (other/path.name).write_bytes(path.read_bytes())
    with pytest.raises(ValueError, match="Expected one"):
        vc.audit(tmp_path, "unsplit_v1")
    path.write_text("{}")
    with pytest.raises(ValueError, match="receipt"):
        vc.audit(tmp_path, "unsplit_v1", RUN)


def test_decoded_comparison(tmp_path):
    a, b = tmp_path/"a", tmp_path/"b"
    table = pa.table({"id": range(300), "value": [None]*299+["a"]})
    pq.write_table(table, a, row_group_size=50)
    pq.write_table(table, b, row_group_size=299, compression="zstd")
    assert vc.compare(a, b, "x") == 300
    pq.write_table(table.set_column(1, "value", pa.array([None]*299+["b"])), b)
    with pytest.raises(ValueError, match="batch 1.*value"):
        vc.compare(a, b, "x")
    pq.write_table(table.slice(1), b)
    with pytest.raises(ValueError, match="population"):
        vc.compare(a, b, "x")


def test_select_rejects_duplicate_and_missing(tmp_path):
    for i in range(2):
        path = tmp_path/str(i)
        path.mkdir()
        write_json(path/"manifest.json", dict(same=True))
        if not i:
            assert vb.select(tmp_path, vb.fingerprint(path)).samefile(path)
    for value in (vb.fingerprint(path), "c"*64):
        with pytest.raises(ValueError, match="Missing or ambiguous"):
            vb.select(tmp_path, value)


def imagery(root, source, payload):
    hashes = {}
    for kind, family in vb.GROUND.items():
        identity = (dict(input_manifest=source) if not hashes else
                    dict(input_manifest_sha256=source, source_manifest_sha256=hashes["ground_plane_full"]))
        path = vb.acq.filesystem_path(root/"enhancements/imagery"/family/digest(identity))
        (path/"rasters").mkdir(parents=True)
        write_json(path/"records.json", [dict(image_id="r0", observation_id="0", source_sha256="a"*64,
                                               status="withheld", reason="synthetic")])
        write_json(path/"summary.json", dict(counts={"withheld": 1}))
        (path/"review_index.csv").write_text("id")
        write_json(path/"manifest.json", dict(schema=GROUND_SCHEMA, identity=identity, identity_sha256=path.name,
                   files={p.name: sha256_file(p) for p in path.iterdir() if p.is_file()}))
        hashes[kind] = vb.fingerprint(path)
    return vb.Imagery(hashes, source, payload)


def test_independent_snapshot_and_reuse(tmp_path, monkeypatch):
    f = example()
    f[0][0]["product_type"] = f[3][0]["product_type"] = "SLC"
    names = ("df_compiled", "df_compiled_images", "df_ship_raw", "df_scenes", "df_data_take_groups",
             "df_vessel_identity_edges", "df_cross_product_candidates", "df_image_characteristics")
    tables = {k: pd.DataFrame(v) for k, v in zip(names, f)}
    root = tmp_path
    reference = root/vc.REFERENCE
    reference.parent.mkdir(parents=True)
    reference.write_text("synthetic")
    metadata = root/"enhancements/metadata"
    for directory in (metadata/"vessel_taxonomy"/("v"+mi.tax.VERSION),
                      metadata/"observation_reconstruction"/("v"+mi.rec.VERSION), metadata):
        directory.mkdir(parents=True, exist_ok=True)
        write_json(directory/"manifest.json", {})
    for module in (vb.vtor, mi, pipeline):
        monkeypatch.setattr(module, "_verify_checkpoint", lambda cfg, i: {"checkpoint_sha256": str(i)})
        monkeypatch.setattr(module, "load_tables", lambda cfg, i, keys: {k: tables[k] for k in keys})
    for module in (mi, omitted_observations):
        monkeypatch.setattr(module, "load_omissions", lambda *a: (metadata, pd.DataFrame(f[8]), pd.DataFrame(f[9])))
    from test_vtor_metadata import sources
    data, checkpoints, _ = sources(metadata)
    monkeypatch.setattr(vb.vm, "source_frames", lambda *a: data)
    monkeypatch.setattr(vb.vm, "load_tables", lambda cfg, i, keys: {k: checkpoints[k] for k in keys})
    monkeypatch.setattr(vb.vm, "_verify_checkpoint", lambda cfg, i: {"checkpoint_sha256": str(i)})
    monkeypatch.setattr(vb, "require_finalized_dataset", lambda root: None)
    monkeypatch.setattr(vv, "_acquisitions", lambda *a: [])
    monkeypatch.setattr(mi, "load_orientation", lambda *a: (metadata, None))
    from test_vtor_raster import sources as raster_sources
    raster_data = raster_sources(metadata)
    monkeypatch.setattr(vb.vr.orientation, "load_orientation", lambda *a: (metadata, None))
    raster_data["df_image_research_eligibility"] = checkpoints["df_image_research_eligibility"]
    quality = raster_data["df_image_characteristics"]
    for field, values in checkpoints["df_image_characteristics"].items():
        if field not in quality:
            quality[field] = values
    monkeypatch.setattr(vb, "load_tables", lambda cfg, i, keys: {k: raster_data[k] for k in keys})
    # Supply the geometry columns used by the shared recovery kernel.
    for name, fields in {
        "orientation_labels": "ais_true_heading_deg ais_course_over_ground_deg manual_corrected_deg flag_heading_eligible flag_course_eligible flag_manual_orientation_eligible",
        "geometry_candidates": "target_error_px median_loo_error_px p90_loo_error_px inner_outer_direction_error_deg corner_direction_error_deg j_east_per_x j_east_per_y j_north_per_x j_north_per_y",
        "image_orientation_eligibility": "crop_status crop_origin_x_px crop_origin_y_px crop_center_x_px crop_center_y_px",
    }.items():
        file = metadata/(name+".parquet")
        pd.read_parquet(file).assign(**dict.fromkeys(fields.split())).to_parquet(file, index=False)
    from opensarship import vqa
    record = dict(image_id="r0", path="sample.tif", compiled=f[1][0], characterization={},
                  benchmark=dict(file_sha256="a"*64, image_representation="Patch_Uint8",
                                 resolved_polarization="VV", product_type="SLC", flag_image_usable=True))
    omissions = {k:{} for k in vqa.OBSERVED_FIELDS if k != "ais_speed_over_ground_knots"}
    frame = pd.DataFrame([dict(observation_id="0", product_type="SLC", split="all", image_records=[record],
                          reconstruction_record=dict(object_status="ship_candidate_not_independently_verified"),
                          ais_speed_over_ground_knots=3., label_omissions=omissions)])
    frame = frame.assign(**{k: f[0][0].get(k) for k in vb.recovery.MEASUREMENTS if k not in frame})
    monkeypatch.setattr(mi, "assemble", lambda *a: frame)
    inputs = mi.build(root, None, "unsplit_v1")
    cohort, slc = mi.cohort(inputs)
    assert slc == {"r0": ("0", "a"*64)}
    payload = sha256_file(inputs/"all.parquet")
    reuse = imagery(root, vb.fingerprint(inputs), payload)
    with pytest.raises(ValueError, match="ownership"):
        vb.ground(root, inputs, {}, reuse)
    with pytest.raises(ValueError, match="footprint input"):
        vb.ground(root, inputs, slc, vb.Imagery(reuse.manifests, "f"*64, payload))
    with pytest.raises(ValueError, match="payload"):
        vb.ground(root, inputs, slc, vb.Imagery(reuse.manifests, reuse.source_manifest, "f"*64))
    replays = []
    analyze = vb.vg.analytical_tables

    def count(*args):
        replays.append(1)
        return analyze(*args)

    monkeypatch.setattr(vb.vg, "analytical_tables", count)
    dest = vb.build(root, reuse=reuse)
    assert len(replays) == 2  # construction and independent verification
    result = verify_manifest(dest, vb.SCHEMA)["identity"]
    assert result["roster"]["targets"] == result["roster"]["native_images"] == 2
    assert result["cohort"] == cohort and cohort["targets"] == cohort["images"] == 1
    assert result["relations"]["structural.raster_attempts"]["rows"] == 2
    assert len(result["relations"]) == 50 + len(vb.vm.SPECS) + len(vb.vr.SPECS) + len(vb.recovery.SPECS)
    assert vb.read_recovery(dest, "directional_observations")["candidate_only"].to_pylist() == [True]
    assert vb.read_raster(dest, "raster_transforms")["raster_id"].null_count == 2
    assert vb.read_raster(dest, "channel_statistics", columns=["image_id"]).num_rows == 3
    assert result["relations"]["metadata.static_completions"]["rows"] == 14
    selected = vb.read_metadata(dest, "target_features", columns=["observation_id"],
                                filters=[("in_measurement_view", "==", False)])
    assert selected.to_pylist() == [{"observation_id":"1"}]
    with pytest.raises(ValueError, match="Unknown metadata"):
        vb.read_metadata(dest, "../unknown")
    assert vb.build(root, reuse=reuse).samefile(dest)
    assert len(replays) == 3  # warm reuse still replays once
    assert not (root/"enhancements/vqa_inputs").exists() and not (root/"outputs").exists()
    # Introduce the old products only now. Exercise the comparison adapter with
    # independently located copies and the original snapshot as reference.
    historical = vb.acq.filesystem_path(metadata/"vtor"/vb.vtor.VERSION)
    historical.mkdir(parents=True)
    component = result["components"]["structural"]
    structural = vb.acq.filesystem_path(root/component["path"])
    shutil.copytree(structural, historical/structural.name)
    anchor = dict(parents={k: result["components"][k]["sha256"] for k in ("structural", "identity", "graph")},
                  vessel=result["components"]["vessel"]["sha256"])
    assert len(vc.compare_layers(root, anchor, result)) == 50
    # Model the audited legacy partition for the integrated comparison gate.
    old = vb.acq.filesystem_path(root/"enhancements/vqa_inputs/unsplit_v1"/inputs.name)
    shutil.copytree(inputs, old)
    for name in (vc.MANIFEST, vc.LEGACY_REFERENCE):
        (root/name).write_text("reference")
    anchor.update(source={}, preparation={}, unsplit=vb.fingerprint(inputs), ground=reuse.manifests,
                  roster=result["roster"], references={p:sha256_file(root/p) for p in (vc.MANIFEST,vc.LEGACY_REFERENCE,vc.REFERENCE)},
                  checkpoints={str(i):str(i) for i in range(2,10)},
                  enhancements={k+"_manifest":vb.fingerprint(metadata) for k in ("taxonomy","reconstruction","omissions","orientation")})
    monkeypatch.setattr(vc, "latest_prepared", lambda root: (None,None,{}))
    monkeypatch.setattr(vc, "_verify_checkpoint", vb.vm._verify_checkpoint)
    monkeypatch.setattr(vc, "audit", lambda *args, **kwargs:(anchor, "a"*40, RUN))
    # The historical experiment needs a matched pair. Its complete gate is
    # exercised separately with both representations and a withheld length.
    monkeypatch.setattr(vc, "recovery_reference", lambda *args: metadata)
    monkeypatch.setattr(vc, "compare_recovery", lambda *args: {})
    report = vc.validate(root, "unsplit_v1", RUN, None, {}, anchor["enhancements"], vb.Stages(), data.copy())
    assert report["metrics"]["relations_equal"] == 50
    assert report["metrics"]["metadata_relations_verified"] == len(vb.vm.SPECS)
    assert report["metrics"]["raster_relations_verified"] == len(vb.vr.SPECS)
    assert report["metrics"]["recovery_relations_verified"] == len(vb.recovery.SPECS)
    assert report["digests"]["snapshot"] == vb.fingerprint(dest)
    # Run the same tiny corpus through isolated reconstruction and warm replay.
    # Stand in for the large prepared dataset and pixel kernels only.
    from opensarship import vtor_parity as vp
    run = root/"reports/validation"/RUN
    run.mkdir(parents=True)
    write_json(run/"validation_report.json", dict(profile="vtor-build", state="PASSED", run_id=RUN,
        commit_verified=True, commit="c"*40, enhancement_version="unsplit_v1",
        steps=[dict(name="vtor-build-evidence", state="PASSED", **report)]))
    (root/"dataset").mkdir()
    (root/"dataset/sample.tif").write_bytes(b"synthetic")
    monkeypatch.setattr(vp, "_verify_checkpoint", vb.vm._verify_checkpoint)
    monkeypatch.setattr(vp.preparation, "latest_prepared", vc.latest_prepared)
    monkeypatch.setattr(vp.preparation, "require_finalized_dataset", lambda *a, **kw: (None, {}))
    for policy in (vp.taxonomy, vp.source_taxonomies):
        monkeypatch.setattr(policy, "POLICY_PATH", vc.REFERENCE)

    def metadata_fixture(work, offline):
        assert offline and not (work/"enhancements").exists()
        for name in ("vessel_taxonomy", "observation_reconstruction"):
            shutil.copytree(metadata/name, work/"enhancements/metadata"/name)

    ground = vb.ground

    def pixels(work, inputs, slc, reuse):
        assert (work/"dataset/sample.tif").read_bytes() == b"synthetic"
        if reuse is None:
            assert not (work/"enhancements/imagery").exists()
            reuse = imagery(work, vb.fingerprint(inputs), payload)
        return ground(work, inputs, slc, reuse)

    monkeypatch.setattr(vp, "build_enhancements", metadata_fixture)
    monkeypatch.setattr(vb, "ground", pixels)
    parity = vp.validate(root, "unsplit_v1", RUN)
    assert parity["metrics"]["relations_equal"] == 79
    assert parity["metrics"]["graph_edges"] > 0 and parity["metrics"]["repeat_snapshot_equal"] == 1
    assert set(parity["local"]["assembly_seconds"]) == {"Cold", "Warm"}
    assert not list(run.parent.glob(".parity-*"))
    assert vb.fingerprint(dest) == report["digests"]["snapshot"]
    # The current-run comparison must work with no migration receipt.
    with monkeypatch.context() as ctx:
        ctx.setattr(vp, "candidate", lambda *_: pytest.fail("Unexpected migration dependency"))
        ctx.setattr(vp.preparation, "inspect_width_dataset", lambda *_: ({"exact_matches": True}, {}, []))
        ctx.setattr(vp.preparation, "load_preparation_manifest", lambda *_: {})
        ctx.setattr(vp.preparation, "_prepare_etl", lambda *_: (None, None, None))
        ctx.setattr(vp.preparation, "validate_scientific_audit", lambda *_: dict(
            approved_reference_status="PASSED", inventory={"sha256":"same"}))
        current = vb.components(root, dest)
        repeated = vp.validate(root, "unsplit_v1", current=(*current, {"inventory":"same"}))
        assert repeated["relations_equal"] == 79 and repeated["native_slc_files"] == 1
        with pytest.raises(ValueError, match="Independent preparation differs"):
            vp.validate(root, "unsplit_v1", current=(*current, {"inventory":"changed"}))
        assert not list(run.parent.glob(".parity-*")) and vp.preparation._reconstruction.get() is None
    from opensarship import vtor_consumers as consumers
    from opensarship.vtor_queries import Catalog
    parity_id = "20260101T000001Z-12345678"
    folder = run.parent/parity_id
    folder.mkdir()
    receipt = dict(profile="vtor-parity", state="PASSED", run_id=parity_id,
                   commit_verified=True, commit="d"*40, enhancement_version="unsplit_v1",
                   steps=[dict(name="vtor-parity-evidence", state="PASSED", **parity)])
    write_json(folder/"validation_report.json", receipt)
    catalog = Catalog.from_parity(root, parity_id)
    assert len(catalog.index["relations"]) == 79
    assert catalog.read("metadata.target_features", ["observation_id"],
                        [("in_measurement_view", "=", False)]).observation_id.tolist() == ["1"]
    assert catalog.enhancement_evidence("1")["recovery.directional_observations"].empty
    assert len(catalog.enhancement_evidence("1")["metadata.label_omissions"])
    with pytest.raises(ValueError, match="Unknown relation"):
        catalog.read("metadata.../unsafe")
    with pytest.raises(ValueError, match="fingerprint"):
        Catalog.from_snapshot(dest, expected_sha256="f"*64)
    # Exercise both notebook workflows with real verified tables and no legacy discovery.
    import json
    with monkeypatch.context() as ctx:
        ctx.chdir(root)
        for name in ("Build_Enhancements", "VTOR_Vessel_Review"):
            notebook = Path(__file__).resolve().parents[1]/"notebooks"/(name+".ipynb")
            scope = dict(input=lambda _: parity_id, display=lambda *a: None)
            for cell in json.loads(notebook.read_text(encoding="utf-8"))["cells"]:
                if cell["cell_type"] == "code":
                    assert not cell["outputs"] and cell["execution_count"] is None
                    exec("".join(cell["source"]), scope)
    # The synthetic scene ID "s0" has no Sentinel metadata. Use a valid SLC
    # collection for that parser only, then exercise both actual generators.
    with monkeypatch.context() as ctx:
        parsed = vqa.parse_sentinel1_product("S1A_IW_SLC__1SDV_20151008T102506_20151008T102535_008060_00B4A7_A1F1")
        ctx.setattr(vqa, "parse_sentinel1_product", lambda scene: parsed)
        consumer = consumers.validate(root, "unsplit_v1", parity_id)
        assert consumer["metrics"]["canonical_targets"] == 2 and consumer["metrics"]["accepted_paths"] == 0
        assert consumer["metrics"]["vqa_samples_equal"] == 1
        assert consumer["digests"]["snapshot"] == vb.fingerprint(dest)
        consumer_id = "20260101T000002Z-12345678"
        path = run.parent/consumer_id/"validation_report.json"
        path.parent.mkdir()
        reviewed = dict(receipt, profile="vtor-consumers", run_id=consumer_id,
                        steps=[dict(name="vtor-consumers-evidence", state="PASSED", **consumer)])
        write_json(path, reviewed)
        ctx.setattr(consumers, "read_partition", lambda *_: pytest.fail("Legacy read during replay"))
        replay = consumers.replay(root, "unsplit_v1", consumer_id, vb.Stages())
        assert replay["digests"] == consumer["digests"]
        assert replay["metrics"]["vqa_samples_equal"] == 1
        assert replay["local"]["cleanup_authorized"] is False
        consumer["digests"]["vqa_rows"] = "0"*64
        write_json(path, reviewed)
        with pytest.raises(ValueError, match="replay differs"):
            consumers.replay(root, "unsplit_v1", consumer_id, vb.Stages())
        assert not (root/"outputs").exists()
    receipt["steps"][0]["local"]["candidate_commit"] = "b"*40
    write_json(folder/"validation_report.json", receipt)
    with pytest.raises(ValueError, match="binding"):
        Catalog.from_parity(root, parity_id)
    metadata_path = vb.acq.filesystem_path(root/result["components"]["metadata"]["path"])
    bad = metadata_path/"group_members.parquet"
    original = bad.read_bytes()
    bad.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        vb.read_metadata(dest, "group_members")
    with pytest.raises(ValueError, match="hash mismatch"):
        Catalog.from_snapshot(dest)
    bad.write_bytes(original)
    (inputs/"all.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        vb.build(root, reuse=reuse)


def test_measurement_assembly_uses_checkpoints_only(monkeypatch, tmp_path):
    obs = pd.DataFrame(dict(observation_id=["a", "b", "c"], patch_area_px=[4, 1, 4]))
    images = pd.DataFrame(dict(image_id=["aa", "bb", "cc"], observation_id=obs.observation_id))
    targets = obs.assign(flag_observation_omitted=[False, False, True])
    physical = images.assign(flag_image_omitted=[False, True, False])
    data = {7: dict(df_compiled=obs, df_compiled_images=images),
            9: dict(df_phase9_observation_eda=obs[["observation_id"]].assign(flag_task_sar_manual_length_candidate=True)),
            8: dict(df_image_characteristics=None, df_image_research_eligibility=None)}
    monkeypatch.setattr(mi, "load_tables", lambda cfg, phase, keys: data[phase])

    def catalog(frame, source, char, eligibility, excluded, policy):
        assert excluded == {"bb"} and policy == mi.POLICY
        assert frame.eligible_sar_manual_length.tolist() == [True, False, False]
        return source.copy()

    monkeypatch.setattr(mi, "research_image_catalog", catalog)
    monkeypatch.setattr(mi, "assemble_enhanced_frame", lambda root, cfg, tables, *args: tables)
    tables = mi.assemble(tmp_path, None, None, None, targets, physical)
    assert tables["df_experimental_observations"].split.tolist() == ["all"]*3
    assert tables["df_experimental_dual_views"].empty
    with pytest.raises(ValueError, match="Target coverage"):
        mi.assemble(tmp_path, None, None, None, targets.iloc[:2], physical)


@pytest.mark.parametrize("profile", list(runner.VTOR_PROFILES))
def test_single_receipt_with_timings(tmp_path, monkeypatch, capsys, profile):
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "checkout", lambda: ("c"*40, "fixture", "", False))
    monkeypatch.setattr(runner, "version_at_commit", lambda *args: "0.19.2")
    monkeypatch.setattr(runner.importlib.util, "find_spec",
                        lambda name: SimpleNamespace(origin=tmp_path/"src/opensarship/__init__.py"))
    extra = ["--"+runner.VTOR_INPUTS[profile]+"-run", RUN] if profile in runner.VTOR_INPUTS else []
    monkeypatch.setattr(sys, "argv", ["validate_release.py", "--profile", profile, "--yes", *extra])

    def execute(argv, log, **kwargs):
        if "--junitxml" in argv:
            Path(argv[-1]).write_text('<testsuite tests="1"/>')
        if "--output" in argv:
            write_json(Path(argv[argv.index("--output")+1]), dict(metrics={"relations_equal": 50},
                       digests={"snapshot": "a"*64}, local=dict(audit_run=RUN, imagery="verified reuse",
                       relations={"structural.observations": 2}, stage_seconds={"Graph": 1.25})))
        return 0

    monkeypatch.setattr(runner, "run_command", execute)
    assert runner.main() == 0
    console = capsys.readouterr().out
    assert "MILP" not in console
    assert "Working directory\n"+str(tmp_path)+"\nProfile" in console
    assert "Local report\n" in console and "validation_report.json\nMarkdown\n" in console
    path = tmp_path/read_json(tmp_path/"reports/validation/latest.json")["report"]
    receipt = read_json(path)
    assert receipt["state"] == "PASSED" and receipt["commit_verified"]
    assert receipt["steps"][-1]["local"]["relations"]["structural.observations"] == 2
    assert "Graph" in path.with_suffix(".md").read_text(encoding="utf-8")
    assert not (path.parent/f".{profile}.pending").exists()
    assert list(path.parent.glob("*.json")) == [path]


def test_verified_replay_is_local_and_checks_bytes(tmp_path):
    calls = []
    identity = dict(test=True)
    path = tmp_path/digest(identity)
    path.mkdir()
    file = path/"rows"
    file.write_bytes(b"original")
    write_json(path/"manifest.json", dict(schema="test", identity=identity, identity_sha256=path.name,
               files={"rows": sha256_file(file)}))

    @vb.vtor.verified_once("test")
    def check(directory, *, reconstruct=False):
        calls.append(reconstruct)
        return verify_manifest(directory, "test")

    with vb.vtor.verification_scope():
        check(path)
        check(path)
        check(path, reconstruct=True)
        assert calls == [False, True]
        file.write_bytes(b"corrupt")
        with pytest.raises(ValueError, match="hash mismatch"):
            check(path)
    file.write_bytes(b"original")
    check(path)
    assert calls == [False, True, False]
