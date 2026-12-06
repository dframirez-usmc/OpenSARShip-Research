"""Migrated research stage: xml_audit.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_03_Metadata_Exploration_v2(2).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import pandas as pd
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)
restored_checkpoint = read_checkpoint(PHASE2_CHECKPOINT_FILE, compression="gzip")
assert restored_checkpoint["phase"] == 2
for name, dataframe in restored_checkpoint["dataframes"].items():
    globals()[name] = dataframe
for name, dataframe in restored_checkpoint["reports"].items():
    globals()[f"df_{name}"] = dataframe
configuration = restored_checkpoint["configuration"]
CODE_ROOT = Path(configuration["code_root"])
DATA_ROOT = Path(configuration["data_root"])
OUTPUT_ROOT = Path(configuration["output_root"])
DATASET_PATHS = {name: Path(path) for name, path in configuration["dataset_paths"].items()}
SCENE_DATASETS = ["OpenSARShip-1", "OpenSARShip-2"]
PHASE3_OUTPUT_ROOT = OUTPUT_ROOT / "xml_audit"
PHASE3_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
assert df_scenes["scene_id"].is_unique
assert df_observations["observation_id"].is_unique
assert df_scenes[["dataset", "scene_directory_name"]].duplicated().sum() == 0
for dataset in SCENE_DATASETS:
    assert DATASET_PATHS[dataset].is_dir(), f"Unavailable dataset: {DATASET_PATHS[dataset]}"
print("inventory checkpoint restored.")
display(pd.DataFrame({"rows": {name: len(globals()[name]) for name in [
    "df_files", "df_scenes", "df_images", "df_observations", "df_uint8", "df_metadata_files"
]}}))

# Original notebook cell 4
def sha256_file(filepath):
    digest = hashlib.sha256()
    with Path(filepath).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

doc_records = []
for row in df_metadata_files.loc[
    df_metadata_files["filename"].str.casefold().eq("readme.pdf")
].itertuples(index=False):
    path = DATASET_PATHS[row.dataset] / row.relative_path
    record = dict(dataset=row.dataset, relative_path=row.relative_path,
                  filepath=str(path), inventory_size_bytes=int(row.size_bytes),
                  actual_size_bytes=None, sha256=None, error=None)
    try:
        record["actual_size_bytes"] = path.stat().st_size
        record["sha256"] = sha256_file(path)
    except OSError as exc:
        record["error"] = str(exc)
    doc_records.append(record)
df_documentation_hashes = pd.DataFrame(doc_records, columns=[
    "dataset", "relative_path", "filepath", "inventory_size_bytes", "actual_size_bytes", "sha256", "error"
])
df_documentation_hashes["flag_size_match"] = df_documentation_hashes.actual_size_bytes.eq(df_documentation_hashes.inventory_size_bytes)
df_documentation_hash_summary = (df_documentation_hashes.dropna(subset=["sha256"])
    .groupby("sha256", as_index=False).agg(copies=("filepath", "size"), example_filepath=("filepath", "first")))
print(f"ReadMe files: {len(df_documentation_hashes)}")
print(f"Successful hashes: {df_documentation_hashes.sha256.notna().sum()}")
print(f"Distinct SHA-256 digests: {len(df_documentation_hash_summary)}")
display(df_documentation_hash_summary)
display(df_documentation_hashes.loc[df_documentation_hashes.error.notna() | ~df_documentation_hashes.flag_size_match])

# Original notebook cell 7
df_xml_inventory = df_metadata_files.loc[df_metadata_files.extension.str.lower().eq(".xml")].copy()
df_xml_inventory = df_xml_inventory.rename(columns={"level_1": "scene_directory_name"})
df_xml_inventory = df_xml_inventory.merge(df_scenes[["dataset", "scene_directory_name", "scene_id", "product_type"]],
    on=["dataset", "scene_directory_name"], how="left", validate="many_to_one", indicator="scene_join_status")
df_xml_inventory["filepath"] = [str(DATASET_PATHS[d] / p) for d, p in zip(df_xml_inventory.dataset, df_xml_inventory.relative_path)]
df_xml_inventory["filename_role_hint"] = df_xml_inventory.filename.str.casefold().map(lambda x: "ship" if x == "ship.xml" else "acquisition")
assert not df_xml_inventory.duplicated(["dataset", "relative_path"]).any()
print(f"XML files discovered: {len(df_xml_inventory)}")
display(pd.crosstab(df_xml_inventory.dataset, df_xml_inventory.filename_role_hint, margins=True))
display(df_xml_inventory.loc[df_xml_inventory.scene_join_status.ne("both")])

# Original notebook cell 9
from opensarship.xml import local_tag, direct_children, SHIP_SCALAR_FIELDS, TEXT_FIELDS, STRUCTURAL_FIELDS, LEAF_LINE, ENTITY_PATTERN, MAX_REPAIR_PASSES, xml_char_allowed, error_context, ship_tag_counts, repair_leaf_line, parse_xml_bytes


def classify_xml(root):
    if root is None:
        return "unreadable"
    if local_tag(root.tag) == "ShipList":
        return "ship"
    if local_tag(root.tag) == "Metadata" and direct_children(root, "Abstracted_Metadata"):
        return "acquisition"
    return "unknown"


# Regression tests: exact previous defect, chained defects, entity preservation,
# illegal control/UTF-8 bytes, and rejection of damaged numeric/structural XML.
assert parse_xml_bytes(b"<ShipList><ship></ship></ShipList>")[1]["parse_status"] == "success"
assert parse_xml_bytes(b"<ShipList><ship></ship><\\ShipList>")[1]["parse_status"] == "repaired"
assert parse_xml_bytes(b"<ShipList><ship></ShipList>")[0] is None
fixture = (b'<?xml version="1.0" encoding="UTF-8"?>\r\n<ShipList>\r\n<ship>\r\n'
           b'<AISShipInformation>\r\n<Name>A & B &amp; C < D</Name>\r\n'
           b'<Callsign>AB\x01\xff</Callsign>\r\n</AISShipInformation>\r\n</ship>\r\n<\\ShipList>')
root, audit = parse_xml_bytes(fixture)
assert audit["parse_status"] == "repaired" and audit["repair_event_count"] == 3
assert root.find("ship/AISShipInformation/Name").text == "A & B & C < D"
assert root.find("ship/AISShipInformation/Callsign").text == "AB\ufffd\ufffd"
assert audit["lossy_replacement_count"] == 2 and audit["flag_repair_ship_counts_match"]
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Length>1\x012</Length>\n</ship>\n</ShipList>")[0] is None
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Name>A & B</Name>\n</ship>\n</ShipList>")[1]["parse_status"] == "repaired"
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Name>&#0; &notdefined;</Name>\n</ship>\n</ShipList>")[0].find("ship/Name").text == "&#0; &notdefined;"
assert parse_xml_bytes(b"<Metadata>\n<Name>A & B</Name>\n</Metadata>")[0] is None
print("XML parser regression tests passed.")


XML_ROOTS = {}
xml_records = []
for row in progress(df_xml_inventory.itertuples(index=False), total=len(df_xml_inventory), desc="Parsing and auditing XML"):
    record = dict(dataset=row.dataset, scene_id=row.scene_id, product_type=row.product_type,
                  scene_directory_name=row.scene_directory_name, filename=row.filename,
                  relative_path=row.relative_path, filepath=row.filepath,
                  filename_role_hint=row.filename_role_hint, inventory_size_bytes=int(row.size_bytes),
                  actual_size_bytes=None, source_sha256=None, root_tag=None, xml_role="unreadable",
                  ship_record_count=None, parse_status="failed", xml_repaired=False,
                  repair_type=None, original_error=None, final_error=None, parsed_sha256=None,
                  original_error_context=None, final_error_context=None, repair_event_count=0,
                  lossy_replacement_count=0, repair_events_json="[]", flag_repair_requires_field_review=False,
                  raw_ship_open_count=None, raw_ship_close_count=None, flag_repair_ship_counts_match=None)
    try:
        raw = Path(row.filepath).read_bytes()
        record["actual_size_bytes"] = len(raw)
        record["source_sha256"] = hashlib.sha256(raw).hexdigest()
        root, audit = parse_xml_bytes(raw)
        record.update(audit)
        if root is not None:
            record["root_tag"] = root.tag
            record["xml_role"] = classify_xml(root)
            if record["xml_role"] == "ship":
                record["ship_record_count"] = len(direct_children(root, "ship"))
            XML_ROOTS[(row.dataset, row.relative_path)] = root
    except OSError as exc:
        record["final_error"] = str(exc)
    xml_records.append(record)
df_xml_parse_audit = pd.DataFrame(xml_records)
df_xml_parse_audit["flag_size_match"] = df_xml_parse_audit.actual_size_bytes.eq(df_xml_parse_audit.inventory_size_bytes)
df_xml_parse_audit["flag_role_hint_match"] = df_xml_parse_audit.xml_role.eq(df_xml_parse_audit.filename_role_hint)
display(pd.crosstab([df_xml_parse_audit.dataset, df_xml_parse_audit.xml_role], df_xml_parse_audit.parse_status, margins=True))
display(df_xml_parse_audit.loc[df_xml_parse_audit.parse_status.ne("success") | ~df_xml_parse_audit.flag_role_hint_match | ~df_xml_parse_audit.flag_size_match,
    ["dataset", "relative_path", "parse_status", "repair_type", "original_error", "final_error", "xml_role", "flag_size_match"]])

# One row per attempted edit (including edits in files still unresolved).
repair_rows = []
for row in df_xml_parse_audit.itertuples(index=False):
    for ordinal, event in enumerate(json.loads(row.repair_events_json), 1):
        repair_rows.append(dict(dataset=row.dataset, scene_id=row.scene_id,
            relative_path=row.relative_path, parse_status=row.parse_status,
            source_sha256=row.source_sha256, repair_ordinal=ordinal,
            line=event["line"], column=event["column"], field=event["field"],
            repair_counts_json=json.dumps(event["repair_counts"]),
            before_repr=event["before_repr"], after_repr=event["after_repr"],
            before_hex=event["before_hex"], after_hex=event["after_hex"],
            lossy_replacement_count=event["lossy_replacement_count"],
            parser_error=event["parser_error"]))
df_xml_repair_events = pd.DataFrame(repair_rows, columns=["dataset","scene_id","relative_path","parse_status",
    "source_sha256","repair_ordinal","line","column","field","repair_counts_json","before_repr","after_repr",
    "before_hex","after_hex","lossy_replacement_count","parser_error"])
df_xml_unresolved = df_xml_parse_audit.loc[df_xml_parse_audit.parse_status.eq("failed")].copy()
print(f"Unresolved files: {len(df_xml_unresolved)}")
print(f"Repair events (attempted): {len(df_xml_repair_events)}")
print(f"Files requiring field-level review: {df_xml_parse_audit.flag_repair_requires_field_review.sum()}")
print(f"Lossy character replacements (attempted): {df_xml_parse_audit.lossy_replacement_count.sum()}")
display(df_xml_repair_events.head(30))
display(df_xml_unresolved[["dataset","scene_id","original_error","final_error","original_error_context","final_error_context"]])


# Original notebook cell 11
role_counts = (df_xml_parse_audit.dropna(subset=["scene_id"])
    .groupby(["scene_id", "xml_role"]).size().unstack(fill_value=0)
    .reindex(columns=["ship", "acquisition", "unknown", "unreadable"], fill_value=0)
    .add_prefix("xml_count_").reset_index())
df_scene_xml_coverage = df_scenes[["dataset", "scene_id", "product_type", "observation_count"]].merge(
    role_counts, on="scene_id", how="left", validate="one_to_one")
role_cols = ["xml_count_ship", "xml_count_acquisition", "xml_count_unknown", "xml_count_unreadable"]
df_scene_xml_coverage[role_cols] = df_scene_xml_coverage[role_cols].fillna(0).astype(int)
df_scene_xml_coverage["flag_xml_complete"] = (
    df_scene_xml_coverage.xml_count_ship.eq(1) & df_scene_xml_coverage.xml_count_acquisition.eq(1)
    & df_scene_xml_coverage.xml_count_unknown.eq(0) & df_scene_xml_coverage.xml_count_unreadable.eq(0))
print(f"Products with exactly one readable XML of each role: {df_scene_xml_coverage.flag_xml_complete.sum()} / {len(df_scenes)}")
display(df_scene_xml_coverage.groupby("dataset")[role_cols + ["flag_xml_complete"]].sum())
display(df_scene_xml_coverage.loc[~df_scene_xml_coverage.flag_xml_complete])

# Original notebook cell 13
STRATA = ["dataset", "product_type"]
MISSING_LIKE_TOKENS = {"na", "n/a", "nan", "null", "none", "unspecified", "-", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}

def value_kind(text):
    s = (text or "").strip()
    if not s:
        return "empty"
    if s.casefold() in MISSING_LIKE_TOKENS:
        return "token:" + s.casefold()
    try:
        if float(s) == 0:
            return "numeric_zero"
    except (ValueError, OverflowError):
        pass
    return "other"

def leaf_paths(node, prefix=()):
    for child in node:
        path = prefix + (child.tag,)
        if len(child):
            yield from leaf_paths(child, path)
        else:
            yield "/".join(path), child.text

ship_totals = Counter()
group_stats = defaultdict(Counter)
field_stats = defaultdict(Counter)
field_examples = defaultdict(list)
ship_file_schema_records = []
for file in df_xml_parse_audit.loc[df_xml_parse_audit.xml_role.eq("ship")].itertuples(index=False):
    root = XML_ROOTS[(file.dataset, file.relative_path)]
    stratum = (file.dataset, file.product_type if pd.notna(file.product_type) else "UNASSOCIATED")
    ships = direct_children(root, "ship")
    ship_totals[stratum] += len(ships)
    file_groups, file_fields = set(), set()
    for ship in ships:
        groups = Counter(child.tag for child in ship)
        for group, count in groups.items():
            stats = group_stats[stratum + (group,)]
            stats["records_present"] += 1
            stats["element_count"] += count
            stats["records_repeated"] += int(count > 1)
        file_groups.update(groups)
        values_by_path = defaultdict(list)
        for group in ship:
            for path, value in leaf_paths(group, (group.tag,)):
                values_by_path[path].append(value)
        for path, values in values_by_path.items():
            key = stratum + (path,)
            stats = field_stats[key]
            stats["records_present"] += 1
            stats["element_count"] += len(values)
            stats["records_repeated"] += int(len(values) > 1)
            kinds = [value_kind(v) for v in values]
            stats["records_with_empty"] += int("empty" in kinds)
            stats["records_with_zero"] += int("numeric_zero" in kinds)
            stats["records_with_missing_like_token"] += int(any(k.startswith("token:") for k in kinds))
            for kind in kinds:
                if kind.startswith("token:"):
                    stats[kind] += 1
            for value in values:
                if value is not None and value not in field_examples[key] and len(field_examples[key]) < 3:
                    field_examples[key].append(value)
        file_fields.update(values_by_path)
    ship_file_schema_records.append(dict(dataset=file.dataset, scene_id=file.scene_id, product_type=file.product_type,
        relative_path=file.relative_path, ship_record_count=len(ships), distinct_group_count=len(file_groups),
        distinct_field_path_count=len(file_fields), groups_json=json.dumps(sorted(file_groups)), fields_json=json.dumps(sorted(file_fields))))

# Include zero-coverage rows for paths observed in any stratum
all_groups = sorted({key[-1] for key in group_stats})
all_fields = sorted({key[-1] for key in field_stats})
group_rows, field_rows = [], []
for stratum, total in sorted(ship_totals.items()):
    for group in all_groups:
        stats = group_stats[stratum + (group,)]
        group_rows.append(dict(zip(STRATA, stratum), xml_group=group, total_ship_records=total,
            records_present=stats["records_present"], records_absent=total-stats["records_present"],
            element_count=stats["element_count"], records_repeated=stats["records_repeated"]))
    for path in all_fields:
        key = stratum + (path,)
        stats = field_stats[key]
        field_rows.append(dict(zip(STRATA, stratum), xml_field_path=path, total_ship_records=total,
            records_present=stats["records_present"], records_absent=total-stats["records_present"],
            element_count=stats["element_count"], records_repeated=stats["records_repeated"],
            records_with_empty=stats["records_with_empty"], records_with_zero=stats["records_with_zero"],
            records_with_missing_like_token=stats["records_with_missing_like_token"],
            missing_like_token_counts_json=json.dumps({k[6:]: v for k,v in stats.items() if k.startswith("token:")}),
            examples_json=json.dumps(field_examples[key], ensure_ascii=False)))
df_ship_group_schema = pd.DataFrame(group_rows)
df_ship_field_schema = pd.DataFrame(field_rows)
df_ship_file_schema = pd.DataFrame(ship_file_schema_records)
print(f"Readable ship XMLs: {len(df_ship_file_schema)}")
print(f"Ship records: {sum(ship_totals.values()):,}")
print(f"Distinct raw group names: {len(all_groups)}")
print(f"Distinct raw field paths: {len(all_fields)}")
display(df_ship_group_schema.pivot(index="xml_group", columns=STRATA, values="records_present"))
display(df_ship_field_schema.pivot(index="xml_field_path", columns=STRATA, values="records_present"))
display(df_ship_field_schema.loc[df_ship_field_schema.records_repeated.gt(0)])

# Original notebook cell 15
acq_scalar_rows, acq_file_rows, acq_nested_rows = [], [], []

def walk_nested(node, prefix):
    for child in node:
        path = f"{prefix}/{child.tag}"
        yield path, child
        yield from walk_nested(child, path)

for file in df_xml_parse_audit.loc[df_xml_parse_audit.xml_role.eq("acquisition")].itertuples(index=False):
    root = XML_ROOTS[(file.dataset, file.relative_path)]
    base = dict(dataset=file.dataset, scene_id=file.scene_id, product_type=file.product_type, relative_path=file.relative_path)
    blocks = direct_children(root, "Abstracted_Metadata")
    scalars = []
    nested_counts = Counter()
    for block_index, block in enumerate(blocks):
        for attrib_index, child in enumerate(block):
            if local_tag(child.tag) != "attrib":
                continue
            record = dict(base, block_index=block_index, attrib_index=attrib_index,
                attribute_name=child.get("name"), raw_value=child.get("value"),
                declared_type=child.get("type"), declared_unit=child.get("unit"), description=child.get("desc"),
                element_attributes_json=json.dumps(child.attrib, ensure_ascii=False))
            scalars.append(record)
            acq_scalar_rows.append(record)
    # Inventory nested structures outside the direct scalar attributes, including tie-point grids
    for child in root:
        if local_tag(child.tag) == "Abstracted_Metadata":
            branches = [(f"{root.tag}/{child.tag}/{g.tag}", g) for g in child if local_tag(g.tag) != "attrib"]
        else:
            branches = [(f"{root.tag}/{child.tag}", child)]
        for path, branch in branches:
            nested_counts[(path, branch.get("name"))] += 1
            for subpath, subnode in walk_nested(branch, path):
                nested_counts[(subpath, subnode.get("name"))] += 1
    for (path, name), count in nested_counts.items():
        acq_nested_rows.append(dict(base, xml_path=path, element_name_attribute=name, element_count=count))
    names = Counter(row["attribute_name"] for row in scalars)
    def unique_value(name):
        values = [row["raw_value"] for row in scalars if row["attribute_name"] == name]
        return values[0] if len(values) == 1 else None
    internal_product = unique_value("PRODUCT")
    internal_type = unique_value("PRODUCT_TYPE")
    acq_file_rows.append(dict(base, abstracted_metadata_block_count=len(blocks), direct_attrib_count=len(scalars),
        unique_attribute_count=len(names), repeated_attribute_names_json=json.dumps([k for k,v in names.items() if v>1]),
        unnamed_attrib_count=names.get(None,0), internal_product_id=internal_product, internal_product_type=internal_type,
        flag_product_id_match=bool(pd.notna(file.scene_id) and internal_product == file.scene_id),
        flag_product_type_match=bool(pd.notna(file.product_type) and internal_type == file.product_type)))

df_acquisition_scalar_inventory = pd.DataFrame(acq_scalar_rows)
df_acquisition_file_schema = pd.DataFrame(acq_file_rows)
df_acquisition_nested_schema = pd.DataFrame(acq_nested_rows)
# Scalar field coverage and type/unit variants by product stratum
acq_totals = df_acquisition_file_schema.groupby(STRATA, dropna=False).size().to_dict()
all_names = sorted(df_acquisition_scalar_inventory.attribute_name.dropna().unique())
scalar_groups = {key: group for key, group in df_acquisition_scalar_inventory.dropna(subset=["attribute_name"]).groupby(STRATA + ["attribute_name"], dropna=False)}
def distinct_json(series):
    return json.dumps(sorted(series.dropna().astype(str).unique()), ensure_ascii=False)
acq_schema_rows = []
for stratum, total in acq_totals.items():
    for name in all_names:
        subset = scalar_groups.get((*stratum, name), df_acquisition_scalar_inventory.iloc[:0])
        present = subset.relative_path.nunique()
        acq_schema_rows.append(dict(zip(STRATA,stratum), attribute_name=name, total_xml_files=total,
            files_present=present, files_absent=total-present, element_count=len(subset),
            declared_types_json=distinct_json(subset.declared_type), declared_units_json=distinct_json(subset.declared_unit),
            missing_unit_elements=int(subset.declared_unit.isna().sum()),
            examples_json=json.dumps(subset.raw_value.dropna().unique()[:3].tolist(), ensure_ascii=False)))
df_acquisition_scalar_schema = pd.DataFrame(acq_schema_rows)
print(f"Readable acquisition XMLs: {len(df_acquisition_file_schema)}")
print(f"Distinct direct scalar names: {len(all_names)}")
display(df_acquisition_file_schema.groupby(STRATA).direct_attrib_count.agg(["count", "min", "median", "max"]))
display(df_acquisition_file_schema.loc[~df_acquisition_file_schema.flag_product_id_match | ~df_acquisition_file_schema.flag_product_type_match])
display(df_acquisition_scalar_schema)
# Inspect key raw sensor characteristics with units. No physical conversion.
key_attrs = ["PRODUCT", "PRODUCT_TYPE", "MISSION", "ACQUISITION_MODE", "ABS_ORBIT", "REL_ORBIT", "data_take_id", "PASS", "SAMPLE_TYPE", "range_spacing", "azimuth_spacing", "range_looks", "azimuth_looks", "radar_frequency", "srgr_flag", "num_output_lines", "num_samples_per_line", "mds1_tx_rx_polar", "mds2_tx_rx_polar"]
display(df_acquisition_scalar_inventory.loc[df_acquisition_scalar_inventory.attribute_name.isin(key_attrs), ["dataset","scene_id","product_type","attribute_name","raw_value","declared_unit"]].head(60))

# Original notebook cell 17
def unique_leaf_text(node, group, field):
    groups = direct_children(node, group)
    if len(groups) != 1:
        return None
    fields = direct_children(groups[0], field)
    return fields[0].text if len(fields) == 1 and not len(fields[0]) else None

def strict_integer(text):
    s = (text or "").strip()
    return int(s) if re.fullmatch(r"[+-]?\d+", s) else None

coord_fields = ["Center_x", "Center_y", "Head_x", "Head_y", "Tail_x", "Tail_y", "UpperLeft_x", "UpperLeft_y", "LowerRight_x", "LowerRight_y"]
geometry_records = []
for file in df_xml_parse_audit.loc[df_xml_parse_audit.xml_role.eq("ship")].itertuples(index=False):
    root = XML_ROOTS[(file.dataset, file.relative_path)]
    for ordinal, ship in enumerate(direct_children(root, "ship")):
        rec = dict(dataset=file.dataset, scene_id=file.scene_id, product_type=file.product_type,
                   relative_path=file.relative_path, xml_record_ordinal=ordinal)
        for field in coord_fields:
            rec[field + "_raw"] = unique_leaf_text(ship, "SARShipInformation", field)
        for group, field, alias in [("SARShipInformation","Manual_Length","manual_length_raw"),
            ("AISShipInformation","Length","ais_length_raw"), ("AISShipInformation","Width","ais_width_raw"),
            ("MarineTrafficInformation","Length_overall","mt_length_raw"), ("MarineTrafficInformation","Breadth_extreme","mt_width_raw")]:
            rec[alias] = unique_leaf_text(ship, group, field)
        v = {k: strict_integer(rec[k+"_raw"]) for k in coord_fields}
        rec["center_x"] = v["Center_x"]
        rec["center_y"] = v["Center_y"]
        assessable = all(v[k] is not None for k in coord_fields if k not in {"Center_x","Center_y"})
        rec["flag_geometry_assessable"] = assessable
        rec["expected_side_extent_px"] = 4*max(abs(v["Head_x"]-v["Tail_x"]), abs(v["Head_y"]-v["Tail_y"])) if assessable else None
        rec["xml_width_extent_px"] = abs(v["UpperLeft_x"]-v["LowerRight_x"]) if assessable else None
        rec["xml_height_extent_px"] = abs(v["UpperLeft_y"]-v["LowerRight_y"]) if assessable else None
        rec["flag_documented_extent_match"] = (rec["expected_side_extent_px"] == rec["xml_width_extent_px"] == rec["xml_height_extent_px"]) if assessable else None
        rec["flag_zero_expected_extent"] = rec["expected_side_extent_px"] == 0 if assessable else None
        geometry_records.append(rec)
df_ship_geometry_audit = pd.DataFrame(geometry_records)
for col in ["center_x", "center_y", "expected_side_extent_px", "xml_width_extent_px", "xml_height_extent_px"]:
    df_ship_geometry_audit[col] = df_ship_geometry_audit[col].astype("Int64")
for col in ["flag_geometry_assessable", "flag_documented_extent_match", "flag_zero_expected_extent"]:
    df_ship_geometry_audit[col] = df_ship_geometry_audit[col].astype("boolean")
for col in ["ais_length_raw","ais_width_raw","mt_length_raw","mt_width_raw","manual_length_raw"]:
    df_ship_geometry_audit["flag_zero_"+col] = df_ship_geometry_audit[col].map(value_kind).eq("numeric_zero")
df_geometry_summary = df_ship_geometry_audit.groupby(STRATA).agg(records=("xml_record_ordinal","size"),
    assessable=("flag_geometry_assessable","sum"), extent_matches=("flag_documented_extent_match","sum"),
    zero_extent=("flag_zero_expected_extent","sum"), zero_ais_length=("flag_zero_ais_length_raw","sum"),
    zero_ais_width=("flag_zero_ais_width_raw","sum"), zero_mt_length=("flag_zero_mt_length_raw","sum"),
    zero_mt_width=("flag_zero_mt_width_raw","sum"), zero_manual_length=("flag_zero_manual_length_raw","sum"))
display(df_geometry_summary)
display(df_ship_geometry_audit.loc[~df_ship_geometry_audit.flag_documented_extent_match.fillna(False)].head(20))
# Explicit missing-like token and zero audits for all observed fields
display(df_ship_field_schema.loc[df_ship_field_schema.records_with_missing_like_token.gt(0) | df_ship_field_schema.records_with_empty.gt(0),
    STRATA+["xml_field_path","records_with_empty","records_with_missing_like_token","missing_like_token_counts_json"]])

# Original notebook cell 19
key_cols = ["scene_id", "center_x", "center_y"]
obs_sets = {scene: set(zip(group.center_x.astype(int), group.center_y.astype(int))) for scene,group in df_observations.groupby("scene_id")}
ship_groups = {scene: group for scene,group in df_ship_geometry_audit.dropna(subset=["scene_id"]).groupby("scene_id")}
recon_rows, coord_anomaly_rows = [], []
for scene in df_scene_xml_coverage.itertuples(index=False):
    obs_keys = obs_sets.get(scene.scene_id, set())
    records = ship_groups.get(scene.scene_id, df_ship_geometry_audit.iloc[:0])
    assessable = scene.xml_count_ship == 1
    row = dict(dataset=scene.dataset, scene_id=scene.scene_id, product_type=scene.product_type,
        image_observation_count=scene.observation_count, parsed_xml_records=len(records), flag_comparison_assessable=assessable,
        invalid_coordinate_records=None, duplicate_coordinate_records=None, matched_coordinate_keys=None,
        image_only_keys=None, xml_only_keys=None, flag_count_match=None, flag_coordinate_integrity=None)
    if assessable:
        valid = records.dropna(subset=["center_x", "center_y"])
        counts = Counter(zip(valid.center_x.astype(int), valid.center_y.astype(int)))
        xml_keys = set(counts)
        image_only, xml_only = obs_keys-xml_keys, xml_keys-obs_keys
        dup_records = sum(count for count in counts.values() if count>1)
        row.update(invalid_coordinate_records=len(records)-len(valid), duplicate_coordinate_records=dup_records,
            matched_coordinate_keys=len(obs_keys & xml_keys), image_only_keys=len(image_only), xml_only_keys=len(xml_only),
            flag_count_match=len(records)==scene.observation_count,
            flag_coordinate_integrity=(not image_only and not xml_only and dup_records==0 and len(records)==len(valid)))
        for kind, keys in [("image_only",image_only),("xml_only",xml_only),("duplicate_xml_key", {k for k,c in counts.items() if c>1})]:
            for x,y in sorted(keys):
                coord_anomaly_rows.append(dict(scene_id=scene.scene_id, dataset=scene.dataset, center_x=x, center_y=y,
                    anomaly_type=kind, xml_record_count=counts.get((x,y),0)))
    else:
        # Explicitly report products which could not be compared, not missing keys.
        coord_anomaly_rows.append(dict(scene_id=scene.scene_id, dataset=scene.dataset,
            center_x=None, center_y=None, anomaly_type="unassessable_ship_xml", xml_record_count=len(records)))
    if assessable and row["invalid_coordinate_records"]:
        coord_anomaly_rows.append(dict(scene_id=scene.scene_id, dataset=scene.dataset,
            center_x=None, center_y=None, anomaly_type="invalid_xml_coordinates", xml_record_count=row["invalid_coordinate_records"]))
    recon_rows.append(row)
df_ship_inventory_reconciliation = pd.DataFrame(recon_rows)
df_coordinate_reconciliation_anomalies = pd.DataFrame(coord_anomaly_rows, columns=["scene_id","dataset","center_x","center_y","anomaly_type","xml_record_count"])
for col in ["flag_count_match","flag_coordinate_integrity"]:
    df_ship_inventory_reconciliation[col] = df_ship_inventory_reconciliation[col].astype("boolean")
print(f"Image observation count: {len(df_observations):,}")
print(f"Parsed XML ship records (including unassociated): {len(df_ship_geometry_audit):,}")
print(f"Products assessable: {df_ship_inventory_reconciliation.flag_comparison_assessable.sum()} / {len(df_scenes)}")
print(f"Products with matching record counts: {df_ship_inventory_reconciliation.flag_count_match.sum()}")
print(f"Products with exact unique coordinate correspondence: {df_ship_inventory_reconciliation.flag_coordinate_integrity.sum()}")
display(df_ship_inventory_reconciliation.groupby("dataset").agg(products=("scene_id","size"), image_observations=("image_observation_count","sum"), parsed_xml_records=("parsed_xml_records","sum"), assessable=("flag_comparison_assessable","sum"), count_matches=("flag_count_match","sum"), coordinate_matches=("flag_coordinate_integrity","sum")))
display(df_ship_inventory_reconciliation.loc[~df_ship_inventory_reconciliation.flag_coordinate_integrity.fillna(False)])
display(df_coordinate_reconciliation_anomalies.head(20))

# Original notebook cell 21
from opensarship.validation import reference_audit
reference_metrics = dict(xml_files=len(df_xml_inventory), readme_files=len(df_documentation_hashes),
    distinct_readme_hashes=len(df_documentation_hash_summary),
    strict_xml_parses=int(df_xml_parse_audit.parse_status.eq('success').sum()),
    repaired_xml_parses=int(df_xml_parse_audit.parse_status.eq('repaired').sum()),
    unresolved_xml_parses=int(df_xml_parse_audit.parse_status.eq('failed').sum()),
    ship_annotations=len(df_ship_geometry_audit))
df_xml_reference = reference_audit(_run_config, 'xml_audit', reference_metrics)
nxml=len(df_xml_inventory); nreadme=len(df_documentation_hashes); nscene=len(df_scenes)
checks = [
    ('xml_inventory_files', nxml, 2*nscene),
    ('readme_successful_hashes', int(df_documentation_hashes.sha256.notna().sum()), nreadme),
    ('readme_size_matches', int(df_documentation_hashes.flag_size_match.sum()), nreadme),
    ('xml_readable', int(df_xml_parse_audit.parse_status.isin(['success','repaired']).sum()), nxml),
    ('xml_size_matches', int(df_xml_parse_audit.flag_size_match.sum()), nxml),
    ('xml_roles_match_filename_hints', int(df_xml_parse_audit.flag_role_hint_match.sum()), nxml),
    ('xml_associated_with_product', int(df_xml_parse_audit.scene_id.notna().sum()), nxml),
    ('products_with_complete_xml', int(df_scene_xml_coverage.flag_xml_complete.sum()), nscene),
    ('ship_xml_files', len(df_ship_file_schema), nscene),
    ('acquisition_xml_files', len(df_acquisition_file_schema), nscene),
    ('acquisition_product_ids_match', int(df_acquisition_file_schema.flag_product_id_match.sum()), nscene),
    ('acquisition_product_types_match', int(df_acquisition_file_schema.flag_product_type_match.sum()), nscene),
    ('ship_annotation_count', len(df_ship_geometry_audit), len(df_observations)),
    ('products_with_exact_coordinate_correspondence', int(df_ship_inventory_reconciliation.flag_coordinate_integrity.sum()), nscene),
]
df_phase3_readiness = pd.DataFrame(checks, columns=["check","observed","expected_or_review_target"])
df_phase3_readiness["flag_matches_target"] = df_phase3_readiness.observed.eq(df_phase3_readiness.expected_or_review_target)
display(df_phase3_readiness)
print(f"Strict parses: {df_xml_parse_audit.parse_status.eq('success').sum()}")
print(f"Repaired parses: {df_xml_parse_audit.parse_status.eq('repaired').sum()}")
print(f"Unresolved parses: {df_xml_parse_audit.parse_status.eq('failed').sum()}")
print(f"Review items: {(~df_phase3_readiness.flag_matches_target).sum()}")
print("Review repaired XML, schema variations, unit discrepancies and geometry audit even if all targets match.")
print(f"Products not assessable: {(~df_ship_inventory_reconciliation.flag_comparison_assessable).sum()}")
print(f"Files with field repairs requiring review: {df_xml_parse_audit.flag_repair_requires_field_review.sum()}")
print(f"Accepted files with lossy text repairs: {(df_xml_parse_audit.xml_repaired & df_xml_parse_audit.lossy_replacement_count.gt(0)).sum()}")
if not df_phase3_readiness.flag_matches_target.all():
    print("Structural readiness targets remain unmet. Review unresolved XML and reconciliation reports before metadata normalization.")


# Original notebook cell 23
PHASE3_TABLES = {
    "df_xml_reference": df_xml_reference,
    "df_documentation_hashes": df_documentation_hashes,
    "df_documentation_hash_summary": df_documentation_hash_summary,
    "df_xml_inventory": df_xml_inventory,
    "df_xml_parse_audit": df_xml_parse_audit,
    "df_xml_repair_events": df_xml_repair_events,
    "df_xml_unresolved": df_xml_unresolved,
    "df_scene_xml_coverage": df_scene_xml_coverage,
    "df_ship_group_schema": df_ship_group_schema,
    "df_ship_field_schema": df_ship_field_schema,
    "df_ship_file_schema": df_ship_file_schema,
    "df_acquisition_scalar_inventory": df_acquisition_scalar_inventory,
    "df_acquisition_file_schema": df_acquisition_file_schema,
    "df_acquisition_scalar_schema": df_acquisition_scalar_schema,
    "df_acquisition_nested_schema": df_acquisition_nested_schema,
    "df_ship_geometry_audit": df_ship_geometry_audit,
    "df_geometry_summary": df_geometry_summary,
    "df_ship_inventory_reconciliation": df_ship_inventory_reconciliation,
    "df_coordinate_reconciliation_anomalies": df_coordinate_reconciliation_anomalies,
    "df_phase3_readiness": df_phase3_readiness,
}
report_root = PHASE3_OUTPUT_ROOT / "reports"
report_root.mkdir(exist_ok=True)
export_records = []
if _run_config.export_csv:
    for name, frame in PHASE3_TABLES.items():
        path = report_root / f"{name}.csv"
        include_index = name == "df_geometry_summary"
        frame.to_csv(path, index=include_index, encoding="utf-8-sig")
        reloaded = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
        assert len(reloaded) == len(frame), name
        export_records.append(dict(dataframe=name, relative_filepath=path.relative_to(PHASE3_OUTPUT_ROOT).as_posix(),
            rows=len(frame), columns=len(frame.columns), index_exported=include_index, size_bytes=path.stat().st_size,
            sha256=sha256_file(path)))
checkpoint_path = PHASE3_OUTPUT_ROOT / "opensarship_xml_audit.json.gz"
checkpoint = dict(phase=3, checkpoint_version="1.1", created_utc=datetime.now(timezone.utc).isoformat(),
    pandas_version=pd.__version__, phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE), phase2_sha256=sha256_file(PHASE2_CHECKPOINT_FILE),
    configuration=configuration, dataframes=PHASE3_TABLES)
write_checkpoint(checkpoint, checkpoint_path, compression="gzip")
restored = read_checkpoint(checkpoint_path, compression="gzip")
for name, frame in PHASE3_TABLES.items():
    pd.testing.assert_frame_equal(frame, restored["dataframes"][name], check_dtype=True, check_exact=True)
del restored
manifest = dict(phase=3, created_utc=checkpoint["created_utc"], pandas_version=pd.__version__,
    parent_checkpoint=checkpoint["phase2_checkpoint"], parent_sha256=checkpoint["phase2_sha256"],
    checkpoint=checkpoint_path.name, checkpoint_sha256=sha256_file(checkpoint_path),
    checkpoint_size_bytes=checkpoint_path.stat().st_size, exports=export_records,
    readiness=df_phase3_readiness.to_dict(orient="records"),
    repaired_xml_count=int(df_xml_parse_audit.xml_repaired.sum()),
    unresolved_xml_count=len(df_xml_unresolved), repair_event_count=len(df_xml_repair_events),
    field_review_file_count=int(df_xml_parse_audit.flag_repair_requires_field_review.sum()),
    accepted_lossy_replacement_count=int(df_xml_parse_audit.loc[df_xml_parse_audit.xml_repaired,"lossy_replacement_count"].sum()),
    review_required=True, normalization_complete=False, final_associations_complete=False)
with (PHASE3_OUTPUT_ROOT / "export_manifest.json").open("w", encoding="utf-8") as stream:
    json.dump(manifest, stream, indent=2, ensure_ascii=False)
print(f"Validated CSV exports: {len(export_records)}")
print(f"Exact checkpoint matches: {len(PHASE3_TABLES)}")
print(f"Checkpoint size: {checkpoint_path.stat().st_size / 1024**2:.2f} MiB")
print(f"Output: {PHASE3_OUTPUT_ROOT}")
