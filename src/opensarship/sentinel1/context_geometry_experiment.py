"""Controlled same-take context experiment at a common zero-ellipsoid height.

Only numerical grid nodes change. No replacement of source coordinates, no
new imagery, no threshold tuning, no accepted registrations or labels.
"""
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
import math

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import (bulk, enrichment_discovery as discovery, enrichment_geometry as geo,
               height_attribution as ha, range_doppler as rd, snapshots,
               spatial_vtor as sv, supplemental, supplemental_projection as sp,
               supplemental_verification as cv, terrain_reconciliation as tr)

FAMILY=("enhancements","sentinel1","context_geometry_projection")
SCHEMA="opensarship-sentinel1-context-geometry-projection-v1"
SCENE_FAMILY=("enhancements","sentinel1","context_geometry_scene")
SCENE_SCHEMA="opensarship-sentinel1-context-geometry-scene-v1"
SCORE_FAMILY=("enhancements","sentinel1","context_geometry_comparison")
SCORE_SCHEMA="opensarship-sentinel1-context-geometry-comparison-v1"
POLICY=("Exact v0.22 search roster, exact source pixel transforms and valid support; "
        "replace only diagnostic grid node latitude/longitude with verified zero-ellipsoid "
        "range-Doppler knots, no extrapolation or mixed fallback; preserve previous priors. "
        "Same-take hypothesis only, no vessel coordinates, identity or label acceptance.")
SCORE_POLICY=POLICY+" Unchanged v0.22 context correlation: "+cv.POLICY
GEOM=sp.SPECS["measurement_geometry"]+" original_knots:i solved_knots:i orbit_asset_id:s eof_sha256:s"
SEARCH_COMPARE=("search_id:s source_scene_id:s target_scene_id:s target_product_type:s dataset:s polarization:s "
                "original_projection_status:s original_context_status:s original_valid_priors:i zero_projection_status:s "
                "zero_valid_priors:i original_latitude:f original_longitude:f zero_latitude:f zero_longitude:f "
                "source_center_shift_m:f")
DISPLACEMENT=("search_id:s prior_id:s target_scene_id:s target_product_type:s target_measurement_id:s "
              "target_swath:s polarization:s burst_index:i original_prior_count:i original_prior_id:s "
              "original_x:f original_y:f zero_x:f zero_y:f pixel_dx:f pixel_dy:f "
              "target_prior_shift_m:f status:s")
PROJECTION_SPECS=dict(searches=sp.SPECS["searches"],priors=sp.SPECS["priors"],
    measurement_geometry=GEOM,search_comparison=SEARCH_COMPARE,prior_displacement=DISPLACEMENT)
COMPARE=("search_id:s source_scene_id:s target_scene_id:s target_product_type:s dataset:s polarization:s "
         "original_status:s zero_status:s original_geographic_priors:i zero_geographic_priors:i "
         "original_scored_priors:i zero_scored_priors:i original_boundary_peaks:i zero_boundary_peaks:i "
         "original_best_ncc:f zero_best_ncc:f original_chosen_prior_id:s zero_chosen_prior_id:s transition:s "
         "original_projection_status:s zero_projection_status:s chosen_target_relation:s refined_pixel_dx:f refined_pixel_dy:f")
STRATA=("target_product_type:s target_scene_id:s searches:i original_unique:i zero_unique:i "
        "gained:i lost:i retained:i neither:i retained_same_target:i retained_different_target:i zero_partial_geometry_unique:i original_priors:i zero_priors:i "
        "original_scored:i zero_scored:i original_boundary_peaks:i zero_boundary_peaks:i")
SCORE_SPECS=dict(cv.BATCH_SPECS,search_comparison=COMPARE,comparison_strata=STRATA)


def typed(rows,spec):
    keys=[x.split(":")[0] for x in spec.split()]
    return [{k:r.get(k) for k in keys} for r in rows]


def open_parent(root,ref,family,schema,policy=None):
    path=ov.owned(root,ref["path"],family,direct=True)
    m=bulk._plain_manifest(path,schema)
    require(ov.ref(root,path)==ref,"Experiment parent fingerprint differs")
    if policy is not None:require(m["identity"]["parents"]["policy"]==policy,"Experiment parent policy differs")
    return path,m


def corrected_points(m,points,solutions):
    """Check exact source-knot identity and reject a whole unsupported grid."""
    by=sv.index(solutions,lambda r:r["xpath"])
    require(len(points)==len(by) and {q["xpath"] for q in points}==set(by),
            "Range-Doppler knot coverage differs from source annotation")
    ids={(r["asset_id"],r["eof_sha256"]) for r in solutions}
    require(len(ids)<=1,"Mixed orbit asset in a single measurement")
    out=[]
    for q in points:
        r=by[q["xpath"]]
        require(all(r[k]==m[k] for k in ("scene_id","measurement_path","annotation_sha256","swath","polarization"))
                and q["member_sha256"]==m["annotation_sha256"] and q["member_path"]==m["annotation_path"]
                and r["solution_id"]==digest(["rd-knot",m["scene_id"],m["measurement_path"],m["annotation_sha256"],q["xpath"]])
                and all(r[k]==q[k] for k in ("line","pixel","azimuth_time_utc","slant_range_time_s"))
                and r["annotation_latitude"]==q["latitude"] and r["annotation_longitude"]==q["longitude"]
                and r["above_sea_height_m"]==q["height_m"],"Range-Doppler source knot provenance differs")
        if rd.solved(r):
            require(r["asset_id"] and r["eof_sha256"] and q["status"] in ("present","slc_terminal_boundary_support")
                and all(math.isfinite(r[k]) for k in ("latitude","longitude","range_closure_m","range_rate_m_s","height_closure_m"))
                and abs(r["range_closure_m"])<=rd.RANGE_CLOSURE_M
                and abs(r["range_rate_m_s"])<=rd.RATE_CLOSURE_M_S and abs(r["height_closure_m"])<=rd.HEIGHT_CLOSURE_M,
                "Invalid solved knot closure or provenance")
            out.append(dict(q,latitude=r["latitude"],longitude=r["longitude"]))
    return out if len(out)==len(points) else [],len(out),next(iter(ids),(None,None))


def load(root,terrain_path):
    root=acq.filesystem_root(Path(root))
    tp=ov.owned(root,terrain_path,tr.FAMILY,direct=True)
    tm=bulk._plain_manifest(tp,tr.SCHEMA);tpar=tm["identity"]["parents"]
    require(tpar["policy"]==tr.POLICY,"Terrain reconciliation policy differs")
    _,hm=open_parent(root,tpar["height_attribution"],ha.FAMILY,ha.SCHEMA,ha.POLICY)
    rp,rm=open_parent(root,hm["identity"]["parents"]["range_doppler"],rd.FAMILY,rd.SCHEMA,rd.POLICY)
    rpar=rm["identity"]["parents"]
    ip,im,roster,_,_=discovery.open_inventory(root,rpar["inventory"]["path"])
    require(ov.ref(root,ip)==rpar["inventory"],"Range-Doppler inventory differs")
    p=im["identity"]["parents"]
    _,roster2,parents,graph,_,cp=discovery.inv.open_inputs(root,p["review"]["path"])
    require(roster==roster2 and all(p[k]==v for k,v in parents.items()),"Closeout inventory lineage differs")
    pp,pm=open_parent(root,parents["projection"],sp.FAMILY,sp.SCHEMA,sp.POLICY)
    cm=bulk._plain_manifest(cp,cv.BATCH_SCHEMA)
    require(ov.ref(root,cp)==parents["context"] and cm["identity"]["parents"]["projection"]==parents["projection"],
            "Context comparison parent differs")
    refs,products,measures,points,_=geo.metadata_inputs(root,im,roster)
    require(refs==rpar["metadata"],"Range-Doppler metadata parent differs")
    ms=[m for s in sorted(measures) for m in sorted(measures[s],key=lambda v:v["measurement_path"])]
    byid=sv.index(ms,sv.measurement_id);bykey=sv.index(ms,sv.key)
    sol=defaultdict(list)
    for r in tr.relation(rp,rm,"knot_solutions"):sol[sv.key(r)].append(r)
    require(set(sol)<=set(bykey),"Unknown range-Doppler measurement")
    bgroup=defaultdict(dict)
    for ref in refs:
        for b in sv.rows(root/ref["path"],"bursts"):
            key=sv.key(b)
            if key not in bykey or b["member_sha256"]!=bykey[key]["annotation_sha256"]:continue
            k=b["burst_index"];require(k not in bgroup[key] or bgroup[key][k]==b,"Conflicting burst record")
            bgroup[key][k]=b
    modified=[];usable=[];info={}
    for m in ms:
        key=sv.key(m)
        z,n,(aid,sha)=corrected_points(m,points[key],sol[key])
        info[key]=dict(original_knots=len(points[key]),solved_knots=n,orbit_asset_id=aid,eof_sha256=sha)
        if z:usable.append(m);modified.extend(z)
    types={r["scene_id"]:r["product_type"] for r in roster}
    geom,quality=sp.models(usable,modified,[b for key in sorted(bgroup) for _,b in sorted(bgroup[key].items())],types)
    qby=sv.index(quality,sv.key)
    quality=[dict(qby.get(sv.key(m),{**{k:m[k] for k in ("scene_id","measurement_path","measurement_sha256","annotation_sha256","polarization","swath")},
                  "status":"range_doppler_grid_unavailable","usable_cells":0,"skipped_cells":None}),**info[sv.key(m)]) for m in ms]
    require(len(quality)==tm["counts"]["terrain_profile_summary"],"Terrain/geometry measurement roster differs")
    # The measurement paths and hashes remain those of the original native data.
    models={sv.measurement_id(m):geom[sv.key(m)] for m in ms if sv.key(m) in geom}
    plan=bulk.open_plan(root,parents["canonical_plan"]["path"])
    sup=supplemental.open_plan(root,parents["supplemental_plan"]["path"])
    require(bulk._plan_ref(root,plan)==parents["canonical_plan"] and bulk._plan_ref(root,sup)==parents["supplemental_plan"],
            "Experiment plan lineage differs")
    original=sv.rows(pp,"searches");baseline=sv.index(sv.rows(cp,"searches"),lambda r:r["search_id"])
    oldpriors=sv.rows(pp,"priors");cand=sv.rows(cp,"candidates")
    require(len(original)==len(baseline)==pm["counts"]["searches"]==cm["counts"]["searches"]
        and {r["search_id"] for r in original}==set(baseline)
        and all(all(r[k]==baseline[r["search_id"]][k] for k in (x.split(":")[0] for x in sp.BASE.split())) for r in original)
        and {r["prior_id"] for r in oldpriors if r["status"]=="geographic_prior_candidate"}=={r["prior_id"] for r in cand}
        and len(cand)==cm["counts"]["candidates"],"Baseline context coverage differs")
    return SimpleNamespace(root=root,terrain_ref=ov.ref(root,tp),rd_ref=ov.ref(root,rp),parents=parents,
        graph=graph,roster={r["scene_id"]:r for r in roster},products=products,measures=ms,byid=byid,
        geometry=geom,models=models,quality=quality,plan=plan,sup=sup,original=original,baseline=baseline,
        oldpriors=oldpriors,oldcandidates=cand)


def one_search(old,transform,center,target,product,measures,geometry,model):
    fields=("source_measurement_id","source_measurement_sha256","source_scene_id","source_raster_id","source_chip_sha256",
            "source_x","source_y","dataset","observation_id","patch_id","polarization","target_scene_id","target_product_type")
    require(transform["transform_id"]==old["source_transform_id"] and (center is None or
            (center["source_x"]==old["source_x"] and center["source_y"]==old["source_y"]
             and center["latitude"]==old["source_latitude"] and center["longitude"]==old["source_longitude"])),
            "Original source center lineage differs")
    candidate=dict(center) if center else None
    if candidate and candidate["status"] in sv.GEO_OK:
        try:
            require(model is not None,"No solved source geometry")
            lat,lon=cv.forward(model,candidate["source_x"],candidate["source_y"])
            candidate.update(latitude=lat,longitude=lon)
        except ValueError:candidate.update(latitude=None,longitude=None,status="zero_source_geometry_review")
    elif candidate:candidate.update(latitude=None,longitude=None)
    # Preserve the search identifier across the controlled experiment.
    new,ps=next(sp.project(target,product,[transform],{transform["transform_id"]:candidate} if candidate else {},
                            measures,geometry))
    require(new["search_id"]==old["search_id"] and all(new[k]==old[k] for k in fields),
            "Search source/target identity changed")
    return new,ps


def displacement(p,old,model):
    rows=[r for r in old if r["status"]=="geographic_prior_candidate" and
          (r["target_measurement_id"],r["burst_index"])==(p["target_measurement_id"],p["burst_index"])]
    result={k:p[k] for k in ("search_id","prior_id","target_scene_id","target_product_type","target_measurement_id",
            "target_swath","polarization","burst_index")}
    result.update(original_prior_count=len(rows),zero_x=p["target_x"],zero_y=p["target_y"],
                  status="new_prior_no_original" if not rows else "multiple_original_priors")
    if len(rows)==1:
        a=rows[0];result.update(original_prior_id=a["prior_id"],original_x=a["target_x"],original_y=a["target_y"],
            pixel_dx=p["target_x"]-a["target_x"],pixel_dy=p["target_y"]-a["target_y"],status="paired_prior_geometry_review")
        try:
            offset=rd.annotation_distance(cv.forward(model,a["target_x"],a["target_y"]),
                                          cv.forward(model,p["target_x"],p["target_y"]))
            result.update(target_prior_shift_m=offset,status="paired_prior_displacement_diagnostic")
        except ValueError:pass
    return result


def projection_tables(g):
    transforms=sv.index(g.graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    centers=sv.index(g.graph.read("coordinates",filters=[("point_kind","=","chip_center")]).to_pylist(),lambda r:r["transform_id"])
    mt=defaultdict(list);prior=defaultdict(list);by_scene=defaultdict(list)
    for m in g.measures:mt[m["scene_id"]].append(m)
    for r in g.oldpriors:prior[r["search_id"]].append(r)
    for old in g.original:by_scene[old["target_scene_id"]].append(old)
    sup=sv.index(g.sup["rows"],lambda r:r["scene_id"])
    out={k:[] for k in PROJECTION_SPECS};out["measurement_geometry"]=g.quality
    for scene in progress(sorted(by_scene),desc="Common-height projection"):
        target=g.roster[scene]
        require(target["scope"]=="supplemental","Target is not supplemental")
        for old in by_scene[scene]:
            sid=old["search_id"];t=transforms[old["source_transform_id"]];center=centers.get(t["transform_id"])
            require(t["scene_id"] in sup[scene]["linked_canonical_scenes"] and g.roster[t["scene_id"]]["scope"]=="canonical",
                    "Original search does not have same-take plan lineage")
            m=g.byid[t["measurement_id"]]
            require(m["measurement_sha256"]==t["measurement_sha256"] and t["measurement_id"]==old["source_measurement_id"]
                    and m["scene_id"]==t["scene_id"] and m["polarization"]==t["polarization"],"Source measurement lineage differs")
            r,ps=one_search(old,t,center,target,g.products[scene],mt[scene],g.geometry,g.models.get(t["measurement_id"]))
            out["searches"].append(r);out["priors"].extend(ps)
            out["search_comparison"].append(dict(search_id=sid,source_scene_id=r["source_scene_id"],target_scene_id=scene,
                target_product_type=target["product_type"],dataset=r["dataset"],polarization=r["polarization"],
                original_projection_status=old["status"],original_context_status=g.baseline[sid]["status"],
                original_valid_priors=old["valid_priors"],zero_projection_status=r["status"],zero_valid_priors=r["valid_priors"],
                original_latitude=old["source_latitude"],original_longitude=old["source_longitude"],
                zero_latitude=r["source_latitude"],zero_longitude=r["source_longitude"],
                source_center_shift_m=rd.annotation_distance((old["source_latitude"],old["source_longitude"]),(r["source_latitude"],r["source_longitude"]))))
            for p in ps:
                if p["status"]=="geographic_prior_candidate":
                    out["prior_displacement"].append(displacement(p,prior[sid],g.models[p["target_measurement_id"]]))
    require(len(out["searches"])==len(g.original) and {r["search_id"] for r in out["searches"]}==set(g.baseline),
            "Experiment search roster differs")
    return {k:typed(v,PROJECTION_SPECS[k]) for k,v in out.items()}


def project_summary(t):
    s=t["search_comparison"];d=t["prior_displacement"];q=t["measurement_geometry"]
    out=dict(searches=len(s),measurements=len(q),usable_measurements=sum(r["status"]=="geometry_candidate" for r in q),
        original_valid_priors=sum(r["original_valid_priors"] for r in s),zero_valid_priors=sum(r["zero_valid_priors"] for r in s),
        source_center_shift_median_m=geo.percentile([r["source_center_shift_m"] for r in s if r["source_center_shift_m"] is not None],50),
        source_center_shift_max_m=geo.maximum([r["source_center_shift_m"] for r in s if r["source_center_shift_m"] is not None]),
        paired_prior_shift_median_m=geo.percentile([r["target_prior_shift_m"] for r in d if r["target_prior_shift_m"] is not None],50),
        paired_prior_shift_max_m=geo.maximum([r["target_prior_shift_m"] for r in d if r["target_prior_shift_m"] is not None]),
        prior_status=dict(Counter(r["status"] for r in d)),zero_projection_status=dict(Counter(r["zero_projection_status"] for r in s)),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    return out


@counted_operation
def project(root,terrain_path):
    g=load(root,terrain_path);tables=projection_tables(g);summary=project_summary(tables)
    path,_=snapshots.publish(g.root,FAMILY,SCHEMA,dict(terrain_reconciliation=g.terrain_ref,range_doppler=g.rd_ref,
        baseline_projection=g.parents["projection"],baseline_context=g.parents["context"],policy=POLICY),
        PROJECTION_SPECS,tables,summary,csv_tables=("measurement_geometry","search_comparison","prior_displacement"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Projection readback differs")
    return path,summary


def comparison(old,new,oldc,newc,projection):
    require(old["search_id"]==new["search_id"],"Search comparison identity differs")
    a=old["status"]=="unique_context_candidate";b=new["status"]=="unique_context_candidate"
    target_relation="not_both_unique";dx=dy=None
    if a and b:
        ox=[r for r in oldc if r["prior_id"]==old["chosen_prior_id"]]
        nx=[r for r in newc if r["prior_id"]==new["chosen_prior_id"]]
        require(len(ox)==len(nx)==1,"Chosen image-context candidate not uniquely retained")
        x,y=ox[0],nx[0]
        if (x["target_measurement_id"],x["burst_index"])==(y["target_measurement_id"],y["burst_index"]):
            target_relation="same_measurement_and_burst"
            dx=y["refined_x"]-x["refined_x"];dy=y["refined_y"]-x["refined_y"]
        else:target_relation="different_measurement_or_burst"
    require(old["geographic_priors"]==len(oldc) and new["geographic_priors"]==len(newc),"Search candidate accounting differs")
    return dict({k:new[k] for k in ("search_id","source_scene_id","target_scene_id","target_product_type","dataset","polarization")},
       original_status=old["status"],zero_status=new["status"],original_geographic_priors=old["geographic_priors"],
       zero_geographic_priors=new["geographic_priors"],original_scored_priors=old["scored_priors"],zero_scored_priors=new["scored_priors"],
       original_boundary_peaks=sum(r["boundary"] is True for r in oldc),zero_boundary_peaks=sum(r["boundary"] is True for r in newc),
       original_best_ncc=old.get("best_ncc"),zero_best_ncc=new.get("best_ncc"),
       original_chosen_prior_id=old.get("chosen_prior_id"),zero_chosen_prior_id=new.get("chosen_prior_id"),
       transition="retained" if a and b else "lost" if a else "gained" if b else "neither",
       original_projection_status=projection["original_projection_status"],zero_projection_status=projection["zero_projection_status"],
       chosen_target_relation=target_relation,refined_pixel_dx=dx,refined_pixel_dy=dy)


def strata(rows):
    groups=defaultdict(list)
    for r in rows:
        for key in ((r["target_product_type"],None),(r["target_product_type"],r["target_scene_id"])):
            groups[key].append(r)
    out=[]
    for (typ,scene),rs in sorted(groups.items(),key=lambda kv:repr(kv[0])):
        n=Counter(r["transition"] for r in rs)
        d=dict(target_product_type=typ,target_scene_id=scene,searches=len(rs),original_unique=n["retained"]+n["lost"],
            zero_unique=n["retained"]+n["gained"],**{k:n[k] for k in ("gained","lost","retained","neither")},
            retained_same_target=sum(r["chosen_target_relation"]=="same_measurement_and_burst" for r in rs),
            retained_different_target=sum(r["chosen_target_relation"]=="different_measurement_or_burst" for r in rs),
            zero_partial_geometry_unique=sum(r["zero_status"]=="unique_context_candidate" and
                r["zero_projection_status"]=="partial_target_geometry_review" for r in rs))
        for name in ("original","zero"):
            for field in ("geographic_priors","scored_priors","boundary_peaks"):
                col={"geographic_priors":"priors","scored_priors":"scored"}.get(field,field)
                d[name+"_"+col]=sum(r[name+"_"+field] for r in rs)
        out.append(d)
    return out


@counted_operation
def score(root,projection_path,*,scene=None,reserve=25_000_000_000,recompute=False):
    root=acq.filesystem_root(Path(root));pp=ov.owned(root,projection_path,FAMILY,direct=True)
    pm=bulk._plain_manifest(pp,SCHEMA);p=pm["identity"]["parents"];require(p["policy"]==POLICY,"Projection policy differs")
    g=load(root,p["terrain_reconciliation"]["path"])
    require(g.terrain_ref==p["terrain_reconciliation"] and g.rd_ref==p["range_doppler"]
        and g.parents["context"]==p["baseline_context"] and g.parents["projection"]==p["baseline_projection"],
        "Experiment projection lineage differs")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    pc=sv.index(tr.relation(pp,pm,"search_comparison"),lambda r:r["search_id"])
    sr=tr.relation(pp,pm,"searches");pr=[r for r in tr.relation(pp,pm,"priors") if r["status"]=="geographic_prior_candidate"]
    counts=Counter(r["search_id"] for r in pr)
    require(len(sr)==len(g.baseline) and {r["search_id"] for r in sr}==set(g.baseline)==set(pc) and
        all(r["valid_priors"]==counts[r["search_id"]] for r in sr),"Experiment prior coverage differs")
    for r in pr:
        m=g.byid[r["target_measurement_id"]];a=g.byid[r["source_measurement_id"]]
        require(m["scene_id"]==r["target_scene_id"] and a["scene_id"]==r["source_scene_id"]
            and m["measurement_sha256"]==r["target_measurement_sha256"] and a["measurement_sha256"]==r["source_measurement_sha256"]
            and m["annotation_sha256"]==r["target_annotation_sha256"] and m["polarization"]==a["polarization"]==r["polarization"],
            "Experiment prior measurement provenance differs")
    selected=sorted(s["scene_id"] for s in g.roster.values() if s["scope"]=="supplemental")
    require(scene is None or scene in selected,"Scene is outside supplemental roster")
    if scene:selected=[scene]
    bysearch=defaultdict(list);byprior=defaultdict(list);oldc=defaultdict(list)
    for r in sr:bysearch[r["target_scene_id"]].append(r)
    for r in pr:byprior[r["target_scene_id"]].append(r)
    for r in g.oldcandidates:oldc[r["search_id"]].append(r)
    source={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.plan["rows"],g.plan["records"])}
    target={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.sup["rows"],g.sup["records"])}
    scratch=directory(root,"enhancements","sentinel1",create=True);family=directory(root,*SCENE_FAMILY,create=True)
    parents=dict(projection=ov.ref(root,pp),policy=SCORE_POLICY)
    index=defaultdict(list)
    if not recompute:
        for d in sorted(family.iterdir()):
            if not d.is_dir() or len(d.name)!=64:continue
            acq.check_plain(d);acq.check_plain(d/"manifest.json");m=read_json(d/"manifest.json")
            p0=m.get("identity",{}).get("parents",{});sid=p0.get("scene")
            if m.get("schema")==SCENE_SCHEMA and sid in selected and p0==dict(parents,scene=sid):index[sid].append(d)
    tables={k:[] for k in SCORE_SPECS};refs=[];reused=0
    for sid in progress(selected,desc="Common-height context checkpoints",report_each=True,quiet=True):
        ss,ps=bysearch[sid],byprior[sid];ep=dict(parents,scene=sid);choices=[]
        for path in index[sid]:
            m=bulk._plain_manifest(path,SCENE_SCHEMA)
            t={k:tr.relation(path,m,k) for k in cv.SPECS};s=read_json(path/"summary.json")
            require(s==cv.metrics(t) and {r["search_id"] for r in t["searches"]}=={r["search_id"] for r in ss}
                    and {r["prior_id"] for r in t["candidates"]}=={r["prior_id"] for r in ps},"Experiment checkpoint differs")
            if s["measurement_pair_reviews"]==0:choices.append((path,t,s))
        require(len(choices)<=1,"Multiple complete experiment checkpoints; use --recompute")
        if choices:path,t,s=choices[0];reused+=1
        else:
            t=cv.run_scene(root,sid,ss,ps,g.models,g.models,g.byid,g.byid,source,target,g.products,g.products,scratch,reserve)
            # cv.run_scene may omit unscored fields. Normalize before hashing.
            t={k:typed(v,cv.SPECS[k]) for k,v in t.items()};s=cv.metrics(t)
            path,_=snapshots.publish(root,SCENE_FAMILY,SCENE_SCHEMA,ep,cv.SPECS,t,s)
        ref=ov.ref(root,path);refs.append(ref)
        tables["scenes"].append(dict(scene_id=sid,component_path=ref["path"],manifest_sha256=ref["sha256"],
            **{k:s[k] for k in ("geographic_searches","valid_geographic_priors","scored_priors","unique_context_searches","dual_band_consistent")},
            status="source_checkpoint_complete" if s["measurement_pair_reviews"]==0 else "source_checkpoint_review"))
        for k in cv.SPECS:tables[k].extend(t[k])
        nc=defaultdict(list)
        for r in t["candidates"]:nc[r["search_id"]].append(r)
        for r in t["searches"]:
            tables["search_comparison"].append(comparison(g.baseline[r["search_id"]],r,oldc[r["search_id"]],nc[r["search_id"]],pc[r["search_id"]]))
    tables["comparison_strata"]=strata(tables["search_comparison"])
    summary=dict(cv.metrics(tables),selected_products=len(selected),checkpoint_review_scenes=sum(r["status"]=="source_checkpoint_review" for r in tables["scenes"]),
        comparison_by_type={r["target_product_type"]:{k:v for k,v in r.items() if k not in ("target_product_type","target_scene_id")} for r in tables["comparison_strata"] if r["target_scene_id"] is None},
        promoted_labels=0,downloaded_bytes=0)
    path,_=snapshots.publish(root,SCORE_FAMILY,SCORE_SCHEMA,dict(parents,scene_components=refs,selected_scene=scene),
        SCORE_SPECS,tables,summary,csv_tables=("scenes","search_comparison","comparison_strata","band_consistency","measurement_pairs"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Context comparison readback differs")
    return path,dict(summary,reused_scene_checkpoints=reused,computed_scene_checkpoints=len(selected)-reused)
