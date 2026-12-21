"""Native measurements and frame-specific SLC evidence. No pixel generation or label promotion."""
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import orientation_enhancements as orientation, vtor
from .pipeline import sha256_file
from .split_exports import read_json, require
from .vtor_projection import frame, publish_tables

SCHEMA = "opensarship-vtor-raster-v1"
PHASE8 = dict(raster_quality="df_image_characteristics", channel_statistics="df_image_channel_statistics",
              raster_geometry="df_image_geometry", sampling_geometry="df_observation_sampling_geometry",
              target_image_summary="df_observation_image_characteristics", jpeg_review="df_jpeg_characterization_review")
ORIENTATION = ("geometry_candidates", "orientation_labels", "image_orientation_eligibility")
SPECS = (*PHASE8, *ORIENTATION, "scene_diagnostics", "raster_transforms")


def check_channels(quality, stats):
    """Zero-based bands. Each complex band has three independent statistics rows."""
    keys = ["image_id", "channel_index", "statistic_component"]
    resolved = quality.loc[quality.flag_layout_resolved].set_index("image_id")
    complex_band = resolved.flag_complex_array.fillna(False).astype(bool)
    expected = (resolved.image_channel_count * (1 + 2*complex_band)).sum()
    index = stats.image_id
    component = stats.statistic_component
    require(len(stats) == expected and not stats.duplicated(keys).any() and not stats[keys].isna().any().any()
            and index.isin(resolved.index).all() and stats.channel_index.ge(0).all()
            and stats.channel_index.lt(index.map(resolved.image_channel_count)).all()
            and np.where(index.map(complex_band), component.isin(["complex_magnitude", "complex_real", "complex_imag"]),
                         component.eq("stored_scalar")).all(), "Channel key or component coverage differs")
    require(stats.value_count.eq(stats.finite_count + stats.nonfinite_count).all()
            and stats.value_count.eq(index.map(resolved.image_area_px)).all(), "Channel population differs")


def projections(base, tables, directory):
    targets = pq.read_table(base/"observations.parquet", columns=["observation_id", "scene_id"]).to_pandas()
    scenes = targets.set_index("observation_id").scene_id
    images = pq.read_table(base/"rasters.parquet", columns=["raster_id", "observation_id", "relative_path"],
                           filters=[("kind", "=", "native")]).to_pandas().set_index("raster_id")
    require(images.index.is_unique and scenes.index.is_unique, "Duplicate structural keys")
    links = pq.read_table(base/"raster_lineage.parquet", filters=[("relation", "=", "source_image_association")])
    sources = links.to_pandas().set_index("child_raster_id").parent_raster_id
    require(sources.index.is_unique and sources.index.isin(images.index).all(), "Invalid native image links")
    source_ids = sources.reindex(images.index).fillna(images.index.to_series())
    for name in (*PHASE8, *ORIENTATION):
        data = tables[PHASE8[name]] if name in PHASE8 else pd.read_parquet(directory/(name+".parquet"))
        if name == "channel_statistics":
            check_channels(tables[PHASE8["raster_quality"]], data)
            yield name, frame(data)
            continue
        if "image_id" in data:
            require(data.image_id.is_unique and (name == "jpeg_review" or len(data) == len(images))
                    and data.image_id.map(images.observation_id).eq(data.observation_id).all(),
                    "Image ownership differs in "+name)
            if "source_image_id" in data:
                require(data.image_id.map(source_ids).eq(data.source_image_id).all()
                        and data.source_image_id.map(images.observation_id).eq(data.observation_id).all(),
                        "Source ownership differs in "+name)
            if "filepath" in data:
                data = data.drop(columns="filepath").assign(relative_path=data.image_id.map(images.relative_path))
        else:
            require(data.observation_id.is_unique and len(data) == len(scenes) and data.observation_id.isin(scenes.index).all()
                    and ("scene_id" not in data or data.observation_id.map(scenes).eq(data.scene_id).all()),
                    "Target or scene membership differs in "+name)
        for flag in ("flag_directional_vqa_eligible", "flag_course_vqa_eligible"):
            if flag in data:
                require(data[flag].eq(False).all(), "Unexpected approved directions")
        yield name, frame(data)
    diagnostics = pd.DataFrame(read_json(directory/"scene_diagnostics.json"))
    require(diagnostics.scene_id.is_unique and set(diagnostics.scene_id) == set(scenes), "Scene coverage differs")
    yield "scene_diagnostics", frame(diagnostics)


MATRIX = pa.list_(pa.list_(pa.float64()))
POINT = pa.list_(pa.float64())
TRANSFORMS = pa.schema([
    *(pa.field(k, pa.string()) for k in ("attempt_id", "native_image_id", "observation_id", "kind", "status",
                                        "reason", "raster_id", "parent_raster_id", "mask_path", "mask_sha256")),
    ("debug", pa.bool_()), ("compact_geometry_eligible", pa.bool_()), ("gsd_m", pa.float64()),
    ("transform", MATRIX), ("inverse", MATRIX), ("center", POINT), ("head", POINT), ("tail", POINT),
    ("start_xy", pa.list_(pa.int64())), ("source_valid_width_px", pa.int64()), ("guard_px", pa.int64()),
    ("target_length_m", pa.float64()), ("padding_fraction", pa.float64()),
    *((side+"_px", pa.int64()) for side in ("left", "right", "top", "bottom")),
    *((frame_name+"_"+k+"_deg", pa.float64()) for frame_name in ("native", "ground")
      for k in ("H", "C", "M", "M_star", "M_star_conditional", "north"))
])


def transforms(base, products):
    attempts = pq.read_table(base/"raster_attempts.parquet", columns=TRANSFORMS.names[:6]).to_pylist()
    pending = vtor.index(attempts, "attempt_id")
    assets = pq.read_table(base/"rasters.parquet", filters=[("kind", "!=", "native")],
                           columns=["raster_id","native_image_id","observation_id","kind","sha256","relative_path",
                                    "mask_path","mask_sha256","width_px","height_px","eligible"]).to_pylist()
    outputs = vtor.index(assets, "raster_id")
    edges = pq.read_table(base/"raster_lineage.parquet", filters=[("relation", "=", "derived_from")]).to_pylist()
    parents = vtor.index(edges, "child_raster_id")
    full = {}
    for kind, path, manifest, records in products:
        compact = kind == "ground_plane_compact"
        for z in records:
            k = z["image_id"]
            a = pending.pop(vtor.uid("attempt", manifest, k), None)
            require(a and (a["native_image_id"], a["observation_id"], a["kind"], a["status"], a["reason"]) ==
                    (k, z["observation_id"], kind, z["status"], z.get("reason")), "Attempt association differs")
            debug = bool(z.get("debug_raster"))
            a.update(debug=debug, compact_geometry_eligible=z.get("flag_compact_vqa_geometry_eligible"))
            field = "debug_raster" if debug else "raster"
            if not z.get(field):
                require(z["status"] == "withheld" and not a["compact_geometry_eligible"], "Missing candidate output")
                continue
            rid = vtor.uid("raster", manifest, k, field)
            asset = outputs.pop(rid, None)
            link = parents.pop(rid, None)
            source = full.get(k)
            parent = source["raster_id"] if compact and source else k
            mask = "debug_mask" if debug else "mask"
            require(asset and link and parent and link["parent_raster_id"] == parent
                    and asset["kind"] == kind+("_debug" if debug else "")
                    and asset["observation_id"] == a["observation_id"] and asset["native_image_id"] == k
                    and asset["relative_path"] == path+"/"+z[field] and asset["mask_path"] == path+"/"+z[mask]
                    and asset["sha256"] == z["debug_sha256" if debug else "derived_sha256"]
                    and asset["mask_sha256"] == z[mask+"_sha256"], "Raster, mask or parent differs")
            # Withheld records can inherit the full footprint transform. Only the
            # debug plan describes the coordinates in the actual debug file.
            plan = z["debug_crop_plan" if debug else "crop_plan"] if compact else z
            if compact:
                h, w = plan["shape"]
                require(source is not None, "Missing full footprint")
                x, y = plan["start_xy"]
                require(0 <= x <= source["width_px"]-w and 0 <= y <= source["height_px"]-h,
                        "Crop outside full footprint")
                margins = plan.get("context_margins_px") or {}
                require([asset["height_px"],asset["width_px"]] == [h,w] and plan["padding_fraction"] == 0
                        and asset["eligible"] is a["compact_geometry_eligible"] is (not debug), "Compact status differs")
                if not debug:
                    require(z["full_footprint_sha256"] == source["sha256"]
                            and z["full_footprint_mask_sha256"] == source["mask_sha256"], "Full footprint hash differs")
                    require(w == plan["source_valid_width_px"] and w <= h <= 2*w and len(margins) == 4
                            and min(margins.values()) >= plan["guard_px"] >= 2 and z["transform"] == plan["transform"]
                            and z["inverse"] == plan["inverse"] and z["points"] == plan["points"], "Compact bounds differ")
                a.update({s+"_px": n for s,n in margins.items()})
            else:
                full[k] = asset
            a.update(raster_id=rid, parent_raster_id=parent, mask_path=asset["mask_path"],
                     mask_sha256=asset["mask_sha256"], gsd_m=z["gsd_m"], **plan["points"])
            for key in ("transform","inverse","start_xy","source_valid_width_px","guard_px","target_length_m","padding_fraction"):
                a[key] = plan.get(key)
            for prefix, angles in (("native", z.get("native_slant_image_angles", z.get("native_angles"))),
                                   ("ground", z.get("ground_plane_image_angles", z.get("derived_angles")))):
                a.update({prefix+"_"+key+"_deg": value for key,value in (angles or {}).items()})
    require(not (pending or outputs or parents), "Unmatched raster lineage")
    valid = [a for a in attempts if a.get("raster_id")]
    if valid:
        # Compact coordinates are a translation of the full footprint in both
        # review and debug files. Check all 3x3 matrices in two vector operations.
        forward = np.asarray([a["transform"] for a in valid], dtype=float)
        inverse = np.asarray([a["inverse"] for a in valid], dtype=float)
        require(forward.shape == inverse.shape == (len(valid),3,3)
                and np.allclose(forward @ inverse, np.eye(3), atol=1e-8, rtol=0), "Invalid raster inverse")
        matrices = {a["raster_id"]: t for a,t in zip(valid,forward)}
        crops = [a for a in valid if a["kind"] == "ground_plane_compact"]
        if crops:
            expected = np.array([matrices[a["parent_raster_id"]] for a in crops])
            expected[:,:2,2] -= np.array([a["start_xy"] for a in crops])
            require(np.allclose(expected, [a["transform"] for a in crops], atol=1e-8, rtol=0), "Crop transform differs")
    print(f"Verified {len(attempts):,} SLC attempts, {len(valid):,} raster and mask pairs, "
          f"{sum(a['debug'] for a in valid):,} debug crops", flush=True)
    return pa.Table.from_pylist(attempts, schema=TRANSFORMS)


def build(root, cfg, inputs, base, products, p8):
    source = read_json(inputs/"manifest.json")["identity"]
    directory, _ = orientation.load_orientation(root, cfg)
    identity = dict(schema=SCHEMA, measurement_manifest=sha256_file(inputs/"manifest.json"),
                    structural_manifest=sha256_file(base/"manifest.json"), ground={k:h for k,_,h,_ in products},
                    orientation=sha256_file(directory/"manifest.json"), checkpoint=source["phase_checkpoints"]["8"],
                    generator=sha256_file(Path(__file__)))
    structural = read_json(base/"manifest.json")["identity"]
    require(identity["orientation"] == source["orientation_manifest_sha256"]
            and identity["checkpoint"] == structural["phase_checkpoints"]["8"]
            and identity["ground"] == structural["ground_manifests"],
            "Raster parents differ")

    def tables():
        yield from projections(base, p8, directory)
        yield "raster_transforms", transforms(base, products)

    return publish_tables(root, "raster", identity, SPECS, tables())
