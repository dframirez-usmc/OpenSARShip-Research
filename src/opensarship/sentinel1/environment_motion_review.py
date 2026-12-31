"""Offline diagnostic for reported AIS motion under modeled surface currents.

No ground-truth inference, label replacement, identity acceptance, or new
acquisition. All velocities are east/north in m/s, bearings clockwise from north.
"""
from collections import Counter
import json
import math
from pathlib import Path

from .. import acquisition as acq, vtor_canonical
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, environment_corpus as corpus, environment_context as env
from . import environment_pilot as pilot, enrichment_inventory as inv, snapshots, spatial_vtor as sv

FAMILY=("enhancements","sentinel1","environment_motion_review")
SCHEMA="opensarship-sentinel1-environment-motion-review-v2"
MIN_KNOTS=2.5
MAX_OFFSET_SECONDS=120.
CONFLICT_DEG=45.
KNOT_M_S=1852./3600.
POLICY=dict(min_speed_knots=MIN_KNOTS,max_ais_sar_offset_seconds=MAX_OFFSET_SECONDS,
    conflict_deg=CONFLICT_DEG,require_reported_sar_time=True,require_explicit_no_identity_conflict=True,
    canonical_omission="null_is_unevaluated; explicit true withheld; no eligibility inference",model="AIS ground vector minus primary surface current; 4h vector excursion disk sensitivity only",
    wind="wind from bearing relative to reported AIS heading; exposure only",acceptance="diagnostic_only")
SPEC=("observation_id:s scene_id:s position_id:s ais_record_id:s time_basis:s target_utc:s ais_datetime_utc:s "
      "ais_minus_sar_seconds:f omitted:b omission_status:s identity_conflict:b heading_deg:f course_deg:f sog_knots:f "
      "wind_status:s wind_speed_m_s:f wind_from_deg:f wind_relative_to_heading_deg:f "
      "current_status:s current_eastward_m_s:f current_northward_m_s:f current_speed_m_s:f "
      "current_toward_deg:f temporal_excursion_m_s:f ground_eastward_m_s:f ground_northward_m_s:f "
      "relative_eastward_m_s:f relative_northward_m_s:f relative_speed_m_s:f relative_course_deg:f "
      "ground_heading_difference_deg:f relative_heading_difference_deg:f difference_reduction_deg:f "
      "course_shift_deg:f current_to_ground_speed_ratio:f sensitivity_half_angle_deg:f "
      "relative_heading_difference_lower_deg:f relative_heading_difference_upper_deg:f "
      "transition:s sensitivity:s status:s")


def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)


def bearing(x):
    return float(x) if finite(x) and 0<=x<360 else None


def circ(a,b):
    return abs((a-b+180)%360-180)


def evaluate(o,a,t,w,c):
    """Conservative, local diagnostic only; the apparent water-relative course is not heading."""
    h=bearing(a.get("heading_deg"));g=bearing(a.get("course_deg"));s=a.get("speed_knots")
    s=float(s) if finite(s) and 0<=s<102.3 else None
    flag=json.loads(o["evidence_json"]).get("flag_identity_conflict")
    omitted=o["omitted"]
    require(omitted is None or type(omitted) is bool,"Invalid canonical omission flag")
    omission_status="canonical_eligibility_unevaluated" if omitted is None else "explicitly_omitted" if omitted else "explicitly_not_omitted"
    r=dict(observation_id=o["observation_id"],scene_id=o["scene_id"],position_id=t["position_id"],
        ais_record_id=a["ais_record_id"],time_basis=t["time_basis"],target_utc=t["sample_time_utc"],
        ais_datetime_utc=a["ais_datetime_utc"],omitted=omitted,omission_status=omission_status,identity_conflict=flag,
        heading_deg=h,course_deg=g,sog_knots=s,wind_status=w["status"],current_status=c["status"])
    if w["status"] in corpus.PRIMARY:
        r.update(wind_speed_m_s=w["speed_m_s"],wind_from_deg=w["direction_deg"])
    if c["status"] in corpus.PRIMARY:
        r.update(current_eastward_m_s=c["eastward_m_s"],current_northward_m_s=c["northward_m_s"],
            current_speed_m_s=c["speed_m_s"],current_toward_deg=c["direction_deg"],temporal_excursion_m_s=c["max_vector_delta_4h_m_s"])
    delta=None
    if t["sar_time_utc"] and a["ais_datetime_utc"]:
        try:delta=(inv.utc(a["ais_datetime_utc"])-inv.utc(t["sar_time_utc"])).total_seconds()
        except (ValueError,TypeError,OverflowError):pass
    r["ais_minus_sar_seconds"]=delta
    def finish(status):return corpus.typed(dict(r,status=status),SPEC)
    if omitted is True:return finish("explicit_omission_review")
    if flag is not False:return finish("identity_conflict_or_unavailable_review")
    if t["time_basis"]!="reported_sar_within_sensing" or delta is None or abs(delta)>MAX_OFFSET_SECONDS:return finish("time_support_review")
    if h is not None and r.get("wind_from_deg") is not None:
        r["wind_relative_to_heading_deg"]=(r["wind_from_deg"]-h+180)%360-180
    if h is None or g is None or s is None:return finish("reported_ais_motion_unavailable")
    if s<MIN_KNOTS:return finish("low_ground_speed_review")
    d=circ(h,g);r["ground_heading_difference_deg"]=d
    if c["status"] not in corpus.PRIMARY:return finish("primary_current_unavailable")
    u,v=c["eastward_m_s"],c["northward_m_s"];exc=c["max_vector_delta_4h_m_s"]
    require(all(finite(x) for x in (u,v,exc)) and exc>=0,"Invalid primary current vector")
    speed=s*KNOT_M_S;east=speed*math.sin(math.radians(g));north=speed*math.cos(math.radians(g))
    ue,un=east-u,north-v;rel=math.hypot(ue,un)
    r.update(ground_eastward_m_s=east,ground_northward_m_s=north,relative_eastward_m_s=ue,relative_northward_m_s=un,
        relative_speed_m_s=rel,current_to_ground_speed_ratio=math.hypot(u,v)/speed)
    if rel<MIN_KNOTS*KNOT_M_S:return finish("low_relative_speed_review")
    course=math.degrees(math.atan2(ue,un))%360
    dd=circ(h,course)
    transition=("conflict_reduced_below_gate" if d>CONFLICT_DEG>=dd else
        "conflict_introduced_above_gate" if dd>CONFLICT_DEG>=d else
        "both_above_gate" if d>CONFLICT_DEG else "both_at_or_below_gate")
    # Hypothetical disk bounded by observed temporal excursion; not an error bar.
    half=180. if exc>=rel else math.degrees(math.asin(exc/rel))
    lo,hi=max(0.,dd-half),min(180.,dd+half)
    sensitivity=("below_gate_across_excursion" if hi<=CONFLICT_DEG else
                 "above_gate_across_excursion" if lo>CONFLICT_DEG else "gate_sensitive_to_excursion")
    r.update(relative_course_deg=course,relative_heading_difference_deg=dd,difference_reduction_deg=d-dd,
        course_shift_deg=circ(g,course),transition=transition,sensitivity_half_angle_deg=half,
        relative_heading_difference_lower_deg=lo,relative_heading_difference_upper_deg=hi,sensitivity=sensitivity)
    return finish("water_relative_course_diagnostic")


@counted_operation
def run(root,corpus_path):
    root=acq.filesystem_root(Path(root))
    cp=ov.owned(root,corpus_path,corpus.FAMILY,direct=True);cm=bulk._plain_manifest(cp,corpus.SCHEMA)
    par=cm["identity"]["parents"]
    require(par["policy"]==corpus.POLICY and set(par["versions"])==set(env.PROVIDERS),"Expected complete two-provider corpus")
    tables={k:sv.rows(cp,k) for k in corpus.SPECS}
    require(all(len(v)==cm["counts"][k] and digest(v)==cm["identity"]["relations"][k] for k,v in tables.items()),"Corpus relation differs")
    plan,pt=pilot.read_plan(root,par["plan"]["path"])
    require(ov.ref(root,plan)==par["plan"],"Corpus plan fingerprint differs")
    source=read_json(plan/"manifest.json")["identity"]["parents"]["canonical"]
    canonical=ov.owned(root,source["path"],("enhancements","vtor","canonical",vtor_canonical.VERSION),direct=True)
    require(ov.ref(root,canonical)==source,"Canonical manifest fingerprint differs")
    manifest=bulk._plain_manifest(canonical,vtor_canonical.SCHEMA,only=["observations.parquet","ais_records.parquet"])
    obs=sv.rows(canonical,"observations");ais=sv.rows(canonical,"ais_records")
    require(len(obs)==manifest["counts"]["observations"] and len(ais)==manifest["counts"]["ais_records"],"Canonical relation counts differ")
    oi=sv.index(obs,lambda r:r["observation_id"]);ai=sv.index(ais,lambda r:r["observation_id"])
    ti=sv.index(pt["observation_targets"],lambda r:r["observation_id"])
    vi=sv.index(tables["observation_vectors"],lambda r:(r["observation_id"],r["provider"]))
    ci=sv.index(tables["observation_coverage"],lambda r:r["observation_id"])
    require(set(oi)==set(ai)==set(ti)==set(ci) and set(vi)=={(i,p) for i in oi for p in env.PROVIDERS},"Motion review observation roster differs")
    rows=[]
    for i in progress(sorted(oi),desc="Environmental AIS motion diagnostics",quiet=True):
        o,a,t=oi[i],ai[i],ti[i];w,c=vi[i,"era5"],vi[i,"globcurrent"]
        require(o["scene_id"]==t["scene_id"] and o["xml_record_id"]==a["xml_record_id"],"AIS and environmental lineage differs")
        for v in (w,c):
            require(all(v[k]==t[k] for k in ("observation_id","scene_id","position_id","latitude","longitude","time_basis"))
                and v["target_utc"]==t["sample_time_utc"] and v["dataset_version"]==par["versions"][v["provider"]]
                and v["status"]==ci[i][v["provider"]+"_status"],"Environmental vector target differs")
        rows.append(evaluate(o,a,t,w,c))
    ok=[r for r in rows if r["status"]=="water_relative_course_diagnostic"]
    summary=dict(observations=len(rows),diagnostic_rows=len(ok),status=dict(Counter(r["status"] for r in rows)),
        omission_status=dict(Counter(r["omission_status"] for r in rows)),
        diagnostic_omission_status=dict(Counter(r["omission_status"] for r in ok)),
        transitions=dict(Counter(r["transition"] for r in ok)),sensitivity=dict(Counter(r["sensitivity"] for r in ok)),
        reduced_conflict_stable_excursion=sum(r["transition"]=="conflict_reduced_below_gate" and r["sensitivity"]=="below_gate_across_excursion" for r in ok),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    out,_=snapshots.publish(root,FAMILY,SCHEMA,dict(corpus=ov.ref(root,cp),plan=ov.ref(root,plan),canonical=source,policy=POLICY),
        {"motion_review":SPEC},{"motion_review":rows},summary,csv_tables=("motion_review",))
    require(sv.rows(out,"motion_review")==rows,"Motion review readback differs")
    return out,summary
