"""Versioned, independently readable observation-level TRAIN/TEST Parquet inputs."""
from __future__ import annotations
from collections import defaultdict
from datetime import date, datetime
import hashlib
import json
import math
import re
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd

from . import acquisition as acq
from .pipeline import load_tables, sha256_file, _verify_checkpoint
from .layout import read_split_lock
from .storage import _encode, _decode
from .runtime import progress

VERSION = "0.4.0"
SCHEMA = "opensarship-split-parquet-v1"
SPLITS = ("train", "test")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def plain(value):
    """Portable JSON values: preserve nulls, exact scalar numbers and nested evidence."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, np.generic):
        return plain(value.item())
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, np.ndarray)):
        return [plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return [plain(v) for v in sorted(value, key=repr)]
    # Preserve other unusual checkpoint types in the existing tagged codec.
    return _encode(value)


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_manifest(directory, schema, *, only=None):
    directory = Path(directory)
    manifest = read_json(directory/"manifest.json")
    require(manifest["schema"] == schema, "Unexpected artifact schema")
    require(manifest["identity_sha256"] == digest(manifest["identity"]), "Manifest identity mismatch")
    require(directory.name == manifest["identity_sha256"], "Version directory identity mismatch")
    names=set(manifest["files"]) if only is None else set(only)
    require(names<=set(manifest["files"]), "Requested file absent from manifest")
    for name in names:
        expected=manifest["files"][name]
        require(Path(name).name == name and name not in (".", "..", "manifest.json"), "Unsafe manifest file name")
        p = directory/name
        require(p.is_file() and not p.is_symlink() and sha256_file(p) == expected, f"Artifact hash mismatch: {name}")
    if only is None:
        require({p.name for p in directory.iterdir()} == set(manifest["files"])|{"manifest.json"}, "Unexpected/missing version files")
    return manifest


def membership_digest(ids):
    return digest(sorted(ids))


def validate_split(tables, lock):
    obs, images, split = (tables[k] for k in ("df_experimental_observations", "df_experimental_images", "df_experimental_splits"))
    for frame,key in ((obs,"observation_id"),(images,"image_id"),(split,"observation_id")):
        require(frame[key].notna().all() and frame[key].is_unique, "Duplicate or missing "+key)
    require(set(obs.observation_id) == set(split.observation_id) == set(images.observation_id), "Incomplete observation/image membership")
    assignment = split.set_index("observation_id").split
    require(set(assignment) == set(SPLITS), "Expected TRAIN and TEST")
    for frame in (obs,images):
        require(frame.split.eq(frame.observation_id.map(assignment)).fillna(False).all(), "Image/observation partition mismatch")
    ids = set(assignment.index[assignment.eq("test")])
    require(ids == set(lock["test_observation_ids"]) and len(ids) == lock["config"]["test_observations"], "Frozen membership differs")
    ready = tables["df_phase10_readiness"]
    require(not ready.empty and ready.flag_matches_target.notna().all() and ready.flag_matches_target.eq(True).all(), "Benchmark not structurally ready")
    leak = tables["df_split_leakage_audit"]
    required = leak.loc[leak.flag_required.eq(True)]
    require(not required.empty and required.cross_split_groups.eq(0).all(), "Required leakage checks failed")
    for key in ("canonical_observation_id","vessel_candidate_group_id","protocol_component_id"):
        require(obs[key].notna().all() and obs.groupby(key).split.nunique().le(1).all(), f"Cross-split {key}")
    return assignment


def _records(frame):
    return {r["image_id"]: plain(r) for r in frame.to_dict("records")}


def assemble_partition_frame(tables, compiled_images, characteristics, taxonomy, reconstruction, data_root, *, geometry=None, channel_stats=None):
    """One row per observation; full image catalog as a nested per-observation column.

    Keep all Phase 10 observation columns, all taxonomy columns, full reconstruction,
    all physical image fields from Phases 7/8/10 and dual-view records. Shared fields
    are namespaced instead of overwritten. No target or metadata is silently dropped.
    """
    data_root = Path(data_root).resolve()
    obs = tables["df_experimental_observations"].copy()
    images = tables["df_experimental_images"]
    assert obs.observation_id.is_unique
    for frame in (taxonomy,reconstruction):
        require(frame.observation_id.is_unique and set(frame.observation_id)==set(obs.observation_id), "Enhancement join coverage mismatch")
    require(not set(obs.columns).intersection(set(taxonomy.columns)-{"observation_id"}), "Taxonomy column collision")
    obs=obs.merge(taxonomy,on="observation_id",validate="one_to_one")
    rec = {r["observation_id"]:plain(r) for r in reconstruction.to_dict("records")}
    obs["reconstruction_record"]=obs.observation_id.map(rec)
    from .angle_math import bow_orientation
    obs["derived_sar_image_orientation_deg"]=[bow_orientation(row) for row in obs.to_dict("records")]
    for field in ("ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m"):
        obs["recovered_"+field]=[r["static_attributes"][field]["completed"]["value"] if r["static_attributes"][field]["completed"]["provenance"]=="same_vessel_observed_donors" else None for r in obs["reconstruction_record"]]
    for namespace in ("ais","marinetraffic"):
        for level in ("category","type"):
            obs["recovered_"+namespace+"_taxonomy_"+level]=[(r["taxonomy"]["completed"][namespace]["classification"] or {}).get(level) if r["taxonomy"]["completed"][namespace]["provenance"]=="same_vessel_observed_donors" else None for r in obs["reconstruction_record"]]
    comp, char = _records(compiled_images), _records(characteristics)
    require(set(comp)==set(char)==set(images.image_id), "Physical image catalog coverage mismatch")
    geom=_records(geometry) if geometry is not None else {}
    channels=defaultdict(list)
    if channel_stats is not None:
        for record in channel_stats.to_dict("records"):
            channels[record["image_id"]].append(plain(record))
    require(not geom or set(geom)==set(comp), "Image geometry coverage mismatch")
    require(set(channels)<=set(comp), "Channel statistics refer to unknown images")
    by_obs=defaultdict(list)
    for row in progress(images.sort_values("image_id").to_dict("records"),desc="Assembling complete image catalog"):
        iid,oid=row["image_id"],row["observation_id"]
        require(comp[iid]["observation_id"]==char[iid]["observation_id"]==oid, "Image association mismatch")
        # Store an explicit relocatable path alongside all historical fields.
        path=Path(row["filepath"]).resolve()
        require(path.is_relative_to(data_root) and path.is_file(), "Image path outside canonical dataset or missing")
        by_obs[oid].append({"image_id":iid,"path":path.relative_to(data_root).as_posix(),
                            "benchmark":plain(row),"compiled":comp[iid],"characterization":char[iid],
                            "geometry":geom.get(iid),"channel_statistics":channels[iid]})
    dual=defaultdict(list)
    for row in tables["df_experimental_dual_views"].to_dict("records"):
        dual[row["observation_id"]].append(plain(row))
    for oid, records in by_obs.items():
        require(set(rec[oid]["image_ids"])=={r["image_id"] for r in records}, "Reconstruction image coverage mismatch")
    obs["image_records"]=obs.observation_id.map(by_obs)
    obs["dual_view_records"]=[dual[oid] for oid in obs.observation_id]
    return obs.sort_values("observation_id").reset_index(drop=True)


def parquet_table(frame):
    """Arrow types for homogeneous scalar fields; canonical JSON for heterogeneous fields.

    The JSON column list is recorded in the manifest. All source columns are retained;
    nulls are standardized to null, timestamps ISO-8601, tuples to lists.
    """
    import pyarrow as pa
    arrays, json_cols = {}, []
    for col in frame.columns:
        values=[plain(v) for v in frame[col]]
        types={type(v) for v in values if v is not None}
        if not types or types=={str}:
            arrays[col]=pa.array(values,type=pa.string())
        elif types=={bool}:
            arrays[col]=pa.array(values,type=pa.bool_())
        elif types=={int} and all(-(2**63)<=v<2**63 for v in values if v is not None):
            arrays[col]=pa.array(values,type=pa.int64())
        elif types=={float}:
            arrays[col]=pa.array(values,type=pa.float64())
        else:
            json_cols.append(col)
            arrays[col]=pa.array([canonical(v) if v is not None else None for v in values],type=pa.large_string())
    return pa.table(arrays),json_cols


def read_partition(directory, split):
    """Verify artifact bytes and decode the documented JSON columns to Python values."""
    import pyarrow.parquet as pq
    require(split in (*SPLITS,"all"),"Unknown split")
    directory=Path(directory)
    name=split+".parquet"
    manifest=verify_manifest(directory,SCHEMA,only=[name])
    require((manifest["identity"].get("input_mode","split")=="enhancements") == (split=="all"),"Input mode differs from partition")
    frame=pq.read_table(directory/name).to_pandas(types_mapper=pd.ArrowDtype)
    for col in manifest["json_columns"]:
        frame[col]=[json.loads(v) if isinstance(v,str) else None for v in frame[col]]
    require(len(frame)==manifest["counts"][split]["observations"] and frame.observation_id.is_unique, "Partition row count/identity mismatch")
    require(frame.split.eq(split).fillna(False).all(), "Wrong split in partition file")
    require(membership_digest(frame.observation_id.tolist())==manifest["counts"][split]["membership_sha256"], "Partition membership mismatch")
    return frame,manifest


def filter_omitted(frame,omission_obs,omission_images):
    """Physical audit rows remain in Phase 10, but only eligible exports train."""
    require(set(frame.observation_id)==set(omission_obs.observation_id),"Omission observation linkage differs")
    omitted=set(omission_obs.loc[omission_obs.flag_observation_omitted,"observation_id"])
    image_omitted=set(omission_images.loc[omission_images.flag_image_omitted,"image_id"])
    result=frame.loc[~frame.observation_id.isin(omitted)].copy()
    result["image_records"]=[[im for im in records if im["image_id"] not in image_omitted and im["benchmark"].get("flag_image_usable") is True] for records in result.image_records]
    result=result.loc[result.image_records.map(bool)].copy()
    for idx,row in result.iterrows():
        ids={im["image_id"] for im in row["image_records"]}
        result.at[idx,"dual_view_records"]=[v for v in row["dual_view_records"] if v["image_id_1"] in ids and v["image_id_2"] in ids]
    return result.reset_index(drop=True)


def assemble_enhanced_frame(root,cfg,tables,orientation_dir,orientation,omission_obs,omission_images):
    """Assemble exactly the same enhancement lineage for both input modes."""
    from . import source_taxonomies as tax, observation_reconstruction as rec
    tax_df=tax.load_vessel_taxonomy_labels(root)
    rec_df=rec.load_observation_reconstruction(root)
    comp=load_tables(cfg,7,["df_compiled_images"])["df_compiled_images"]
    characterization=load_tables(cfg,8,["df_image_characteristics","df_image_geometry","df_image_channel_statistics"])
    frame=assemble_partition_frame(tables,comp,characterization["df_image_characteristics"],tax_df,rec_df,cfg.data_root,
                                   geometry=characterization["df_image_geometry"],channel_stats=characterization["df_image_channel_statistics"])
    require(set(orientation.observation_id)==set(frame.observation_id),"Orientation enhancement observation coverage differs")
    lookup={r["observation_id"]:plain(r) for r in orientation.to_dict("records")}
    frame["orientation_record"]=frame.observation_id.map(lookup)
    label_omissions={r["observation_id"]:json.loads(r["label_omissions_json"]) for r in omission_obs.to_dict("records")}
    frame["label_omissions"]=frame.observation_id.map(label_omissions)
    crop_rows=pd.read_parquet(orientation_dir/"image_orientation_eligibility.parquet")
    crop_lookup=_records(crop_rows)
    require(set(crop_lookup)==set(omission_images.image_id),"Crop registration image linkage differs")
    frame["image_records"]=[[dict(im,crop_registration=crop_lookup[im["image_id"]]) for im in images] for images in frame.image_records]
    frame=filter_omitted(frame,omission_obs,omission_images)
    return frame


def export_partitions(root,cfg,tables):
    import pyarrow
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from . import source_taxonomies as tax, observation_reconstruction as rec
    from .preparation import REFERENCE
    root=Path(root).resolve()
    receipt=_verify_checkpoint(cfg,10)
    lock_path=cfg.checkpoint(10).parent/"static_split_lock.json"
    lock=read_split_lock(lock_path)
    assignment=validate_split(tables,lock)
    taxpath=root/"enhancements/metadata/vessel_taxonomy"/("v"+tax.VERSION)/"manifest.json"
    recpath=root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"
    from .orientation_enhancements import load_orientation
    orientation_dir,orientation=load_orientation(root,cfg)
    from .omitted_observations import load_omissions
    omission_dir,omission_obs,omission_images=load_omissions(root,cfg)
    omission_sha=sha256_file(omission_dir/"manifest.json")
    require(lock["config"].get("omissions_manifest_sha256")==omission_sha,"Split policy does not match current omissions")
    identity={"schema":SCHEMA,"version":VERSION,"split_version":cfg.benchmark_version,
              "orientation_manifest_sha256":sha256_file(orientation_dir/"manifest.json"),
              "omissions_manifest_sha256":omission_sha,
              "split_lock_sha256":sha256_file(lock_path),"test_membership_sha256":membership_digest(lock["test_observation_ids"]),
              "phase10_sha256":receipt["checkpoint_sha256"],"reference_sha256":sha256_file(root/REFERENCE),
              "taxonomy_version":tax.VERSION,"taxonomy_manifest_sha256":sha256_file(taxpath),
              "reconstruction_version":rec.VERSION,"reconstruction_manifest_sha256":sha256_file(recpath),
              "generator_sha256":sha256_file(Path(__file__)),"pyarrow_version":pyarrow.__version__}
    key=digest(identity)
    parent=root/"outputs/experimental_split"/("v"+VERSION)/cfg.benchmark_version
    parent.mkdir(parents=True,exist_ok=True)
    dest=parent/key
    if dest.exists():
        verify_manifest(dest,SCHEMA)
        print(f"Verified existing versioned TRAIN/TEST exports:\n\n{dest.resolve()}\n",flush=True)
        return dest
    frame=assemble_enhanced_frame(root,cfg,tables,orientation_dir,orientation,omission_obs,omission_images)
    require(set(frame.loc[frame.split.eq("test"),"observation_id"])==set(lock["test_observation_ids"]),"Omitted or unusable TEST observation")
    table,json_cols=parquet_table(frame)
    counts={}
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product"
        stage.mkdir()
        for split in SPLITS:
            sub=table.filter(pc.equal(table["split"],split))
            path=stage/(split+".parquet")
            pq.write_table(sub,path,compression="zstd",row_group_size=512)
            require(pq.read_table(path).equals(sub), "Parquet round-trip mismatch")
            members=frame.loc[frame.split.eq(split),"observation_id"].tolist()
            image_count=sum(len(records) for records in frame.loc[frame.split.eq(split),"image_records"])
            counts[split]={"observations":len(sub),"images":image_count,"membership_sha256":membership_digest(members)}
            require(len(sub)==len(members), "Partition export count mismatch")
        (stage/"static_split_lock.json").write_bytes(lock_path.read_bytes())
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":key,
                   "counts":counts,"json_columns":json_cols,"columns":list(frame.columns),
                   "audit_assignment_observations":len(assignment),"export_omitted_observations":len(assignment)-len(frame),
                   "files":{p.name:sha256_file(p) for p in stage.iterdir()},
                   "data_root_convention":"paths are relative to canonical dataset/; historical absolute paths retained for audit only"})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print(f"Versioned TRAIN/TEST exports:\n\n{dest.resolve()}\n",flush=True)
    return dest


def latest_partition(root,split_version="v1"):
    """Resolve an unambiguous version; never silently select a different source fingerprint."""
    require(re.fullmatch(r"(?:split_)?v[1-9][0-9]*",split_version) is not None,"Invalid split version")
    parent=Path(root)/"outputs/experimental_split"/("v"+VERSION)/split_version
    import pyarrow
    candidates=[]
    if parent.is_dir():
        for p in sorted(parent.iterdir()):
            if p.is_dir() and not p.name.startswith(".") and (p/"manifest.json").is_file():
                identity=read_json(p/"manifest.json")["identity"]
                if identity["generator_sha256"]==sha256_file(Path(__file__)) and identity["pyarrow_version"]==pyarrow.__version__:
                    candidates.append(p)
    require(len(candidates)==1, f"Expected exactly one input product for {split_version}; specify --input-dir explicitly (found {len(candidates)})")
    return candidates[0]
