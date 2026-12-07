"""Migrated research stage: inventory.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_01-02.ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
import os
from pathlib import Path
from collections import Counter

import pandas as pd

from opensarship.runtime import display, log as print, progress, timed_operation

# Original notebook cell 3
CODE_ROOT = _run_config.code_root
DATA_ROOT = _run_config.data_root
DATASET_PATHS = _run_config.dataset_paths
OUTPUT_ROOT = _run_config.output_root
OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

if _run_config.canonical_inventory:
    from opensarship.preparation import load_preparation_manifest
    _canonical_manifest = load_preparation_manifest(CODE_ROOT)

# Original notebook cell 9
def inventory_dataset(dataset_name, root_path):

    root_path = Path(root_path)

    if not root_path.is_dir():
        raise FileNotFoundError(root_path)

    records = []

    def handle_error(error):
        raise error

    if _run_config.canonical_inventory:
        from opensarship.source_inventory import canonical_walk
        entries = canonical_walk(_run_config, dataset_name, manifest=_canonical_manifest)
    else:
        entries = os.walk(root_path, onerror=handle_error, followlinks=False)

    for current_dir, subdirs, filenames in progress(entries, desc=f"Scanning directories in {dataset_name}"):

        current_dir = Path(current_dir)

        subdirs.sort()
        for filename in sorted(filenames):

            filepath = current_dir / filename
            relative_path = filepath.relative_to(root_path)

            parts = relative_path.parts
            parent_parts = relative_path.parent.parts

            record = {
                "dataset": dataset_name,
                "filepath": str(filepath),
                "relative_path": relative_path.as_posix(),
                "filename": filename,
                "file_stem": filepath.stem,
                "extension": filepath.suffix.lower(),
                "parent_folder": filepath.parent.name,
                "relative_parent": relative_path.parent.as_posix(),
                "directory_depth": len(parent_parts),
                "size_bytes": filepath.stat().st_size,
            }

            # Dynamically decompose directory hierarchy
            for level, folder_name in enumerate(
                parent_parts,
                start=1,
            ):
                record[f"level_{level}"] = folder_name

            records.append(record)

    return pd.DataFrame(records)

# Original notebook cell 10
inventory_frames = []

for dataset_name, dataset_path in DATASET_PATHS.items():

    print(f"Scanning: {dataset_name}")

    df_current = inventory_dataset(
        dataset_name,
        dataset_path,
    )

    inventory_frames.append(df_current)

    print(f"Files discovered: {len(df_current):,}")


df_files = pd.concat(
    inventory_frames,
    ignore_index=True,
)

df_files["size_mb"] = (
    df_files["size_bytes"] / 1024**2
)

print(f"\nTotal files discovered: {len(df_files):,}")

display(df_files.head(10))

# Original notebook cell 12
df_dataset_summary = (
    df_files.groupby("dataset")
    .agg(
        total_files=("filepath", "count"),
        total_directories=("relative_parent", "nunique"),
        total_bytes=("size_bytes", "sum"),
        min_depth=("directory_depth", "min"),
        max_depth=("directory_depth", "max"),
        unique_extensions=("extension", "nunique"),
    )
)

df_dataset_summary["total_gib"] = (
    df_dataset_summary["total_bytes"] / 1024**3
).round(3)

display(df_dataset_summary)

# Original notebook cell 13
df_extension_summary = pd.crosstab(
    df_files["extension"],
    df_files["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_extension_summary)

# Original notebook cell 14
df_depth_summary = pd.crosstab(
    df_files["directory_depth"],
    df_files["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_depth_summary)

# Original notebook cell 15
level_columns = [
    column
    for column in df_files.columns
    if column.startswith("level_")
]

level_columns = sorted(
    level_columns,
    key=lambda column: int(column.split("_")[1]),
)

for dataset_name in DATASET_PATHS:

    print(f"\nDataset: {dataset_name}")

    subset = df_files[
        df_files["dataset"] == dataset_name
    ]

    for column in level_columns:

        counts = subset[column].value_counts()

        if counts.empty:
            continue

        print(f"\n{column}")
        print(f"Unique directory names: {len(counts):,}")

        display(counts.head(10).to_frame("file_count"))

# Original notebook cell 16
df_parent_summary = pd.crosstab(
    df_files["parent_folder"],
    df_files["dataset"],
)

df_parent_summary["TOTAL"] = (
    df_parent_summary.sum(axis=1)
)

df_parent_summary = df_parent_summary.sort_values(
    "TOTAL",
    ascending=False,
)

display(df_parent_summary.head(40))

# Original notebook cell 18
METADATA_EXTENSIONS = {
    ".xml",
    ".json",
    ".csv",
    ".txt",
    ".pdf",
    ".xlsx",
    ".xls",
    ".mat",
    ".md",
    ".yaml",
    ".yml",
}

df_metadata_files = df_files[
    df_files["extension"].isin(METADATA_EXTENSIONS)
].copy()

print(f"Metadata files: {len(df_metadata_files):,}")

display(
    pd.crosstab(
        df_metadata_files["extension"],
        df_metadata_files["dataset"],
        margins=True,
    )
)

# Original notebook cell 19
df_metadata_summary = pd.crosstab(
    df_metadata_files["filename"].str.lower(),
    df_metadata_files["dataset"],
)

df_metadata_summary["TOTAL"] = (
    df_metadata_summary.sum(axis=1)
)

df_metadata_summary = df_metadata_summary.sort_values(
    "TOTAL",
    ascending=False,
)

display(df_metadata_summary.head(50))

# Original notebook cell 20
df_ship_xml = df_files[
    df_files["filename"].str.lower() == "ship.xml"
].copy()

print(f"Ship.xml files discovered: {len(df_ship_xml):,}")

display(
    df_ship_xml.groupby("dataset")
    .size()
    .to_frame("ship_xml_count")
)

display(
    df_ship_xml[
        [
            "dataset",
            "relative_path",
            "size_mb",
        ]
    ].head(15)
)

# Original notebook cell 21
df_documentation = df_metadata_files[
    (df_metadata_files["extension"] == ".pdf")
    |
    (
        df_metadata_files["filename"]
        .str.lower()
        .str.contains("readme")
    )
].copy()

display(
    df_documentation[
        [
            "dataset",
            "filename",
            "relative_path",
            "size_mb",
        ]
    ].head(30)
)

# Original notebook cell 23
IMAGE_EXTENSIONS = {
    ".tif",
    ".tiff",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
}

df_image_files = df_files[
    df_files["extension"].isin(IMAGE_EXTENSIONS)
].copy()


for dataset_name in DATASET_PATHS:

    print(f"\nDataset: {dataset_name}")

    subset = df_image_files[
        df_image_files["dataset"] == dataset_name
    ]

    folder_counts = subset["parent_folder"].value_counts()

    for folder_name in folder_counts.head(10).index:

        folder_subset = subset[
            subset["parent_folder"] == folder_name
        ]

        print(f"\nFolder: {folder_name}")
        print(f"Image count: {len(folder_subset):,}")


# Original notebook cell 25
outputs = {
    "filesystem_inventory.csv": df_files,
    "dataset_summary.csv": df_dataset_summary,
    "extension_summary.csv": df_extension_summary,
    "depth_summary.csv": df_depth_summary,
    "parent_folder_summary.csv": df_parent_summary,
    "metadata_inventory.csv": df_metadata_files,
    "metadata_summary.csv": df_metadata_summary,
    "ship_xml_inventory.csv": df_ship_xml,
    "documentation_inventory.csv": df_documentation,
}

if _run_config.export_csv:
    for filename, dataframe in outputs.items():

        output_path = OUTPUT_ROOT / filename

        dataframe.to_csv(
            output_path,
            index=filename in {
                "dataset_summary.csv",
                "extension_summary.csv",
                "depth_summary.csv",
                "parent_folder_summary.csv",
                "metadata_summary.csv",
            },
            encoding="utf-8-sig",
        )

        print(f"Saved: {output_path.name}")

    # Original notebook cell 26
    compact_columns = [
        "dataset",
        "relative_path",
        "size_bytes",
    ]

    df_files_compact = df_files[compact_columns].copy()

    compact_filepath = OUTPUT_ROOT / "filesystem_inventory_compact.csv"

    df_files_compact.to_csv(
        compact_filepath,
        index=False,
        encoding="utf-8-sig",
    )

    print(f"Records: {len(df_files_compact):,}")
    print(f"Columns: {len(df_files_compact.columns)}")
    print(f"File size: {compact_filepath.stat().st_size / 1024**2:.2f} MiB")
    print(f"Saved: {compact_filepath}")

    # Original notebook cell 27
    compressed_filepath = (
        OUTPUT_ROOT / "filesystem_inventory_compact.csv.gz"
    )

    df_files_compact.to_csv(
        compressed_filepath,
        index=False,
        encoding="utf-8",
        compression="gzip",
    )

    print(
        f"Compressed file size: "
        f"{compressed_filepath.stat().st_size / 1024**2:.2f} MiB"
    )

# Original notebook cell 30
import re

# Acquisition-centric dataset partitions
SCENE_DATASETS = [
    "OpenSARShip-1",
    "OpenSARShip-2",
]

from opensarship.products import parse_sentinel1_product

# Original notebook cell 34
# Select acquisition-centric dataset files
df_scene_files = df_files[
    df_files["dataset"].isin(SCENE_DATASETS) & df_files["directory_depth"].gt(0)
].copy()

# Extract unique product directories
df_scene_directories = (
    df_scene_files
    .groupby(["dataset", "level_1"])
    .agg(
        file_count=("filepath", "count"),
        total_bytes=("size_bytes", "sum"),
    )
    .reset_index()
    .rename(
        columns={
            "level_1": "scene_directory_name"
        }
    )
)

# Parse each unique product directory
scene_records = []

for row in df_scene_directories.itertuples(index=False):

    record = parse_sentinel1_product(
        row.scene_directory_name
    )

    record["dataset"] = row.dataset

    record["scene_directory_path"] = str(
        DATASET_PATHS[row.dataset]
        / row.scene_directory_name
    )

    record["file_count"] = row.file_count
    record["total_bytes"] = row.total_bytes
    record["total_mib"] = row.total_bytes / 1024**2

    scene_records.append(record)

# Construct product-level DataFrame
df_scenes = pd.DataFrame(scene_records)

# Reorder important columns
primary_columns = [
    "dataset",
    "scene_id",
    "scene_directory_name",
    "scene_directory_path",
    "scene_parse_success",
    "scene_name_normalized",
    "satellite",
    "acquisition_mode",
    "product_type",
    "product_code",
    "polarization_code",
    "expected_polarizations",
    "expected_polarization_count",
    "acquisition_start_utc",
    "acquisition_stop_utc",
    "acquisition_duration_sec",
    "absolute_orbit",
    "data_take_id",
    "product_uid",
    "file_count",
    "total_bytes",
    "total_mib",
]

remaining_columns = [
    column
    for column in df_scenes.columns
    if column not in primary_columns
]

df_scenes = df_scenes[
    primary_columns + remaining_columns
]

df_scenes = (
    df_scenes
    .sort_values(["dataset", "scene_id"])
    .reset_index(drop=True)
)

print(f"Total scene directories: {len(df_scenes):,}")

print(
    "Successfully parsed: "
    f"{df_scenes['scene_parse_success'].sum():,}"
)

print(
    "Failed parsing: "
    f"{(~df_scenes['scene_parse_success']).sum():,}"
)

print(
    "Unique scene identifiers: "
    f"{df_scenes['scene_id'].nunique():,}"
)

print(
    "Normalized directory names: "
    f"{df_scenes['scene_name_normalized'].sum():,}"
)

print(f"DataFrame shape: {df_scenes.shape}")

display(df_scenes.head(5))

# Original notebook cell 35
# Product distribution by dataset and polarization
df_scene_summary = pd.crosstab(
    [
        df_scenes["product_type"],
        df_scenes["polarization_code"],
    ],
    df_scenes["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_scene_summary)

# Report unsuccessful product parsing
df_scene_parse_failures = df_scenes[
    ~df_scenes["scene_parse_success"]
].copy()

# Report normalized directory names
df_scene_normalized = df_scenes[
    df_scenes["scene_name_normalized"]
].copy()

# Report duplicate normalized product identifiers
df_scene_duplicates = df_scenes[
    df_scenes.duplicated(
        subset=["scene_id"],
        keep=False,
    )
].copy()

print(
    f"Parse failures: {len(df_scene_parse_failures)}"
)

print(
    f"Normalized directory names: {len(df_scene_normalized)}"
)

print(
    f"Duplicate scene IDs: {len(df_scene_duplicates)}"
)

display(
    df_scene_normalized[
        [
            "dataset",
            "scene_directory_name",
            "scene_id",
        ]
    ]
)

# Original notebook cell 37
# Recognized acquisition-centric image representations
IMAGE_REPRESENTATIONS = {
    "patch": "Patch",
    "patch_cal": "Patch_Cal",
    "patch_rgb": "Patch_RGB",
    "patch_uint8": "Patch_Uint8",
}

from opensarship.filenames import ACQUISITION_IMAGE_PATTERN, UINT8_FILENAME_PATTERN, FORMATTED_LABELS

# Original notebook cell 38
# Select acquisition-centric image files
df_images = df_image_files.loc[
    df_image_files["dataset"].isin(SCENE_DATASETS)
].copy()

# Identify image representation
df_images["image_representation"] = (
    df_images["parent_folder"]
    .str.casefold()
    .map(IMAGE_REPRESENTATIONS)
)

# Preserve the original scene directory name
df_images = df_images.rename(
    columns={
        "level_1": "scene_directory_name",
    }
)

# Select relevant scene-level attributes
scene_merge_columns = [
    "dataset",
    "scene_directory_name",
    "scene_id",
    "scene_parse_success",
    "product_type",
    "polarization_code",
    "expected_polarizations",
    "expected_polarization_count",
]

# Associate images with their Sentinel-1 products
df_images = df_images.merge(
    df_scenes[scene_merge_columns],
    on=[
        "dataset",
        "scene_directory_name",
    ],
    how="left",
    validate="many_to_one",
    indicator="scene_join_status",
)

# Decompose image filename stems
parsed_filenames = df_images["file_stem"].str.extract(
    ACQUISITION_IMAGE_PATTERN
)

# Append decomposed filename attributes
df_images = df_images.join(parsed_filenames)
# Preserve the literal on-disk label and reverse only exact formatting aliases.
df_images["filename_ship_type_raw"] = df_images["filename_ship_type"]
df_images["filename_ship_type"] = df_images["filename_ship_type"].replace(FORMATTED_LABELS)

# Parsing status
df_images["filename_parse_success"] = (
    parsed_filenames["center_x"].notna()
)

df_images["filename_has_visual_prefix"] = (
    parsed_filenames["visual_prefix"].notna()
)

# Convert pixel coordinates to nullable integers
for column in ["center_x", "center_y"]:

    df_images[column] = pd.to_numeric(
        df_images[column],
        errors="coerce",
    ).astype("Int64")

print(f"Acquisition-centric images: {len(df_images):,}")

print(
    "Successfully parsed filenames: "
    f"{df_images['filename_parse_success'].sum():,}"
)

print(f"DataFrame shape: {df_images.shape}")

# Original notebook cell 39
# Preserve raw filename_polarization and create
# a separate normalized polarization attribute
df_images["polarization"] = (
    df_images["filename_polarization"]
    .str.upper()
    .astype("string")
)

# Record provenance of polarization information
df_images["polarization_source"] = pd.Series(
    "unknown",
    index=df_images.index,
    dtype="string",
)

# Numerical image representations
is_numeric = df_images["image_representation"].isin(
    ["Patch", "Patch_Cal"]
)

# Visualization image representations
is_visual = df_images["image_representation"].isin(
    ["Patch_RGB", "Patch_Uint8"]
)

# Explicit polarization in filename
has_explicit_polarization = (
    df_images["polarization"].notna()
)

# Numerical products without filename polarization
df_images.loc[
    is_numeric & ~has_explicit_polarization,
    "polarization_source",
] = "not_encoded"

# Explicit polarization suffix
df_images.loc[
    has_explicit_polarization,
    "polarization_source",
] = "filename"

# Infer missing visualization polarization only when
# the parent Sentinel-1 product has one polarization
infer_polarization = (
    is_visual
    & ~has_explicit_polarization
    & df_images["filename_parse_success"]
    & df_images["expected_polarization_count"].eq(1)
)

df_images.loc[
    infer_polarization,
    "polarization",
] = df_images.loc[
    infer_polarization,
    "expected_polarizations",
].map(lambda polarizations: polarizations[0])

df_images.loc[
    infer_polarization,
    "polarization_source",
] = "scene_id_inferred"

display(
    df_images["polarization_source"]
    .value_counts()
    .to_frame("image_count")
)

# Original notebook cell 41
# Polarization suffix conflicts with scene configuration
df_images["flag_polarization_conflict"] = [
    (
        isinstance(expected, tuple)
        and pd.notna(polarization)
        and polarization not in expected
    )
    for polarization, expected in zip(
        df_images["polarization"],
        df_images["expected_polarizations"],
    )
]

# Visualization image has unresolved polarization
df_images["flag_unresolved_visual_polarization"] = (
    is_visual
    & df_images["polarization"].isna()
)

# Visual_ prefix should correspond to Patch_Uint8
df_images["flag_unexpected_visual_prefix"] = (
    df_images["filename_parse_success"]
    & df_images["image_representation"].notna()
    & df_images["filename_has_visual_prefix"].ne(
        df_images["image_representation"].eq("Patch_Uint8")
    )
)

# Numerical image unexpectedly contains a
# polarization-specific filename suffix
df_images["flag_unexpected_numeric_suffix"] = (
    is_numeric
    & has_explicit_polarization
)

# Additional structural validation
df_images["flag_filename_parse_failure"] = (
    ~df_images["filename_parse_success"]
)

df_images["flag_scene_association_failure"] = (
    df_images["scene_join_status"].ne("both")
    | df_images["scene_parse_success"].ne(True)
)

df_images["flag_unknown_image_representation"] = (
    df_images["image_representation"].isna()
)

df_images["flag_duplicate_filepath"] = (
    df_images.duplicated(
        subset=["dataset", "relative_path"],
        keep=False,
    )
)

# Original notebook cell 42
validation_columns = [
    "flag_filename_parse_failure",
    "flag_scene_association_failure",
    "flag_unknown_image_representation",
    "flag_polarization_conflict",
    "flag_unresolved_visual_polarization",
    "flag_unexpected_visual_prefix",
    "flag_unexpected_numeric_suffix",
    "flag_duplicate_filepath",
]

df_image_validation = pd.DataFrame({
    "flag": validation_columns,
    "flagged_count": [
        df_images[column].sum()
        for column in validation_columns
    ],
})

df_image_validation["flagged_percentage"] = (
    100
    * df_image_validation["flagged_count"]
    / len(df_images)
)

display(df_image_validation)

# Collect image records requiring investigation
df_image_anomalies = df_images.loc[
    df_images[validation_columns].any(axis=1)
].copy()

print(f"Total images: {len(df_images):,}")

print(
    f"Successful filename parses: "
    f"{df_images['filename_parse_success'].sum():,}"
)

print(
    f"Images with validation anomalies: "
    f"{len(df_image_anomalies):,}"
)

display(df_image_anomalies.head(20))

# Original notebook cell 43
df_image_representation_summary = pd.crosstab(
    df_images["image_representation"],
    df_images["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_image_representation_summary)

# Original notebook cell 44
df_image_polarization_summary = pd.crosstab(
    [
        df_images["dataset"],
        df_images["image_representation"],
    ],
    df_images["polarization"].fillna("NOT_ENCODED"),
    margins=True,
    margins_name="TOTAL",
)

display(df_image_polarization_summary)

# Original notebook cell 45
df_filename_class_summary = pd.crosstab(
    df_images["filename_ship_type"],
    df_images["dataset"],
    margins=True,
    margins_name="TOTAL",
).sort_values(
    "TOTAL",
    ascending=False,
)

print(
    "Distinct filename classification strings: "
    f"{df_images['filename_ship_type'].nunique()}"
)

display(df_filename_class_summary)

# Original notebook cell 46
image_preview_columns = [
    "dataset",
    "product_type",
    "polarization_code",
    "image_representation",
    "filename",
    "filename_ship_type",
    "center_x",
    "center_y",
    "filename_polarization",
    "polarization",
    "polarization_source",
    "filename_parse_success",
]

print(f"df_images shape: {df_images.shape}")

display(
    df_images[image_preview_columns].head(20)
)

# Original notebook cell 48
UINT8_DATASET = "OpenSARShip-uint8"

VALID_POLARIZATIONS = {
    "VV",
    "VH",
    "HH",
    "HV",
}

UINT8_INTEGER_COLUMNS = [
    "filename_int_1",
    "filename_int_2",
    "filename_int_3",
    "filename_int_4",
]

# Original notebook cell 49
# Select standalone uint8 image files
df_uint8 = df_image_files.loc[
    df_image_files["dataset"].eq(UINT8_DATASET)
].copy().reset_index(drop=True)

# Classification comes from the parent directory
# Reverse only the known setup directory spelling changes; not a taxonomy change.
UINT8_DIRECTORY_SOURCE_LABELS = {'Dredging_Or_Underwater_Ops': 'Dredging or underwater ops', 'High_Speed_Craft': 'High speed craft', 'Law_Enforcement': 'Law Enforcement', 'Pilot_Vessel': 'Pilot Vessel', 'Pleasure_Craft': 'Pleasure Craft', 'Port_Tender': 'Port Tender', 'Search_And_Rescue_Vessel': 'Search and Rescue vessel', 'Wing_In_Ground': 'Wing in ground'}
df_uint8["filename_ship_type"] = (
    df_uint8["parent_folder"].replace(UINT8_DIRECTORY_SOURCE_LABELS)
)

# Decompose filename attributes
parsed_uint8 = df_uint8["file_stem"].str.extract(
    UINT8_FILENAME_PATTERN
)

df_uint8 = df_uint8.join(parsed_uint8)

# Structural parsing status
df_uint8["filename_parse_success"] = (
    parsed_uint8.notna().all(axis=1)
)

# Preserve raw strings and generate integer attributes
for column in UINT8_INTEGER_COLUMNS:

    df_uint8[column] = pd.to_numeric(
        df_uint8[f"{column}_raw"],
        errors="coerce",
    ).astype("Int64")

# Preserve the source representation
df_uint8["image_representation"] = (
    "Standalone_Uint8"
)

# Semantic meaning has not yet been verified
df_uint8["filename_semantics_verified"] = False

print(f"Standalone uint8 images: {len(df_uint8):,}")

print(
    "Successfully parsed filenames: "
    f"{df_uint8['filename_parse_success'].sum():,}"
)

print(
    "Failed filename parsing: "
    f"{(~df_uint8['filename_parse_success']).sum():,}"
)

print(f"DataFrame shape: {df_uint8.shape}")

# Original notebook cell 50
# Normalize suffix capitalization without modifying raw values
suffix_normalized = (
    df_uint8["filename_suffix"]
    .str.upper()
    .astype("string")
)

# Identify explicit polarization suffixes
has_explicit_polarization = (
    suffix_normalized.isin(VALID_POLARIZATIONS)
)

df_uint8["polarization"] = suffix_normalized.where(
    has_explicit_polarization,
    pd.NA,
)

# Preserve polarization provenance
df_uint8["polarization_source"] = pd.Series(
    "unknown",
    index=df_uint8.index,
    dtype="string",
)

df_uint8.loc[
    has_explicit_polarization,
    "polarization_source",
] = "filename"

# Extract numeric values from suffixes such as y8125
df_uint8["filename_suffix_integer"] = pd.to_numeric(
    df_uint8["filename_suffix"].str.extract(
        r"^y(\d+)$",
        flags=re.IGNORECASE,
        expand=False,
    ),
    errors="coerce",
).astype("Int64")

has_numeric_suffix = (
    df_uint8["filename_suffix_integer"].notna()
)

# Determine whether the suffix repeats integer 2
df_uint8["flag_suffix_repeats_int_2"] = (
    has_numeric_suffix
    & df_uint8["filename_suffix_integer"].eq(
        df_uint8["filename_int_2"]
    )
).fillna(False)

# Categorize suffix conventions
df_uint8["filename_suffix_kind"] = pd.Series(
    "unrecognized",
    index=df_uint8.index,
    dtype="string",
)

df_uint8.loc[
    has_explicit_polarization,
    "filename_suffix_kind",
] = "explicit_polarization"

df_uint8.loc[
    has_numeric_suffix,
    "filename_suffix_kind",
] = "numeric_y_suffix"

# Display suffix convention distribution
display(
    df_uint8["filename_suffix_kind"]
    .value_counts()
    .to_frame("image_count")
)

# Display resolved polarization distribution
display(
    df_uint8["polarization"]
    .fillna("UNKNOWN")
    .value_counts()
    .to_frame("image_count")
)

# Original notebook cell 52
# Structural validation flags
df_uint8["flag_filename_parse_failure"] = (
    ~df_uint8["filename_parse_success"]
)

df_uint8["flag_duplicate_filepath"] = (
    df_uint8.duplicated(
        subset=["dataset", "relative_path"],
        keep=False,
    )
)

df_uint8["flag_unrecognized_suffix"] = (
    df_uint8["filename_suffix_kind"].eq("unrecognized")
)

df_uint8["flag_numeric_suffix_mismatch"] = (
    has_numeric_suffix
    & ~df_uint8["flag_suffix_repeats_int_2"]
)

# Unresolved semantic attributes
df_uint8["flag_unknown_polarization"] = (
    df_uint8["polarization"].isna()
)

# Zero-valued integer attributes
for column in UINT8_INTEGER_COLUMNS:

    df_uint8[f"flag_zero_{column}"] = (
        df_uint8[column].eq(0).fillna(False)
    )

df_uint8["flag_zero_filename_attribute"] = (
    df_uint8[UINT8_INTEGER_COLUMNS]
    .eq(0)
    .fillna(False)
    .any(axis=1)
)

# Summarize validation flags
uint8_validation_columns = [
    "flag_filename_parse_failure",
    "flag_duplicate_filepath",
    "flag_unrecognized_suffix",
    "flag_numeric_suffix_mismatch",
    "flag_unknown_polarization",
    "flag_zero_filename_int_1",
    "flag_zero_filename_int_2",
    "flag_zero_filename_int_3",
    "flag_zero_filename_int_4",
    "flag_zero_filename_attribute",
]

df_uint8_validation = pd.DataFrame({
    "flag": uint8_validation_columns,
    "flagged_count": [
        df_uint8[column].sum()
        for column in uint8_validation_columns
    ],
})

df_uint8_validation["flagged_percentage"] = (
    100
    * df_uint8_validation["flagged_count"]
    / len(df_uint8)
)

display(df_uint8_validation)

# Original notebook cell 53
df_uint8_integer_summary = (
    df_uint8[UINT8_INTEGER_COLUMNS]
    .describe()
    .transpose()
)

df_uint8_integer_summary["zero_count"] = (
    df_uint8[UINT8_INTEGER_COLUMNS]
    .eq(0)
    .sum()
)

df_uint8_integer_summary["unique_count"] = (
    df_uint8[UINT8_INTEGER_COLUMNS]
    .nunique()
)

display(df_uint8_integer_summary.round(2))

# Investigate zero-value combinations
df_uint8_zero_summary = pd.crosstab(
    df_uint8["flag_zero_filename_int_3"],
    df_uint8["flag_zero_filename_int_4"],
    margins=True,
    margins_name="TOTAL",
)

display(df_uint8_zero_summary)

# Original notebook cell 54
df_uint8_numeric_suffix = df_uint8.loc[
    has_numeric_suffix
].copy()

print(
    "Images with numeric Y suffix: "
    f"{len(df_uint8_numeric_suffix):,}"
)

print(
    "Suffix repeats integer 2: "
    f"{df_uint8_numeric_suffix['flag_suffix_repeats_int_2'].sum():,}"
)

print(
    "Numeric suffix mismatches: "
    f"{df_uint8_numeric_suffix['flag_numeric_suffix_mismatch'].sum():,}"
)

display(
    df_uint8_numeric_suffix[
        [
            "filename_ship_type",
            "filename",
            "filename_int_2",
            "filename_suffix",
            "filename_suffix_integer",
            "flag_suffix_repeats_int_2",
            "polarization",
        ]
    ].head(15)
)

# Original notebook cell 55
UINT8_GROUP_COLUMNS = [
    "filename_ship_type",
    *UINT8_INTEGER_COLUMNS,
]

# Only successfully parsed records participate in grouping
df_uint8_filename_groups = (
    df_uint8.loc[df_uint8["filename_parse_success"]]
    .groupby(
        UINT8_GROUP_COLUMNS,
        dropna=False,
    )
    .agg(
        image_count=("filename", "size"),

        polarizations=(
            "polarization",
            lambda values: tuple(
                sorted(values.dropna().unique())
            ),
        ),

        unknown_polarization_count=(
            "polarization",
            lambda values: values.isna().sum(),
        ),

        numeric_suffix_count=(
            "filename_suffix_kind",
            lambda values: values.eq(
                "numeric_y_suffix"
            ).sum(),
        ),

        filepaths=("filepath", list),
    )
    .reset_index()
)

# Classify candidate filename groups
def classify_uint8_filename_group(row):

    if (
        row.image_count == 2
        and row.polarizations == ("VH", "VV")
    ):
        return "Dual_VV_VH"

    if (
        row.image_count == 2
        and row.polarizations == ("HH", "HV")
    ):
        return "Dual_HH_HV"

    if (
        row.image_count == 1
        and row.unknown_polarization_count == 1
        and row.numeric_suffix_count == 1
    ):
        return "Single_Unknown"

    if row.image_count == 1 and row.polarizations == ("VV",):
        return "Single_VV"
    if row.image_count == 1 and row.polarizations == ("HH",):
        return "Single_HH"
    return "Unexpected_Group"


df_uint8_filename_groups["group_configuration"] = [
    classify_uint8_filename_group(row)
    for row in df_uint8_filename_groups.itertuples(
        index=False
    )
]

# Summarize filename groups
df_uint8_group_summary = (
    df_uint8_filename_groups
    .groupby("group_configuration")
    .agg(
        candidate_groups=("image_count", "size"),
        total_images=("image_count", "sum"),
    )
    .sort_values(
        "candidate_groups",
        ascending=False,
    )
)

print(
    "Candidate standalone filename groups: "
    f"{len(df_uint8_filename_groups):,}"
)

display(df_uint8_group_summary)

display(
    df_uint8_filename_groups["image_count"]
    .value_counts()
    .sort_index()
    .to_frame("group_count")
)

# Original notebook cell 56
# Physical image counts by classification
df_uint8_class_summary = (
    df_uint8.groupby("filename_ship_type")
    .agg(
        image_count=("filename", "size"),
    )
)

# Candidate observation counts by classification
df_uint8_class_summary["candidate_groups"] = (
    df_uint8_filename_groups
    .groupby("filename_ship_type")
    .size()
)

df_uint8_class_summary["image_percentage"] = (
    100
    * df_uint8_class_summary["image_count"]
    / len(df_uint8)
)

df_uint8_class_summary["group_percentage"] = (
    100
    * df_uint8_class_summary["candidate_groups"]
    / len(df_uint8_filename_groups)
)

df_uint8_class_summary = (
    df_uint8_class_summary
    .sort_values("image_count", ascending=False)
)

display(df_uint8_class_summary.round(3))

# Original notebook cell 57
uint8_preview_columns = [
    "dataset",
    "filename",
    "filename_ship_type",
    "filename_int_1",
    "filename_int_2",
    "filename_int_3",
    "filename_int_4",
    "filename_suffix",
    "filename_suffix_integer",
    "filename_suffix_kind",
    "polarization",
    "polarization_source",
    "filename_parse_success",
    "filename_semantics_verified",
]

print(f"df_uint8 shape: {df_uint8.shape}")

display(
    df_uint8[uint8_preview_columns].head(20)
)

# Original notebook cell 59
# Columns defining an acquisition-centric observation
OBSERVATION_KEY_COLUMNS = [
    "scene_id",
    "center_x",
    "center_y",
]

# Determine which image records can receive an observation ID
valid_observation_mask = (
    df_images["filename_parse_success"]
    & df_images["scene_parse_success"].eq(True)
    & df_images["scene_id"].notna()
    & df_images["center_x"].notna()
    & df_images["center_y"].notna()
)

# Initialize observation identifiers
df_images["observation_id"] = pd.Series(
    pd.NA,
    index=df_images.index,
    dtype="string",
)

# Construct observation identifiers
df_images.loc[
    valid_observation_mask,
    "observation_id",
] = (
    df_images.loc[valid_observation_mask, "scene_id"]
    .astype("string")
    + "_x"
    + df_images.loc[valid_observation_mask, "center_x"]
    .astype("string")
    + "_y"
    + df_images.loc[valid_observation_mask, "center_y"]
    .astype("string")
)

print(f"Total images: {len(df_images):,}")

print(
    "Images assigned observation IDs: "
    f"{df_images['observation_id'].notna().sum():,}"
)

print(
    "Images without observation IDs: "
    f"{df_images['observation_id'].isna().sum():,}"
)

print(
    "Unique observation IDs: "
    f"{df_images['observation_id'].nunique():,}"
)

# Original notebook cell 60
def unique_sorted_tuple(values):
    """Return unique non-null values as a sorted tuple."""

    return tuple(sorted(values.dropna().unique()))


df_observations = (
    df_images.loc[df_images["observation_id"].notna()]
    .groupby(
        [
            "observation_id",
            "dataset",
            "scene_id",
            "center_x",
            "center_y",
        ],
        dropna=False,
    )
    .agg(
        product_type=("product_type", "first"),

        polarization_code=("polarization_code", "first"),

        expected_polarizations=(
            "expected_polarizations", "first"
        ),

        expected_polarization_count=(
            "expected_polarization_count", "first"
        ),

        image_count=("filename", "size"),

        filename_ship_types=(
            "filename_ship_type", unique_sorted_tuple
        ),

        filename_ship_type_count=(
            "filename_ship_type", "nunique"
        ),

        image_representations=(
            "image_representation", unique_sorted_tuple
        ),

        image_filepaths=("filepath", list),

        total_bytes=("size_bytes", "sum"),
    )
    .reset_index()
)

# Flag inconsistent filename classifications
df_observations["flag_filename_class_variation"] = (
    df_observations["filename_ship_type_count"].gt(1)
)

# Validate observation identifier uniqueness
assert df_observations["observation_id"].is_unique

# Validate conservation of associated image records
assert (
    df_observations["image_count"].sum()
    == valid_observation_mask.sum()
)

print(
    f"Product-specific observations: "
    f"{len(df_observations):,}"
)

print(
    "Associated image files: "
    f"{df_observations['image_count'].sum():,}"
)

print(
    "Observations with filename class variation: "
    f"{df_observations['flag_filename_class_variation'].sum():,}"
)

display(df_observations.head())

# Original notebook cell 61
# Extract classification labels from original SAR patches
df_patch_labels = (
    df_images.loc[
        df_images["image_representation"].eq("Patch")
        & df_images["observation_id"].notna()
    ]
    .groupby("observation_id")
    .agg(
        patch_file_count=("filename", "size"),

        patch_filename_ship_types=(
            "filename_ship_type",
            unique_sorted_tuple,
        ),
    )
    .reset_index()
)

# Use a reference class only when unambiguous
df_patch_labels["patch_filename_ship_type"] = (
    df_patch_labels["patch_filename_ship_types"]
    .map(
        lambda labels:
        labels[0] if len(labels) == 1 else pd.NA
    )
)

# Associate Patch classification information
df_observations = df_observations.merge(
    df_patch_labels,
    on="observation_id",
    how="left",
    validate="one_to_one",
)

print(
    "Observations with exactly one original Patch file: "
    f"{df_observations['patch_file_count'].eq(1).sum():,}"
)

print(
    "Observations with an unambiguous Patch class: "
    f"{df_observations['patch_filename_ship_type'].notna().sum():,}"
)

# Original notebook cell 62
df_observation_summary = pd.crosstab(
    [
        df_observations["product_type"],
        df_observations["polarization_code"],
    ],
    df_observations["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_observation_summary)

df_observation_file_count_summary = pd.crosstab(
    df_observations["image_count"],
    df_observations["dataset"],
    margins=True,
    margins_name="TOTAL",
)

display(df_observation_file_count_summary)

# Raw classification variation
df_observation_class_variation = (
    df_observations.loc[
        df_observations["flag_filename_class_variation"]
    ]
    .groupby("filename_ship_types")
    .size()
    .to_frame("observation_count")
    .sort_values(
        "observation_count",
        ascending=False,
    )
)

display(df_observation_class_variation)

# Original notebook cell 64
df_uint8_filename_groups["standalone_group_id"] = (
    "uint8|"
    + df_uint8_filename_groups[UINT8_GROUP_COLUMNS]
    .astype(str)
    .agg("|".join, axis=1)
)

assert (
    df_uint8_filename_groups["standalone_group_id"]
    .is_unique
)

# Associate every JPEG with its standalone group
df_uint8 = (
    df_uint8.drop(
        columns=["standalone_group_id"],
        errors="ignore",
    )
    .merge(
        df_uint8_filename_groups[
            UINT8_GROUP_COLUMNS
            + ["standalone_group_id"]
        ],
        on=UINT8_GROUP_COLUMNS,
        how="left",
        validate="many_to_one",
    )
)

print(
    "Standalone filename groups: "
    f"{df_uint8['standalone_group_id'].nunique():,}"
)

print(
    "JPEGs assigned standalone group IDs: "
    f"{df_uint8['standalone_group_id'].notna().sum():,}"
)

# Original notebook cell 65
# Count acquisition-centric observations sharing coordinates
df_coordinate_counts = (
    df_observations
    .groupby(["center_x", "center_y"])
    .size()
    .reset_index(
        name="coordinate_candidate_count"
    )
)

# Identify coordinates shared by multiple observations
df_coordinate_collisions = df_coordinate_counts.loc[
    df_coordinate_counts["coordinate_candidate_count"].gt(1)
].copy()

# Standalone groups sharing the same first two integers
df_uint8_coordinate_collisions = (
    df_uint8_filename_groups.loc[
        df_uint8_filename_groups.duplicated(
            subset=[
                "filename_int_1",
                "filename_int_2",
            ],
            keep=False,
        )
    ].copy()
)

print(
    "Unique acquisition-centric coordinate pairs: "
    f"{len(df_coordinate_counts):,}"
)

print(
    "Acquisition-centric coordinate collisions: "
    f"{len(df_coordinate_collisions):,}"
)

print(
    "Standalone groups sharing integer pairs 1 and 2: "
    f"{len(df_uint8_coordinate_collisions):,}"
)

display(df_coordinate_collisions.head(20))

# Original notebook cell 66
# Source observation coordinates and reference attributes
source_columns = [
    "observation_id",
    "dataset",
    "scene_id",
    "center_x",
    "center_y",
    "product_type",
    "polarization_code",
    "expected_polarizations",
    "patch_filename_ship_type",
]

df_source_lookup = (
    df_observations[source_columns]
    .merge(
        df_coordinate_counts,
        on=["center_x", "center_y"],
        how="left",
        validate="many_to_one",
    )
)

# Only unambiguous coordinate pairs can supply a candidate ID
df_source_lookup = df_source_lookup.loc[
    df_source_lookup["coordinate_candidate_count"].eq(1)
].copy()

df_source_lookup = df_source_lookup.drop(
    columns=["coordinate_candidate_count"]
)

# Rename source attributes to distinguish candidate matches
df_source_lookup = df_source_lookup.rename(
    columns={
        "observation_id": "candidate_observation_id",
        "dataset": "candidate_source_dataset",
        "scene_id": "candidate_scene_id",
        "product_type": "candidate_product_type",
        "polarization_code": "candidate_polarization_code",
        "expected_polarizations": "candidate_polarizations",
        "patch_filename_ship_type": "candidate_source_class",
    }
)

# First determine the number of candidates per coordinate pair
df_uint8_associations = df_uint8_filename_groups.merge(
    df_coordinate_counts,
    left_on=[
        "filename_int_1",
        "filename_int_2",
    ],
    right_on=[
        "center_x",
        "center_y",
    ],
    how="left",
    validate="many_to_one",
)

df_uint8_associations["coordinate_candidate_count"] = (
    df_uint8_associations["coordinate_candidate_count"]
    .fillna(0)
    .astype(int)
)

# Attach unique source observation candidates
df_uint8_associations = df_uint8_associations.merge(
    df_source_lookup,
    on=["center_x", "center_y"],
    how="left",
    validate="many_to_one",
)

# Classify coordinate association outcomes
df_uint8_associations["coordinate_match_status"] = (
    pd.Series(
        "unmatched",
        index=df_uint8_associations.index,
        dtype="string",
    )
)

df_uint8_associations.loc[
    df_uint8_associations["coordinate_candidate_count"].eq(1),
    "coordinate_match_status",
] = "unique_candidate"

df_uint8_associations.loc[
    df_uint8_associations["coordinate_candidate_count"].gt(1),
    "coordinate_match_status",
] = "ambiguous"

display(
    df_uint8_associations["coordinate_match_status"]
    .value_counts()
    .to_frame("group_count")
)

# Original notebook cell 67
# Provisional aliases used exclusively for matching
CLASS_COMPARISON_ALIASES = {
    "Dredging": "Dredging or underwater ops",
    "Search": "Search and Rescue vessel",
}

# Normalize temporary comparison labels
df_uint8_associations["standalone_comparison_class"] = (
    df_uint8_associations["filename_ship_type"]
    .replace(CLASS_COMPARISON_ALIASES)
)

df_uint8_associations["source_comparison_class"] = (
    df_uint8_associations["candidate_source_class"]
    .replace(CLASS_COMPARISON_ALIASES)
)

# Exact raw classification agreement
df_uint8_associations["flag_raw_class_agreement"] = (
    df_uint8_associations["filename_ship_type"]
    .eq(df_uint8_associations["candidate_source_class"])
    .fillna(False)
)

# Classification agreement after provisional alias mapping
df_uint8_associations["flag_normalized_class_agreement"] = (
    df_uint8_associations["standalone_comparison_class"]
    .eq(df_uint8_associations["source_comparison_class"])
    .fillna(False)
)

# Expected polarization configuration
GROUP_POLARIZATION_MAP = {
    "Dual_VV_VH": ("DV",),
    "Dual_HH_HV": ("DH",),
    "Single_Unknown": ("SV", "SH"),
    "Single_VV": ("SV",),
    "Single_HH": ("SH",),
}

df_uint8_associations["flag_polarization_configuration_agreement"] = [
    (
        pd.notna(code)
        and code in GROUP_POLARIZATION_MAP.get(
            configuration, ()
        )
    )
    for configuration, code in zip(
        df_uint8_associations["group_configuration"],
        df_uint8_associations["candidate_polarization_code"],
    )
]

# Candidate associations supported by all three criteria
supported_candidate_mask = (
    df_uint8_associations["coordinate_match_status"]
    .eq("unique_candidate")

    & df_uint8_associations[
        "flag_normalized_class_agreement"
    ]

    & df_uint8_associations[
        "flag_polarization_configuration_agreement"
    ]
)

df_uint8_associations["association_status"] = pd.Series(
    "unresolved",
    index=df_uint8_associations.index,
    dtype="string",
)

df_uint8_associations.loc[
    supported_candidate_mask,
    "association_status",
] = "supported_candidate"

# No content-based verification has occurred
df_uint8_associations["flag_image_content_verified"] = False

df_uint8_associations["flag_metadata_verified"] = False

print(
    "Unique coordinate candidates: "
    f"{df_uint8_associations['coordinate_match_status'].eq('unique_candidate').sum():,}"
)

print(
    "Exact raw classification agreement: "
    f"{df_uint8_associations['flag_raw_class_agreement'].sum():,}"
)

print(
    "Normalized classification agreement: "
    f"{df_uint8_associations['flag_normalized_class_agreement'].sum():,}"
)

print(
    "Polarization configuration agreement: "
    f"{df_uint8_associations['flag_polarization_configuration_agreement'].sum():,}"
)

display(
    df_uint8_associations["association_status"]
    .value_counts()
    .to_frame("group_count")
)

# Original notebook cell 68
association_columns = [
    "standalone_group_id",
    "candidate_observation_id",
    "candidate_source_dataset",
    "candidate_scene_id",
    "candidate_product_type",
    "candidate_polarization_code",
    "candidate_polarizations",
    "candidate_source_class",
    "association_status",
]

# Propagate group-level candidate associations
df_uint8 = (
    df_uint8.drop(
        columns=association_columns[1:],
        errors="ignore",
    )
    .merge(
        df_uint8_associations[association_columns],
        on="standalone_group_id",
        how="left",
        validate="many_to_one",
    )
)

# Begin with explicit JPEG filename polarization
df_uint8["candidate_polarization"] = (
    df_uint8["polarization"].copy()
)

# Infer candidate polarization from supported single-pol matches
infer_candidate_polarization = (
    df_uint8["polarization"].isna()
    & df_uint8["association_status"].eq(
        "supported_candidate"
    )
    & df_uint8["candidate_polarization_code"].isin(
        ["SV", "SH"]
    )
)

df_uint8.loc[
    infer_candidate_polarization,
    "candidate_polarization",
] = df_uint8.loc[
    infer_candidate_polarization,
    "candidate_polarization_code",
].map({
    "SV": "VV",
    "SH": "HH",
})

# Construct a lookup for acquisition-centric grayscale images
df_source_uint8_lookup = (
    df_images.loc[
        df_images["image_representation"].eq("Patch_Uint8"),
        [
            "observation_id",
            "polarization",
            "filepath",
        ],
    ]
    .rename(
        columns={
            "observation_id": "candidate_observation_id",
            "polarization": "candidate_polarization",
            "filepath": "candidate_source_filepath",
        }
    )
)

# Only supported candidate associations can receive a source path
df_source_uint8_lookup = df_source_uint8_lookup.loc[
    df_source_uint8_lookup["candidate_observation_id"].notna()
    & df_source_uint8_lookup["candidate_polarization"].notna()
]

# Associate JPEGs with their candidate grayscale source TIFFs
df_uint8 = (
    df_uint8.drop(
        columns=["candidate_source_filepath"],
        errors="ignore",
    )
    .merge(
        df_source_uint8_lookup,
        on=[
            "candidate_observation_id",
            "candidate_polarization",
        ],
        how="left",
        validate="many_to_one",
    )
)

# Do not retain candidate filepaths for unsupported associations
df_uint8.loc[
    ~df_uint8["association_status"].eq("supported_candidate"),
    "candidate_source_filepath",
] = pd.NA

print(f"Standalone JPEG images: {len(df_uint8):,}")

print(
    "JPEGs with candidate source filepaths: "
    f"{df_uint8['candidate_source_filepath'].notna().sum():,}"
)

print(
    "Previously unknown polarizations with inferred candidates: "
    f"{infer_candidate_polarization.sum():,}"
)

display(
    df_uint8[
        [
            "filename",
            "polarization",
            "candidate_polarization",
            "candidate_source_dataset",
            "candidate_source_filepath",
            "association_status",
        ]
    ].head(10)
)

# Original notebook cell 69
# Count supported standalone groups associated with each observation
df_uint8_source_coverage = (
    df_uint8_associations.loc[
        df_uint8_associations["association_status"]
        .eq("supported_candidate")
    ]
    .groupby("candidate_observation_id")
    .agg(
        standalone_group_count=(
            "standalone_group_id", "size"
        ),

        standalone_image_count=(
            "image_count", "sum"
        ),
    )
    .reset_index()
    .rename(
        columns={
            "candidate_observation_id": "observation_id"
        }
    )
)

# Add standalone coverage attributes to observation inventory
coverage_columns = [
    "standalone_group_count",
    "standalone_image_count",
    "flag_has_standalone_candidate",
]

df_observations = (
    df_observations.drop(
        columns=coverage_columns,
        errors="ignore",
    )
    .merge(
        df_uint8_source_coverage,
        on="observation_id",
        how="left",
        validate="one_to_one",
    )
)

for column in [
    "standalone_group_count",
    "standalone_image_count",
]:

    df_observations[column] = (
        df_observations[column]
        .fillna(0)
        .astype(int)
    )

df_observations["flag_has_standalone_candidate"] = (
    df_observations["standalone_group_count"].gt(0)
)

# Summarize coverage by source partition
df_uint8_coverage_summary = (
    df_observations.groupby("dataset")
    .agg(
        total_observations=("observation_id", "size"),

        matched_observations=(
            "flag_has_standalone_candidate", "sum"
        ),

        standalone_images=(
            "standalone_image_count", "sum"
        ),
    )
)

df_uint8_coverage_summary["unmatched_observations"] = (
    df_uint8_coverage_summary["total_observations"]
    - df_uint8_coverage_summary["matched_observations"]
)

df_uint8_coverage_summary["coverage_percentage"] = (
    100
    * df_uint8_coverage_summary["matched_observations"]
    / df_uint8_coverage_summary["total_observations"]
)

display(df_uint8_coverage_summary.round(3))

# Investigate observations without standalone counterparts
df_observations_without_uint8 = df_observations.loc[
    ~df_observations["flag_has_standalone_candidate"]
].copy()

display(
    df_observations_without_uint8[
        "patch_filename_ship_type"
    ]
    .value_counts()
    .to_frame("observation_count")
)

# Original notebook cell 71
REPRESENTATION_COLUMNS = {
    "Patch": "patch",
    "Patch_Cal": "patch_cal",
    "Patch_RGB": "patch_rgb",
    "Patch_Uint8": "patch_uint8",
}

# Count physical image files per observation and representation
df_representation_counts = pd.crosstab(
    df_images["observation_id"],
    df_images["image_representation"],
)

# Ensure all expected representations are present as columns
df_representation_counts = (
    df_representation_counts
    .reindex(
        columns=list(REPRESENTATION_COLUMNS),
        fill_value=0,
    )
    .rename(columns={
        representation: f"observed_{name}_count"
        for representation, name
        in REPRESENTATION_COLUMNS.items()
    })
    .reset_index()
)

# Construct observation-level completeness DataFrame
df_representation_completeness = (
    df_observations[
        [
            "observation_id",
            "dataset",
            "scene_id",
            "product_type",
            "polarization_code",
            "expected_polarization_count",
            "image_count",
        ]
    ]
    .merge(
        df_representation_counts,
        on="observation_id",
        how="left",
        validate="one_to_one",
    )
)

# Define expected representation counts
df_representation_completeness["expected_patch_count"] = 1

df_representation_completeness["expected_patch_cal_count"] = 1

df_representation_completeness["expected_patch_rgb_count"] = (
    df_representation_completeness["expected_polarization_count"]
)

df_representation_completeness["expected_patch_uint8_count"] = (
    df_representation_completeness["expected_polarization_count"]
)

# Expected total physical image count
df_representation_completeness["expected_image_count"] = (
    2
    + 2 * df_representation_completeness[
        "expected_polarization_count"
    ]
)

print(
    "Observations evaluated: "
    f"{len(df_representation_completeness):,}"
)

display(df_representation_completeness.head())

# Original notebook cell 72
representation_complete_flags = []
representation_missing_flags = []
representation_excess_flags = []

for name in REPRESENTATION_COLUMNS.values():

    observed_col = f"observed_{name}_count"
    expected_col = f"expected_{name}_count"

    complete_col = f"flag_{name}_complete"
    missing_col = f"flag_{name}_missing"
    excess_col = f"flag_{name}_excess"

    df_representation_completeness[observed_col] = (
        df_representation_completeness[observed_col]
        .fillna(0)
        .astype(int)
    )

    observed = df_representation_completeness[observed_col]
    expected = df_representation_completeness[expected_col]

    df_representation_completeness[complete_col] = (
        observed.eq(expected)
    )

    df_representation_completeness[missing_col] = (
        observed.lt(expected)
    )

    df_representation_completeness[excess_col] = (
        observed.gt(expected)
    )

    representation_complete_flags.append(complete_col)
    representation_missing_flags.append(missing_col)
    representation_excess_flags.append(excess_col)


# Validate total physical image count
df_representation_completeness["flag_image_count_complete"] = (
    df_representation_completeness["image_count"]
    .eq(
        df_representation_completeness["expected_image_count"]
    )
)

# Consolidated representation validation
df_representation_completeness["flag_all_representations_complete"] = (
    df_representation_completeness[
        representation_complete_flags
    ].all(axis=1)

    & df_representation_completeness[
        "flag_image_count_complete"
    ]
)

df_representation_completeness["flag_missing_representation"] = (
    df_representation_completeness[
        representation_missing_flags
    ].any(axis=1)
)

df_representation_completeness["flag_excess_representation"] = (
    df_representation_completeness[
        representation_excess_flags
    ].any(axis=1)
)

# Collect observations with representation anomalies
df_representation_anomalies = (
    df_representation_completeness.loc[
        ~df_representation_completeness[
            "flag_all_representations_complete"
        ]
    ].copy()
)

print(
    "Complete observations: "
    f"{df_representation_completeness['flag_all_representations_complete'].sum():,}"
)

print(
    "Incomplete observations: "
    f"{len(df_representation_anomalies):,}"
)

display(df_representation_anomalies.head(20))

# Original notebook cell 73
representation_summary_records = []

for representation, name in REPRESENTATION_COLUMNS.items():

    representation_summary_records.append({
        "representation": representation,

        "expected_files":
            df_representation_completeness[
                f"expected_{name}_count"
            ].sum(),

        "observed_files":
            df_representation_completeness[
                f"observed_{name}_count"
            ].sum(),

        "complete_observations":
            df_representation_completeness[
                f"flag_{name}_complete"
            ].sum(),

        "observations_with_missing_files":
            df_representation_completeness[
                f"flag_{name}_missing"
            ].sum(),

        "observations_with_excess_files":
            df_representation_completeness[
                f"flag_{name}_excess"
            ].sum(),
    })

df_representation_validation_summary = pd.DataFrame(
    representation_summary_records
)

df_representation_validation_summary["completeness_percentage"] = (
    100
    * df_representation_validation_summary["complete_observations"]
    / len(df_observations)
)

display(df_representation_validation_summary)

# Original notebook cell 75
expected_slot_records = []

for row in progress(df_observations.itertuples(index=False), total=len(df_observations), desc="Constructing expected image slots"):

    # Numerical representations are single physical files
    for representation in ["Patch", "Patch_Cal"]:

        expected_slot_records.append({
            "observation_id": row.observation_id,
            "image_representation": representation,
            "slot_polarization": "NOT_ENCODED",
            "expected_file_count": 1,
        })

    # Visualization representations are polarization-specific
    for representation in ["Patch_RGB", "Patch_Uint8"]:

        for polarization in row.expected_polarizations:

            expected_slot_records.append({
                "observation_id": row.observation_id,
                "image_representation": representation,
                "slot_polarization": polarization,
                "expected_file_count": 1,
            })


df_expected_image_slots = pd.DataFrame(
    expected_slot_records
)

IMAGE_SLOT_KEY_COLUMNS = [
    "observation_id",
    "image_representation",
    "slot_polarization",
]

# Every expected image slot must be unique
assert not df_expected_image_slots.duplicated(
    subset=IMAGE_SLOT_KEY_COLUMNS
).any()

print(
    "Expected image slots: "
    f"{len(df_expected_image_slots):,}"
)

display(df_expected_image_slots.head(12))

# Original notebook cell 76
df_observed_slot_files = df_images.loc[
    df_images["observation_id"].notna()
].copy()

# Preserve unencoded polarization as a grouping value
df_observed_slot_files["slot_polarization"] = (
    df_observed_slot_files["polarization"]
    .fillna("NOT_ENCODED")
)

# Retain unexpected representations for validation
df_observed_slot_files["image_representation"] = (
    df_observed_slot_files["image_representation"]
    .fillna("UNKNOWN_REPRESENTATION")
)

# Count physical files occupying each image slot
df_observed_image_slots = (
    df_observed_slot_files
    .groupby(
        IMAGE_SLOT_KEY_COLUMNS,
        dropna=False,
    )
    .agg(
        observed_file_count=("filepath", "size"),
        image_filepaths=("filepath", list),
    )
    .reset_index()
)

# Ensure every associated image is accounted for
assert (
    df_observed_image_slots["observed_file_count"].sum()
    == df_images["observation_id"].notna().sum()
)

print(
    "Observed image slots: "
    f"{len(df_observed_image_slots):,}"
)

print(
    "Physical files in observed slots: "
    f"{df_observed_image_slots['observed_file_count'].sum():,}"
)

print(
    "Observed slots containing multiple files: "
    f"{df_observed_image_slots['observed_file_count'].gt(1).sum():,}"
)

display(df_observed_image_slots.head(12))

# Original notebook cell 77
df_image_slot_validation = (
    df_expected_image_slots.merge(
        df_observed_image_slots,
        on=IMAGE_SLOT_KEY_COLUMNS,
        how="outer",
        validate="one_to_one",
        indicator="slot_join_status",
    )
)

# Normalize missing counts
for column in [
    "expected_file_count",
    "observed_file_count",
]:

    df_image_slot_validation[column] = (
        df_image_slot_validation[column]
        .fillna(0)
        .astype(int)
    )

# Expected slot exists but no file was found
df_image_slot_validation["flag_missing_slot"] = (
    df_image_slot_validation["expected_file_count"].gt(0)
    & df_image_slot_validation["observed_file_count"].eq(0)
)

# A file exists for an unexpected slot
df_image_slot_validation["flag_unexpected_slot"] = (
    df_image_slot_validation["expected_file_count"].eq(0)
    & df_image_slot_validation["observed_file_count"].gt(0)
)

# Multiple physical files occupy the same slot
df_image_slot_validation["flag_duplicate_slot"] = (
    df_image_slot_validation["observed_file_count"].gt(1)
)

# Exactly one expected and one observed file
df_image_slot_validation["flag_slot_complete"] = (
    df_image_slot_validation["expected_file_count"].eq(1)
    & df_image_slot_validation["observed_file_count"].eq(1)
)

# Collect problematic slots
df_image_slot_anomalies = df_image_slot_validation.loc[
    ~df_image_slot_validation["flag_slot_complete"]
].copy()

print(
    "Expected slots: "
    f"{df_image_slot_validation['expected_file_count'].sum():,}"
)

print(
    "Observed files: "
    f"{df_image_slot_validation['observed_file_count'].sum():,}"
)

print(
    "Complete slots: "
    f"{df_image_slot_validation['flag_slot_complete'].sum():,}"
)

print(
    "Missing slots: "
    f"{df_image_slot_validation['flag_missing_slot'].sum():,}"
)

print(
    "Unexpected slots: "
    f"{df_image_slot_validation['flag_unexpected_slot'].sum():,}"
)

print(
    "Duplicate slots: "
    f"{df_image_slot_validation['flag_duplicate_slot'].sum():,}"
)

display(df_image_slot_anomalies.head(20))

# Original notebook cell 78
# Aggregate image slot validation by observation
df_observation_slot_validation = (
    df_image_slot_validation
    .groupby("observation_id")
    .agg(
        complete_image_slots=(
            "flag_slot_complete", "sum"
        ),

        missing_image_slots=(
            "flag_missing_slot", "sum"
        ),

        unexpected_image_slots=(
            "flag_unexpected_slot", "sum"
        ),

        duplicate_image_slots=(
            "flag_duplicate_slot", "sum"
        ),

        flag_all_image_slots_complete=(
            "flag_slot_complete", "all"
        ),
    )
    .reset_index()
)

# Select representation completeness attributes
representation_validation_columns = [
    "observation_id",
    "expected_image_count",
    "flag_image_count_complete",
    "flag_all_representations_complete",
    "flag_missing_representation",
    "flag_excess_representation",
    *representation_complete_flags,
]

# Remove previously generated attributes if rerunning this cell
df_observations = df_observations.drop(
    columns=(
        representation_validation_columns[1:]
        + [
            column
            for column in df_observation_slot_validation.columns
            if column != "observation_id"
        ]
        + ["flag_observation_structurally_complete"]
    ),
    errors="ignore",
)

# Merge representation completeness information
df_observations = df_observations.merge(
    df_representation_completeness[
        representation_validation_columns
    ],
    on="observation_id",
    how="left",
    validate="one_to_one",
)

# Merge image slot completeness information
df_observations = df_observations.merge(
    df_observation_slot_validation,
    on="observation_id",
    how="left",
    validate="one_to_one",
)

# Consolidated structural validation
df_observations["flag_observation_structurally_complete"] = (
    df_observations[
        "flag_all_representations_complete"
    ].eq(True)

    & df_observations[
        "flag_all_image_slots_complete"
    ].eq(True)
)

df_observation_completeness_summary = (
    df_observations
    .groupby([
        "dataset",
        "product_type",
        "polarization_code",
    ])
    .agg(
        total_observations=("observation_id", "size"),

        complete_observations=(
            "flag_observation_structurally_complete", "sum"
        ),

        expected_files=("expected_image_count", "sum"),

        observed_files=("image_count", "sum"),

        missing_slots=("missing_image_slots", "sum"),

        unexpected_slots=("unexpected_image_slots", "sum"),

        duplicate_slots=("duplicate_image_slots", "sum"),
    )
    .reset_index()
)

df_observation_completeness_summary["completeness_percentage"] = (
    100
    * df_observation_completeness_summary["complete_observations"]
    / df_observation_completeness_summary["total_observations"]
)

display(df_observation_completeness_summary)

print(
    "Structurally complete observations: "
    f"{df_observations['flag_observation_structurally_complete'].sum():,}"
)

print(
    "Structurally incomplete observations: "
    f"{(~df_observations['flag_observation_structurally_complete']).sum():,}"
)

# Original notebook cell 79
# Select JPEGs with supported source associations
df_uint8_supported = df_uint8.loc[
    df_uint8["association_status"].eq("supported_candidate")
    & df_uint8["candidate_source_filepath"].notna()
].copy()

# Identify source TIFFs associated with multiple JPEGs
df_uint8_duplicate_source_associations = (
    df_uint8_supported.loc[
        df_uint8_supported.duplicated(
            subset=["candidate_source_filepath"],
            keep=False,
        )
    ].copy()
)

# Count unique candidate source files
unique_candidate_source_files = (
    df_uint8_supported["candidate_source_filepath"]
    .nunique()
)

source_uint8_count = (
    df_images["image_representation"]
    .eq("Patch_Uint8")
    .sum()
)

print(f"Standalone JPEG images: {len(df_uint8):,}")

print(
    "JPEGs with supported source associations: "
    f"{len(df_uint8_supported):,}"
)

print(
    "Unique candidate source TIFF files: "
    f"{unique_candidate_source_files:,}"
)

print(
    "JPEGs sharing candidate source TIFFs: "
    f"{len(df_uint8_duplicate_source_associations):,}"
)

print(
    "Source TIFF files without JPEG counterparts: "
    f"{source_uint8_count - unique_candidate_source_files:,}"
)

print(
    "Source TIFF candidate coverage: "
    f"{100 * unique_candidate_source_files / source_uint8_count:.3f}%"
)

display(df_uint8_duplicate_source_associations.head(20))

# Original notebook cell 81
from itertools import combinations

DATA_TAKE_KEY_COLUMNS = [
    "satellite",
    "absolute_orbit",
    "data_take_id",
]

# Validate required grouping attributes
assert df_scenes["scene_parse_success"].all()

assert (
    df_scenes[DATA_TAKE_KEY_COLUMNS]
    .notna()
    .all()
    .all()
)

# Construct mission data-take group identifiers
df_scenes["data_take_group_id"] = (
    df_scenes[DATA_TAKE_KEY_COLUMNS]
    .astype(str)
    .agg("|".join, axis=1)
)

print(f"Total products: {len(df_scenes):,}")

print(
    "Unique mission data-take groups: "
    f"{df_scenes['data_take_group_id'].nunique():,}"
)

display(
    df_scenes[
        [
            "dataset",
            "scene_id",
            "product_type",
            "data_take_group_id",
        ]
    ].head(10)
)

# Original notebook cell 82
df_scene_observation_counts = (
    df_observations
    .groupby("scene_id")
    .agg(
        observation_count=("observation_id", "size"),

        standalone_observation_count=(
            "flag_has_standalone_candidate", "sum"
        ),

        standalone_jpeg_count=(
            "standalone_image_count", "sum"
        ),
    )
    .reset_index()
)

scene_count_columns = [
    "observation_count",
    "standalone_observation_count",
    "standalone_jpeg_count",
]

# Associate observation counts with products
df_scenes = (
    df_scenes.drop(
        columns=scene_count_columns,
        errors="ignore",
    )
    .merge(
        df_scene_observation_counts,
        on="scene_id",
        how="left",
        validate="one_to_one",
    )
)

df_scenes[scene_count_columns] = (
    df_scenes[scene_count_columns]
    .fillna(0)
    .astype(int)
)

# Validate observation and image count conservation
assert (
    df_scenes["observation_count"].sum()
    == len(df_observations)
)

assert (
    df_scenes["standalone_jpeg_count"].sum()
    == df_uint8["candidate_source_filepath"].notna().sum()
)

display(
    df_scenes[
        [
            "dataset",
            "scene_id",
            "product_type",
            "observation_count",
            "standalone_observation_count",
            "standalone_jpeg_count",
        ]
    ].head(10)
)

# Original notebook cell 83
df_data_take_groups = (
    df_scenes
    .groupby(
        [
            "data_take_group_id",
            "satellite",
            "absolute_orbit",
            "data_take_id",
        ]
    )
    .agg(
        product_count=("scene_id", "size"),

        product_ids=("scene_id", unique_sorted_tuple),

        product_types=(
            "product_type", unique_sorted_tuple
        ),

        product_type_count=("product_type", "nunique"),

        datasets=("dataset", unique_sorted_tuple),

        dataset_count=("dataset", "nunique"),

        polarization_codes=(
            "polarization_code", unique_sorted_tuple
        ),

        earliest_start_utc=(
            "acquisition_start_utc", "min"
        ),

        latest_stop_utc=(
            "acquisition_stop_utc", "max"
        ),

        observation_count=("observation_count", "sum"),

        standalone_observation_count=(
            "standalone_observation_count", "sum"
        ),

        standalone_jpeg_count=(
            "standalone_jpeg_count", "sum"
        ),
    )
    .reset_index()
)

# Calculate total temporal extent of each data-take group
df_data_take_groups["temporal_extent_sec"] = (
    df_data_take_groups["latest_stop_utc"]
    - df_data_take_groups["earliest_start_utc"]
).dt.total_seconds()

# Identify groups containing multiple products
df_data_take_groups["flag_multiple_products"] = (
    df_data_take_groups["product_count"].gt(1)
)

# Identify groups containing GRD and SLC products
df_data_take_groups["flag_grd_slc_group"] = (
    df_data_take_groups["product_types"]
    .map(lambda types: {"GRD", "SLC"}.issubset(types))
)

# Identify groups spanning both dataset partitions
df_data_take_groups["flag_cross_dataset_group"] = (
    df_data_take_groups["dataset_count"].gt(1)
)

# Validate inventory conservation
assert (
    df_data_take_groups["product_count"].sum()
    == len(df_scenes)
)

assert (
    df_data_take_groups["observation_count"].sum()
    == len(df_observations)
)

print(
    "Mission data-take groups: "
    f"{len(df_data_take_groups):,}"
)

print(
    "Groups containing multiple products: "
    f"{df_data_take_groups['flag_multiple_products'].sum():,}"
)

print(
    "Groups containing GRD and SLC: "
    f"{df_data_take_groups['flag_grd_slc_group'].sum():,}"
)

print(
    "Groups spanning both datasets: "
    f"{df_data_take_groups['flag_cross_dataset_group'].sum():,}"
)

display(df_data_take_groups.head())

# Original notebook cell 84
df_data_take_group_summary = (
    df_data_take_groups
    .groupby("product_count")
    .agg(
        data_take_groups=("data_take_group_id", "size"),

        total_products=("product_count", "sum"),

        total_observations=("observation_count", "sum"),

        cross_dataset_groups=(
            "flag_cross_dataset_group", "sum"
        ),
    )
)

display(df_data_take_group_summary)

# Investigate groups with more than two products
df_large_data_take_groups = df_data_take_groups.loc[
    df_data_take_groups["product_count"].gt(2)
].copy()

display(df_large_data_take_groups)

display(
    df_scenes.loc[
        df_scenes["data_take_group_id"].isin(
            df_large_data_take_groups["data_take_group_id"]
        ),
        [
            "data_take_group_id",
            "dataset",
            "scene_id",
            "product_type",
            "acquisition_start_utc",
            "acquisition_stop_utc",
            "observation_count",
        ]
    ].sort_values("acquisition_start_utc")
)

# Original notebook cell 86
# Validate acquisition intervals
assert df_scenes["acquisition_start_utc"].notna().all()
assert df_scenes["acquisition_stop_utc"].notna().all()

assert (
    df_scenes["acquisition_stop_utc"]
    > df_scenes["acquisition_start_utc"]
).all()


def calculate_temporal_overlap(start_a, stop_a, start_b, stop_b):
    """Calculate temporal overlap between acquisition intervals."""

    duration_a = (stop_a - start_a).total_seconds()
    duration_b = (stop_b - start_b).total_seconds()

    overlap_start = max(start_a, start_b)
    overlap_stop = min(stop_a, stop_b)

    overlap_sec = max(
        0.0,
        (overlap_stop - overlap_start).total_seconds(),
    )

    gap_sec = max(
        0.0,
        (overlap_start - overlap_stop).total_seconds(),
    )

    shorter_duration = min(duration_a, duration_b)

    union_duration = (
        duration_a + duration_b - overlap_sec
    )

    return {
        "duration_a_sec": duration_a,
        "duration_b_sec": duration_b,
        "overlap_sec": overlap_sec,
        "temporal_gap_sec": gap_sec,

        "shorter_interval_coverage":
            overlap_sec / shorter_duration,

        "temporal_iou":
            overlap_sec / union_duration,

        "start_difference_sec":
            abs((start_a - start_b).total_seconds()),

        "stop_difference_sec":
            abs((stop_a - stop_b).total_seconds()),
    }


scene_pair_records = []

for data_take_group_id, group in df_scenes.groupby(
    "data_take_group_id"
):

    # Stable pair ordering
    group = group.sort_values("scene_id")

    rows = list(group.itertuples(index=False))

    # Enumerate all unique product combinations
    for scene_a, scene_b in combinations(rows, 2):

        record = {
            "data_take_group_id": data_take_group_id,

            "scene_pair_id":
                f"{scene_a.scene_id}|{scene_b.scene_id}",

            "scene_id_a": scene_a.scene_id,
            "scene_id_b": scene_b.scene_id,

            "dataset_a": scene_a.dataset,
            "dataset_b": scene_b.dataset,

            "product_type_a": scene_a.product_type,
            "product_type_b": scene_b.product_type,

            "polarization_code_a": scene_a.polarization_code,
            "polarization_code_b": scene_b.polarization_code,

            "acquisition_start_a":
                scene_a.acquisition_start_utc,

            "acquisition_stop_a":
                scene_a.acquisition_stop_utc,

            "acquisition_start_b":
                scene_b.acquisition_start_utc,

            "acquisition_stop_b":
                scene_b.acquisition_stop_utc,

            "observation_count_a":
                scene_a.observation_count,

            "observation_count_b":
                scene_b.observation_count,

            "flag_cross_dataset_pair":
                scene_a.dataset != scene_b.dataset,

            "flag_grd_slc_pair":
                {
                    scene_a.product_type,
                    scene_b.product_type,
                } == {"GRD", "SLC"},

            "flag_same_polarization_configuration":
                scene_a.polarization_code
                == scene_b.polarization_code,

            "flag_same_acquisition_mode":
                scene_a.acquisition_mode
                == scene_b.acquisition_mode,
        }

        record.update(
            calculate_temporal_overlap(
                scene_a.acquisition_start_utc,
                scene_a.acquisition_stop_utc,
                scene_b.acquisition_start_utc,
                scene_b.acquisition_stop_utc,
            )
        )

        scene_pair_records.append(record)


df_scene_pairs = pd.DataFrame(scene_pair_records)

assert df_scene_pairs["scene_pair_id"].is_unique

print(
    "Candidate product pairs: "
    f"{len(df_scene_pairs):,}"
)

display(df_scene_pairs.head())

# Original notebook cell 87
def classify_temporal_relationship(row):

    if row.shorter_interval_coverage >= 1.0:
        return "Full_Shorter_Interval_Overlap"

    if row.overlap_sec > 0:
        return "Partial_Overlap"

    if row.temporal_gap_sec == 0:
        return "Adjacent_Intervals"

    return "Separated_Intervals"


df_scene_pairs["temporal_relationship"] = [
    classify_temporal_relationship(row)
    for row in df_scene_pairs.itertuples(index=False)
]

# Identify strongly supported GRD/SLC temporal pair candidates
df_scene_pairs["flag_strong_grd_slc_candidate"] = (
    df_scene_pairs["flag_grd_slc_pair"]

    & df_scene_pairs["flag_same_polarization_configuration"]

    & df_scene_pairs["flag_same_acquisition_mode"]

    & df_scene_pairs["temporal_relationship"].eq(
        "Full_Shorter_Interval_Overlap"
    )
)

# Geographic and observation correspondence remain unverified
df_scene_pairs["flag_geographic_overlap_verified"] = False

df_scene_pairs["flag_ship_redundancy_verified"] = False

# Summarize temporal relationships
df_temporal_relationship_summary = pd.crosstab(
    df_scene_pairs["temporal_relationship"],
    df_scene_pairs["flag_cross_dataset_pair"],
    margins=True,
    margins_name="TOTAL",
)

display(df_temporal_relationship_summary)

print(
    "GRD/SLC product pairs: "
    f"{df_scene_pairs['flag_grd_slc_pair'].sum():,}"
)

print(
    "Strong GRD/SLC candidates: "
    f"{df_scene_pairs['flag_strong_grd_slc_candidate'].sum():,}"
)

print(
    "Cross-dataset product pairs: "
    f"{df_scene_pairs['flag_cross_dataset_pair'].sum():,}"
)

# Original notebook cell 88
TEMPORAL_METRIC_COLUMNS = [
    "overlap_sec",
    "shorter_interval_coverage",
    "temporal_iou",
    "start_difference_sec",
    "stop_difference_sec",
    "temporal_gap_sec",
]

df_temporal_statistics = (
    df_scene_pairs[TEMPORAL_METRIC_COLUMNS]
    .describe()
    .transpose()
)

display(df_temporal_statistics.round(4))

# Isolate the strongly supported GRD/SLC pair candidates
df_grd_slc_candidates = df_scene_pairs.loc[
    df_scene_pairs["flag_strong_grd_slc_candidate"]
].copy()

display(
    df_grd_slc_candidates[TEMPORAL_METRIC_COLUMNS]
    .describe()
    .transpose()
    .round(4)
)

# Examine products that are not strong pair candidates
df_other_scene_pairs = df_scene_pairs.loc[
    ~df_scene_pairs["flag_strong_grd_slc_candidate"]
].copy()

display(
    df_other_scene_pairs[
        [
            "data_take_group_id",
            "scene_id_a",
            "scene_id_b",
            "dataset_a",
            "dataset_b",
            "overlap_sec",
            "shorter_interval_coverage",
            "temporal_iou",
            "temporal_relationship",
        ]
    ]
)

# Original notebook cell 89
data_take_attributes = [
    "data_take_group_id",
    "flag_multiple_products",
    "flag_grd_slc_group",
    "flag_cross_dataset_group",
]

# Associate group attributes with individual products
df_scene_data_take_lookup = (
    df_scenes[
        ["scene_id", "data_take_group_id"]
    ]
    .merge(
        df_data_take_groups[data_take_attributes],
        on="data_take_group_id",
        how="left",
        validate="many_to_one",
    )
)

# Propagate group identifiers to acquisition-centric records
df_observations = (
    df_observations.drop(
        columns=data_take_attributes,
        errors="ignore",
    )
    .merge(
        df_scene_data_take_lookup,
        on="scene_id",
        how="left",
        validate="many_to_one",
    )
)

df_images = (
    df_images.drop(
        columns=data_take_attributes,
        errors="ignore",
    )
    .merge(
        df_scene_data_take_lookup,
        on="scene_id",
        how="left",
        validate="many_to_one",
    )
)

# Construct candidate source group lookup
df_uint8_data_take_lookup = (
    df_scene_data_take_lookup.rename(
        columns={
            "scene_id": "candidate_scene_id",
            **{
                column: f"candidate_{column}"
                for column in data_take_attributes
            },
        }
    )
)

uint8_data_take_columns = [
    f"candidate_{column}"
    for column in data_take_attributes
]

# Propagate candidate group identifiers to standalone JPEGs
df_uint8 = (
    df_uint8.drop(
        columns=uint8_data_take_columns,
        errors="ignore",
    )
    .merge(
        df_uint8_data_take_lookup,
        on="candidate_scene_id",
        how="left",
        validate="many_to_one",
    )
)

# Remove unsupported candidate group assignments
unsupported_mask = (
    ~df_uint8["association_status"].eq("supported_candidate")
)

df_uint8.loc[
    unsupported_mask,
    "candidate_data_take_group_id",
] = pd.NA

for column in uint8_data_take_columns[1:]:
    df_uint8[column] = (
        df_uint8[column]
        .astype("boolean")
        .mask(unsupported_mask, pd.NA)
    )

# Validate record conservation and group coverage
from opensarship.validation import reference_audit, require_checks
# Snapshot comparisons are deliberately independent of structural invariants.
reference_metrics = {
    **{f'files_{k}': int(df_files.dataset.eq(k).sum()) for k in DATASET_PATHS},
    **{f'{k}_{r}': int((df_images.dataset.eq(k)&df_images.image_representation.eq(r)).sum()) for k in ('OpenSARShip-1','OpenSARShip-2') for r in ('Patch','Patch_Cal','Patch_RGB','Patch_Uint8')},
    'filename_classes': df_images.filename_ship_type.nunique(),
    'source_filename_parses': int(df_images.filename_parse_success.sum()),
    'standalone_filename_parses': int(df_uint8.filename_parse_success.sum()),
    'source_filename_anomalies': len(df_image_anomalies),
    'coordinate_collisions': len(df_coordinate_collisions),
    'normalized_class_agreement': int(df_uint8_associations.flag_normalized_class_agreement.sum()),
    'raw_class_agreement': int(df_uint8_associations.flag_raw_class_agreement.sum()),
    'polarization_configuration_agreement': int(df_uint8_associations.flag_polarization_configuration_agreement.sum()),
    'inferred_polarizations': int(infer_candidate_polarization.sum()),
    'multiple_product_groups': int(df_data_take_groups.flag_multiple_products.sum()),
    'grd_slc_groups': int(df_data_take_groups.flag_grd_slc_group.sum()),
    'cross_dataset_groups': int(df_data_take_groups.flag_cross_dataset_group.sum()),
    'grd_slc_pairs': int(df_scene_pairs.flag_grd_slc_pair.sum()),
    'cross_dataset_pairs': int(df_scene_pairs.flag_cross_dataset_pair.sum()),
    'total_files': len(df_files), 'products': len(df_scenes),
    'source_images': len(df_images), 'observations': len(df_observations),
    'standalone_jpegs': len(df_uint8), 'standalone_groups': len(df_uint8_filename_groups),
    'complete_observations': int(df_observations.flag_observation_structurally_complete.sum()),
    'expected_slots': int(df_image_slot_validation.expected_file_count.sum()),
    'observed_slots': int(df_image_slot_validation.observed_file_count.sum()),
    'source_tiffs_without_jpeg': int(source_uint8_count-unique_candidate_source_files),
    'data_take_groups': len(df_data_take_groups), 'candidate_product_pairs': len(df_scene_pairs),
    'strong_grd_slc_candidates': len(df_grd_slc_candidates),
    'filename_class_variation': int(df_observations.flag_filename_class_variation.sum()),
    'cross_dataset_observations': int(df_observations.flag_cross_dataset_group.sum()),
}
df_inventory_reference = reference_audit(_run_config, 'inventory', reference_metrics)
df_inventory_readiness = require_checks([
    ('scene parsing', int(df_scenes.scene_parse_success.sum()), len(df_scenes)),
    ('unique scenes', df_scenes.scene_id.nunique(), len(df_scenes)),
    ('source filename parsing', int(df_images.filename_parse_success.sum()), len(df_images)),
    ('standalone filename parsing', int(df_uint8.filename_parse_success.sum()), len(df_uint8)),
    ('source filename anomalies', len(df_image_anomalies), 0),
    ('unique observations', df_observations.observation_id.nunique(), len(df_observations)),
    ('image observation assignments', int(df_images.observation_id.notna().sum()), len(df_images)),
    ('complete source observations', int(df_observations.flag_observation_structurally_complete.sum()), len(df_observations)),
    ('complete image slots', int(df_image_slot_validation.flag_slot_complete.sum()), len(df_image_slot_validation)),
    ('unique standalone source associations', unique_candidate_source_files, len(df_uint8)),
    ('observation data-take assignments', int(df_observations.data_take_group_id.notna().sum()), len(df_observations)),
])

print(
    "Observations assigned data-take groups: "
    f"{df_observations['data_take_group_id'].notna().sum():,}"
)

print(
    "Acquisition-centric images assigned data-take groups: "
    f"{df_images['data_take_group_id'].notna().sum():,}"
)

print(
    "Standalone JPEGs assigned candidate data-take groups: "
    f"{df_uint8['candidate_data_take_group_id'].notna().sum():,}"
)

# Original notebook cell 90
df_acquisition_exposure_summary = (
    df_observations
    .groupby("dataset")
    .agg(
        total_observations=("observation_id", "size"),

        unique_data_take_groups=(
            "data_take_group_id", "nunique"
        ),

        observations_in_multi_product_groups=(
            "flag_multiple_products", "sum"
        ),

        observations_in_grd_slc_groups=(
            "flag_grd_slc_group", "sum"
        ),

        observations_in_cross_dataset_groups=(
            "flag_cross_dataset_group", "sum"
        ),
    )
)

df_acquisition_exposure_summary[
    "cross_dataset_exposure_percentage"
] = (
    100
    * df_acquisition_exposure_summary[
        "observations_in_cross_dataset_groups"
    ]
    / df_acquisition_exposure_summary[
        "total_observations"
    ]
)

display(df_acquisition_exposure_summary.round(3))

# Global exposure summary
cross_dataset_observation_count = (
    df_observations["flag_cross_dataset_group"].sum()
)

print(
    "Observations in shared cross-dataset data-take groups: "
    f"{cross_dataset_observation_count:,}"
)

print(
    "Global cross-dataset acquisition exposure: "
    f"{100 * cross_dataset_observation_count / len(df_observations):.3f}%"
)

# Original notebook cell 92
import json
from datetime import datetime, timezone

PHASE2_OUTPUT_ROOT = OUTPUT_ROOT / "inventory"

PHASE2_DATA_ROOT = PHASE2_OUTPUT_ROOT / "dataframes"
PHASE2_REPORT_ROOT = PHASE2_OUTPUT_ROOT / "reports"
PHASE2_CHECKPOINT_ROOT = PHASE2_OUTPUT_ROOT / "checkpoints"

for directory in [
    PHASE2_DATA_ROOT,
    PHASE2_REPORT_ROOT,
    PHASE2_CHECKPOINT_ROOT,
]:
    directory.mkdir(parents=True, exist_ok=True)

print(f"inventory output directory: {PHASE2_OUTPUT_ROOT}")

# Original notebook cell 93
PHASE2_DATAFRAMES = {
    "df_inventory_reference": df_inventory_reference,
    "df_inventory_readiness": df_inventory_readiness,
    "df_scenes": df_scenes,
    "df_images": df_images,
    "df_observations": df_observations,
    "df_uint8": df_uint8,
    "df_uint8_filename_groups": df_uint8_filename_groups,
    "df_uint8_associations": df_uint8_associations,
    "df_data_take_groups": df_data_take_groups,
    "df_scene_pairs": df_scene_pairs,
    "df_grd_slc_candidates": df_grd_slc_candidates,
    "df_other_scene_pairs": df_other_scene_pairs,
    "df_observations_without_uint8": df_observations_without_uint8,
    "df_representation_completeness": df_representation_completeness,
    "df_image_slot_validation": df_image_slot_validation,
}

df_phase2_dataframe_summary = pd.DataFrame([
    {
        "dataframe": name,
        "rows": len(dataframe),
        "columns": len(dataframe.columns),
        "memory_mib": (
            dataframe.memory_usage(deep=True).sum()
            / 1024**2
        ),
    }
    for name, dataframe in PHASE2_DATAFRAMES.items()
])

display(df_phase2_dataframe_summary.round(3))

# Original notebook cell 94
# Boolean indicates whether the DataFrame index
# contains meaningful information that should be exported.

PHASE2_REPORTS = {
    "scene_summary": (
        df_scene_summary, True
    ),
    "image_validation": (
        df_image_validation, False
    ),
    "image_anomalies": (
        df_image_anomalies, False
    ),
    "image_representation_summary": (
        df_image_representation_summary, True
    ),
    "image_polarization_summary": (
        df_image_polarization_summary, True
    ),
    "filename_class_summary": (
        df_filename_class_summary, True
    ),
    "uint8_validation": (
        df_uint8_validation, False
    ),
    "uint8_integer_summary": (
        df_uint8_integer_summary, True
    ),
    "uint8_zero_summary": (
        df_uint8_zero_summary, True
    ),
    "uint8_group_summary": (
        df_uint8_group_summary, True
    ),
    "uint8_class_summary": (
        df_uint8_class_summary, True
    ),
    "uint8_coverage_summary": (
        df_uint8_coverage_summary, True
    ),
    "observation_summary": (
        df_observation_summary, True
    ),
    "observation_file_count_summary": (
        df_observation_file_count_summary, True
    ),
    "observation_class_variation": (
        df_observation_class_variation, True
    ),
    "coordinate_collisions": (
        df_coordinate_collisions, False
    ),
    "uint8_coordinate_collisions": (
        df_uint8_coordinate_collisions, False
    ),
    "representation_validation_summary": (
        df_representation_validation_summary, False
    ),
    "representation_anomalies": (
        df_representation_anomalies, False
    ),
    "image_slot_anomalies": (
        df_image_slot_anomalies, False
    ),
    "observation_completeness_summary": (
        df_observation_completeness_summary, False
    ),
    "uint8_duplicate_source_associations": (
        df_uint8_duplicate_source_associations, False
    ),
    "data_take_group_summary": (
        df_data_take_group_summary, True
    ),
    "temporal_relationship_summary": (
        df_temporal_relationship_summary, True
    ),
    "temporal_statistics": (
        df_temporal_statistics, True
    ),
    "acquisition_exposure_summary": (
        df_acquisition_exposure_summary, True
    ),
}

print(f"Primary DataFrames: {len(PHASE2_DATAFRAMES)}")
print(f"Validation and summary reports: {len(PHASE2_REPORTS)}")

# Original notebook cell 96
def export_dataframe_csv(
    dataframe,
    filepath,
    include_index=False,
):
    """
    Export a DataFrame to CSV.

    Serialize collection-valued attributes as JSON strings
    without modifying the original DataFrame.
    """

    export_df = dataframe.copy()

    def serialize_value(value):

        if isinstance(value, (list, tuple, dict)):

            return json.dumps(
                value,
                ensure_ascii=False,
                default=str,
            )

        return value

    # Collection-valued attributes typically use object dtype
    for column in export_df.select_dtypes(
        include=["object"]
    ).columns:

        export_df[column] = (
            export_df[column].map(serialize_value)
        )

    # Write CSV with Windows-compatible UTF-8 encoding
    export_df.to_csv(
        filepath,
        index=include_index,
        encoding="utf-8-sig",
    )

    return {
        "filename": filepath.name,

        "relative_filepath": filepath.relative_to(
            PHASE2_OUTPUT_ROOT
        ).as_posix(),

        "format": "csv",
        "rows": len(dataframe),
        "columns": len(dataframe.columns),
        "index_exported": include_index,
        "size_bytes": filepath.stat().st_size,
        "size_mib": filepath.stat().st_size / 1024**2,
    }

# Original notebook cell 97
if _run_config.export_csv:
    phase2_export_records = []

    # Export primary DataFrames
    for name, dataframe in PHASE2_DATAFRAMES.items():

        filepath = PHASE2_DATA_ROOT / f"{name}.csv"

        record = export_dataframe_csv(
            dataframe=dataframe,
            filepath=filepath,
            include_index=False,
        )

        record["category"] = "dataframe"

        phase2_export_records.append(record)

        print(
            f"Exported {filepath.name}: "
            f"{len(dataframe):,} rows | "
            f"{record['size_mib']:.3f} MiB"
        )


    # Export validation and summary reports
    for name, (dataframe, include_index) in PHASE2_REPORTS.items():

        filepath = PHASE2_REPORT_ROOT / f"{name}.csv"

        record = export_dataframe_csv(
            dataframe=dataframe,
            filepath=filepath,
            include_index=include_index,
        )

        record["category"] = "report"

        phase2_export_records.append(record)

        print(
            f"Exported {filepath.name}: "
            f"{len(dataframe):,} rows"
        )


    df_phase2_exports = pd.DataFrame(
        phase2_export_records
    )

    print("\nCSV export completed.")

    print(f"Total exported CSV files: {len(df_phase2_exports)}")

    print(
        "Total CSV storage: "
        f"{df_phase2_exports['size_mib'].sum():.3f} MiB"
    )

    display(
        df_phase2_exports[
            [
                "category",
                "filename",
                "rows",
                "columns",
                "size_mib",
            ]
        ].round(3)
    )

    # Original notebook cell 99
    csv_validation_records = []

    for record in df_phase2_exports.itertuples(index=False):

        filepath = (
            PHASE2_OUTPUT_ROOT
            / record.relative_filepath
        )

        validation = {
            "filename": record.filename,
            "file_exists": filepath.is_file(),
            "expected_rows": record.rows,
            "observed_rows": None,
            "flag_read_success": False,
            "flag_row_count_match": False,
            "error": None,
        }

        if filepath.is_file():

            try:
                reloaded_df = pd.read_csv(
                    filepath,
                    encoding="utf-8-sig",
                    low_memory=False,
                )

                validation["observed_rows"] = len(
                    reloaded_df
                )

                validation["flag_read_success"] = True

                validation["flag_row_count_match"] = (
                    len(reloaded_df) == record.rows
                )

                del reloaded_df

            except Exception as error:

                validation["error"] = str(error)

        csv_validation_records.append(validation)


    df_phase2_export_validation = pd.DataFrame(
        csv_validation_records
    )

    df_phase2_export_validation["flag_export_valid"] = (
        df_phase2_export_validation["file_exists"]
        & df_phase2_export_validation["flag_read_success"]
        & df_phase2_export_validation["flag_row_count_match"]
    )

    display(df_phase2_export_validation)

    print(
        "Successfully validated CSV exports: "
        f"{df_phase2_export_validation['flag_export_valid'].sum():,}"
    )

    print(
        "Failed CSV validation: "
        f"{(~df_phase2_export_validation['flag_export_valid']).sum():,}"
    )

    assert df_phase2_export_validation[
        "flag_export_valid"
    ].all()

else:
    df_phase2_exports = pd.DataFrame(columns=['filename','relative_filepath','format','rows','columns','index_exported','size_bytes','size_mib','category'])
    df_phase2_export_validation = pd.DataFrame({'flag_export_valid': pd.Series(dtype=bool)})

# Original notebook cell 100
PHASE2_CHECKPOINT_DATAFRAMES = {
    # filesystem inventory foundational DataFrames
    "df_files": df_files,
    "df_image_files": df_image_files,
    "df_metadata_files": df_metadata_files,
    "df_ship_xml": df_ship_xml,
    "df_documentation": df_documentation,

    # inventory primary DataFrames
    **PHASE2_DATAFRAMES,

    # inventory supplementary DataFrames
    "df_expected_image_slots": df_expected_image_slots,
    "df_observed_image_slots": df_observed_image_slots,
    "df_observation_slot_validation": (
        df_observation_slot_validation
    ),

    # inventory export validation
    "df_phase2_dataframe_summary": (
        df_phase2_dataframe_summary
    ),
    "df_phase2_exports": df_phase2_exports,
    "df_phase2_export_validation": (
        df_phase2_export_validation
    ),
}

# Package DataFrames, reports, and checkpoint metadata
phase2_checkpoint = {
    "checkpoint_version": "1.0",

    "phase": 2,

    "phase_name": (
        "SAR Product Identification "
        "and Filename Decomposition"
    ),

    "created_utc": datetime.now(
        timezone.utc
    ).isoformat(),

    "pandas_version": pd.__version__,

    "dataframes": PHASE2_CHECKPOINT_DATAFRAMES,

    "reports": {
        name: dataframe
        for name, (dataframe, _) in PHASE2_REPORTS.items()
    },

    "configuration": {
        "code_root": str(CODE_ROOT),
        "data_root": str(DATA_ROOT),
        "output_root": str(OUTPUT_ROOT),

        "reference_policy": _run_config.reference_policy,
        "reference_profile": _run_config.reference_profile,
        "canonical_inventory": _run_config.canonical_inventory,
        "export_csv": _run_config.export_csv,
        "dataset_paths": {
            name: str(path)
            for name, path in DATASET_PATHS.items()
        },
    },
}

PHASE2_CHECKPOINT_FILE = (
    PHASE2_CHECKPOINT_ROOT
    / "opensarship_inventory.json.gz"
)

write_checkpoint(
    phase2_checkpoint,
    PHASE2_CHECKPOINT_FILE,
    compression="gzip",
)

print(f"Checkpoint saved: {PHASE2_CHECKPOINT_FILE}")

print(
    "Checkpoint DataFrames: "
    f"{len(phase2_checkpoint['dataframes'])}"
)

print(
    "Checkpoint reports: "
    f"{len(phase2_checkpoint['reports'])}"
)

print(
    "Compressed checkpoint size: "
    f"{PHASE2_CHECKPOINT_FILE.stat().st_size / 1024**2:.3f} MiB"
)

# Original notebook cell 101
# Reload the locally generated checkpoint
phase2_checkpoint_test = read_checkpoint(
    PHASE2_CHECKPOINT_FILE,
    compression="gzip",
)

checkpoint_validation_records = []

for category in ["dataframes", "reports"]:

    for name, original_df in phase2_checkpoint[
        category
    ].items():

        restored_df = phase2_checkpoint_test[
            category
        ][name]

        validation = {
            "category": category,
            "dataframe": name,
            "original_rows": len(original_df),
            "restored_rows": len(restored_df),
            "flag_exact_match": False,
            "error": None,
        }

        try:
            pd.testing.assert_frame_equal(
                original_df,
                restored_df,
                check_dtype=True,
                check_exact=True,
            )

            validation["flag_exact_match"] = True

        except AssertionError as error:

            validation["error"] = str(error)

        checkpoint_validation_records.append(
            validation
        )


df_checkpoint_validation = pd.DataFrame(
    checkpoint_validation_records
)

print(
    "Checkpoint objects validated: "
    f"{len(df_checkpoint_validation)}"
)

print(
    "Exact DataFrame matches: "
    f"{df_checkpoint_validation['flag_exact_match'].sum()}"
)

print(
    "Checkpoint validation failures: "
    f"{(~df_checkpoint_validation['flag_exact_match']).sum()}"
)

display(
    df_checkpoint_validation.loc[
        ~df_checkpoint_validation["flag_exact_match"]
    ]
)

assert df_checkpoint_validation[
    "flag_exact_match"
].all()

# Release duplicate checkpoint objects from memory
del phase2_checkpoint_test
del restored_df

# Original notebook cell 102
phase2_manifest = {
    "phase": 2,

    "phase_name": (
        "SAR Product Identification "
        "and Filename Decomposition"
    ),

    "created_utc": datetime.now(
        timezone.utc
    ).isoformat(),

    "pandas_version": pd.__version__,

    "dataset_roots": {
        name: str(path)
        for name, path in DATASET_PATHS.items()
    },

    "inventory_statistics": {
        "filesystem_records": len(df_files),

        "sentinel1_products": len(df_scenes),

        "data_take_groups": len(df_data_take_groups),

        "candidate_product_pairs": len(df_scene_pairs),

        "strong_grd_slc_candidates": len(
            df_grd_slc_candidates
        ),

        "product_specific_observations": len(
            df_observations
        ),

        "acquisition_centric_images": len(df_images),

        "standalone_uint8_images": len(df_uint8),

        "standalone_filename_groups": len(
            df_uint8_filename_groups
        ),

        "supported_standalone_associations": int(
            df_uint8_associations["association_status"]
            .eq("supported_candidate")
            .sum()
        ),

        "structurally_complete_observations": int(
            df_observations[
                "flag_observation_structurally_complete"
            ].sum()
        ),
    },

    "validation_statistics": {
        "csv_files_exported": len(df_phase2_exports),

        "csv_files_validated": int(
            df_phase2_export_validation[
                "flag_export_valid"
            ].sum()
        ),

        "checkpoint_objects_validated": len(
            df_checkpoint_validation
        ),

        "checkpoint_exact_matches": int(
            df_checkpoint_validation[
                "flag_exact_match"
            ].sum()
        ),
    },

    "checkpoint": {
        "relative_filepath": (
            PHASE2_CHECKPOINT_FILE.relative_to(
                PHASE2_OUTPUT_ROOT
            ).as_posix()
        ),

        "size_bytes": (
            PHASE2_CHECKPOINT_FILE.stat().st_size
        ),

        "dataframe_count": len(
            phase2_checkpoint["dataframes"]
        ),

        "report_count": len(
            phase2_checkpoint["reports"]
        ),
    },

    "csv_exports": df_phase2_exports.to_dict(
        orient="records"
    ),

    "research_status": {
        "filesystem_inventory_complete": True,
        "filename_decomposition_complete": True,
        "structural_validation_complete": True,
        "preliminary_acquisition_grouping_complete": True,

        "xml_metadata_ingestion_complete": False,
        "image_content_verification_complete": False,
        "standalone_integer_semantics_verified": False,
        "cross_product_redundancy_verified": False,
        "physical_vessel_identity_verified": False,
        "experimental_splits_generated": False,
    },
}

PHASE2_MANIFEST_FILE = (
    PHASE2_OUTPUT_ROOT / "export_manifest.json"
)

with open(
    PHASE2_MANIFEST_FILE,
    "w",
    encoding="utf-8",
) as file:

    json.dump(
        phase2_manifest,
        file,
        indent=4,
        ensure_ascii=False,
    )

print(f"Export manifest saved: {PHASE2_MANIFEST_FILE}")

display(
    pd.DataFrame.from_dict(
        phase2_manifest["inventory_statistics"],
        orient="index",
        columns=["count"],
    )
)
