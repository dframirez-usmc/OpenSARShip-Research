"""Reconcile candidate evidence independently from plots, production labels and source pixels."""
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import vtor_recovery as rec, vtor_comparison as vc
from opensarship.pipeline import sha256_file
from opensarship.split_exports import digest, write_json

dr = rec.dr


def sample():
    rows, fits = {}, {}
    for oid, product in (("s", "SLC_"), ("g", "GRDH")):
        scene = f"S1A_IW_{product}_1SDV_20151008T102506_20151008T102535_008060_00B4A7_A1F1"
        time = "2015-10-08T10:25:08Z"
        reg = dict(crop_status="offset_candidate", crop_origin_x_px=0, crop_origin_y_px=0,
                   crop_center_x_px=5, crop_center_y_px=5)
        bearing = 0. if oid == "g" else None
        rows[oid] = dict(observation_id=oid, scene_id=scene, product_type=product[:3], sar_datetime_utc=time,
            ais_datetime_utc=time, sar_head_x=5, sar_head_y=2, sar_tail_x=5, sar_tail_y=8,
            sar_latitude=30., sar_longitude=40., sar_manual_length_m=100. if oid == "s" else 6.,
            range_pixel_spacing_m=1., azimuth_pixel_spacing_m=1., sar_incidence_angle_deg=30.,
            flag_identity_conflict=False, identity_mmsi="123456789", ais_speed_over_ground_knots=3.,
            ais_true_heading_deg=bearing, ais_course_over_ground_deg=bearing,
            reconstruction_record=dict(object_status="ship_candidate_not_independently_verified",
                                       identity=dict(flag_identity_conflict=False)),
            orientation_record=dict(ais_true_heading_deg=bearing,ais_course_over_ground_deg=bearing),
            image_records=[dict(image_id=oid+"1", crop_registration=reg,
                                characterization=dict(image_width_px=12,image_height_px=12))])
        fits[oid] = dict(scene_id=scene, target_error_px=9., median_loo_error_px=0., p90_loo_error_px=0.,
            inner_outer_direction_error_deg=0., corner_direction_error_deg=0.,
            j_east_per_x=2. if oid=="s" else 1., j_east_per_y=0., j_north_per_x=0., j_north_per_y=-1.)
    chip = dict(native_image_id="s1", observation_id="s", raster_id="chip", attempt_id="attempt",
                status="candidate", kind="ground_plane_compact", debug=False, compact_geometry_eligible=True,
                transform=[[0.,-1.,10.],[1.,0.,0.],[0.,0.,1.]])
    return rows, fits, chip


def test_observed_only_and_location_review():
    rows, fits, chip = sample()
    labels, lengths, _, pairs, _ = dr.compute(rows, fits, [])
    assert pairs[0]["strict_donor_candidate"] and labels["s"]["H_donor"] == "g"
    assert labels["s"]["native_H"] == 0 and labels["s"]["native_C"] == 0
    assert not labels["s"]["position_pass"] and labels["s"]["direction_frame_candidate"]
    assert labels["s"]["native_M_star"] == 0 and lengths["s"]["flag_manual_length_inconsistent"]
    rows["g"]["ais_datetime_utc"] = "2015-10-08T10:27:09Z"
    assert dr.compute(rows, fits, [])[0]["s"]["H_donor"] is None
    rows["g"]["ais_datetime_utc"] = rows["s"]["sar_datetime_utc"]
    rows["s"]["identity_mmsi"] = None
    labels, _, _, pairs, locations = dr.compute(rows, fits, [])
    assert not pairs and locations[0]["location_review_candidate"] and locations[0]["donor_status"] == "review_only_no_copy"
    assert labels["s"]["geographic_H"] is None and labels["s"]["C_donor"] is None


def test_replay_and_reference_comparison(tmp_path, monkeypatch):
    rows, fits, chip = sample()
    monkeypatch.setattr(rec, "population", lambda *a: (rows, fits, {"s1":"s", "g1":"g"}))
    monkeypatch.setattr(rec, "records", lambda *a: [chip])
    reference = tmp_path/"reference"
    reference.mkdir()
    tables = dict(rec.relations(None, None, None))
    images = {r["raster_id"]:r for r in tables["directional_image_candidates"].to_pylist()}
    assert set(images) == {"s1","g1","chip"} and images["chip"]["attempt_id"] == "attempt"
    assert images["s1"]["H"] == 0 and images["chip"]["H"] == 90
    for name, data in tables.items():
        pq.write_table(data, tmp_path/(name+".parquet"))
        old = data.to_pandas().iloc[::-1]
        if name == "directional_image_candidates":
            old = old.drop(columns=["raster_id","attempt_id"])
        if name.startswith("directional_"):
            old.to_parquet(reference/(name+".parquet"), index=False)
        else:
            old.to_csv(reference/(name+".csv"), index=False)
        if name == "measurement_quality":
            old[old.flag_manual_length_inconsistent].to_csv(reference/"manual_length_withheld.csv",index=False)
    write_json(reference/"summary.json", dict(candidate_only=True, observations=2, direction_frame_candidates=2, direction_without_position=2,
        heading_conflicts=0, H_donor_recovered=1, C_donor_recovered=1, manual_star_flipped=0,
        manual_star_corroborated=2, manual_length_withheld=1, matched_pairs=1, strict_donor_pairs=1,
        matched_frames_agree=1, location_unconfirmed=0))
    metrics = vc.compare_recovery(reference, tmp_path)
    assert metrics["recovery_strict_donor_pairs"] == 1 and metrics["recovery_matched_frames_unavailable"] == 0
    held = reference/"manual_length_withheld.csv"
    original = held.read_bytes()
    pd.read_csv(held).assign(measurement_status="consistent").to_csv(held, index=False)
    with pytest.raises(ValueError, match="manual_length_withheld"):
        vc.compare_recovery(reference, tmp_path)
    held.write_bytes(original)
    path = reference/"directional_observations.parquet"
    pd.read_parquet(path).assign(native_H=None).to_parquet(path, index=False)
    with pytest.raises(ValueError, match="directional_observations"):
        vc.compare_recovery(reference, tmp_path)
    chip["debug"] = True
    with pytest.raises(ValueError, match="compact frame"):
        dict(rec.relations(None, None, None))


def test_reference_is_unique_and_pinned(tmp_path):
    def artifact(parent, schema, identity):
        dest = parent/digest(identity)
        dest.mkdir(parents=True)
        write_json(dest/"manifest.json", dict(schema=schema, identity=identity, identity_sha256=dest.name,
                                               candidate_only=True, files={}))
        return dest, sha256_file(dest/"manifest.json")

    reports = tmp_path/"reports"
    _, fit = artifact(reports/"geometry_analysis"/("v"+dr.geo.VERSION), dr.geo.SCHEMA, dict(input_manifest_sha256="u"))
    path, h = artifact(reports/"directional_recovery"/dr.VERSION, dr.SCHEMA,
                       dict(input_manifest="u", quality_manifest="q", geometry_manifest=fit,
                            policy=dr.POLICY, length_policy=dr.LENGTH_POLICY))
    anchor = dict(unsplit="u", ground=dict(ground_plane_compact="q"))
    entry = dict(path=f"{dr.VERSION}/{path.name}/manifest.json", manifest=h)
    old = dict(path="v0.2.0/old/manifest.json", manifest="old")
    assert vc.recovery_reference(tmp_path, anchor, [entry,old]).samefile(path)
    for wrong in ([old], [entry,entry]):
        with pytest.raises(ValueError, match="one audited"):
            vc.recovery_reference(tmp_path, anchor, wrong)
    with pytest.raises(ValueError, match="lineage"):
        vc.recovery_reference(tmp_path, dict(anchor,unsplit="other"), [entry])


def test_csv_exact_keys_and_values(tmp_path):
    data = pa.table({"id":["a", "b"], "bearing":[0., None]})
    for content in ("id,bearing\na,\nb,0.0\n", "id,bearing\na,0.0\na,\n"):
        (tmp_path/"demo.csv").write_text(content)
        with pytest.raises(ValueError, match="Recovery mismatch"):
            vc.compare_candidates(tmp_path, "demo", data, ["id"])
