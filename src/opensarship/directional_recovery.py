"""Split-independent directional recovery evidence; never overwrite native or compact rasters.

Candidate effective annotations are intentionally separate from production VQA
selection until scientific review. All dynamic donor values are observed, not
recursively imputed; no geographic-only identity promotion.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
import math
import tempfile
import numpy as np
import pandas as pd
from . import acquisition as acq, image_geometry as geo
from .angle_math import bow_orientation
from .ground_plane import transform_angle, transform_points
from .ground_plane_review import pairing, figure, finish, display, read_full, decode, time_delta
from .ground_plane_quality import geo_candidates, resolve_or_build_full, build_quality
from .ground_plane_manifest import verify_ground_manifest
from .orientation_enhancements import POLICY as OLD
from .measurement_quality import assess_manual_length, POLICY as LENGTH_POLICY
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, plain, require, verify_manifest, read_partition, read_json, write_json
from .unsplit_geometry_report import build_unsplit_geometry
from .vqa import resolve_image_path
from . import recovery_diagnostics as diag

SCHEMA="opensarship-directional-recovery-v1"
VERSION="v0.3.0"
POLICY={"local_deg":2.0,"corner_deg":6.0,"pair_frame_deg":6.0,"donor_distance_m":100.0,
        "donor_sar_seconds":30.0,"donor_ais_seconds":120.0,"manual_tolerance_deg":OLD["manual_tolerance_deg"],
        "course_min_knots":OLD["course_support_min_knots"],"course_support_deg":OLD["course_support_deg"],
        "course_conflict_deg":OLD["course_conflict_deg"],"course_manual_conflict_deg":OLD["course_manual_conflict_deg"],
        "heading_conflict_action":"candidate_withhold_if_moving_course_manual_corroborate","zero_bearing_action":"conditional_not_sentinel"}

def circ(a,b):
    return geo.circular_error(a,b) if a is not None and b is not None else None

def axial(a,b):
    e=circ(a,b)
    return min(e,180-e) if e is not None else None

def jacobian(row,g,local_limit=None,corner_limit=None):
    """Direction-only gate; absolute center residual is deliberately not a gate."""
    local=geo.number(g.get("inner_outer_direction_error_deg"))
    corner=geo.number(g.get("corner_direction_error_deg"))
    local_limit=POLICY["local_deg"] if local_limit is None else local_limit
    corner_limit=POLICY["corner_deg"] if corner_limit is None else corner_limit
    if local is None or corner is None or local>local_limit or corner>corner_limit:
        return None
    # A failed scale/shear check can be masked by the legacy control_residual status.
    vals=[geo.number(g.get(k)) for k in ("j_east_per_x","j_east_per_y","j_north_per_x","j_north_per_y")]
    scale=geo.sampling(row)
    if scale is None or any(v is None for v in vals):return None
    j=np.array(vals).reshape(2,2);lengths=np.linalg.norm(j,axis=0)
    if min(lengths)<=0 or abs(np.linalg.det(j))<1e-12:return None
    if np.any(np.abs(lengths/scale-1)>geo.POLICY["max_scale_relative_error"]):return None
    if abs(float(j[:,0]@j[:,1]/np.prod(lengths)))>geo.POLICY["max_axis_cosine"]:return None
    return j

def position_pass(g):
    vals=[geo.number(g.get(k)) for k in ("target_error_px","median_loo_error_px","p90_loo_error_px")]
    return all(v is not None and v<=geo.POLICY[k] for v,k in zip(vals,("max_target_error_px","max_median_loo_error_px","max_p90_loo_error_px")))

def vessel_ok(row):
    rec=row.get("reconstruction_record") or {}
    return rec.get("object_status")=="ship_candidate_not_independently_verified" and not (rec.get("identity") or {}).get("flag_identity_conflict") and not row.get("flag_identity_conflict")

def native_points(row,im):
    reg=im.get("crop_registration") or {};c=im.get("characterization") or {}
    if reg.get("crop_status")!="offset_candidate":return {}
    vals=[geo.number(reg.get(k)) for k in ("crop_origin_x_px","crop_origin_y_px","crop_center_x_px","crop_center_y_px")]
    w,h=geo.number(c.get("image_width_px")),geo.number(c.get("image_height_px"))
    if any(v is None for v in vals) or w is None or h is None:return {}
    ox,oy,cx,cy=vals;points={"center":[cx,cy]}
    for k in ("head","tail"):
        x,y=[geo.number(row.get("sar_"+k+"_"+axis)) for axis in ("x","y")]
        if x is None or y is None:return {}
        x-=ox;y-=oy
        if not (0<=x<w and 0<=y<h):return {}
        points[k]=[x,y]
    return points if points["head"]!=points["tail"] else {}

def eligible_images(row):
    return [im for im in row.get("image_records",[]) if native_points(row,im)]

def pair_gate(p):
    return (not p["identity_conflict"] and bool(p["identity_evidence"]) and p["scene_overlap_seconds"]>0
            and p["center_chord_distance_m"] is not None and p["center_chord_distance_m"]<=POLICY["donor_distance_m"]
            and p["sar_time_difference_sec"] is not None and p["sar_time_difference_sec"]<=POLICY["donor_sar_seconds"])

def donor_values(rows,pairs):
    """Conservative missing-only observed geographic H/C recovery before adjudication."""
    links=defaultdict(set)
    for p in pairs:
        if pair_gate(p):
            a,b=p["slc_observation_id"],p["grd_observation_id"]
            links[a].add(b);links[b].add(a)
    result={}
    for oid,row in rows.items():
        donors=sorted(links[oid]);values={}
        if not vessel_ok(row):result[oid]=values;continue
        for key,field in (("H","ais_true_heading_deg"),("C","ais_course_over_ground_deg")):
            value=geo.valid_angle(row.get(field))
            if value is not None:
                values[key]={"value":value,"source":"observed","donor":None};continue
            # No ambiguous one-to-many matching or chain propagation.
            # A strict link is not a persistent vessel identity or unique AIS
            # transmission; dynamic values must stay within the temporal event.
            if len(donors)!=1 or len(links[donors[0]])!=1:continue
            d=rows[donors[0]]
            if not vessel_ok(d):continue
            dt=time_delta(d.get("ais_datetime_utc"),row.get("sar_datetime_utc"))
            v=geo.valid_angle(d.get(field))
            if dt is None or dt>POLICY["donor_ais_seconds"] or v is None:continue
            if key=="C":
                speed=geo.number(d.get("ais_speed_over_ground_knots"))
                if speed is None or speed<POLICY["course_min_knots"]:continue
            # Raw donor validity is separate from image frame. Conflicting donor
            # motion may support review, not automatic copying of C.
            dh=geo.valid_angle(d.get("ais_true_heading_deg"));dc=geo.valid_angle(d.get("ais_course_over_ground_deg"))
            if key=="C" and dh is not None and dc is not None and circ(dh,dc)>POLICY["course_conflict_deg"]:continue
            values[key]={"value":v,"source":"same_take_observed_donor","donor":d["observation_id"]}
        result[oid]=values
    return result

def adjudicate(row,g,values,registered):
    """M anchors the axis; H first and C second resolve its polarity when supported."""
    j=jacobian(row,g);ok=vessel_ok(row)
    m=bow_orientation(row) if registered and ok else None
    ht=values.get("H",{}).get("value");ct=values.get("C",{}).get("value")
    h=geo.geographic_to_image(ht,j) if j is not None and ht is not None and ok else None
    c=geo.geographic_to_image(ct,j) if j is not None and ct is not None and ok else None
    n=geo.geographic_to_image(0,j) if j is not None and ok else None
    speed=geo.number(row.get("ais_speed_over_ground_knots"))
    moving=speed is not None and speed>=POLICY["course_min_knots"]
    hc=circ(ht,ct)
    # Compare physical ground-plane directions, not anisotropic native pixel angles.
    # Direction-only frame quality does not certify absolute chip position;
    # keep endpoint/crop registration and positional evidence independent.
    spacing=geo.sampling(row)
    t=np.diag([*spacing,1.]) if spacing is not None else np.eye(3)
    ground=lambda a:transform_angle(t,a) if a is not None else None
    hm=axial(ground(h),ground(m));cm=axial(ground(c),ground(m))
    suspect=bool(moving and hc is not None and hc>POLICY["course_conflict_deg"] and hm is not None and hm>POLICY["manual_tolerance_deg"] and cm is not None and cm<=POLICY["course_support_deg"])
    # Accepted v0.17 candidate policy (docs/v0.17_scientific_decision_register.md).
    # Moving C aligned with the manual axis can flag H, but axial agreement
    # cannot prove bow polarity or independently identify a faulty AIS sensor.
    # Retain raw H; exact zero alone is never grounds for rejection. This
    # candidate output is not the production VQA adjudication policy.
    he=None if suspect else h
    ce=c if moving else None
    if ce is not None and he is not None and hc is not None and hc>POLICY["course_conflict_deg"]:ce=None
    star=None;basis="manual_unavailable" if m is None else "manual_uncorroborated"
    prior=(row.get("orientation_record") or {}).get("manual_corrected_deg")
    if m is not None:
        if he is not None and hm<=POLICY["manual_tolerance_deg"]:
            star=m if circ(ground(he),ground(m))<=90 else (m+180)%360;basis="heading_manual"
        elif ce is not None and cm<=POLICY["manual_tolerance_deg"]:
            star=m if circ(ground(ce),ground(m))<=90 else (m+180)%360;basis="course_manual"
        elif he is not None or ce is not None:
            basis="manual_conflict"
        elif prior is not None and geo.valid_angle(prior) is not None and axial(prior,m)<1e-6:
            star=prior;basis="prior_manual"
        else:
            # Preserve uncorroborated native manual axis, not a newly verified bow.
            star=m;basis="manual_uncorroborated"
    if ce is not None and m is not None:
        e=circ(ground(ce),ground(star)) if star is not None and basis!="manual_uncorroborated" else cm
        if e is not None and e>POLICY["course_manual_conflict_deg"]:ce=None
    h_reason=None if he is not None else "heading_course_manual_conflict" if suspect else "heading_unavailable" if ht is None else "direction_frame_or_identity_unavailable"
    c_reason=None if ce is not None else "course_unavailable" if ct is None else "speed_unavailable" if speed is None else "course_low_speed" if not moving else "direction_frame_or_identity_unavailable" if c is None else "heading_course_conflict" if he is not None and hc is not None and hc>POLICY["course_conflict_deg"] else "course_manual_conflict"
    m_reason=None if m is not None else "manual_endpoints_or_identity_unavailable"
    star_reason=None if star is not None else basis
    return {"H_withheld_reason":h_reason,"C_withheld_reason":c_reason,"M_withheld_reason":m_reason,"M_star_withheld_reason":star_reason,
            "position_pass":position_pass(g),"direction_frame_candidate":j is not None and ok,
            "frame_verified":False,"manual_registered":registered,"geographic_H":ht,"geographic_C":ct,
            "H_source":values.get("H",{}).get("source"),"C_source":values.get("C",{}).get("source"),
            "H_donor":values.get("H",{}).get("donor"),"C_donor":values.get("C",{}).get("donor"),
            "native_H_raw_candidate":h,"native_C_raw_candidate":c,"native_north":n,
            "native_H":he,"native_C":ce,"native_M":m,"native_M_star":star,
            "ground_H":ground(he),"ground_C":ground(ce),"ground_M":ground(m),"ground_M_star":ground(star),"ground_north":ground(n),
            "M_star_basis":basis,"M_star_flipped":star is not None and circ(star,m)>90,
            "M_star_corroborated":star is not None and basis in ("heading_manual","course_manual"),
            "heading_conflict":suspect,"H_zero_conflict":bool(suspect and ht==0),"H_exact_zero":ht==0,"C_exact_zero":ct==0,"H_C_true_deg":hc,"H_M_ground_axial_deg":hm,"C_M_ground_axial_deg":cm,
            "speed_knots":speed,"local_error_deg":geo.number(g.get("inner_outer_direction_error_deg")),
            "corner_error_deg":geo.number(g.get("corner_direction_error_deg")),"target_error_px":geo.number(g.get("target_error_px")),
            "prior_H_eligible":bool((row.get("orientation_record") or {}).get("flag_heading_eligible")),
            "prior_C_eligible":bool((row.get("orientation_record") or {}).get("flag_course_eligible")),
            "prior_M_eligible":bool((row.get("orientation_record") or {}).get("flag_manual_orientation_eligible")),
            "candidate_only":True}

def frame_comparison(s,g,sj,gj):
    if sj is None or gj is None:return {}
    ss,gs=geo.sampling(s),geo.sampling(g)
    st,gt=np.diag([*ss,1.]),np.diag([*gs,1.])
    errs=[circ(transform_angle(st,geo.geographic_to_image(a,sj)),transform_angle(gt,geo.geographic_to_image(a,gj))) for a in (0,90,180,270)]
    sm=bow_orientation(s) if eligible_images(s) else None
    gm=bow_orientation(g) if eligible_images(g) else None
    return {"ground_frame_max_error_deg":max(errs),"ground_frame_agrees":max(errs)<=POLICY["pair_frame_deg"],
            "ground_manual_axial_error_deg":axial(transform_angle(st,sm) if sm is not None else None,transform_angle(gt,gm) if gm is not None else None)}

@contextmanager
def report_stage(dest):
    """Verify the fingerprinted staging directory before an atomic publication."""
    dest=acq.filesystem_path(dest)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=dest.parent) as tmp:
        # verify_manifest checks the directory basename as well as its contents.
        stage=Path(tmp)/dest.name
        stage.mkdir()
        yield stage
        verify_manifest(stage,SCHEMA)
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)


def compute(rows, gs, qrecords):
    """Shared v0.3.0 candidate rules. No plots, report reads or label writes."""
    require(set(rows) == set(gs), "Recovery geometry population mismatch")
    population = list(rows.values())
    pairs = pairing(population)
    locations = geo_candidates(population)
    donor=donor_values(rows,pairs)
    compact={z["observation_id"] for z in qrecords if z["flag_compact_vqa_geometry_eligible"]}
    labels=[];measure=[];image_labels=[]
    for oid,row in progress(rows.items(),desc="Independent directional and measurement recovery"):
        registered=eligible_images(row)
        p=adjudicate(row,gs[oid],donor[oid],bool(registered))
        for im in registered:
            image_labels.append({"observation_id":oid,"source_image_id":im["image_id"],"representation":"native_"+row["product_type"],
                                 "candidate_only":True,"H":p["native_H"],"C":p["native_C"],"M":p["native_M"],"M_star":p["native_M_star"],
                                 "M_star_basis":p["M_star_basis"],"H_donor":p["H_donor"],"C_donor":p["C_donor"]})
        labels.append({"observation_id":oid,"scene_id":row["scene_id"],"product_type":row["product_type"],"compact_geometry_eligible":oid in compact,**p})
        measure.append({"observation_id":oid,"product_type":row["product_type"],"scene_id":row["scene_id"],**assess_manual_length(row)})
    lookup={z["observation_id"]:z for z in labels};ml={z["observation_id"]:z for z in measure}
    for z in qrecords:
        if not z["flag_compact_vqa_geometry_eligible"]:continue
        p=lookup[z["observation_id"]]
        # Apply the actual stored native-to-compact affine to each image's
        # bearings, rather than copying a numeric angle from another frame.
        t=np.asarray(z["transform"],float)
        vals={k:transform_angle(t,p["native_"+k]) if p["native_"+k] is not None else None for k in ("H","C","M","M_star")}
        image_labels.append({"observation_id":z["observation_id"],"source_image_id":z["image_id"],
            "representation":"compact_SLC","candidate_only":True,**vals,
            "M_star_basis":p["M_star_basis"],"H_donor":p["H_donor"],"C_donor":p["C_donor"]})
    require(len({(z["source_image_id"],z["representation"]) for z in image_labels})==len(image_labels),"Duplicate recovery image/frame record")
    pair_rows=[]
    for p in pairs:
        s,g=rows[p["slc_observation_id"]],rows[p["grd_observation_id"]];a,b=ml[s["observation_id"]],ml[g["observation_id"]]
        sl,gl=a["endpoint_ground_length_m"],b["endpoint_ground_length_m"]
        pair_rows.append({**p,**frame_comparison(s,g,jacobian(s,gs[s["observation_id"]]),jacobian(g,gs[g["observation_id"]])),
            "strict_donor_candidate":pair_gate(p),"slc_length_m":sl,"grd_length_m":gl,
            "length_delta_m":sl-gl if sl is not None and gl is not None else None,
            "slc_incidence_deg":s.get("sar_incidence_angle_deg"),"slc_ground_axis_deg":lookup[s["observation_id"]]["ground_M"],
            "slc_ais_length_m":s.get("ais_length_m"),"grd_ais_length_m":g.get("ais_length_m"),
            "slc_mt_length_m":s.get("mt_length_overall_m"),"grd_mt_length_m":g.get("mt_length_overall_m"),
            "slc_length_flagged":a["flag_manual_length_inconsistent"],"grd_length_flagged":b["flag_manual_length_inconsistent"],
            "slc_ais_datetime_utc":s.get("ais_datetime_utc"),"grd_ais_datetime_utc":g.get("ais_datetime_utc"),
            "slc_direction_frame_available":lookup[s["observation_id"]]["direction_frame_candidate"],
            "grd_direction_frame_available":lookup[g["observation_id"]]["direction_frame_candidate"],
            "slc_ais_sar_offset_sec":time_delta(s.get("ais_datetime_utc"),s.get("sar_datetime_utc")),
            "grd_ais_sar_offset_sec":time_delta(g.get("ais_datetime_utc"),g.get("sar_datetime_utc")),
            "slc_navigation_status":s.get("ais_navigation_status_code"),"grd_navigation_status":g.get("ais_navigation_status_code"),
            "slc_ais_message_id":s.get("ais_message_id"),"grd_ais_message_id":g.get("ais_message_id"),
            "slc_speed_knots":s.get("ais_speed_over_ground_knots"),"grd_speed_knots":g.get("ais_speed_over_ground_knots")})
    return lookup, ml, image_labels, pair_rows, locations


def build(root,inputs,source,quality):
    root=acq.filesystem_root(Path(root));inputs=Path(inputs);source,quality=map(acq.filesystem_path,(source,quality))
    gm=verify_ground_manifest(quality)
    require(gm["identity"]["source_manifest_sha256"]==sha256_file(source/"manifest.json") and gm["identity"]["input_manifest_sha256"]==sha256_file(inputs/"manifest.json"),"Recovery imagery lineage mismatch")
    geometry=build_unsplit_geometry(root,inputs)
    frame,_=read_partition(inputs,"all")
    rows={r["observation_id"]:plain(r) for r in frame.to_dict("records")}
    gs={r["observation_id"]:plain(r) for r in pd.read_parquet(geometry/"geometry_candidates.parquet").to_dict("records")}
    identity={"schema":SCHEMA,"policy":POLICY,"length_policy":LENGTH_POLICY,"input_manifest":sha256_file(inputs/"manifest.json"),
              "geometry_manifest":sha256_file(geometry/"manifest.json"),"quality_manifest":sha256_file(quality/"manifest.json"),
              "generator":sha256_file(Path(__file__)),"diagnostics_helper":sha256_file(Path(diag.__file__)),"measurement_helper":sha256_file(Path(__file__).with_name("measurement_quality.py"))}
    parent=root/"reports/directional_recovery"/VERSION;parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():verify_manifest(dest,SCHEMA);return dest,read_json(dest/"summary.json")
    qrecords=read_json(quality/"records.json")
    lookup, ml, image_labels, pair_rows, locations = compute(rows, gs, qrecords)
    labels, measure = list(lookup.values()), list(ml.values())
    with report_stage(dest) as stage:
        df=pd.DataFrame(labels);md=pd.DataFrame(measure);pg=pd.DataFrame(pair_rows)
        df.to_csv(stage/"directional_observations.csv",index=False)
        df.to_parquet(stage/"directional_observations.parquet",index=False)
        pd.DataFrame(image_labels).to_parquet(stage/"directional_image_candidates.parquet",index=False)
        df.loc[df.heading_conflict].to_csv(stage/"heading_conflicts.csv",index=False)
        diag.heading_population(stage,df)
        diag.manual_population(stage,df)
        md.to_csv(stage/"measurement_quality.csv",index=False)
        md.loc[md.flag_manual_length_inconsistent].to_csv(stage/"manual_length_withheld.csv",index=False)
        pg.to_csv(stage/"matched_frame_validation.csv",index=False)
        pg.loc[pg.same_ais_message_id.eq(True) & ((pg.ais_time_difference_sec.fillna(0)>0)|(pg.heading_difference_deg.fillna(0)>0)|(pg.course_difference_deg.fillna(0)>0))].to_csv(stage/"ais_message_disagreements.csv",index=False)
        pd.DataFrame(locations).to_csv(stage/"location_donor_candidates.csv",index=False)
        coverage=[]
        for name,group in (("GRD",df[df.product_type.eq("GRD")]),("native SLC",df[df.product_type.eq("SLC")]),("Ground-plane SLC",df[df.compact_geometry_eligible])):
            for k in ("H","C","M","M_star"):
                coverage.append({"representation":name,"annotation":k,"observations":len(group),
                    "prior":int(group["prior_"+("M" if k=="M_star" else k)+"_eligible"].sum()),"proposed":int(group[("ground_" if name=="Ground-plane SLC" else "native_")+k].notna().sum())})
        cov=pd.DataFrame(coverage);cov.to_csv(stage/"directional_availability.csv",index=False)
        sensitivity=[]
        for typ in ("GRD","SLC"):
            group=[(oid,row) for oid,row in rows.items() if row["product_type"]==typ]
            for local,corner in ((1.,6.),(2.,2.),(2.,6.),(5.,15.)):
                passed=[oid for oid,row in group if jacobian(row,gs[oid],local,corner) is not None]
                sensitivity.append({"product_type":typ,"local_limit_deg":local,"corner_limit_deg":corner,
                    "observations":len(group),"direction_pass":len(passed),"direction_and_position_pass":sum(position_pass(gs[oid]) for oid in passed)})
        pd.DataFrame(sensitivity).to_csv(stage/"direction_threshold_sensitivity.csv",index=False)
        f,ax=figure(stage,(1,3),(13,4))
        for a,(name,g) in zip(ax.flat,cov.groupby("representation",sort=False)):
            x=np.arange(len(g));a.bar(x-.18,g.prior,.36,label="Prior eligible");a.bar(x+.18,g.proposed,.36,label="Proposed")
            a.set(xticks=x,xticklabels=g.annotation,title=name,ylabel="Observations");a.legend()
        f.suptitle("Directional annotation availability by product and representation")
        finish(f,stage/"directional_availability.png")
        f,ax=figure(stage,(1,2),(12,5))
        ax[0,0].scatter(df.target_error_px,df.local_error_deg,s=4,alpha=.25);ax[0,0].axhline(2,ls="--");ax[0,0].axvline(3,ls=":");ax[0,0].set(xlabel="Position residual (native px)",ylabel="Local angular disagreement (deg)")
        ax[0,1].scatter(df.target_error_px,df.corner_error_deg,s=4,alpha=.25);ax[0,1].axhline(6,ls="--");ax[0,1].axvline(3,ls=":");ax[0,1].set(xlabel="Position residual (native px)",ylabel="Corner angular disagreement (deg)")
        f.suptitle("Independent positional and directional geometry gates")
        ax[0,0].set_title("(a) Local direction consistency")
        ax[0,1].set_title("(b) Corner direction consistency")
        finish(f,stage/"independent_geometry_gates.png")
        diag.matched_population(stage,pg)
        diag.paired_provenance(stage,pg,df)
        diag.final_quality_reports(stage,root,inputs,rows,df,md,pg,qrecords,native_points)
        # Inspect all reported manual-length discrepancies >10 m, including the
        # accepted 11.7 m case, and the proposed heading-conflict population.
        review_cases=[(z["observation_id"],"length") for z in measure if z["absolute_error_m"] is not None and z["absolute_error_m"]>10]
        review_cases += [(z["observation_id"],"heading") for z in labels if z["heading_conflict"]]
        # Additional moving H/C near-perpendicular examples, beyond the legacy gate.
        extra=df.loc[df.H_C_true_deg.between(75,105) & df.speed_knots.ge(POLICY["course_min_knots"])]
        for _,group in extra.groupby(["product_type","H_exact_zero"],sort=True):
            review_cases.extend((oid,"heading_near90") for oid in group.observation_id.head(12))
        counters=Counter();sample_index=[]
        for oid,kind in progress(review_cases,desc="Render measurement and heading diagnostics"):
            counters[kind]+=1
            row=rows[oid];p=lookup[oid];m=ml[oid]
            page=f"review_{kind}_{counters[kind]:03d}.png"
            entry={"observation_id":oid,"kind":kind,"index":counters[kind],"native_path":None,"page":None,
                   "status":"registered_uint8_unavailable","detail":None,"attempted_page":page}
            registered=[im for im in eligible_images(row) if im["benchmark"]["image_representation"]=="Patch_Uint8"]
            fallback=[im for im in row.get("image_records",[]) if im["benchmark"]["image_representation"]=="Patch_Uint8"]
            im=next(iter(registered or fallback),None)
            if im is not None:
                path=resolve_image_path(im["path"],root/"dataset")
                require(sha256_file(path)==im["benchmark"]["file_sha256"],"Review source hash mismatch")
                entry["native_path"]="dataset/"+im["path"]
                try:
                    a=decode(path.read_bytes(),"Patch_Uint8");spacing=geo.sampling(row)
                    if spacing is None:raise ValueError("Physical sampling unavailable")
                    f,ax=figure(stage,(1,2),(12,6))
                    display(ax[0,0],a,"(a) Native raster",spacing)
                    pts=native_points(row,im)
                    angles={k:p["native_"+k] for k in ("H","C","M","M_star")}
                    angles.update(north=p["native_north"],H=p["native_H_raw_candidate"],C=p["native_C_raw_candidate"])
                    display(ax[0,1],a,"(b) Raw H/C and proposed M/M*",spacing,pts,angles,overlays=bool(pts))
                    for label in ax[0,1].texts:
                        if label.get_text()=="C (candidate)" and p["native_C"] is None:label.set_text("C (held)")
                        if label.get_text()=="H (candidate)" and p["H_zero_conflict"]:label.set_text("H (zero; withheld)")
                        elif label.get_text()=="H (candidate)" and p["heading_conflict"]:label.set_text("H (conflict; withheld)")
                    if not pts:ax[0,1].set_title("(b) Registration unavailable — no overlay")
                    title=(f"Manual length {m['manual_length_m']:.1f} m; projected {m['endpoint_ground_length_m']:.1f} m | {m['measurement_status']}" if kind=="length" else
                           f"H–C {p['H_C_true_deg']:.1f}° | H={p['geographic_H']}° C={p['geographic_C']}° | SOG={p['speed_knots']} kt | {p['M_star_basis']}")
                    f.suptitle(title+"\n"+oid,fontsize=9,wrap=True)
                    finish(f,stage/page)
                    entry.update(page=page,status="rendered" if pts else "rendered_unregistered_fallback")
                except Exception as exc:
                    entry.update(status="render_error",detail=f"{type(exc).__name__}: {exc}")
            else:entry["detail"]="No native Patch_Uint8 in research image records"
            if entry["status"]!="rendered":
                print(f"Diagnostic {page}: {entry['status']} {entry['detail'] or ''}",flush=True)
            if entry["page"] is None:
                f,ax=figure(stage,(1,1),(10,3));ax[0,0].axis("off")
                ax[0,0].text(.5,.5,entry["status"]+"\n"+str(entry["detail"]),ha="center",va="center",wrap=True)
                f.suptitle(oid,fontsize=9,wrap=True);finish(f,stage/page);entry["page"]=page
            sample_index.append(entry)
        pd.DataFrame(sample_index).to_csv(stage/"diagnostic_sample_paths.csv",index=False)
        diag.render_manual_outliers(stage,pg,rows,root,quality,qrecords,native_points,resolve_image_path,decode,lookup)
        unknown=[p for p in locations if p["location_review_candidate"] and not p["identity_agreement"]]
        index=diag.render_locations(stage,unknown,rows,root,quality,qrecords,native_points,resolve_image_path,decode,lookup,gs,jacobian,frame_comparison)
        summary={"candidate_only":True,"observations":len(df),"matched_pairs":len(pg),"strict_donor_pairs":int(pg.strict_donor_candidate.sum()),
                 "location_unconfirmed":len(unknown),"location_rendered":sum(z["render_status"]=="rendered" for z in index),
                 "direction_frame_candidates":int(df.direction_frame_candidate.sum()),"direction_without_position":int((df.direction_frame_candidate&~df.position_pass).sum()),
                 "manual_length_withheld":int(md.flag_manual_length_inconsistent.sum()),"heading_conflicts":int(df.heading_conflict.sum()),
                 "H_donor_recovered":int(df.H_donor.notna().sum()),"C_donor_recovered":int(df.C_donor.notna().sum()),
                 "matched_frames_agree":int(pg.get("ground_frame_agrees",pd.Series(dtype=bool)).eq(True).sum()),
                 "manual_star_corroborated":int(df.M_star_corroborated.sum()),"manual_star_flipped":int(df.M_star_flipped.sum()),
                 "H_exact_zero":int(df.H_exact_zero.sum()),"C_exact_zero":int(df.C_exact_zero.sum()),
                 "H_zero_conflicts":int(df.H_zero_conflict.sum()),
                 "heading_conflict_H_retained":int(df.loc[df.heading_conflict,"native_H"].notna().sum()),
                 "manual_axis_outliers_gt30":int(pg.get("ground_manual_axial_error_deg",pd.Series(dtype=float)).gt(30).sum()),
                 "diagnostic_render_errors":sum(z["status"]=="render_error" for z in sample_index),
                 "diagnostic_unavailable":sum(z["status"]=="registered_uint8_unavailable" for z in sample_index),
                 "diagnostic_unregistered_fallback":sum(z["status"]=="rendered_unregistered_fallback" for z in sample_index)}
        require(len(index)==len(unknown),"Missing unconfirmed donor index records")
        write_json(stage/"summary.json",summary)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
    print("Verified directional recovery report:",acq.ordinary_path(dest),flush=True)
    return dest,summary

def run(root,enhancement_version="unsplit_v1"):
    from .unsplit_inputs import build_unsplit_inputs
    inputs=build_unsplit_inputs(root,enhancement_version)
    source=resolve_or_build_full(root,inputs)
    quality,_=build_quality(root,inputs,source)
    return build(root,inputs,source,quality)
