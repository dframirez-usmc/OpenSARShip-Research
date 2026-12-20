"""Typed projections over VTOR source records and verified Phase 4 metadata."""
from collections import defaultdict
import json
from xml.etree import ElementTree as ET

from . import vtor
from .orientation_enhancements import crop_registration
from .split_exports import require
from .xml import local_tag

# The raw source remains the authority for repeated fields and unit declarations.
SAR = "SARShipInformation/"
NOISE = "ChipNoise/"
RADIO = {"Patch": "source_samples", "Patch_Cal": "calibrated_backscatter",
         "Patch_RGB": "pseudocolor", "Patch_Uint8": "grayscale",
         "Standalone_Uint8": "grayscale"}
SCENE_FIELDS = {
    "mission": "metadata_mission", "mode": "metadata_acquisition_mode",
    "resolution_class": "product_resolution", "relative_orbit": "metadata_relative_orbit",
    "sample_type": "metadata_sample_type", "slice_count": "metadata_num_slices",
    "orbit": "metadata_absolute_orbit", "pass_direction": "metadata_pass",
    "slice_number": "metadata_slice_num", "start_utc": "acquisition_start_utc",
    "stop_utc": "acquisition_stop_utc", "first_line_utc": "metadata_first_line_utc",
    "last_line_utc": "metadata_last_line_utc", "processor": "metadata_processing_system",
    "range_spacing_m": "range_pixel_spacing_m", "azimuth_spacing_m": "azimuth_pixel_spacing_m",
    "range_looks": "metadata_range_looks", "azimuth_looks": "metadata_azimuth_looks",
    "width_px": "metadata_raster_width_px", "height_px": "metadata_raster_height_px",
    "range_sampling_mhz": "metadata_range_sampling_rate_mhz",
    "line_interval_s": "metadata_line_time_interval_sec",
}


def scalar(raw, *paths, flag=False):
    present = [raw[p] for p in paths if p in raw]
    if not present:
        return None, "absent"
    if len(present) > 1:
        return None, "alias_conflict"
    values = present[0]
    if not isinstance(values, list) or len(values) != 1:
        return None, "repeated"
    token = values[0]
    if token is None or str(token).strip().casefold() in ("", "na", "n/a", "null", "unknown"):
        return None, "unknown"
    n = vtor.num(token)
    if n is None or (flag and n not in (0, 1)):
        return None, "invalid"
    return (bool(n) if flag else n), "valid"


def patch(source, normalized, raw):
    k = source["observation_id"]
    rec = dict(patch_id=vtor.uid("patch", k), observation_id=k,
               xml_record_id=source["xml_record_id"], frame="product_pixels")
    for corner, stem in (("UpperLeft", "upper_left"), ("LowerRight", "lower_right"), ("Center", "center")):
        for axis in "xy":
            field = stem + "_" + axis
            key = field if stem == "center" else "sar_" + field
            value, status = scalar(raw, SAR + corner + "_" + axis)
            value = vtor.num(normalized.get(key, value))
            rec[field] = int(value) if value is not None and value.is_integer() and -(2**63) <= value < 2**63 else None
    bounds = [rec[f"{p}_{a}"] for p in ("upper_left", "lower_right") for a in "xy"]
    rec["bounds_status"] = "missing_or_invalid"
    rec["negative_bounds"] = rec["reordered"] = None
    if None not in bounds:
        x, y, u, v = bounds
        rec.update(bounds_status="reported", negative_bounds=min(bounds) < 0,
                   reordered=x > u or y > v)
    present = any(p.startswith(NOISE) or p == "ChipNoise" for p in raw)
    rec["noise_block"] = present
    for tag in ("Interference", "Port", "Multi_ship"):
        name = tag.lower()
        val, status = scalar(raw, NOISE + tag, flag=True)
        rec[name] = val
        rec[name + "_status"] = status if present else "block_absent"
    return rec


def target_evidence(source, observation, ais):
    n = json.loads(source["normalization_json"])
    raw = json.loads(source["raw_fields_json"])
    k = source["observation_id"]
    require(k == observation["observation_id"] == ais["observation_id"] and
            source["xml_record_id"] == observation["xml_record_id"] == ais["xml_record_id"],
            "Target source crosswalk mismatch")
    link = dict(observation_id=k, xml_record_id=source["xml_record_id"])
    p = patch(source, {**json.loads(observation["evidence_json"]), **n}, raw)
    slant, state = scalar(raw, SAR+"SlantRangeTime", SAR+"Slant_Range_Time")
    sar = dict(link, slant_range_time_raw=slant, slant_status=state, manual_width_m=None,
               **{f: vtor.num(n.get("sar_"+f)) for f in
                  ("north_direction_deg", "chip_direction_deg", "incidence_angle_deg", "elevation_angle_deg")})
    mt = dict(link, retrieval_utc=None, block_present=any(
        path.split("/")[0] == "MarineTrafficInformation" for path in raw))
    t, a = vtor.timestamp(observation["sar_datetime_utc"]), vtor.timestamp(ais["ais_datetime_utc"])
    dt = (a-t).total_seconds() if t is not None and a is not None else None
    match = dict(link, ais_record_id=ais["ais_record_id"],
                 projected_position_id=vtor.uid("position", k, "ais_projected"),
                 ais_minus_sar_s=dt, **{f: vtor.num(n.get("match_"+f)) for f in
                 ("distance_error_m", "length_error_m", "length_error_rate")})
    extra = dict(ais_record_id=ais["ais_record_id"], xml_record_id=source["xml_record_id"],
                 position_accuracy_code=n.get("ais_position_accuracy_code"),
                 rotation_raw=vtor.num(n.get("ais_rate_of_turn_raw")),
                 draught_raw=vtor.num(n.get("ais_draught_raw")))
    return {"patches": p, "sar_details": sar, "mt_snapshots": mt,
            "sar_ais_matches": match, "ais_details": extra}


def product_evidence(product, documents):
    """Preserve all XML occurrences. Never choose a document by order of arrival."""
    scene = product["scene_id"]
    meta = json.loads(product["metadata_json"])
    record = dict(scene_id=scene, **{k: meta.get(f) for k, f in SCENE_FIELDS.items()})
    record["mission"] = record["mission"] or meta.get("satellite")
    record["orbit"] = record["orbit"] or meta.get("absolute_orbit_int")
    record["mode"] = record["mode"] or meta.get("acquisition_mode")
    parts, bands, pointers = [], [], []
    for doc in sorted(documents, key=lambda d: (d["dataset"], d["relative_path"])):
        require(doc["scene_id"] == scene and meta.get("dataset", doc["dataset"]) == doc["dataset"],
                "Acquisition occurrence mismatch")
        path = vtor.safe_relative(doc["relative_path"].replace("\\", "/"))
        doc_id = vtor.uid("metadata", doc["dataset"], path, doc["xml_source_sha256"])
        root = ET.fromstring(doc["parsed_acquisition_xml"])
        require(local_tag(root.tag) == "Metadata", "Unexpected acquisition XML")
        attrs = defaultdict(list)
        for i, block in enumerate(root):
            for j, child in enumerate(block):
                tag = local_tag(child.tag)
                if local_tag(block.tag) == "Abstracted_Metadata" and tag == "attrib":
                    attrs[child.get("name")].append(child.get("value"))
                    continue
                section = vtor.uid("section", doc_id, i, j)
                parts.append(dict(section_id=section, document_id=doc_id,
                                  block=local_tag(block.tag), element=tag,
                                  block_index=i, child_index=j, children=len(child)))
                if tag.startswith("Band_"):
                    fields = {c.get("name"): c.get("value") for c in child}
                    bands.append(dict(band_id=section, scene_id=scene, section_id=section,
                                      swath=fields.get("swath"), polarization=fields.get("polarization"),
                                      band_names=fields.get("band_names"), source="band_block"))
        def unique(field):
            values = attrs.get(field, [])
            return values[0] if len(values) == 1 else None
        declared = unique("PRODUCT")
        pointers.append(dict(document_id=doc_id, scene_id=scene, dataset=doc["dataset"], relative_path=path,
                             source_sha256=doc["xml_source_sha256"], parsed_sha256=doc["xml_parsed_sha256"],
                             declared_product=declared, processing_time_raw=unique("PROC_TIME"),
                             swath=unique("SWATH"), calibration_raw=unique("abs_calibration_flag"),
                             calibration_factor_raw=unique("calibration_factor")))
    if not bands:
        for i in range(1, 5):
            pol = meta.get(f"metadata_polarization_{i}")
            if pol in {"VV", "VH", "HH", "HV"}:
                bands.append(dict(band_id=vtor.uid("product_band", scene, i), scene_id=scene,
                                  section_id=None, swath=None, polarization=pol, band_names=None,
                                  source=f"metadata_polarization_{i}"))
    status = "missing" if not pointers else "ambiguous" if len(pointers) > 1 else "linked"
    if status == "linked" and pointers[0]["declared_product"] != scene:
        status = "unverified_product"
    record.update(xml_status=status, xml_count=len(pointers))
    return {"product_details": [record], "product_documents": pointers,
            "metadata_sections": parts, "product_bands": bands}


def asset(r, p, attempts, runs, primary_shape):
    """One logical window per primary target. Actual dimensions and masks stay per raster."""
    native = r["kind"] == "native"
    rtype = r["representation"]
    evidence = json.loads(r["evidence_json"])
    ch = evidence.get("characterization") or {}
    key = r["raster_id"]
    kind = r["kind"].removesuffix("_debug")
    attempt = attempts.get((kind, r["native_image_id"]))
    if not native:
        require(attempt is not None and runs.get(kind), "Missing raster production run")
        field = "debug_raster" if r["kind"].endswith("_debug") else "raster"
        require(key == vtor.uid("raster", runs[kind], r["native_image_id"], field),
                "Derived run mismatch")
    x, y = p["upper_left_x"], p["upper_left_y"]
    u, v = p["lower_right_x"], p["lower_right_y"]
    w, h = r["width_px"], r["height_px"]
    origin = {}
    if native:
        geometry = {}
        if p["bounds_status"] == "reported" and w and h and (w, h) == primary_shape:
            d = (w-abs(x-u), h-abs(y-v))
            if d in ((0, 0), (1, 1)):
                geometry = {"flag_patch_shape_match": True, "xml_shape_status": "extent" if d[0] == 0 else "extent_plus_one"}
        coords = {("sar_" if not f.startswith("center") else "")+f: p[f] for f in
                  ("upper_left_x", "upper_left_y", "lower_right_x", "lower_right_y", "center_x", "center_y")}
        origin = crop_registration(coords, {"geometry": geometry, "benchmark": {"image_representation": rtype}}, w, h)
    return dict(raster_id=key, patch_id=p["patch_id"], frame="native_chip" if native else r["kind"],
                storage_format=ch.get("image_format") if native else "TIFF",
                dtype=ch.get("native_dtype") if native else "float32",
                representation_role=RADIO.get(rtype, "unknown"),
                source_link=evidence.get("source_image_link_status") if native else "derived_from",
                registration=origin.get("crop_status", "transform_in_parent_record"),
                origin_x_px=origin.get("crop_origin_x_px"), origin_y_px=origin.get("crop_origin_y_px"),
                footprint="mask" if r["mask_path"] else "unknown",
                attempt_id=attempt["attempt_id"] if attempt else None, run_id=runs.get(kind),
                radiometry=attempt.get("radiometry") if attempt else None,
                interpolation=attempt.get("interpolation") if attempt else None)


def validate_lineage(rasters, links):
    """Preserve roles for every contributor, including parallel parent roles."""
    import networkx as nx
    graph = nx.DiGraph()
    for link in links:
        a, b = link["child_raster_id"], link["parent_raster_id"]
        require(a in rasters and b in rasters, "Orphan ancestor")
        graph.add_edge(a, b)
    require(nx.is_directed_acyclic_graph(graph), "Raster ancestry cycle")
    for k, r in rasters.items():
        if r["kind"] != "native":
            require(k in graph and graph.out_degree(k) and
                    r["native_image_id"] in nx.descendants(graph, k), "Broken native ancestry")
