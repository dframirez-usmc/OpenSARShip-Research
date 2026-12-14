"""Deterministic, provenance-aware SAR VQA records, serialized as typed Parquet."""
from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
import math
import re
import tempfile

from . import acquisition as acq
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .runtime import progress
from .split_exports import (SPLITS, SCHEMA as INPUT_SCHEMA, canonical, digest, plain,
                            read_partition, verify_manifest, require, write_json, read_json)

VERSION = "0.8.3"
SCHEMA = "opensarship-vqa-parquet-v3"
REGISTRY_VERSION = "0.7.0"
CONTEXT_VERSION = "0.2.0"
REPRESENTATIONS = ("Patch_Uint8", "Standalone_Uint8", "Patch", "Patch_Cal")
DEFAULT_REPRESENTATIONS = ("Patch_Uint8",)
POLARIZATIONS = ("VV", "VH", "HH", "HV")
# Each source field defines precisely one deterministic template.
AIS = "the Automatic Identification System"
MT = "MarineTraffic"
REGISTRY = {}


def _task(field, question, source, kind, unit=None, eligibility=None, **extra):
    REGISTRY[field] = {"question": question, "source": source, "kind": kind, "unit": unit,
                       "eligibility": eligibility, **extra}


for field, label, source, unit, flag in [
    ("ais_length_m","length",AIS,"meters","eligible_ais_length"),
    ("ais_width_m","width",AIS,"meters","eligible_ais_width"),
    ("mt_length_overall_m","length",MT,"meters","eligible_mt_length"),
    ("mt_width_extreme_m","width",MT,"meters","eligible_mt_width")]:
    _task(field,f"What is the {label} of the vessel according to the enhanced {source} annotations?",source,"positive",unit,flag,completed_static=True)
    _task("recovered_"+field,f"What is the {label} of the vessel inferred from same-vessel observations reported by {source}?",
          source,"positive",unit,recovered_static=field)
_task("sar_manual_length_m","What is the length of the vessel as measured by manual annotation?",
      "OpenSARShip manual annotation","positive","meters","eligible_sar_manual_length")
for namespace,source in (("ais",AIS),("marinetraffic",MT)):
    for level, label in (("category","broad vessel category"),("type","specific vessel type")):
        field=f"{namespace}_taxonomy_{level}"
        _task(field,f"What is the {label} according to the enhanced {source} taxonomy?",source,"text",taxonomy=namespace,level=level)
        _task("recovered_"+field,f"What is the {label} inferred from same-vessel observations reported by {source}?",
              source,"text",taxonomy=namespace,level=level,recovered=True)
_task("ais_speed_over_ground_knots",f"What is the speed over ground of the vessel as reported by {AIS}?",AIS,"nonnegative","knots",maximum=102.2,exploratory=True)
# Geographic source values and provisional fitted image angles are distinct.
# Only explicitly gated upstream candidates may generate experimental answers.
_task("derived_ais_image_course_deg",f"What is the AIS motion course of the vessel (direction of travel), in degrees clockwise from image up?",AIS,"angle","degrees",exploratory=True,native_only=True,direction="course",source_fields=["ais_course_over_ground_deg","orientation_record.candidate_ais_image_course_deg"])
_task("derived_ais_image_heading_deg",f"What is the AIS true heading of the vessel transformed into degrees clockwise from image up?",AIS,"angle","degrees",exploratory=True,native_only=True,direction="heading",source_fields=["ais_true_heading_deg","orientation_record.candidate_preferred_heading_deg"])
_task("derived_sar_image_orientation_deg","What is the manual annotation heading of the vessel (bow direction), in degrees clockwise from image up?",
      "OpenSARShip head and tail coordinates","angle","degrees",source_fields=["sar_head_x","sar_head_y","sar_tail_x","sar_tail_y","orientation_record.manual_proposed_deg"],native_only=True,direction="manual",exploratory=True)
_task("mt_gross_tonnage",f"What is the gross tonnage (enclosed volume index) of the vessel as reported by {MT}?",MT,"positive","gross tonnage",exploratory=True,completed_static=True)
_task("mt_deadweight_t",f"What is the deadweight (total load-carrying capacity) of the vessel as reported by {MT}?",MT,"positive","metric tons",exploratory=True,completed_static=True)
for namespace,source,l,w in (("ais",AIS,"ais_length_m","ais_width_m"),("mt",MT,"mt_length_overall_m","mt_width_extreme_m")):
    _task(namespace+"_aspect_ratio",f"What is the vessel length-to-width ratio according to the enhanced {source} annotations?",
          source,"positive","",aspect_ratio=[l,w],source_fields=[l,w])
# No raw ROT/draught encoding guesses, identities, names, flags or coordinates
# become questions. Gross tonnage is a dimensionless index, not a mass.
OBSERVED_FIELDS = tuple(k for k in REGISTRY if not k.startswith("recovered_"))
RECOVERED_FIELDS = tuple(k for k in REGISTRY if k.startswith("recovered_"))


def finite(value):
    value=plain(value)
    if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value):
        return value
    return None


from .angle_math import bow_orientation


ALIASES = {"search and rescue":"Search and rescue vessel",
           "wing-in-ground craft":"Wing-in-ground vessel",
           "wing in ground":"Wing-in-ground vessel"}
EXPANSIONS = {"LNG":"liquefied natural gas","LPG":"liquefied petroleum gas",
              "VLCC":"very large crude carrier","ULCC":"ultra large crude carrier",
              "RO-RO":"roll-on/roll-off","RORO":"roll-on/roll-off"}
UNKNOWN_TEXT={"","unknown","unmapped","reserved","unspecified","na","n/a","nan","none","-"}


def format_answer(value, task):
    if task["kind"]=="text":
        if not isinstance(value,str) or value.strip().casefold() in UNKNOWN_TEXT:
            return None,"unavailable_label"
        s=value.strip().replace("_"," ")
        if s.casefold() in ALIASES:
            return ALIASES[s.casefold()],None
        for key,replacement in EXPANSIONS.items():
            s=re.sub(r"(?<![A-Za-z])"+re.escape(key)+r"(?![A-Za-z])",replacement,s,flags=re.I)
        s=" ".join(s.split())
        return s[0].upper()+s[1:].lower(),None
    number=finite(value)
    if number is None:
        return None,"invalid_numeric"
    kind=task["kind"]
    if ((kind=="positive" and number<=0) or (kind=="nonnegative" and number<0)
            or (kind=="angle" and not 0<=number<360)
            or ("maximum" in task and number>task["maximum"])):
        return None,"outside_valid_range"
    # 359.96 degrees would round to 360.0, equivalent to 0.0.
    rounded=round(number,1)
    if kind=="angle":
        rounded%=360
    # "gross tonnage" is dimensionless; retain the name, not a mass unit.
    return f"{rounded:.1f}"+(f" {task['unit']}" if task["unit"] else ""),None


COMPLETED_PROVENANCE=("observed_source","same_vessel_observed_donors","cross_standard_translation")
ANSWER_POLICY="completed_pre_split_v2"
ANSWER_PROVENANCE=("observed_source","same_vessel_observed_donors","cross_standard_translation",
                   "derived_completed_aspect_ratio","provisional_geographic_heading","provisional_geographic_course",
                   "provisional_manual_aligned","provisional_manual_reversed","provisional_manual_uncorroborated")


def label_omitted(row,field):
    return field in (row.get("label_omissions") or {})


def static_answer(row,field):
    """Prefer verified upstream completion; never estimate from image or peers here."""
    if label_omitted(row,field):return None,"omitted_identity_conflict",[],["identity_conflict_review"]
    entry=row["reconstruction_record"]["static_attributes"].get(field,{})
    completed=entry.get("completed",{})
    value=finite(completed.get("value"))
    provenance=completed.get("provenance")
    donors=[d["observation_id"] for d in completed.get("donors",[])]
    flags=[]
    if value is not None and value>0 and provenance in ("observed_source","same_vessel_observed_donors"):
        if provenance=="same_vessel_observed_donors":
            require(bool(donors),"Recovered static measurement without original donors")
            if completed.get("donor_data_take_count")==1: flags.append("single_independent_donor_take")
        if not row["reconstruction_record"]["task_candidates"].get(field+"_completed",True):
            flags.append("completed_geometry_review")
        return value,provenance,donors,flags
    # A pair inconsistency is review evidence, not a proof that each positive
    # original measurement is wrong. Do not replace it with a guessed value.
    value=finite(row.get(field))
    if value is not None and value>0:
        if provenance=="invalid_observed_review": flags.append("original_geometry_review")
        return value,"observed_source",[],flags
    return None,"unavailable",[],[]


def direction_answer(row,kind):
    """Independent provisional targets; preserve raw measurements for review."""
    orient=row.get("orientation_record") or {}
    native_manual_only=(kind=="manual" and orient.get("orientation_status")=="manual_uncorroborated" and orient.get("flag_manual_orientation_eligible") is True)
    if orient.get("geometry_status")!="candidate" and not native_manual_only:
        return None,"unavailable",[],[],"geographic_to_image_frame_unverified"
    flags=["provisional_chip_axes_unverified"]
    key={"heading":"flag_heading_eligible","course":"flag_course_eligible","manual":"flag_manual_orientation_eligible"}[kind]
    reason_key={"heading":"heading_omission_reason","course":"course_omission_reason","manual":"manual_omission_reason"}[kind]
    if orient.get(key) is not True:
        return None,"unavailable",[],[],orient.get(reason_key) or "directional_adjudication_pending"
    field={"heading":"candidate_preferred_heading_deg","course":"candidate_ais_image_course_deg","manual":"manual_corrected_deg"}[kind]
    value=finite(orient.get(field))
    provenance=("provisional_geographic_heading" if kind=="heading" else
                "provisional_geographic_course" if kind=="course" else
                "provisional_manual_uncorroborated" if orient.get("orientation_status")=="manual_uncorroborated" else
                "provisional_manual_reversed" if orient.get("manual_reversal_proposed") else "provisional_manual_aligned")
    offset=finite(orient.get("ais_sar_time_offset_sec"))
    if offset is None or abs(offset)>120: flags.append("direction_time_offset_review")
    if kind=="manual" and orient.get("orientation_status")=="manual_uncorroborated": flags.append("manual_direction_uncorroborated")
    if kind=="heading" and orient.get("flag_motion_disagreement"): flags.append("heading_course_disagreement_review")
    if kind=="manual" and orient.get("manual_reference")=="course": flags.append("manual_course_reference")
    if kind=="manual" and orient.get("flag_course_manual_disagreement"): flags.append("course_manual_disagreement_review")
    return value,provenance,[],flags,None if value is not None else "missing_value"


def target(row, field, member_ids=None):
    """Select one completed target using identical TRAIN/TEST evidence rules."""
    task=REGISTRY[field];record=row["reconstruction_record"]
    if label_omitted(row,field.removeprefix("recovered_")):
        return None,None,None,"identity_conflict_label_omission"
    if record["object_status"]!="ship_candidate_not_independently_verified":
        return None,None,None,"non_vessel_or_ambiguous_object"
    if field=="sar_manual_length_m":
        from .measurement_quality import assess_manual_length
        if assess_manual_length(row)["flag_manual_length_inconsistent"]:
            return None,None,None,"manual_length_inconsistent"
    provenance="observed_source";donors=[];flags=[]
    if task.get("direction"):
        value,provenance,donors,flags,reason=direction_answer(row,task["direction"])
        if reason:return None,None,None,reason
    elif task.get("taxonomy"):
        completed=record["taxonomy"]["completed"][task["taxonomy"]]
        provenance=completed["provenance"]
        if provenance not in COMPLETED_PROVENANCE:
            return None,None,None,"unavailable_label"
        if task.get("recovered") and provenance!="same_vessel_observed_donors":
            return None,None,None,"not_same_vessel_recovery"
        donors=completed.get("donor_observation_ids",[])
        if provenance=="same_vessel_observed_donors":require(bool(donors),"Recovered taxonomy without donors")
        value=(completed.get("classification") or {}).get(task["level"])
        if record["taxonomy"].get("source_disagreement",{}).get("standard_crosswalk_disagreement"):
            flags.append("taxonomy_source_disagreement")
    elif task.get("aspect_ratio"):
        l,lp,ld,lf=static_answer(row,task["aspect_ratio"][0])
        w,wp,wd,wf=static_answer(row,task["aspect_ratio"][1])
        value=l/w if l is not None and w is not None else None
        provenance="derived_completed_aspect_ratio"
        donors=sorted(set(ld+wd));flags=lf+wf
        if value is not None and value<1:flags.append("width_exceeds_length_review")
    elif task.get("completed_static") or task.get("recovered_static"):
        value,provenance,donors,flags=static_answer(row,task.get("recovered_static",field))
        if task.get("recovered_static") and provenance!="same_vessel_observed_donors":
            return None,None,None,"not_same_vessel_recovery"
    else:
        value=plain(row.get(field))
        if value is None:
            state=plain(row.get("status_"+field))
            return None,None,None,("missing_"+str(state) if state else "missing_value")
        flag=task.get("eligibility")
        if flag and plain(row.get(flag)) is not True:
            return None,None,None,"task_ineligible"
    if value is None:return None,None,None,"missing_value"
    answer,reason=format_answer(value,task)
    if reason:return None,None,None,reason
    if field=="ais_speed_over_ground_knots":
        if value==102.2:flags.append("ais_speed_saturation_review")
        offset=finite(row.get("derived_ais_sar_time_offset_sec"))
        if offset is None or abs(offset)>120:flags.append("ais_speed_time_offset_review")
    return value,answer,{"provenance":provenance,"donor_observation_ids":sorted(set(donors)),
                         "review_flags":sorted(set(flags))},None


def image_target_skip(task,image):
    if not task.get("native_only"):return None
    g=image.get("geometry") or {}
    crop=image.get("crop_registration")
    if crop is not None and crop.get("crop_status")!="offset_candidate":return "orientation_frame_unverified"
    if (image["benchmark"]["image_representation"]=="Standalone_Uint8"
        or g.get("flag_patch_shape_match") is not True
        or g.get("xml_shape_status") not in ("extent","extent_plus_one")):
        return "orientation_frame_unverified"
    return None


def image_metadata(record):
    b,c=record["benchmark"],record["characterization"]
    return {"path":record["path"],"image_id":record["image_id"],"sha256":b["file_sha256"],
            "representation":b["image_representation"],"format":c.get("image_format"),
            "native_dtype":c.get("native_dtype"),"array_dtype":c.get("array_dtype"),
            "native_axes":c.get("native_axes"),"native_shape_json":c.get("native_shape_json"),
            "layout_status":c.get("layout_status"),"width_px":c.get("image_width_px"),
            "height_px":c.get("image_height_px"),"channel_count":c.get("image_channel_count"),
            "complex":c.get("flag_complex_array"),"polarization":b.get("resolved_polarization"),
            "source_image_id":b.get("source_image_id"),"product_type":b.get("product_type"),
            "content_status":b.get("content_status")}


def collection_metadata(row,image):
    parsed=parse_sentinel1_product(row["scene_id"])
    require(parsed["scene_parse_success"],"Cannot parse Sentinel-1 collection identifier")
    product=parsed["product_type"]
    require(product==image["product_type"],"Image product differs from collection")
    pol=image["polarization"]
    require(pol is None or pol in parsed["expected_polarizations"],"Unexpected image polarization")
    # Actual local acquisition/XML fields and explicitly identified geometric derivatives.
    result={"scene_id":row["scene_id"],"data_take_group_id":plain(row.get("data_take_group_id")),
            "satellite":parsed["satellite"],"acquisition_mode":parsed["acquisition_mode"],
            "acquisition_mode_description":parsed["acquisition_mode_description"],
            "product_type":product,"product_code":parsed["product_code"],
            "product_resolution_class":parsed["product_resolution"],
            "plane":"ground range" if product=="GRD" else "slant range",
            "polarization":pol,"product_polarizations":list(parsed["expected_polarizations"]),
            "polarization_band_order_verified":False,
            "sar_incidence_angle_deg":finite(row.get("sar_incidence_angle_deg")),
            "sar_elevation_angle_deg":finite(row.get("sar_elevation_angle_deg")),
            "range_pixel_spacing_m":finite(row.get("range_pixel_spacing_m")),
            "azimuth_pixel_spacing_m":finite(row.get("azimuth_pixel_spacing_m")),
            "metadata_incidence_near_deg":finite(row.get("metadata_incidence_near_deg")),
            "metadata_incidence_far_deg":finite(row.get("metadata_incidence_far_deg")),
            "metadata_range_looks":finite(row.get("metadata_range_looks")),
            "metadata_azimuth_looks":finite(row.get("metadata_azimuth_looks")),
            "metadata_pass":plain(row.get("metadata_pass")),
            "metadata_sample_type":plain(row.get("metadata_sample_type")),
            "metadata_radar_frequency_mhz":finite(row.get("metadata_radar_frequency_mhz")),
            "metadata_range_bandwidth_mhz":finite(row.get("metadata_range_bandwidth_mhz")),
            "metadata_azimuth_bandwidth_hz":finite(row.get("metadata_azimuth_bandwidth_hz")),
            "metadata_range_sampling_rate_mhz":finite(row.get("metadata_range_sampling_rate_mhz")),
            "metadata_prf_hz":finite(row.get("metadata_prf_hz")),
            "metadata_srgr_flag":plain(row.get("metadata_srgr_flag")),
            "metadata_first_line_utc":plain(row.get("metadata_first_line_utc")),
            "metadata_last_line_utc":plain(row.get("metadata_last_line_utc"))}
    incidence=result["sar_incidence_angle_deg"]
    r,a=result["range_pixel_spacing_m"],result["azimuth_pixel_spacing_m"]
    valid_incidence=incidence is not None and 0<incidence<90
    # Same local reference normal; not the spacecraft off-nadir angle.
    result["derived_grazing_angle_deg"]=90-incidence if valid_incidence else None
    # Flat, local surface approximation; never conflate spacing and resolution.
    ground_r=(r if product=="GRD" else r/math.sin(math.radians(incidence)) if valid_incidence else None) if r is not None and r>0 else None
    result["derived_ground_range_spacing_m"]=ground_r
    result["derived_native_pixel_area_m2"]=r*a if r is not None and a is not None and r>0 and a>0 else None
    result["derived_native_azimuth_to_range_spacing_ratio"]=a/r if r is not None and a is not None and r>0 and a>0 else None
    result["derived_ground_pixel_area_m2"]=ground_r*a if ground_r is not None and a is not None and a>0 else None
    return result


POL_TEXT={"VV":"vertical transmit and vertical receive","VH":"vertical transmit and horizontal receive",
          "HH":"horizontal transmit and horizontal receive","HV":"horizontal transmit and vertical receive"}


def collection_context(meta,image):
    """Fixed ordering, explicit units, only approved collection covariates."""
    satellite=meta["satellite"].replace("S1","Sentinel-1",1)
    product={"GRD":"ground range detected","SLC":"single look complex"}[meta["product_type"]]
    parts=[f"collected by {satellite} in {meta['acquisition_mode_description'].lower()} mode",f"processed as a {product} product"]
    if meta["polarization"] in POL_TEXT:
        parts.append(f"with {POL_TEXT[meta['polarization']]} polarization")
    else:
        parts.append("with native polarization channels whose band order is not verified")
    for key,text in (("sar_incidence_angle_deg","an incidence angle of {:.1f} degrees"),
                     ("range_pixel_spacing_m",meta["plane"]+" pixel spacing of {:.1f} meters"),
                     ("azimuth_pixel_spacing_m","azimuth pixel spacing of {:.1f} meters")):
        if meta.get(key) is not None:
            parts.append("with "+text.format(meta[key]))
    representation={"Patch_Uint8":"8-bit grayscale chip","Patch_RGB":"pseudocolor chip",
                    "Patch":"native numerical chip","Patch_Cal":"radiometrically calibrated numerical chip",
                    "Standalone_Uint8":"standalone 8-bit grayscale chip"}[image["representation"]]
    file_format=image.get("format")
    parts.append(f"provided as a {representation} ({image['representation']}"+(f", {file_format}" if file_format else "")+")")
    return "For this synthetic aperture radar image, "+", ".join(parts)+": "


def select_images(row,representations,polarizations):
    for record in row["image_records"]:
        b=record["benchmark"]
        if b["image_representation"] == "Patch_RGB":
            yield record,"patch_rgb_mothballed"
        elif b["image_representation"] not in representations:
            yield record,"representation_not_selected"
        elif b.get("resolved_polarization") is not None and b["resolved_polarization"] not in polarizations:
            yield record,"polarization_not_selected"
        elif b.get("flag_image_usable") is not True:
            yield record,"image_ineligible"
        else:
            yield record,None


def _schema():
    import pyarrow as pa
    st,fl,it,bo=pa.string(),pa.float64(),pa.int64(),pa.bool_()
    image=pa.struct([(k,st) for k in ("path","image_id","sha256","representation","format","native_dtype",
                    "array_dtype","native_axes","native_shape_json","layout_status","polarization",
                    "source_image_id","product_type","content_status")]+[(k,it) for k in ("width_px","height_px","channel_count")]+[("complex",bo)])
    collection=pa.struct([(k,st) for k in ("scene_id","data_take_group_id","satellite","acquisition_mode",
                         "acquisition_mode_description","product_type","product_code","product_resolution_class","plane",
                         "polarization","metadata_pass","metadata_sample_type","metadata_first_line_utc","metadata_last_line_utc")]
                         +[("product_polarizations",pa.list_(st)),("polarization_band_order_verified",bo),
                           ("metadata_srgr_flag",st)]
                         +[(k,fl) for k in ("sar_incidence_angle_deg","sar_elevation_angle_deg","range_pixel_spacing_m",
                          "azimuth_pixel_spacing_m","metadata_incidence_near_deg","metadata_incidence_far_deg","metadata_range_looks",
                          "metadata_azimuth_looks","metadata_radar_frequency_mhz","metadata_range_bandwidth_mhz",
                          "metadata_azimuth_bandwidth_hz","metadata_range_sampling_rate_mhz","metadata_prf_hz",
                          "derived_grazing_angle_deg","derived_ground_range_spacing_m","derived_native_pixel_area_m2",
                          "derived_native_azimuth_to_range_spacing_ratio","derived_ground_pixel_area_m2")])
    return pa.schema([(k,st) for k in ("sample_id","observation_id","split","source_field","short_label","question",
                     "answer","collection_context","provenance","source","template_id","input_identity_sha256")]
                     +[("short_label_numeric",fl),("source_fields",pa.list_(st)),("donor_observation_ids",pa.list_(st)),
                       ("review_flags",pa.list_(st)),("exploratory",bo),("image",image),("collection_metadata",collection)])


# Recovered tasks share the underlying source field's class population.
CLASSIFICATION_MIN_SUPPORT = 2
CLASSIFICATION_FIELDS = tuple(k for k in OBSERVED_FIELDS if REGISTRY[k]["kind"]=="text")
CLASSIFICATION_SUPPORT_POLICY = {
    "minimum_observations": CLASSIFICATION_MIN_SUPPORT,
    "scope":"selected input partitions, with at least one selected eligible image",
    "label_basis":"completed exact class value; one observation per field",
    "included_taxonomy_provenance":["observed_source","same_vessel_observed_donors","cross_standard_translation"],
    "effect":"withhold individual classification target; preserve observation",
}


def completed_class(row,field):
    task=REGISTRY[field]
    if label_omitted(row,field):return None,"omitted_identity_conflict"
    if task.get("taxonomy"):
        c=row["reconstruction_record"]["taxonomy"]["completed"][task["taxonomy"]]
        provenance=c["provenance"]
        if provenance not in CLASSIFICATION_SUPPORT_POLICY["included_taxonomy_provenance"]:
            return None,provenance
        value=(c.get("classification") or {}).get(task["level"])
    else:
        value=plain(row.get(field))
        provenance="observed_source"
    if format_answer(value,task)[1] is not None:
        return None,provenance
    return value,provenance


def classification_support(frames,representations,polarizations):
    """Count completed classes per selected observation, not per image."""
    counts={f:Counter() for f in CLASSIFICATION_FIELDS}
    per_split={s:{f:Counter() for f in CLASSIFICATION_FIELDS} for s in frames}
    records=[]
    seen=set()
    for split,frame in frames.items():
        for row in progress(frame.to_dict("records"),desc=f"Counting {split.upper()} classification support"):
            row=plain(row);oid=row["observation_id"]
            require(row["split"]==split and oid not in seen,"Classification support observation linkage differs")
            seen.add(oid)
            if row["reconstruction_record"]["object_status"]!="ship_candidate_not_independently_verified": continue
            if not any(reason is None for _,reason in select_images(row,representations,polarizations)): continue
            for field in CLASSIFICATION_FIELDS:
                value,provenance=completed_class(row,field)
                if value is None: continue
                counts[field][value]+=1;per_split[split][field][value]+=1
                records.append((split,oid,field,value,provenance))
    omissions=[{"split":s,"observation_id":oid,"source_field":f,"original_completed_label":v,
                "original_provenance":p,"effective_vqa_label":None,"eligibility_provenance":"singleton_removal",
                "completed_observation_support":counts[f][v]}
               for s,oid,f,v,p in records if counts[f][v]<CLASSIFICATION_MIN_SUPPORT]
    report={"policy":CLASSIFICATION_SUPPORT_POLICY,"selected_partitions":list(frames),"fields":{}}
    for f in CLASSIFICATION_FIELDS:
        classes=[{"label":v,"completed_observations":n,
                  "completed_by_partition":{s:per_split[s][f][v] for s in frames},
                  "singleton_removed":n<CLASSIFICATION_MIN_SUPPORT} for v,n in sorted(counts[f].items())]
        report["fields"][f]={"classes":classes,"singleton_classes":sum(c["singleton_removed"] for c in classes),
                             "singleton_observations":sum(c["completed_observations"] for c in classes if c["singleton_removed"])}
    return counts,report,omissions


def supported_target(row,field,member_ids,support):
    value,answer,evidence,reason=target(row,field,member_ids)
    base=field.removeprefix("recovered_")
    if reason is None and base in CLASSIFICATION_FIELDS:
        completed,_=completed_class(row,base)
        require(value==completed,"VQA class differs from completed taxonomy support")
        if support[base][value]<CLASSIFICATION_MIN_SUPPORT:
            return None,None,None,"singleton_removal"
    return value,answer,evidence,reason


def generate_rows(frame,split,input_id,representations,polarizations,include_recovered,stats,*,dataset_root=None,support=None):
    if support is None:
        support,_,_=classification_support({split:frame},representations,polarizations)
    member_ids=set(frame.observation_id.tolist())
    fields=OBSERVED_FIELDS
    for field in fields:
        if field not in stats["fields"]:
            stats["fields"][field]={"possible":0,"created":0,"skipped":Counter(),"provenance":Counter(),"observations":set()}
    for row in progress(frame.to_dict("records"),desc=f"Generating {split.upper()} VQA"):
        row=plain(row)
        require(row["split"]==split,"Partition mismatch")
        targets={f:supported_target(row,f,member_ids,support) for f in fields}
        for rec,reason in select_images(row,representations,polarizations):
            stats["physical_images"]+=1
            if reason:
                stats["image_skips"][reason]+=1
                continue
            stats["selected_images"]+=1
            im=image_metadata(rec)
            if dataset_root is not None:
                image_path=resolve_image_path(im["path"],dataset_root)
                require(sha256_file(image_path)==im["sha256"],"Selected image hash differs from frozen input")
            coll=collection_metadata(row,im)
            # Arrow struct has a stable scalar type even if SNAP flag was bool/int.
            if coll["metadata_srgr_flag"] is not None:
                coll["metadata_srgr_flag"]=str(coll["metadata_srgr_flag"])
            context=collection_context(coll,im)
            for field in fields:
                stat=stats["fields"][field]
                stat["possible"]+=1
                value,answer,evidence,skip=targets[field]
                task=REGISTRY[field]
                skip=skip or image_target_skip(task,rec)
                if skip:
                    stat["skipped"][skip]+=1
                    continue
                stat["created"]+=1
                stat["provenance"][evidence["provenance"]]+=1
                stat["observations"].add(row["observation_id"])
                stats["samples"]+=1
                stats["evidence"][evidence["provenance"]]+=1
                stats["observations_with_samples"].add(row["observation_id"])
                stats["images_with_samples"].add(im["image_id"])
                sample_id=digest([input_id,REGISTRY_VERSION,split,im["image_id"],field])
                yield {"sample_id":sample_id,"observation_id":row["observation_id"],"split":split,"source_field":field,
                       "short_label":value if isinstance(value,str) else canonical(value),
                       "short_label_numeric":None if isinstance(value,str) else float(value),
                       "question":task["question"],"answer":answer,"collection_context":context,
                       "source":task["source"],"template_id":field+"@"+REGISTRY_VERSION,
                       "source_fields":task.get("source_fields",[task.get("recovered_static",field.removeprefix("recovered_"))]),
                       "input_identity_sha256":input_id,"exploratory":task.get("exploratory",False),
                       **evidence,"image":im,"collection_metadata":coll}


def create_vqa_samples(root, input_dir, *, splits=SPLITS, representations=DEFAULT_REPRESENTATIONS,
                       polarizations=POLARIZATIONS, include_recovered_train=False):
    """Build independent, versioned Parquet VQA datasets from serialized split inputs."""
    import pyarrow
    import pyarrow as pa
    import pyarrow.parquet as pq
    root=Path(root).resolve()
    input_dir=Path(input_dir).resolve()
    require(set(splits)<=set((*SPLITS,"all")) and set(representations)<=set(REPRESENTATIONS) and set(polarizations)<=set(POLARIZATIONS),"Unknown selection")
    require("all" not in splits or set(splits)=={"all"},"Unsplit and split selections cannot be mixed")
    splits=tuple(s for s in (*SPLITS,"all") if s in splits)
    representations=tuple(r for r in REPRESENTATIONS if r in representations)
    polarizations=tuple(p for p in POLARIZATIONS if p in polarizations)
    require(splits and representations and polarizations,"Empty split or image selection")
    source=verify_manifest(input_dir,INPUT_SCHEMA,only=[s+".parquet" for s in splits])
    mode=source["identity"].get("input_mode","split")
    require((mode=="enhancements") == (splits==("all",)),"Input mode differs from VQA selection")
    identity={"schema":SCHEMA,"version":VERSION,"registry_version":REGISTRY_VERSION,"context_version":CONTEXT_VERSION,"input_mode":mode,
              "enhancement_version":source["identity"].get("enhancement_version"),"split_version":source["identity"].get("split_version"),
              "input_identity_sha256":source["identity_sha256"],"input_manifest_sha256":sha256_file(input_dir/"manifest.json"),
              "split_lock_sha256":source["identity"].get("split_lock_sha256"),
              "test_membership_sha256":source["identity"].get("test_membership_sha256"),
              "splits":list(splits),"representations":list(representations),"polarizations":list(polarizations),
              "include_recovered_train":False,"answer_policy":ANSWER_POLICY,"registry_sha256":digest(REGISTRY),
              "classification_support_policy":CLASSIFICATION_SUPPORT_POLICY,
              "generator_sha256":sha256_file(Path(__file__)),"measurement_quality_sha256":sha256_file(Path(__file__).with_name("measurement_quality.py")),"quality_generator_sha256":sha256_file(Path(__file__).with_name("vqa_quality.py")),"angle_helper_sha256":sha256_file(Path(__file__).with_name("angle_math.py")),"pyarrow_version":pyarrow.__version__}
    key=digest(identity)
    parent=root/"outputs/vqa"/("v"+VERSION)
    parent.mkdir(parents=True,exist_ok=True)
    dest=parent/key
    if dest.exists():
        manifest=verify_manifest(dest,SCHEMA)
        print(f"Verified existing VQA product:\n\n{dest.resolve()}\n",flush=True)
        return dest
    schema=_schema()
    from .vqa_audit import orientation_audit, metadata_audit, prune_all_null
    summaries={}
    frames={split:read_partition(input_dir,split)[0] for split in splits}
    support,class_report,class_omissions=classification_support(frames,representations,polarizations)
    from .vqa_quality import build_quality_reports
    _,tonnage,singleton_detail=build_quality_reports(frames,representations,polarizations,class_omissions,include_geometry=False)
    emitted={s:defaultdict(set) for s in splits}
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        write_json(stage/"question_registry.json",{"version":REGISTRY_VERSION,"active_fields":list(OBSERVED_FIELDS),"legacy_aliases":list(RECOVERED_FIELDS),"tasks":REGISTRY})
        for split in splits:
            frame=frames[split]
            stats={"physical_images":0,"selected_images":0,"samples":0,"image_skips":Counter(),
                   "fields":{},"evidence":Counter(),"observations_with_samples":set(),"images_with_samples":set()}
            fields=OBSERVED_FIELDS
            stats["orientation_audit"]=orientation_audit(frame)
            # Count possible and predicted rows before writing the Parquet product.
            pre_selected=0
            predicted=Counter()
            member_ids=set(frame.observation_id.tolist())
            image_to_obs={}
            expected_targets={}
            for row in progress(frame.to_dict("records"),desc=f"Preflight {split.upper()} VQA"):
                row=plain(row)
                chosen=[rec for rec,reason in select_images(row,representations,polarizations) if reason is None]
                pre_selected+=len(chosen)
                for rec in chosen:
                    require(rec["image_id"] not in image_to_obs,"Duplicate selected image")
                    image_to_obs[rec["image_id"]]=row["observation_id"]
                for field in fields:
                    resolved=supported_target(row,field,member_ids,support)
                    expected_targets[(row["observation_id"],field)]=resolved
                    if resolved[3] is None:
                        predicted[field]+=sum(image_target_skip(REGISTRY[field],im) is None for im in chosen)
            print(f"{split.upper()} preflight: {pre_selected:,} selected images × {len(fields)} fields = {pre_selected*len(fields):,} possible; {sum(predicted.values()):,} predicted samples",flush=True)
            path=stage/(split+".parquet")
            with pq.ParquetWriter(path,schema,compression="zstd") as writer:
                batch=[]
                for sample in generate_rows(frame,split,source["identity_sha256"],representations,polarizations,include_recovered_train,stats,dataset_root=root/"dataset",support=support):
                    batch.append(sample)
                    if len(batch)>=4096:
                        writer.write_table(pa.Table.from_pylist(batch,schema=schema))
                        batch=[]
                if batch:
                    writer.write_table(pa.Table.from_pylist(batch,schema=schema))
            expected=stats["selected_images"]*len(stats["fields"])
            possible=sum(x["possible"] for x in stats["fields"].values())
            actual=sum(x["created"] for x in stats["fields"].values())
            skipped=sum(sum(x["skipped"].values()) for x in stats["fields"].values())
            require(expected==possible==actual+skipped and actual==stats["samples"],"VQA count conservation failed")
            require(pre_selected==stats["selected_images"] and all(predicted[k]==v["created"] for k,v in stats["fields"].items()),"VQA preflight predicted counts differ")
            require(stats["physical_images"]==source["counts"][split]["images"],"Image population differs")
            require(stats["physical_images"]==stats["selected_images"]+sum(stats["image_skips"].values()),"Image selection count mismatch")
            require(pq.ParquetFile(path).metadata.num_rows==actual,"VQA Parquet row count mismatch")
            # Independent readback of IDs, fields, split, provenance and exact label
            # conservation; nested data is verified by file hash and typed schema.
            seen=set()
            checked=Counter()
            checked_provenance=defaultdict(Counter)
            checked_observations=defaultdict(set)
            for batch in pq.ParquetFile(path).iter_batches(columns=["sample_id","observation_id","split","source_field","question","answer","short_label","short_label_numeric","provenance","donor_observation_ids","review_flags","image","collection_metadata","collection_context"],batch_size=4096):
                for sample in batch.to_pylist():
                    require(sample["sample_id"] not in seen,"Duplicate VQA sample ID")
                    seen.add(sample["sample_id"])
                    require(sample["split"]==split and sample["question"]==REGISTRY[sample["source_field"]]["question"] and bool(sample["answer"]),"Invalid VQA record")
                    require(sample["sample_id"]==digest([source["identity_sha256"],REGISTRY_VERSION,split,sample["image"]["image_id"],sample["source_field"]]),"VQA identity mismatch")
                    require(image_to_obs.get(sample["image"]["image_id"])==sample["observation_id"],"VQA image-observation link mismatch")
                    raw=sample["short_label"] if REGISTRY[sample["source_field"]]["kind"]=="text" else sample["short_label_numeric"]
                    require(format_answer(raw,REGISTRY[sample["source_field"]])[0]==sample["answer"],"VQA formatted answer differs")
                    require(collection_context(sample["collection_metadata"],sample["image"])==sample["collection_context"],"VQA context differs")
                    expected=expected_targets[(sample["observation_id"],sample["source_field"])]
                    require(expected[3] is None and expected[0]==raw and expected[1]==sample["answer"] and
                            expected[2]["provenance"]==sample["provenance"] and
                            expected[2]["donor_observation_ids"]==sample["donor_observation_ids"] and
                            expected[2]["review_flags"]==sample["review_flags"],"VQA answer lineage differs from upstream record")
                    base=sample["source_field"].removeprefix("recovered_")
                    if base in CLASSIFICATION_FIELDS:
                        label=sample["short_label"]
                        require(support[base][label]>=CLASSIFICATION_MIN_SUPPORT,"Singleton class emitted")
                        emitted[split][(base,label)].add(sample["observation_id"])
                    checked[sample["source_field"]]+=1
                    checked_provenance[sample["source_field"]][sample["provenance"]]+=1
                    checked_observations[sample["source_field"]].add(sample["observation_id"])
            require(len(seen)==actual and all(checked[k]==v["created"] for k,v in stats["fields"].items()),"VQA readback counts differ")
            for field,stat in stats["fields"].items():
                require(checked_provenance[field]==stat["provenance"] and checked_observations[field]==stat["observations"],"VQA per-field evidence differs")
                stat["observations"]=len(stat["observations"])
            require(sum(x["suppressed_image_question_pairs"] for x in singleton_detail if x["split"]==split)==sum(stat["skipped"].get("singleton_removal",0) for stat in stats["fields"].values()),"Singleton image-pair accounting differs")
            stats["observations_with_samples"]=len(stats["observations_with_samples"])
            stats["images_with_samples"]=len(stats["images_with_samples"])
            stats.update({"input_observations":len(frame),"possible_samples":possible,"skipped_samples":skipped,
                          "all_physical_image_task_pairs":stats["physical_images"]*len(stats["fields"]),
                          "preflight_predicted_samples":sum(predicted.values()),"readback_verified":True})
            summaries[split]=plain(stats)
            print(f"{split.upper()}: {actual:,} VQA samples / {possible:,} selected-image task pairs; skipped {skipped:,}",flush=True)
        # Audit real serialized rows, then remove only globally all-null optional
        # nested fields. Both exported splits retain the same resulting schema.
        null_report=metadata_audit(stage,splits,schema)
        pruned=prune_all_null(stage,splits,schema,null_report)
        write_json(stage/"metadata_coverage.json",{"per_split":null_report,"removed_all_null_fields":pruned,
                   "excluded_unavailable_fields":["collection_metadata.squint_angle_deg","collection_metadata.range_resolution_m","collection_metadata.azimuth_resolution_m"]})
        for field,report in class_report["fields"].items():
            for c in report["classes"]:
                c["emitted_by_partition"]={s:len(emitted[s][(field,c["label"])]) for s in splits}
                require(all(c["emitted_by_partition"][s]<=c["completed_by_partition"][s] for s in splits),"Classification emission exceeds support")
                if c["singleton_removed"]:
                    require(not any(c["emitted_by_partition"].values()),"Singleton removal readback failed")
            report["classes_emitted_both_partitions"]=sum(
                all(c["emitted_by_partition"][s]>0 for s in splits) for c in report["classes"]) if len(splits)==2 else None
        write_json(stage/"classification_support.json",class_report)
        write_json(stage/"classification_label_omissions.json",class_omissions)
        write_json(stage/"singleton_image_accounting.json",singleton_detail)
        write_json(stage/"tonnage_availability.json",tonnage)
        write_json(stage/"coverage.json",summaries)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":key,
                   "counts":{s:{"samples":v["samples"],"possible_samples":v["possible_samples"],"skipped_samples":v["skipped_samples"]} for s,v in summaries.items()},
                   "files":{p.name:sha256_file(p) for p in stage.iterdir()},
                   "model_inputs":["image pixels","collection_context","question"],"answer_field":"answer","removed_all_null_fields":pruned})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print(f"Versioned VQA output:\n\n{dest.resolve()}\n",flush=True)
    return dest


def resolve_image_path(relative_path,dataset_root):
    root=Path(dataset_root).resolve()
    rel=PurePosixPath(relative_path)
    require(not rel.is_absolute() and ".." not in rel.parts and not any(":" in p or "\\" in p for p in rel.parts),"Unsafe image path")
    path=(root/Path(*rel.parts)).resolve()
    require(path.is_relative_to(root) and path.is_file(),"Image missing or outside canonical data")
    return path


def runtime_example(record, dataset_root, *, include_context=True):
    """Model-neutral runtime projection; trainer must decode native formats explicitly.

    Do not give the VLM file paths, labels, provenance, IDs, or annotation metadata
    as textual context. Path is returned solely for the image loader.
    """
    path=resolve_image_path(record["image"]["path"],dataset_root)
    return {"image_path":path,"image_metadata":record["image"],
            "prompt":(record["collection_context"] if include_context else "")+record["question"],
            "answer":record["answer"]}
