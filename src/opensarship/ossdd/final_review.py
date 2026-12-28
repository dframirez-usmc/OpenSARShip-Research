"""Offline release diagnostics: offset sensitivity, context evidence, scene planning.

No annotation correction, source-scene resolution, credential handling, imagery
download, canonical label updates, or benchmark publication.
"""
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import tempfile
from uuid import UUID

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import scipy
import tifffile

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, association, candidates as c, geometry, metadata, review, review_visuals, vtor as ov

SCHEMA = "opensarship-ossdd-final-v1"
FAMILY = ("reports", "ossdd_final")
OFFSETS = tuple((dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
POLICY = dict(offsets=[list(x) for x in OFFSETS],
              offset_meaning="add dx,dy to RBB vertices in original mask grid; clip without wrap; no correction",
              context="native annotation evidence only; no missing-vessel inference or calibrated confidence",
              scene_plan="exact-name consistent CDSE snapshot product UUIDs only; no network or retrieval authorization")
S,I,F,B=c.S,c.I,c.F,c.B
SPECS = {
    "offset_patches": pa.schema([("patch_id",S),("source_split",S),("dx",I),("dy",I),
        ("mask_pixels",I),("rbb_pixels",I),("intersection_pixels",I),("union_pixels",I),("iou",F),("delta_from_zero",F)]),
    "signed_centers": pa.schema([("patch_id",S),("source_split",S),("detection_id",S),("component_id",S),
        ("link_status",S),("iou",F),("mask_minus_rbb_x_px",F),("mask_minus_rbb_y_px",F)]),
    "rbb_context": pa.schema([("patch_id",S),("source_split",S),("detection_id",S),("mask_status",S),
        ("positive_component_links",I),("merged_component",B),("fragmented_rbb",B),("component_touches_boundary",B),
        ("nearest_rbb_center_px",F),("dimension_candidate",B),("axis_candidate",B),("canonical_observation_id",S),
        ("context_status",S)]),
    "scene_plan": pa.schema([("scene_id",S),("platform",S),("product_code",S),("expected_polarizations",c.LS),
        ("candidate_patches",I),("catalogue_status",S),("catalogue_identity_status",S),
        ("cdse_uuid",S),("snapshot_content_bytes",I),("snapshot_online",B),("plan_status",S)]),
}


def offset_counts(mask, rbbs):
    """One padded union; each shifted view exactly clips the translated polygon.

    Padding preserves vertices just outside the original image that could
    become visible after translation. No cyclic shift or per-object fitting.
    """
    h,w=mask.shape
    padded=np.zeros((h+2,w+2),dtype=bool)
    for d in rbbs:
        poly=c.polygon_pixels([x+1 for x in d["coordinates"]],padded.shape)
        if poly is not None:
            sl,footprint=poly
            padded[sl] |= footprint
    fg=int(np.count_nonzero(mask))
    rows=[]
    for dx,dy in OFFSETS:
        expected=padded[1-dy:1-dy+h,1-dx:1-dx+w]
        rbb=int(np.count_nonzero(expected))
        intersection=int(np.count_nonzero(mask&expected))
        union=fg+rbb-intersection
        rows.append(dict(dx=dx,dy=dy,mask_pixels=fg,rbb_pixels=rbb,
                        intersection_pixels=intersection,union_pixels=union,iou=intersection/union if union else None))
    baseline=next(r["iou"] for r in rows if (r["dx"],r["dy"])==(0,0))
    for r in rows:
        r["delta_from_zero"]=r["iou"]-baseline if r["iou"] is not None and baseline is not None else None
    return rows


def offset_summary(rows):
    result=[]
    groups=defaultdict(list)
    for row in rows:
        groups[("all",row["dx"],row["dy"])].append(row)
        groups[(row["source_split"],row["dx"],row["dy"])].append(row)
    for (split,dx,dy),group in sorted(groups.items()):
        total=sum(r["union_pixels"] for r in group)
        stats=review.statistics(group,"iou")
        delta=review.statistics(group,"delta_from_zero")
        result.append(dict(source_split=split,dx=dx,dy=dy,patches=len(group),
                           finite_iou=stats["finite_count"],median_iou=stats["median"],
                           pooled_iou=sum(r["intersection_pixels"] for r in group)/total if total else None,
                           paired_patches=delta["finite_count"],median_paired_delta=delta["median"],
                           p05_paired_delta=delta["p05"],p95_paired_delta=delta["p95"]))
    return result


def context_rows(eligible, comps, links, measurements):
    """Conserve every RBB; use mask links as dependent annotation evidence."""
    by_detection=defaultdict(list)
    for link in links:
        by_detection[link["detection_id"]].append(link)
    per_patch=defaultdict(list)
    for e in eligible:
        per_patch[e["patch_id"]].append(e)
    context=[];centers=[]
    for pid,group in sorted(per_patch.items()):
        # Distances to other *annotated* RBB centers, including coincident ones.
        valid=[]
        for e in group:
            m=measurements[e["detection_id"]]
            x,y=m["derived_center_x_px"],m["derived_center_y_px"]
            if x is not None and y is not None and math.isfinite(x) and math.isfinite(y):
                valid.append((e["detection_id"],x,y))
        nearest={}
        for i,x,y in valid:
            nearest[i]=min((math.hypot(x-u,y-v) for j,u,v in valid if j!=i),default=None)
        for e in group:
            i=e["detection_id"]; rows=by_detection[i]
            components=[comps[r["component_id"]] for r in rows]
            merged=any(x["overlapping_rbbs"]>1 for x in components)
            fragmented=len(rows)>1
            m=measurements[i]
            x,y=m["derived_center_x_px"],m["derived_center_y_px"]
            if len(rows)==1 and not merged and x is not None and y is not None:
                cm=components[0]; link=rows[0]
                centers.append(dict(patch_id=pid,source_split=e["source_split"],detection_id=i,
                    component_id=cm["component_id"],link_status=link["status"],iou=link["iou"],
                    mask_minus_rbb_x_px=cm["center_x_px"]-x,mask_minus_rbb_y_px=cm["center_y_px"]-y))
            context.append(dict(patch_id=pid,source_split=e["source_split"],detection_id=i,
                mask_status=e["mask_status"],positive_component_links=len(rows),merged_component=merged,
                fragmented_rbb=fragmented,component_touches_boundary=any(x["touches_boundary"] for x in components),
                nearest_rbb_center_px=nearest.get(i),dimension_candidate=e["dimension_candidate"],
                axis_candidate=e["axis_candidate"],canonical_observation_id=None,
                context_status="dependent_native_annotation_evidence_unassociated"))
    return context,centers


def scene_plan(products, patch_links):
    """Prepare only catalogue records corroborated by the exact metadata snapshot.
    Names/UUIDs and sizes are snapshot evidence, not download guarantees.
    """
    supports=defaultdict(set)
    for row in patch_links:
        supports[row["scene_id"]].add(row["patch_id"])
    rows=[]
    for p in sorted(products,key=lambda p:p["scene_id"]):
        uid=size=online=None
        status="catalogue_identity_unverified"
        if (p["catalogue_status"]=="exact_name_unique" and p["catalogue_time_status"]=="name_time_consistent"
                and p["catalogue_identity_status"]=="name_time_and_available_identity_fields_consistent"):
            record=json.loads(p["catalogue_evidence_json"] or "{}")
            matches=record.get("matches",[])
            if len(matches)==1 and matches[0].get("name")==p["scene_id"]+".SAFE":
                match=matches[0]
                try:
                    uid=str(UUID(match["id"]))
                except (ValueError,TypeError,KeyError,AttributeError):
                    uid=None
                v=match.get("content_length")
                size=v if type(v) is int and v>0 else None
                v=match.get("online")
                online=v if type(v) is bool else None
            status=("exact_catalogue_product_planned" if uid and online is True else
                    "catalogue_product_not_confirmed_online" if uid else "invalid_catalogue_uuid_or_name")
        rows.append(dict(scene_id=p["scene_id"],platform=p["platform"],product_code=p["product_code"],
                         expected_polarizations=p["expected_polarizations"],candidate_patches=len(supports[p["scene_id"]]),
                         catalogue_status=p["catalogue_status"],catalogue_identity_status=p["catalogue_identity_status"],
                         cdse_uuid=uid,snapshot_content_bytes=size,snapshot_online=online,plan_status=status))
    # Do not present ambiguous reused UUIDs as distinct downloadable products.
    ids=Counter(r["cdse_uuid"] for r in rows if r["cdse_uuid"])
    for row in rows:
        if row["cdse_uuid"] and ids[row["cdse_uuid"]]>1:
            row["plan_status"]="conflicting_catalogue_uuid"
    return rows


def exact_candidates(root,path):
    path=ov.owned(root,path,c.FAMILY,direct=True)
    manifest=verify_manifest(path,c.SCHEMA)
    ident=manifest["identity"]
    require(ident["policy"]==c.POLICY,"Unsupported OSSDD candidate policy")
    require(set(manifest["counts"])==set(c.SPECS) and
            set(manifest["files"])=={n+".parquet" for n in c.SPECS}|{"summary.json","report.md"},
            "Candidate inventory differs")
    rp,rm=c.exact_review(root,ident["review"]["path"])
    require(ov.ref(root,rp)==ident["review"],"Candidate review changed")
    return path,manifest,rp,rm


def derive(root,component,geom,meta,tables):
    rows=lambda n: tables[n].to_pylist()
    patches=ov.indexed(component.read("patches").to_pylist(),"patch_id")
    files=ov.indexed(component.read("source_files").to_pylist(),"file_id")
    rasters=ov.indexed(component.read("rasters").to_pylist(),"file_id")
    ms=ov.indexed(geom.read().to_pylist(),"detection_id")
    rbbs=defaultdict(list)
    for d in component.read("detections").to_pylist():
        if d["annotation_kind"]=="rbb":
            rbbs[d["patch_id"]].append(d)
    extract=ov.owned(root,component.inputs["extracted_inventory"]["path"],("enhancements","ossdd","source"),direct=True)
    require(ov.ref(root,extract)==component.inputs["extracted_inventory"],"Extracted inventory changed")
    audits=ov.indexed(rows("mask_patches"),"patch_id")
    require(set(audits)==set(patches),"Mask patch coverage differs")
    offsets=[]
    for pid,p in progress(sorted(patches.items()),desc="Test native OSSDD mask offsets"):
        audit=audits[pid]
        if audit["mask_status"]!="verified_binary":
            continue
        f=files[p["mask_file_id"]];r=rasters[f["file_id"]]
        require(f["sha256"]==audit["mask_sha256"],"Mask lineage differs")
        path=ov.owned(root,extract/"files"/f["relative_path"],("enhancements","ossdd","source",extract.name,"files"))
        image,_=review_visuals.native_image(path,f["sha256"],r)
        mask=c.binary(image) if image is not None else None
        require(mask is not None,"Previously verified mask not readable")
        shift=offset_counts(mask,rbbs[pid])
        baseline=next(x for x in shift if (x["dx"],x["dy"])==(0,0))
        require((baseline["mask_pixels"],baseline["rbb_pixels"],baseline["intersection_pixels"],baseline["iou"])==
                (audit["foreground_pixels"],audit["rbb_union_pixels"],audit["intersection_pixels"],audit["union_iou"]),
                "Zero-offset baseline differs from candidate audit")
        offsets.extend(dict(x,patch_id=pid,source_split=p["source_split"]) for x in shift)
    context,centers=context_rows(rows("rbb_eligibility"),ov.indexed(rows("mask_components"),"component_id"),rows("mask_rbb_links"),ms)
    plan=scene_plan(meta.read("products").to_pylist(),meta.read("product_candidates").to_pylist())
    results=dict(offset_patches=offsets,signed_centers=centers,rbb_context=context,scene_plan=plan)
    tables_out={n:pa.Table.from_pylist(v,schema=SPECS[n]) for n,v in results.items()}
    stats=offset_summary(offsets)
    selected=[r for r in centers if r["link_status"]=="unique_mask_concordance"]
    def signed(sequence):
        return {field:review.statistics(sequence,field) for field in ("mask_minus_rbb_x_px","mask_minus_rbb_y_px")}
    ready=[p for p in plan if p["plan_status"]=="exact_catalogue_product_planned"]
    summary=dict(patches=len(patches),offset_evaluated_patches=len(offsets)//len(OFFSETS),
        rbb_context_rows=len(context),merged_component_rbbs=sum(x["merged_component"] for x in context),
        fragmented_rbbs=sum(x["fragmented_rbb"] for x in context),signed_center_links=len(centers),
        signed_center_statistics_by_split={split: signed(group) for split,group in review.grouping(centers)},
        high_concordance_signed_center_statistics=signed(selected),
        offset_pooled_iou_all={f"dx {r['dx']:+d} dy {r['dy']:+d}":r["pooled_iou"] for r in stats if r["source_split"]=="all"},
        scene_plan_status=dict(Counter(p["plan_status"] for p in plan)),planned_products=len(ready),
        planned_known_bytes=sum(p["snapshot_content_bytes"] or 0 for p in ready),
        planned_unknown_size_products=sum(p["snapshot_content_bytes"] is None for p in ready),
        accepted_associations=0,accepted_vessel_labels=0,verified_metric_measurements=0,published_benchmark_rows=0,
        scope="Offline sensitivity and dependent context evidence; no source association, correction, download or label promotion.")
    return tables_out,summary,stats


def csv_write(path,rows,fields):
    with path.open("w",encoding="utf-8",newline="") as out:
        w=csv.DictWriter(out,fieldnames=fields,lineterminator="\n");w.writeheader()
        w.writerows({k:json.dumps(v) if isinstance(v,list) else v for k,v in row.items()} for row in rows)


def build(root,candidate_path):
    root=acq.filesystem_root(Path(root))
    cp,cm,rp,rm=exact_candidates(root,candidate_path)
    parents=rm["identity"]
    component=ov.Component(root,parents["component"]["path"])
    geom=geometry.Catalog(root,parents["geometry"]["path"])
    assoc=association.Catalog(root,parents["association"]["path"])
    meta=metadata.Catalog(root,parents["metadata"]["path"])
    require(all(k.manifest["identity"]["component"]==parents["component"] for k in (geom,assoc,meta)) and
            all(assoc.manifest["identity"][k]==meta.manifest["identity"][k] for k in ("base_model","canonical")),
            "Final review upstream lineage differs")
    # Recompute every prior candidate relation, including mask source bytes.
    prior,prior_summary=c.derive(root,component,geom,rp)
    for name,t in prior.items():
        require(len(t)==cm["counts"][name] and pq.read_table(cp/(name+".parquet")).equals(t),
                "Candidate logical replay differs: "+name)
    require(read_json(cp/"summary.json")==prior_summary,"Candidate summary replay differs")
    ident=dict(schema=SCHEMA,candidates=ov.ref(root,cp),policy=POLICY,
        generator={p.name:source.sha256(p) for p in (Path(__file__),Path(c.__file__),Path(review_visuals.__file__),Path(geometry.__file__))},
        libraries=dict(numpy=np.__version__,pyarrow=pa.__version__,tifffile=tifffile.__version__,scipy=scipy.__version__))
    tables,summary,stats=derive(root,component,geom,meta,prior)
    parent=source.directory(root,*FAMILY,create=True);dest=parent/digest(ident)
    counts={n:len(t) for n,t in tables.items()}
    expected={n+".parquet" for n in tables}|{"summary.json","report.md","offset_summary.csv","scene_plan.csv"}
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]==counts and set(m["files"])==expected,"Final manifest differs")
        for n,t in tables.items():
            require(pq.read_table(path/(n+".parquet")).equals(t),"Final logical replay differs: "+n)
        require(read_json(path/"summary.json")==summary,"Final summary replay differs")
    require(ov.ref(root,cp)==ident["candidates"],"Candidate changed during final review")
    exact_candidates(root,cp)
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest);compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            for n,t in tables.items():
                pq.write_table(t,stage/(n+".parquet"),compression="zstd")
            write_json(stage/"summary.json",summary)
            csv_write(stage/"offset_summary.csv",stats,["source_split","dx","dy","patches","finite_iou","median_iou","pooled_iou","paired_patches","median_paired_delta","p05_paired_delta","p95_paired_delta"])
            csv_write(stage/"scene_plan.csv",tables["scene_plan"].to_pylist(),SPECS["scene_plan"].names)
            lines=["# OSSDD final offline research diagnostics","",
                   "The mask is rasterized RBB evidence, not independent hull truth. Offset hypotheses add signed dx/dy to box vertices; no correction or per-target optimization.",
                   "Merged, fragmented or absent mask overlap is not a missing-vessel label. Nearest RBB center distance is a contextual annotation-only proxy.",
                   "The scene plan is based on historical exact-name CDSE metadata; no downloads, credentials, SLC sibling inference or confirmed patch registration.","",
                   "## Aggregate counts","", "| Metric | Value |","| --- | ---: |"]
            lines.extend(f"| {k.replace('_',' ')} | {v:,} |" for k,v in summary.items() if type(v) is int)
            lines.extend(["","## Offset sensitivity (all splits)","","| dx | dy | Median IoU | Pooled IoU | Median paired delta |","| ---: | ---: | ---: | ---: | ---: |"])
            fmt=lambda v: "NULL" if v is None else f"{v:.6f}"
            lines.extend(f"| {r['dx']} | {r['dy']} | {fmt(r['median_iou'])} | {fmt(r['pooled_iou'])} | {fmt(r['median_paired_delta'])} |" for r in stats if r["source_split"]=="all")
            lines.extend(["","[Split-stratified offset summary](offset_summary.csv) · [Exact-name scene plan](scene_plan.csv)","","## Relations",""]+
                         [f"- [{n}.parquet]({n}.parquet): {len(t):,} rows" for n,t in tables.items()])
            (stage/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,counts=counts,
                files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage);acq.publish_directory(stage,dest)
        compare(dest)
    return dict(metrics=summary,digests=dict(final=source.sha256(dest/"manifest.json")),
                local=dict(final=acq.ordinary_path(dest),report=acq.ordinary_path(dest/"report.md"),
                           offsets=acq.ordinary_path(dest/"offset_summary.csv"),scene_plan=acq.ordinary_path(dest/"scene_plan.csv")))
