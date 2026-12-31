"""Complete historical wind/current retrieval and observation-level candidate vectors.

Verified v1 pilot receipt/component reuse; bounded planned transfer scope; no
wet-cell substitution, label promotion, or inference of vessel motion.
"""
from collections import Counter, defaultdict
import math
from pathlib import Path

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import require
from . import environment_context as env, environment_pilot as pilot, snapshots, spatial_vtor as sv

FAMILY=("enhancements","sentinel1","environment_corpus")
SCHEMA="opensarship-sentinel1-environment-corpus-v1"
POLICY=("Complete immutable plan scope; nearest native cell, exact UTC hour or component-linear interpolation "
        "between same-cell bracketing hours within 1h, otherwise nearest valid sample within 1h explicitly; "
        "4h-only observations are review diagnostics, not primary estimates. No spatial fill, uncertainty "
        "inference, canonical changes or label promotion.")
BUDGET=100_000_000_000
REQUEST_SPEC=("request_id:s provider:s dataset:s dataset_version:s component_path:s component_sha256:s "
              "retained_bytes:i preflight_bytes:i target_observations:i rows:i valid_vectors:i")
VECTOR_SPEC=("observation_id:s position_id:s scene_id:s provider:s dataset:s dataset_version:s "
             "latitude:f longitude:f target_utc:s time_basis:s direction_convention:s "
             "request_count:i sample_rows:i valid_samples_1h:i valid_samples_4h:i valid_grid_cells_4h:i "
             "nearest_request_id:s nearest_sample_utc:s nearest_delta_seconds:f nearest_m_s:f "
             "nearest_direction_deg:f nearest_grid_latitude:f nearest_grid_longitude:f "
             "lower_request_id:s lower_utc:s upper_request_id:s upper_utc:s grid_latitude:f grid_longitude:f "
             "eastward_m_s:f northward_m_s:f speed_m_s:f direction_deg:f "
             "speed_min_4h_m_s:f speed_max_4h_m_s:f max_vector_delta_4h_m_s:f status:s")
COVERAGE_SPEC=("observation_id:s position_id:s scene_id:s time_basis:s "
               "era5_status:s globcurrent_status:s wind_primary:b current_primary:b both_primary:b")
SPECS=dict(requests=REQUEST_SPEC,observation_vectors=VECTOR_SPEC,observation_coverage=COVERAGE_SPEC)
PRIMARY={"exact_hour","same_cell_temporal_interpolation","nearest_within_1h"}


def typed(row,spec):
    return {k:row.get(k) for k in (f.split(":")[0] for f in spec.split())}


def cell(r):
    return r["grid_latitude"],r["grid_longitude"]


def rank(r):
    # Nearest first; prefer earlier sample on a tie, then stable request id.
    return abs(r["delta_seconds"]),r["delta_seconds"],r["request_id"]


def vector(t,provider,version,rows,request_ids):
    """One candidate with explicit time/space support; no bearing interpolation."""
    base=dict(observation_id=t["observation_id"],position_id=t["position_id"],scene_id=t["scene_id"],
        provider=provider,dataset=env.PROVIDERS[provider]["dataset"],dataset_version=version,
        latitude=t["latitude"],longitude=t["longitude"],target_utc=t["sample_time_utc"],time_basis=t["time_basis"],
        direction_convention="wind_from_true_north" if provider=="era5" else "current_toward_true_north",
        request_count=len(request_ids),sample_rows=len(rows))
    require({r["request_id"] for r in rows}==set(request_ids),"Environmental sample roster differs")
    seen=set()
    for r in rows:
        require(all(r[k]==base[k] for k in ("observation_id","position_id","scene_id","provider","dataset",
            "dataset_version","target_utc","direction_convention")),"Environmental sample lineage differs")
        if r["sample_utc"] is not None:
            # Each tile/day owns disjoint hours. Never count overlapping records twice.
            require(r["sample_utc"] not in seen,"Duplicate environmental observation hour")
            seen.add(r["sample_utc"])
            require(abs(r["delta_seconds"])<=14400 and r["within_1h"]==(abs(r["delta_seconds"])<=3600),
                "Environmental sample window differs")
    valid=[r for r in rows if r["status"]=="environment_vector_candidate"]
    near=[r for r in valid if r["within_1h"]]
    base.update(valid_samples_1h=len(near),valid_samples_4h=len(valid),valid_grid_cells_4h=len({cell(r) for r in valid}))
    if not valid:
        base["status"]="no_valid_vector" if request_ids else "no_reported_sar_center"
        return typed(base,VECTOR_SPEC)
    n=min(valid,key=rank)
    base.update(nearest_request_id=n["request_id"],nearest_sample_utc=n["sample_utc"],
        nearest_delta_seconds=n["delta_seconds"],nearest_m_s=n["speed_m_s"],nearest_direction_deg=n["direction_deg"],
        nearest_grid_latitude=n["grid_latitude"],nearest_grid_longitude=n["grid_longitude"],
        speed_min_4h_m_s=min(r["speed_m_s"] for r in valid),speed_max_4h_m_s=max(r["speed_m_s"] for r in valid))
    if not near:
        base["status"]="only_within_4h_review"
        return typed(base,VECTOR_SPEC)
    before=[r for r in near if r["delta_seconds"]<0]
    after=[r for r in near if r["delta_seconds"]>0]
    a=b=n
    if n["delta_seconds"]==0:
        status="exact_hour"
    elif before and after and cell(min(before,key=rank))==cell(min(after,key=rank)):
        a,b=min(before,key=rank),min(after,key=rank)
        status="same_cell_temporal_interpolation"
    else:
        status="nearest_within_1h"
    weight=-a["delta_seconds"]/(b["delta_seconds"]-a["delta_seconds"]) if a is not b else 0.
    u=float(a["eastward_m_s"]+weight*(b["eastward_m_s"]-a["eastward_m_s"]))
    v=float(a["northward_m_s"]+weight*(b["northward_m_s"]-a["northward_m_s"]))
    speed,direction=pilot.velocity(u,v,provider)
    base.update(status=status,lower_request_id=a["request_id"],lower_utc=a["sample_utc"],
        upper_request_id=b["request_id"],upper_utc=b["sample_utc"],grid_latitude=a["grid_latitude"],
        grid_longitude=a["grid_longitude"],eastward_m_s=u,northward_m_s=v,speed_m_s=speed,direction_deg=direction,
        max_vector_delta_4h_m_s=max(math.hypot(r["eastward_m_s"]-u,r["northward_m_s"]-v) for r in valid))
    return typed(base,VECTOR_SPEC)


def aggregate(targets,providers,versions,samples,links):
    by=defaultdict(list);requests=defaultdict(list)
    for r in samples:by[r["observation_id"],r["provider"]].append(r)
    for link in links:
        if link["provider"] in providers:
            requests[link["observation_id"],link["provider"]].append(link["request_id"])
    require(set(by)==set(requests),"Environmental corpus sample/link coverage differs")
    vectors=[];coverage=[]
    for t in targets:
        o=t["observation_id"];statuses={}
        for p in providers:
            r=vector(t,p,versions[p],by[o,p],requests[o,p])
            statuses[p]=r["status"];vectors.append(r)
        w=None if "era5" not in statuses else statuses["era5"] in PRIMARY
        c=None if "globcurrent" not in statuses else statuses["globcurrent"] in PRIMARY
        coverage.append(dict(observation_id=o,position_id=t["position_id"],scene_id=t["scene_id"],time_basis=t["time_basis"],
            era5_status=statuses.get("era5"),globcurrent_status=statuses.get("globcurrent"),
            wind_primary=w,current_primary=c,both_primary=w and c if w is not None and c is not None else None))
    return vectors,coverage


@counted_operation
def run(root,plan_path,*,provider="both",version=None,mode="preview",downloader=pilot.download):
    require(mode in ("preview","download","assemble"),"Invalid environmental corpus mode")
    require(provider in (*env.PROVIDERS,"both"),"Unknown provider")
    root=acq.filesystem_root(Path(root));p,t=pilot.read_plan(root,plan_path)
    # Bound the complete plan (including the other provider if run separately)
    # before any API request. Marine's transfer cap is an estimate, not a hard
    # network counter. The retained per-request file cap is checked exactly.
    cap=len(t["requests"])*pilot.LIMIT
    require(cap<=BUDGET and all(0<r["estimated_field_bytes"]<=pilot.LIMIT for r in t["requests"]),
        "Environmental full-plan cap exceeds 100 GB or request cap; review plan before download")
    providers=tuple(sorted(env.PROVIDERS)) if provider=="both" else (provider,)
    versions={k:pilot.provider_version(k,version) for k in providers}
    selected=[r for r in t["requests"] if r["provider"] in providers]
    cached=set();preflight=0;retained=0
    for r in selected:
        parents,cache=pilot.request_cache(root,p,r,versions[r["provider"]])
        if cache.exists():
            receipt=pilot.verified_receipt(cache,parents);cached.add(r["request_id"])
            retained+=receipt["bytes"];preflight+=receipt["transfer"]["preflight_bytes"]
    preview=dict(observations=len(t["observation_targets"]),requests=len(selected),cached_requests=len(cached),
        missing_requests=len(selected)-len(cached),estimated_field_bytes=sum(r["estimated_field_bytes"] for r in selected),
        full_plan_request_cap_bytes=cap,full_plan_with_retry_cap_bytes=2*cap,cached_retained_bytes=retained,cached_preflight_bytes=preflight,downloaded_bytes=0)
    if mode=="preview":return None,preview
    require(mode!="assemble" or len(cached)==len(selected),
        f"Offline assembly requires all requests: {len(cached)}/{len(selected)} cached; use --download to resume")
    require(mode!="download" or len(cached)==len(selected) or 2*cap<=BUDGET,
        "Environmental full-plan cap including deferred retries exceeds 100 GB; review plan before download")
    target={r["observation_id"]:r for r in t["observation_targets"]}
    by=defaultdict(list)
    for link in t["request_targets"]:
        by[link["request_id"]].append(target[link["observation_id"]])
    # Match the v1 pilot target order for exact artifact reuse.
    for rs in by.values():rs.sort(key=lambda r:r["observation_id"])
    samples=[];components=[];receipts=[];new_bytes=0;new_count=0
    results={};failed=[]
    def attempt(r):
        v=versions[r["provider"]]
        try:
            out,s=pilot.run_request(root,p,r,by[r["request_id"]],v,acquire=mode=="download",downloader=downloader)
            require(out is not None,"Missing environmental subset")
            parents,cache=pilot.request_cache(root,p,r,v);receipt=pilot.verified_receipt(cache,parents)
        except pilot.ProviderRequestError:
            if mode!="download":raise
            return False
        except (ValueError,OSError,KeyError) as exc:
            raise ValueError(f"Request {r['request_id']} ({r['provider']}, {r['day']}) stopped; verified completed subsets retained. {exc}") from None
        results[r["request_id"]]=(out,s,receipt,v)
        return True
    for r in progress(selected,desc="Historical environment requests",quiet=(mode=="assemble" or len(cached)==len(selected))):
        if not attempt(r):failed.append(r)
    remaining=[]
    for r in progress(failed,desc="Deferred environment retries",quiet=False):
        if not attempt(r):remaining.append(r["request_id"])
    require(not remaining,f"{len(remaining)} provider requests failed after deferred retry; verified completed subsets retained. "
        "Resume --download after checking service/account/terms: "+", ".join(remaining))
    # Preserve original request order, independent of the retry schedule.
    for r in selected:
        out,s,receipt,v=results[r["request_id"]]
        ref=ov.ref(root,out);components.append(ref)
        samples.extend(sv.rows(out,"samples"))
        receipts.append(dict(request_id=r["request_id"],provider=r["provider"],dataset=r["dataset"],dataset_version=v,
            component_path=ref["path"],component_sha256=ref["sha256"],retained_bytes=receipt["bytes"],
            preflight_bytes=receipt["transfer"]["preflight_bytes"],target_observations=s["target_observations"],
            rows=s["rows"],valid_vectors=s["valid_vectors"]))
        new_bytes+=s["downloaded_bytes"];new_count+=int(s["downloaded_bytes"]>0)
    vectors,coverage=aggregate(t["observation_targets"],providers,versions,samples,t["request_targets"])
    summary=dict(observations=len(coverage),requests=len(receipts),hourly_rows=len(samples),
        retained_bytes=sum(r["retained_bytes"] for r in receipts),preflight_bytes=sum(r["preflight_bytes"] for r in receipts),
        both_primary=sum(r["both_primary"] is True for r in coverage) if provider=="both" else None,
        providers={k:dict(primary=sum(r["provider"]==k and r["status"] in PRIMARY for r in vectors),
            within_4h=sum(r["provider"]==k and r["valid_samples_4h"]>0 for r in vectors),
            status=dict(Counter(r["status"] for r in vectors if r["provider"]==k))) for k in providers},
        promoted_labels=0)
    tables=dict(requests=receipts,observation_vectors=vectors,observation_coverage=coverage)
    out,_=snapshots.publish(root,FAMILY,SCHEMA,dict(plan=ov.ref(root,p),request_components=components,
        versions=versions,policy=POLICY),SPECS,tables,summary,csv_tables=tuple(SPECS))
    require(all(sv.rows(out,k)==v for k,v in tables.items()),"Environmental corpus readback differs")
    return out,dict(summary,downloaded_bytes=new_bytes,reused_requests=len(receipts)-new_count,downloaded_requests=new_count,retried_requests=len(failed))
