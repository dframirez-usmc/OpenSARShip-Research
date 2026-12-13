"""Split-independent directional candidates and conservative quarantine.

No original labels are overwritten. Agreement gates identify candidates, not
independent ground truth. No directional VQA labels are approved in this version.
"""
from collections import Counter, defaultdict
from pathlib import Path
import tempfile
import numpy as np
import pandas as pd
from . import acquisition as acq, image_geometry as geo
from .pipeline import load_tables, _verify_checkpoint, sha256_file
from .split_exports import digest, plain, require, verify_manifest, write_json, read_json

VERSION="0.4.1"
SCHEMA="opensarship-orientation-enhancement-v1"
POLICY={"manual_tolerance_deg":30.,"course_support_deg":15.,"course_conflict_deg":45.,"course_manual_conflict_deg":45.,
        "course_support_min_knots":2.5,"temporal_exclusion":False,"max_ais_sar_offset_sec":120.,
        "allowed_geometry_status":"candidate","approval":"candidate_only","crop_convention":"sorted_bounds_native_axes_v1","primary_order":["identity","vessel","geometry","motion","independent_fields"]}
STATES=("non_vessel_or_ambiguous","geometry_unverified","heading_unavailable",
        "manual_unavailable","orientation_conflict","time_unverified","time_conflict",
        "motion_conflict","aligned_corroborated","reversed_corroborated",
        "aligned_heading_manual","reversed_heading_manual","aligned_course_manual","reversed_course_manual","identity_conflict","reference_unavailable","manual_uncorroborated")
CROP_STATES=("standalone_unverified","shape_unverified","coordinates_missing",
             "corner_order_unverified","extent_mismatch","center_outside_crop","offset_candidate")
CROP_FIELDS=("sar_upper_left_x","sar_upper_left_y","sar_lower_right_x","sar_lower_right_y","center_x","center_y")


def crop_registration(row,image,w,h):
    """Sorted XML bounds, assumed unchanged native raster axes; not verified axes."""
    g=image.get("geometry") or {}
    result={"crop_status":"shape_unverified","crop_convention":POLICY["crop_convention"],
            "crop_origin_x_px":None,"crop_origin_y_px":None,"crop_center_x_px":None,"crop_center_y_px":None,
            "crop_signed_delta_x":None,"crop_signed_delta_y":None,"flag_crop_bounds_reordered":False,
            "flag_crop_axes_verified":False}
    if image["benchmark"]["image_representation"]=="Standalone_Uint8":
        result["crop_status"]="standalone_unverified";return result
    if g.get("flag_patch_shape_match") is not True or g.get("xml_shape_status") not in ("extent","extent_plus_one"):
        return result
    coords=[geo.number(row.get(k)) for k in CROP_FIELDS]
    if any(v is None for v in coords):
        result["crop_status"]="coordinates_missing";return result
    x0,y0,x1,y1,cx,cy=coords
    dx,dy=x1-x0,y1-y0
    result.update(crop_signed_delta_x=dx,crop_signed_delta_y=dy,flag_crop_bounds_reordered=dx<0 or dy<0)
    if w not in (abs(dx),abs(dx)+1) or h not in (abs(dy),abs(dy)+1):
        result["crop_status"]="extent_mismatch";return result
    xmin,ymin=min(x0,x1),min(y0,y1)
    x,y=cx-xmin,cy-ymin
    if not (0<=x<w and 0<=y<h):
        result["crop_status"]="center_outside_crop";return result
    result.update(crop_status="offset_candidate",crop_origin_x_px=xmin,crop_origin_y_px=ymin,
                  crop_center_x_px=x,crop_center_y_px=y)
    return result


def crop_diagnostic(row,image,w,h):
    return crop_registration(row,image,w,h)["crop_status"]


def adjudicate(row,g):
    """Compute fixed policy on one observation, independent of split membership."""
    from .angle_math import bow_orientation
    ht=geo.valid_angle(row.get("ais_true_heading_deg"))
    ct=geo.valid_angle(row.get("ais_course_over_ground_deg"))
    m=bow_orientation(row)
    h=geo.valid_angle(g.get("candidate_ais_image_heading_deg"))
    c=geo.valid_angle(g.get("candidate_ais_image_course_deg"))
    speed=geo.number(row.get("ais_speed_over_ground_knots"))
    nav=geo.number(row.get("ais_navigation_status_code"))
    time=geo.number(row.get("derived_ais_sar_time_offset_sec"))
    err=geo.circular_error(h,m) if h is not None and m is not None else None
    ce=geo.circular_error(ht,ct) if ht is not None and ct is not None else None
    moving=speed is not None and speed>=POLICY["course_support_min_knots"]
    supportive=ce is not None and ce<=POLICY["course_support_deg"]
    motion_conflict=moving and ce is not None and ce>POLICY["course_conflict_deg"]
    motion_assessable=moving and ce is not None
    time_conflict=abs(time)>POLICY["max_ais_sar_offset_sec"] if time is not None else None
    vessel_ok=row["reconstruction_record"]["object_status"]=="ship_candidate_not_independently_verified"
    identity_conflict=(row.get("reconstruction_record",{}).get("identity",{}).get("flag_identity_conflict",row.get("flag_identity_conflict")) is True)
    common=("identity_conflict" if identity_conflict else "non_vessel_or_ambiguous" if not vessel_ok else None)
    geographic_common=common or ("geometry_unverified" if g["status"]!="candidate" else None)
    heading_reason=geographic_common or ("heading_unavailable" if ht is None or h is None else None)
    course_reason=common or ("course_unavailable" if ct is None else
                            "course_speed_unavailable" if speed is None else "course_low_speed" if not moving else
                            geographic_common or ("course_unavailable" if c is None else
                            "direction_motion_conflict" if motion_conflict else None))
    # H remains the preferred reference. When H corroborates the manual axis,
    # compare C to that directed M*. Otherwise test the nearest manual axis.
    cm_raw=geo.circular_error(c,m) if c is not None and m is not None else None
    cm_axial=min(cm_raw,180-cm_raw) if cm_raw is not None else None
    hm_aligned=m if err is not None and err<=POLICY["manual_tolerance_deg"] else ((m+180)%360 if err is not None and 180-err<=POLICY["manual_tolerance_deg"] else None)
    cm_test=None; cm_conflict=False
    if course_reason is None and cm_axial is not None:
        cm_test=geo.circular_error(c,hm_aligned) if heading_reason is None and hm_aligned is not None else cm_axial
        cm_conflict=cm_test>POLICY["course_manual_conflict_deg"]
        if cm_conflict: course_reason="course_manual_conflict"
    # Preserve valid H during course disagreement; only C is withheld.
    reference=h if heading_reason is None else c if course_reason is None else None
    ref_kind="heading" if heading_reason is None else "course" if course_reason is None else None
    diagnostic_ref=reference if reference is not None else h
    re=geo.circular_error(diagnostic_ref,m) if diagnostic_ref is not None and m is not None else None
    mode="unavailable" if re is None else ("aligned" if re<=POLICY["manual_tolerance_deg"] else
          "reversed" if 180-re<=POLICY["manual_tolerance_deg"] else "conflict")
    proposed=m if mode=="aligned" else (m+180)%360 if mode=="reversed" else None
    orientation_conflict=(min(err,180-err)>POLICY["manual_tolerance_deg"]) if err is not None else None
    if common: state=common
    elif m is None: state="manual_unavailable"
    elif reference is None and ht is None and (ct is None or not moving or cm_conflict):
        state="manual_uncorroborated";proposed=m;mode="uncorroborated"
    elif geographic_common: state=geographic_common
    elif reference is None: state="reference_unavailable"
    elif mode=="conflict": state="orientation_conflict"
    else: state=mode+("_course_manual" if ref_kind=="course" else "_corroborated" if supportive and course_reason is None else "_heading_manual")
    candidate=state.startswith(("aligned_","reversed_")) or state=="manual_uncorroborated"
    manual_reason=None if candidate else state
    # Only accepted-by-heuristic candidates get a proposed enhanced label.
    # All remain candidate-only until chip axes and bow direction are reviewed.
    return {"observation_id":row["observation_id"],"scene_id":row["scene_id"],
            "geometry_status":g["status"],"ais_true_heading_deg":ht,"ais_course_over_ground_deg":ct,
            "candidate_ais_image_heading_deg":h,"candidate_ais_image_course_deg":c,
            "candidate_north_image_deg":geo.valid_angle(g.get("candidate_north_image_deg")),
            "manual_original_deg":m,"manual_proposed_deg":proposed if candidate else None,
            "manual_reversal_proposed":candidate and mode=="reversed",
            "manual_corrected_deg":proposed if candidate else None,
            "manual_correction_provenance":("provisional_manual_uncorroborated" if mode=="uncorroborated" else "provisional_manual_reversed" if mode=="reversed" else "provisional_manual_aligned") if candidate else "omitted_directional_review",
            "flag_heading_manual_disagreement":orientation_conflict,"flag_motion_disagreement":bool(motion_conflict) if motion_assessable else None,
            "flag_temporal_disagreement":time_conflict,"flag_geometry_unverified":g["status"]!="candidate",
            "flag_manual_unavailable":m is None,"flag_heading_unavailable":ht is None,"flag_vessel_ineligible":not vessel_ok,
            "candidate_preferred_heading_deg":h if heading_reason is None else None,
            "flag_heading_eligible":heading_reason is None,"flag_course_eligible":course_reason is None,
            "flag_manual_orientation_eligible":candidate,"heading_omission_reason":heading_reason,
            "course_omission_reason":course_reason,"manual_omission_reason":manual_reason,
            "manual_reference":ref_kind,"manual_hypothetical_deg":proposed,
            "manual_reference_error_deg":re,
            "candidate_axial_orientation_deg":proposed%180 if candidate else None,
            "heading_manual_error_deg":err,"heading_manual_axial_error_deg":min(err,180-err) if err is not None else None,
            "heading_manual_proposed_error_deg":geo.circular_error(reference,proposed) if candidate and reference is not None else None,
            "heading_course_true_error_deg":ce,"course_manual_raw_error_deg":cm_raw,
            "course_manual_axial_error_deg":cm_axial,"course_manual_test_error_deg":cm_test,
            "flag_course_manual_disagreement":cm_conflict if cm_test is not None else None,"speed_knots":speed,"navigation_status_code":nav,
            "ais_sar_time_offset_sec":time,"ais_rate_of_turn_raw":plain(row.get("ais_rate_of_turn_raw")),
            "course_corroborates":bool(supportive and course_reason is None),"angular_mode":mode,"orientation_status":state,
            "flag_orientation_candidate":candidate,"flag_provisional_heading_manual_eligible":candidate and heading_reason is None,
            "flag_provisional_course_eligible":course_reason is None,
            "flag_directional_vqa_eligible":False,
            "flag_course_vqa_eligible":False}


def identity(root,cfg):
    from . import observation_reconstruction as rec, angle_math
    from .preparation import REFERENCE
    import pyarrow, scipy
    return {"schema":SCHEMA,"version":VERSION,"policy":POLICY,
            "reference_sha256":sha256_file(root/REFERENCE),
            "phase7_sha256":_verify_checkpoint(cfg,7)["checkpoint_sha256"],
            "phase8_sha256":_verify_checkpoint(cfg,8)["checkpoint_sha256"],
            "reconstruction_manifest_sha256":sha256_file(root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"),
            "generator_sha256":sha256_file(Path(__file__)),"geometry_sha256":sha256_file(Path(geo.__file__)),
            "bow_helper_sha256":sha256_file(Path(angle_math.__file__)),
            "numpy_version":np.__version__,"pandas_version":pd.__version__,"scipy_version":scipy.__version__,"pyarrow_version":pyarrow.__version__}


def product_path(root,cfg):
    i=identity(root,cfg)
    return root/"enhancements/metadata/vessel_orientation"/("v"+VERSION)/digest(i),i


def load_orientation(root,cfg):
    root=Path(root).resolve();dest,_=product_path(root,cfg)
    if not dest.is_dir(): raise ValueError("Current orientation enhancement missing; run build_enhancements.py first")
    manifest=verify_manifest(dest,SCHEMA)
    require(manifest.get("candidate_only") is True,"Orientation product approval policy differs")
    labels=pd.read_parquet(dest/"orientation_labels.parquet")
    require(labels.observation_id.is_unique and len(labels)==manifest["observations"],"Orientation population mismatch")
    require(not labels.flag_directional_vqa_eligible.any() and not labels.flag_course_vqa_eligible.any(),"Unexpected approved directions")
    return dest,labels


def build_orientation(root):
    """Use verified Phase 7/8 plus reconstruction, never Phase 10 or split exports."""
    from .preparation import latest_prepared
    from .observation_reconstruction import load_observation_reconstruction
    root=Path(root).resolve();cfg,_,_=latest_prepared(root)
    dest,i=product_path(root,cfg)
    if dest.exists():
        load_orientation(root,cfg)
        return dest,read_json(dest/"summary.json")
    compiled=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    char=load_tables(cfg,8,["df_image_characteristics","df_image_geometry","df_image_research_eligibility"])
    from .identity_history import effective_observations
    obs=effective_observations(compiled["df_compiled"]);images=compiled["df_compiled_images"]
    rec=load_observation_reconstruction(root)
    require(obs.observation_id.is_unique and set(obs.observation_id)==set(rec.observation_id),"Orientation observation linkage differs")
    lookup=rec.set_index("observation_id").object_status.to_dict()
    gc={r["image_id"]:plain(r) for r in char["df_image_geometry"].to_dict("records")}
    cc={r["image_id"]:plain(r) for r in char["df_image_characteristics"].to_dict("records")}
    exclusions=char["df_image_research_eligibility"].set_index("image_id").flag_research_excluded.to_dict()
    require(set(images.image_id)==set(gc)==set(cc)==set(exclusions),"Orientation image linkage differs")
    by_obs=defaultdict(list)
    for b in images[["image_id","observation_id","image_representation"]].to_dict("records"):
        iid=b["image_id"];c=cc[iid]
        b["flag_image_usable"]=not bool(exclusions[iid]) and c["decode_status"]=="ok"
        by_obs[b["observation_id"]].append({"image_id":iid,"benchmark":plain(b),"geometry":gc[iid],"characterization":c})
    needed=set(geo.FIELDS)|set(CROP_FIELDS)|{"observation_id","scene_id","product_type","metadata_pass",
          "ais_true_heading_deg","ais_course_over_ground_deg","ais_speed_over_ground_knots","ais_navigation_status_code","flag_identity_conflict",
          "derived_ais_sar_time_offset_sec","ais_rate_of_turn_raw","sar_head_x","sar_head_y","sar_tail_x","sar_tail_y"}
    # Essential geometry inputs must exist; no implicit fabrication.
    require(set(geo.FIELDS[:4])<=set(obs.columns),"Required center metadata missing")
    frame=obs[[k for k in sorted(needed) if k in obs]].copy().sort_values("observation_id")
    frame["split"]="unassigned"
    frame["reconstruction_record"]=[{"object_status":lookup[oid]} for oid in frame.observation_id]
    frame["image_records"]=[by_obs[oid] for oid in frame.observation_id]
    records,scenes=geo.analyze(frame)
    geometry={r["observation_id"]:r for r in records}
    require(set(geometry)==set(frame.observation_id),"Geometry observation coverage differs")
    labels=[];image_rows=[]
    for row in frame.to_dict("records"):
        row=plain(row);oid=row["observation_id"]
        label=adjudicate(row,geometry[oid]);labels.append(label)
        for im in row["image_records"]:
            c=im["characterization"]
            crop=crop_registration(row,im,c.get("image_width_px"),c.get("image_height_px"))
            image_rows.append({"observation_id":oid,"image_id":im["image_id"],
                   "representation":im["benchmark"]["image_representation"],**crop,
                   "flag_orientation_candidate":label["flag_orientation_candidate"],
                   "flag_directional_vqa_eligible":False})
    require(len(labels)==len(obs) and len(image_rows)==len(images),"Orientation coverage differs")
    statuses=Counter(r["orientation_status"] for r in labels);crops=Counter(r["crop_status"] for r in image_rows)
    summary={"observations":len(labels),"images":len(image_rows),"status_counts":dict(statuses),
             "crop_status_counts":dict(crops),"candidate_count":sum(r["flag_orientation_candidate"] for r in labels),
             "reversal_count":sum(r["manual_reversal_proposed"] for r in labels),
             "independent_eligibility_counts":{k:sum(r[k] for r in labels) for k in ("flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible")},
             "approved_directional_labels":0,"candidate_only":True,
             "reordered_bounds_candidates":sum(r["crop_status"]=="offset_candidate" and r["flag_crop_bounds_reordered"] for r in image_rows),
             "independent_flag_counts":{k:sum(r.get(k) is True for r in labels) for k in ("flag_heading_manual_disagreement","flag_motion_disagreement","flag_course_manual_disagreement","flag_temporal_disagreement","flag_geometry_unverified","flag_manual_unavailable","flag_heading_unavailable","flag_vessel_ineligible")}}
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=dest.parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pd.DataFrame(labels).to_parquet(stage/"orientation_labels.parquet",index=False,compression="zstd")
        pd.DataFrame(image_rows).to_parquet(stage/"image_orientation_eligibility.parquet",index=False,compression="zstd")
        pd.DataFrame(records).to_parquet(stage/"geometry_candidates.parquet",index=False,compression="zstd")
        pd.DataFrame([r for r in labels if not r["flag_orientation_candidate"]]).to_csv(stage/"orientation_review_queue.csv",index=False)
        write_json(stage/"scene_diagnostics.json",scenes);write_json(stage/"summary.json",summary)
        write_json(stage/"adjudication_policy.json",POLICY)
        require(len(pd.read_parquet(stage/"orientation_labels.parquet"))==len(obs),"Orientation readback differs")
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":i,"identity_sha256":dest.name,
                   "observations":len(labels),"candidate_only":True,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    load_orientation(root,cfg)
    print("Orientation candidates:",summary,flush=True)
    return dest,summary
