"""Upstream measurement view from prepared checkpoints and verified metadata.

The all partition is a physical adapter for the existing geometry kernels.
Its membership never defines the VTOR population. Keep the old unsplit producer
frozen as an independent comparator until the consumer migration.
"""
import json
from pathlib import Path
import re
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, observation_reconstruction as rec, source_taxonomies as tax
from .omitted_observations import load_omissions
from .orientation_enhancements import load_orientation
from .pipeline import load_tables, sha256_file, _verify_checkpoint
from .preparation import REFERENCE
from .research_catalog import mask, numeric, research_image_catalog
from .split_exports import (SCHEMA, assemble_enhanced_frame, digest, membership_digest,
                            parquet_table, require, verify_manifest, write_json)

POLICY = dict(min_image_area=16, exclude_constant_images=True, exclude_gray_low_information=True)


def assemble(root, cfg, orientation_dir, orientation, targets, images):
    source = load_tables(cfg, 7, ["df_compiled", "df_compiled_images"])
    physical = source["df_compiled_images"]
    eda = load_tables(cfg, 9, ["df_phase9_observation_eda"])["df_phase9_observation_eda"]
    obs = source["df_compiled"].merge(eda, on="observation_id", validate="one_to_one")
    require(len(obs) == len(eda) == len(source["df_compiled"]) == len(targets)
            and set(obs.observation_id) == set(targets.observation_id), "Target coverage differs")
    require(len(physical) == len(images) == len(set(images.image_id))
            and set(physical.image_id) == set(images.image_id), "Image coverage differs")
    excluded = targets.loc[targets.flag_observation_omitted, "observation_id"]
    usable = numeric(obs.patch_area_px).gt(1) & ~obs.observation_id.isin(excluded)
    obs["flag_experiment_observation_usable"] = usable
    obs["eligible_sar_manual_length"] = usable & mask(obs.flag_task_sar_manual_length_candidate)
    obs["split"] = "all"
    data = load_tables(cfg, 8, ["df_image_characteristics", "df_image_research_eligibility"])
    catalog = research_image_catalog(obs, physical, data["df_image_characteristics"],
                                     data["df_image_research_eligibility"],
                                     set(images.loc[images.flag_image_omitted, "image_id"]), dict(POLICY))
    catalog["split"] = "all"
    tables = dict(df_experimental_observations=obs, df_experimental_images=catalog,
                  df_experimental_dual_views=pd.DataFrame(columns=["observation_id", "image_id_1", "image_id_2"]))
    return assemble_enhanced_frame(root, cfg, tables, orientation_dir, orientation, targets, images)


def cohort(directory):
    """Stream image IDs and source bindings without holding all nested evidence in memory."""
    manifest = verify_manifest(directory, SCHEMA)
    expected = manifest["counts"]["all"]
    targets, images, slc = set(), {}, {}
    with pq.ParquetFile(directory/"all.parquet") as source:
        require(source.schema_arrow.names == manifest["columns"], "Measurement schema differs")
        for batch in source.iter_batches(128, columns=["observation_id", "split", "product_type", "image_records"]):
            for row in batch.to_pylist():
                oid = row["observation_id"]
                require(oid and oid not in targets and row["split"] == "all", "Invalid measurement target")
                targets.add(oid)
                records = json.loads(row["image_records"])
                require(records, "Measurement target lacks images")
                for im in records:
                    key = im["image_id"]
                    require(key and key not in images and im["compiled"]["observation_id"] == oid,
                            "Duplicate or mislinked measurement image")
                    images[key] = (oid, im["compiled"]["file_sha256"])
                    if row["product_type"] == "SLC":
                        slc[key] = images[key]
    require(targets and len(targets) == expected["observations"] and len(images) == expected["images"]
            and membership_digest(targets) == expected["membership_sha256"], "Measurement membership differs")
    return dict(targets=len(targets), images=len(images), target_ids=membership_digest(targets),
                image_ids=membership_digest(images)), slc


def build(root, cfg, version):
    require(re.fullmatch(r"(?:unsplit_)?v[1-9][0-9]*", version), "Invalid enhancement version")
    orientation_dir, orientation = load_orientation(root, cfg)
    omission_dir, targets, images = load_omissions(root, cfg)
    metadata = root/"enhancements/metadata"
    identity = dict(schema=SCHEMA, input_mode="enhancements", role="vtor_measurements_v1",
                    enhancement_version=version, policy=POLICY, pyarrow=pa.__version__, pandas=pd.__version__,
                    reference_sha256=sha256_file(root/REFERENCE),
                    phase_checkpoints={str(i): _verify_checkpoint(cfg, i)["checkpoint_sha256"] for i in (7, 8, 9)},
                    orientation_manifest_sha256=sha256_file(orientation_dir/"manifest.json"),
                    omissions_manifest_sha256=sha256_file(omission_dir/"manifest.json"),
                    taxonomy_manifest_sha256=sha256_file(metadata/"vessel_taxonomy"/("v"+tax.VERSION)/"manifest.json"),
                    reconstruction_manifest_sha256=sha256_file(metadata/"observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"),
                    generators={name: sha256_file(Path(__file__).with_name(name)) for name in
                                ("measurement_inputs.py", "research_catalog.py", "split_exports.py", "angle_math.py")})
    parent = acq.filesystem_path(root/"enhancements/vtor/measurements"/version)
    dest = parent/digest(identity)
    if dest.exists():
        verify_manifest(dest, SCHEMA)
        return dest
    frame = assemble(root, cfg, orientation_dir, orientation, targets, images)
    require(len(frame) and frame.observation_id.is_unique, "Invalid measurement frame")
    counts = dict(observations=len(frame), images=sum(map(len, frame.image_records)),
                  membership_sha256=membership_digest(frame.observation_id))
    table, columns = parquet_table(frame)
    del frame
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp)/dest.name
        stage.mkdir()
        pq.write_table(table, stage/"all.parquet", compression="zstd", row_group_size=512)
        require(pq.read_table(stage/"all.parquet").equals(table), "Measurement round-trip differs")
        write_json(stage/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                   counts={"all": counts}, json_columns=columns, columns=table.column_names,
                   files={"all.parquet": sha256_file(stage/"all.parquet")}))
        verify_manifest(stage, SCHEMA)
        acq.publish_directory(stage, dest)
    return dest
