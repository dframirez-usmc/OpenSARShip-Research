"""Resumable offline SLC registration; each scene is an immutable checkpoint."""
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .. import acquisition as acq, vtor_canonical
from ..ossdd.acquisition import directory
from ..ossdd.vtor import ref
from ..runtime import counted_operation, progress
from ..split_exports import read_json, require
from . import bulk, geolocation as geo, metadata, slc_registration as slc, slc_diagnostics as sd, snapshots

SCHEMA="opensarship-sentinel1-slc-registration-batch-v1"
SPECS={"scenes":"scene_id:s component_path:s manifest_sha256:s native_rasters:i rasters_with_transform_candidates:i pixel_transform_candidates:i exact_complex_transforms:i geolocation_candidates:i coordinates_review:i source_measurements:i source_measurements_opened:i source_complete_scenes:i source_review_scenes:i scored_candidates:i high_concordance_candidates:i search_prior_candidates:i window_comparisons_scored:i consistent_swath_offset_candidates:i consistent_burst_offset_candidates:i reported_to_grid_m_count:i reported_to_grid_m_median:f reported_to_grid_m_max:f band_center_separation_m_count:i band_center_separation_m_median:f band_center_separation_m_max:f status:s",
       "scene_offsets":sd.OFFSET_FIELDS}
METRICS=tuple(x.split(":")[0] for x in SPECS["scenes"].split()[3:-1] if x.endswith(":i"))
FLOAT_METRICS=tuple(x.split(":")[0] for x in SPECS["scenes"].split()[3:-1] if x.endswith(":f"))
GEOGRAPHIC_FIELDS=("reported_to_grid_m","band_center_separation_m")


def parents(root,plan,mr,cr,scene,radius,strategy):
    return dict(plan=bulk._plan_ref(root,plan),metadata=mr,canonical=cr,selected_scene=scene,
                search_strategy=strategy,search_radius_px=radius,policy=slc.POLICY)


def candidates(family,expected):
    """Only current, exact-parent scene checkpoints are eligible for replay."""
    indexed=defaultdict(list)
    for d in sorted(family.iterdir()):
        if not d.is_dir() or len(d.name)!=64 or any(c not in "0123456789abcdef" for c in d.name):continue
        acq.check_plain(d);acq.check_plain(d/"manifest.json")
        manifest=read_json(d/"manifest.json")
        if manifest.get("schema")!=slc.SCHEMA:continue
        p=manifest.get("identity",{}).get("parents",{})
        scene=p.get("selected_scene")
        if scene in expected and p==expected[scene]:
            indexed[scene].append(d)
    return indexed


def checkpoint(root,path,plan,expected,rasters,measurements):
    import pyarrow.parquet as pq
    path,m,rr=geo.component(root,path,"slc_registration",(slc.SCHEMA,),plan)
    require(m["identity"]["parents"]==expected,"SLC checkpoint parent differs")
    summary=read_json(path/"summary.json")
    sid=expected["selected_scene"]
    require(summary["selected_scene"]==sid and summary["selected_slc_products"]==1,"SLC checkpoint scene differs")
    rows=pq.read_table(path/"raster_evidence.parquet",columns=["scene_id","raster_id"]).to_pylist()
    source=pq.read_table(path/"source_groups.parquet",columns=["scene_id","measurement_path","measurement_sha256","status"]).to_pylist()
    require(len(rows)==len(rasters)==summary["native_rasters"] and {r["raster_id"] for r in rows}==rasters and all(r["scene_id"]==sid for r in rows),
            "SLC checkpoint raster coverage differs")
    require(len(source)==len(measurements)==summary["source_measurements"] and {(r["measurement_path"],r["measurement_sha256"]) for r in source}==measurements and all(r["scene_id"]==sid for r in source),
            "SLC checkpoint measurement coverage differs")
    require(set(METRICS)<=summary.keys() and all(type(summary[k]) is int and summary[k]>=0 for k in METRICS),"SLC checkpoint metrics differ")
    complete=summary["source_complete_scenes"]==1 and summary["source_review_scenes"]==0 and all(r["status"] in ("source_measurement_opened","no_native_patch_rasters") for r in source)
    # A transient failure to read/hash a canonical chip shouldn't be cached.
    complete=complete and summary.get("component_native_raster_review",0)==0
    return rr,summary,complete


@counted_operation
def run(root,plan_path,metadata_path,*,radius=64,strategy="geographic",reserve=25_000_000_000,recompute=False):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    require(strategy in ("geographic","reported") and type(radius) is int and 1<=radius<=256,"Invalid SLC batch settings")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    mp,_,mr=geo.component(root,metadata_path,"metadata",(metadata.SCHEMA,),plan)
    cp=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"]+(["position_evidence.parquet"] if strategy=="geographic" else []))
    cr=ref(root,cp)
    scenes=sorted(r["scene_id"] for r in plan["rows"] if r["product_type"]=="SLC")
    require(bool(scenes) and len(scenes)==len(set(scenes)),"Invalid SLC scene roster")
    expected={sid:parents(root,plan,mr,cr,sid,radius,strategy) for sid in scenes}
    obs={r["observation_id"]:r["scene_id"] for r in pq.read_table(cp/"observations.parquet",columns=["observation_id","scene_id"]).to_pylist()}
    rasters=defaultdict(set);measurements=defaultdict(set)
    for r in pq.read_table(cp/"rasters.parquet",columns=["raster_id","observation_id"],filters=[("kind","=","native"),("representation","=","Patch")]).to_pylist():
        rasters[obs[r["observation_id"]]].add(r["raster_id"])
    for r in pq.read_table(mp/"measurements.parquet",columns=["scene_id","measurement_path","measurement_sha256"]).to_pylist():
        measurements[r["scene_id"]].add((r["measurement_path"],r["measurement_sha256"]))
    family=directory(root,"enhancements","sentinel1","slc_registration",create=True)
    indexed={} if recompute else candidates(family,expected)
    rows=[];offsets=[];refs=[];metrics=Counter();reused=0
    geographic=defaultdict(list)
    bar=progress(scenes,desc="SLC scene checkpoints",report_each=True)
    for sid in bar:
        choices=[]
        for path in indexed.get(sid,()):
            rr,summary,complete=checkpoint(root,path,plan,expected[sid],rasters[sid],measurements[sid])
            if complete:choices.append((rr,summary,complete))
        require(len(choices)<=1,"Multiple complete SLC checkpoints for "+sid+"; use --recompute to explicitly rerun")
        if choices:
            rr,summary,complete=choices[0];reused+=1
        else:
            path,_=slc.run(root,plan_path,metadata_path,scene=sid,radius=radius,strategy=strategy,reserve=reserve)
            rr,summary,complete=checkpoint(root,path,plan,expected[sid],rasters[sid],measurements[sid])
        bar.set_postfix(scene=sid[-4:],checkpoint="reused" if choices else "computed",source="complete" if complete else "review")
        refs.append(rr)
        evidence_path=directory(root,*acq.safe_parts(rr["path"]))
        offsets.extend(pq.read_table(evidence_path/"scene_offsets.parquet").to_pylist())
        for r in pq.read_table(evidence_path/"center_residuals.parquet",columns=list(GEOGRAPHIC_FIELDS)).to_pylist():
            for k in GEOGRAPHIC_FIELDS:
                if r[k] is not None:geographic[k].append(r[k])
        rows.append(dict(scene_id=sid,component_path=rr["path"],manifest_sha256=rr["sha256"],
                         **{k:summary[k] for k in (*METRICS,*FLOAT_METRICS)},status="source_checkpoint_complete" if complete else "source_checkpoint_review"))
        metrics.update({k:summary[k] for k in METRICS})
        # Include non-additive scene identifiers only in per-scene evidence.
        metrics.update({k:v for k,v in summary.items() if k.startswith(("raster_","component_","prior_")) and type(v) is int})
    require(ref(root,cp)==cr and ref(root,mp)==mr,"SLC batch parents changed")
    summary=dict(selected_slc_products=len(scenes),checkpoint_complete_scenes=sum(r["status"]=="source_checkpoint_complete" for r in rows),
                 checkpoint_review_scenes=sum(r["status"]!="source_checkpoint_complete" for r in rows),search_strategy=strategy,
                 **dict(sorted(metrics.items())),verified_registrations=0,labels_transferred=0)
    for k in GEOGRAPHIC_FIELDS:
        values=geographic[k]
        require(len(values)==summary[k+"_count"],"SLC geographic evidence coverage differs")
        for suffix,q in (("median",50),("p95",95),("max",100)):
            summary[k+"_"+suffix]=float(np.percentile(values,q)) if values else None
    require(all(ref(root,directory(root,*acq.safe_parts(r["path"])))==r for r in refs),"SLC checkpoint parent changed")
    dest,s=snapshots.publish(root,("enhancements","sentinel1","slc_registration_batch"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,canonical=cr,search_strategy=strategy,search_radius_px=radius,policy=slc.POLICY,scene_components=refs),
        SPECS,{"scenes":rows,"scene_offsets":offsets},summary,csv_tables=("scenes","scene_offsets"))
    # Replay counts are operational logging, not part of immutable evidence.
    return dest,dict(s,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(scenes)-reused)
