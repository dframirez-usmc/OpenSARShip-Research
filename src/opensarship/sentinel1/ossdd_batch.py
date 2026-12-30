"""Resumable OSSDD scene registration; no label or identity merging."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..ossdd.vtor import ref
from ..runtime import counted_operation, progress
from ..split_exports import read_json, require
from . import bulk, geolocation as geo, metadata, ossdd_registration as o, snapshots

SCHEMA="opensarship-sentinel1-ossdd-registration-batch-v1"
SPECS={
    "scenes":"scene_id:s component_path:s manifest_sha256:s linked_patches:i patch_band_searches:i scored_candidates:i high_concordance_candidates:i adaptive_exact_band_searches:i dual_band_transform_candidates:i common_source_window_overlaps:i status:s",
    "patch_consistency":"patch_id:s candidate_scene_count:i searched_scene_count:i searched_bands:i high_candidates:i scene_id:s component_path:s source_x0:i source_y0:i orientation:s status:s",
    "transforms":o.SPECS["transforms"],"coordinates":o.SPECS["coordinates"],"overlaps":o.SPECS["overlaps"],
}
METRICS=("patch_band_searches","scored_candidates","high_concordance_candidates","dual_band_transform_candidates","common_source_window_overlaps")
TRANSIENT={"source_measurement_unavailable","patch_raster_review","patch_search_review","source_or_patch_search_review","indexed"}


def parents(root,plan,mr,gr,orr,scene,strategy,factor):
    return dict(plan=bulk._plan_ref(root,plan),metadata=mr,geolocation=gr,ossdd_metadata=orr,scene=scene,
        strategy=strategy,center_radius=None,global_min_votes=None,coarse_factor=factor,policy=json.loads(json.dumps(o.ADAPTIVE_POLICY if strategy=="adaptive" else o.POLICY)))


def checkpoint(root,path,plan,expected,patches,rasters,measurement_keys):
    import pyarrow.parquet as pq
    path,m,rr=geo.component(root,path,"ossdd_registration",(o.SCHEMA,),plan)
    require(m["identity"]["parents"]==expected,"OSSDD checkpoint parents differ")
    s=read_json(path/"summary.json");sid=expected["scene"]
    searches=pq.read_table(path/"searches.parquet").to_pylist()
    pc=pq.read_table(path/"patch_consistency.parquet").to_pylist()
    require(len(pc)==len(patches)==s["patches"] and {r["patch_id"] for r in pc}==patches,"OSSDD checkpoint patch roster differs")
    require(len(searches)==len(rasters)==s["patch_band_searches"] and {(r["patch_id"],r["raster_id"],r["polarization"],r["chip_sha256"]) for r in searches}==rasters
        and all(r["scene_id"]==sid for r in searches),"OSSDD checkpoint band roster differs")
    complete=not any(r["status"] in TRANSIENT or (r["polarization"],r["measurement_path"],r["measurement_sha256"]) not in measurement_keys for r in searches)
    require(set(METRICS)<=s.keys() and all(type(s[k]) is int and s[k]>=0 for k in METRICS),"OSSDD checkpoint metrics differ")
    require(s["verified_registrations"]==s["labels_transferred"]==0,"Unexpected accepted evidence")
    return rr,s,complete,searches,pc


@counted_operation
def run(root,plan_path,metadata_path,ossdd_metadata_path,geolocation_path,*,strategy="adaptive",coarse_factor=16,reserve=25_000_000_000,recompute=False):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    require(strategy in ("adaptive","coarse") and coarse_factor in o.oc.POLICY["factors"],"Batch requires adaptive or coarse strategy")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    mp,_,mr=geo.component(root,metadata_path,"metadata",metadata.SUPPORTED_SCHEMAS,plan)
    gp,gm,gr=geo.component(root,geolocation_path,"geolocation",(geo.SCHEMA,),plan)
    require(gm["identity"]["parents"]["metadata"]==mr,"Geolocation parent metadata differs")
    catalog=o.om.Catalog(root,ossdd_metadata_path);orr=ref(root,catalog.directory);ident=catalog.manifest["identity"]
    require(ident["canonical"]==ref(root,directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))),"OSSDD metadata canonical parent differs")
    comp=o.ov.Component(root,ident["component"]["path"])
    patches=set(o.ov.indexed(comp.read("patches").to_pylist(),"patch_id"))
    files=o.ov.indexed(comp.read("source_files").to_pylist(),"file_id")
    rasters=defaultdict(set)
    for r in comp.read("rasters").to_pylist():
        if r["role"] in ("vv","vh"):
            require(r["patch_id"] in patches,"Unknown OSSDD raster patch")
            rasters[r["patch_id"]].add((r["patch_id"],r["raster_id"],r["role"].upper(),files[r["file_id"]]["sha256"]))
    products={r["scene_id"] for r in plan["rows"] if r["product_type"]=="GRD"}
    links=defaultdict(set);by_scene=defaultdict(set)
    for r in catalog.read("product_candidates").to_pylist():
        pid,sid=r["patch_id"],r["scene_id"]
        require(pid in patches,"Unknown OSSDD product-link patch")
        links[pid].add(sid)
        if sid in products:by_scene[sid].add(pid)
    require(bool(by_scene),"No linked canonical GRD scenes")
    expected={sid:parents(root,plan,mr,gr,orr,sid,strategy,coarse_factor) for sid in by_scene}
    keys=defaultdict(set)
    for m in pq.read_table(mp/"measurements.parquet").to_pylist():
        if m["status"]=="metadata_parsed":keys[m["scene_id"]].add((m["polarization"],m["measurement_path"],m["measurement_sha256"]))
    family=directory(root,"enhancements","sentinel1","ossdd_registration",create=True)
    indexed=defaultdict(list)
    if not recompute:
        for path in sorted(family.iterdir()):
            if not path.is_dir() or len(path.name)!=64 or any(c not in "0123456789abcdef" for c in path.name):continue
            acq.check_plain(path);acq.check_plain(path/"manifest.json")
            manifest=read_json(path/"manifest.json");p=manifest.get("identity",{}).get("parents",{})
            if manifest.get("schema")==o.SCHEMA and p.get("scene") in expected and p==expected[p["scene"]]:indexed[p["scene"]].append(path)
    tables={k:[] for k in SPECS};refs=[];patch_rows=defaultdict(list);reused=0
    bar=progress(sorted(by_scene),desc="OSSDD scene checkpoints",report_each=True)
    for sid in bar:
        roster=set().union(*(rasters[pid] for pid in by_scene[sid]))
        choices=[]
        for path in indexed[sid]:
            result=checkpoint(root,path,plan,expected[sid],patches,roster,keys[sid])
            if result[2]:choices.append(result)
        require(len(choices)<=1,"Multiple complete OSSDD checkpoints for "+sid+"; use --recompute")
        if choices:
            rr,s,complete,searches,pc=choices[0];reused+=1
        else:
            path,_=o.run(root,plan_path,metadata_path,ossdd_metadata_path,geolocation_path,scene=sid,strategy=strategy,coarse_factor=coarse_factor,reserve=reserve)
            rr,s,complete,searches,pc=checkpoint(root,path,plan,expected[sid],patches,roster,keys[sid])
        bar.set_postfix(scene=sid[-4:],checkpoint="reused" if choices else "computed",source="complete" if complete else "review")
        refs.append(rr)
        tables["scenes"].append(dict(scene_id=sid,component_path=rr["path"],manifest_sha256=rr["sha256"],linked_patches=len(by_scene[sid]),
            **{k:s[k] for k in METRICS},adaptive_exact_band_searches=sum(r["status"]=="adaptive_exact_transpose_completed" for r in searches),
            status="source_checkpoint_complete" if complete else "source_checkpoint_review"))
        for r in pc:
            if r["patch_id"] in by_scene[sid]:patch_rows[r["patch_id"]].append((sid,rr["path"],complete,r))
        # Only single-product patches can have transform candidates in this
        # bounded scene checkpoint. Never lift a multi-product restriction.
        for name in ("transforms","coordinates","overlaps"):
            for r in pq.read_table(directory(root,*acq.safe_parts(rr["path"]))/(name+".parquet")).to_pylist():
                require(links[r["patch_id"]]=={sid} and r["scene_id"]==sid,"Unexpected cross-scene candidate")
                if complete:tables[name].append(r)
    for pid in sorted(patches):
        rs=patch_rows.get(pid,[])
        row=dict(patch_id=pid,candidate_scene_count=len(links[pid]),searched_scene_count=len(rs),searched_bands=sum(r["searched_bands"] for _,_,_,r in rs),
            high_candidates=sum(r["high_candidates"] for _,_,_,r in rs))
        if not links[pid]:row["status"]="no_product_hypothesis"
        elif not rs:row["status"]="no_canonical_grd_hypothesis"
        elif len(links[pid])!=1:row["status"]="multiple_product_hypotheses_review"
        elif not rs[0][2]:row["status"]="source_checkpoint_review"
        else:
            sid,path,_,r=rs[0]
            row.update(scene_id=sid,component_path=path,status=r["status"],source_x0=r["source_x0"],source_y0=r["source_y0"],orientation=r["orientation"])
        tables["patch_consistency"].append(row)
    require(ref(root,mp)==mr and ref(root,gp)==gr and ref(root,catalog.directory)==orr and ref(root,comp.directory)==ident["component"],"OSSDD batch inputs changed")
    require(all(ref(root,directory(root,*acq.safe_parts(r["path"])))==r for r in refs),"OSSDD checkpoint changed")
    summary=dict(patches=len(patches),linked_canonical_grd_patches=len(patch_rows),linked_grd_scenes=len(by_scene),strategy=strategy,coarse_factor=coarse_factor,
        checkpoint_complete_scenes=sum(r["status"]=="source_checkpoint_complete" for r in tables["scenes"]),
        checkpoint_review_scenes=sum(r["status"]!="source_checkpoint_complete" for r in tables["scenes"]),
        **{k:sum(r[k] for r in tables["scenes"]) for k in (*METRICS[:3],"adaptive_exact_band_searches")},
        dual_band_transform_candidates=sum(r["status"]=="provisional_dual_band_transform" for r in tables["patch_consistency"]),
        common_source_window_overlaps=len(tables["overlaps"]),pixel_transform_candidates=len(tables["transforms"]),geographic_point_rows=len(tables["coordinates"]),
        verified_registrations=0,labels_transferred=0)
    summary.update({"patch_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["patch_consistency"]).items())})
    dest,s=snapshots.publish(root,("enhancements","sentinel1","ossdd_registration_batch"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,geolocation=gr,ossdd_metadata=orr,strategy=strategy,coarse_factor=coarse_factor,scene_components=refs),
        SPECS,tables,summary,csv_tables=tuple(SPECS))
    return dest,dict(s,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(by_scene)-reused)
