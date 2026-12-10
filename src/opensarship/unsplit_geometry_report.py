"""Report-only adapter for the unsplit observation population.

Uses the existing upstream fitted geometry unchanged. Kept separate from
image_geometry.py because that module's source hash is part of the enhancement
identity; reporting-only edits must not invalidate the verified baseline.
"""
from collections import Counter
from pathlib import Path
import tempfile
import numpy as np
import pandas as pd
import scipy
from . import acquisition as acq, image_geometry as geo
from .image_geometry import SCHEMA, VERSION, POLICY, FIELDS, compatible_image_count, circular_error
from .pipeline import sha256_file
from .split_exports import SCHEMA as INPUT_SCHEMA, digest, read_partition, require, verify_manifest, plain, read_json, write_json

def summarize_unsplit(records,scenes,field_coverage):
    result={"scene_count":len(scenes),"corner_models_resolved":sum(r["corner_model_resolved"] for r in scenes),
            "corner_controls_available":sum(r["corner_controls_available"] for r in scenes),
            "field_coverage":field_coverage,"partitions":{}}
    for split in ("all",):
        rows=[r for r in records if r["split"]==split]
        reasons=Counter(r["status"] for r in rows)
        values={"observations":len(rows),"valid_controls":len(rows)-reasons["invalid_control"],
                "candidate_geometry":reasons["candidate"],
                "grd_candidates":sum(r["status"]=="candidate" and r["product_type"]=="GRD" for r in rows),
                "slc_candidates":sum(r["status"]=="candidate" and r["product_type"]=="SLC" for r in rows),
                "north_available":sum(r["north_available"] for r in rows)}
        for k in ("compatible_images","candidate_heading_images","candidate_course_images"):
            values[k]=sum(r[k] for r in rows)
        for field,key in (("manual_heading_error_deg","manual_heading_median_error_deg"),
                          ("manual_heading_axial_error_deg","manual_heading_median_axial_error_deg"),
                          ("north_metadata_error_deg","north_metadata_median_error_deg"),
                          ("north_metadata_reflected_error_deg","north_metadata_median_reflected_error_deg")):
            v=[r[field] for r in rows if field in r]
            if v: values[key]=float(np.median(v))
            if field=="manual_heading_error_deg": values["manual_heading_comparisons"]=len(v)
        candidates=[r for r in rows if r["status"]=="candidate"]
        for field,key in (("target_error_px","candidate_median_target_error_px"),
                          ("median_loo_error_px","candidate_median_loo_error_px"),
                          ("p90_loo_error_px","candidate_median_p90_loo_error_px"),
                          ("corner_direction_error_deg","candidate_median_corner_direction_error_deg")):
            if candidates: values[key]=float(np.median([r[field] for r in candidates]))
        require(sum(reasons.values())==len(rows),"Geometry coverage mismatch")
        result["partitions"][split]={"metrics":values,"reasons":dict(reasons)}
    return result


def build_unsplit_geometry(root,input_dir):
    import pyarrow
    import pyarrow.parquet as pq
    root=Path(root); input_dir=Path(input_dir)
    source=verify_manifest(input_dir,INPUT_SCHEMA)
    require(source["identity"].get("input_mode")=="enhancements","Expected unsplit enhancement input")
    identity={"schema":SCHEMA,"version":VERSION,"input_identity_sha256":source["identity_sha256"],
              "input_manifest_sha256":sha256_file(input_dir/"manifest.json"),"policy":POLICY,
              "generator_sha256":sha256_file(Path(__file__)),"geometry_helper_sha256":sha256_file(Path(geo.__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),"pyarrow_version":pyarrow.__version__,
              "numpy_version":np.__version__,"scipy_version":scipy.__version__,"pandas_version":pd.__version__}
    parent=root/"reports/geometry_analysis"/("v"+VERSION)
    parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA);return dest
    frames=[read_partition(input_dir,"all")[0]]
    frame=pd.concat(frames,ignore_index=True).sort_values("observation_id")
    require(frame.observation_id.is_unique,"Duplicate control observation")
    coverage={k:int(frame[k].notna().sum()) if k in frame else 0 for k in FIELDS}
    if "orientation_manifest_sha256" in source["identity"]:
        # Filtered partitions are not a new control-point population. Reuse the
        # verified pre-split fit, and attach only partition-dependent diagnostics.
        from .orientation_enhancements import SCHEMA as ORIENTATION_SCHEMA
        matches=[d for d in (root/"enhancements/metadata/vessel_orientation").glob("v*/*")
                 if (d/"manifest.json").is_file() and sha256_file(d/"manifest.json")==source["identity"]["orientation_manifest_sha256"]]
        require(len(matches)==1,"Upstream orientation manifest unavailable")
        verify_manifest(matches[0],ORIENTATION_SCHEMA)
        raw=pq.read_table(matches[0]/"geometry_candidates.parquet").to_pylist()
        lookup={r["observation_id"]:plain(r) for r in raw}
        require(len(raw)==len(lookup),"Duplicate upstream geometry observations")
        scenes=read_json(matches[0]/"scene_diagnostics.json")
        records=[]
        from .angle_math import bow_orientation
        for row in frame.to_dict("records"):
            row=plain(row);g=dict(lookup[row["observation_id"]])
            require(g["scene_id"]==row["scene_id"],"Upstream geometry scene differs")
            g["split"]=row["split"]
            for key in ("manual_heading_error_deg","manual_heading_axial_error_deg"): g.pop(key,None)
            if g["status"]=="candidate":
                count=compatible_image_count(row)
                g["compatible_images"]=count
                for key in ("heading","course"):
                    g["candidate_"+key+"_images"]=count if g.get("candidate_ais_image_"+key+"_deg") is not None else 0
                h=g.get("candidate_ais_image_heading_deg");m=bow_orientation(row)
                if row["split"]=="all" and h is not None and m is not None:
                    err=circular_error(h,m);g.update(manual_heading_error_deg=err,manual_heading_axial_error_deg=min(err,180-err))
            records.append({k:v for k,v in g.items() if v is not None})
    else:
        raise ValueError("Unsplit input has no verified upstream orientation lineage")
    require(len(records)==len(frame),"Geometry record count mismatch")
    summary=summarize_unsplit(records,scenes,coverage)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pd.DataFrame(records).to_parquet(stage/"geometry_candidates.parquet",index=False,compression="zstd")
        require(pq.ParquetFile(stage/"geometry_candidates.parquet").metadata.num_rows==len(frame),"Geometry readback mismatch")
        write_json(stage/"scene_diagnostics.json",scenes)
        write_json(stage/"summary.json",summary)
        from .report_guidance import write_report_guide
        write_report_guide(stage,"geometry",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
                   "candidate_only":True,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print("Candidate image geometry (not accepted VQA labels):",dest,flush=True)
    for split,v in summary["partitions"].items(): print(split,v["metrics"],flush=True)
    return dest
