"""Targeted native SLC recovery using common-height search hypotheses.

Retain all previous positives, require complete independent raw I/Q
comparisons and exact values, never change the accepted spatial VTOR.
"""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import zipfile

from .. import acquisition as acq, vtor_canonical
from ..ossdd.acquisition import directory
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import (bulk, context_geometry_experiment as exp, geolocation as geo,
               release_review as review, registration as reg, slc_registration as slc,
               slc_batch, slc_recovery, slc_geometry as sg, snapshots, spatial_vtor as sv,
               terrain_reconciliation as tr)

FAMILY=("enhancements","sentinel1","native_common_height_plan")
SCHEMA="opensarship-sentinel1-native-common-height-plan-v1"
SCENE_FAMILY=("enhancements","sentinel1","native_common_height_scene")
SCENE_SCHEMA="opensarship-sentinel1-native-common-height-scene-v1"
BATCH_FAMILY=("enhancements","sentinel1","native_common_height_recovery")
BATCH_SCHEMA="opensarship-sentinel1-native-common-height-recovery-v1"
POLICY=("Only unresolved canonical SLC native Patch rasters from immutable spatial VTOR; "
        "unique reported SAR position (never AIS) projected through complete common zero-ellipsoid "
        "time-grid and burst-valid support; no extrapolation, coordinate replacement or native-label changes.")
SCORE_POLICY=POLICY+" Exact raw I/Q, unchanged native matcher and radius, complete same-band/swath alternatives; preserve all previous high peaks including offset recovery."
PRIOR=slc.BASE+" "+slc.MEAS+" "+slc.PRIOR+" measurement_id:s annotation_sha256:s reported_latitude:f reported_longitude:f azimuth_time_utc:s prior_id:s status:s"
TARGET=slc.BASE+" baseline_status:s recovery_status:s reported_position_id:s proposed_measurements:i valid_priors:i prior_rows:i status:s"
REVIEW="review_id:s source_ordinal:i dataset:s product_type:s scene_id:s raster_id:s observation_id:s patch_id:s reason:s disposition:s"
PLAN_SPECS={"targets":TARGET,"priors":PRIOR,"review_followup":REVIEW}
RESULT=slc.BASE+" baseline_status:s recovery_status:s valid_priors:i compared_components:i scored_components:i previous_high_components:i selected_bands:i status:s"
TRANSFORM=slc.SPECS["transforms"]+" annotation_sha256:s measurement_id:s candidate_id:s source_prior_i:s source_prior_q:s"
COORD=slc.BASE+" "+slc.MEAS+" annotation_sha256:s measurement_id:s candidate_id:s point_kind:s chip_x:f chip_y:f source_x:f source_y:f "+sg.COORD_FIELDS
SCENE_SPECS={"raster_evidence":RESULT,"window_comparisons":slc.COMPARISON+" prior_id:s","transforms":TRANSFORM,"coordinates":COORD,
             "measurement_status":"scene_id:s measurement_id:s measurement_sha256:s rasters:i valid_prior_rows:i status:s error_type:s"}
BATCH_SPECS=dict(SCENE_SPECS,scenes="scene_id:s path:s sha256:s targets:i new_exact_rasters:i status:s")
ERRORS=(OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError,zipfile.BadZipFile)


def keys(spec):return (f.split(":")[0] for f in spec.split())


def fields(row,spec):return {k:row.get(k) for k in keys(spec)}


def typed(rows,spec):
    """Hash the exact typed values written to Parquet (e.g. 101.0, not 101)."""
    import pyarrow as pa
    types=dict(s=pa.string(),i=pa.int64(),f=pa.float64(),b=pa.bool_())
    return pa.Table.from_pylist(rows,schema=pa.schema([
        (name,types[kind]) for name,kind in (field.split(":") for field in spec.split())
    ])).to_pylist()


def open_comparison(root,path):
    """Bind to completed common-height experiment rather than arbitrary terrain."""
    root=acq.filesystem_root(Path(root));p=ov.owned(root,path,exp.SCORE_FAMILY,direct=True)
    m=bulk._plain_manifest(p,exp.SCORE_SCHEMA);parents=m["identity"]["parents"]
    require(parents["policy"]==exp.SCORE_POLICY and parents["selected_scene"] is None,"Use full common-height comparison")
    pp,pm=exp.open_parent(root,parents["projection"],exp.FAMILY,exp.SCHEMA,exp.POLICY)
    q=pm["identity"]["parents"];g=exp.load(root,q["terrain_reconciliation"]["path"])
    require(g.terrain_ref==q["terrain_reconciliation"] and g.rd_ref==q["range_doppler"]
            and g.parents["projection"]==q["baseline_projection"] and g.parents["context"]==q["baseline_context"],
            "Comparison geometry lineage differs")
    scenes=tr.relation(p,m,"scenes")
    expected={r["scene_id"] for r in g.roster.values() if r["scope"]=="supplemental"}
    require(len(scenes)==len(expected)==len(parents["scene_components"]) and {r["scene_id"] for r in scenes}==expected
        and all(r["status"]=="source_checkpoint_complete" for r in scenes)
        and {(r["component_path"],r["manifest_sha256"]) for r in scenes}=={(r["path"],r["sha256"]) for r in parents["scene_components"]},
        "Common-height checkpoint roster incomplete")
    for s in scenes:
        _,sm=exp.open_parent(root,dict(path=s["component_path"],sha256=s["manifest_sha256"]),exp.SCENE_FAMILY,exp.SCENE_SCHEMA,exp.SCORE_POLICY)
        require(sm["identity"]["parents"]==dict(projection=parents["projection"],policy=exp.SCORE_POLICY,scene=s["scene_id"]),
                "Common-height scene checkpoint lineage differs")
    require(read_json(p/"summary.json")["checkpoint_review_scenes"]==0,"Common-height comparison incomplete")
    return g,p,m


def canonical(g):
    c=g.graph.manifest["identity"]["parents"]["canonical"]
    # The spatial graph points to the canonical *component*, not the model
    # wrapper under enhancements/vtor/models/canonical.
    parent=g.plan["parent"]
    require(c==dict(path=parent["canonical_path"],sha256=parent["canonical_manifest_sha256"]),
            "Canonical plan and spatial VTOR fingerprints differ")
    cp=ov.owned(g.root,c["path"],("enhancements","vtor","canonical",vtor_canonical.VERSION),direct=True)
    require(ov.ref(g.root,cp)==c,"Canonical parent fingerprint differs")
    names=("observations","rasters","position_evidence")
    cm=bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=[n+".parquet" for n in names])
    def read(name):
        rows=sv.rows(cp,name)
        require(len(rows)==cm["counts"][name],"Canonical relation count differs: "+name)
        return rows
    obs=sv.index(read("observations"),lambda r:r["observation_id"])
    chips=sv.index([r for r in read("rasters") if r["kind"]=="native" and r["representation"]=="Patch"],lambda r:r["raster_id"])
    positions=defaultdict(list)
    for r in read("position_evidence"):
        if r["kind"]=="sar_center":positions[r["observation_id"]].append(r)
    return c,obs,chips,positions


def rosters(g):
    # No already-registered raster can enter this stage.
    rasters=g.graph.read("raster_evidence").to_pylist()
    targets=sv.index([r for r in rasters if r["dataset"]=="opensarship" and r["product_type"]=="SLC" and not r["selected_bands"]],lambda r:r["raster_id"])
    path,man=exp.open_parent(g.root,g.parents["review"],review.FAMILY,review.SCHEMA,review.POLICY)
    queue=sv.rows(path,"review_queue")
    require(len(queue)==man["counts"]["review_queue"],"Original review queue count differs")
    qids={r["raster_id"] for r in queue if r["dataset"]=="opensarship" and r["product_type"]=="SLC" and r["reason"]=="native_registration_unresolved"}
    require(qids==set(targets),"Native SLC review roster differs")
    rows=[]
    for i,r in enumerate(queue):
        follow="common_height_native_slc_target" if r["dataset"]=="opensarship" and r["raster_id"] in targets else "retained_for_separate_followup"
        rows.append(dict(r,review_id=digest(["v0.22-review-row",i,r]),source_ordinal=i,disposition=follow))
    return targets,rows


def prior_rows(g,e,c,position,measurements):
    b=dict(scene_id=e["scene_id"],observation_id=e["observation_id"],raster_id=e["raster_id"],chip_sha256=c["sha256"],
        native_channel_count=c["channel_count"],native_polarization=c.get("polarization"))
    rows=[]
    for m in measurements:
        mid=sv.measurement_id(m);model=g.models.get(mid)
        require(g.roster[m["scene_id"]]["scope"]=="canonical" and m["scene_id"]==e["scene_id"],"Native source scene differs")
        inv,burst=model if model else (None,None)
        ps=slc.propose_windows(burst,inv,position,None,None,"geographic")
        for p in ps:
            p=dict(p,prior_method="common_height_sar_center")
            if p["status"]=="geographic_prior_unavailable" and model is None:p["status"]="common_height_geometry_unavailable"
            rows.append(dict(b,**{k:m[k] for k in ("measurement_path","measurement_sha256","polarization","swath","annotation_sha256")},
                measurement_id=mid,prior_id=digest(["common-height-native-prior",e["raster_id"],mid,p]),**p))
    pols=set(g.roster[e["scene_id"]]["polarizations"].split(","))
    swaths={m["swath"] for m in measurements}
    pairs={(m["swath"],m["polarization"]) for m in measurements}
    complete=bool(swaths and pols) and len(pairs)==len(measurements) and pairs=={(s,p) for s in swaths for p in pols}
    good=sum(r["status"]=="geographic_prior_candidate" for r in rows)
    status=("no_unique_reported_sar_center" if position is None else "incomplete_common_height_geometry" if not complete or any(
            r["status"] in ("common_height_geometry_unavailable","geographic_prior_unavailable","geographic_prior_ambiguous") for r in rows)
            else "common_height_native_prior_planned" if good else "no_valid_common_height_prior")
    return dict(b,baseline_status=e["baseline_status"],recovery_status=e["recovery_status"],
        reported_position_id=position["position_id"] if position else None,proposed_measurements=len(measurements),
        valid_priors=good,prior_rows=len(rows),status=status),rows


def build_plan(g,obs,chips,positions):
    targets,queue=rosters(g);by=defaultdict(list)
    for m in g.measures:by[m["scene_id"]].append(m)
    out={"targets":[],"priors":[],"review_followup":queue}
    for rid,e in sorted(targets.items()):
        c=chips[rid];o=obs[c["observation_id"]]
        require(c["sha256"]==e["chip_sha256"] and c["observation_id"]==e["observation_id"] and o["scene_id"]==e["scene_id"],"Unresolved chip lineage differs")
        t,p=prior_rows(g,e,c,slc.reported_position(positions[e["observation_id"]]),by[e["scene_id"]])
        out["targets"].append(t);out["priors"].extend(p)
    return {k:typed(v,PLAN_SPECS[k]) for k,v in out.items()}


def plan_summary(t):
    rs=t["targets"]
    return dict(review_rows_preserved=len(t["review_followup"]),targeted_slc_rasters=len(rs),
        scenes=len({r["scene_id"] for r in rs}),rasters_with_valid_priors=sum(r["valid_priors"]>0 for r in rs),
        valid_priors=sum(r["valid_priors"] for r in rs),prior_rows=len(t["priors"]),
        target_status=dict(Counter(r["status"] for r in rs)),verified_registrations=0,promoted_labels=0,downloaded_bytes=0)


@counted_operation
def plan(root,comparison):
    g,cp,_=open_comparison(root,comparison);cr,obs,chips,positions=canonical(g)
    t=build_plan(g,obs,chips,positions);s=plan_summary(t)
    p,_=snapshots.publish(g.root,FAMILY,SCHEMA,dict(comparison=ov.ref(g.root,cp),terrain=g.terrain_ref,range_doppler=g.rd_ref,
          spatial_vtor=g.graph.ref,canonical=cr,review=g.parents["review"],policy=POLICY),PLAN_SPECS,t,s,csv_tables=tuple(PLAN_SPECS))
    require(all(sv.rows(p,k)==v for k,v in t.items()) and read_json(p/"summary.json")==s,"Recovery plan readback differs")
    return p,s


def old_positives(g,targets):
    """All high hypotheses from original scene windows and offset recovery."""
    p=g.graph.manifest["identity"]["parents"];batch,bm=exp.open_parent(g.root,p["slc_batch"],
          ("enhancements","sentinel1","slc_registration_batch"),slc_batch.SCHEMA)
    rp,rm=exp.open_parent(g.root,p["slc_recovery"],("enhancements","sentinel1","slc_offset_recovery"),slc_recovery.SCHEMA,slc_recovery.POLICY)
    bpar=bm["identity"]["parents"];rpar=rm["identity"]["parents"]
    require(rpar["batch"]==p["slc_batch"] and rpar["plan_only"] is False and rpar["canonical"]==bpar["canonical"]==p["canonical"]
            and rpar["metadata"]==bpar["metadata"],"Earlier SLC recovery lineage differs")
    radius=bpar["search_radius_px"]
    require(type(radius) is int and 1<=radius<=256,"Invalid original raw search radius")
    scenes=sv.rows(batch,"scenes")
    require(len(scenes)==len(bpar["scene_components"]) and
        {(r["component_path"],r["manifest_sha256"]) for r in scenes}=={(r["path"],r["sha256"]) for r in bpar["scene_components"]}
        and all(r["status"]=="source_checkpoint_complete" for r in scenes),"Original SLC checkpoints incomplete")
    selected={r["scene_id"] for r in targets.values()};old=defaultdict(list)
    def add(rows):
        for r in rows:
            rid=r["raster_id"]
            if rid not in targets or r["status"]!="provisional_high_concordance":continue
            t=targets[rid];require(r["scene_id"]==t["scene_id"] and r["observation_id"]==t["observation_id"] and
                 r["chip_sha256"]==t["chip_sha256"],"Previous high candidate lineage differs")
            old[rid].append(r)
    for s in scenes:
        if s["scene_id"] not in selected:continue
        path,man=exp.open_parent(g.root,dict(path=s["component_path"],sha256=s["manifest_sha256"]),
                 ("enhancements","sentinel1","slc_registration"),slc.SCHEMA,slc.POLICY)
        require(man["identity"]["parents"]==slc_batch.parents(g.root,g.plan,bpar["metadata"],p["canonical"],
                s["scene_id"],radius,bpar["search_strategy"]),"Original raw SLC checkpoint lineage differs")
        for name in ("registrations","window_comparisons"):add(sv.rows(path,name))
    add(sv.rows(rp,"registrations"))
    return old,radius


def component_key(r):
    return tuple(r[k] for k in ("measurement_path","measurement_sha256","polarization","swath","native_channel_index","native_component","source_component"))


def peak_key(r):
    return component_key(r)+tuple(r[k] for k in ("source_x0","source_y0","chip_width","chip_height","orientation"))


def qualify(records,previous,native_count,complete):
    chosen,status=slc.select(records,native_count,complete)
    if not chosen:return [],status
    flat=[r for pair in chosen for r in pair]
    if not all(r.get("exact_pixel_fraction")==1 and r.get("burst_window_valid") is True and r.get("search_boundary") is False for r in flat):
        return [],"nonexact_or_invalid_window_review"
    if not {peak_key(r) for r in previous}<={peak_key(r) for r in flat}:
        return [],"previous_high_peak_conflict_review"
    return chosen,"provisional_exact_common_height_recovery"


def scene_tables(g,sid,targets,priors,chips,obs,previous,radius,reserve):
    out={k:[] for k in SCENE_SPECS};target={r["raster_id"]:r for r in targets}
    groups=defaultdict(list)
    for r in priors:groups[r["measurement_id"],r["raster_id"]].append(r)
    active={rid for rid,r in target.items() if r["status"]=="common_height_native_prior_planned"}
    mset=[m for m in g.measures if m["scene_id"]==sid]
    expected={sv.measurement_id(m) for m in mset}
    require(all({mid for mid,rid0 in groups if rid0==rid}==expected for rid in active),"Prior measurement coverage differs")
    rows=defaultdict(list);failed=set();product=next(bulk._product(r,c) for r,c in zip(g.plan["rows"],g.plan["records"]) if r["scene_id"]==sid)
    scratch=directory(g.root,"enhancements","sentinel1",create=True)
    for m in mset:
        mid=sv.measurement_id(m);pairs=[(rid,groups[mid,rid]) for rid in sorted(active)]
        if not pairs:continue
        inverse,burst=g.models[mid];require(burst is not None,"Expected SLC burst geometry")
        good=sum(p["status"]=="geographic_prior_candidate" for _,rs in pairs for p in rs)
        base=dict(scene_id=sid,measurement_id=mid,measurement_sha256=m["measurement_sha256"],rasters=len(pairs),valid_prior_rows=good)
        # No-image priors still produce a complete component matrix. A reviewed
        # burst alternative is represented explicitly, never passed to match.
        def compare(source):
            for rid,ps in pairs:
                b=fields(target[rid],slc.BASE);mb=fields(m,slc.MEAS)
                try:
                    chip=slc.read_chip(g.root,chips[rid]);ev=json.loads(obs[b["observation_id"]]["evidence_json"])
                    cx,cy=ev.get("center_x"),ev.get("center_y")
                    if not isinstance(cx,(int,float)) or not math.isfinite(cx):cx=None
                    if not isinstance(cy,(int,float)) or not math.isfinite(cy):cy=None
                    valid=[p for p in ps if p["status"]=="geographic_prior_candidate"]
                    windows=valid or [dict(prior_method="common_height_sar_center",status="geographic_prior_no_solution")]
                    # Invalid burst samples remain in the plan; they cannot provide a valid comparison window.
                    rs,ws=slc.compare_windows(source,chip,burst,windows,cx,cy,radius)
                    lookup={p["prior_index"]:p["prior_id"] for p in valid}
                    def expand(r):return dict(b,**mb,**r,prior_id=lookup.get(r.get("prior_index")))
                    rows[rid].extend(expand(r) for r in rs)
                    out["window_comparisons"].extend(expand(r) for r in ws)
                except ERRORS:failed.add(rid)
        try:
            if good:
                with reg.measurement_array(g.root,product,m,scratch,reserve,complex_source=True,
                        archive_sha256=g.products[sid]["archive_sha256"]) as source:compare(source)
            else:compare(None)
            out["measurement_status"].append(dict(base,status="measurement_opened" if good else "no_valid_measurement_prior",error_type=None))
        except ERRORS as exc:
            failed.update(rid for rid,_ in pairs)
            out["measurement_status"].append(dict(base,status="measurement_read_review",error_type=type(exc).__name__))
    for rid,t in sorted(target.items()):
        b=fields(t,slc.BASE);rs=rows[rid];old=previous.get(rid,[]);chosen=[]
        if t["status"]!="common_height_native_prior_planned":status=t["status"]
        elif rid in failed:status="source_chip_or_support_review"
        else:chosen,status=qualify(rs,old,t["native_channel_count"],bool(rs))
        out["raster_evidence"].append(dict(b,baseline_status=t["baseline_status"],recovery_status=t["recovery_status"],
             valid_priors=t["valid_priors"],compared_components=len(rs),scored_components=sum(r.get("ncc") is not None for r in rs),
             previous_high_components=len({peak_key(r) for r in old}),selected_bands=len(chosen),status=status))
        for i,q in chosen:
            m=next(m for m in mset if m["measurement_path"]==i["measurement_path"])
            mid=sv.measurement_id(m);inverse,burst=g.models[mid]
            cid=digest(["native-common-height-transform",rid,mid,peak_key(i),peak_key(q)])
            trn=dict(b,**{k:i[k] for k in ("measurement_path","measurement_sha256","polarization","swath","source_x0","source_y0","orientation")},
                native_i_channel=i["native_channel_index"],native_q_channel=q["native_channel_index"],width_px=i["chip_width"],height_px=i["chip_height"],
                i_ncc=i["ncc"],q_ncc=q["ncc"],**geo.affine(i),status="provisional_exact_common_height_transform",annotation_sha256=m["annotation_sha256"],
                measurement_id=mid,candidate_id=cid,source_prior_i=i["prior_id"],source_prior_q=q["prior_id"])
            out["transforms"].append(trn);w,h=trn["width_px"],trn["height_px"]
            for kind,x,y in (("chip_center",(w-1)/2,(h-1)/2),("upper_left_center",0.,0.),("upper_right_center",w-1.,0.),
                             ("lower_left_center",0.,h-1.),("lower_right_center",w-1.,h-1.)):
                sx,sy=geo.source_xy(trn,x,y)
                out["coordinates"].append(dict(b,**fields(m,slc.MEAS),annotation_sha256=m["annotation_sha256"],measurement_id=mid,candidate_id=cid,
                    point_kind=kind,chip_x=x,chip_y=y,source_x=sx,source_y=sy,**sg.locate(burst,inverse.grid,sx,sy)))
    return {k:typed(v,SCENE_SPECS[k]) for k,v in out.items()}


def score_summary(t):
    rows=t["raster_evidence"]
    return dict(targeted_slc_rasters=len(rows),new_exact_candidate_rasters=sum(r["selected_bands"]>0 for r in rows),
        new_exact_band_transforms=len(t["transforms"]),scored_component_hypotheses=sum(r["scored_components"] for r in rows),
        source_or_chip_reviews=sum(r["status"]=="source_chip_or_support_review" for r in rows),
        measurement_read_reviews=sum(r["status"]=="measurement_read_review" for r in t["measurement_status"]),
        raster_status=dict(Counter(r["status"] for r in rows)),verified_registrations=0,promoted_labels=0,downloaded_bytes=0)


@counted_operation
def score(root,plan_path,*,reserve=25_000_000_000,recompute=False):
    root=acq.filesystem_root(Path(root));p=ov.owned(root,plan_path,FAMILY,direct=True);pm=bulk._plain_manifest(p,SCHEMA);parent=pm["identity"]["parents"]
    require(parent["policy"]==POLICY and type(reserve) is int and reserve>=1_000_000_000,"Invalid recovery policy or scratch reserve")
    g,cp,_=open_comparison(root,parent["comparison"]["path"]);cr,obs,chips,positions=canonical(g)
    require(parent==dict(comparison=ov.ref(root,cp),terrain=g.terrain_ref,range_doppler=g.rd_ref,spatial_vtor=g.graph.ref,canonical=cr,
            review=g.parents["review"],policy=POLICY),"Recovery plan lineage differs")
    tables={k:tr.relation(p,pm,k) for k in PLAN_SPECS}
    require(tables==build_plan(g,obs,chips,positions),"Recovery plan replay differs")
    targets=sv.index(tables["targets"],lambda r:r["raster_id"]);previous,radius=old_positives(g,targets)
    bt=defaultdict(list);bp=defaultdict(list)
    for r in targets.values():bt[r["scene_id"]].append(r)
    for r in tables["priors"]:bp[r["scene_id"]].append(r)
    common=dict(plan=ov.ref(root,p),policy=SCORE_POLICY,radius_px=radius)
    family=directory(root,*SCENE_FAMILY,create=True);index=defaultdict(list)
    if not recompute:
        for d in sorted(family.iterdir()):
            if not d.is_dir() or len(d.name)!=64:continue
            acq.check_plain(d);acq.check_plain(d/"manifest.json");m=read_json(d/"manifest.json");ep=m["identity"]["parents"];sid=ep.get("scene")
            if m["schema"]==SCENE_SCHEMA and sid in bt and ep==dict(common,scene=sid):index[sid].append(d)
    out={k:[] for k in BATCH_SPECS};refs=[];reused=0
    for sid in progress(sorted(bt),desc="Common-height native SLC recovery",report_each=True,quiet=True):
        ep=dict(common,scene=sid);choices=[]
        for d in index[sid]:
            m=bulk._plain_manifest(d,SCENE_SCHEMA);t={k:tr.relation(d,m,k) for k in SCENE_SPECS};s=read_json(d/"summary.json")
            require(s==score_summary(t) and {r["raster_id"] for r in t["raster_evidence"]}=={r["raster_id"] for r in bt[sid]},"Recovery checkpoint differs")
            if not s["source_or_chip_reviews"] and not s["measurement_read_reviews"]:choices.append((d,t,s))
        require(len(choices)<=1,"Multiple complete recovery checkpoints; use --recompute")
        if choices:d,t,s=choices[0];reused+=1
        else:
            t=scene_tables(g,sid,bt[sid],bp[sid],chips,obs,previous,radius,reserve);s=score_summary(t)
            d,_=snapshots.publish(root,SCENE_FAMILY,SCENE_SCHEMA,ep,SCENE_SPECS,t,s)
        ref=ov.ref(root,d);refs.append(ref)
        out["scenes"].append(dict(scene_id=sid,path=ref["path"],sha256=ref["sha256"],targets=len(bt[sid]),
            new_exact_rasters=s["new_exact_candidate_rasters"],status="source_checkpoint_review" if s["source_or_chip_reviews"] or s["measurement_read_reviews"] else "source_checkpoint_complete"))
        for k in SCENE_SPECS:out[k].extend(t[k])
    require(len(out["raster_evidence"])==len(targets) and {r["raster_id"] for r in out["raster_evidence"]}==set(targets),"Recovery raster coverage differs")
    s=dict(score_summary(out),review_rows_preserved=len(tables["review_followup"]),radius_px=radius,
            checkpoint_review_scenes=sum(r["status"]=="source_checkpoint_review" for r in out["scenes"]))
    dest,_=snapshots.publish(root,BATCH_FAMILY,BATCH_SCHEMA,dict(common,scene_components=refs),BATCH_SPECS,out,s,
        csv_tables=("raster_evidence","transforms","coordinates","measurement_status","scenes"))
    require(all(sv.rows(dest,k)==v for k,v in out.items()) and read_json(dest/"summary.json")==s,"Recovery readback differs")
    return dest,dict(s,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(refs)-reused)
