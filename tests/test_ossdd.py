"""Offline synthetic OSSDD fixtures; no Hugging Face traffic or canonical data."""
import io
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import zipfile

import numpy as np
import pytest
import tifffile

from opensarship.ossdd import acquisition as a, inventory, annotations, setup
from opensarship.ossdd.catalog import Catalog, check_annotations


def raster(dtype):
    stream = io.BytesIO()
    tifffile.imwrite(stream, np.zeros((8, 10), dtype=dtype))
    return stream.getvalue()


def fixture_zip(path, *, extras=(), aabb="2\n1 1 2 7 5 4 4\n2 0 1 2 2\n",
                rbb="1\n1 1 2 7 2 7 5 1 5\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("OSSDD/metadata.csv", "file_name,split,class\nscene_01.tif,train,water\n")
        for role in ("VV", "VH"):
            z.writestr(f"OSSDD/Chip_{role}/Chip_{role}_scene_01.tif", raster("float32"))
        z.writestr("OSSDD/Rotated_Masks/Rotated_Mask_scene_01.tif", raster("uint8"))
        z.writestr("OSSDD/Metadata_aabb/Metadata_aabb_scene_01.txt", aabb)
        z.writestr("OSSDD/Metadata_rbb/Metadata_rbb_scene_01.txt", rbb)
        z.writestr("OSSDD/unknown.txt", "retain me")
        for name, value in extras:
            z.writestr(name, value)
    return path


def pinned(tmp_path, monkeypatch):
    path = fixture_zip(tmp_path / "downloads" / "ossdd" / a.ARCHIVE)
    monkeypatch.setattr(a, "ARCHIVE_SHA256", a.sha256(path))
    return path


def test_offline_ingestion_warm_reuse_and_source_preservation(tmp_path, monkeypatch):
    path = pinned(tmp_path, monkeypatch)
    original = path.read_bytes()
    canonical = tmp_path / "dataset"
    canonical.mkdir()
    (canonical / "keep").write_bytes(b"canonical")
    monkeypatch.setattr(a, "hub_download", lambda *args: pytest.fail("unexpected network"))
    monkeypatch.setattr(a, "token_for_download", lambda **kw: pytest.fail("unexpected credential lookup"))
    result = setup(tmp_path, offline=True)
    repeat = setup(tmp_path, offline=True)
    assert result == repeat
    assert path.read_bytes() == original and (canonical / "keep").read_bytes() == b"canonical"
    c = Catalog(result["local"]["catalog"])
    assert result["metrics"]["source_files"] == 7
    assert result["metrics"]["aabb_annotations"] == 2
    assert result["metrics"]["rbb_annotations"] == 1
    assert c.read("patches").to_pylist()[0]["source_split"] == "train"
    assert c.read("source_files", filters=[("role", "=", "other")]).num_rows == 1
    boxes = c.read("detections").to_pylist()
    assert len({b["detection_id"] for b in boxes}) == 3
    assert boxes[-1]["coordinates"] == [1, 2, 7, 2, 7, 5, 1, 5]
    assert c.read("rasters").num_rows == 3
    assert result["metrics"]["rows_without_source_center"] == {"aabb": 1, "rbb": 1}
    assert (boxes[0]["center_x"], boxes[0]["center_y"]) == (4, 4)
    assert all(b["center_x"] is None and b["center_y"] is None for b in boxes[1:])


@pytest.mark.parametrize("member", ["../escape", "/abs", "C:/escape", "a/../b", "a/NUL.txt"])
def test_unsafe_archive_member_rejected(tmp_path, member):
    path = fixture_zip(tmp_path / "test.zip", extras=[(member, b"bad")])
    with zipfile.ZipFile(path) as z, pytest.raises(ValueError):
        inventory.members(z)


def test_archive_collision_and_link_rejected(tmp_path):
    link = zipfile.ZipInfo("link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for specials in [[("Case/f.txt", "x"), ("case/other.txt", "y")], [(link, "target")]]:
        path = fixture_zip(tmp_path / "test.zip", extras=specials)
        with zipfile.ZipFile(path) as z, pytest.raises(ValueError):
            inventory.members(z)


def test_dry_run_no_writes_and_offline_missing(tmp_path):
    assert a.plan(tmp_path)["archive_present"] is False
    assert not list(tmp_path.iterdir())
    with pytest.raises(FileNotFoundError):
        setup(tmp_path, offline=True)
    assert not list(tmp_path.iterdir())


def test_hash_mismatch_preserves_zip(tmp_path):
    archive = fixture_zip(tmp_path / "downloads" / "ossdd" / a.ARCHIVE)
    before = archive.read_bytes()
    with pytest.raises(ValueError, match="SHA-256"):
        setup(tmp_path, offline=True)
    assert archive.read_bytes() == before and not (tmp_path / "enhancements").exists()


def test_tamper_rejected_without_repair(tmp_path, monkeypatch):
    pinned(tmp_path, monkeypatch)
    result = setup(tmp_path, offline=True)
    target = Path(result["local"]["source"]) / "files" / "OSSDD" / "unknown.txt"
    target.write_text("changed")
    with pytest.raises(ValueError, match="source differs"):
        setup(tmp_path, offline=True)
    assert target.read_text() == "changed"


@pytest.mark.parametrize("text", ["3\n1 0 0 1 1 0 0\n", "1\n1 nan 0 1 1 0 0\n",
                                  "2\n1 0 0 1 1 0 0\n1 0 0 2 2 1 1\n", "1\n1 0 0\n"])
def test_bad_annotation_rejected(tmp_path, text):
    path = tmp_path / "box.txt"
    path.write_text(text)
    with pytest.raises(ValueError):
        annotations.parse_boxes(path, "aabb")


def test_zero_count_and_two_annotation_grammars(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("0\n")
    assert annotations.parse_boxes(p, "rbb") == (0, [])
    p.write_text("1\n0 || 1 || 2 || 5 || 6 || 3 || 4\n")
    assert annotations.parse_boxes(p, "aabb")[1][0]["coordinates"] == [1, 2, 5, 6]


@pytest.mark.parametrize("secret", [False, "fake-test-token"])
def test_download_token_passed_without_persistence(tmp_path, monkeypatch, capsys, secret):
    import huggingface_hub as hf
    fixture = fixture_zip(tmp_path / "reference.zip")
    monkeypatch.setattr(a, "ARCHIVE_SHA256", a.sha256(fixture))
    monkeypatch.setattr(a, "ARCHIVE_ESTIMATE", 1)
    calls = []
    def download(**kwargs):
        calls.append(kwargs)
        p = kwargs["local_dir"] / kwargs["filename"]
        p.write_bytes(fixture.read_bytes() if p.name == a.ARCHIVE else b"fixture README")
        return str(p)
    monkeypatch.setattr(hf, "hf_hub_download", download)
    monkeypatch.setattr(a, "check_access", lambda token: fixture.stat().st_size)
    kwargs = {"anonymous": True} if secret is False else {"token": secret}
    _, receipt = a.acquire(tmp_path, assume_yes=True, **kwargs)
    assert [c["filename"] for c in calls] == ["README.md", a.ARCHIVE]
    assert all(c["token"] == secret and c["revision"] == a.REVISION and c["endpoint"] == a.ENDPOINT for c in calls)
    assert receipt["archive_sha256"] == a.ARCHIVE_SHA256
    if secret:
        assert secret not in capsys.readouterr().out
        assert secret not in json.dumps(receipt)
        assert secret not in (tmp_path / "downloads" / "ossdd" / "source_manifest.json").read_text()


def test_get_token_modes(monkeypatch):
    import huggingface_hub as hf
    monkeypatch.setattr(hf, "get_token", lambda: "cached-test-token")
    assert a.token_for_download() == "cached-test-token"
    assert a.token_for_download(anonymous=True) is False
    monkeypatch.setattr(a.getpass, "getpass", lambda _: " ")
    assert a.token_for_download(prompt=True) is False
    monkeypatch.setattr(a.getpass, "getpass", lambda _: "prompt-test-token")
    assert a.token_for_download(prompt=True) == "prompt-test-token"
    monkeypatch.setattr(hf, "get_token", lambda: None)
    assert a.token_for_download() is False


def test_failed_provider_request_does_not_leak_secret(tmp_path, monkeypatch):
    import huggingface_hub as hf
    def fail(**kwargs):
        raise RuntimeError("fake-test-token")
    monkeypatch.setattr(hf, "hf_hub_download", fail)
    with pytest.raises(RuntimeError, match="download unsuccessful") as exc:
        a.hub_download(tmp_path, a.ARCHIVE, "fake-test-token")
    assert "fake-test-token" not in str(exc.value)
    assert exc.value.__suppress_context__


def test_download_decline_no_network(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ARCHIVE_ESTIMATE", 1)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    monkeypatch.setattr(a, "token_for_download", lambda **kw: pytest.fail("credential access not approved"))
    with pytest.raises(PermissionError):
        a.acquire(tmp_path)

def mock_access(monkeypatch, *, whoami=None, metadata=None):
    import huggingface_hub as hf
    calls = []
    class Api:
        def __init__(self, **kwargs):
            assert kwargs["endpoint"] == a.ENDPOINT
        def whoami(self, *, token):
            calls.append(("whoami", token))
            return whoami(token) if whoami else {"name": "test-user"}
    def get_metadata(url, *, token, timeout):
        calls.append(("metadata", token))
        assert a.REVISION in url and a.ARCHIVE in url
        return metadata(token) if metadata else SimpleNamespace(commit_hash=a.REVISION, size=1234)
    monkeypatch.setattr(hf, "HfApi", Api)
    monkeypatch.setattr(hf, "get_hf_file_metadata", get_metadata)
    return calls


@pytest.mark.parametrize("token", ["test-secret", False])
def test_access_preflight_separates_identity_and_archive(monkeypatch, capsys, token):
    calls = mock_access(monkeypatch)
    assert a.check_access(token) == 1234
    out = capsys.readouterr().out
    assert "pinned archive access: PASSED" in out
    if token:
        assert calls == [("whoami", token), ("metadata", token)]
        assert "authentication: PASSED" in out
        assert token not in out and "test-user" not in out
    else:
        assert calls == [("metadata", False)]
        assert "authentication: anonymous" in out and "authentication: PASSED" not in out


@pytest.mark.parametrize("stage,status", [("whoami", 401), ("metadata", 403), ("metadata", 404), ("metadata", 429)])
def test_rejected_access_reports_status_without_secret(monkeypatch, capsys, stage, status):
    token = "test-secret"
    def fail(_):
        error = RuntimeError("private request: " + token)
        error.response = SimpleNamespace(status_code=status)
        raise error
    calls = mock_access(monkeypatch, **{stage: fail})
    with pytest.raises(a.HubAccessError, match=f"HTTP {status}") as exc:
        a.check_access(token)
    assert token not in str(exc.value) and exc.value.__suppress_context__
    out = capsys.readouterr().out
    if stage == "whoami":
        assert "authentication: PASSED" not in out and calls == [("whoami", token)]
    else:
        assert "authentication: PASSED" in out and "pinned archive access: PASSED" not in out


def test_pinned_revision_not_silently_changed(monkeypatch):
    mock_access(monkeypatch, metadata=lambda _: SimpleNamespace(commit_hash="different", size=1234))
    with pytest.raises(a.HubAccessError, match="revision does not match"):
        a.check_access(False)


def test_readme_failure_does_not_block_verified_archive(tmp_path, monkeypatch, capsys):
    ref = fixture_zip(tmp_path / "reference.zip")
    monkeypatch.setattr(a, "ARCHIVE_SHA256", a.sha256(ref))
    monkeypatch.setattr(a, "ARCHIVE_ESTIMATE", 1)
    monkeypatch.setattr(a, "check_access", lambda token: ref.stat().st_size)
    calls = []
    def download(dest, filename, token):
        calls.append((filename, token))
        if filename == "README.md":
            raise a.HubAccessError("OSSDD README.md download unsuccessful. HTTP 404.")
        path = dest / filename
        path.write_bytes(ref.read_bytes())
        return path
    monkeypatch.setattr(a, "hub_download", download)
    _, receipt = a.acquire(tmp_path, assume_yes=True, token="test-secret")
    assert calls == [("README.md", "test-secret"), (a.ARCHIVE, "test-secret")]
    assert receipt["card_sha256"] is None
    assert "Dataset card is optional" in capsys.readouterr().out


def test_invalid_token_stops_before_any_transfer(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ARCHIVE_ESTIMATE", 1)
    def fail(_):
        raise a.HubAccessError("Authentication failed")
    monkeypatch.setattr(a, "check_access", fail)
    monkeypatch.setattr(a, "hub_download", lambda *args: pytest.fail("Unexpected transfer"))
    with pytest.raises(a.HubAccessError):
        a.acquire(tmp_path, assume_yes=True, token="test-secret")


def test_hub_uses_ordinary_local_directory(tmp_path, monkeypatch):
    import huggingface_hub as hf
    # Simulate the extended-to-ordinary path boundary independently of host OS.
    actual = tmp_path / "actual"
    actual.mkdir()
    extended = tmp_path / "extended"
    real_ordinary = a.acq.ordinary_path
    def ordinary(path):
        return str(actual) if path == extended else real_ordinary(path)
    monkeypatch.setattr(a.acq, "ordinary_path", ordinary)
    def fake_download(**kwargs):
        assert kwargs["local_dir"] == actual
        path = kwargs["local_dir"] / "README.md"
        path.write_text("card")
        return str(path)
    monkeypatch.setattr(hf, "hf_hub_download", fake_download)
    # Return-path validation still rejects a different actual destination.
    with pytest.raises(ValueError, match="unexpected download path"):
        a.hub_download(extended, "README.md", False)


def test_os_error_diagnostic_is_sanitized():
    exc = OSError(13, "private token or pathname")
    detail = a.failure_detail(exc)
    assert "errno 13" in detail and "private" not in detail


def test_auth_check_cli_no_download(monkeypatch, capsys):
    import runpy
    script = Path(__file__).resolve().parents[1] / "scripts/setup_ossdd.py"
    monkeypatch.setattr(a, "token_for_download", lambda **kw: "test-secret")
    calls = []
    monkeypatch.setattr(a, "check_access", lambda token: calls.append(token))
    import opensarship.ossdd as ossdd
    monkeypatch.setattr(ossdd, "setup", lambda *args, **kw: pytest.fail("Unexpected acquisition"))
    main = runpy.run_path(str(script))["main"]
    assert main(["--check-auth", "--prompt-token"]) == 0
    assert calls == ["test-secret"]
    assert "No dataset files downloaded" in capsys.readouterr().out


@pytest.mark.parametrize("kind,row,coords,center", [
    ("aabb", "0 1 2 5 6", [1, 2, 5, 6], (None, None)),
    ("aabb", "0 || 1 || 2 || 5 || 6 || 3 || 4", [1, 2, 5, 6], (3, 4)),
    ("rbb", "2\t1 2 7 2 7 5 1 5", [1, 2, 7, 2, 7, 5, 1, 5], (None, None)),
    ("rbb", "2 1 2 7 2 7 5 1 5 4 3.5", [1, 2, 7, 2, 7, 5, 1, 5], (4, 3.5)),
])
def test_source_center_optional_but_raw_coordinates_preserved(tmp_path, kind, row, coords, center):
    path = tmp_path / "label.txt"
    path.write_bytes(("1\r\n" + row + "\r\n").encode("utf-8-sig"))
    count, boxes = annotations.parse_boxes(path, kind)
    assert count == 1
    assert boxes[0]["coordinates"] == coords
    assert (boxes[0]["center_x"], boxes[0]["center_y"]) == center
    assert boxes[0]["raw_line"] == row and boxes[0]["source_line"] == 2


@pytest.mark.parametrize("kind,row", [
    ("aabb", "0 1 2 5 6 3"),  # partial center
    ("rbb", "2 1 2 7 2 7 5 1 5 4"),
    ("aabb", "0 1 2 5 6 3 4 9"),  # undocumented extra attribute
    ("aabb", "0 1 2 inf 6"),
    ("rbb", "2 1 2 7 2 7 5 1 nan"),
])
def test_optional_center_does_not_relax_other_grammar_requirements(tmp_path, kind, row):
    path = tmp_path / "label.txt"
    path.write_text("1\n" + row + "\n")
    with pytest.raises(ValueError, match="label.txt:2"):
        annotations.parse_boxes(path, kind)


def test_annotation_preflight_read_only(tmp_path, monkeypatch):
    path = pinned(tmp_path, monkeypatch)
    before = path.read_bytes()
    monkeypatch.setattr(a, "sha256", lambda *_: pytest.fail("Unexpected full archive hash"))
    monkeypatch.setattr(a, "token_for_download", lambda **kw: pytest.fail("Unexpected credential lookup"))
    report = check_annotations(tmp_path)
    assert report["status"] == "PASSED"
    assert report["annotation_files"] == {"aabb": 1, "rbb": 1}
    assert report["parsed_rows"] == {"aabb": 2, "rbb": 1}
    assert report["rows_without_source_center"] == {"aabb": 1, "rbb": 1}
    assert not report["example_errors"]
    assert path.read_bytes() == before and not (tmp_path / "enhancements").exists()


def test_annotation_preflight_aggregates_failures_and_continues(tmp_path):
    fixture_zip(tmp_path / "downloads" / "ossdd" / a.ARCHIVE,
                aabb="1\n1 0 0 1 1 0\n",
                extras=[("OSSDD/Metadata_rbb/Metadata_rbb_extra.txt", "1\n2 bad\n")])
    report = check_annotations(tmp_path)
    assert report["status"] == "FAILED"
    assert report["failed_files"] == {"aabb": 1, "rbb": 1}
    assert report["parsed_rows"] == {"aabb": 0, "rbb": 1}
    assert len(report["example_errors"]) == 2
    assert "Metadata_aabb_scene_01.txt:2: got 6 fields" in report["example_errors"][0]
    assert "expected 5" in report["example_errors"][0]


@pytest.mark.parametrize("status,code", [("FAILED", 1), ("PASSED", 0), ("PASSED_WITH_WARNINGS", 0)])
def test_annotation_check_cli_is_read_only(monkeypatch, capsys, status, code):
    import runpy
    import opensarship.ossdd as ossdd
    import opensarship.ossdd.catalog as catalog
    script = Path(__file__).resolve().parents[1] / "scripts/setup_ossdd.py"
    monkeypatch.setattr(ossdd, "setup", lambda *args, **kw: pytest.fail("Unexpected acquisition"))
    monkeypatch.setattr(catalog, "check_annotations", lambda root: {"status": status})
    main = runpy.run_path(str(script))["main"]
    assert main(["--check-annotations"]) == code
    assert f'"status": "{status}"' in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        main(["--check-annotations", "--prompt-token"])
    assert e.value.code == 2


@pytest.mark.parametrize("kind,coords", [("aabb", "1 2 7 5 4 4"), ("rbb", "1 2 7 2 7 5 1 5 4 4")])
@pytest.mark.parametrize("missing", [1, 2, 3])
def test_single_missing_index_preserves_source_rows(kind, coords, missing):
    indices = [i for i in (1, 2, 3) if i != missing]
    text = "3 \r\n" + "".join(f"{i} {coords} \r\n" for i in indices)
    declared, rows = annotations.parse_boxes_text(text, kind, "example.txt")
    assert declared == 3
    assert [r["instance_index"] for r in rows] == indices
    assert [r["source_line"] for r in rows] == [2, 3]
    assert rows[0]["raw_line"] == f"{indices[0]} {coords} "
    assert annotations.missing_instance_index(declared, rows, "example.txt") == missing


@pytest.mark.parametrize("text", [
    "3\n1 0 0 1 1\n",  # more than one missing
    "1\n",              # empty positive declaration
    "0\n1 0 0 1 1\n",  # extra row
    "2\n0 0 0 1 1\n",  # zero-based deficit is not documented
    "2\n3 0 0 1 1\n",  # out-of-declared-range index
    "3\n1 0 0 1 1\n1 0 0 1 1\n",  # duplicate
    "2\n1 0 0 nan 1\n",  # invalid coordinates even with a deficit
    "2\n1 0 0 1 1 0\n",  # partial center
    "9223372036854775808\n1 0 0 1 1\n",  # invalid int64 declaration
])
def test_other_count_or_row_errors_remain_fatal(text):
    with pytest.raises(ValueError):
        annotations.parse_boxes_text(text, "aabb", "example.txt")


def test_one_row_deficit_preflight_and_catalog_same_evidence(tmp_path, monkeypatch):
    aabb = "3 \r\n1 1 2 7 5 4 4\r\n3 2 3 8 6 5 5\r\n"
    rbb = "3 \r\n1 1 2 7 2 7 5 1 5 4 4\r\n3 2 3 8 3 8 6 2 6 5 5\r\n"
    path = fixture_zip(tmp_path / "downloads" / "ossdd" / a.ARCHIVE, aabb=aabb, rbb=rbb)
    before = path.read_bytes()
    monkeypatch.setattr(a, "ARCHIVE_SHA256", a.sha256(path))
    report = check_annotations(tmp_path)
    assert report["status"] == "PASSED_WITH_WARNINGS"
    assert report["failed_files"] == {"aabb": 0, "rbb": 0}
    assert report["count_mismatch_files"] == {"aabb": 1, "rbb": 1}
    assert report["count_mismatch_patches"] == 1
    assert report["declared_rows_in_parsed_files"] == {"aabb": 3, "rbb": 3}
    assert report["parsed_rows"] == {"aabb": 2, "rbb": 2}
    assert [w["missing_instance_index"] for w in report["example_count_warnings"]] == [2, 2]
    assert not (tmp_path / "enhancements").exists()
    result = setup(tmp_path, offline=True)
    assert setup(tmp_path, offline=True) == result
    assert path.read_bytes() == before
    catalog = Catalog(result["local"]["catalog"])
    labels = catalog.read("annotation_files").to_pylist()
    assert all((r["declared_count"], r["parsed_count"], r["count_matches"],
                r["missing_instance_index"]) == (3, 2, False, 2) for r in labels)
    patch = catalog.read("patches").to_pylist()[0]
    assert not patch["complete"]
    assert {"aabb_annotation_count_mismatch", "rbb_annotation_count_mismatch"} <= set(patch["flags"])
    rows = catalog.read("detections").to_pylist()
    assert [r["instance_index"] for r in rows] == [1, 3, 1, 3]
    assert len({r["detection_id"] for r in rows}) == 4
    assert result["metrics"]["count_mismatch_files"] == report["count_mismatch_files"]
    assert result["metrics"]["count_mismatch_patches"] == 1
    assert result["metrics"]["declared_annotation_rows"] == {"aabb": 3, "rbb": 3}
    assert result["metrics"]["aabb_annotations"] == 2 and result["metrics"]["rbb_annotations"] == 2


def test_preflight_failure_has_precedence_over_count_warning(tmp_path):
    fixture_zip(tmp_path / "downloads" / "ossdd" / a.ARCHIVE,
                aabb="2\n1 1 2 7 5 4 4\n", rbb="1\n1 bad\n")
    report = check_annotations(tmp_path)
    assert report["status"] == "FAILED"
    assert report["count_mismatch_files"] == {"aabb": 1, "rbb": 0}
    assert report["failed_files"] == {"aabb": 0, "rbb": 1}
