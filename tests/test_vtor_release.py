"""End-to-end fixtures for bounded work, physical imagery and frozen membership."""
import hashlib
import json
import threading

import numpy as np
import pandas as pd
import pytest
import tifffile

from opensarship import ground_plane_product as full, ground_plane_quality as compact
from opensarship import runtime, vtor_consumers as downstream
from opensarship.split_exports import SCHEMA, digest, membership_digest, write_json
from opensarship.pipeline import sha256_file
from test_vtor_build import runner


def test_stable_decoder_diagnostic():
    error = OSError("cannot identify image file <_io.BytesIO object at 0x7fFFa0123>")
    assert runtime.image_error(error) == "cannot identify image file <in-memory image>"
    assert runtime.image_error(OSError("marker 0x0123")) == "marker 0x0123"


def test_ordered_map_bounded_and_scoped():
    seen = []
    def source():
        for i in range(40):
            seen.append(i)
            yield i

    barrier = threading.Barrier(2)
    def execute(i):
        if i < 2:
            barrier.wait(timeout=5)
        if i == 7:
            raise RuntimeError("item 7")
        return i

    with runtime.execution(2):
        results = runtime.ordered_map(execute, source())
        assert next(results) == 0 and len(seen) <= 4
        assert [next(results) for _ in range(6)] == list(range(1,7))
        with pytest.raises(RuntimeError, match="item 7"):
            next(results)
        assert len(seen) <= 11
    assert runtime.WORKERS.get() == 1
    with pytest.raises(ValueError), runtime.execution(9):
        pass


def test_cli_options(tmp_path):
    plan = runner.make_plan("vtor-rebuild", tmp_path, workers=3, repeat=True, release=True)
    assert plan[-1]["argv"][-4:] == ["--repeat", "--release", "--workers", "3"]
    for bad in (dict(workers=9), dict(workers=0)):
        with pytest.raises(ValueError):
            runner.make_plan("vtor-rebuild", tmp_path, **bad)
    with pytest.raises(ValueError):
        runner.make_plan("full", tmp_path, release=True)


def test_parallel_rasters_and_masks(tmp_path, monkeypatch):
    # Only the measurement tables and scene-level geometry are fixtures.
    # Use the actual TIFF decoder, resampler, cropper, manifest and pixel checks.
    def build(workers):
        root = tmp_path/str(workers)
        dataset = root/"dataset"
        dataset.mkdir(parents=True)
        inputs = root/"inputs"
        inputs.mkdir()
        write_json(inputs/"manifest.json", {})
        pd.DataFrame([dict(observation_id="o", status="unverified")]).to_parquet(inputs/"geometry_candidates.parquet")
        images = []
        for i in range(6):
            path = dataset/f"{i}.tif"
            tifffile.imwrite(path, (np.arange(61**2).reshape(61, 61)+i).astype(np.uint16))
            if i == 5:
                path.write_bytes(b"invalid image")
            images.append(dict(image_id=str(i), path=path.name,
                               benchmark=dict(image_representation="Patch", file_sha256=sha256_file(path)),
                               geometry=dict(flag_patch_shape_match=i != 4),
                               characterization=dict(image_width_px=61, image_height_px=61),
                               crop_registration=dict(crop_status="offset_candidate", crop_center_x_px=30,
                                                      crop_center_y_px=30, crop_origin_x_px=0, crop_origin_y_px=0)))
        frame = pd.DataFrame([dict(observation_id="o", product_type="SLC", scene_id="scene",
                                   range_pixel_spacing_m=2, azimuth_pixel_spacing_m=14, sar_incidence_angle_deg=30,
                                   sar_head_x=25, sar_head_y=30, sar_tail_x=35, sar_tail_y=30, image_records=images)])
        for mod in (full, compact):
            monkeypatch.setattr(mod, "verify_manifest", lambda *_: {"identity":{"input_mode":"enhancements"}})
            monkeypatch.setattr(mod, "read_partition", lambda *_: (frame, None))
        monkeypatch.setattr(full, "build_unsplit_geometry", lambda *_: inputs)
        monkeypatch.setattr(full, "grd_reference", lambda *_: {"IW":{"gsd":10}})
        monkeypatch.setattr(full, "parse_sentinel1_product", lambda *_: {"acquisition_mode":"IW"})
        with runtime.execution(workers):
            source = full.build(root, inputs)
            chips, summary = compact.build_quality(root, inputs, source)
            assert summary["counts"] == {"candidate":4, "withheld":2}
            invalid = json.loads((source/"records.json").read_text())[-1]
            assert invalid["status"] == "withheld" and "0x" not in invalid["reason"]
            assert compact.verify_quality_pixels(chips) == 4
            return [(d/"manifest.json").read_bytes() for d in (source, chips)], chips

    serial, _ = build(1)
    parallel, directory = build(4)
    assert serial == parallel
    next((directory/"rasters").glob("*_mask.tif")).write_bytes(b"changed")
    with runtime.execution(4), pytest.raises(ValueError, match="hash mismatch"):
        compact.verify_quality_pixels(directory)


def test_leakage_and_repeated_witnesses():
    groups = pd.DataFrame([dict(group_kind="vessel_candidate_group_id", group_id="v", observation_id=x)
                           for x in ("a","b")])
    edges = pd.DataFrame([dict(constraint_type="exact_content", observation_id_a=x, observation_id_b="omitted",
                               evidence_id="same") for x in ("a","b")])
    with pytest.raises(ValueError, match="vessel_candidate_group_id"):
        downstream.check_isolation(groups, edges, {"a"}, {"b"})
    with pytest.raises(ValueError, match="exact_content"):
        downstream.check_isolation(groups.iloc[:0], edges, {"a"}, {"b"})
    downstream.check_isolation(groups, edges, {"a","b"}, {"c"})


def test_frozen_export_is_read_only(tmp_path):
    from test_vtor_recovery import sample
    from opensarship.vqa import OBSERVED_FIELDS
    class Catalog:
        def measurements(self):
            return pd.DataFrame([dict(r, split="all") for r in rows])
        def read(self, *args, **kwargs):
            return pd.DataFrame()
    base = tmp_path/"outputs/experimental_split/v1/v1"
    lock = dict(config={"test_observations":1}, revision=1, parents={}, class_allowlist=[])
    signature = hashlib.sha256(json.dumps(lock, sort_keys=True).encode()).hexdigest()
    lock.update(signature=signature, test_observation_ids=["b"])
    folder = base/"staging"
    folder.mkdir(parents=True)
    file = folder/"static_split_lock.json"
    write_json(file, lock)
    images = {"a":("a", "a"*64), "b":("b","b"*64)}
    counts, rows = {}, []
    for split, oid in (("train","a"),("test","b")):
        record = sample()[0]["s"]
        im = record["image_records"][0]
        im.update(image_id=oid, path=oid+".tif", compiled=dict(observation_id=oid),
                  benchmark=dict(file_sha256=oid*64, image_representation="Patch_Uint8",
                                 resolved_polarization="VV", product_type="SLC", flag_image_usable=True))
        row = dict(observation_id=oid, split=split, scene_id=record["scene_id"], image_records=[im],
                   reconstruction_record=record["reconstruction_record"], ais_speed_over_ground_knots=5.,
                   label_omissions={k:{} for k in OBSERVED_FIELDS if k != "ais_speed_over_ground_knots"})
        rows.append(row)
        nested = ["image_records","reconstruction_record","label_omissions"]
        encoded = {k:json.dumps(v) if k in nested else v for k,v in row.items()}
        pd.DataFrame([encoded]).to_parquet(folder/(split+".parquet"))
        counts[split] = dict(observations=1, images=1, membership_sha256=membership_digest([oid]))
    identity = dict(split_lock_sha256=sha256_file(file), test_membership_sha256=membership_digest(["b"]))
    files = {p.name:sha256_file(p) for p in folder.iterdir()}
    write_json(folder/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=digest(identity),
                                            counts=counts, files=files, json_columns=nested))
    dest = folder.rename(base/digest(identity))
    result = downstream.frozen_splits(tmp_path, Catalog(), set(images), images)
    assert result["locks"] == result["exports"] == 1
    assert result["memberships"][membership_digest(["b"])] == dict(test=1,train=1)
    assert all(sha256_file(dest/k) == v for k,v in files.items())
    with pytest.raises(ValueError, match="binding"):
        downstream.frozen_splits(tmp_path, Catalog(), set(images), dict(images, a=("b","a"*64)))
    rows[0]["ais_speed_over_ground_knots"] += 1
    with pytest.raises(ValueError, match="Frozen VQA"):
        downstream.frozen_splits(tmp_path, Catalog(), set(images), images)
    (dest/"test.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        downstream.frozen_splits(tmp_path, Catalog(), set(images), images)


def test_raster_resolver(tmp_path):
    from opensarship.vtor_queries import Catalog
    catalog = object.__new__(Catalog)
    catalog.snapshot = tmp_path/"enhancements/vtor/snapshots/index"
    path = tmp_path/"enhancements/imagery/chip/mask.tif"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"mask")
    row = dict(kind="ground_plane_compact", mask_path="enhancements/imagery/chip/mask.tif",
               mask_sha256=sha256_file(path))
    catalog._one = lambda *args: pd.DataFrame([row])
    assert catalog.raster_path("chip", mask=True).samefile(path)
    path.write_bytes(b"other")
    with pytest.raises(ValueError, match="checksum"):
        catalog.raster_path("chip", mask=True)
    row["mask_path"] = "../secret"
    with pytest.raises(ValueError, match="Unsafe"):
        catalog.raster_path("chip", mask=True)


@pytest.mark.parametrize("exports, status", [(0, "SKIPPED"), (1, "PASSED")])
def test_release_report_separates_split_checks(exports, status):
    frozen = dict(membership_status="PASSED", partition_vqa_status=status, exports=exports)
    local = dict(stage_seconds={"Graph":1.2, "Imagery":3.5},
                 release=dict(summary="Checked one lock.", frozen=frozen))
    step = dict(name="vtor-rebuild-evidence", state="PASSED", seconds=4.7, local=local,
                metrics=dict(vqa_samples=1234, canonical_files_verified=2000))
    report = dict(profile="vtor-rebuild", run_id="fixture", state="PASSED", commit="a"*40,
                  python="3.11", platform="test", steps=[step])
    summary = runner.markdown(report).split("<details>")[0]
    assert "Frozen membership and leakage · PASSED" in summary
    assert "Partitioned VQA · "+status in summary
    assert "Unsplit VQA samples · 1,234" in summary and "Longest stage · Imagery" in summary


def test_failed_stage_overrides_skip(capsys):
    from opensarship.vtor_build import Stages
    with pytest.raises(ValueError), Stages()("Check") as outcome:
        outcome.skipped = True
        raise ValueError("corrupt lock")
    log = capsys.readouterr().out
    assert "FAILED | Check" in log and "SKIPPED" not in log
