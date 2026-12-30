"""Metadata-only acquisition-sibling discovery, never automatic vessel transfer.

Catalogue grouping uses complete platform/mode/orbit/data-take identity. Temporal
overlap and polarization are nomination evidence, not proof of spatial coverage.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from .. import acquisition as acq
from ..ossdd import cdse as prior
from ..products import SENTINEL1_PATTERN, PRODUCT_TYPE_MAP, POLARIZATION_MAP
from ..runtime import counted_operation, progress
from ..split_exports import digest, require
from . import bulk, cdse, snapshots
from .planning import stamp

SCHEMA = "opensarship-sentinel1-sibling-discovery-v1"
POLICY = "same-platform-mode-orbit-take; positive sensing overlap; no label transfer"
MAX_ROWS = 100


def fields(name):
    m = SENTINEL1_PATTERN.fullmatch(name)
    require(m is not None, "Expected complete Sentinel-1 scene name")
    return m


def group_key(name):
    m = fields(name)
    return tuple(m[k] for k in ("satellite", "acquisition_mode", "absolute_orbit", "data_take_id"))


def groups(roster):
    result = defaultdict(list)
    for row in roster:
        result[group_key(row["scene_id"])].append(row)
    return dict(sorted(result.items()))


def query(key, rows):
    # Limit to the envelope of the canonical intervals, not the entire orbit.
    # Padding covers the truncation of timestamps in product names and short
    # GRD/SLC slice-boundary differences; no nearest-neighbor matching.
    require(rows and all(group_key(r["scene_id"]) == key for r in rows), "Invalid data take group")
    sat, mode, orbit, take = key
    starts = [stamp(fields(r["scene_id"])["start_time"]) for r in rows]
    ends = [stamp(fields(r["scene_id"])["stop_time"]) for r in rows]
    start = (min(starts)-timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stop = (max(ends)+timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    clause = (f"Collection/Name eq 'SENTINEL-1' and startswith(Name,'{sat}_{mode}_') "
              f"and contains(Name,'_{orbit}_{take}_') and ContentDate/Start lt {stop} "
              f"and ContentDate/End gt {start}")
    return prior.ENDPOINT+"?"+urlencode({"$filter":clause,"$expand":"Attributes","$top":str(MAX_ROWS)})


def catalogue_footprint(item):
    """Retain only bounded numeric GeoJSON polygons; no provider asset URLs."""
    g=item.get("GeoFootprint")
    if not isinstance(g,dict) or g.get("type") not in ("Polygon","MultiPolygon"):
        return None
    coordinates=g.get("coordinates")
    polygons=[coordinates] if g["type"]=="Polygon" else coordinates
    if not isinstance(polygons,list) or not polygons:
        return None
    count=0
    for polygon in polygons:
        if not isinstance(polygon,list) or not polygon:
            return None
        for ring in polygon:
            if not isinstance(ring,list) or len(ring)<4 or ring[0]!=ring[-1]:
                return None
            for point in ring:
                count+=1
                if count>5000 or not isinstance(point,list) or len(point)!=2 or not all(
                    type(v) in (int,float) and math.isfinite(v) for v in point) or not(-180<=point[0]<=180 and -90<=point[1]<=90):
                    return None
    return dict(type=g["type"],coordinates=coordinates)


def bbox(geo):
    if not geo:
        return None
    polygons=[geo["coordinates"]] if geo["type"]=="Polygon" else geo["coordinates"]
    points=[p for polygon in polygons for ring in polygon for p in ring]
    xs=[p[0] for p in points];ys=[p[1] for p in points]
    if max(xs)-min(xs)>180:  # antimeridian: do not compare naive bounding boxes
        return None
    return min(xs),min(ys),max(xs),max(ys)


def envelope_overlap(a,b):
    a,b=bbox(a),bbox(b)
    if a is None or b is None:
        return None
    return max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])


def normalize_group(key, raw):
    """Never follow pagination/asset URLs; an incomplete group is not eligible."""
    obj = json.loads(raw)
    require(isinstance(obj,dict) and isinstance(obj.get("value"),list), "Invalid group response")
    values = obj["value"]
    require(len(values)<=MAX_ROWS, "Catalogue group exceeds row cap")
    names = defaultdict(list)
    ignored = 0
    for item in values:
        require(isinstance(item,dict), "Invalid group catalogue entry")
        name = item.get("Name")
        name = name[:-5] if isinstance(name,str) and name.endswith(".SAFE") else ""
        m = SENTINEL1_PATTERN.fullmatch(name)
        if m is None or m["processing_level"]!="1" or m["product_class"]!="S":
            ignored += 1
            continue
        require(group_key(name)==key, "Catalogue returned different Level-1 acquisition identity")
        names[name].append(item)
    # Reuse the exact-name normalizer on the per-name subset, with an explicit
    # group response SHA recorded separately. Do not pick among duplicate names.
    records = [cdse.normalize_exact(name, json.dumps({"value":items},allow_nan=False).encode())
               for name,items in sorted(names.items())]
    for rec in records:
        items=names[rec["scene_id"]]
        rec["geo_footprint"]=catalogue_footprint(items[0]) if len(items)==1 else None
    incomplete = any(obj.get(k) for k in ("@odata.nextLink","@OData.nextLink"))
    return dict(status="incomplete_paginated_response" if incomplete else "complete",
                response_sha256=hashlib.sha256(raw).hexdigest(),returned_rows=len(values),
                ignored_nonstandard_level1=ignored,records=records)


def lookup_group(key, rows, fetcher=cdse.fetch_catalogue, sleep=time.sleep):
    url = query(key,rows)
    for attempt in range(3):
        try:
            result = normalize_group(key,fetcher(url))
            break
        except HTTPError as exc:
            status = f"http_{exc.code}"
            if exc.code not in cdse.RETRYABLE:
                break
        except (URLError, TimeoutError, OSError):
            status = "network_unavailable"
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            status = "invalid_catalogue_response"
            break
        if attempt<2:
            sleep(2**attempt)
    else:
        result = None
    if "result" not in locals() or result is None:
        result = dict(status=status,response_sha256=None,returned_rows=0,ignored_nonstandard_level1=0,records=[])
    return dict(group_key=list(key),query=url,queried_utc=cdse.now(),**result)


def correspondence(source, candidate):
    a,b = fields(source),fields(candidate)
    sa,ea,sb,eb = (stamp(m[k]) for m in (a,b) for k in ("start_time","stop_time"))
    overlap = max(0.,(min(ea,eb)-max(sa,sb)).total_seconds())
    duration = (ea-sa).total_seconds()
    fraction = overlap/duration if duration>0 else 0.
    source_pols=set(POLARIZATION_MAP[a["polarization_code"]])
    candidate_pols=set(POLARIZATION_MAP[b["polarization_code"]])
    opposite=PRODUCT_TYPE_MAP[a["product_code"]]!=PRODUCT_TYPE_MAP[b["product_code"]]
    if overlap<=0:
        relation="no_temporal_overlap"
    elif source_pols!=candidate_pols:
        relation="polarization_review"
    elif opposite:
        relation="complementary_level1_high_overlap" if fraction>=.90 else "complementary_level1_partial_overlap"
    elif a["product_code"]!=b["product_code"]:
        relation="alternate_grd_resolution"
    else:
        relation="same_type_slice_or_reprocessing_review"
    return dict(overlap_seconds=overlap,source_time_fraction=fraction,
                polarization_match=source_pols==candidate_pols,relation=relation)


SPECS = {
    "groups":"group_key:s canonical_products:i canonical_grd:i canonical_slc:i status:s response_sha256:s returned_rows:i",
    "candidates":"scene_id:s uuid:s group_key:s product_type:s product_code:s status:s priority:s catalogue_bytes:i canonical_member:b potential_canonical_observation_links:i",
    "candidate_links":"scene_id:s canonical_scene_id:s uuid:s canonical_observations:i overlap_seconds:f source_time_fraction:f polarization_match:b catalogue_envelope_overlap:b relation:s label_transfer_status:s",
}


def propose(plan, results):
    known={r["scene_id"]:r for r in plan["rows"]}
    grouped=groups(plan["rows"])
    require([tuple(r["group_key"]) for r in results]==list(grouped),"Group query coverage differs")
    existing_uuid={c["record"]["id"]:c["scene_id"] for c in plan["records"] if c["status"]=="eligible"}
    discovered=defaultdict(set)
    for g in results:
        for r in g["records"]:
            if r["status"]=="eligible":
                discovered[r["record"]["id"]].add(r["scene_id"])
    relations={k:[] for k in SPECS}
    for g in results:
        key=tuple(g["group_key"]); source_rows=grouped[key]; key_text=":".join(key)
        relations["groups"].append(dict(group_key=key_text,canonical_products=len(source_rows),
            canonical_grd=sum(r["product_type"]=="GRD" for r in source_rows),
            canonical_slc=sum(r["product_type"]=="SLC" for r in source_rows),
            status=g["status"],response_sha256=g["response_sha256"],returned_rows=g["returned_rows"]))
        footprints={r["scene_id"]:r.get("geo_footprint") for r in g["records"]}
        for r in g["records"]:
            name=r["scene_id"]; m=fields(name)
            require(group_key(name)==key,"Candidate data-take mismatch")
            rec=r["record"] or {}; uid=rec.get("id")
            in_roster=name in known
            status=r["status"]
            if status=="eligible" and (len(discovered[uid])>1 or existing_uuid.get(uid,name)!=name):
                status="uuid_collision"
            if in_roster and status=="eligible" and any(c["scene_id"]==name and c["status"]=="eligible" and
                c["record"]["id"]!=uid for c in plan["records"]):
                status="canonical_uuid_changed"
            if not in_roster and g["status"]!="complete":
                status="group_incomplete"
            links=[]
            for source in source_rows:
                if name==source["scene_id"]:
                    continue
                c=correspondence(source["scene_id"],name)
                links.append(dict(scene_id=name,canonical_scene_id=source["scene_id"],uuid=uid,
                    canonical_observations=source["canonical_observations"],**c,
                    catalogue_envelope_overlap=envelope_overlap(footprints.get(source["scene_id"]),r.get("geo_footprint")),
                    label_transfer_status="unverified"))
            relations["candidate_links"].extend(links)
            high=any(l["relation"]=="complementary_level1_high_overlap" and l["catalogue_envelope_overlap"] is not False for l in links)
            partial=any(l["relation"]=="complementary_level1_partial_overlap" and l["catalogue_envelope_overlap"] is not False for l in links)
            alternate=any(l["relation"]=="alternate_grd_resolution" for l in links)
            priority=("canonical_already_planned" if in_roster else "blocked" if status!="eligible" else
                      "high" if high else "partial_overlap_review" if partial else
                      "alternate_resolution_review" if alternate else "other_review")
            relations["candidates"].append(dict(scene_id=name,uuid=uid,group_key=key_text,
                product_type=PRODUCT_TYPE_MAP[m["product_code"]],product_code=m["product_code"],
                status=status,priority=priority,catalogue_bytes=rec.get("content_length") if type(rec.get("content_length")) is int else None,
                canonical_member=in_roster,potential_canonical_observation_links=sum(l["canonical_observations"] for l in links
                    if l["overlap_seconds"]>0 and l["polarization_match"])))
    return relations


@counted_operation
def run(root, plan_path, *, lookup=lookup_group, workers=4):
    root=acq.filesystem_root(Path(root))
    plan=bulk.open_plan(root,plan_path)
    require(type(workers) is int and 1<=workers<=4,"Catalogue workers must be 1–4")
    grouped=groups(plan["rows"])
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results=list(progress(pool.map(lambda item:lookup(*item),grouped.items()),
                              total=len(grouped),desc="Discover same-take Level-1 products"))
    relations=propose(plan,results)
    candidates=relations["candidates"]
    high=[r for r in candidates if r["priority"]=="high"]
    summary=dict(data_takes=len(grouped),complete_groups=sum(g["status"]=="complete" for g in results),
        incomplete_groups=sum(g["status"]!="complete" for g in results),
        canonical_products=len(plan["rows"]),new_high_priority_grd=sum(r["product_type"]=="GRD" for r in high),
        new_high_priority_slc=sum(r["product_type"]=="SLC" for r in high),
        high_priority_catalogue_bytes=sum(r["catalogue_bytes"] for r in high),
        high_priority_grd_bytes=sum(r["catalogue_bytes"] for r in high if r["product_type"]=="GRD"),
        high_priority_slc_bytes=sum(r["catalogue_bytes"] for r in high if r["product_type"]=="SLC"),new_candidates=sum(not r["canonical_member"] for r in candidates),
        verified_label_transfers=0,archive_payload_bytes=0)
    return snapshots.publish(root,("enhancements","sentinel1","siblings"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),policy=POLICY,query_evidence_sha256=digest(results)),
        SPECS,relations,summary,extras={"catalogue_groups.json":results},csv_tables=("candidates","candidate_links","groups"))
