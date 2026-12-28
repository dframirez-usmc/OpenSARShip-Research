"""OSSDD rotated-mask concordance and isolated native-pixel VQA proposals.

The official source describes masks as rasterized RBBs, not hull segmentation.
No mask-derived measurement is an independent label or a calibrated dimension.
"""
from collections import Counter, defaultdict
import math
from pathlib import Path
import tempfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from scipy import ndimage
import scipy
import tifffile

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, association, geometry, metadata, review, review_visuals, vtor as ov

SCHEMA = "opensarship-ossdd-candidates-v1"
FAMILY = ("reports", "ossdd_candidates")
POLICY = dict(mask="binary rotated-box representation; not independent hull truth",
              foreground_values=[1,255], connectivity=8, rasterization="integer pixel centers, inclusive convex polygon; clip to patch",
              component_iou_threshold=.8, moment_axis_min_eigenvalue_ratio=1.21, overlap_rule="exactly one positive-overlap component and exactly one contributing RBB",
              questions="review-only RBB image pixel dimensions and undirected axis; no training or label promotion",
              split="withhold cross-split UID prefixes and byte-identical SAR groups; unresolved cross-corpus overlap")
S,I,F,B=pa.string(),pa.int64(),pa.float64(),pa.bool_()
LS=pa.list_(S)
SPECS={
    "mask_patches":pa.schema([("patch_id",S),("source_split",S),("mask_file_id",S),("mask_sha256",S),
        ("mask_status",S),("foreground_pixels",I),("rbb_union_pixels",I),("intersection_pixels",I),
        ("mask_only_pixels",I),("rbb_only_pixels",I),("union_iou",F),("components",I),("rbb_rows",I),
        ("unrasterizable_rbbs",I),("mask_only_components",I),("mask_only_crop_boundary_components",I),("merged_components",I),("fragmented_rbbs",I)]),
    "mask_components":pa.schema([("component_id",S),("patch_id",S),("source_split",S),("component_index",I),
        ("area_px2",I),("center_x_px",F),("center_y_px",F),("extent_x_px",I),("extent_y_px",I),
        ("moment_axis_image_deg",F),("moment_axis_ratio",F),("principal_extent_px",F),("perpendicular_extent_px",F),
        ("touches_boundary",B),("overlapping_rbbs",I),("status",S)]),
    "mask_rbb_links":pa.schema([("patch_id",S),("detection_id",S),("component_id",S),
        ("intersection_pixels",I),("component_pixels",I),("rbb_pixels",I),("iou",F),("status",S),
        ("mask_minus_rbb_major_px",F),("mask_minus_rbb_minor_px",F),("mask_rbb_center_distance_px",F),("mask_rbb_axial_disagreement_deg",F)]),
    "rbb_eligibility":pa.schema([("detection_id",S),("patch_id",S),("source_split",S),("pair_status",S),
        ("mask_status",S),("mask_iou",F),("component_id",S),("cross_split_prefix",B),("cross_split_sar_duplicate",B),
        ("dimension_candidate",B),("axis_candidate",B),("blockers",LS),("axis_blockers",LS)]),
    "vqa_candidates":pa.schema([("candidate_id",S),("patch_id",S),("detection_id",S),("source_split",S),
        ("task",S),("question",S),("answer_value",F),("unit",S),("target_center_x_px",F),("target_center_y_px",F),
        ("target_center_rounding",S),("vv_file_id",S),("vv_sha256",S),("vh_file_id",S),("vh_sha256",S),
        ("answer_source",S),("mask_component_id",S),("benchmark_status",S)]),
}


def binary(array):
    """Do not threshold arbitrary greyscale, multiclass, NaN or signed masks."""
    if array.dtype.kind not in "buif" or not np.isfinite(array).all():
        return None
    nonzero=array[array!=0]
    if nonzero.size and not (np.all(nonzero==1) or np.all(nonzero==255)):
        return None
    return array!=0


def polygon_pixels(coords, shape):
    """Rasterize convex integer-center polygon in its small clipped window."""
    hull=geometry.convex_four(list(zip(coords[::2],coords[1::2])))
    if hull is None:
        return None
    h,w=shape
    x0=max(0,math.ceil(min(x for x,y in hull)));x1=min(w-1,math.floor(max(x for x,y in hull)))
    y0=max(0,math.ceil(min(y for x,y in hull)));y1=min(h-1,math.floor(max(y for x,y in hull)))
    if x0>x1 or y0>y1:
        return None
    yy,xx=np.ogrid[y0:y1+1,x0:x1+1]
    inside=np.ones((y1-y0+1,x1-x0+1),dtype=bool)
    for (ax,ay),(bx,by) in zip(hull,hull[1:]+hull[:1]):
        inside &= ((bx-ax)*(yy-ay)-(by-ay)*(xx-ax))>=-1e-9
    if not inside.any():
        return None
    return (slice(y0,y1+1),slice(x0,x1+1)),inside


def component_measurement(index, labels, sl, patch, sid):
    y,x=np.nonzero(labels[sl]==index)
    x=x+sl[1].start;y=y+sl[0].start
    pts=np.column_stack((x,y)).astype(float)
    center=pts.mean(axis=0)
    delta=pts-center
    vals,vecs=np.linalg.eigh(delta.T@delta/len(pts))
    major=vecs[:,1];minor=vecs[:,0]
    # A near-isotropic covariance has no stable principal axis.
    ratio=math.sqrt(float(vals[1]/vals[0])) if vals[0]>1e-12 else None
    distinct=vals[1]>1e-12 and vals[1]>=POLICY["moment_axis_min_eigenvalue_ratio"]*max(0.,vals[0])
    angle=math.degrees(math.atan2(major[1],major[0]))%180 if distinct else None
    if angle is not None:
        # Include the projected half-pixel squares at each extreme.
        ext=float(np.ptp(delta@major)+np.abs(major).sum())
        width=float(np.ptp(delta@minor)+np.abs(minor).sum())
    else:
        ext=width=None
    h,w=labels.shape
    return dict(component_id=sid,patch_id=patch["patch_id"],source_split=patch["source_split"],component_index=index,
                area_px2=len(pts),center_x_px=float(center[0]),center_y_px=float(center[1]),
                extent_x_px=int(x.max()-x.min()+1),extent_y_px=int(y.max()-y.min()+1),
                moment_axis_image_deg=angle,moment_axis_ratio=ratio,principal_extent_px=ext,perpendicular_extent_px=width,
                touches_boundary=bool(x.min()==0 or y.min()==0 or x.max()==w-1 or y.max()==h-1))


def evaluate_mask(patch,rbbs,mask):
    """Every positive pixel overlap; account for fragmentation and mergers."""
    labels,n=ndimage.label(mask,structure=np.ones((3,3),dtype=bool))
    pid=patch["patch_id"]
    sizes=np.bincount(labels.ravel())
    components=[component_measurement(i,labels,sl,patch,ov.catalog.stable_id("mask_component",pid,i))
                for i,sl in enumerate(ndimage.find_objects(labels),1)]
    by_comp=defaultdict(list);by_rbb=defaultdict(list)
    expected=np.zeros(mask.shape,dtype=bool)
    invalid=0
    for d in rbbs:
        poly=polygon_pixels(d["coordinates"],mask.shape)
        if poly is None:
            invalid+=1;continue
        sl,footprint=poly
        expected[sl] |= footprint
        area=int(footprint.sum())
        indexes,counts=np.unique(labels[sl][footprint],return_counts=True)
        for i,count in zip(indexes,counts):
            if i==0:
                continue
            row=dict(patch_id=pid,detection_id=d["detection_id"],component_id=components[i-1]["component_id"],
                     intersection_pixels=int(count),component_pixels=int(sizes[i]),rbb_pixels=area,
                     iou=float(count/(sizes[i]+area-count)))
            by_comp[row["component_id"]].append(row);by_rbb[d["detection_id"]].append(row)
    for c in components:
        links=by_comp[c["component_id"]]
        c["overlapping_rbbs"]=len(links)
        # The OSSDD paper explicitly discards validation/test RBBs crossing a
        # center-crop boundary, retaining cropped AABB and mask foreground.
        # Boundary contact is compatible with that process, not proof of it.
        c["status"]=("mask_only_crop_boundary_candidate" if not links and c["touches_boundary"] and
                     patch["source_split"] in ("val","test") else "mask_only" if not links else
                     "merged" if len(links)>1 else "single_rbb_overlap")
    links=[]
    for rows in by_rbb.values():
        for row in rows:
            if len(rows)>1 or len(by_comp[row["component_id"]])>1:
                row["status"]="merged_or_fragmented"
            elif row["iou"] < POLICY["component_iou_threshold"]:
                row["status"]="below_iou_threshold"
            else:
                row["status"]="unique_mask_concordance"
            links.append(row)
    intersection=int(np.count_nonzero(mask&expected));fg=int(mask.sum());rbb=int(expected.sum())
    union=fg+rbb-intersection
    metrics=dict(foreground_pixels=fg,rbb_union_pixels=rbb,intersection_pixels=intersection,
                 mask_only_pixels=fg-intersection,rbb_only_pixels=rbb-intersection,
                 union_iou=intersection/union if union else None,components=n,rbb_rows=len(rbbs),unrasterizable_rbbs=invalid,
                 mask_only_components=sum(c["status"].startswith("mask_only") for c in components),
                 mask_only_crop_boundary_components=sum(c["status"]=="mask_only_crop_boundary_candidate" for c in components),
                 merged_components=sum(c["status"]=="merged" for c in components),
                 fragmented_rbbs=sum(len(rows)>1 for rows in by_rbb.values()))
    return metrics,components,links


def eligibility(patch, d, m, dr, audit, links, cross_prefix, cross_byte, files):
    blockers=[]
    if not patch["complete"] or not patch["pair_shape_agrees"]:
        blockers.append("incomplete_or_shape_inconsistent_patch")
    if dr["pair_status"]!="unique_review_candidate" or m["measurement_status"]!="image_space_candidate":
        blockers.append("not_unique_unflagged_box_pair")
    qualified=[link for link in links if link["status"]=="unique_mask_concordance"]
    link=qualified[0] if len(qualified)==1 else None
    if audit["mask_status"]!="verified_binary" or not link:
        blockers.append("no_unique_mask_concordance")
    if cross_prefix:
        blockers.append("cross_split_uid_prefix")
    if cross_byte:
        blockers.append("cross_split_sar_byte_duplicate")
    if patch["source_split"] not in ("train","val","test"):
        blockers.append("unknown_source_split")
    if any(patch[role+"_file_id"] not in files for role in ("vv","vh")):
        blockers.append("missing_polarization")
    if any(m[k] is None or not math.isfinite(m[k]) or m[k]<=0 for k in ("major_px","minor_px")):
        blockers.append("unavailable_dimension")
    if any(m[k] is None or not math.isfinite(m[k]) for k in ("derived_center_x_px","derived_center_y_px")):
        blockers.append("unavailable_target_center")
    axis_blockers=list(blockers)
    if m["axis_status"]!="image_axis_candidate" or m["axial_angle_image_deg"] is None:
        axis_blockers.append("ambiguous_or_unavailable_axis")
    return dict(detection_id=d["detection_id"],patch_id=patch["patch_id"],source_split=patch["source_split"],
                pair_status=dr["pair_status"],mask_status=link["status"] if link else audit["mask_status"] if audit["mask_status"]!="verified_binary" else "no_unique_concordance",
                mask_iou=link["iou"] if link else None,component_id=link["component_id"] if link else None,
                cross_split_prefix=cross_prefix,cross_split_sar_duplicate=cross_byte,
                dimension_candidate=not blockers,axis_candidate=not axis_blockers,blockers=blockers,axis_blockers=axis_blockers)


def questions(patch,d,m,e,files):
    # Explicit point reference (not a box/mask image or dimensions in prompt).
    x,y=m["derived_center_x_px"],m["derived_center_y_px"]
    if not e["dimension_candidate"]:
        return []
    vv,vh=(files[patch[role+"_file_id"]] for role in ("vv","vh"))
    context=f"For the annotated target centered near image pixel ({x:.1f}, {y:.1f}), "
    common=dict(patch_id=patch["patch_id"],detection_id=d["detection_id"],source_split=patch["source_split"],
                target_center_x_px=x,target_center_y_px=y,target_center_rounding="one_decimal_in_question",
                vv_file_id=vv["file_id"],vv_sha256=vv["sha256"],vh_file_id=vh["file_id"],vh_sha256=vh["sha256"],
                answer_source="native_RBB_annotation",mask_component_id=e["component_id"],
                benchmark_status="review_only_cross_corpus_leakage_unresolved")
    tasks=[("rbb_major_px","what is the longer annotated extent in pixels?","major_px","px"),
           ("rbb_minor_px","what is the shorter annotated extent in pixels?","minor_px","px")]
    if e["axis_candidate"]:
        tasks.append(("rbb_axis_image_deg","what is the undirected long-axis angle in degrees clockwise from the positive image x-axis, modulo 180?","axial_angle_image_deg","deg"))
    return [dict(common,candidate_id=ov.catalog.stable_id("vqa_candidate",d["detection_id"],task),
                 task=task,question=context+prompt,answer_value=m[field],unit=unit) for task,prompt,field,unit in tasks]


def exact_review(root,path):
    directory=ov.owned(root,path,review.FAMILY,direct=True)
    manifest=verify_manifest(directory,review.SCHEMA)
    ident=manifest["identity"]
    require(ident["policy"]==review.POLICY,"Unsupported OSSDD review policy")
    for key,family in (("component",ov.FAMILY+("components",)),("geometry",geometry.FAMILY),
                       ("association",ov.FAMILY+("associations",)),("metadata",ov.FAMILY+("metadata",))):
        parent=ov.owned(root,ident[key]["path"],family,direct=True)
        require(ov.ref(root,parent)==ident[key],"Review parent changed: "+key)
    for name,schema in review.SPECS.items():
        require(pq.read_schema(directory/(name+".parquet"))==schema,"Unexpected review relation schema: "+name)
    return directory,manifest


def derive(root,component,geom,directory):
    def table(name):
        return pq.read_table(directory/(name+".parquet")).to_pylist()
    pr=ov.indexed(table("patch_review"),"patch_id")
    dr=ov.indexed(table("detection_review"),"detection_id")
    patches=ov.indexed(component.read("patches").to_pylist(),"patch_id")
    detections=ov.indexed(component.read("detections").to_pylist(),"detection_id")
    ms=ov.indexed(geom.read().to_pylist(),"detection_id")
    files=ov.indexed(component.read("source_files").to_pylist(),"file_id")
    rasters=ov.indexed(component.read("rasters").to_pylist(),"file_id")
    require(set(patches)==set(pr) and set(detections)==set(dr)==set(ms),"Review coverage differs")
    require(all(d["patch_id"]==dr[k]["patch_id"]==ms[k]["patch_id"] and
                d["annotation_kind"]==dr[k]["annotation_kind"]==ms[k]["annotation_kind"] and
                d["instance_index"]==dr[k]["instance_index"]==ms[k]["instance_index"]
                for k,d in detections.items()),"Review detection lineage differs")
    require(all(p["patch_key"]==pr[k]["patch_key"] and p["source_split"]==pr[k]["source_split"] for k,p in patches.items()),"Review patch lineage differs")
    cross_prefixes={p["prefix"] for p in table("prefix_coverage") if p["cross_split_prefix"]}
    cross_bytes={pid for d in table("cross_split_byte_duplicates") if d["asset_scope"]=="sar" for pid in d["patch_ids"]}
    rbbs=defaultdict(list)
    for d in detections.values():
        if d["annotation_kind"]=="rbb":
            rbbs[d["patch_id"]].append(d)
    extract=ov.owned(root,component.inputs["extracted_inventory"]["path"],("enhancements","ossdd","source"),direct=True)
    require(ov.ref(root,extract)==component.inputs["extracted_inventory"],"Extracted source manifest changed")
    audited,comps,all_links,eligible,qa=[],[],[],[],[]
    for pid,patch in progress(sorted(patches.items()),desc="Audit OSSDD masks and VQA eligibility"):
        fid=patch["mask_file_id"];f=files.get(fid);r=rasters.get(fid)
        result=dict(patch_id=pid,source_split=patch["source_split"],mask_file_id=fid,
                    mask_sha256=f["sha256"] if f else None,mask_status="missing_mask",rbb_rows=len(rbbs[pid]))
        links=[]
        if f and r:
            path=ov.owned(root,extract/"files"/f["relative_path"],("enhancements","ossdd","source",extract.name,"files"))
            require(path.stat().st_size==f["size_bytes"],"OSSDD mask size differs")
            image,why=review_visuals.native_image(path,f["sha256"],r)
            if image is None:
                result["mask_status"]="unsupported_or_undecodable"
            elif not patch["pair_shape_agrees"] or "mask_shape_mismatch" in patch["flags"] or any(
                    patch[role+"_file_id"] not in rasters or
                    (rasters[patch[role+"_file_id"]]["height_px"],rasters[patch[role+"_file_id"]]["width_px"])!=image.shape
                    for role in ("vv","vh")):
                result["mask_status"]="shape_inconsistent"
            else:
                mask=binary(image)
                if mask is None:
                    result["mask_status"]="unsupported_nonbinary_values"
                else:
                    values,cs,links=evaluate_mask(patch,rbbs[pid],mask)
                    result.update(values,mask_status="verified_binary")
                    by_component={x["component_id"]:x for x in cs}
                    for link in links:
                        if link["status"]!="unique_mask_concordance":
                            continue
                        cm=by_component[link["component_id"]];gm=ms[link["detection_id"]]
                        x,y=gm["derived_center_x_px"],gm["derived_center_y_px"]
                        if x is not None and y is not None:
                            link["mask_rbb_center_distance_px"]=math.hypot(cm["center_x_px"]-x,cm["center_y_px"]-y)
                        for target,mask_field,rbb_field in (("mask_minus_rbb_major_px","principal_extent_px","major_px"),
                                ("mask_minus_rbb_minor_px","perpendicular_extent_px","minor_px")):
                            if cm[mask_field] is not None and gm[rbb_field] is not None:
                                link[target]=cm[mask_field]-gm[rbb_field]
                        a,b=cm["moment_axis_image_deg"],gm["axial_angle_image_deg"]
                        if a is not None and b is not None:
                            link["mask_rbb_axial_disagreement_deg"]=abs((a-b+90)%180-90)
                    comps.extend(cs);all_links.extend(links)
        audited.append(result)
        by_detection=defaultdict(list)
        for link in links:
            by_detection[link["detection_id"]].append(link)
        for d in rbbs[pid]:
            i=d["detection_id"]
            e=eligibility(patch,d,ms[i],dr[i],result,by_detection[i],pr[pid]["prefix"] in cross_prefixes,pid in cross_bytes,files)
            eligible.append(e)
            qa.extend(questions(patch,d,ms[i],e,files))
    relations=dict(mask_patches=audited,mask_components=comps,mask_rbb_links=all_links,rbb_eligibility=eligible,vqa_candidates=qa)
    tables={name:pa.Table.from_pylist(sorted(rows,key=lambda r:tuple(str(r[k]) for k in SPECS[name].names[:3])),schema=SPECS[name])
            for name,rows in relations.items()}
    summary=dict(patches=len(patches),rbb_annotations=sum(len(x) for x in rbbs.values()),mask_patch_status=dict(Counter(r["mask_status"] for r in audited)),
        mask_components=len(comps),mask_component_status=dict(Counter(r["status"] for r in comps)),
        mask_link_status=dict(Counter(r["status"] for r in all_links)),
        mask_component_status_by_split={split:dict(Counter(r["status"] for r in rows)) for split,rows in review.grouping(comps) if split!="all"},
        mask_only_crop_boundary_components=sum(r.get("mask_only_crop_boundary_components") or 0 for r in audited),
        mask_foreground_pixels=sum(r.get("foreground_pixels") or 0 for r in audited),
        mask_only_pixels=sum(r.get("mask_only_pixels") or 0 for r in audited),rbb_only_pixels=sum(r.get("rbb_only_pixels") or 0 for r in audited),
        mask_union_iou=review.statistics(audited,"union_iou"),
        unique_mask_link_statistics={field:review.statistics([r for r in all_links if r["status"]=="unique_mask_concordance"],field)
             for field in ("iou","mask_minus_rbb_major_px","mask_minus_rbb_minor_px","mask_rbb_center_distance_px","mask_rbb_axial_disagreement_deg")},
        mask_status_by_split={split:dict(Counter(r["mask_status"] for r in rows)) for split,rows in review.grouping(audited) if split!="all"},
        candidate_support_by_split={split:dict(rbb_rows=len(rows),dimension_candidates=sum(r["dimension_candidate"] for r in rows),
             axis_candidates=sum(r["axis_candidate"] for r in rows)) for split,rows in review.grouping(eligible) if split!="all"},
        fragmented_rbbs=sum(r.get("fragmented_rbbs") or 0 for r in audited),
        cross_split_prefixes=len(cross_prefixes),cross_split_sar_duplicate_patches=len(cross_bytes),
        dimension_candidates=sum(r["dimension_candidate"] for r in eligible),axis_candidates=sum(r["axis_candidate"] for r in eligible),
        eligibility_blockers=dict(Counter(b for r in eligible for b in r["blockers"])),
        axis_blockers=dict(Counter(b for r in eligible for b in r["axis_blockers"])),
        vqa_candidates=len(qa),candidates_by_task=dict(Counter(r["task"] for r in qa)),
        candidates_by_source_split=dict(Counter(r["source_split"] for r in qa)),
        accepted_vessel_labels=0,verified_metric_measurements=0,accepted_associations=0,published_benchmark_rows=0,
        scope="Research-only native annotation candidates; mask is dependent evidence, cross-corpus leakage unverified; no new benchmark.")
    require(len(eligible)==summary["rbb_annotations"] and len({q["candidate_id"] for q in qa})==len(qa),"Candidate conservation differs")
    return tables,summary


def build(root,review_path):
    root=acq.filesystem_root(Path(root))
    directory,manifest=exact_review(root,review_path)
    ident0=manifest["identity"]
    component=ov.Component(root,ident0["component"]["path"])
    geom=geometry.Catalog(root,ident0["geometry"]["path"])
    assoc=association.Catalog(root,ident0["association"]["path"])
    meta=metadata.Catalog(root,ident0["metadata"]["path"])
    require(all(c.manifest["identity"]["component"]==ident0["component"] for c in (geom,assoc,meta)) and
            all(assoc.manifest["identity"][k]==meta.manifest["identity"][k] for k in ("base_model","canonical")),
            "Review upstream lineage differs")
    replay,summary0,_=review.derive(component,geom,assoc,meta,ident0["max_overlays"])
    for name,t in replay.items():
        require(pq.read_table(directory/(name+".parquet")).equals(t),"Review logical replay differs: "+name)
    require(read_json(directory/"summary.json")==summary0,"Review summary replay differs")
    del replay,summary0,_
    ident=dict(schema=SCHEMA,review=ov.ref(root,directory),policy=POLICY,
               generator={p.name:source.sha256(p) for p in (Path(__file__),Path(review_visuals.__file__),Path(review.__file__),Path(geometry.__file__))},libraries=dict(numpy=np.__version__,scipy=scipy.__version__,
               pyarrow=pa.__version__,tifffile=tifffile.__version__))
    parent=source.directory(root,*FAMILY,create=True)
    dest=parent/digest(ident)
    tables,summary=derive(root,component,geom,directory)
    expected={n+".parquet" for n in tables}|{"summary.json","report.md"}
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]=={n:len(t) for n,t in tables.items()} and set(m["files"])==expected,"Candidate manifest differs")
        for n,t in tables.items():
            require(pq.read_table(path/(n+".parquet")).equals(t),"Candidate replay differs: "+n)
        require(read_json(path/"summary.json")==summary,"Candidate summary differs")
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest);compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            for n,t in tables.items():
                pq.write_table(t,stage/(n+".parquet"),compression="zstd")
            write_json(stage/"summary.json",summary)
            lines=["# OSSDD mask concordance and research-only VQA proposals","",
                "The official dataset describes the mask as rasterized rotated-box annotations. It is not independent hull truth.",
                "The candidate inventory uses only RBB native-pixel answers. No metric or directed-heading targets, dataset merge, training split or promotion.","",
                "## Counts","","| Metric | Value |","| --- | ---: |"]
            for k in ("patches","rbb_annotations","mask_components","dimension_candidates","axis_candidates","vqa_candidates","published_benchmark_rows"):
                lines.append(f"| {k.replace('_',' ')} | {summary[k]:,} |")
            lines.extend(["","## Relations",""]+[f"- [{n}.parquet]({n}.parquet): {len(t):,} rows" for n,t in tables.items()])
            (stage/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,
                       counts={n:len(t) for n,t in tables.items()},files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage);acq.publish_directory(stage,dest)
        compare(dest)
    require(ov.ref(root,directory)==ident["review"],"Review changed during candidate build")
    exact_review(root,directory)
    return dict(metrics=summary,digests=dict(candidates=source.sha256(dest/"manifest.json")),
                local=dict(candidates=acq.ordinary_path(dest),report=acq.ordinary_path(dest/"report.md")))
