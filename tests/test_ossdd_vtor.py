"""Offline structural VTOR component verification; no real archive dependency."""
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import dataset_model
from opensarship.ossdd import acquisition, setup
from opensarship.ossdd import vtor as ov
from opensarship.split_exports import read_json, write_json
from test_ossdd import pinned, fixture_zip
from test_dataset_model import make_canonical


def prepared(root, monkeypatch):
    pinned(root, monkeypatch)
    return Path(setup(root, offline=True)["local"]["catalog"])


def test_structural_component_conserves_source_relations_and_graph(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    before = acquisition.sha256(native / "manifest.json")
    monkeypatch.setattr(acquisition, "verified_archive", lambda *_: pytest.fail("unexpected archive scan"))
    result = ov.run(tmp_path, native)
    assert ov.run(tmp_path, native) == result
    assert acquisition.sha256(native / "manifest.json") == before
    comp = ov.Component(tmp_path, result["local"]["component"])
    assert all(comp.read(name).equals(pq.read_table(native / (name + ".parquet"))) for name in ov.NATIVE)
    assert comp.read("source_releases").num_rows == 1
    context = comp.read("patch_contexts").to_pylist()[0]
    assert context["source_product_id"] is None and context["source_transform_json"] is None
    assert context["source_window_x_px"] is None and context["source_window_y_px"] is None
    assert context["registration_status"] == "unresolved"
    assert context["observation_association_status"] == "not_evaluated"
    assert result["metrics"]["physical_measurements"] == result["metrics"]["observations_associated"] == 0
    graph = comp.graph()
    assert len(graph) == 17
    assert graph.number_of_edges() == 30
    assert all(n.startswith("ossdd.") for n in graph)
    assert all(d["status"] == "source" for *_, d in graph.edges(data=True))
    # Unknown/documentation files are preserved even without a patch link.
    assert comp.read("source_files", filters=[("role", "=", "other")]).num_rows == 1
    asset = comp.read("source_files", filters=[("role", "=", "other")]).to_pylist()[0]
    path = comp.source_path(asset["file_id"])
    assert path.read_bytes() == b"retain me"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="asset bytes differ"):
        comp.source_path(asset["file_id"])


def test_graph_replay_rejects_logical_tampering_even_if_rehashed(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    path, _ = ov.build(tmp_path, native)
    file = path / "graph_edges.parquet"
    original = pq.read_table(file)
    rows = original.to_pylist()
    rows[0]["target_id"] = "canonical.observations|invented"
    pq.write_table(pa.Table.from_pylist(rows, schema=original.schema), file)
    m = read_json(path / "manifest.json")
    m["files"][file.name] = acquisition.sha256(file)
    write_json(path / "manifest.json", m)
    with pytest.raises(ValueError, match="projection differs: graph_edges"):
        ov.verify(tmp_path, path)


def test_source_catalog_rehashed_after_attachment_is_rejected(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    path, _ = ov.build(tmp_path, native)
    summary = native / "summary.json"
    write_json(summary, {"changed": True})
    m = read_json(native / "manifest.json")
    m["files"][summary.name] = acquisition.sha256(summary)
    write_json(native / "manifest.json", m)
    with pytest.raises(ValueError, match="source catalog or extracted inventory differs"):
        ov.verify(tmp_path, path)


def test_rehashed_source_catalog_with_bad_foreign_key_rejected(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    file = native / "detections.parquet"
    t = pq.read_table(file)
    rows = t.to_pylist()
    rows[0]["patch_id"] = "unresolved"
    pq.write_table(pa.Table.from_pylist(rows, schema=t.schema), file)
    m = read_json(native / "manifest.json")
    m["files"][file.name] = acquisition.sha256(file)
    write_json(native / "manifest.json", m)
    with pytest.raises(ValueError, match="detection lineage"):
        ov.build(tmp_path, native)


def test_preserves_count_warning_and_source_kind_namespaces(tmp_path, monkeypatch):
    archive = fixture_zip(tmp_path / "downloads/ossdd" / acquisition.ARCHIVE,
                          aabb="3\n1 1 2 7 5\n3 2 3 8 6\n",
                          rbb="3\n1 1 2 7 2 7 5 1 5 4 4\n3 2 3 8 3 8 6 2 6 5 5\n")
    monkeypatch.setattr(acquisition, "ARCHIVE_SHA256", acquisition.sha256(archive))
    native = setup(tmp_path, offline=True)["local"]["catalog"]
    result = ov.run(tmp_path, native, verify_source=True)
    assert result["local"]["source_files_rehashed"]
    assert result["metrics"]["count_mismatch_patches"] == 1
    c = ov.Component(tmp_path, result["local"]["component"])
    assert [r["missing_instance_index"] for r in c.read("annotation_files").to_pylist()] == [2, 2]
    assert len({r["detection_id"] for r in c.read("detections").to_pylist()}) == 4
    assert result["metrics"]["aabb_annotations"] == result["metrics"]["rbb_annotations"] == 2


def test_composition_preserves_base_fingerprint_and_has_disjoint_graph(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    canonical, _ = make_canonical(tmp_path, monkeypatch)
    base = dataset_model.publish(tmp_path, canonical)
    base_sha = acquisition.sha256(base / "manifest.json")
    canon_sha = acquisition.sha256(canonical / "manifest.json")
    result = ov.run(tmp_path, native, base_model=base)
    model = ov.Model(tmp_path, result["local"]["model"])
    assert model.mode == "canonical"
    assert model.read("canonical.source_files").num_rows == 5
    assert model.read("ossdd.detections").num_rows == 3
    assert ov.attach(tmp_path, base, result["local"]["component"]) == model.directory
    assert acquisition.sha256(base / "manifest.json") == base_sha
    assert acquisition.sha256(canonical / "manifest.json") == canon_sha
    graph = model.graph(node_types={"observations", "ossdd.detections"})
    assert len(graph) == 5
    assert graph.number_of_edges() == 0
    # Even a self-consistent new base manifest is not the bound artifact.
    m = read_json(base / "manifest.json")
    m["extra"] = "changed"
    write_json(base / "manifest.json", m)
    with pytest.raises(ValueError, match="attachment inputs differ"):
        ov.Model(tmp_path, model.directory)


def test_reject_wrong_catalog_family_and_symlink(tmp_path, monkeypatch):
    native = prepared(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="expected artifact family"):
        ov.build(tmp_path, tmp_path / "outside")
    alias = native.parent / "alias"
    try:
        alias.symlink_to(native, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError, match="Symbolic link or reparse point"):
        ov.build(tmp_path, alias)


def test_vtor_cli_receipt(monkeypatch, capsys, tmp_path):
    import runpy
    script = Path(__file__).resolve().parents[1] / "scripts/build_ossdd_vtor.py"
    calls = []
    def fake_run(root, catalog, **kw):
        calls.append((catalog, kw))
        return {"metrics": {"patches": 1}, "local": {"component": "component"}, "digests": {}}
    monkeypatch.setattr(ov, "run", fake_run)
    main = runpy.run_path(str(script))["main"]
    receipt = tmp_path / "receipt.json"
    assert main(["--catalog", "catalog", "--base-model", "base", "--verify-source", "--output", str(receipt)]) == 0
    assert calls == [(Path("catalog"), {"base_model": Path("base"), "verify_source": True})]
    assert read_json(receipt)["metrics"] == {"patches": 1}
    assert "Verified OSSDD VTOR component" in capsys.readouterr().out


def test_local_validation_profile_is_explicit_and_offline(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import validate_release as runner
    from validation_profiles import public_profile_valid
    with pytest.raises(ValueError, match="requires an exact"):
        runner.make_plan("ossdd-vtor", tmp_path)
    plan = runner.make_plan("ossdd-vtor", tmp_path, ossdd_catalog="source-catalog",
                            ossdd_base_model="base", verify_ossdd_source=True)
    assert [s["name"] for s in plan] == ["pip-check", "pytest", "compile", "ossdd-vtor"]
    assert plan[-1]["argv"][2:6] == ["scripts/build_ossdd_vtor.py", "--catalog", "source-catalog", "--output"]
    assert "--base-model" in plan[-1]["argv"] and "--verify-source" in plan[-1]["argv"]
    assert plan[-1]["evidence"].endswith("ossdd-vtor.json")
    assert not public_profile_valid("ossdd-vtor")
    with pytest.raises(ValueError, match="require ossdd-vtor"):
        runner.make_plan("ossdd", tmp_path, ossdd_catalog="source-catalog")


@pytest.mark.parametrize("ordinary", [r"D:\Code\OpenSARShip", r"\\server\share\OpenSARShip"])
@pytest.mark.parametrize("extended_root,extended_artifact", [(False, True), (True, False), (True, True), (False, False)])
def test_manifest_ref_same_windows_namespace(monkeypatch, ordinary, extended_root, extended_artifact):
    """Exercise mixed drive/UNC namespaces with Windows path semantics on any OS."""
    from pathlib import PureWindowsPath
    from opensarship import acquisition as acq

    ordinary = PureWindowsPath(ordinary)
    normalize = lambda p: PureWindowsPath(acq.windows_extended_path(p))
    root = normalize(ordinary) if extended_root else ordinary
    artifact = ordinary / "enhancements" / "metadata" / "fixture"
    if extended_artifact:
        artifact = normalize(artifact)
    checked = []
    monkeypatch.setattr(acq, "filesystem_path", normalize)
    monkeypatch.setattr(acquisition, "check_file", checked.append)
    monkeypatch.setattr(acquisition, "sha256", lambda path: "manifest-hash")
    assert ov.ref(root, artifact) == dict(path="enhancements/metadata/fixture", sha256="manifest-hash")
    assert checked == [normalize(artifact) / "manifest.json"]
    # A similarly named sibling must not be read or fingerprinted.
    with pytest.raises(ValueError):
        ov.ref(root, ordinary.with_name(ordinary.name + "-outside") / "fixture")
    assert len(checked) == 1
