"""D39 evidence nominations, not promoted vessel labels or identities.

Join independent exact native source anchors and independently matched
supplemental context with prior raw detection containment. Explicitly
retain competing source evidence and target swath/burst disagreements.
"""
from collections import Counter, defaultdict

from ..runtime import counted_operation
from ..split_exports import digest, read_json, require
from . import (context_geometry_experiment as exp, native_common_height_recovery as rec,
    release_review as review, snapshots, spatial_vtor as sv, supplemental_verification as cv,
    terrain_reconciliation as tr)

FAMILY=("enhancements","sentinel1","enhanced_context_review")
SCHEMA="opensarship-sentinel1-enhanced-context-review-v1"
POLICY=("Preserve all common-height search groups and selected band hypotheses; require exact source "
        "raw transform, unique supported independent context in both polarizations, same target "
        "swath/burst, and prior raw detection containment sensitivity for tri-source nominations. "
        "No vessel-center equivalence, identity merge, coordinate/label transfer or golden promotion.")
GROUP="group_id:s target_scene_id:s source_scene_id:s dataset:s entity_id:s observation_id:s patch_id:s polarizations:s searches:i unique_context_bands:i offset_disagreement_m:f refined_center_separation_m:f context_band_status:s status:s"
BAND=("group_id:s search_id:s prior_id:s source_scene_id:s target_scene_id:s dataset:s entity_id:s observation_id:s patch_id:s polarization:s "
      "source_transform_id:s source_raster_id:s source_chip_sha256:s source_measurement_id:s source_measurement_sha256:s source_annotation_sha256:s "
      "target_measurement_id:s target_measurement_sha256:s target_annotation_sha256:s target_swath:s burst_index:i "
      "source_x:f source_y:f refined_x:f refined_y:f best_ncc:f peak_margin:f offset_east_m:f offset_north_m:f boundary:b "
      "projection_status:s context_status:s transition:s status:s")
LINK=("nomination_id:s source_scene_id:s target_scene_id:s observation_id:s native_raster_id:s patch_id:s detection_id:s annotation_kind:s "
      "native_group_id:s ossdd_group_id:s source_detection_candidates:i competing_observations:i "
      "same_target_measurement_bands:i max_context_offset_difference_m:f raw_detection_band_rows:i raw_exact_source_bands:i annotation_sha256:s "
      "status:s")
SPECS={"context_groups":GROUP,"context_bands":BAND,"tri_source_nominations":LINK}


def group_key(r):
    return (r["target_scene_id"],r["source_scene_id"],r["dataset"],
            r["source_raster_id"] if r["dataset"]=="opensarship" else r["patch_id"])


def band(g,search,chosen,transform,comp,gid):
    m=g.byid[search["source_measurement_id"]]
    require(all(transform[k]==search[sk] for k,sk in (("transform_id","source_transform_id"),("measurement_id","source_measurement_id"),
        ("measurement_sha256","source_measurement_sha256"),("scene_id","source_scene_id"),("raster_id","source_raster_id"),
        ("polarization","polarization"),("chip_sha256","source_chip_sha256"))),"Context source transform lineage differs")
    require(m["scene_id"]==search["source_scene_id"] and m["measurement_sha256"]==search["source_measurement_sha256"],
            "Context source measurement differs")
    data=dict(group_id=gid,entity_id=group_key(search)[-1],source_annotation_sha256=m["annotation_sha256"],
         projection_status=comp["zero_projection_status"],context_status=search["status"],transition=comp["transition"])
    fields=("search_id","source_scene_id","target_scene_id","dataset","observation_id","patch_id","polarization","source_transform_id",
            "source_raster_id","source_chip_sha256","source_measurement_id","source_measurement_sha256","source_x","source_y")
    data.update({k:search[k] for k in fields})
    if chosen is None:return dict(data,status="no_unique_context")
    require(all(chosen[k]==search[k] for k in fields) and chosen["prior_id"]==search["chosen_prior_id"] and
        chosen["status"]=="context_concordance_candidate" and search["status"]=="unique_context_candidate","Chosen context lineage differs")
    target=g.byid[chosen["target_measurement_id"]]
    require(target["scene_id"]==chosen["target_scene_id"] and target["polarization"]==chosen["polarization"] and
        target["measurement_sha256"]==chosen["target_measurement_sha256"] and target["swath"]==chosen["target_swath"],
        "Context target measurement differs")
    data.update({k:chosen[k] for k in ("prior_id","target_measurement_id","target_measurement_sha256","target_swath","burst_index",
        "refined_x","refined_y","best_ncc","peak_margin","offset_east_m","offset_north_m","boundary")})
    data["target_annotation_sha256"]=target["annotation_sha256"]
    exact=transform["exact_complex"] is True if transform["product_type"]=="SLC" else transform["exact_pixel_fraction"]==1
    valid=(exact and comp["zero_projection_status"] in ("geographic_prior_candidate","multiple_geographic_priors") and
           search["geographic_priors"]==search["scored_priors"] and search["high_priors"]==1 and chosen["boundary"] is False and
           chosen["best_ncc"]>=cv.MIN_NCC and chosen["peak_margin"]>=cv.MIN_MARGIN)
    return dict(data,status="exact_source_unique_context_candidate" if valid else "source_or_context_support_review")


def context_groups(g,searches,candidates,consistency,comparisons):
    lookup=sv.index(candidates,lambda r:r["prior_id"]);cmp=sv.index(comparisons,lambda r:r["search_id"])
    transforms=sv.index(g.graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    bs=defaultdict(list)
    for s in searches:bs[group_key(s)].append(s)
    require(len(bs)==len(consistency) and set(cmp)=={s["search_id"] for s in searches},"Context review coverage differs")
    groups=[];bands=[]
    for c in consistency:
        key=tuple(c[k] for k in ("target_scene_id","source_scene_id","dataset","entity_id"));ss=bs[key]
        require(len(ss)==c["searches"],"Context group search count differs")
        gid=digest(["d39-context-group",*key]);rr=[]
        for s in ss:
            chosen=lookup[s["chosen_prior_id"]] if s["status"]=="unique_context_candidate" else None
            rr.append(band(g,s,chosen,transforms[s["source_transform_id"]],cmp[s["search_id"]],gid))
        target_geometry={(b.get("target_swath"),b.get("burst_index")) for b in rr}
        source_ids={b["source_measurement_id"] for b in rr}
        good=(c["status"]=="dual_band_context_consistency_candidate" and len(rr)==len(source_ids)==2 and
             {r["polarization"] for r in rr} in ({"VV","VH"},{"HH","HV"}) and
             all(r["status"]=="exact_source_unique_context_candidate" for r in rr))
        status=("dual_band_same_target_support_candidate" if good and len(target_geometry)==1 else
               "dual_band_target_swath_or_burst_review" if good else "context_group_review")
        obs={s["observation_id"] for s in ss};patch={s["patch_id"] for s in ss}
        require(len(obs)==len(patch)==1,"Context entity provenance differs")
        groups.append(dict(c,group_id=gid,observation_id=next(iter(obs)),patch_id=next(iter(patch)),
            context_band_status=c["status"],status=status))
        bands.extend(rr)
    return exp.typed(groups,GROUP),exp.typed(bands,BAND)


def tri_source(groups,bands,pairs,observations,evidence):
    """AABB and RBB remain separate witnesses; never match their row indices."""
    eligible=defaultdict(dict);by=defaultdict(dict);raw=defaultdict(list);competitors=defaultdict(set)
    for g in groups:
        if g["status"]=="dual_band_same_target_support_candidate":
            eligible[g["source_scene_id"],g["dataset"],g["entity_id"]][g["target_scene_id"]]=g
    ids={g["group_id"] for g in groups if g["status"]=="dual_band_same_target_support_candidate"}
    for b in bands:
        if b["group_id"] not in ids:continue
        require(b["polarization"] not in by[b["group_id"]],"Duplicate selected polarization")
        by[b["group_id"]][b["polarization"]]=b
    def key(r):return (r["scene_id"],r["patch_id"],r["observation_id"],r["native_raster_id"],r["annotation_kind"])
    obs=sv.index(observations,key)
    for e in evidence:
        raw[(*key(e),e["detection_id"])].append(e)
    for p in pairs:
        if p["stable_dual_band"]:
            competitors[p["scene_id"],p["patch_id"],p["annotation_kind"],p["detection_id"]].add(p["observation_id"])
    out=[]
    for p in pairs:
        if not p["stable_dual_band"]:continue
        k=key(p);o=obs[k]
        left=eligible[p["scene_id"],"opensarship",p["native_raster_id"]]
        right=eligible[p["scene_id"],"ossdd",p["patch_id"]]
        for target in sorted(left.keys()&right.keys()):
            a,b=left[target],right[target]
            require(a["observation_id"]==p["observation_id"] and b["patch_id"]==p["patch_id"],"Tri-source provenance differs")
            aa,bb=by[a["group_id"]],by[b["group_id"]];matches=0;ds=[]
            for pol in sorted(aa.keys()&bb.keys()):
                x,y=aa[pol],bb[pol]
                if (x["source_measurement_id"],x["target_measurement_id"],x["burst_index"])==(y["source_measurement_id"],y["target_measurement_id"],y["burst_index"]):
                    matches+=1;ds.append(((x["offset_east_m"]-y["offset_east_m"])**2+(x["offset_north_m"]-y["offset_north_m"])**2)**.5)
            rr=raw[(*k,p["detection_id"])]
            stable=[r for r in rr if r["raw_zero_inside"] is True and r["raw_one_inside"] is True]
            hashes={r["annotation_sha256"] for r in stable}
            pols={r["polarization"] for r in stable}
            require(len(rr)==p["band_rows"] and len(hashes)==1 and
                    ({"VV","VH"}<=pols or {"HH","HV"}<=pols),
                    "Raw detection containment lineage differs")
            linked=set()
            for r in stable:
                pol=r["polarization"]
                if pol not in aa or pol not in bb:continue
                x,y=aa[pol],bb[pol]
                if (r["measurement_id"]==x["source_measurement_id"]==y["source_measurement_id"] and
                    r["measurement_sha256"]==x["source_measurement_sha256"]==y["source_measurement_sha256"] and
                    r["native_raster_id"]==x["source_raster_id"] and r["ossdd_raster_id"]==y["source_raster_id"]):
                    linked.add(pol)
            n=len(competitors[p["scene_id"],p["patch_id"],p["annotation_kind"],p["detection_id"]])
            status=("competing_source_detection_review" if o["stable_dual_band_detections"]!=1 or n!=1 else
                    "raw_source_lineage_review" if len(linked)!=2 else
                    "target_measurement_or_offset_review" if matches!=2 or max(ds)>2*cv.STEP else
                    "tri_source_localized_vessel_review_candidate")
            out.append(dict(nomination_id=digest(["d39-tri-source-review",*k,p["detection_id"],target]),source_scene_id=p["scene_id"],
                target_scene_id=target,observation_id=p["observation_id"],native_raster_id=p["native_raster_id"],patch_id=p["patch_id"],
                detection_id=p["detection_id"],annotation_kind=p["annotation_kind"],native_group_id=a["group_id"],ossdd_group_id=b["group_id"],
                source_detection_candidates=o["stable_dual_band_detections"],competing_observations=n,same_target_measurement_bands=matches,
                max_context_offset_difference_m=max(ds) if ds else None,raw_detection_band_rows=len(rr),raw_exact_source_bands=len(linked),annotation_sha256=next(iter(hashes)),status=status))
    return exp.typed(out,LINK)


@counted_operation
def run(root,comparison):
    g,p,m=rec.open_comparison(root,comparison)
    ts={k:tr.relation(p,m,k) for k in ("searches","candidates","band_consistency","search_comparison")}
    require(len(ts["searches"])==len(g.baseline) and {r["search_id"] for r in ts["searches"]}==set(g.baseline),
            "Full comparison search roster differs")
    require(list(cv.consistency(ts["searches"]))==ts["band_consistency"],"Band consistency replay differs")
    q,qm=exp.open_parent(g.root,g.parents["review"],review.FAMILY,review.SCHEMA,review.POLICY)
    d={k:sv.rows(q,k) for k in ("detection_pairs","observation_review","detection_evidence")}
    require(all(len(v)==qm["counts"][k] for k,v in d.items()),"Prior raw detection coverage differs")
    groups,bands=context_groups(g,ts["searches"],ts["candidates"],ts["band_consistency"],ts["search_comparison"])
    links=tri_source(groups,bands,d["detection_pairs"],d["observation_review"],d["detection_evidence"])
    tables=dict(context_groups=groups,context_bands=bands,tri_source_nominations=links)
    s=dict(context_groups=len(groups),context_searches=len(bands),group_status=dict(Counter(r["status"] for r in groups)),
        group_dataset_counts=dict(Counter(r["dataset"] for r in groups if r["status"]=="dual_band_same_target_support_candidate")),
        tri_source_nominations=len(links),tri_source_status=dict(Counter(r["status"] for r in links)),
        distinct_tri_source_observations=len({r["observation_id"] for r in links if r["status"]=="tri_source_localized_vessel_review_candidate"}),
        verified_vessel_associations=0,promoted_labels=0,downloaded_bytes=0)
    out,_=snapshots.publish(g.root,FAMILY,SCHEMA,dict(comparison=rec.ov.ref(g.root,p),review=g.parents["review"],spatial_vtor=g.graph.ref,policy=POLICY),
        SPECS,tables,s,csv_tables=tuple(SPECS))
    require(all(sv.rows(out,k)==v for k,v in tables.items()) and read_json(out/"summary.json")==s,"Enhanced candidate readback differs")
    return out,s
