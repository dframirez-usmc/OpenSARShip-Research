"""Candidate-only multi-attribute identity and spatiotemporal diagnostics.

The validated structural VTOR product is immutable input. Blocking thresholds
are computational review parameters, never identity acceptance or donor gates.
"""
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from difflib import SequenceMatcher
import json
import math
import re
import tempfile
import unicodedata

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from . import acquisition as acq, vtor
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, require, read_json, write_json, verify_manifest

VERSION="v0.1.0"
SCHEMA="opensarship-vtor-identity-review-v1"
EARTH_M=6371008.8
POLICY={"max_temporal_seconds":1200,"dimension_ratio":1.10,"tonnage_ratio":1.15,
        "max_intrinsic_groups_per_record_per_block":12,"geographic_radius_m":750.0,
        "max_geographic_neighbors_per_record":30,"max_text_bucket_records":100,
        "candidate_only":True,"motion_projection_validation":"deferred"}
FIELDS=("ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m",
        "mt_gross_tonnage","mt_deadweight_t","mt_year_built")
TEXT_FIELDS=("ais_ship_type_group","mt_elaborated_type","mt_flag")
STATIC=FIELDS+TEXT_FIELDS+("ais_ship_type_code",)
BLOCKS={"ais_dimensions":("ais_length_m","ais_width_m"),"mt_dimensions":("mt_length_overall_m","mt_width_extreme_m"),
        "mt_tonnage":("mt_gross_tonnage","mt_deadweight_t")}
DYNAMIC_RAW=("Time","MMSI","Longitude","Latitude","Nav_Status","Rot","Sog","Pos_Acc","Cog","True_Head","Msgid")
SPECS={
    "identity_pairs":("observation_id_a:s observation_id_b:s vessel_id_a:s vessel_id_b:s same_vessel:b same_time:b same_take:b same_scene:b "
                      "blocks:s mmsi_state:s imo_state:s name_state:s callsign_state:s name_similarity:f "
                      "ais_type_state:s mt_type_state:s flag_state:s identity_cohort:s sar_dt_s:f ais_dt_s:f sar_distance_m:f ais_distance_m:f "
                      "projected_distance_m:f ais_implied_speed_knots:f simultaneous_ais_position_difference:b "
                      "same_dynamic_payload:b sog_a:f sog_b:f cog_a:f cog_b:f navigation_a:i navigation_b:i "
                      "ais_ratio_relative:f mt_ratio_relative:f cross_ais_mt_length_ab_relative:f cross_ais_mt_length_ba_relative:f "
                      "cross_ais_mt_width_ab_relative:f cross_ais_mt_width_ba_relative:f "+
                      " ".join(f"{f}_abs:f {f}_relative:f" for f in FIELDS)),
    "group_pairs":"vessel_id_a:s vessel_id_b:s observation_pair_count:i blocks:s both_identifier_agreement_pairs:i identifier_conflict_pairs:i same_take_pairs:i same_scene_pairs:i minimum_sar_distance_m:f minimum_ais_length_relative:f minimum_mt_length_relative:f",
    "group_profiles":"vessel_id:s status:s observations:i time_candidates:i data_takes:i distinct_imo:i distinct_mmsi:i distinct_name:i distinct_callsign:i same_scene_pairs:i overlapping_mmsi_intervals:b first_sar_utc:s last_sar_utc:s",
    "identifier_intervals":"vessel_id:s field:s value:s observations:i data_takes:i first_observed_utc:s last_observed_utc:s",
    "position_residuals":"observation_id:s vessel_id:s time_id:s product_type:s ais_to_sar_dt_s:f ais_to_sar_signed_dt_s:f original_to_projected_m:f projected_to_sar_m:f original_to_sar_m:f match_distance_m:f sog_knots:f cog_deg:f heading_deg:f navigation_status:i position_accuracy:i dynamic_payload_sha256:s dynamic_payload_complete:b",
    "static_support":"observation_id:s vessel_id:s field:s observed:b other_take_support:i other_take_value_count:i other_take_min:f other_take_max:f other_take_distinct_values:i",
    "blocking_audit":"block:s queries:i candidate_edges:i truncated_queries:i skipped_buckets:i skipped_records:i",
}
METRIC_KEYS=("observations","vessel_candidates","identity_pairs","cross_group_pairs","cross_group_observation_pairs",
             "same_group_observation_pairs","new_geographic_pairs","geographic_pairs","legacy_temporal_pairs",
             "identifier_conflict_pairs","both_identifier_agreement_pairs","blocking_truncated_queries","blocking_skipped_buckets",
             "position_residual_records","distinct_complete_dynamic_payloads","complete_dynamic_payload_records",
             "static_missing_with_other_take_support","groups_with_multiple_imo","groups_with_multiple_mmsi")


def normalize_text(value):
    if not isinstance(value,str):return None
    value=unicodedata.normalize("NFKC",value).casefold()
    value="".join(c for c in value if c.isalnum())
    if not value or value in {"unknown","none","null","na","nan","unspecified","notavailable"} or len(set(value))==1:
        return None
    return value


def mmsi(value):
    s=str(value)
    return s if re.fullmatch(r"[2-7][0-9]{8}",s) and len(set(s))>1 else None


def imo(value):
    s=str(value)
    return s if re.fullmatch(r"[0-9]{7}",s) and len(set(s))>1 and sum(int(d)*w for d,w in zip(s[:6],range(7,1,-1)))%10==int(s[-1]) else None


def state(a,b):
    return "missing" if a is None or b is None else "agree" if a==b else "conflict"


def positive(x):
    n=vtor.num(x)
    return n if n is not None and n>0 else None


def differences(a,b):
    x,y=positive(a),positive(b)
    return (None,None) if x is None or y is None else (abs(x-y),2*abs(x-y)/(x+y))


def point(lat,lon):
    a,b=vtor.num(lat),vtor.num(lon)
    return (a,b) if a is not None and b is not None and abs(a)<=90 and abs(b)<=180 else None


def xyz(p):
    a,b=map(math.radians,p)
    return np.array([math.cos(a)*math.cos(b),math.cos(a)*math.sin(b),math.sin(a)])


def geodistance(a,b):
    if a is None or b is None:return None
    # Stable spherical distance including antimeridian and near-zero residuals.
    d=np.linalg.norm(xyz(a)-xyz(b))
    return 2*EARTH_M*math.asin(min(1,float(d)/2))


def signed_dt(a,b):
    return None if a is None or b is None else (b-a).total_seconds()


def dynamic_payload(raw,normalized):
    # Exact recorded dynamic fields only: exclude static and source-projected AIS.
    # Preserve missing/repeated raw fields; do not claim transmission equivalence.
    payload={f:raw.get("AISShipInformation/"+f) for f in DYNAMIC_RAW}
    complete=all(isinstance(payload[f],list) and len(payload[f])==1 and
                 payload[f][0] not in (None,"") for f in DYNAMIC_RAW)
    complete=bool(complete and mmsi(normalized.get("ais_mmsi")) and
                  vtor.timestamp(normalized.get("ais_datetime_utc")) is not None and
                  point(normalized.get("ais_latitude"),normalized.get("ais_longitude")) is not None)
    return digest(payload) if any(v is not None for v in payload.values()) else None,complete


def records_from_source(observations,source_records):
    source=vtor.index(source_records,"observation_id")
    require(set(source)=={r["observation_id"] for r in observations},"Source coverage mismatch")
    records={}
    for o in observations:
        k=o["observation_id"];s=source[k]
        require(o["xml_record_id"]==s["xml_record_id"],"Source XML mismatch")
        n=json.loads(s["normalization_json"]);raw=json.loads(s["raw_fields_json"])
        h,complete=dynamic_payload(raw,n)
        records[k]={**o,**{f:n.get(f) for f in STATIC},"mmsi":mmsi(n.get("ais_mmsi")),
            "imo":imo(n.get("ais_imo")),"name":normalize_text(n.get("ais_vessel_name")),
            "callsign":normalize_text(n.get("ais_callsign")),"sar_time":vtor.timestamp(o.get("sar_datetime_utc")),
            "ais_time":vtor.timestamp(n.get("ais_datetime_utc")),"sar_position":point(n.get("sar_latitude"),n.get("sar_longitude")),
            "ais_position":point(n.get("ais_latitude"),n.get("ais_longitude")),
            "projected_position":point(n.get("ais_projected_latitude"),n.get("ais_projected_longitude")),
            "sog":vtor.num(n.get("ais_speed_over_ground_knots")),"cog":vtor.num(n.get("ais_course_over_ground_deg")),
            "heading":vtor.num(n.get("ais_true_heading_deg")),"navigation":n.get("ais_navigation_status_code"),
            "accuracy":n.get("ais_position_accuracy_code"),"match_distance":vtor.num(n.get("match_distance_error_m")),
            "dynamic_hash":h,"dynamic_complete":complete}
    return records


def discover(records,legacy_pairs):
    """Union of independent blocks; never collapse a connected component."""
    ids=sorted(records);pairs=defaultdict(set); audit=defaultdict(Counter)
    def add(a,b,block):
        if a==b:return
        k=tuple(sorted((a,b)))
        if block not in pairs[k]:
            pairs[k].add(block);audit[block]["candidate_edges"]+=1
    groups=defaultdict(list)
    for k in ids:groups[records[k]["vessel_candidate_id"]].append(k)
    for members in groups.values():
        for a,b in combinations(members,2):add(a,b,"legacy_vessel")
    for e in legacy_pairs:
        a,b=e["observation_id_a"],e["observation_id_b"]
        require(a in records and b in records,"Unknown legacy pair")
        add(a,b,"legacy_temporal")
    for field in ("mmsi","imo","name","callsign"):
        buckets=defaultdict(list)
        for k in ids:
            value=records[k][field]
            if value is not None:buckets[value].append(k)
        block="exact_"+field
        for members in buckets.values():
            audit[block]["queries"]+=len(members)
            if field in ("name","callsign") and len(members)>POLICY["max_text_bucket_records"]:
                audit[block]["skipped_buckets"]+=1;audit[block]["skipped_records"]+=len(members)
                continue
            # Accepted identifier buckets are normally small and already connected.
            for a,b in combinations(members,2):add(a,b,block)
    for block,fields in BLOCKS.items():
        valid=[k for k in ids if all(positive(records[k].get(f)) is not None for f in fields)]
        if not valid:continue
        values=np.log(np.array([[positive(records[k][f]) for f in fields] for k in valid]))
        tree=cKDTree(values)
        radius=math.log(POLICY["tonnage_ratio"] if block=="mt_tonnage" else POLICY["dimension_ratio"])
        # Identical dimension vectors have the same ranked witnesses. Keep one
        # extra group for the query's own vessel and one for truncation evidence.
        groups=[records[k]["vessel_candidate_id"] for k in valid]
        limit=POLICY["max_intrinsic_groups_per_record_per_block"]
        witnesses={}
        for i,k in progress(enumerate(valid),total=len(valid),desc="VTOR "+block+" candidate block"):
            audit[block]["queries"]+=1
            point=tuple(values[i])
            if point not in witnesses:
                hits=tree.query_ball_point(values[i],radius,p=np.inf)
                scores=np.max(np.abs(values[hits]-values[i]),axis=1).tolist()
                # IDs in valid are lexical, so the integer index breaks ties identically.
                nearest={}
                for _,j in sorted(zip(scores,hits)):
                    nearest.setdefault(groups[j],j)
                    if len(nearest)==limit+2:break
                witnesses[point]=tuple(nearest.values())
            ranked=[j for j in witnesses[point] if groups[j]!=groups[i]]
            if len(ranked)>limit:audit[block]["truncated_queries"]+=1
            for j in ranked[:limit]:add(k,valid[j],block)
    # Same acquisition context and SAR time bound; geographically close
    # observations with conflicting or missing identity remain candidates.
    by_take=defaultdict(list)
    for k in ids:
        r=records[k]
        if r["sar_position"] is not None and r["sar_time"] is not None:by_take[r["data_take_group_id"]].append(k)
    block="same_take_geography"
    radius=2*math.sin(POLICY["geographic_radius_m"]/(2*EARTH_M))
    for members in progress(by_take.values(),desc="VTOR geographic candidate block"):
        values=np.array([xyz(records[k]["sar_position"]) for k in members]);tree=cKDTree(values)
        for i,k in enumerate(members):
            audit[block]["queries"]+=1
            hits=[]
            for j in tree.query_ball_point(values[i],radius):
                other=members[j]
                if other==k:continue
                dt=abs(signed_dt(records[k]["sar_time"],records[other]["sar_time"]))
                if dt>POLICY["max_temporal_seconds"]:continue
                hits.append((float(np.linalg.norm(values[i]-values[j])),other))
            hits.sort();limit=POLICY["max_geographic_neighbors_per_record"]
            if len(hits)>limit:audit[block]["truncated_queries"]+=1
            for _,other in hits[:limit]:add(k,other,block)
    names=("legacy_vessel","legacy_temporal","exact_mmsi","exact_imo","exact_name","exact_callsign",*BLOCKS,"same_take_geography")
    accounting=[dict(block=b,**{f:audit[b][f] for f in ("queries","candidate_edges","truncated_queries","skipped_buckets","skipped_records")}) for b in names]
    return pairs,accounting


def compare(a,b,blocks):
    x,y=state(a["mmsi"],b["mmsi"]),state(a["imo"],b["imo"])
    cohort=("both_agree" if x==y=="agree" else "one_agrees_other_conflicts" if {x,y}=={"agree","conflict"}
            else "identifier_conflict" if "conflict" in (x,y) else "one_agrees" if "agree" in (x,y) else "no_identifier_agreement")
    sar_dt=signed_dt(a["sar_time"],b["sar_time"]);ais_dt=signed_dt(a["ais_time"],b["ais_time"])
    ad=geodistance(a["ais_position"],b["ais_position"])
    def ratio(r,f,g):
        x,y=positive(r.get(f)),positive(r.get(g))
        return x/y if x is not None and y is not None else None
    row=dict(observation_id_a=a["observation_id"],observation_id_b=b["observation_id"],
        vessel_id_a=a["vessel_candidate_id"],vessel_id_b=b["vessel_candidate_id"],
        same_vessel=a["vessel_candidate_id"]==b["vessel_candidate_id"],same_time=a["time_candidate_id"]==b["time_candidate_id"],
        same_take=a["data_take_group_id"]==b["data_take_group_id"],same_scene=a["scene_id"]==b["scene_id"],
        blocks=";".join(sorted(blocks)),mmsi_state=x,imo_state=y,name_state=state(a["name"],b["name"]),
        callsign_state=state(a["callsign"],b["callsign"]),
        name_similarity=SequenceMatcher(None,a["name"],b["name"],autojunk=False).ratio() if a["name"] and b["name"] else None,
        ais_type_state=state(a.get("ais_ship_type_group"),b.get("ais_ship_type_group")),
        mt_type_state=state(normalize_text(a.get("mt_elaborated_type")),normalize_text(b.get("mt_elaborated_type"))),
        flag_state=state(normalize_text(a.get("mt_flag")),normalize_text(b.get("mt_flag"))),identity_cohort=cohort,
        sar_dt_s=abs(sar_dt) if sar_dt is not None else None,ais_dt_s=abs(ais_dt) if ais_dt is not None else None,
        sar_distance_m=geodistance(a["sar_position"],b["sar_position"]),ais_distance_m=ad,
        projected_distance_m=geodistance(a["projected_position"],b["projected_position"]),
        ais_implied_speed_knots=ad/abs(ais_dt)/0.514444444444 if ais_dt not in (None,0) and ad is not None else None,
        simultaneous_ais_position_difference=(ad>0) if ais_dt==0 and ad is not None else None,
        same_dynamic_payload=(a["dynamic_hash"]==b["dynamic_hash"]) if a["dynamic_complete"] and b["dynamic_complete"] else None,
        sog_a=a["sog"],sog_b=b["sog"],cog_a=a["cog"],cog_b=b["cog"],navigation_a=a["navigation"],navigation_b=b["navigation"],
        ais_ratio_relative=differences(ratio(a,*BLOCKS["ais_dimensions"]),ratio(b,*BLOCKS["ais_dimensions"]))[1],
        mt_ratio_relative=differences(ratio(a,*BLOCKS["mt_dimensions"]),ratio(b,*BLOCKS["mt_dimensions"]))[1])
    for f in FIELDS:row[f+"_abs"],row[f+"_relative"]=differences(a.get(f),b.get(f))
    for dim,af,mf in (("length","ais_length_m","mt_length_overall_m"),("width","ais_width_m","mt_width_extreme_m")):
        row["cross_ais_mt_"+dim+"_ab_relative"]=differences(a.get(af),b.get(mf))[1]
        row["cross_ais_mt_"+dim+"_ba_relative"]=differences(b.get(af),a.get(mf))[1]
    return row


def analyze(records,vessels,legacy_pairs):
    pairs,audit=discover(records,legacy_pairs)
    t={k:[] for k in SPECS};t["blocking_audit"]=audit
    members=defaultdict(list);groups=defaultdict(list)
    for k,r in sorted(records.items()):members[r["vessel_candidate_id"]].append(r)
    require(set(members)=={v["vessel_id"] for v in vessels},"Vessel coverage mismatch")
    for (a,b),blocks in progress(sorted(pairs.items()),desc="VTOR compare candidate evidence"):
        row=compare(records[a],records[b],blocks);t["identity_pairs"].append(row)
        if not row["same_vessel"]:groups[tuple(sorted((row["vessel_id_a"],row["vessel_id_b"])))].append(row)
    def minimum(rows,key):
        vals=[r[key] for r in rows if r[key] is not None];return min(vals) if vals else None
    for (a,b),edges in sorted(groups.items()):
        t["group_pairs"].append(dict(vessel_id_a=a,vessel_id_b=b,observation_pair_count=len(edges),
            blocks=";".join(sorted({s for r in edges for s in r["blocks"].split(";")})),
            both_identifier_agreement_pairs=sum(r["identity_cohort"]=="both_agree" for r in edges),
            identifier_conflict_pairs=sum("conflict" in (r["mmsi_state"],r["imo_state"]) for r in edges),
            same_take_pairs=sum(r["same_take"] for r in edges),same_scene_pairs=sum(r["same_scene"] for r in edges),
            minimum_sar_distance_m=minimum(edges,"sar_distance_m"),minimum_ais_length_relative=minimum(edges,"ais_length_m_relative"),
            minimum_mt_length_relative=minimum(edges,"mt_length_overall_m_relative")))
    for v in progress(sorted(vessels,key=lambda x:x["vessel_id"]),desc="VTOR group history and static support"):
        g=v["vessel_id"];rows=members[g];intervals=defaultdict(list)
        for field in ("mmsi","imo","name","callsign"):
            by_value=defaultdict(list)
            for x in rows:
                if x[field] is not None:by_value[x[field]].append(x)
            for value,rr in sorted(by_value.items()):
                dates=sorted(r["sar_time"] for r in rr if r["sar_time"] is not None)
                t["identifier_intervals"].append(dict(vessel_id=g,field=field,value=value,observations=len(rr),
                    data_takes=len({r["data_take_group_id"] for r in rr}),first_observed_utc=dates[0].isoformat() if dates else None,
                    last_observed_utc=dates[-1].isoformat() if dates else None))
                if dates:intervals[field].append((dates[0],dates[-1]))
        overlap=any(max(a[0],b[0])<=min(a[1],b[1]) for a,b in combinations(intervals["mmsi"],2))
        dates=sorted(r["sar_time"] for r in rows if r["sar_time"] is not None)
        t["group_profiles"].append(dict(vessel_id=g,status=v["status"],observations=len(rows),
            time_candidates=len({r["time_candidate_id"] for r in rows}),data_takes=len({r["data_take_group_id"] for r in rows}),
            **{"distinct_"+f:len({r[f] for r in rows if r[f] is not None}) for f in ("imo","mmsi","name","callsign")},
            same_scene_pairs=sum(a["scene_id"]==b["scene_id"] for a,b in combinations(rows,2)),
            overlapping_mmsi_intervals=overlap,first_sar_utc=dates[0].isoformat() if dates else None,last_sar_utc=dates[-1].isoformat() if dates else None))
        for r in rows:
            k=r["observation_id"];dt=signed_dt(r["ais_time"],r["sar_time"])
            t["position_residuals"].append(dict(observation_id=k,vessel_id=g,time_id=r["time_candidate_id"],product_type=r["product_type"],
                ais_to_sar_dt_s=abs(dt) if dt is not None else None,ais_to_sar_signed_dt_s=dt,
                original_to_projected_m=geodistance(r["ais_position"],r["projected_position"]),
                projected_to_sar_m=geodistance(r["projected_position"],r["sar_position"]),
                original_to_sar_m=geodistance(r["ais_position"],r["sar_position"]),match_distance_m=r["match_distance"],
                sog_knots=r["sog"],cog_deg=r["cog"],heading_deg=r["heading"],navigation_status=r["navigation"],
                position_accuracy=r["accuracy"],dynamic_payload_sha256=r["dynamic_hash"],dynamic_payload_complete=r["dynamic_complete"]))
            for f in STATIC:
                val=r.get(f);observed=val is not None
                rr=[x for x in rows if x["data_take_group_id"]!=r["data_take_group_id"] and x.get(f) is not None]
                vals=[x[f] for x in rr];nums=[positive(x) for x in vals] if f in FIELDS else []
                nums=[x for x in nums if x is not None]
                t["static_support"].append(dict(observation_id=k,vessel_id=g,field=f,observed=observed,
                    other_take_support=len({x["data_take_group_id"] for x in rr}),other_take_value_count=len(vals),
                    other_take_min=min(nums) if nums else None,other_take_max=max(nums) if nums else None,
                    other_take_distinct_values=len(set(vals))))
    return t


def summary(t):
    p=t["identity_pairs"];g=t["group_profiles"];r=t["position_residuals"]
    complete=[x for x in r if x["dynamic_payload_complete"]]
    return dict(observations=len(r),vessel_candidates=len(g),identity_pairs=len(p),cross_group_pairs=len(t["group_pairs"]),
        cross_group_observation_pairs=sum(not x["same_vessel"] for x in p),same_group_observation_pairs=sum(x["same_vessel"] for x in p),
        new_geographic_pairs=sum("same_take_geography" in x["blocks"].split(";") and "legacy_temporal" not in x["blocks"].split(";") for x in p),
        geographic_pairs=sum("same_take_geography" in x["blocks"].split(";") for x in p),
        legacy_temporal_pairs=sum("legacy_temporal" in x["blocks"].split(";") for x in p),
        identifier_conflict_pairs=sum("conflict" in (x["mmsi_state"],x["imo_state"]) for x in p),
        both_identifier_agreement_pairs=sum(x["identity_cohort"]=="both_agree" for x in p),
        blocking_truncated_queries=sum(x["truncated_queries"] for x in t["blocking_audit"]),
        blocking_skipped_buckets=sum(x["skipped_buckets"] for x in t["blocking_audit"]),
        position_residual_records=len(r),distinct_complete_dynamic_payloads=len({x["dynamic_payload_sha256"] for x in complete}),
        complete_dynamic_payload_records=len(complete),static_missing_with_other_take_support=sum(not x["observed"] and x["other_take_support"]>0 for x in t["static_support"]),
        groups_with_multiple_imo=sum(x["distinct_imo"]>1 for x in g),groups_with_multiple_mmsi=sum(x["distinct_mmsi"]>1 for x in g))


def validate(t,observations,vessels,legacy_pairs):
    obs=vtor.index(observations,"observation_id");vs=vtor.index(vessels,"vessel_id")
    require(set(vtor.index(t["position_residuals"],"observation_id"))==set(obs),"Position coverage differs")
    require(set(vtor.index(t["group_profiles"],"vessel_id"))==set(vs),"Group coverage differs")
    seen=set();cross=Counter();counts=Counter();legacy_seen=set();within_seen=set()
    for p in t["identity_pairs"]:
        a,b=p["observation_id_a"],p["observation_id_b"]
        require(a<b and a in obs and b in obs and (a,b) not in seen,"Duplicate/orphan identity pair")
        seen.add((a,b));x,y=obs[a],obs[b]
        require(p["vessel_id_a"]==x["vessel_candidate_id"] and p["vessel_id_b"]==y["vessel_candidate_id"],"Pair group mismatch")
        require(p["same_vessel"]==(p["vessel_id_a"]==p["vessel_id_b"]) and p["same_take"]==(x["data_take_group_id"]==y["data_take_group_id"]),"Pair context mismatch")
        blocks=p["blocks"].split(";");counts.update(blocks)
        require(p["same_scene"]==(x["scene_id"]==y["scene_id"]) and p["same_time"]==(x["time_candidate_id"]==y["time_candidate_id"]),"Pair scene/time mismatch")
        if "legacy_temporal" in blocks:legacy_seen.add((a,b))
        if "legacy_vessel" in blocks:within_seen.add((a,b))
        if "same_take_geography" in blocks:
            require(p["same_take"] and p["sar_dt_s"] is not None and p["sar_dt_s"]<=1200 and p["sar_distance_m"] is not None and p["sar_distance_m"]<=POLICY["geographic_radius_m"]+1e-6,"Geographic block mismatch")
        if not p["same_vessel"]:cross[tuple(sorted((p["vessel_id_a"],p["vessel_id_b"])))]+=1
    require({tuple(sorted((r["observation_id_a"],r["observation_id_b"]))) for r in legacy_pairs}==legacy_seen,"Legacy temporal pair lost or mislabeled")
    members=defaultdict(list)
    for k,row in obs.items():members[row["vessel_candidate_id"]].append(k)
    expected={pair for ids in members.values() for pair in combinations(sorted(ids),2)}
    require(within_seen==expected,"Legacy vessel pair lost or mislabeled")
    require(all(x["observations"]==len(members[x["vessel_id"]]) for x in t["group_profiles"]),"Group observation counts differ")
    require(len(t["group_pairs"])==len(cross) and cross=={(r["vessel_id_a"],r["vessel_id_b"]):r["observation_pair_count"] for r in t["group_pairs"]},"Group pair accounting differs")
    audit=vtor.index(t["blocking_audit"],"block")
    require(set(audit)=={"legacy_vessel","legacy_temporal","exact_mmsi","exact_imo","exact_name","exact_callsign",*BLOCKS,"same_take_geography"} and set(counts)<=set(audit),"Unknown or missing candidate block")
    require(all(counts[k]==r["candidate_edges"] for k,r in audit.items()),"Blocking accounting differs")
    require(len(t["static_support"])==len(obs)*len(STATIC) and {(x["observation_id"],x["field"]) for x in t["static_support"]}=={(k,f) for k in obs for f in STATIC},"Static support coverage differs")
    for x in t["position_residuals"]+t["static_support"]:
        require(x["vessel_id"]==obs[x["observation_id"]]["vessel_candidate_id"],"Evidence membership mismatch")
    require(all(x["vessel_id"] in vs for x in t["identifier_intervals"]),"Orphan identifier interval")
    return True


def arrow(name,rows):
    import pyarrow as pa
    types={"s":pa.string(),"i":pa.int64(),"f":pa.float64(),"b":pa.bool_()}
    schema=pa.schema([(f,types[k]) for f,k in (x.split(":") for x in SPECS[name].split())])
    return pa.Table.from_pylist(rows,schema=schema)


def source_tables(product):
    import pyarrow.parquet as pq
    return [pq.read_table(product/(name+".parquet")).to_pylist() for name in ("observations","source_records","vessels","temporal_candidates")]


@vtor.verified_once(SCHEMA)
def verify(directory,product):
    import pyarrow.parquet as pq
    m=verify_manifest(directory,SCHEMA)
    require(m["identity"]["structural_manifest"]==sha256_file(product/"manifest.json"),"VTOR parent manifest differs")
    require(set(m["files"])=={k+".parquet" for k in SPECS}|{"schema.json","policy.json","summary.json"},"Identity file set differs")
    require(read_json(directory/"policy.json")==POLICY and read_json(directory/"schema.json")==SPECS,"Identity schema/policy differs")
    t={}
    for name in SPECS:
        tab=pq.read_table(directory/(name+".parquet"))
        require(tab.schema==arrow(name,[]).schema and tab.num_rows==m["counts"][name],"Identity relation schema/count differs")
        t[name]=tab.to_pylist()
    o,_,v,p=source_tables(product);validate(t,o,v,p)
    require(summary(t)==read_json(directory/"summary.json"),"Identity summary differs")
    return m


def build(root,product):
    import pyarrow
    import pyarrow.parquet as pq
    import scipy
    root=Path(root).resolve();product=Path(product)
    # Public caller supplies an already built/verified structural product.
    vtor.verify(product)
    identity={"schema":SCHEMA,"version":VERSION,"policy":POLICY,"structural_manifest":sha256_file(product/"manifest.json"),
        "generator":sha256_file(Path(__file__)),"numpy":np.__version__,"scipy":scipy.__version__,"pyarrow":pyarrow.__version__}
    parent=acq.filesystem_path(root/"enhancements/metadata/vtor_identity"/VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():verify(dest,product);return dest
    o,s,v,p=source_tables(product);records=records_from_source(o,s)
    t=analyze(records,v,p);validate(t,o,v,p)
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        for name,rows in progress(t.items(),desc="Write VTOR identity diagnostics"):
            table=arrow(name,rows);path=stage/(name+".parquet")
            pq.write_table(table,path,compression="zstd")
            require(pq.read_table(path).equals(table),"Identity Parquet readback differs")
        write_json(stage/"schema.json",SPECS);write_json(stage/"policy.json",POLICY);write_json(stage/"summary.json",summary(t))
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "counts":{k:len(v) for k,v in t.items()},"files":{p.name:sha256_file(p) for p in sorted(stage.iterdir())}})
        # Release the large in-memory pair graph before reading persisted tables.
        del t,records,rows,table,o,s,v,p
        verify(stage,product);acq.publish_directory(stage,dest)
    print("VTOR identity diagnostics:",dest,flush=True)
    return dest
