"""Replay reviewed directional rules from VTOR tables without historical reports or plots."""
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import scipy

from . import directional_recovery as dr
from .pipeline import sha256_file
from .split_exports import read_json, require
from .vtor_projection import frame, publish_tables

SCHEMA = "opensarship-vtor-recovery-v1"
PAIR = ("slc_observation_id", "grd_observation_id")
SPECS = dict(directional_observations=("observation_id",),
             directional_image_candidates=("source_image_id", "representation"),
             measurement_quality=("observation_id",), matched_frame_validation=PAIR,
             location_donor_candidates=PAIR)
MEASUREMENTS = """observation_id scene_id product_type sar_datetime_utc sar_head_x sar_head_y sar_tail_x sar_tail_y
    sar_longitude sar_latitude sar_manual_length_m sar_incidence_angle_deg range_pixel_spacing_m azimuth_pixel_spacing_m
    ais_datetime_utc ais_navigation_status_code ais_length_m ais_message_id mt_length_overall_m ais_speed_over_ground_knots
    ais_course_over_ground_deg ais_true_heading_deg flag_identity_conflict identity_mmsi identity_imo""".split()


def records(directory, name, columns, filters=None):
    return pq.read_table(directory/(name+".parquet"), columns=columns, filters=filters).to_pylist()


def population(inputs, metadata, raster):
    # Preserve measurement order for nearest-neighbor ties. Use normalized source
    # columns instead of deserializing every image and its full channel history.
    targets = records(inputs, "all", MEASUREMENTS)
    rows = {r["observation_id"]: r for r in targets}
    require(len(rows) == len(targets) > 0, "Duplicate or empty recovery population")

    def by_target(directory, name, fields):
        data = records(directory, name, ["observation_id", *fields.split()])
        indexed = {r["observation_id"]: r for r in data if r["observation_id"] in rows}
        require(indexed.keys() == rows.keys() and len(data) == len({r["observation_id"] for r in data}),
                "Recovery coverage differs in "+name)
        return indexed

    objects = by_target(metadata, "target_features", "object_status")
    conflicts = by_target(metadata, "identity_screening", "flag_effective_identity_conflict")
    prior = by_target(raster, "orientation_labels", "ais_true_heading_deg ais_course_over_ground_deg "
                      "manual_corrected_deg flag_heading_eligible flag_course_eligible flag_manual_orientation_eligible")
    gs = by_target(raster, "geometry_candidates", "scene_id target_error_px median_loo_error_px p90_loo_error_px "
                   "inner_outer_direction_error_deg corner_direction_error_deg j_east_per_x j_east_per_y j_north_per_x j_north_per_y")
    for oid, row in rows.items():
        require(row["scene_id"] == gs[oid]["scene_id"], "Recovery scene differs")
        # Preserve both original and effective identity gates. valid_identity
        # reads the original MMSI and IMO directly from the measurement row.
        row["reconstruction_record"] = dict(object_status=objects[oid]["object_status"],
            identity=dict(flag_identity_conflict=conflicts[oid]["flag_effective_identity_conflict"]))
        row.update(orientation_record=prior[oid], image_records=[])

    selected = records(metadata, "image_eligibility", ["image_id","observation_id"], [("flag_image_usable","=",True)])
    owners = {r["image_id"]: r["observation_id"] for r in selected}
    sizes = {r["image_id"]: r for r in records(raster, "raster_quality",
             ["image_id","observation_id","image_width_px","image_height_px"])}
    for reg in records(raster, "image_orientation_eligibility", ["image_id","observation_id","crop_status",
                       "crop_origin_x_px","crop_origin_y_px","crop_center_x_px","crop_center_y_px"]):
        key = reg["image_id"]
        if key in owners:
            oid = owners[key]
            require(oid in rows and oid == reg["observation_id"] == sizes[key]["observation_id"],
                    "Recovery image owner differs")
            rows[oid]["image_records"].append(dict(image_id=key, crop_registration=reg, characterization=sizes[key]))
    require(len(owners) == len(selected) == sum(len(r["image_records"]) for r in targets)
            and all(r["image_records"] for r in targets), "Recovery image coverage differs")
    return rows, gs, owners


def relations(inputs, metadata, raster):
    rows, gs, owners = population(inputs, metadata, raster)
    compact = {}
    for z in records(raster, "raster_transforms", ["native_image_id","observation_id","raster_id","attempt_id",
                     "transform","debug","status","kind"], [("compact_geometry_eligible","=",True)]):
        key = z["native_image_id"]
        require(key not in compact and z["kind"] == "ground_plane_compact" and z["status"] == "candidate"
                and not z["debug"] and z["raster_id"] and z["attempt_id"] and z["transform"]
                and owners.get(key) == z["observation_id"] and rows[z["observation_id"]]["product_type"] == "SLC",
                "Invalid recovery compact frame")
        compact[key] = dict(z, image_id=key, flag_compact_vqa_geometry_eligible=True)

    labels, lengths, images, pairs, locations = dr.compute(rows, gs, list(compact.values()))
    require(labels.keys() == lengths.keys() == rows.keys() and
            all(p["candidate_only"] and not p["frame_verified"] for p in labels.values()), "Invalid recovery claims")
    for im in images:
        key, oid = im["source_image_id"], im["observation_id"]
        require(im["candidate_only"] and owners.get(key) == oid, "Invalid recovery image")
        if im["representation"] == "compact_SLC":
            z = compact.pop(key)
            im.update(raster_id=z["raster_id"], attempt_id=z["attempt_id"])
        else:
            require(im["representation"] == "native_"+rows[oid]["product_type"], "Unknown recovery frame")
            im.update(raster_id=key, attempt_id=None)
    require(not compact, "Missing compact frame")
    for name, values in zip(SPECS, (labels.values(), images, lengths.values(), pairs, locations), strict=True):
        data = pd.DataFrame(list(values))
        if data.empty:
            data = pd.DataFrame(columns=SPECS[name])
        keys = list(SPECS[name])
        require(not data[keys].isna().any().any() and not data.duplicated(keys).any(), "Invalid keys in "+name)
        yield name, frame(data)


def build(root, inputs, metadata, raster):
    parents = {"metadata": metadata, "raster": raster}
    measurement = sha256_file(inputs/"manifest.json")
    require(all(read_json(path/"manifest.json")["identity"]["measurement_manifest"] == measurement
                for path in parents.values()), "Recovery parents differ")
    modules = ("directional_recovery", "measurement_quality", "ground_plane_review", "ground_plane_quality",
               "image_geometry", "angle_math", "products", "ground_plane", "vtor_recovery")
    identity = dict(schema=SCHEMA, version=dr.VERSION, candidate_only=True, policy=dr.POLICY,
                    length_policy=dr.LENGTH_POLICY, measurement_manifest=measurement,
                    parents={k:sha256_file(p/"manifest.json") for k,p in parents.items()},
                    generators={k:sha256_file(Path(__file__).with_name(k+".py")) for k in modules},
                    numpy=np.__version__, scipy=scipy.__version__)
    return publish_tables(root, "recovery", identity, SPECS, relations(inputs, metadata, raster))
