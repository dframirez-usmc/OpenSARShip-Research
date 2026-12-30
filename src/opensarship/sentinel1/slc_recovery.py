"""Independent, leave-one-observation-out SLC burst-offset recovery.

Only unresolved rasters are tested. Prior evidence is immutable. New candidates
must be exact raw I/Q matches with the same independent component geometry;
unresolved conflicting geographic hypotheses remain review.
"""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

from .. import acquisition as acq, vtor_canonical
from ..ossdd.acquisition import directory
from ..ossdd.vtor import ref
from ..runtime import counted_operation, progress
from ..split_exports import read_json, require
from . import bulk, geolocation as geo, registration as reg, slc_batch, slc_geometry as sg, slc_registration as slc, slc_diagnostics as sd, snapshots

SCHEMA="opensarship-sentinel1-slc-offset-recovery-v1"
POLICY="Unresolved rasters only; exact dual-band burst support from >=3 distinct other observations; <=0.25 px median residual; annotation valid center; independent raw I/Q bounded search, previous geographic high/conflict preserved; no automatic correction or promotion."
SPECS={
    "recovery_priors":slc.BASE+" "+slc.MEAS+" "+slc.PRIOR+" supporting_observations:i max_residual_px:f median_dx:f median_dy:f status:s",
    "registrations":slc.COMPARISON,
    "raster_evidence":slc.BASE+" prior_status:s previous_high_hypotheses:i recovery_prior_count:i selected_bands:i status:s",
    "transforms":slc.SPECS["transforms"],"coordinates":slc.SPECS["coordinates"],
}


def independent_groups(centers):
    """Exact pair geometry evidence for either dual-polarization family."""
    by_raster=defaultdict(list);groups=defaultdict(lambda:defaultdict(set))
    for r in centers:by_raster[r["raster_id"]].append(r)
    for rows in by_raster.values():
        if len(rows)!=2 or {r["polarization"] for r in rows} not in ({"VV","VH"},{"HH","HV"}):continue
        if not all(r["status"]=="exact_complex_center_candidate" and r["exact_i_fraction"]==r["exact_q_fraction"]==1 and
                   r["burst_index"] is not None and all(r[k] is not None and math.isfinite(r[k]) for k in ("reported_to_source_dx","reported_to_source_dy")) for r in rows):continue
        if len({(r["scene_id"],r["observation_id"],r["swath"],r["burst_index"]) for r in rows})!=1:continue
        for r in rows:
            groups[r["swath"],r["burst_index"]][r["observation_id"]].add((r["reported_to_source_dx"],r["reported_to_source_dy"]))
    return groups


def offset(observations,excluded):
    from statistics import median
    others=[v for oid,v in observations.items() if oid!=excluded]
    if len(others)<sd.MIN_OBSERVATIONS or any(len(v)!=1 for v in others):return None
    xy=[next(iter(v)) for v in others];xs,ys=zip(*xy);dx,dy=median(xs),median(ys)
    residual=max(math.hypot(x-dx,y-dy) for x,y in xy)
    if residual>sd.CONSISTENCY_TOLERANCE_PX:return None
    return dict(supporting_observations=len(others),max_residual_px=residual,median_dx=dx,median_dy=dy)


def prior_candidates(groups,burst,swath,oid,cx,cy):
    if burst is None or cx is None or cy is None:return []
    out=[]
    for (sw,k),support in sorted(groups.items()):
        if sw!=swath:continue
        evidence=offset(support,oid)
        if evidence is None:continue
        x,y=cx+evidence["median_dx"],cy+evidence["median_dy"]
        point,_=burst.point(x,y)
        if point is None or point[0]!=k:continue
        out.append(dict(prior_method="leave_one_observation_out_burst_offset",prior_index=len(out),prior_burst_index=k,
            prior_center_x=x,prior_center_y=y,**evidence,status="burst_offset_prior_candidate"))
    return out


def combine(old,new,old_windows):
    """Retain independent component matrix and do not erase other high peaks."""
    def key(r):return (r["measurement_path"],r["native_channel_index"],r["native_component"],r["source_component"])
    def loc(r):return (r["source_x0"],r["source_y0"],r["orientation"])
    rows=defaultdict(list);highs=defaultdict(set)
    for r in (*old,*new):rows[key(r)].append(r)
    for r in (*old_windows,*old,*new):
        if r["status"]=="provisional_high_concordance":highs[key(r)].add(loc(r))
    result=[]
    for k,rs in sorted(rows.items(),key=lambda item:str(item[0])):
        if any(r["status"] in slc.FAILURE for r in rs if r in new):
            return [],"recovery_comparison_incomplete"
        if len(highs[k])>1 or any(r["status"]=="geographic_prior_ambiguous" for r in rs):
            return [],"conflicting_prior_high_review"
        good=[r for r in rs if r["status"]=="provisional_high_concordance"]
        if good:result.append(max(good,key=lambda r:r.get("exact_pixel_fraction") or 0))
        else:result.append(max(rs,key=lambda r:r.get("ncc") if r.get("ncc") is not None else -2))
    return result,None


@counted_operation
def run(root,plan_path,metadata_path,batch_path,*,radius=4,reserve=25_000_000_000,plan_only=False):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    require(type(radius) is int and 1<=radius<=32,"Recovery radius must be 1–32 pixels")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    mp,mr,selected,models,_=sg.load(root,plan,metadata_path)
    bp,bm,br=geo.component(root,batch_path,"slc_registration_batch",(slc_batch.SCHEMA,),plan)
    parents=bm["identity"]["parents"];require(parents["metadata"]==mr,"SLC batch metadata differs")
    cp=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"])
    cr=ref(root,cp);require(parents["canonical"]==cr,"SLC batch canonical differs")
    obs={r["observation_id"]:r for r in pq.read_table(cp/"observations.parquet").to_pylist()}
    chips={r["raster_id"]:r for r in pq.read_table(cp/"rasters.parquet",filters=[("kind","=","native"),("representation","=","Patch")]).to_pylist()
           if obs[r["observation_id"]]["scene_id"] in selected}
    refs=parents["scene_components"];scenes=pq.read_table(bp/"scenes.parquet").to_pylist()
    require(len(scenes)==len(selected)==len(refs) and {r["scene_id"] for r in scenes}==set(selected) and
        {(r["component_path"],r["manifest_sha256"]) for r in scenes}=={(r["path"],r["sha256"]) for r in refs},"SLC batch checkpoint roster differs")
    require(all(r["status"]=="source_checkpoint_complete" for r in scenes),"Complete all SLC source checkpoints before recovery")
    tables={k:[] for k in SPECS};seen=set();baseline=0
    scratch=directory(root,"enhancements","sentinel1",create=True)
    bar=progress(scenes,desc="SLC unresolved scene recovery",report_each=True)
    for sr in bar:
        sid=sr["scene_id"];p,cat=selected[sid]
        path,manifest,rr=geo.component(root,sr["component_path"],"slc_registration",(slc.SCHEMA,),plan)
        require(rr["sha256"]==sr["manifest_sha256"] and manifest["identity"]["parents"]==slc_batch.parents(root,plan,mr,cr,sid,parents["search_radius_px"],parents["search_strategy"]),"SLC checkpoint parents differ")
        ev=pq.read_table(path/"raster_evidence.parquet").to_pylist()
        require(len(ev)==len({r["raster_id"] for r in ev}) and all(r["scene_id"]==sid and r["raster_id"] in chips and obs[chips[r["raster_id"]]["observation_id"]]["scene_id"]==sid and r["chip_sha256"]==chips[r["raster_id"]]["sha256"] for r in ev),"SLC checkpoint raster roster differs")
        seen.update(r["raster_id"] for r in ev)
        baseline+=sum(r["selected_bands"]>0 for r in ev)
        target={r["raster_id"]:r for r in ev if not r["selected_bands"]}
        bar.set_postfix(scene=sid[-4:],unresolved=len(target))
        if not target:continue
        centers=pq.read_table(path/"center_residuals.parquet").to_pylist()
        groups=independent_groups(centers)
        old=defaultdict(list);prior_windows=defaultdict(list);new=defaultdict(list);prior_count=Counter();failed=set()
        for name,index in (("registrations",old),("window_comparisons",prior_windows)):
            for r in pq.read_table(path/(name+".parquet")).to_pylist():
                if r["raster_id"] in target:index[r["raster_id"]].append(r)
        def base(e):return {k:e[k] for k in (f.split(":")[0] for f in slc.BASE.split())}
        for (sc,mpath),(m,burst,grid) in sorted(models.items()):
            if sc!=sid:continue
            mb={k:m[k] for k in ("measurement_path","measurement_sha256","polarization","swath")}
            pending=[]
            for rid,e in sorted(target.items()):
                c=chips[rid];oid=c["observation_id"];evidence=json.loads(obs[oid]["evidence_json"])
                cx,cy=evidence.get("center_x"),evidence.get("center_y")
                if type(cx) not in (int,float) or not math.isfinite(cx) or type(cy) not in (int,float) or not math.isfinite(cy):continue
                priors=prior_candidates(groups,burst,m["swath"],oid,cx,cy)
                if not priors:continue
                b=dict(**base(e),**mb);prior_count[rid]+=len(priors)
                tables["recovery_priors"].extend(dict(**b,**r) for r in priors)
                pending.append((rid,b,c,cx,cy,priors))
            if plan_only or not pending:continue
            try:
                with reg.measurement_array(root,bulk._product(p,cat),m,scratch,reserve,complex_source=True) as a:
                    for rid,b,c,cx,cy,priors in progress(pending,desc="Recover "+sid[-4:]+" "+m["swath"]+" "+m["polarization"]):
                        try:
                            selected_rows,all_rows=slc.compare_windows(a,slc.read_chip(root,c),burst,priors,cx,cy,radius)
                            new[rid].extend(dict(**b,**r) for r in selected_rows)
                            tables["registrations"].extend(dict(**b,**r) for r in all_rows)
                        except (OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError):failed.add(rid)
            except (OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError):
                failed.update(rid for rid,*_ in pending)
        for rid,e in sorted(target.items()):
            b=base(e);row=dict(**b,prior_status=e["status"],previous_high_hypotheses=e["high_hypotheses"],recovery_prior_count=prior_count[rid],selected_bands=0)
            chosen=[]
            if not prior_count[rid]:status="no_independent_burst_prior"
            elif plan_only:status="recovery_prior_planned"
            elif rid in failed:status="recovery_source_or_chip_review"
            else:
                combined,err=combine(old[rid],new[rid],prior_windows[rid])
                if err:status=err
                else:
                    chosen,status=slc.select(combined,e["native_channel_count"])
                    if chosen and (not all(r["exact_pixel_fraction"]==1 for pair in chosen for r in pair) or not any(r["prior_method"]=="leave_one_observation_out_burst_offset" for pair in chosen for r in pair)):
                        chosen=[];status="nonexact_or_no_new_evidence_review"
                    if chosen:status="provisional_exact_offset_recovery"
            tables["raster_evidence"].append(dict(row,status=status,selected_bands=len(chosen)))
            for i,q in chosen:
                m,burst,grid=models[sid,i["measurement_path"]]
                t=dict(**b,**{k:i[k] for k in ("measurement_path","measurement_sha256","polarization","swath","source_x0","source_y0","orientation")},
                    native_i_channel=i["native_channel_index"],native_q_channel=q["native_channel_index"],width_px=i["chip_width"],height_px=i["chip_height"],
                    i_ncc=i["ncc"],q_ncc=q["ncc"],**geo.affine(i),status="provisional_slc_offset_recovery_transform")
                tables["transforms"].append(t);w,h=t["width_px"],t["height_px"]
                for kind,x,y in (("chip_center",(w-1)/2,(h-1)/2),("upper_left_center",0.,0.),("upper_right_center",w-1.,0.),("lower_left_center",0.,h-1.),("lower_right_center",w-1.,h-1.)):
                    sx,sy=geo.source_xy(t,x,y)
                    tables["coordinates"].append(dict(**b,**{k:t[k] for k in ("measurement_path","measurement_sha256","polarization","swath")},point_kind=kind,
                        chip_x=x,chip_y=y,source_x=sx,source_y=sy,**sg.locate(burst,grid,sx,sy)))
    require(seen==set(chips) and len(tables["raster_evidence"])+baseline==len(chips),"SLC recovery raster coverage differs")
    require(ref(root,cp)==cr and ref(root,mp)==mr and ref(root,bp)==br and all(ref(root,directory(root,*acq.safe_parts(r["path"])))==r for r in refs),"SLC recovery parents changed")
    summary=dict(native_rasters=len(chips),baseline_transform_rasters=baseline,unresolved_rasters=len(tables["raster_evidence"]),
        rasters_with_recovery_priors=sum(r["recovery_prior_count"]>0 for r in tables["raster_evidence"]),recovery_prior_rows=len(tables["recovery_priors"]),
        recovery_scored_comparisons=sum(r.get("ncc") is not None for r in tables["registrations"]),
        new_exact_candidate_rasters=sum(r["selected_bands"]>0 for r in tables["raster_evidence"]),new_pixel_transform_candidates=len(tables["transforms"]),
        geographic_point_rows=len(tables["coordinates"]),plan_only=plan_only,verified_registrations=0,labels_transferred=0)
    summary.update({"raster_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["raster_evidence"]).items())})
    return snapshots.publish(root,("enhancements","sentinel1","slc_offset_recovery"),SCHEMA,dict(plan=bulk._plan_ref(root,plan),metadata=mr,canonical=cr,
        batch=br,radius=radius,plan_only=plan_only,policy=POLICY),SPECS,tables,summary,csv_tables=tuple(SPECS))
