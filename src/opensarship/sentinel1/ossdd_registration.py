"""Offline direct OSSDD-to-original GRD registration.

Native centers, wide ordinal anchors, or block-mean coarse-to-native proposals.
All independently score original full-patch source radiometry. No label transfer.
"""
from collections import Counter, defaultdict
from itertools import combinations
import math
from pathlib import Path

import numpy as np

from .. import acquisition as acq
from ..ossdd import metadata as om, vtor as ov, association, acquisition as osource
from ..ossdd.acquisition import directory
from ..runtime import counted_operation, progress
from ..split_exports import require
from . import bulk, geolocation as geo, metadata, registration, snapshots, ossdd_coarse as oc

LEGACY_SCHEMA="opensarship-sentinel1-ossdd-registration-v1"
SCHEMA="opensarship-sentinel1-ossdd-registration-v5"
POLICY=dict(anchors=12,minimum_anchors=3,max_occurrences=256,max_proposals=128,tile=768,
            center_radius=8,center_max_origins=250_000,center_top_per_orientation=2,center_coarse_threshold=.995,
            orientations=list(registration.ORIENTATIONS),minimum_ncc=.999,max_affine_residual=.045,
            global_scan="lossless 28-bit prefix screen then matching 28-bit suffix",
            diagnostic_min_votes=(1,2,3),coarse=oc.POLICY,
            interpretation="center-prior sparse screen, wide ordinal or block-mean proposal search; independently score entire source patch; conditional candidates, no global uniqueness or calibration")
ADAPTIVE_POLICY=dict(POLICY,adaptive="Transpose-first coarse search; stop only on one exact, unambiguous fully refined shortlist match per band; otherwise search all remaining orientations. Conditional search, not global uniqueness.")
SPECS={
    "searches":"patch_id:s raster_id:s scene_id:s polarization:s chip_sha256:s measurement_path:s measurement_sha256:s search_scope:s orientations_indexed:i anchors:i capped_anchor_codes:i usable_anchor_orientations:i anchors_with_hits:i anchor_occurrences:i max_anchor_votes:i voted_origins:i global_min_votes:i chip_dtype:s chip_sample_count:i chip_sample_zero_fraction:f chip_sample_integer_fraction:f chip_sample_p01:f chip_sample_p50:f chip_sample_p99:f source_dtype:s source_sample_count:i source_sample_zero_fraction:f source_sample_integer_fraction:f source_sample_p01:f source_sample_p50:f source_sample_p99:f source_centers:i center_radius_px:i coarse_factor:i coarse_proposals:i refine_failures:i coarse_origins:i coarse_hypotheses:i coarse_peak_ncc:f proposals:i scored:i high_candidates:i best_scored_ncc:f best_aligned_block_ncc:f status:s error:s",
    "registrations":"patch_id:s raster_id:s scene_id:s polarization:s chip_sha256:s measurement_path:s measurement_sha256:s chip_width:i chip_height:i source_width_px:i source_height_px:i source_x0:i source_y0:i orientation:s proposal_method:s anchor_support:i coarse_ncc:f coarse_origin_x:i coarse_origin_y:i refine_ncc:f refine_peak_margin:f refine_boundary:b aligned_block_ncc:f ncc:f affine_normalized_rmse:f gain:f intercept:f exact_pixel_fraction:f status:s",
    "patch_consistency":"patch_id:s candidate_scene_count:i searched_bands:i high_candidates:i search_scope:s status:s scene_id:s source_x0:i source_y0:i orientation:s",
    "transforms":"patch_id:s source_width_px:i source_height_px:i "+geo.TRANSFORM_FIELDS,
    "coordinates":"patch_id:s "+geo.POINT_FIELDS,
    "overlaps":"patch_id:s ossdd_raster_id:s observation_id:s native_raster_id:s scene_id:s polarization:s measurement_sha256:s intersection_pixels:i native_center_ossdd_x:f native_center_ossdd_y:f native_center_inside:b status:s",
}
# Two disjoint 8-sample orderings spanning a 17x17 footprint (56 bits).
# Widely separated samples reduce strongly correlated adjacent-raster codes.
SAMPLES=((0,0),(0,11),(5,5),(5,16),(10,0),(10,11),(16,5),(16,16),
         (0,5),(0,16),(5,0),(5,11),(10,5),(10,16),(16,0),(16,11))
PAIRS=tuple(combinations(range(8),2))+tuple(combinations(range(8,16),2))
HALO_Y=max(y for y,x in SAMPLES);HALO_X=max(x for y,x in SAMPLES)
INVALID=np.uint64(2**64-1)


def ordinal(samples,pairs=PAIRS):
    code=np.zeros(samples[0].shape,dtype=np.uint64)
    valid=np.ones(code.shape,dtype=bool)
    for a in samples:
        valid &= np.isfinite(a)
    for i,j in pairs:
        a,b=samples[i],samples[j]
        valid &= a!=b
        code <<= np.uint64(1)
        code |= a>b
    code[~valid]=INVALID
    return code


def field(a):
    h,w=a.shape
    return ordinal([a[y:y+h-HALO_Y,x:x+w-HALO_X] for y,x in SAMPLES])


def orientations(a):
    return zip(registration.ORIENTATIONS,(a,a[:,::-1],a[::-1,:],a[::-1,::-1]))


def anchors(a):
    """Spatially spread deterministic sample of distinctive, strict orderings."""
    h,w=a.shape
    if h<=HALO_Y or w<=HALO_X or not np.isfinite(a).all():
        return []
    yy,xx=np.meshgrid(np.unique(np.linspace(0,h-HALO_Y-1,min(h-HALO_Y,32),dtype=int)),
                      np.unique(np.linspace(0,w-HALO_X-1,min(w-HALO_X,32),dtype=int)),indexing="ij")
    y,x=yy.ravel(),xx.ravel()
    samples=[a[y+dy,x+dx] for dy,dx in SAMPLES]
    codes=ordinal(samples)
    contrast=np.ptp(np.stack(samples).astype(np.float64),axis=0)
    _,inv,frequency=np.unique(codes,return_inverse=True,return_counts=True)
    # Prefer rare local signatures over the extreme-contrast bias of v1.
    order=np.lexsort((x,y,-contrast,frequency[inv]))
    spacing=max(1,min(8,(min(h,w)-max(HALO_X,HALO_Y))//4))
    result=[];seen=set()
    for i in order:
        k=int(codes[i]);xi,yi=int(x[i]),int(y[i])
        if k==int(INVALID) or k in seen or any(max(abs(xi-u),abs(yi-v))<spacing for _,u,v in result):
            continue
        result.append((k,xi,yi));seen.add(k)
        if len(result)==POLICY["anchors"]:
            break
    return result


def scan(source,keys,tile=None):
    """Exactly cover every valid anchor start, including across tile borders.

    Store at most max_occurrences per code. A capped code is not used to vote.
    Memory independent of scene size, except bounded query/hit collections.
    """
    tile=tile or POLICY["tile"]
    q=np.array(sorted(set(keys)-{int(INVALID)}),dtype=np.uint64)
    prefix=np.unique(q>>np.uint64(28))
    hits=defaultdict(list);capped=set()
    if not len(q):
        return hits,capped
    h,w=source.shape
    for y in progress(range(0,max(0,h-HALO_Y),tile),desc="Scan GRD anchor tiles"):
        for x in range(0,max(0,w-HALO_X),tile):
            a=source[y:min(y+tile+HALO_Y,h),x:min(x+tile+HALO_X,w)]
            # The first 28 bits are a necessary condition for a full
            # signature hit. Evaluate the second strict ordering only for
            # matching prefixes, without changing the set of 56-bit hits.
            hh,ww=a.shape[0]-HALO_Y,a.shape[1]-HALO_X
            first=ordinal([a[dy:dy+hh,dx:dx+ww] for dy,dx in SAMPLES[:8]],PAIRS[:28])
            flat=first.ravel()
            pos=np.searchsorted(prefix,flat)
            ii=np.flatnonzero((pos<len(prefix))&(prefix[np.minimum(pos,len(prefix)-1)]==flat))
            if not len(ii):continue
            yy,xx=np.divmod(ii,ww)
            suffix=ordinal([a[yy+dy,xx+dx] for dy,dx in SAMPLES[8:]],PAIRS[:28])
            ok=suffix!=INVALID
            full=(flat[ii]<<np.uint64(28))|suffix
            idx=np.searchsorted(q,full)
            keep=ok&(idx<len(q))&(q[np.minimum(idx,len(q)-1)]==full)
            for row,col,key in zip(yy[keep],xx[keep],full[keep]):
                key=int(key)
                if key in capped:continue
                if len(hits[key])>=POLICY["max_occurrences"]:
                    capped.add(key);del hits[key];continue
                hits[key].append((x+int(col),y+int(row)))
    return hits,capped


def proposals(anchor_sets,hits,capped,shape,chip_shape,*,minimum_votes=None,diagnostics=None):
    h,w=chip_shape;sh,sw=shape
    minimum_votes=POLICY["minimum_anchors"] if minimum_votes is None else minimum_votes
    require(type(minimum_votes) is int and 1<=minimum_votes<=POLICY["minimum_anchors"],"Invalid anchor vote threshold")
    out=[];cap_count=0;anchors_with_hits=occurrences=max_votes=voted_origins=0
    for orientation,points in anchor_sets.items():
        votes=defaultdict(set)
        for k,x,y in points:
            if k in capped:
                cap_count+=1;continue
            matching=hits.get(k,())
            anchors_with_hits+=bool(matching);occurrences+=len(matching)
            for sx,sy in matching:
                dx,dy=sx-x,sy-y
                if 0<=dx<=sw-w and 0<=dy<=sh-h:
                    votes[dx,dy].add(k)
        voted_origins+=len(votes);max_votes=max(max_votes,max(map(len,votes.values()),default=0))
        out.extend((orientation,x,y,len(v)) for (x,y),v in sorted(votes.items()) if len(v)>=minimum_votes)
    if diagnostics is not None:
        diagnostics.update(anchors_with_hits=anchors_with_hits,anchor_occurrences=occurrences,max_anchor_votes=max_votes,voted_origins=voted_origins)
    return out,cap_count


def raster_profile(a,prefix):
    """Bounded deterministic samples; distributions are diagnostic, not equivalent windows."""
    y,x=(max(1,math.ceil(n/256)) for n in a.shape)
    sample=np.asarray(a[::y,::x],dtype=np.float64).ravel()
    sample=sample[np.isfinite(sample)]
    row={prefix+"_dtype":str(a.dtype),prefix+"_sample_count":len(sample)}
    if len(sample):
        q=np.percentile(sample,[1,50,99])
        for k,v in zip(("p01","p50","p99"),q):row[prefix+"_sample_"+k]=float(v)
        row[prefix+"_sample_zero_fraction"]=float(np.mean(sample==0))
        row[prefix+"_sample_integer_fraction"]=float(np.mean(sample==np.rint(sample)))
    return row


def sample_positions(shape):
    """Same stratified relative sample coordinates for every patch of a shape."""
    h,w=shape
    yy,xx=np.meshgrid(np.unique(np.linspace(0,h-1,min(8,h),dtype=int)),
                      np.unique(np.linspace(0,w-1,min(8,w),dtype=int)),indexing="ij")
    return yy.ravel(),xx.ravel()


def centered_index(source,centers,shape,radius):
    """Bounded source-window screen around measured native chip centers.

    Only geometric proposal locations are inherited; all intensity evidence
    is computed from absolute original source pixels and the OSSDD patch.
    Return candidate origins and normalized source feature rows; capped search
    is explicitly withheld, not silently truncated.
    """
    h,w=shape;sh,sw=source.shape
    origins=set()
    for cx,cy in centers:
        x=float(cx)-(w-1)/2;y=float(cy)-(h-1)/2
        for j in range(max(0,math.floor(y)-radius),min(sh-h,math.ceil(y)+radius)+1):
            for i in range(max(0,math.floor(x)-radius),min(sw-w,math.ceil(x)+radius)+1):
                origins.add((i,j))
                if len(origins)>POLICY["center_max_origins"]:
                    return None,None,None,"center_origin_cap_review"
    if not origins:
        return None,None,None,"center_no_valid_origins"
    xy=np.asarray(sorted(origins),dtype=np.int32)
    yy,xx=sample_positions(shape)
    features=np.empty((len(xy),len(yy)),dtype=np.float32)
    valid=np.zeros(len(xy),dtype=bool)
    for start in range(0,len(xy),8192):
        end=min(start+8192,len(xy));q=xy[start:end]
        a=np.asarray(source[q[:,1,None]+yy,q[:,0,None]+xx],dtype=np.float32)
        finite=np.isfinite(a).all(axis=1)
        a-=a.mean(axis=1,keepdims=True)
        norm=np.linalg.norm(a,axis=1)
        ok=finite & np.isfinite(norm) & (norm>0)
        features[start:end]=np.divide(a,norm[:,None],out=np.zeros_like(a),where=ok[:,None])
        valid[start:end]=ok
    return xy,features,valid,"center_indexed"


def centered_proposals(chip,index):
    """Score sparse source samples and shortlist full-patch evaluations.

    Keep top hypotheses even at poor coarse NCC so failure can be diagnosed;
    additionally retain all promising hypotheses, subject to explicit cap.
    """
    xy,features,valid,state=index
    info=dict(coarse_origins=0,coarse_hypotheses=0,coarse_peak_ncc=None)
    if state!="center_indexed":return [],info,state
    yy,xx=sample_positions(chip.shape)
    info["coarse_origins"]=len(xy)
    pending=[];coarse_high=0;orient_count=0
    for orientation,a in orientations(chip):
        v=np.asarray(a[yy,xx],dtype=np.float32)
        v-=v.mean();norm=np.linalg.norm(v)
        if not np.isfinite(norm) or norm<=0:continue
        v/=norm
        scores=np.einsum("ij,j->i",features,v)
        scores[~valid]=-np.inf
        finite=np.flatnonzero(np.isfinite(scores))
        if not len(finite):continue
        orient_count+=1
        info["coarse_hypotheses"]+=len(finite)
        peak=float(np.clip(np.max(scores[finite]),-1,1))
        info["coarse_peak_ncc"]=peak if info["coarse_peak_ncc"] is None else max(info["coarse_peak_ncc"],peak)
        hot=finite[scores[finite]>=POLICY["center_coarse_threshold"]]
        coarse_high+=len(hot)
        if coarse_high>POLICY["max_proposals"]:return [],info,"center_proposal_cap_review"
        # Deterministic shortlist including ties at the top threshold.
        k=min(len(finite),POLICY["center_top_per_orientation"])
        threshold=np.partition(scores[finite],len(finite)-k)[len(finite)-k]
        top=finite[scores[finite]>=threshold]
        picks=np.union1d(top,hot)
        if len(pending)+len(picks)>POLICY["max_proposals"]:return [],info,"center_proposal_cap_review"
        for ix in picks:
            x,y=map(int,xy[ix])
            pending.append((orientation,x,y,float(np.clip(scores[ix],-1,1))))
    if not pending:return [],info,"center_no_finite_coarse_scores"
    return pending,info,"center_search_completed" if orient_count==4 else "center_search_incomplete_review"


def native_centers(native):
    groups=defaultdict(set)
    for r in native:
        if r.get("status")!="provisional_pixel_transform":continue
        x=r["source_x0"]+(r["width_px"]-1)/2;y=r["source_y0"]+(r["height_px"]-1)/2
        groups[(r["scene_id"],r["polarization"],r["measurement_sha256"])].add((x,y))
    return {k:sorted(v) for k,v in groups.items()}


def score(chip,window):
    a=np.asarray(chip,dtype=np.float64).ravel();b=np.asarray(window,dtype=np.float64).ravel()
    if a.size<64 or a.shape!=b.shape or not (np.isfinite(a).all() and np.isfinite(b).all()):
        return dict(status="nonfinite_or_small_window_review")
    am,bm=float(a.mean()),float(b.mean())
    aa,bb=a-am,b-bm
    va,vb=float(np.einsum("i,i->",aa,aa)),float(np.einsum("i,i->",bb,bb))
    if not (va>0 and vb>0 and math.isfinite(va) and math.isfinite(vb)):
        return dict(status="constant_or_invalid_window_review")
    ab=float(np.einsum("i,i->",aa,bb));ncc=float(np.clip(ab/math.sqrt(va*vb),-1,1));gain=ab/vb
    err=aa-gain*bb
    residual=math.sqrt(float(np.einsum("i,i->",err,err))/va)
    high=gain>0 and ncc>=POLICY["minimum_ncc"] and residual<=POLICY["max_affine_residual"]
    return dict(ncc=ncc,affine_normalized_rmse=residual,gain=gain,intercept=am-gain*bm,
                exact_pixel_fraction=float(np.mean(a==b)),status="provisional_high_concordance" if high else "search_candidate_review")


def coarse_rows(a,source,source_coarse,factor,adaptive=False):
    """Evaluate a transpose-first shortlist, falling back to all other axes.

    The early exit requires exact full-window pixels, an unambiguous refinement
    and a complete scored transpose shortlist. It is not global uniqueness.
    """
    imgs=dict(oc.orientations(a));h,w=a.shape
    info=dict(orientations_indexed=0,coarse_hypotheses=0,coarse_proposals=0,refine_failures=0)
    rows=[];complete=True
    stages=[("transpose",),tuple(o for o in oc.ORIENTATIONS if o!="transpose")] if adaptive else [oc.ORIENTATIONS]
    for names in stages:
        ps,stats,state=oc.coarse_proposals(a,source_coarse,factor,names)
        complete &= state=="coarse_index_completed"
        for k in ("orientations_indexed","coarse_hypotheses","coarse_proposals"):info[k]+=stats[k]
        if stats["coarse_peak_ncc"] is not None:info["coarse_peak_ncc"]=max(info.get("coarse_peak_ncc",-1.),stats["coarse_peak_ncc"])
        refined={}
        for o,cx,cy,coarse in ps:
            result=oc.refine(source,imgs[o],cx,cy,factor)
            if result is None:
                info["refine_failures"]+=1;complete=False;continue
            x,y=result.pop("source_x0"),result.pop("source_y0")
            extra=dict(result,coarse_origin_x=cx,coarse_origin_y=cy)
            key=(o,x,y)
            rank=(not extra["refine_boundary"],extra["refine_peak_margin"] if extra["refine_peak_margin"] is not None else -1,coarse)
            if key not in refined or rank>refined[key][0]:refined[key]=(rank,coarse,extra)
        for (o,x,y),(_,coarse,extra) in sorted(refined.items()):
            sh,sw=imgs[o].shape;window=source[y:y+sh,x:x+sw]
            r=score(imgs[o],window)
            extra["aligned_block_ncc"]=oc.aligned_block_ncc(imgs[o],window,factor)
            if extra["aligned_block_ncc"] is not None:info["best_aligned_block_ncc"]=max(info.get("best_aligned_block_ncc",-1.),extra["aligned_block_ncc"])
            if r["status"]=="provisional_high_concordance" and (extra["refine_boundary"] or extra["refine_peak_margin"] is None or extra["refine_peak_margin"]<oc.POLICY["minimum_refine_margin"]):
                r["status"]="coarse_refinement_ambiguity_review"
            rows.append(dict(chip_width=w,chip_height=h,source_width_px=sw,source_height_px=sh,source_x0=x,source_y0=y,orientation=o,
                anchor_support=None,coarse_ncc=coarse,**extra,**r))
        if adaptive and names==("transpose",) and complete and rows and all(r.get("ncc") is not None and r["status"]!="coarse_refinement_ambiguity_review" for r in rows):
            highs=[r for r in rows if r["status"]=="provisional_high_concordance"]
            if len(highs)==1 and highs[0]["exact_pixel_fraction"]==1:
                return rows,info,"adaptive_exact_transpose_completed"
    # Keep the legacy ordering and coarse manifest stable for checkpoint replay.
    rows.sort(key=lambda r:(r["orientation"],r["source_x0"],r["source_y0"]))
    return rows,info,"coarse_search_completed" if complete else "coarse_search_incomplete_review"


def band_candidates(rows,searches):
    """Strict independent band consensus, retaining all ambiguities and caps."""
    if not searches or any(s["status"] not in ("search_completed","search_completed_filtered_anchors","center_search_completed","coarse_search_completed","adaptive_exact_transpose_completed") for s in searches):
        return [],"incomplete_search_review"
    if not any(r.get("ncc") is not None or r["status"]=="provisional_high_concordance" for r in rows):
        return [],"no_scored_band_hypotheses"
    if any(r["status"]=="coarse_refinement_ambiguity_review" for r in rows):
        return [],"coarse_refinement_ambiguity_review"
    bands=defaultdict(list)
    for r in rows:
        if r["status"]=="provisional_high_concordance":
            bands[r["polarization"]].append(r)
    if set(bands)!={"VV","VH"} or any(len(v)!=1 for v in bands.values()):
        return [],"insufficient_or_ambiguous_band_evidence"
    result=[bands[p][0] for p in ("VV","VH")]
    if len({(r["scene_id"],r["source_x0"],r["source_y0"],r["orientation"],r["chip_width"],r["chip_height"]) for r in result})!=1:
        return [],"independent_band_transform_disagreement"
    return result,"provisional_dual_band_transform"


def read_patch(root,extract,pr,file):
    path=ov.owned(root,extract/"files"/file["relative_path"],("enhancements","ossdd","source",extract.name,"files"))
    require(path.stat().st_size==file["size_bytes"] and osource.sha256(path)==file["sha256"],"OSSDD source raster hash differs")
    a=association.image(path,pr["width_px"],pr["height_px"])
    require(a is not None and max(a.shape)<=registration.MAX_CHIP,"Unsupported OSSDD measurement layout")
    return a


def overlap_rows(ossdd,native):
    """Link common source raster windows only; not a vessel/detection match."""
    index=defaultdict(list)
    for n in native:
        index[n["scene_id"],n["polarization"],n["measurement_sha256"]].append(n)
    for t in ossdd:
        x,y=t["source_x0"],t["source_y0"];w,h=t["width_px"],t["height_px"]
        sw,sh=t.get("source_width_px",w),t.get("source_height_px",h)
        for n in index[t["scene_id"],t["polarization"],t["measurement_sha256"]]:
            u,v=n["source_x0"],n["source_y0"];nw,nh=n["width_px"],n["height_px"]
            area=max(0,min(x+sw,u+nw)-max(x,u))*max(0,min(y+sh,v+nh)-max(y,v))
            if not area:
                continue
            cx,cy=u+(nw-1)/2,v+(nh-1)/2
            # Signed axis permutations are orthogonal: inverse is transpose.
            dx,dy=cx-t["affine_c"],cy-t["affine_f"]
            px=dx*t["affine_a"]+dy*t.get("affine_d",0);py=dx*t.get("affine_b",0)+dy*t["affine_e"]
            yield dict(patch_id=t["patch_id"],ossdd_raster_id=t["raster_id"],observation_id=n["observation_id"],native_raster_id=n["raster_id"],
                scene_id=t["scene_id"],polarization=t["polarization"],measurement_sha256=t["measurement_sha256"],
                intersection_pixels=area,native_center_ossdd_x=px,native_center_ossdd_y=py,native_center_inside=0<=px<=w-1 and 0<=py<=h-1,
                status="provisional_common_source_window_overlap")


def source_transform(r,m):
    w,h=r["chip_width"],r["chip_height"]
    sw,sh=r.get("source_width_px",w),r.get("source_height_px",h)
    require((sw,sh)==((h,w) if r["orientation"].startswith("transpose") else (w,h)),"Oriented source extent differs")
    # Validate source extent in the oriented grid, then retain the original
    # chip dimensions and exact signed-permutation pixel-center affine.
    t=geo.transform(dict(r,chip_width=sw,chip_height=sh,orientation="identity",peak_margin=None,normalized_rmse=None),m)
    return dict(t,width_px=w,height_px=h,source_width_px=sw,source_height_px=sh,orientation=r["orientation"],**oc.affine(r))


@counted_operation
def run(root,plan_path,metadata_path,ossdd_metadata_path,geolocation_path,*,scene=None,reserve=25_000_000_000,strategy="centered",center_radius=8,global_min_votes=3,coarse_factor=16):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    require(strategy in ("centered","global","coarse","adaptive"),"Unsupported source search strategy")
    require(type(global_min_votes) is int and 1<=global_min_votes<=3,"Global minimum votes must be 1–3")
    require(strategy=="global" or global_min_votes==3,"Global minimum votes require global strategy")
    require(type(coarse_factor) is int and coarse_factor in oc.POLICY["factors"],"Unsupported coarse block factor")
    require(strategy in ("coarse","adaptive") or coarse_factor==oc.POLICY["default_factor"],"Coarse factor requires coarse strategy")
    require(type(center_radius) is int and 0<=center_radius<=32,"Center radius must be 0–32 pixels")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    mp,_,mr=geo.component(root,metadata_path,"metadata",metadata.SUPPORTED_SCHEMAS,plan)
    gp,gm,gr=geo.component(root,geolocation_path,"geolocation",(geo.SCHEMA,),plan)
    require(gm["identity"]["parents"]["metadata"]==mr,"Geolocation parent metadata differs")
    catalog=om.Catalog(root,ossdd_metadata_path);ident=catalog.manifest["identity"]
    canonical=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    require(ident["canonical"]==ov.ref(root,canonical),"OSSDD metadata canonical parent differs")
    comp=ov.Component(root,ident["component"]["path"])
    extract=ov.owned(root,comp.inputs["extracted_inventory"]["path"],("enhancements","ossdd","source"),direct=True)
    require(ov.ref(root,extract)==comp.inputs["extracted_inventory"],"Extracted inventory changed")
    files=ov.indexed(comp.read("source_files").to_pylist(),"file_id")
    patches=ov.indexed(comp.read("patches").to_pylist(),"patch_id")
    rasters=defaultdict(list)
    for r in comp.read("rasters").to_pylist():
        if r["role"] in ("vv","vh"):
            rasters[r["patch_id"]].append(r)
    products={r["scene_id"]:(r,c) for r,c in zip(plan["rows"],plan["records"]) if r["product_type"]=="GRD"}
    if scene is not None:
        require(scene in products,"Unknown canonical GRD scene")
    measures={(m["scene_id"],m["measurement_path"]):m for m in pq.read_table(mp/"measurements.parquet").to_pylist()}
    by_band=defaultdict(list)
    for m in measures.values():
        if m["status"]=="metadata_parsed":
            by_band[m["scene_id"],m["polarization"]].append(m)
    grids=geo.grids_for(measures,pq.read_table(mp/"geolocation_points.parquet").to_pylist())
    native=pq.read_table(gp/"transforms.parquet").to_pylist()
    center_groups=native_centers(native)
    # Bind the search strategy and scope in every row and the new manifest.
    scope={"centered":"native_center_prior","global":"wide_ordinal_global","coarse":"wide_block_mean_coarse_to_fine","adaptive":"transpose_first_exact_or_eight_orientation_fallback"}[strategy]
    tables={k:[] for k in SPECS}
    links=defaultdict(set);groups=defaultdict(list)
    for link in catalog.read("product_candidates").to_pylist():
        pid,sid=link["patch_id"],link["scene_id"]
        require(pid in patches,"Unknown OSSDD product-link patch")
        if sid in links[pid]:
            continue
        links[pid].add(sid)
        if sid not in products or (scene is not None and sid!=scene):
            continue
        for pr in rasters[pid]:
            groups[sid,pr["role"].upper()].append(pr)
    scratch=directory(root,"enhancements","sentinel1",create=True)
    for (sid,pol),prs in progress(sorted(groups.items()),desc="OSSDD original GRD measurement groups"):
        source_row,cat=products[sid];ms=by_band[sid,pol]
        # Each scene/band is scanned once for all patch-anchor queries.
        searches=[];query={};base={}
        for pr in sorted(prs,key=lambda r:r["raster_id"]):
            rid=pr["raster_id"];f=files[pr["file_id"]]
            row=dict(patch_id=pr["patch_id"],raster_id=rid,scene_id=sid,polarization=pol,chip_sha256=f["sha256"],
                     search_scope=scope,orientations_indexed=0,anchors=0,capped_anchor_codes=0,usable_anchor_orientations=0,
                     global_min_votes=global_min_votes if strategy=="global" else None,source_centers=0,center_radius_px=center_radius if strategy=="centered" else None,coarse_factor=coarse_factor if strategy in ("coarse","adaptive") else None,coarse_proposals=0,refine_failures=0,coarse_origins=0,coarse_hypotheses=0,
                     proposals=0,scored=0,high_candidates=0)
            base[rid]=row;searches.append(row)
            if len(ms)!=1 or cat["status"]!="eligible":
                row.update(status="source_measurement_unavailable");continue
            row.update(measurement_path=ms[0]["measurement_path"],measurement_sha256=ms[0]["measurement_sha256"])
            try:
                a=read_patch(root,extract,pr,f)
                row.update(raster_profile(a,"chip"))
                sets={o:pts for o,b in orientations(a) if len(pts:=anchors(b))>=POLICY["minimum_anchors"]} if strategy=="global" else {}
                row.update(orientations_indexed=len(sets) if strategy=="global" else 0 if strategy in ("coarse","adaptive") else 4,anchors=sum(map(len,sets.values())),
                           status="indexed" if sets or strategy!="global" else "insufficient_anchors")
                if sets or strategy!="global":
                    query[rid]=(pr,sets,a.shape)
            except (OSError,ValueError,KeyError,RuntimeError) as exc:
                row.update(status="patch_raster_review",error=str(exc)[:240])
        if query:
            try:
                with registration.measurement_array(root,bulk._product(source_row,cat),ms[0],scratch,reserve) as source:
                    source_profile=raster_profile(source,"source")
                    if strategy=="global":
                        hits,capped=scan(source,{k for _,sets,_ in query.values() for pts in sets.values() for k,_,_ in pts})
                    coarse_source=oc.block_means(source,coarse_factor) if strategy in ("coarse","adaptive") else None
                    centers=center_groups.get((sid,pol,ms[0]["measurement_sha256"]),())
                    # One shape cache at a time prevents memory scaling with
                    # the number of distinct patch dimensions.
                    current_shape=None;index=None
                    ordered=sorted(query.items(),key=lambda item:(item[1][2],item[0]))
                    for rid,(pr,sets,shape) in progress(ordered,desc="Score "+sid[-4:]+" "+pol+" OSSDD patches"):
                        row=base[rid]
                        row.update(source_profile)
                        try:
                            a=read_patch(root,extract,pr,files[pr["file_id"]])
                            imgs=dict(oc.orientations(a) if strategy in ("coarse","adaptive") else orientations(a));h,w=a.shape
                            if strategy=="centered":
                                row["source_centers"]=len(centers)
                                if shape!=current_shape:
                                    index=centered_index(source,centers,shape,center_radius)
                                    current_shape=shape
                                ps,info,state=centered_proposals(a,index)
                                row.update(info,status=state)
                                candidates=[(o,x,y,None,coarse,{}) for o,x,y,coarse in ps]
                            elif strategy in ("coarse","adaptive"):
                                scored,info,state=coarse_rows(a,source,coarse_source,coarse_factor,strategy=="adaptive")
                                row.update(info,proposals=len(scored))
                                if strategy=="adaptive":
                                    row["search_scope"]="transpose_only_coarse_shortlist" if state=="adaptive_exact_transpose_completed" else "eight_orientation_coarse_fallback"
                                for r in scored:
                                    tables["registrations"].append(dict(**{k:row[k] for k in ("patch_id","raster_id","scene_id","polarization","chip_sha256","measurement_path","measurement_sha256")},proposal_method=row["search_scope"],**r))
                                    row["scored"]+=r.get("ncc") is not None
                                    row["high_candidates"]+=r["status"]=="provisional_high_concordance"
                                    if r.get("ncc") is not None:row["best_scored_ncc"]=max(row.get("best_scored_ncc",-1.),r["ncc"])
                                row["status"]=state if row["scored"]==len(scored) else "unscored_proposal_review"
                                continue
                            else:
                                ps,cc=proposals(sets,hits,capped,source.shape,shape,minimum_votes=global_min_votes,diagnostics=row)
                                usable=sum(sum(k not in capped for k,_,_ in pts)>=POLICY["minimum_anchors"] for pts in sets.values())
                                row.update(capped_anchor_codes=cc,usable_anchor_orientations=usable)
                                if len(ps)>POLICY["max_proposals"]:
                                    row.update(proposals=len(ps),status="proposal_cap_review");continue
                                state=("search_completed_filtered_anchors" if cc else "search_completed") if usable==4 else "search_completed_with_limits"
                                candidates=[(o,x,y,support,None,{}) for o,x,y,support in ps]
                            row["proposals"]=len(candidates)
                            for o,x,y,support,coarse,extra in candidates:
                                sh,sw=imgs[o].shape;window=source[y:y+sh,x:x+sw]
                                r=score(imgs[o],window)
                                tables["registrations"].append(dict(**{k:row[k] for k in ("patch_id","raster_id","scene_id","polarization","chip_sha256","measurement_path","measurement_sha256")},
                                    chip_width=w,chip_height=h,source_width_px=sw,source_height_px=sh,source_x0=x,source_y0=y,orientation=o,proposal_method=scope,anchor_support=support,coarse_ncc=coarse,**extra,**r))
                                row["scored"]+=r.get("ncc") is not None;row["high_candidates"]+=r["status"]=="provisional_high_concordance"
                                if r.get("ncc") is not None:
                                    row["best_scored_ncc"]=max(row.get("best_scored_ncc",-1.),r["ncc"])
                            row["status"]=state if row["scored"]==len(candidates) else "unscored_proposal_review"
                        except (OSError,ValueError,KeyError,RuntimeError) as exc:
                            row.update(status="patch_search_review",error=str(exc)[:240])
            except (OSError,ValueError,KeyError,RuntimeError) as exc:
                for rid in query:
                    base[rid].update(status="source_or_patch_search_review",error=str(exc)[:240])
        tables["searches"].extend(searches)
    by_patch=defaultdict(list);by_search=defaultdict(list)
    for r in tables["registrations"]:by_patch[r["patch_id"]].append(r)
    for s in tables["searches"]:by_search[s["patch_id"]].append(s)
    for pid in sorted(patches):
        ss=by_search[pid];rows=by_patch[pid]
        chosen,status=band_candidates(rows,ss)
        if any(sid not in products or (scene is not None and sid!=scene) for sid in links[pid]):
            chosen=[];status="restricted_product_search_review" if ss else "no_selected_product_hypothesis"
        elif not links[pid]:
            chosen=[];status="no_product_hypothesis"
        elif not rasters[pid]:
            chosen=[];status="no_sar_raster_review"
        elif not patches[pid]["complete"] or not patches[pid]["pair_shape_agrees"]:
            chosen=[];status="source_patch_structure_review"
        summary=dict(patch_id=pid,candidate_scene_count=len(links[pid]),searched_bands=len(ss),
                     high_candidates=sum(r["status"]=="provisional_high_concordance" for r in rows),search_scope=scope,status=status)
        if chosen:
            r=chosen[0];summary.update(scene_id=r["scene_id"],source_x0=r["source_x0"],source_y0=r["source_y0"],orientation=r["orientation"])
        tables["patch_consistency"].append(summary)
        for r in chosen:
            key=r["scene_id"],r["measurement_path"]
            # Affine radiometric residual is distinct from native raw residual;
            # do not populate the latter or invent a spatial peak margin.
            t=source_transform(r,measures[key])
            tables["transforms"].append(dict(patch_id=pid,**t))
            tables["coordinates"].extend(dict(patch_id=pid,**p) for p in geo.coordinate_rows(t,grids.get(key)))
    tables["overlaps"]=list(overlap_rows(tables["transforms"],native))
    require(ov.ref(root,mp)==mr and ov.ref(root,gp)==gr and ov.ref(root,catalog.directory)["sha256"]==catalog.sha and ov.ref(root,comp.directory)==ident["component"],
            "Registration inputs changed")
    summary=dict(patches=len(patches),patch_band_searches=len(tables["searches"]),
        coarse_hypotheses=sum(s["coarse_hypotheses"] for s in tables["searches"]),
        coarse_factor=coarse_factor if strategy in ("coarse","adaptive") else None,
        coarse_proposals=sum(s["coarse_proposals"] for s in tables["searches"]),
        refine_failures=sum(s["refine_failures"] for s in tables["searches"]),
        global_min_votes=global_min_votes if strategy=="global" else None,
        anchors_with_hits=sum(s.get("anchors_with_hits",0) for s in tables["searches"]),
        anchor_occurrences=sum(s.get("anchor_occurrences",0) for s in tables["searches"]),
        voted_origins=sum(s.get("voted_origins",0) for s in tables["searches"]),
        maximum_anchor_votes=max((s.get("max_anchor_votes",0) for s in tables["searches"]),default=0),
        patches_with_scores=len({s["patch_id"] for s in tables["searches"] if s["scored"]}),
        patches_with_high_candidates=len({s["patch_id"] for s in tables["searches"] if s["high_candidates"]}),
        scored_candidates=sum(s["scored"] for s in tables["searches"]),
        high_concordance_candidates=sum(s["high_candidates"] for s in tables["searches"]),
        dual_band_transform_candidates=sum(r["status"]=="provisional_dual_band_transform" for r in tables["patch_consistency"]),
        common_source_window_overlaps=len(tables["overlaps"]),verified_registrations=0,labels_transferred=0)
    band_scores={}
    for pol in ("VV","VH"):
        values=[s["best_scored_ncc"] for s in tables["searches"] if s["polarization"]==pol and s.get("best_scored_ncc") is not None]
        band_scores[pol]=dict(scored_band_searches=len(values),median_best_ncc=float(np.median(values)) if values else None,
                              maximum_best_ncc=max(values) if values else None)
        if strategy in ("coarse","adaptive"):
            for key,label in (("coarse_peak_ncc","coarse_peak_ncc"),("best_aligned_block_ncc","aligned_block_ncc")):
                v=[s[key] for s in tables["searches"] if s["polarization"]==pol and s.get(key) is not None]
                band_scores[pol].update({"median_"+label:float(np.median(v)) if v else None,"maximum_"+label:max(v) if v else None})
    summary["band_score_diagnostics"]=band_scores
    summary.update({"search_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["searches"]).items())})
    summary.update({"patch_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["patch_consistency"]).items())})
    return snapshots.publish(root,("enhancements","sentinel1","ossdd_registration"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,geolocation=gr,ossdd_metadata=ov.ref(root,catalog.directory),scene=scene,strategy=strategy,center_radius=center_radius if strategy=="centered" else None,global_min_votes=global_min_votes if strategy=="global" else None,coarse_factor=coarse_factor if strategy in ("coarse","adaptive") else None,policy=ADAPTIVE_POLICY if strategy=="adaptive" else POLICY),
        SPECS,tables,summary,csv_tables=("searches","registrations","patch_consistency","transforms","overlaps"))
