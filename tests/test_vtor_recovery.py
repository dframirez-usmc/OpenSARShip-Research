"""Reconcile candidate evidence independently from plots, production labels and source pixels."""
import pandas as pd
import pytest

from opensarship import vtor_recovery as rec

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


def test_native_recovery_and_debug_exclusion(tmp_path, monkeypatch):
    rows, fits, chip = sample()
    monkeypatch.setattr(rec, "population", lambda *a: (rows, fits, {"s1":"s", "g1":"g"}))
    monkeypatch.setattr(rec, "records", lambda *a: [chip])
    tables = dict(rec.relations(None, None, None))
    images = {r["raster_id"]:r for r in tables["directional_image_candidates"].to_pylist()}
    assert set(images) == {"s1","g1","chip"} and images["chip"]["attempt_id"] == "attempt"
    assert images["s1"]["H"] == 0 and images["chip"]["H"] == 90
    chip["debug"] = True
    with pytest.raises(ValueError, match="compact frame"):
        dict(rec.relations(None, None, None))
