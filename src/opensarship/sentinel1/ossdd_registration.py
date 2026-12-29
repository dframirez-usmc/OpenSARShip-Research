"""Offline direct OSSDD-to-original GRD registration, no canonical chip seeds.

Ordinal anchors propose integer translations in a tiled source scan; full
patch affine radiometric agreement is separately scored. No label transfer.
"""
from collections import Counter, defaultdict
from itertools import combinations
import math
from pathlib import Path

import numpy as np

from .. import acquisition as acq
from ..ossdd import metadata as om, vtor as ov, association, acquisition as osource
from ..ossdd.acquisition import directory
from ..runtime import progress
from ..split_exports import require
from . import bulk, geolocation as geo, metadata, registration, snapshots

SCHEMA="opensarship-sentinel1-ossdd-registration-v1"
POLICY=dict(anchors=8,minimum_anchors=3,max_occurrences=128,max_proposals=128,tile=768,
            orientations=list(registration.ORIENTATIONS),minimum_ncc=.999,max_affine_residual=.045,
            interpretation="conditional ordinal proposal search and complete positive-affine pixel agreement; no global uniqueness or calibration")
SPECS={
    "searches":"patch_id:s raster_id:s scene_id:s polarization:s chip_sha256:s measurement_path:s measurement_sha256:s orientations_indexed:i anchors:i capped_anchor_codes:i proposals:i scored:i high_candidates:i status:s error:s",
    "registrations":"patch_id:s raster_id:s scene_id:s polarization:s chip_sha256:s measurement_path:s measurement_sha256:s chip_width:i chip_height:i source_x0:i source_y0:i orientation:s anchor_support:i ncc:f affine_normalized_rmse:f gain:f intercept:f exact_pixel_fraction:f status:s",
    "patch_consistency":"patch_id:s candidate_scene_count:i searched_bands:i high_candidates:i status:s scene_id:s source_x0:i source_y0:i orientation:s",
    "transforms":"patch_id:s "+geo.TRANSFORM_FIELDS,
    "coordinates":"patch_id:s "+geo.POINT_FIELDS,
    "overlaps":"patch_id:s ossdd_raster_id:s observation_id:s native_raster_id:s scene_id:s polarization:s measurement_sha256:s intersection_pixels:i native_center_ossdd_x:f native_center_ossdd_y:f native_center_inside:b status:s",
}
# Eleven fixed positions in a 3x4 neighborhood; 55 strict pair bits.
SAMPLES=tuple((y,x) for y in range(3) for x in range(4) if (y,x)!=(1,1))
PAIRS=tuple(combinations(range(len(SAMPLES)),2))
INVALID=np.uint64(2**64-1)


def ordinal(samples):
    code=np.zeros(samples[0].shape,dtype=np.uint64)
    valid=np.ones(code.shape,dtype=bool)
    for a in samples:
        valid &= np.isfinite(a)
    for i,j in PAIRS:
        a,b=samples[i],samples[j]
        valid &= a!=b
        code <<= np.uint64(1)
        code |= a>b
    code[~valid]=INVALID
    return code


def field(a):
    h,w=a.shape
    return ordinal([a[y:y+h-2,x:x+w-3] for y,x in SAMPLES])


def orientations(a):
    return zip(registration.ORIENTATIONS,(a,a[:,::-1],a[::-1,:],a[::-1,::-1]))


def anchors(a):
    """Spatially spread deterministic sample of distinctive, strict orderings."""
    h,w=a.shape
    if h<3 or w<4 or not np.isfinite(a).all():
        return []
    yy,xx=np.meshgrid(np.unique(np.linspace(0,h-3,min(h-2,24),dtype=int)),
                      np.unique(np.linspace(0,w-4,min(w-3,24),dtype=int)),indexing="ij")
    y,x=yy.ravel(),xx.ravel()
    samples=[a[y+dy,x+dx] for dy,dx in SAMPLES]
    codes=ordinal(samples)
    contrast=np.ptp(np.stack(samples).astype(np.float64),axis=0)
    order=np.lexsort((x,y,-contrast))
    result=[];seen=set()
    for i in order:
        k=int(codes[i]);xi,yi=int(x[i]),int(y[i])
        if k==int(INVALID) or k in seen or any(max(abs(xi-u),abs(yi-v))<8 for _,u,v in result):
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
    q=np.array(sorted(set(keys)),dtype=np.uint64)
    hits=defaultdict(list);capped=set()
    if not len(q):
        return hits,capped
    h,w=source.shape
    for y in progress(range(0,max(0,h-2),tile),desc="Scan GRD anchor tiles"):
        for x in range(0,max(0,w-3),tile):
            a=source[y:min(y+tile+2,h),x:min(x+tile+3,w)]
            codes=field(a)
            flat=codes.ravel()
            pos=np.searchsorted(q,flat)
            matched=(pos<len(q))&(q[np.minimum(pos,len(q)-1)]==flat)
            ii=np.flatnonzero(matched)
            for i in ii:
                key=int(q[pos[i]])
                if key in capped:
                    continue
                if len(hits[key])>=POLICY["max_occurrences"]:
                    capped.add(key);del hits[key];continue
                yy,xx=divmod(int(i),codes.shape[1]);hits[key].append((x+xx,y+yy))
    return hits,capped


def proposals(anchor_sets,hits,capped,shape,chip_shape):
    h,w=chip_shape;sh,sw=shape
    out=[];cap_count=0
    for orientation,points in anchor_sets.items():
        votes=defaultdict(set)
        for k,x,y in points:
            if k in capped:
                cap_count+=1;continue
            for sx,sy in hits.get(k,()):
                dx,dy=sx-x,sy-y
                if 0<=dx<=sw-w and 0<=dy<=sh-h:
                    votes[dx,dy].add(k)
        out.extend((orientation,x,y,len(v)) for (x,y),v in sorted(votes.items()) if len(v)>=POLICY["minimum_anchors"])
    return out,cap_count


def score(chip,window):
    a=np.asarray(chip,dtype=np.float64).ravel();b=np.asarray(window,dtype=np.float64).ravel()
    if a.size<64 or a.shape!=b.shape or not (np.isfinite(a).all() and np.isfinite(b).all()):
        return dict(status="nonfinite_or_small_window_review")
    am,bm=float(a.mean()),float(b.mean())
    aa,bb=a-am,b-bm
    va,vb=float(np.dot(aa,aa)),float(np.dot(bb,bb))
    if not (va>0 and vb>0 and math.isfinite(va) and math.isfinite(vb)):
        return dict(status="constant_or_invalid_window_review")
    ab=float(np.dot(aa,bb));ncc=float(np.clip(ab/math.sqrt(va*vb),-1,1));gain=ab/vb
    residual=float(np.linalg.norm(aa-gain*bb)/math.sqrt(va))
    high=gain>0 and ncc>=POLICY["minimum_ncc"] and residual<=POLICY["max_affine_residual"]
    return dict(ncc=ncc,affine_normalized_rmse=residual,gain=gain,intercept=am-gain*bm,
                exact_pixel_fraction=float(np.mean(a==b)),status="provisional_high_concordance" if high else "search_candidate_review")


def band_candidates(rows,searches):
    """Strict independent band consensus, retaining all ambiguities and caps."""
    if not searches or any(s["status"]!="search_completed" for s in searches):
        return [],"incomplete_search_review"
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
        for n in index[t["scene_id"],t["polarization"],t["measurement_sha256"]]:
            u,v=n["source_x0"],n["source_y0"];nw,nh=n["width_px"],n["height_px"]
            area=max(0,min(x+w,u+nw)-max(x,u))*max(0,min(y+h,v+nh)-max(y,v))
            if not area:
                continue
            cx,cy=u+(nw-1)/2,v+(nh-1)/2
            # The transforms are axis flips and integer translations only.
            px=(cx-t["affine_c"])*t["affine_a"];py=(cy-t["affine_f"])*t["affine_e"]
            yield dict(patch_id=t["patch_id"],ossdd_raster_id=t["raster_id"],observation_id=n["observation_id"],native_raster_id=n["raster_id"],
                scene_id=t["scene_id"],polarization=t["polarization"],measurement_sha256=t["measurement_sha256"],
                intersection_pixels=area,native_center_ossdd_x=px,native_center_ossdd_y=py,native_center_inside=0<=px<=w-1 and 0<=py<=h-1,
                status="provisional_common_source_window_overlap")


def run(root,plan_path,metadata_path,ossdd_metadata_path,geolocation_path,*,scene=None,reserve=25_000_000_000):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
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
                     orientations_indexed=0,anchors=0,capped_anchor_codes=0,proposals=0,scored=0,high_candidates=0)
            base[rid]=row;searches.append(row)
            if len(ms)!=1 or cat["status"]!="eligible":
                row.update(status="source_measurement_unavailable");continue
            row.update(measurement_path=ms[0]["measurement_path"],measurement_sha256=ms[0]["measurement_sha256"])
            try:
                a=read_patch(root,extract,pr,f)
                sets={o:pts for o,b in orientations(a) if len(pts:=anchors(b))>=POLICY["minimum_anchors"]}
                row.update(orientations_indexed=len(sets),anchors=sum(map(len,sets.values())),status="indexed" if sets else "insufficient_anchors")
                if sets:
                    query[rid]=(pr,sets,a.shape)
            except (OSError,ValueError,KeyError,RuntimeError) as exc:
                row.update(status="patch_raster_review",error=str(exc)[:240])
        if query:
            try:
                with registration.measurement_array(root,bulk._product(source_row,cat),ms[0],scratch,reserve) as source:
                    hits,capped=scan(source,{k for _,sets,_ in query.values() for pts in sets.values() for k,_,_ in pts})
                    for rid,(pr,sets,shape) in progress(sorted(query.items()),desc="Score OSSDD patch proposals"):
                        row=base[rid];ps,cc=proposals(sets,hits,capped,source.shape,shape)
                        row.update(proposals=len(ps),capped_anchor_codes=cc)
                        if len(ps)>POLICY["max_proposals"]:
                            row.update(status="proposal_cap_review");continue
                        a=read_patch(root,extract,pr,files[pr["file_id"]])
                        imgs=dict(orientations(a));h,w=a.shape
                        for o,x,y,support in ps:
                            r=score(imgs[o],source[y:y+h,x:x+w])
                            tables["registrations"].append(dict(**{k:row[k] for k in ("patch_id","raster_id","scene_id","polarization","chip_sha256","measurement_path","measurement_sha256")},
                                chip_width=w,chip_height=h,source_x0=x,source_y0=y,orientation=o,anchor_support=support,**r))
                            row["scored"]+=r.get("ncc") is not None;row["high_candidates"]+=r["status"]=="provisional_high_concordance"
                        row["status"]="search_completed" if not cc and len(sets)==4 and row["scored"]==len(ps) else "search_completed_with_limits"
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
                     high_candidates=sum(r["status"]=="provisional_high_concordance" for r in rows),status=status)
        if chosen:
            r=chosen[0];summary.update(scene_id=r["scene_id"],source_x0=r["source_x0"],source_y0=r["source_y0"],orientation=r["orientation"])
        tables["patch_consistency"].append(summary)
        for r in chosen:
            key=r["scene_id"],r["measurement_path"]
            # Affine radiometric residual is distinct from native raw residual;
            # do not populate the latter or invent a spatial peak margin.
            t=geo.transform(dict(r,peak_margin=None,normalized_rmse=None),measures[key])
            tables["transforms"].append(dict(patch_id=pid,**t))
            tables["coordinates"].extend(dict(patch_id=pid,**p) for p in geo.coordinate_rows(t,grids.get(key)))
    tables["overlaps"]=list(overlap_rows(tables["transforms"],pq.read_table(gp/"transforms.parquet").to_pylist()))
    require(ov.ref(root,mp)==mr and ov.ref(root,gp)==gr and ov.ref(root,catalog.directory)["sha256"]==catalog.sha and ov.ref(root,comp.directory)==ident["component"],
            "Registration inputs changed")
    summary=dict(patches=len(patches),patch_band_searches=len(tables["searches"]),scored_candidates=sum(s["scored"] for s in tables["searches"]),
        high_concordance_candidates=sum(s["high_candidates"] for s in tables["searches"]),
        dual_band_transform_candidates=sum(r["status"]=="provisional_dual_band_transform" for r in tables["patch_consistency"]),
        common_source_window_overlaps=len(tables["overlaps"]),verified_registrations=0,labels_transferred=0)
    summary.update({"search_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["searches"]).items())})
    summary.update({"patch_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["patch_consistency"]).items())})
    return snapshots.publish(root,("enhancements","sentinel1","ossdd_registration"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,geolocation=gr,ossdd_metadata=ov.ref(root,catalog.directory),scene=scene,policy=POLICY),
        SPECS,tables,summary,csv_tables=("searches","registrations","patch_consistency","transforms","overlaps"))
