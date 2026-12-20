"""VTOR structural catalog: source conservation, candidate associations, no new label policy."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path, PurePosixPath
import math
import tempfile

import pandas as pd
from . import acquisition as acq
from .pipeline import load_tables, sha256_file, _verify_checkpoint
from .runtime import progress
from .split_exports import canonical, digest, plain, read_json, require, verify_manifest, write_json

VERSION = "v0.1.0"
SCHEMA = "opensarship-vtor-structural-v1"
POLICY = {"max_temporal_seconds": 1200, "membership": "candidate_only",
          "position": "unresolved_no_estimator", "measurement_policy": "unchanged",
          "temporal_grouping": "legacy_canonical_within_vessel_and_take_full_span",
          "new_identity_thresholds": None}

# Explicit Arrow types also make empty relations portable. JSON columns retain
# source details that do not yet have a separately adjudicated typed field.
SPECS = {
    "vessels": "vessel_id:s legacy_group_id:s status:s member_count:i membership_sha256:s",
    "vessel_times": "vessel_time_id:s vessel_id:s legacy_event_id:s data_take_group_id:s status:s start_utc:s end_utc:s reference_utc:s span_seconds:f member_count:i latitude:f longitude:f",
    "observations": "observation_id:s xml_record_id:s scene_id:s vessel_candidate_id:s time_candidate_id:s accepted_vessel_id:s accepted_time_id:s sar_datetime_utc:s product_type:s data_take_group_id:s legacy_vessel_group_id:s legacy_event_id:s omitted:b evidence_json:s",
    "source_records": "xml_record_id:s observation_id:s dataset:s relative_path:s ordinal:i source_sha256:s parsed_sha256:s raw_fields_json:s normalization_json:s",
    "source_products": "scene_id:s data_take_group_id:s product_type:s metadata_json:s",
    "data_takes": "data_take_group_id:s metadata_json:s",
    "vessel_identifiers": "evidence_id:s observation_id:s vessel_candidate_id:s field:s value:s normalization_status:s",
    "vessel_attributes": "evidence_id:s observation_id:s vessel_candidate_id:s field:s numeric_value:f text_value:s normalization_status:s",
    "ais_records": "ais_record_id:s observation_id:s xml_record_id:s ais_datetime_utc:s message_code:i mmsi:s heading_deg:f course_deg:f speed_knots:f navigation_status:i payload_sha256:s evidence_json:s",
    "position_evidence": "position_id:s observation_id:s time_candidate_id:s ais_record_id:s kind:s timestamp_utc:s latitude:f longitude:f frame:s status:s",
    "sar_annotations": "observation_id:s head_x:f head_y:f tail_x:f tail_y:f manual_length_m:f evidence_json:s",
    "identity_edges": "edge_id:s observation_id_a:s observation_id_b:s evidence_json:s",
    "temporal_candidates": "edge_id:s observation_id_a:s observation_id_b:s same_take:b same_vessel_candidate:b same_mmsi:b same_imo:b identifier_conflict:b time_difference_seconds:f distance_m:f length_difference_m:f width_difference_m:f within_upper_bound:b status:s evidence_json:s",
    "rasters": "raster_id:s observation_id:s native_image_id:s representation:s polarization:s kind:s relative_path:s sha256:s width_px:i height_px:i channel_count:i mask_path:s mask_sha256:s eligible:b evidence_json:s",
    "raster_lineage": "child_raster_id:s parent_raster_id:s relation:s",
    "raster_attempts": "attempt_id:s native_image_id:s observation_id:s kind:s status:s reason:s evidence_json:s",
    "eligibility": "decision_id:s entity_type:s entity_id:s scope:s eligible:b evidence_json:s",
}
KEYS = {name: spec.split()[0].split(":")[0] for name, spec in SPECS.items()}
STATIC = ("ais_ship_type_code", "ais_ship_type_group", "ais_length_m", "ais_width_m",
          "mt_elaborated_type", "mt_length_overall_m", "mt_width_extreme_m",
          "mt_gross_tonnage", "mt_deadweight_t", "mt_year_built", "mt_flag")
IDENTIFIERS = ("ais_mmsi", "ais_imo", "ais_vessel_name", "ais_callsign")
METRIC_KEYS = ("observations", "native_rasters", "derived_rasters", "vessel_candidates",
               "time_candidates", "unresolved_identity_observations", "temporal_candidates",
               "temporal_within_bound", "ais_records", "position_records", "omitted_observations",
               "omitted_native_rasters", "full_product_available", "compact_product_available",
               "raster_attempts")


def rows(frame):
    return [plain(r) for r in frame.to_dict("records")]


def index(records, key):
    result = {r[key]: r for r in records}
    require(len(result) == len(records) and None not in result, "Duplicate/null key: " + key)
    return result


def uid(kind, *parts):
    return kind + "|" + digest(list(parts))


def js(value):
    return canonical(plain(value))


def num(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError, OverflowError):
        return None


def timestamp(value):
    t = pd.to_datetime(value, utc=True, errors="coerce")
    return None if pd.isna(t) else t


def delta(a, b):
    a, b = timestamp(a), timestamp(b)
    return None if a is None or b is None else abs((a-b).total_seconds())


def distance(a, b):
    p = [num(r.get(k)) for r in (a,b) for k in ("sar_latitude","sar_longitude")]
    if any(v is None for v in p):
        return None
    x,y,z,w = map(math.radians,p)
    h = math.sin((z-x)/2)**2 + math.cos(x)*math.cos(z)*math.sin((w-y)/2)**2
    return 6371008.8 * 2 * math.asin(math.sqrt(min(1,max(0,h))))


def difference(a,b,field):
    x,y = num(a.get(field)),num(b.get(field))
    return None if x is None or y is None else abs(x-y)


def safe_relative(value):
    p=PurePosixPath(value)
    require(not p.is_absolute() and ".." not in p.parts and ":" not in value and "\\" not in value
            and bool(p.parts),"Unsafe source-relative path")
    return p.as_posix()


def portable_metadata(row):
    # The checkpoint remains authoritative for filesystem-specific fields.
    return {k:v for k,v in row.items() if "filepath" not in k.lower() and "absolute_path" not in k.lower()}


def build_tables(observations, images, raw, scenes, takes, identity_edges, cross_pairs,
                 characteristics, omission_obs, omission_images, derived=()):
    """Pure structural adapter; all inputs are lists of plain source records.

    Candidate entity IDs are deterministic for the initial snapshot; future
    reconciliation will preserve IDs across revisions. No candidate is promoted
    into accepted membership or used to reconstruct a scientific value.
    """
    t = {k:[] for k in SPECS}
    obs, ims = index(observations,"observation_id"), index(images,"image_id")
    xml, sc, dt = index(raw,"xml_record_id"), index(scenes,"scene_id"), index(takes,"data_take_group_id")
    chars = index(characteristics,"image_id")
    oo, oi = index(omission_obs,"observation_id"), index(omission_images,"image_id")
    require(set(obs)==set(oo) and set(ims)==set(oi)==set(chars),"Source/eligibility coverage mismatch")
    require(len(xml)==len(obs) and {r["xml_record_id"] for r in obs.values()}==set(xml),"XML coverage mismatch")
    for k,r in sorted(sc.items()):
        require(r["data_take_group_id"] in dt,"Unknown product data-take")
        t["source_products"].append(dict(scene_id=k,data_take_group_id=r["data_take_group_id"],
            product_type=r["product_type"],metadata_json=js(portable_metadata(r))))
    for k,r in sorted(dt.items()):
        t["data_takes"].append(dict(data_take_group_id=k,metadata_json=js(portable_metadata(r))))
    groups=defaultdict(list)
    for k,r in obs.items():
        require(r["scene_id"] in sc and sc[r["scene_id"]]["data_take_group_id"]==r["data_take_group_id"],"Observation acquisition mismatch")
        groups[r["vessel_candidate_group_id"]].append(k)
    vm,tm={},{}
    for g,members in sorted(groups.items()):
        members=sorted(members)
        v=uid("vessel_candidate",g)
        status=("conflicting_legacy_component" if any(obs[k].get("flag_identity_conflict") for k in members)
                else "legacy_identity_candidate" if any(obs[k].get("flag_has_identity_evidence") for k in members)
                else "identity_unresolved")
        t["vessels"].append(dict(vessel_id=v,legacy_group_id=g,status=status,member_count=len(members),membership_sha256=digest(members)))
        vm.update(dict.fromkeys(members,v))
        events=defaultdict(list)
        for k in members:
            a=obs[k]
            events[(a["canonical_observation_id"],a["data_take_group_id"])].append(k)
        for (event,take),ids in sorted(events.items()):
            ids=sorted(ids)
            times=[timestamp(obs[k].get("sar_datetime_utc")) for k in ids]
            compatible=(all(x is not None for x in times) and (max(times)-min(times)).total_seconds()<=POLICY["max_temporal_seconds"]
                        and len({obs[k]["scene_id"] for k in ids})==len(ids)
                        and not any(obs[k].get("flag_canonical_component_conflict") for k in ids))
            partitions=[ids] if compatible else [[k] for k in ids]
            for part in partitions:
                ts=[timestamp(obs[k].get("sar_datetime_utc")) for k in part]
                known=[x for x in ts if x is not None]
                start,end=(min(known),max(known)) if known else (None,None)
                q=uid("time_candidate",v,event,take,part)
                tm.update(dict.fromkeys(part,q))
                t["vessel_times"].append(dict(vessel_time_id=q,vessel_id=v,legacy_event_id=event,data_take_group_id=take,
                    status="legacy_event_candidate" if compatible else "singleton_review",
                    start_utc=plain(start),end_utc=plain(end),reference_utc=plain(start+(end-start)/2) if known else None,
                    span_seconds=(end-start).total_seconds() if known else None,member_count=len(part),latitude=None,longitude=None))
    for k,r in progress(sorted(obs.items()),desc="Extract VTOR source evidence"):
        x=xml[r["xml_record_id"]]; a=uid("ais_record",r["xml_record_id"])
        require(x["scene_id"]==r["scene_id"],"XML scene mismatch")
        normalized={f:v for f,v in r.items() if f.startswith(("ais_","mt_","sar_","match_","status_"))}
        t["source_records"].append(dict(xml_record_id=r["xml_record_id"],observation_id=k,dataset=x["dataset"],
            relative_path=x.get("xml_relative_path"),ordinal=x.get("xml_record_ordinal"),source_sha256=x.get("xml_source_sha256"),
            parsed_sha256=x.get("xml_parsed_sha256"),raw_fields_json=x["raw_fields_json"],normalization_json=js(normalized)))
        t["observations"].append(dict(observation_id=k,xml_record_id=r["xml_record_id"],scene_id=r["scene_id"],
            vessel_candidate_id=vm[k],time_candidate_id=tm[k],accepted_vessel_id=None,accepted_time_id=None,
            sar_datetime_utc=r.get("sar_datetime_utc"),product_type=r["product_type"],data_take_group_id=r["data_take_group_id"],
            legacy_vessel_group_id=r["vessel_candidate_group_id"],legacy_event_id=r["canonical_observation_id"],
            omitted=oo[k]["flag_observation_omitted"],evidence_json=js({f:v for f,v in r.items() if f.startswith(("flag_","range_pixel","azimuth_pixel","center_","match_","metadata_"))})))
        for f in IDENTIFIERS:
            t["vessel_identifiers"].append(dict(evidence_id=uid("identifier",k,f),observation_id=k,vessel_candidate_id=vm[k],
                field=f,value=r.get(f),normalization_status=r.get("status_"+f)))
        for f in STATIC:
            val=r.get(f)
            t["vessel_attributes"].append(dict(evidence_id=uid("attribute",k,f),observation_id=k,vessel_candidate_id=vm[k],
                field=f,numeric_value=num(val) if not isinstance(val,str) else None,text_value=val if isinstance(val,str) else None,
                normalization_status=r.get("status_"+f)))
        fields=read_raw_ais(x)
        t["ais_records"].append(dict(ais_record_id=a,observation_id=k,xml_record_id=r["xml_record_id"],
            ais_datetime_utc=r.get("ais_datetime_utc"),message_code=r.get("ais_message_id"),mmsi=r.get("ais_mmsi"),
            heading_deg=r.get("ais_true_heading_deg"),course_deg=r.get("ais_course_over_ground_deg"),
            speed_knots=r.get("ais_speed_over_ground_knots"),navigation_status=r.get("ais_navigation_status_code"),
            payload_sha256=digest(fields) if fields else None,evidence_json=js({f:v for f,v in normalized.items() if f.startswith(("ais_","status_ais_"))})))
        for kind,lat,lon,stamp,frame,aid in (
            ("sar_center","sar_latitude","sar_longitude","sar_datetime_utc","reported_geographic",None),
            ("ais_reported","ais_latitude","ais_longitude","ais_datetime_utc","reported_geographic",a),
            ("ais_projected","ais_projected_latitude","ais_projected_longitude","sar_datetime_utc","source_projected_geographic_unverified",a)):
            y,z=num(r.get(lat)),num(r.get(lon))
            t["position_evidence"].append(dict(position_id=uid("position",k,kind),observation_id=k,time_candidate_id=tm[k],
                ais_record_id=aid,kind=kind,timestamp_utc=r.get(stamp) if kind!="ais_projected" else None,
                latitude=y,longitude=z,frame=frame,status="available" if y is not None and z is not None else "unavailable"))
        t["sar_annotations"].append(dict(observation_id=k,head_x=r.get("sar_head_x"),head_y=r.get("sar_head_y"),
            tail_x=r.get("sar_tail_x"),tail_y=r.get("sar_tail_y"),manual_length_m=r.get("sar_manual_length_m"),
            evidence_json=js({f:v for f,v in normalized.items() if f.startswith(("sar_","status_sar_"))})))
        t["eligibility"].append(dict(decision_id=uid("eligibility","observation",k),entity_type="observation",entity_id=k,
            scope="existing_etl_omission",eligible=not oo[k]["flag_observation_omitted"],evidence_json=js(oo[k])))
    for e in identity_edges:
        a,b=e["observation_id_a"],e["observation_id_b"]
        require(a in obs and b in obs,"Orphan identity edge")
        t["identity_edges"].append(dict(edge_id=uid("identity_edge",e),observation_id_a=a,observation_id_b=b,evidence_json=js(e)))
    # Preserve all legacy pairs, plus same-candidate same-take comparisons
    # absent from the legacy cross-product graph. No new intrinsic thresholds.
    pairs=defaultdict(list)
    for e in cross_pairs:
        a,b=sorted((e["observation_id_a"],e["observation_id_b"]))
        require(a in obs and b in obs and a!=b,"Invalid temporal candidate")
        pairs[(a,b)].append(e)
    for members in groups.values():
        by_take=defaultdict(list)
        for k in members:
            by_take[obs[k]["data_take_group_id"]].append(k)
        for ids in by_take.values():
            for a,b in combinations(sorted(ids),2):
                pairs.setdefault((a,b),[])
    for (a,b),e in progress(sorted(pairs.items()),desc="VTOR temporal candidate diagnostics"):
        x,y=obs[a],obs[b]
        same=lambda f: x.get(f) is not None and x.get(f)==y.get(f)
        conflict=any(x.get(f) is not None and y.get(f) is not None and x[f]!=y[f] for f in ("identity_mmsi","identity_imo"))
        d=delta(x.get("sar_datetime_utc"),y.get("sar_datetime_utc"))
        bound=None if d is None else d<=POLICY["max_temporal_seconds"]
        take=same("data_take_group_id")
        t["temporal_candidates"].append(dict(edge_id=uid("temporal_edge",a,b),observation_id_a=a,observation_id_b=b,
            same_take=take,same_vessel_candidate=vm[a]==vm[b],same_mmsi=same("identity_mmsi"),same_imo=same("identity_imo"),
            identifier_conflict=conflict,time_difference_seconds=d,distance_m=distance(x,y),
            length_difference_m=difference(x,y,"ais_length_m"),width_difference_m=difference(x,y,"ais_width_m"),
            within_upper_bound=bound,status="time_unavailable" if bound is None else "outside_bound" if not bound else "candidate_review",
            evidence_json=js(e)))
    for k,r in progress(sorted(ims.items()),desc="VTOR native raster catalog"):
        o=r["observation_id"]; c=chars[k]
        require(o in obs and oi[k]["observation_id"]==o and c["observation_id"]==o,"Raster observation mismatch")
        source=r["source_image_id"]
        require(source in ims and ims[source]["observation_id"]==o,"Native source link mismatch")
        path={"OpenSARShip-1":"OpenSARShip_1","OpenSARShip-2":"OpenSARShip_2","OpenSARShip-uint8":"OpenSARShip_uint8"}[r["dataset"]]+"/"+r["relative_path"].replace("\\","/")
        t["rasters"].append(dict(raster_id=k,observation_id=o,native_image_id=k,representation=r["image_representation"],
            polarization=r.get("resolved_polarization"),kind="native",relative_path=safe_relative("dataset/"+path),sha256=r["file_sha256"],
            width_px=c.get("image_width_px"),height_px=c.get("image_height_px"),channel_count=c.get("image_channel_count"),
            mask_path=None,mask_sha256=None,eligible=not oi[k]["flag_image_omitted"],evidence_json=js({"characterization":c,"source_image_id":source,
                "source_image_link_status":r.get("source_image_link_status"),"content_status":r.get("content_status"),
                "resolved_polarization_source":r.get("resolved_polarization_source")})))
        if source!=k:
            t["raster_lineage"].append(dict(child_raster_id=k,parent_raster_id=source,relation="source_image_association"))
        t["eligibility"].append(dict(decision_id=uid("eligibility","raster",k),entity_type="raster",entity_id=k,
            scope="existing_etl_omission",eligible=not oi[k]["flag_image_omitted"],evidence_json=js(oi[k])))
    add_derived(t,ims,derived)
    validate(t)
    return t


def read_raw_ais(record):
    import json
    fields=json.loads(record["raw_fields_json"])
    return {k:v for k,v in fields.items() if k.startswith("AISShipInformation/")}


def add_derived(t,ims,products):
    full={}
    for kind,relative,manifest_hash,records in products:
        for z in progress(records,desc="VTOR "+kind+" lineage"):
            k=z["image_id"]; o=z["observation_id"]
            require(k in ims and ims[k]["observation_id"]==o and ims[k]["file_sha256"]==z["source_sha256"],"Derived source mismatch")
            t["raster_attempts"].append(dict(attempt_id=uid("attempt",manifest_hash,k),native_image_id=k,observation_id=o,
                kind=kind,status=z["status"],reason=z.get("reason"),evidence_json=js(z)))
            for debug in (False,True):
                field="debug_raster" if debug else "raster"
                if not z.get(field): continue
                h=z["debug_sha256" if debug else "derived_sha256"]
                shape=z["debug_output_shape" if debug else "output_shape"]
                parent=k if kind=="ground_plane_full" else full.get(k)
                require(parent is not None,"Compact raster lacks verified full footprint")
                rid=uid("raster",manifest_hash,k,field)
                if kind=="ground_plane_full" and not debug: full[k]=rid
                mask="debug_mask" if debug else "mask"
                t["rasters"].append(dict(raster_id=rid,observation_id=o,native_image_id=k,representation=z["representation"],
                    polarization=ims[k].get("resolved_polarization"),kind=kind+("_debug" if debug else ""),
                    relative_path=safe_relative(relative+"/"+z[field]),sha256=h,width_px=shape[1],height_px=shape[0],
                    channel_count=shape[2] if len(shape)>2 else 1,mask_path=safe_relative(relative+"/"+z[mask]),
                    mask_sha256=z["debug_mask_sha256" if debug else "mask_sha256"],
                    eligible=False if debug else z.get("flag_compact_vqa_geometry_eligible"),
                    evidence_json=js({f:z.get(f) for f in ("gsd_m","transform","inverse","points","derived_angles","ground_plane_image_angles","crop_plan","debug_crop_plan")})))
                t["raster_lineage"].append(dict(child_raster_id=rid,parent_raster_id=parent,relation="derived_from"))
                t["eligibility"].append(dict(decision_id=uid("eligibility","raster",rid),entity_type="raster",entity_id=rid,
                    scope="existing_ground_plane_geometry",eligible=False if debug else z.get("flag_compact_vqa_geometry_eligible"),evidence_json=js({"status":z["status"],"reason":z.get("reason")})))


def validate(t):
    ix={k:index(v,KEYS[k]) for k,v in t.items() if k!="raster_lineage"}
    o,v,q,r=map(ix.get,("observations","vessels","vessel_times","rasters"))
    for a in o.values():
        require(a["vessel_candidate_id"] in v and a["time_candidate_id"] in q and a["xml_record_id"] in ix["source_records"],"Orphan observation")
        require(a["accepted_vessel_id"] is None and a["accepted_time_id"] is None,"Unexpected promotion")
        require(q[a["time_candidate_id"]]["vessel_id"]==a["vessel_candidate_id"] and q[a["time_candidate_id"]]["data_take_group_id"]==a["data_take_group_id"],"Inconsistent hierarchy")
        require(a["scene_id"] in ix["source_products"] and a["data_take_group_id"] in ix["data_takes"],"Orphan acquisition")
    for name,key in (("vessels","vessel_candidate_id"),("vessel_times","time_candidate_id")):
        counts=Counter(a[key] for a in o.values())
        require(counts=={k:x["member_count"] for k,x in ix[name].items()},"Membership accounting mismatch")
    for x in q.values():
        require(x["span_seconds"] is None or 0<=x["span_seconds"]<=1200,"Temporal span exceeds bound")
        require(x["latitude"] is None and x["longitude"] is None,"Unexpected position estimation")
    for name in ("source_records","ais_records","position_evidence","vessel_identifiers","vessel_attributes","sar_annotations","raster_attempts"):
        require(all(x["observation_id"] in o for x in t[name]),"Orphan evidence: "+name)
    require({x["observation_id"] for x in t["ais_records"]}==set(o) and len(t["ais_records"])==len(o),"AIS record conservation")
    require({x["observation_id"] for x in t["source_records"]}==set(o),"Source record conservation")
    for name in ("identity_edges","temporal_candidates"):
        require(all(x["observation_id_a"] in o and x["observation_id_b"] in o for x in t[name]),"Orphan edge")
    for x in t["position_evidence"]:
        require(x["time_candidate_id"]==o[x["observation_id"]]["time_candidate_id"],"Position event mismatch")
        require(x["ais_record_id"] is None or x["ais_record_id"] in ix["ais_records"],"Orphan AIS position")
    for x in r.values():
        require(x["observation_id"] in o and x["native_image_id"] in r and r[x["native_image_id"]]["kind"]=="native","Orphan raster")
        require(r[x["native_image_id"]]["observation_id"]==x["observation_id"],"Raster source observation mismatch")
    links=set()
    parents={}
    for x in t["raster_lineage"]:
        a,b=x["child_raster_id"],x["parent_raster_id"]
        require(a in r and b in r and a!=b and r[a]["observation_id"]==r[b]["observation_id"],"Invalid raster lineage")
        require((a,b) not in links and a not in parents,"Duplicate raster lineage")
        links.add((a,b));parents[a]=b
    for k,x in r.items():
        require(x["kind"]=="native" or k in parents,"Derived raster without parent")
        seen=set()
        while k in parents:
            require(k not in seen,"Raster lineage cycle")
            seen.add(k);k=parents[k]
    for x in t["eligibility"]:
        require(x["entity_type"] in ("observation","raster") and x["entity_id"] in (o if x["entity_type"]=="observation" else r),"Orphan eligibility")
    for name,keys in (("source_records",set(o)),("ais_records",set(o)),("sar_annotations",set(o))):
        require(Counter(x["observation_id"] for x in t[name])=={k:1 for k in keys},"Evidence cardinality mismatch: "+name)
    require(Counter(x["observation_id"] for x in t["position_evidence"])=={k:3 for k in o},"Position evidence coverage mismatch")
    for x in t["source_records"]:
        require(o[x["observation_id"]]["xml_record_id"]==x["xml_record_id"],"Source XML association mismatch")
    for x in t["ais_records"]:
        require(o[x["observation_id"]]["xml_record_id"]==x["xml_record_id"],"AIS XML association mismatch")
    for name in ("vessel_identifiers","vessel_attributes"):
        require(all(x["vessel_candidate_id"]==o[x["observation_id"]]["vessel_candidate_id"] for x in t[name]),"Vessel evidence mismatch")
    for x in t["raster_attempts"]:
        require(x["native_image_id"] in r and r[x["native_image_id"]]["observation_id"]==x["observation_id"],"Raster attempt mismatch")
    require(Counter((x["entity_type"],x["entity_id"]) for x in t["eligibility"])==
            {**{("observation",k):1 for k in o},**{("raster",k):1 for k in r}},"Eligibility coverage mismatch")
    return True


def arrow_table(name,records):
    import pyarrow as pa
    types={"s":pa.string(),"i":pa.int64(),"f":pa.float64(),"b":pa.bool_()}
    schema=pa.schema([(f,types[k]) for f,k in (x.split(":") for x in SPECS[name].split())])
    return pa.Table.from_pylist(records,schema=schema)


def existing_ground_products(root, inputs):
    """Only exact current input lineage; never generate or select by recency."""
    from .ground_plane_manifest import verify_ground_manifest
    h=sha256_file(inputs/"manifest.json")
    results=[]
    full_hash=None
    for kind,path in (("ground_plane_full","slc_ground_plane/v0.1.1"),("ground_plane_compact","slc_ground_plane_chipped/v0.4.0")):
        matches=[]
        for f in (root/"enhancements/imagery"/path).glob("*/manifest.json"):
            identity=read_json(f)["identity"]
            if kind=="ground_plane_full" and identity.get("input_manifest")==h:
                matches.append(f.parent)
            elif kind=="ground_plane_compact" and identity.get("input_manifest_sha256")==h and full_hash is not None and identity.get("source_manifest_sha256")==full_hash:
                matches.append(f.parent)
        require(len(matches)<=1,"Ambiguous matching ground-plane products")
        if not matches: continue
        d=matches[0]; actual=acq.filesystem_path(d)
        verify_ground_manifest(actual)
        mh=sha256_file(actual/"manifest.json")
        if kind=="ground_plane_full": full_hash=mh
        results.append((kind,d.relative_to(root).as_posix(),mh,read_json(actual/"records.json")))
    return results


def summary(t,products):
    v={x["vessel_id"]:x for x in t["vessels"]}
    return dict(observations=len(t["observations"]),native_rasters=sum(x["kind"]=="native" for x in t["rasters"]),
        derived_rasters=sum(x["kind"]!="native" for x in t["rasters"]),vessel_candidates=len(v),
        time_candidates=len(t["vessel_times"]),unresolved_identity_observations=sum(v[x["vessel_candidate_id"]]["status"]!="legacy_identity_candidate" for x in t["observations"]),
        temporal_candidates=len(t["temporal_candidates"]),temporal_within_bound=sum(x["within_upper_bound"] is True for x in t["temporal_candidates"]),
        ais_records=len(t["ais_records"]),position_records=len(t["position_evidence"]),
        omitted_observations=sum(x["omitted"] for x in t["observations"]),
        omitted_native_rasters=sum(x["kind"]=="native" and x["eligible"] is False for x in t["rasters"]),
        full_product_available=any(x[0]=="ground_plane_full" for x in products),
        compact_product_available=any(x[0]=="ground_plane_compact" for x in products),raster_attempts=len(t["raster_attempts"]))


# A component may be requested again by every downstream builder. Only a
# successful replay in this build is reusable. Always rehash the files.
_replays = ContextVar("vtor_replays", default=None)


@contextmanager
def verification_scope():
    token = _replays.set(set())
    try:
        yield
    finally:
        _replays.reset(token)


def verified_once(schema):
    def decorate(check):
        @wraps(check)
        def verify(directory, *parents, **options):
            seen = _replays.get()
            if seen is None or options:
                return check(directory, *parents, **options)
            key = (schema, *(sha256_file(Path(p)/"manifest.json") for p in (directory, *parents)))
            if key in seen:
                return verify_manifest(directory, schema)
            result = check(directory, *parents)
            seen.add(key)
            return result
        return verify
    return decorate


@verified_once(SCHEMA)
def verify(directory):
    import pyarrow.parquet as pq
    m=verify_manifest(directory,SCHEMA)
    expected={name+".parquet" for name in SPECS}|{"schema.json","policy.json","summary.json"}
    require(set(m["files"])==expected,"VTOR file set mismatch")
    require(read_json(directory/"schema.json")==SPECS and read_json(directory/"policy.json")==POLICY,"VTOR schema or policy mismatch")
    tables={}
    for name in SPECS:
        table=pq.read_table(directory/(name+".parquet"))
        require(table.schema==arrow_table(name,[]).schema and table.num_rows==m["counts"][name],"VTOR relation schema/count mismatch")
        tables[name]=table.to_pylist()
    validate(tables)
    products=[(k,) for k in m["identity"].get("ground_manifests",{})]
    require(summary(tables,products)==read_json(directory/"summary.json"),"VTOR summary differs from persisted relations")
    return m


def build(root,enhancement_version="unsplit_v1"):
    from .preparation import require_finalized_dataset
    from .unsplit_inputs import build_unsplit_inputs
    root=Path(root).resolve()
    cfg=require_finalized_dataset(root)
    inputs=build_unsplit_inputs(root,enhancement_version)
    return build_structural(root, cfg, inputs, existing_ground_products(root,inputs),
                            enhancement_version=enhancement_version)


def build_structural(root, cfg, inputs, derived, *, enhancement_version=None):
    """One canonical writer. Only the dependency and product namespace differ."""
    import pyarrow
    import pyarrow.parquet as pq
    from .preparation import REFERENCE
    from .omitted_observations import load_omissions
    omission,oo,oi=load_omissions(root,cfg)
    require(read_json(inputs/"manifest.json")["identity"]["omissions_manifest_sha256"]==sha256_file(omission/"manifest.json"),"Omission lineage mismatch")
    identity={"schema":SCHEMA,"version":VERSION,"policy":POLICY,
        "reference_sha256":sha256_file(root/REFERENCE),"phase_checkpoints":{str(p):_verify_checkpoint(cfg,p)["checkpoint_sha256"] for p in (2,4,6,7,8)},
        "omissions_manifest":sha256_file(omission/"manifest.json"),
        "ground_manifests":{k:h for k,_,h,_ in derived},"generator_sha256":sha256_file(Path(__file__)),"pyarrow":pyarrow.__version__}
    if enhancement_version is None:
        family="enhancements/vtor/structural"
        identity.update(measurement_manifest=sha256_file(inputs/"manifest.json"))
    else:
        family="enhancements/metadata/vtor"
        identity.update(unsplit_manifest=sha256_file(inputs/"manifest.json"), enhancement_version=enhancement_version)
    parent=acq.filesystem_path(root/family/VERSION)
    parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verify(dest)
        print("Verified VTOR product:",dest,flush=True)
        return dest
    print("Loading verified canonical ETL relations",flush=True)
    p2=load_tables(cfg,2,["df_data_take_groups"])
    p4=load_tables(cfg,4,["df_ship_raw","df_scenes"])
    p6=load_tables(cfg,6,["df_vessel_identity_edges","df_cross_product_candidates"])
    p7=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    p8=load_tables(cfg,8,["df_image_characteristics"])
    t=build_tables(*map(rows,(p7["df_compiled"],p7["df_compiled_images"],p4["df_ship_raw"],p4["df_scenes"],
        p2["df_data_take_groups"],p6["df_vessel_identity_edges"],p6["df_cross_product_candidates"],
        p8["df_image_characteristics"],oo,oi)),derived=derived)
    s=summary(t,derived)
    require(s["observations"]==len(p7["df_compiled"]) and s["native_rasters"]==len(p7["df_compiled_images"]),"Canonical population mismatch")
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        for name,records in progress(t.items(),desc="Write VTOR relations"):
            table=arrow_table(name,records);p=stage/(name+".parquet")
            pq.write_table(table,p,compression="zstd")
            require(pq.read_table(p).equals(table),"VTOR Parquet round-trip mismatch")
        write_json(stage/"schema.json",SPECS);write_json(stage/"policy.json",POLICY);write_json(stage/"summary.json",s)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "counts":{k:len(v) for k,v in t.items()},"files":{p.name:sha256_file(p) for p in sorted(stage.iterdir())}})
        del p2,p4,p6,p7,p8,t,records,table
        verify(stage);acq.publish_directory(stage,dest)
    verify_manifest(dest, SCHEMA)
    print("VTOR product:",dest,flush=True)
    return dest
