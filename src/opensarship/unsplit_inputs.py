"""Build a named, unsplit VQA input from current verified enhancements (no Phase 10)."""
from pathlib import Path
import re
import tempfile
import pandas as pd
from . import acquisition as acq
from .pipeline import load_tables, sha256_file, _verify_checkpoint
from .preparation import latest_prepared, REFERENCE
from . import source_taxonomies as tax, observation_reconstruction as rec
from .orientation_enhancements import load_orientation
from .omitted_observations import load_omissions
from .research_catalog import research_image_catalog, mask, numeric
from .split_exports import (SCHEMA, VERSION, assemble_enhanced_frame, parquet_table,
                            digest, membership_digest, require, verify_manifest, write_json)

def build_unsplit_inputs(root, enhancement_version="v1"):
    """A name groups content-addressed snapshots, not mutable or historical label selection."""
    require(isinstance(enhancement_version,str) and re.fullmatch(r"(?:unsplit_)?v[1-9][0-9]*",enhancement_version) is not None,"Invalid enhancement version")
    import pyarrow
    import pyarrow.parquet as pq
    root=Path(root).resolve()
    cfg,_,_=latest_prepared(root)
    orientation_dir,orientation=load_orientation(root,cfg)
    omission_dir,omission_obs,omission_images=load_omissions(root,cfg)
    identity={"schema":SCHEMA,"version":VERSION,"input_mode":"enhancements","enhancement_version":enhancement_version,
              "orientation_manifest_sha256":sha256_file(orientation_dir/"manifest.json"),
              "omissions_manifest_sha256":sha256_file(omission_dir/"manifest.json"),
              "taxonomy_manifest_sha256":sha256_file(root/"enhancements/metadata/vessel_taxonomy"/("v"+tax.VERSION)/"manifest.json"),
              "reconstruction_manifest_sha256":sha256_file(root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"),
              "phase_checkpoints":{str(p):_verify_checkpoint(cfg,p)["checkpoint_sha256"] for p in (7,8,9)},
              "reference_sha256":sha256_file(root/REFERENCE),
              "generator_sha256":sha256_file(Path(__file__)),
              "catalog_sha256":sha256_file(Path(__file__).with_name("research_catalog.py")),
              "assembler_sha256":sha256_file(Path(__file__).with_name("split_exports.py")),
              "pyarrow_version":pyarrow.__version__}
    parent=root/"enhancements/vqa_inputs"/enhancement_version
    dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA)
        print(f"Verified unsplit input:\n\n{dest.resolve()}\n",flush=True)
        return dest
    t=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    D=t["df_compiled"].merge(load_tables(cfg,9,["df_phase9_observation_eda"])["df_phase9_observation_eda"],on="observation_id",validate="one_to_one")
    M=t["df_compiled_images"]
    c=load_tables(cfg,8,["df_image_characteristics","df_image_research_eligibility"])
    require(set(D.observation_id)==set(omission_obs.observation_id) and set(M.image_id)==set(omission_images.image_id),"Omission population mismatch")
    D["flag_experiment_observation_usable"]=numeric(D.patch_area_px).gt(1)&~D.observation_id.isin(omission_obs.loc[omission_obs.flag_observation_omitted,"observation_id"])
    D["eligible_sar_manual_length"]=D.flag_experiment_observation_usable&mask(D.flag_task_sar_manual_length_candidate)
    D["split"]="all"
    I=research_image_catalog(D,M,c["df_image_characteristics"],c["df_image_research_eligibility"],
        set(omission_images.loc[omission_images.flag_image_omitted,"image_id"]),
        {"min_image_area":16,"exclude_constant_images":True,"exclude_gray_low_information":True})
    I["split"]="all"
    # No dual-view training artifact or benchmark assignment is needed for VQA.
    tables={"df_experimental_observations":D,"df_experimental_images":I,
            "df_experimental_dual_views":pd.DataFrame(columns=["observation_id","image_id_1","image_id_2"])}
    frame=assemble_enhanced_frame(root,cfg,tables,orientation_dir,orientation,omission_obs,omission_images)
    require(len(frame)>0 and frame.observation_id.is_unique,"Empty or duplicate unsplit input")
    table,json_cols=parquet_table(frame)
    parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pq.write_table(table,stage/"all.parquet",compression="zstd",row_group_size=512)
        require(pq.read_table(stage/"all.parquet").equals(table),"Unsplit input round-trip differs")
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "counts":{"all":{"observations":len(frame),"images":sum(map(len,frame.image_records)),
                             "membership_sha256":membership_digest(frame.observation_id.tolist())}},
            "json_columns":json_cols,"columns":list(frame.columns),"files":{"all.parquet":sha256_file(stage/"all.parquet")},
            "audit_assignment_observations":len(D),"export_omitted_observations":len(D)-len(frame)})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print(f"Unsplit VQA input:\n\n{dest.resolve()}\n",flush=True)
    return dest
