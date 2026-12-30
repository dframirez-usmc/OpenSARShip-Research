"""Read-only v0.23 follow-up of exact v0.22 spatial and context evidence."""
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np
from ..split_exports import digest, read_json, require
from ..runtime import counted_operation
from . import enrichment_inventory as inv, spatial_vtor as sv, snapshots, supplemental_verification as cv

SCHEMA="opensarship-sentinel1-enrichment-review-v1"
FAMILY=("enhancements","sentinel1","enrichment_review")
POLICY="Preserve queue rows; trace largest and every nonzero paired SLC separation; stratify unchanged context hypotheses; no accuracy or acceptance claims."
SPECS={
    "review_followup": "review_id:s source_ordinal:i dataset:s product_type:s scene_id:s raster_id:s observation_id:s patch_id:s reason:s baseline_status:s recovery_status:s selected_bands:i geographic_point_reviews:i component_path:s status:s",
    "slc_center_separations": "scene_id:s raster_id:s observation_id:s band_center_separation_m:f selected_bands:i geographic_point_reviews:i component_path:s",
    "slc_outlier_bands": "scene_id:s raster_id:s observation_id:s band_center_separation_m:f transform_id:s measurement_id:s measurement_sha256:s annotation_sha256:s swath:s polarization:s burst_index:i burst_local_line:f azimuth_time_utc:s source_x:f source_y:f latitude:f longitude:f interpolation_sensitivity_m:f tie_time_span_max_s:f coordinate_status:s exact_complex:b i_ncc:f q_ncc:f method:s orientation:s ncc:f peak_margin:f component_path:s",
    "context_search_strata": "stratum:s source_type:s target_type:s source_mode:s target_mode:s source_scene:s target_scene:s dataset:s polarization:s source_swath:s searches:i unique_searches:i scored_priors:i geographic_priors:i distinct_observations:i distinct_patches:i best_ncc_median:f status_counts_json:s",
    "context_prior_strata": "source_type:s target_type:s source_mode:s target_mode:s target_scene:s dataset:s polarization:s source_swath:s target_swath:s priors:i scored:i best_ncc_median:f peak_margin_median:f boundary_peaks:i source_affine_error_p95_m:f target_affine_error_p95_m:f status_counts_json:s",
}


def quantile(rows,key,q):
    values=[r[key] for r in rows if r.get(key) is not None and np.isfinite(r[key])]
    return float(np.percentile(values,q)) if values else None


def diagnostics(graph,queue,context,roster):
    raster=sv.index(graph.read("raster_evidence").to_pylist(),lambda r:r["raster_id"])
    patch=sv.index(graph.read("patch_evidence").to_pylist(),lambda r:r["patch_id"])
    transforms=sv.index(graph.read("transforms").to_pylist(),lambda r:r["transform_id"])
    measurements=sv.index(graph.read("measurements").to_pylist(),lambda r:r["measurement_id"])
    follow=[]
    for i,q in enumerate(queue):
        native=q["dataset"]=="opensarship"
        evidence=raster[q["raster_id"]] if native else patch[q["patch_id"]]
        require(q["scene_id"]==evidence["scene_id"],"Queue source scene differs")
        follow.append(dict(q,review_id=digest(["v0.22-review-row",i,q]),source_ordinal=i,
             baseline_status=evidence["baseline_status"] if native else evidence["registration_status"],
             recovery_status=evidence.get("recovery_status"),selected_bands=evidence["selected_bands"],
             geographic_point_reviews=evidence["geographic_point_reviews"],component_path=evidence["component_path"],
             status="retained_for_followup"))
    separations=[{k:r[k] for k in ("scene_id","raster_id","observation_id","band_center_separation_m","selected_bands","geographic_point_reviews","component_path")}
                 for r in raster.values() if r["dataset"]=="opensarship" and r["product_type"]=="SLC" and r["band_center_separation_m"] is not None]
    separations.sort(key=lambda r:(-r["band_center_separation_m"],r["raster_id"]))
    targets={r["raster_id"]:r for r in separations if r["band_center_separation_m"]>0}
    if separations:targets[separations[0]["raster_id"]]=separations[0]
    bands=[]
    for p in graph.read("coordinates").to_pylist():
        if p["dataset"]!="opensarship" or p["point_kind"]!="chip_center" or p["raster_id"] not in targets:continue
        t=transforms[p["transform_id"]];m=measurements[t["measurement_id"]]
        require(t["raster_id"]==p["raster_id"] and m["scene_id"]==p["scene_id"] and p["measurement_id"]==t["measurement_id"],"Outlier lineage differs")
        r=targets[p["raster_id"]]
        bands.append(dict(scene_id=p["scene_id"],raster_id=p["raster_id"],observation_id=p["observation_id"],
            band_center_separation_m=r["band_center_separation_m"],transform_id=t["transform_id"],measurement_id=t["measurement_id"],
            measurement_sha256=m["measurement_sha256"],annotation_sha256=m["annotation_sha256"],swath=m["swath"],
            polarization=t["polarization"],burst_index=p["burst_index"],burst_local_line=p["burst_local_line"],azimuth_time_utc=p["azimuth_time_utc"],
            source_x=p["source_x"],source_y=p["source_y"],latitude=p["latitude"],longitude=p["longitude"],interpolation_sensitivity_m=p["interpolation_sensitivity_m"],
            tie_time_span_max_s=p["tie_time_span_max_s"],coordinate_status=p["status"],exact_complex=t["exact_complex"],i_ncc=t["i_ncc"],q_ncc=t["q_ncc"],
            method=t["method"],orientation=t["orientation"],ncc=t["ncc"],peak_margin=t["peak_margin"],component_path=t["component_path"]))
    bands.sort(key=lambda r:(-r["band_center_separation_m"],r["raster_id"],r["polarization"],r["transform_id"]))
    require({r["raster_id"] for r in bands}==set(targets),"Missing outlier band evidence")
    sources={r["scene_id"]:r for r in roster}
    def group_fields(r):
        s,t=sources[r["source_scene_id"]],sources[r["target_scene_id"]]
        m=measurements[r["source_measurement_id"]]
        require(m["scene_id"]==s["scene_id"] and m["polarization"]==r["polarization"] and t["product_type"]==r["target_product_type"],"Context stratum lineage differs")
        return s["product_type"],t["product_type"],s["mode"],t["mode"],r["dataset"],r["polarization"],m["swath"]
    searches=context["searches"];candidates=context["candidates"]
    by_search=sv.index(searches,lambda r:r["search_id"]); prior_count=Counter(r["search_id"] for r in candidates)
    require(set(prior_count)<=set(by_search) and all(prior_count[r["search_id"]]==r["geographic_priors"] for r in searches),"Context prior counts differ")
    groups=defaultdict(list);pgroups=defaultdict(list)
    for r in searches:
        key=group_fields(r)
        groups[("mode_pair",*key,None,None)].append(r)
        groups[("scene_pair",*key,r["source_scene_id"],r["target_scene_id"])].append(r)
    for r in candidates:
        require(all(r[k]==by_search[r["search_id"]][k] for k in ("source_scene_id","target_scene_id","polarization","source_measurement_id")),"Context prior/search lineage differs")
        pgroups[(*group_fields(r),r["target_scene_id"],r["target_swath"])].append(r)
    def statuses(rows):return json.dumps(dict(sorted(Counter(r["status"] for r in rows).items())),sort_keys=True)
    strata=[]
    for k,rs in sorted(groups.items(),key=lambda item:repr(item[0])):
        scope,st,tt,sm,tm,ds,pol,sw,ss,ts=k
        strata.append(dict(stratum=scope,source_type=st,target_type=tt,source_mode=sm,target_mode=tm,source_scene=ss,target_scene=ts,dataset=ds,
            polarization=pol,source_swath=sw,searches=len(rs),unique_searches=sum(r["status"]=="unique_context_candidate" for r in rs),
            scored_priors=sum(r["scored_priors"] for r in rs),geographic_priors=sum(r["geographic_priors"] for r in rs),
            distinct_observations=len({r["observation_id"] for r in rs if r["observation_id"] is not None}),
            distinct_patches=len({r["patch_id"] for r in rs if r["patch_id"] is not None}),best_ncc_median=quantile(rs,"best_ncc",50),status_counts_json=statuses(rs)))
    priors=[]
    for k,rs in sorted(pgroups.items(),key=lambda item:repr(item[0])):
        st,tt,sm,tm,ds,pol,sw,ts,tw=k
        priors.append(dict(source_type=st,target_type=tt,source_mode=sm,target_mode=tm,target_scene=ts,dataset=ds,polarization=pol,source_swath=sw,target_swath=tw,
            priors=len(rs),scored=sum(r["best_ncc"] is not None for r in rs),best_ncc_median=quantile(rs,"best_ncc",50),peak_margin_median=quantile(rs,"peak_margin",50),
            boundary_peaks=sum(r["boundary"] is True for r in rs),source_affine_error_p95_m=quantile(rs,"source_affine_error_m",95),
            target_affine_error_p95_m=quantile(rs,"target_affine_error_m",95),status_counts_json=statuses(rs)))
    require(all(sum(r["searches"] for r in strata if r["stratum"]==scope)==len(searches) for scope in ("mode_pair","scene_pair")) and sum(r["priors"] for r in priors)==len(candidates),"Stratum accounting differs")
    tables=dict(review_followup=follow,slc_center_separations=separations,slc_outlier_bands=bands,context_search_strata=strata,context_prior_strata=priors)
    summary=dict(review_rows_preserved=len(follow),review_reasons=dict(sorted(Counter(r["reason"] for r in follow).items())),
                 slc_paired_rasters=len(separations),slc_nonzero_separation_rasters=sum(r["band_center_separation_m"]>0 for r in separations),
                 slc_max_band_center_separation_m=separations[0]["band_center_separation_m"] if separations else None,
                 outlier_band_rows=len(bands),context_searches=len(searches),context_priors=len(candidates),context_search_strata=len(strata),context_prior_strata=len(priors),
                 promoted_labels=0,verified_registrations=0,archive_payload_bytes=0)
    for t in ("GRD","SLC"):
        rs=[r for r in searches if r["target_product_type"]==t]
        summary[t]=dict(searches=len(rs),unique_searches=sum(r["status"]=="unique_context_candidate" for r in rs))
    return tables,summary


@counted_operation
def run(root,review_path):
    root,roster,parents,graph,rp,cp=inv.open_inputs(root,review_path)
    queue=sv.rows(rp,"review_queue")
    require(len(queue)==read_json(rp/"summary.json")["review_queue_rows"],"Closeout queue count differs")
    context={k:sv.rows(cp,k) for k in cv.SPECS}
    actual=cv.metrics(context);stored=read_json(cp/"summary.json")
    require(all(actual[k]==stored[k] for k in ("geographic_searches","valid_geographic_priors","scored_priors","unique_context_searches","dual_band_consistent")),"Context summary differs")
    tables,summary=diagnostics(graph,queue,context,roster)
    path,_=snapshots.publish(root,FAMILY,SCHEMA,dict(parents,policy=POLICY),SPECS,tables,summary,csv_tables=tuple(SPECS))
    require(all(sv.rows(path,n)==rows for n,rows in tables.items()) and read_json(path/"summary.json")==summary,"Enrichment review readback differs")
    return path,summary
