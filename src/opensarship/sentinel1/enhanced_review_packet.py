"""Offline D39 visual review workbench; no association or label acceptance.

Select a purposive, scene-stratified pilot, preserve every origin/anchor,
and display only verified original measurement pixels. The packet is a
local review aid, not an independently sampled validation set.
"""
import csv
import html
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import tempfile

import numpy as np

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..ossdd.acquisition import directory
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require, write_json
from . import enhanced_localization as loc
from . import bulk, geolocation as geo, native_common_height_recovery as rec
from . import registration as reg, spatial_vtor as sv, terrain_reconciliation as tr
from . import supplemental_verification as cv

FAMILY=("enhancements","sentinel1","enhanced_review_packet")
SCHEMA="opensarship-sentinel1-enhanced-review-packet-v1"
POLICY="Purposive scene-stratified weak/median/strong control margin, incomplete support, all competition/affine cases, largest cross-kind separation; no inference or promotion."
WIN="all_local_controls_outscored_review"
SUPPORT="local_scoring_support_review"
DECISIONS=("supported","ambiguous","not_supported","not_reviewable")
MAX_CROP=1024


def select(units, rows, all_units=False):
    by=defaultdict(list);reasons=defaultdict(set)
    for u in units:by[u["target_scene_id"]].append(u)
    def mark(u,why):reasons[u["unit_id"]].add(why)
    for scene, us in sorted(by.items()):
        wins=sorted((u for u in us if u["status"]==WIN),
                    key=lambda u:(u["minimum_control_margin"],u["unit_id"]))
        if wins:
            for i,why in ((0,"scene_low_margin"),((len(wins)-1)//2,"scene_median_margin"),(-1,"scene_high_margin")):
                mark(wins[i],why)
        incomplete=sorted((u for u in us if u["status"]==SUPPORT),
                          key=lambda u:(u["scored_rows"]/max(1,u["localization_rows"]),u["unit_id"]))
        if incomplete:mark(incomplete[0],"scene_incomplete_support")
        for u in us:
            if u["status"] not in (WIN,SUPPORT):mark(u,"exception_status")
    for r in rows:
        if r["status"]=="local_affine_review":reasons[r["unit_id"]].add("affine_support_exception")
    for u in sorted((u for u in units if u["cross_kind_max_centroid_separation_m"] is not None),
                    key=lambda u:(-u["cross_kind_max_centroid_separation_m"],u["unit_id"]))[:3]:
        mark(u,"largest_cross_kind_separation")
    if all_units:
        for u in units:mark(u,"all_units")
    out=[dict(u,selection_reasons=";".join(sorted(reasons[u["unit_id"]]))) for u in units if u["unit_id"] in reasons]
    return sorted(out,key=lambda u:(u["target_scene_id"],u["unit_id"]))


def load_scored(root,path):
    p=ov.owned(root,path,loc.FAMILY,direct=True);m=bulk._plain_manifest(p,loc.SCHEMA)
    parents=m["identity"]["parents"]
    require(parents["scored"] is True and parents["policy"]==loc.POLICY,"Use the scored D39 localization component")
    rows=tr.relation(p,m,"localization_evidence");units=tr.relation(p,m,"unit_review")
    conflicts=tr.relation(p,m,"overlap_conflicts");scenes=tr.relation(p,m,"scenes")
    by=defaultdict(list)
    for r in rows:by[r["target_scene_id"]].append(r)
    require(len(scenes)==len(parents["scene_components"])==len(by)
        and {s["scene_id"] for s in scenes}==set(by),"Localization scene roster differs")
    require({(s["component_path"],s["manifest_sha256"]) for s in scenes}==
            {(ref["path"],ref["sha256"]) for ref in parents["scene_components"]},"Localization scene references differ")
    base={k:v for k,v in parents.items() if k!="scene_components"}
    for s in scenes:
        ref=dict(path=s["component_path"],sha256=s["manifest_sha256"])
        sp,sm=loc.exp.open_parent(root,ref,loc.SCENE_FAMILY,loc.SCENE_SCHEMA,loc.POLICY)
        sr=tr.relation(sp,sm,"localization_evidence")
        require(sm["identity"]["parents"]==dict(base,scene=s["scene_id"])
                and sr==by[s["scene_id"]] and s["rows"]==len(sr)
                and s["scored_rows"]==sum(r["localized_ncc"] is not None for r in sr),"Localization checkpoint differs")
    plan,pm=loc.exp.open_parent(root,parents["plan"],loc.vp.FAMILY,loc.vp.SCHEMA,loc.vp.POLICY)
    require(pm["identity"]["parents"]["enhanced_review"]==parents["enhanced_review"],"Localization plan lineage differs")
    old_units=tr.relation(plan,pm,"review_units")
    computed,competing=loc.overlap_conflicts(rows)
    require(computed==conflicts and loc.unit_results(old_units,rows,True,competing)==units,"Localization review replay differs")
    return p,parents,units,rows


def pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def figures(stage,units,rows):
    """All units, regardless of selection; missing score is not zero."""
    plt=pyplot();colors={WIN:"#26846a",SUPPORT:"#c79537","local_control_competition_review":"#b64040"}
    names={WIN:"All controls outscored",SUPPORT:"Incomplete scoring support","local_control_competition_review":"Control competition"}
    def style(status):return colors.get(status,"#777777"),names.get(status,status)
    fig,axs=plt.subplots(1,2,figsize=(12,4.5),layout="constrained")
    for status in sorted({u["status"] for u in units}):
        a=[u for u in units if u["status"]==status and u["minimum_local_ncc"] is not None]
        c,n=style(status)
        axs[0].scatter([u["minimum_local_ncc"] for u in a],[u["minimum_control_margin"] for u in a],s=15,alpha=.75,c=c,label=n)
        margins=sorted(u["minimum_control_margin"] for u in a)
        if margins:
            axs[1].step([margins[0]]+margins,np.arange(len(margins)+1)/len(margins),where="post",c=c,label=n)
            if len(margins)==1:axs[1].scatter(margins,[1],c=c,s=20)
    axs[0].axhline(0,color="black",lw=.7);axs[0].set(xlabel="Minimum localized NCC",ylabel="Minimum target − best control NCC")
    axs[1].set(xlabel="Minimum control margin",ylabel="Fraction of scored units within status",ylim=(0,1.05))
    axs[0].legend(fontsize=8);fig.suptitle("D39 localization diagnostics — not acceptance thresholds")
    fig.savefig(stage/"score_diagnostics.png",dpi=140);plt.close(fig)
    fig,axs=plt.subplots(1,2,figsize=(12,4.8),layout="constrained")
    scenes=sorted({u["target_scene_id"] for u in units});statuses=sorted({u["status"] for u in units})
    counts=Counter((u["target_scene_id"],u["status"]) for u in units)
    left=np.zeros(len(scenes))
    for status in statuses:
        c,n=style(status);x=np.array([counts[s,status] for s in scenes]);axs[0].barh(range(len(scenes)),x,left=left,color=c,label=n);left+=x
    axs[0].set(yticks=range(len(scenes)),yticklabels=[f"{i+1:02d} · {s[-12:]}" for i,s in enumerate(scenes)],xlabel="Observation review units",title="Target scenes");axs[0].legend(fontsize=7)
    counts=Counter((r["annotation_kind"],r["status"]) for r in rows if r["localized_ncc"] is None)
    failures=sorted({s for k,s in counts});kinds=sorted({k for k,s in counts});left=np.zeros(len(failures))
    for k in kinds:
        x=np.array([counts[k,s] for s in failures]);axs[1].barh(range(len(failures)),x,left=left,label=k.upper());left+=x
    axs[1].set(yticks=range(len(failures)),yticklabels=[s.replace("local_","").replace("_review","").replace("_"," ") for s in failures],xlabel="Evidence rows (correlated)",title="Incomplete scoring reasons")
    if kinds:
        for i,total in enumerate(left):axs[1].annotate(f"{int(total):,}",(total,i),xytext=(4,0),textcoords="offset points",va="center",fontsize=9)
        axs[1].set_xlim(0,max(left)*1.15)
        axs[1].legend()
    fig.savefig(stage/"scene_support.png",dpi=140);plt.close(fig)
    fig,ax=plt.subplots(figsize=(7,4.5),layout="constrained")
    for status in statuses:
        a=[u for u in units if u["status"]==status and u["cross_kind_min_iou"] is not None]
        c,n=style(status);ax.scatter([u["cross_kind_min_iou"] for u in a],[u["cross_kind_max_centroid_separation_m"] for u in a],s=14,alpha=.75,c=c,label=n)
    ax.set(xlabel="Minimum AABB–RBB IoU",ylabel="Maximum centroid separation (m)",title="Annotation geometry sensitivity (not vessel dimensions)")
    ax.legend(fontsize=8);fig.savefig(stage/"annotation_geometry.png",dpi=140);plt.close(fig)


def native_crop(array,polygons,burst=None,burst_index=None):
    pts=np.concatenate([np.asarray(p,dtype=float) for p in polygons])
    require(np.isfinite(pts).all(),"Nonfinite review footprint")
    lo=np.floor(pts.min(axis=0)).astype(int);hi=np.ceil(pts.max(axis=0)).astype(int)+1
    # Include all projected boxes. Padding may be clipped but boxes never are.
    require(0<=lo[0]<hi[0]<=array.shape[1] and 0<=lo[1]<hi[1]<=array.shape[0],"review_footprint_outside_measurement")
    require(max(hi-lo)<=MAX_CROP,"review_footprint_exceeds_display_bound")
    pad=min(64,max(12,int(max(hi-lo)*.4)))
    x0,y0=np.maximum(lo-pad,0);x1,y1=np.minimum(hi+pad,[array.shape[1],array.shape[0]])
    if burst:
        require(burst_index is not None and y0//burst.lines<=burst_index<=(y1-1)//burst.lines,"review_burst_unavailable")
        y0=max(y0,burst_index*burst.lines);y1=min(y1,(burst_index+1)*burst.lines)
        require(y0<=lo[1] and y1>=hi[1],"review_footprint_crosses_burst")
    a=np.asarray(array[y0:y1,x0:x1]);a=np.log1p(np.abs(a.astype(np.complex64) if np.iscomplexobj(a) else a.astype(np.float32)))
    valid=np.isfinite(a)
    if burst:
        _,first,last=burst.bursts[burst_index]
        xs=np.arange(x0,x1)[None,:];j=np.arange(y0,y1)-burst_index*burst.lines
        f=np.asarray(first)[j,None];l=np.asarray(last)[j,None]
        valid &= (f>=0)&(xs>=f)&(xs<=l)
    require(valid.any(),"review_no_valid_display_samples")
    low,high=np.percentile(a[valid],[1,99.7])
    return np.ma.array(a,mask=~valid),(int(x0),int(x1),int(y0),int(y1)),float(low),float(max(high,low+1e-6))


def chip_outline(t):
    w,h=t["width_px"]-1,t["height_px"]-1
    return [geo.source_xy(t,x,y) for x,y in [(0,0),(w,0),(w,h),(0,h)]]


def plot_native(path,rs,source,target,sm,tm,transforms):
    plt=pyplot()
    supported=[r for r in rs if r["source_polygon_json"] is not None and r["target_polygon_json"] is not None]
    require(bool(supported),"review_no_supported_polygon")
    require(len({r["burst_index"] for r in supported})==1,"review_multiple_bursts")
    fig,axs=plt.subplots(2,2,figsize=(10,8),layout="constrained")
    try:
        for col,(array,model,key,title) in enumerate(((source,sm,"source","Canonical original"),(target,tm,"target","Supplemental original"))):
            ps=[json.loads(r[key+"_polygon_json"]) for r in supported]
            data,extent,low,high=native_crop(array,ps,model[1],supported[0]["burst_index"] if key=="target" else None)
            x0,x1,y0,y1=extent
            for i,ax in enumerate(axs[:,col]):
                cmap=plt.get_cmap("gray").copy();cmap.set_bad("#572d6d")
                ax.imshow(data,cmap=cmap,vmin=low,vmax=high,extent=(x0-.5,x1-.5,y1-.5,y0-.5),interpolation="nearest")
                ax.set(xlabel="Native range pixel",ylabel="Native azimuth line",title=title+(" — raw" if i==0 else " — overlays"))
            ax=axs[1,col]
            for r,p in zip(supported,ps):
                a=np.asarray(p+[p[0]])
                ax.plot(a[:,0],a[:,1],color="#ffcb52" if r["annotation_kind"]=="aabb" else "#50ecab",
                        ls="-" if r["origin"]==0 else "--",lw=1.2 if r["context_anchor"]=="opensarship" else .65,alpha=.92)
            if key=="source":
                for field,c in (("native_transform_id","#34bfff"),("source_transform_id","#fa7ee5")):
                    for id in sorted({r[field] for r in supported}):
                        p=chip_outline(transforms[id]);a=np.asarray(p+[p[0]])
                        ax.plot(a[:,0],a[:,1],color=c,ls=":",lw=1.5)
            ax.set(xlim=(x0-.5,x1-.5),ylim=(y1-.5,y0-.5))
        fig.suptitle(f"{rs[0]['polarization']} | native pixels (not north-up) | raw log amplitude, independent contrast")
        fig.savefig(path,dpi=120)
    finally:plt.close(fig)


def plot_controls(path,r,source,target,sm,tm):
    """Replay the actual scored lattice for the weakest available witness."""
    half=(round(r["control_shift_m"]/loc.STEP)-1)//2;stride=2*half+1
    require(half>=2 and half+stride<=loc.MAX_HALF,"Control lattice differs")
    p=json.loads(r["source_polygon_json"]);origin=cv.forward(sm,r["source_center_x"],r["source_center_y"])
    poly=np.array([cv.en(cv.forward(sm,*q),origin) for q in p]);mask=loc.mask_for(poly,half)
    s=loc.sample_grid(source,sm,r["source_center_x"],r["source_center_y"],half,None)
    t=loc.sample_grid(target,tm,r["target_center_x"],r["target_center_y"],half+stride,r["burst_index"])
    def get(dx,dy):return t[stride+dy:stride+dy+2*half+1,stride+dx:stride+dx+2*half+1]
    qs=[("Target",0,0,"localized_ncc"),("East",stride,0,"control_east_ncc"),("West",-stride,0,"control_west_ncc"),("North",0,stride,"control_north_ncc"),("South",0,-stride,"control_south_ncc")]
    plt=pyplot();fig,axs=plt.subplots(2,3,figsize=(10,7),layout="constrained")
    try:
        ars=[("Source",s)]
        for name,dx,dy,key in qs:
            a=get(dx,dy);score=loc.ncc(s[mask],a[mask])
            require(score is not None and math.isclose(score,r[key],rel_tol=1e-5,abs_tol=1e-5),"Control score replay differs")
            ars.append((f"{name} NCC={score:.3f}",a))
        for ax,(name,a) in zip(axs.flat,ars):
            # The replay is smoothed, tangent-grid amplitude, not raw pixels.
            ax.imshow(a,origin="lower",cmap="gray",extent=(-half*loc.STEP,half*loc.STEP,-half*loc.STEP,half*loc.STEP),interpolation="nearest")
            ax.contour(np.arange(-half,half+1)*loc.STEP,np.arange(-half,half+1)*loc.STEP,mask.astype(float),levels=[.5],colors=["#ffcb52"],linewidths=1)
            ax.set(title=name,xlabel="East (m)",ylabel="North (m)")
        fig.suptitle(f"Weakest scored witness | {r['polarization']} {r['annotation_kind'].upper()} | origin {r['origin']} | {r['context_anchor']}")
        fig.savefig(path,dpi=120)
    finally:plt.close(fig)


def render(stage,g,queue,rows,reserve):
    ids={u["unit_id"] for u in queue};by=defaultdict(list);selected=defaultdict(list);images=defaultdict(list)
    for r in rows:
        if r["unit_id"] in ids:
            selected[r["unit_id"]].append(r)
            by[r["source_measurement_id"],r["target_measurement_id"],r["unit_id"]].append(r)
    weakest={u:min((r for r in rs if r["localized_ncc"] is not None),key=lambda r:(r["local_control_margin"],r["localization_id"]),default=None) for u,rs in selected.items()}
    transforms=sv.index(g.graph.read("transforms").to_pylist(),lambda t:t["transform_id"])
    source_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.plan["rows"],g.plan["records"])}
    target_products={r["scene_id"]:bulk._product(r,c) for r,c in zip(g.sup["rows"],g.sup["records"])}
    groups=defaultdict(lambda:defaultdict(list))
    for (sid,tid,u),rs in by.items():groups[sid][tid].append((u,rs))
    scratch=directory(g.root,"enhancements","sentinel1",create=True)
    # One extraction per source measurement, then each target pair; no nested progress.
    for sid in progress(sorted(groups),desc="D39 review original measurements",quiet=True):
        sm=g.byid[sid];ss=sm["scene_id"]
        with reg.measurement_array(g.root,source_products[ss],sm,scratch,reserve,complex_source=g.roster[ss]["product_type"]=="SLC",archive_sha256=g.products[ss]["archive_sha256"]) as source:
            for tid,items in sorted(groups[sid].items()):
                tm=g.byid[tid];ts=tm["scene_id"]
                with reg.measurement_array(g.root,target_products[ts],tm,scratch,reserve,supplemental=True,complex_source=g.roster[ts]["product_type"]=="SLC",archive_sha256=g.products[ts]["archive_sha256"]) as target:
                    for u,rs in sorted(items):
                        require(all(r["source_measurement_sha256"]==sm["measurement_sha256"] and r["target_measurement_sha256"]==tm["measurement_sha256"] and r["target_annotation_sha256"]==tm["annotation_sha256"] for r in rs),"Review measurement lineage differs")
                        name=f"{digest([u,sid,tid])}_native.png"
                        try:
                            plot_native(stage/name,rs,source,target,g.models[sid],g.models[tid],transforms)
                            images[u].append(dict(file=name,kind="native",polarization=sm["polarization"],status="rendered"))
                        except ValueError as e:
                            if not str(e).startswith("review_"):raise
                            (stage/name).unlink(missing_ok=True)
                            images[u].append(dict(file=None,kind="native",polarization=sm["polarization"],status=str(e)))
                        w=weakest[u]
                        if w and w["source_measurement_id"]==sid and w["target_measurement_id"]==tid:
                            name=f"{digest([u,sid,tid])}_controls.png"
                            plot_controls(stage/name,w,source,target,g.models[sid],g.models[tid])
                            images[u].append(dict(file=name,kind="controls",polarization=sm["polarization"],status="rendered"))
    return {k:v for k,v in sorted(images.items())}


def write_csv(path,rows,fields):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore");w.writeheader();w.writerows(rows)


def write_index(stage,queue,rows,images,*,metadata_only,score_ref):
    esc=lambda v:html.escape(str(v if v is not None else "not available"),quote=True)
    num=lambda v: "—" if v is None else f"{v:.4g}"
    by=defaultdict(list)
    for r in rows:by[r["unit_id"]].append(r)
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>D39 vessel review</title>',
           '<style>body{font:16px system-ui;max-width:1440px;margin:auto;padding:24px;background:#f3f5f7;color:#172331}section{background:white;padding:20px;margin:20px 0;border-radius:10px}img{width:100%;max-width:1000px;height:auto}table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #ccc;text-align:left;padding:6px}code{overflow-wrap:anywhere}a{color:#125885}summary{cursor:pointer}figure{margin:10px 0}nav{columns:3} @media(max-width:800px){nav{columns:1}}</style>',
           '<h1>D39 vessel localization review</h1>',
           f'<p>Scored parent manifest SHA-256: <code>{esc(score_ref["sha256"])}</code></p>',
           '<p>Purposive diagnostic sample, not a random validation set. Review only; no acceptance or label transfer. Compare the raw images first, then the overlays and controls. Native axes are range and azimuth, not north-up; independent display contrast is not calibrated backscatter.</p>',
           '<ol><li>Is the same vessel-like scatterer visible in both original products and both polarizations?</li><li>Do raw OSSDD AABB and RBB hypotheses enclose the intended target rather than a neighbor or wake? Examine the OpenSARShip native chip boundary and raw context.</li><li>Check both coordinate origins, both prior translations, burst support and the displaced controls. If ambiguous or unsupported, do not promote.</li></ol>',
           '<p><b>Overlay key:</b> amber AABB; green RBB; solid zero-based; dashed one-based; thicker OpenSARShip anchor, thinner OSSDD anchor. Cyan dotted OpenSARShip native chip; pink dotted OSSDD patch (boundaries may extend beyond the local crop). Purple pixels are invalid or masked. Control plots are smoothed 10 m tangent-grid diagnostics, not native pixels.</p>',
           '<p><b>Record:</b> Copy <a href="review_decisions_template.csv">review_decisions_template.csv</a> outside this immutable folder, fill reviewer, UTC date/time, verdict and notes, and return the edited copy. Verdicts: supported / ambiguous / not_supported / not_reviewable. Do not change IDs or hashes. A supported review is not an accepted vessel association.</p>']
    if metadata_only:parts.append('<p><b>Metadata-only packet:</b> no original images were read. Do not make image-based decisions from this packet.</p>')
    parts.append('<section><h2>Full population diagnostics</h2>')
    for f in ("score_diagnostics.png","scene_support.png","annotation_geometry.png"):
        parts.append(f'<figure><img loading="lazy" src="{f}" alt="{f}"></figure>')
    parts.append('</section><h2>Review queue</h2><nav>')
    for i,u in enumerate(queue,1):
        parts.append(f'<div><a href="#u{i}">{i:03d} · {esc(u["target_scene_id"][-12:])} · {esc(u["observation_id"][:12])}</a></div>')
    parts.append('</nav>')
    for i,u in enumerate(queue,1):
        uid=u["unit_id"];rs=by[uid];a=rs[0] if rs else {}
        parts.extend([f'<section id="u{i}"><h2>Review {i:03d} · {esc(u["observation_id"][:16])}</h2>',
                      f'<p><b>Source:</b> {esc(u["source_scene_id"])}<br><b>Target:</b> {esc(u["target_scene_id"])}<br><b>Unit:</b> <code>{esc(uid)}</code><br><b>Representative patch:</b> {esc(a.get("patch_id"))}<br><b>Representative native raster:</b> {esc(a.get("native_raster_id"))}</p>'])
        for im in sorted(images.get(uid,[]),key=lambda im:(im["kind"]!="native",im["polarization"],im["file"] or "")):
            if im["file"]:
                parts.append(f'<figure><figcaption>{esc(im["kind"])} · {esc(im["polarization"])}</figcaption><a href="{esc(im["file"])}"><img loading="lazy" src="{esc(im["file"])}" alt="{esc(im["kind"])} {esc(im["polarization"])}"></a></figure>')
            else:parts.append(f'<p>Image not rendered: {esc(im["polarization"])} — {esc(im["status"])}</p>')
        parts.append(f'<details><summary>Quantitative diagnostics and hypothesis roster</summary><p>{esc(u["selection_reasons"])} · {esc(u["status"])} | scored {u["scored_rows"]}/{u["localization_rows"]} | worst NCC {num(u["minimum_local_ncc"])} | minimum margin {num(u["minimum_control_margin"])} | AABB/RBB min IoU {num(u["cross_kind_min_iou"])} | max cross-kind centroid separation {num(u["cross_kind_max_centroid_separation_m"])} m</p>')
        parts.append('<table><thead><tr><th>Kind</th><th>Pol</th><th>Origin</th><th>Anchor</th><th>NCC</th><th>Best control</th><th>Margin</th><th>Status</th></tr></thead><tbody>')
        for r in sorted(rs,key=lambda r:(r["annotation_kind"],r["polarization"],r["origin"],r["context_anchor"])):
            vals=[r["annotation_kind"],r["polarization"],r["origin"],r["context_anchor"],num(r["localized_ncc"]),num(r["max_control_ncc"]),num(r["local_control_margin"]),r["status"]]
            parts.append('<tr>'+''.join(f'<td>{esc(v)}</td>' for v in vals)+'</tr>')
        parts.append('</tbody></table></details><p><a href="#">Return to queue</a></p></section>')
    parts.append('</html>')
    (stage/"index.html").write_text("\n".join(parts),encoding="utf-8")


@counted_operation
def run(root,localization_path,*,all_units=False,metadata_only=False,reserve=25_000_000_000):
    root=acq.filesystem_root(Path(root));p,parents,units,rows=load_scored(root,localization_path)
    queue=select(units,rows,all_units);require(bool(queue),"No D39 review units")
    score_ref=ov.ref(root,p);queue_hash=digest(queue)
    binding=dict(localization=score_ref,selection="all" if all_units else "pilot",metadata_only=metadata_only,policy=POLICY,queue_sha256=queue_hash)
    family=directory(root,*FAMILY,create=True)
    matches=[]
    for q in sorted(family.iterdir()):
        if not q.is_dir() or len(q.name)!=64:continue
        acq.check_plain(q);acq.check_plain(q/"manifest.json")
        m=read_json(q/"manifest.json")
        if m["schema"]==SCHEMA and m["identity"]["parents"]==binding:matches.append(q)
    require(len(matches)<=1,"Multiple matching D39 review packets")
    if matches:
        manifest=bulk._plain_manifest(matches[0],SCHEMA)
        require(manifest["identity"]["files"]==manifest["files"],"Review packet file fingerprints differ")
        return matches[0],dict(read_json(matches[0]/"summary.json"),reused_packet=True)
    with tempfile.TemporaryDirectory(dir=family,prefix=".stage-") as tmp:
        stage=Path(tmp)/"packet";stage.mkdir()
        figures(stage,units,rows)
        images={}
        if not metadata_only:
            g,cp,_=rec.open_comparison(root,parents["comparison"]["path"])
            require(ov.ref(root,cp)==parents["comparison"],"Review comparison lineage differs")
            ep,em=loc.exp.open_parent(root,parents["enhanced_review"],loc.er.FAMILY,loc.er.SCHEMA,loc.er.POLICY)
            par=em["identity"]["parents"]
            require(par["comparison"]==parents["comparison"] and g.graph.ref==par["spatial_vtor"] and g.parents["review"]==par["review"],"Review spatial lineage differs")
            images=render(stage,g,queue,rows,reserve)
        import pyarrow as pa
        import pyarrow.parquet as pq
        qt=pa.Table.from_pylist(queue,schema=pa.schema([(key,{"s":pa.string(),"i":pa.int64(),"f":pa.float64()}[typ]) for key,typ in (t.split(":") for t in (loc.UNIT+" selection_reasons:s").split())]))
        pq.write_table(qt,stage/"review_queue.parquet",compression="zstd")
        write_csv(stage/"review_queue.csv",queue,qt.column_names)
        decisions=[dict(unit_id=u["unit_id"],observation_id=u["observation_id"],localization_manifest_sha256=score_ref["sha256"],queue_sha256=queue_hash,verdict="",reviewer="",reviewed_at_utc="",notes="") for u in queue]
        write_csv(stage/"review_decisions_template.csv",decisions,list(decisions[0]))
        write_json(stage/"image_index.json",images)
        write_index(stage,queue,rows,images,metadata_only=metadata_only,score_ref=score_ref)
        stats=dict(review_units=len(units),selected_units=len(queue),selected_scenes=len({u["target_scene_id"] for u in queue}),
                   selection_status=dict(Counter(u["status"] for u in queue)),native_images=sum(im["kind"]=="native" and im["file"] is not None for a in images.values() for im in a),
                   control_images=sum(im["kind"]=="controls" and im["file"] is not None for a in images.values() for im in a),
                   image_support_reviews=sum(im["file"] is None for a in images.values() for im in a),
                   metadata_only=metadata_only,verified_vessel_associations=0,promoted_labels=0,downloaded_bytes=0)
        write_json(stage/"summary.json",stats)
        files={a.name:acq.hash_file(a) for a in stage.iterdir()}
        identity=dict(schema=SCHEMA,parents=binding,files=files)
        dest=family/digest(identity)
        write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=identity,identity_sha256=dest.name,files=files,counts=dict(review_queue=len(queue))))
        renamed=Path(tmp)/dest.name;stage.rename(renamed)
        bulk._plain_manifest(renamed,SCHEMA);acq.publish_directory(renamed,dest)
    bulk._plain_manifest(dest,SCHEMA)
    return dest,dict(stats,reused_packet=False)
