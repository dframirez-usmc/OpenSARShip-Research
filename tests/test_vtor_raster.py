"""Small specimens for the candidate raster layer. No historical report dependency."""
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from opensarship import vtor, vtor_raster as vr
from opensarship.ground_plane_quality import _plan, POLICY
from opensarship.split_exports import write_json
from test_vtor import fixture


def sources(directory):
    targets = pd.DataFrame(dict(observation_id=["0","1"], scene_id=["s0","s1"]))
    images = pd.DataFrame(dict(image_id=["r0","r1"], observation_id=["0","1"], source_image_id=["r0","r1"]))
    targets.to_parquet(directory/"geometry_candidates.parquet", index=False)
    targets.assign(flag_directional_vqa_eligible=False, flag_course_vqa_eligible=False).to_parquet(
        directory/"orientation_labels.parquet", index=False)
    images.assign(flag_directional_vqa_eligible=False).to_parquet(directory/"image_orientation_eligibility.parquet", index=False)
    write_json(directory/"scene_diagnostics.json", [dict(scene_id=s, corner_orientation=[True,False,True])
                                                   for s in targets.scene_id])
    quality = images.assign(filepath="/private", flag_layout_resolved=[True,False], image_channel_count=[1,None],
                            flag_complex_array=[True,False], image_area_px=[40,None])
    channels = pd.DataFrame(dict(image_id="r0", channel_index=0, value_count=40, finite_count=39, nonfinite_count=1,
                                 statistic_component=["complex_real","complex_imag","complex_magnitude"]))
    return dict(df_image_characteristics=quality, df_image_channel_statistics=channels,
                df_image_geometry=images, df_observation_sampling_geometry=targets,
                df_observation_image_characteristics=targets, df_jpeg_characterization_review=images.iloc[:1])


def structural(directory, products=()):
    tables = vtor.build_tables(*fixture(), derived=products)
    for name in ("observations", "rasters", "raster_lineage", "raster_attempts"):
        pq.write_table(vtor.arrow_table(name, tables[name]), directory/(name+".parquet"))


def test_coverage_and_complex_components(tmp_path):
    structural(tmp_path)
    tables = sources(tmp_path)
    result = dict(vr.projections(tmp_path, tables, tmp_path))
    assert "filepath" not in result["raster_quality"].column_names
    assert result["raster_quality"]["relative_path"][0].as_py().startswith("dataset/")
    assert len(result["raster_quality"]) == 2 and len(result["channel_statistics"]) == 3
    quality, stats = tables["df_image_characteristics"], tables["df_image_channel_statistics"]
    for bad in [stats.iloc[:2], stats.assign(channel_index=1), stats.assign(image_id="r1"),
                stats.assign(statistic_component="complex_real"), stats.assign(nonfinite_count=0)]:
        with pytest.raises(ValueError, match="Channel"):
            vr.check_channels(quality, bad)
    tables["df_image_geometry"].loc[0,"observation_id"] = "1"
    with pytest.raises(ValueError, match="ownership"):
        dict(vr.projections(tmp_path, tables, tmp_path))


@pytest.mark.parametrize("debug", [True, False])
def test_compact_uses_its_own_frame(tmp_path, debug):
    z = dict(image_id="r1", observation_id="1", source_sha256="a"*64, representation="Patch",
             status="candidate", raster="rasters/full.tif", mask="rasters/full_mask.tif",
             derived_sha256="b"*64, mask_sha256="c"*64, output_shape=[40,40], gsd_m=10,
             transform=np.eye(3).tolist(), inverse=np.eye(3).tolist(), padding_fraction=0.2,
             points=dict(head=[12,10], tail=[12,22]), native_angles=dict(M=0), derived_angles=dict(M=0))
    plan = _plan(z, [30,20], [5,4], 20, POLICY)
    compact = dict(z, flag_compact_vqa_geometry_eligible=not debug)
    if debug:
        for k in ("raster","mask","derived_sha256","mask_sha256"):
            compact.pop(k)
        compact.update(status="withheld", reason="review", debug_raster="rasters/debug.tif",
                       debug_mask="rasters/debug_mask.tif", debug_sha256="d"*64, debug_mask_sha256="e"*64,
                       debug_output_shape=[30,20], debug_crop_plan=plan)
    else:
        compact.update(plan, crop_plan=plan, output_shape=[30,20],
                       full_footprint_sha256=z["derived_sha256"], full_footprint_mask_sha256=z["mask_sha256"])
    products = [("ground_plane_full","full","f",[z]), ("ground_plane_compact","compact","c",[compact])]
    structural(tmp_path, products)
    full, chip = vr.transforms(tmp_path, products).to_pylist()
    assert chip["head"] == [7,6] and chip["transform"][0][2] == -5
    assert chip["parent_raster_id"] == full["raster_id"] and chip["native_M_deg"] == 0
    assert chip["debug"] == debug and chip["compact_geometry_eligible"] != debug
    plan["start_xy"][0] += 1
    with pytest.raises(ValueError, match="Crop transform"):
        vr.transforms(tmp_path, products)
    plan["start_xy"][0] -= 1
    plan["inverse"][0][2] = 0
    with pytest.raises(ValueError, match="inverse"):
        vr.transforms(tmp_path, products)
    z["mask_sha256"] = "1"*64
    with pytest.raises(ValueError, match="mask"):
        vr.transforms(tmp_path, products)


def test_raster_reuse_rejects_rehashed_values(tmp_path):
    from opensarship.pipeline import sha256_file
    from opensarship.split_exports import read_json
    from opensarship.vtor_projection import frame, publish_tables

    def project():
        table = frame(pd.DataFrame({"id": ["a"]}))
        return publish_tables(tmp_path, "raster", dict(schema=vr.SCHEMA), ["test"], [("test", table)])

    directory = project()
    path = directory/"test.parquet"
    pd.DataFrame({"id": ["b"]}).to_parquet(path, index=False)
    manifest = read_json(directory/"manifest.json")
    manifest["files"][path.name] = sha256_file(path)
    write_json(directory/"manifest.json", manifest)
    with pytest.raises(ValueError, match="source mismatch"):
        project()
