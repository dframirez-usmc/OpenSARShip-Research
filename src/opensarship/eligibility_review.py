"""Read-only eligibility, classification and coordinate convention diagnostics.

No label corrections, optimization, source downloads or VQA changes. Detailed
observation/identity reports are local only. Report identity binds verified inputs.
"""
from collections import Counter
from pathlib import Path
import tempfile
import pandas as pd
from . import acquisition as acq, image_geometry as geo, vqa
from .pipeline import load_tables, sha256_file
from .split_exports import plain, digest, require, verify_manifest, read_partition, read_json, write_json, SCHEMA as INPUT_SCHEMA

VERSION="0.3.0"
SCHEMA="opensarship-eligibility-review-v1"
FIELDS=vqa.CLASSIFICATION_FIELDS
CORNERS=("sar_upper_left_x","sar_upper_left_y","sar_lower_right_x","sar_lower_right_y","center_x","center_y")


def classification_tables(records,selected_ids,membership,label_omissions=None):
    """Count labels by observation, before and after completion and selection."""
    rows=[]
    for rec in records:
        oid=rec["observation_id"]
        row={"observation_id":oid,"split":membership.get(oid,"omitted"),
             "selected_vqa_image":oid in selected_ids,"reconstruction_record":rec,
             "label_omissions":(label_omissions or {}).get(oid,{})}
        for field in FIELDS:
            task=vqa.REGISTRY[field]
            original=rec["taxonomy"]["original"][task["taxonomy"]]
            raw=(original.get("classification") or {}).get(task["level"])
            row[field+"_original"]=raw if vqa.format_answer(raw,task)[1] is None else None
            value,provenance=vqa.completed_class(row,field)
            row[field+"_completed"]=value
            row[field+"_provenance"]=provenance
        row.pop("reconstruction_record");row.pop("label_omissions")
        rows.append(row)
    counts={}
    pools={"all":rows,"retained":[r for r in rows if r["split"]!="omitted"],
           "selected":[r for r in rows if r["selected_vqa_image"]]}
    for part in (("all",) if "all" in membership.values() else ("train","test")):
        pools["selected_"+part]=[r for r in rows if r["selected_vqa_image"] and r["split"]==part]
    populations=[]
    for field in FIELDS:
        for stage in ("original","completed"):
            for pool,items in pools.items():
                key=field+"_"+stage
                c=Counter(r[key] for r in items if r[key] is not None)
                counts[field,stage,pool]=c
        labels=set().union(*(c.keys() for (f,_,_),c in counts.items() if f==field))
        for label in sorted(labels):
            entry={"source_field":field,"label":label}
            for stage in ("original","completed"):
                for pool in pools:
                    entry[stage+"_"+pool]=counts[field,stage,pool][label]
            # Counts of selected completed labels by provenance.
            for prov in vqa.CLASSIFICATION_SUPPORT_POLICY["included_taxonomy_provenance"]:
                entry["selected_"+prov]=sum(r[field+"_completed"]==label and r[field+"_provenance"]==prov for r in pools["selected"])
            entry["singleton_selected"]=entry["completed_selected"]==1
            populations.append(entry)
    for row in rows:
        for field in FIELDS:
            label=row[field+"_completed"]
            for pool in ("all","retained","selected"):
                row[field+"_support_"+pool]=counts[field,"completed",pool][label] if label is not None else None
        for pool in ("all","retained","selected"):
            row["dual_fine_singleton_"+pool]=all(row[f+"_support_"+pool]==1 for f in ("ais_taxonomy_type","marinetraffic_taxonomy_type"))
    return rows,populations,counts


def crop_hypotheses(g,obs):
    """Check extent and translation hypotheses; never infer raster handedness."""
    out=g.merge(obs[["observation_id",*CORNERS]],on="observation_id",validate="many_to_one")
    x0,y0,x1,y1,cx,cy=[pd.to_numeric(out[k],errors="coerce").astype(float) for k in CORNERS]
    w=pd.to_numeric(out.image_width_px,errors="coerce").astype(float)
    h=pd.to_numeric(out.image_height_px,errors="coerce").astype(float)
    dx,dy=x1-x0,y1-y0
    out["delta_x"]=dx;out["delta_y"]=dy
    out["x_order"]=dx.map(lambda x:"missing" if pd.isna(x) else "decreasing" if x<0 else "increasing" if x>0 else "equal")
    out["y_order"]=dy.map(lambda x:"missing" if pd.isna(x) else "decreasing" if x<0 else "increasing" if x>0 else "equal")
    out["absolute_extent_match"]=(w.eq(dx.abs())|w.eq(dx.abs()+1))&(h.eq(dy.abs())|h.eq(dy.abs()+1))
    out["swapped_extent_match"]=(w.eq(dy.abs())|w.eq(dy.abs()+1))&(h.eq(dx.abs())|h.eq(dx.abs()+1))
    xmin=x0.where(x0<=x1,x1);ymin=y0.where(y0<=y1,y1)
    xmax=x0.where(x0>=x1,x1);ymax=y0.where(y0>=y1,y1)
    out["center_in_sorted_bounds"]=cx.ge(xmin)&cx.le(xmax)&cy.ge(ymin)&cy.le(ymax)
    out["min_origin_x_px"]=cx-xmin;out["min_origin_y_px"]=cy-ymin
    out["min_origin_center_inside"]=(cx-xmin).ge(0)&(cx-xmin).lt(w)&(cy-ymin).ge(0)&(cy-ymin).lt(h)
    out["signed_origin_x_px"]=(cx-x0).where(dx>=0,x0-cx)
    out["signed_origin_y_px"]=(cy-y0).where(dy>=0,y0-cy)
    out["signed_origin_center_inside"]=out.signed_origin_x_px.ge(0)&out.signed_origin_x_px.lt(w)&out.signed_origin_y_px.ge(0)&out.signed_origin_y_px.lt(h)
    out["sorted_bounds_translation_candidate"]=(out.image_representation.ne("Standalone_Uint8") &
        out.flag_patch_shape_match.fillna(False)&out.absolute_extent_match&out.min_origin_center_inside)
    return out


def angular_rows(orientation,obs,membership):
    """Raw availability and candidate availability remain separate."""
    fields=["observation_id","product_type","metadata_pass"]
    out=orientation.merge(obs[fields],on="observation_id",validate="one_to_one")
    out["split"]=out.observation_id.map(membership).fillna("omitted")
    for key,field in (("raw_heading","ais_true_heading_deg"),("raw_course","ais_course_over_ground_deg"),
                      ("manual","manual_original_deg"),("candidate_heading","candidate_ais_image_heading_deg"),
                      ("candidate_course","candidate_ais_image_course_deg"),("candidate_north","candidate_north_image_deg")):
        out[key+"_available"]=[geo.valid_angle(plain(x)) is not None for x in out[field]]
    out["heading_manual_availability"]=[
        "both" if h and m else "heading_only" if h else "manual_only" if m else "neither"
        for h,m in zip(out.raw_heading_available,out.manual_available)]
    # A candidate is not a VQA approval.
    require(not out.flag_directional_vqa_eligible.any() and not out.flag_course_vqa_eligible.any(),
            "Review assumes the currently unapproved direction policy")
    return out


def build_eligibility_review(root,input_dir):
    from .preparation import latest_prepared
    from . import source_taxonomies as tax, observation_reconstruction as rec, orientation_enhancements as oe, omitted_observations as om
    root=Path(root).resolve();input_dir=Path(input_dir)
    source=verify_manifest(input_dir,INPUT_SCHEMA)
    cfg,_,_=latest_prepared(root)
    op,orientation=oe.load_orientation(root,cfg)
    mp,omissions,image_omissions=om.load_omissions(root,cfg)
    tax_manifest=root/"enhancements/metadata/vessel_taxonomy"/("v"+tax.VERSION)/"manifest.json"
    rec_manifest=root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"
    for key,path in (("orientation_manifest_sha256",op/"manifest.json"),("omissions_manifest_sha256",mp/"manifest.json"),
                     ("taxonomy_manifest_sha256",tax_manifest),("reconstruction_manifest_sha256",rec_manifest)):
        require(source["identity"][key]==sha256_file(path),"Split/Enhancement lineage differs: "+key)
    from . import curation_review
    identity={"curation_report_sha256":sha256_file(Path(curation_review.__file__)),"schema":SCHEMA,"version":VERSION,"split_manifest_sha256":sha256_file(input_dir/"manifest.json"),
              "generator_sha256":sha256_file(Path(__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),"vqa_generator_sha256":sha256_file(Path(vqa.__file__))}
    parent=root/"reports/eligibility_review"/("v"+VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA)
        print("Verified existing eligibility review:",dest.resolve(),flush=True)
        return dest
    print("Reading verified full corpus and split records",flush=True)
    parts=("all",) if source["identity"].get("input_mode")=="enhancements" else ("train","test")
    frames={s:read_partition(input_dir,s)[0] for s in parts}
    membership={};selected=set()
    for split,frame in frames.items():
        for raw in frame.to_dict("records"):
            row=plain(raw);oid=row["observation_id"]
            require(oid not in membership,"Duplicate split observation")
            membership[oid]=split
            if row["reconstruction_record"]["object_status"]=="ship_candidate_not_independently_verified" and any(
                    why is None for _,why in vqa.select_images(row,vqa.DEFAULT_REPRESENTATIONS,vqa.POLARIZATIONS)):
                selected.add(oid)
    obs=load_tables(cfg,7,["df_compiled"])["df_compiled"]
    q=load_tables(cfg,8,["df_image_geometry","df_image_characteristics","df_image_research_eligibility"])
    reconstruction=rec.load_observation_reconstruction(root)
    ids=set(obs.observation_id)
    require(obs.observation_id.is_unique and ids==set(omissions.observation_id)==set(orientation.observation_id)==set(reconstruction.observation_id),"Full observation linkage differs")
    require(set(membership)==set(omissions.loc[~omissions.flag_observation_omitted,"observation_id"]),"Retained split and omission ledger differ")
    records=[plain(r) for r in reconstruction.to_dict("records")]
    import json
    label_omissions={r["observation_id"]:json.loads(r["label_omissions_json"]) for r in omissions.to_dict("records")}
    class_rows,class_counts,counts=classification_tables(records,selected,membership,label_omissions)
    # Reuse the production class-support calculation, independent of the full-corpus report.
    exact,_,_=vqa.classification_support(frames,vqa.DEFAULT_REPRESENTATIONS,vqa.POLARIZATIONS)
    require(all(exact[f]==counts[f,"completed","selected"] for f in FIELDS),"Classification support differs from VQA policy")
    print("Preparing omission and coordinate reports",flush=True)
    ang=angular_rows(orientation,obs,membership)
    geom=q["df_image_geometry"].merge(pd.read_parquet(op/"image_orientation_eligibility.parquet")[["image_id","crop_status"]],on="image_id",validate="one_to_one")
    geom=geom.merge(image_omissions[["image_id","flag_image_omitted"]],on="image_id",validate="one_to_one")
    require(len(geom)==len(q["df_image_geometry"])==len(image_omissions),"Crop image linkage differs")
    crop=crop_hypotheses(geom,obs)
    crop["split"]=crop.observation_id.map(membership).fillna("omitted")
    crop_groups=(crop.groupby(["source_dataset","product_type","image_representation","crop_status","x_order","y_order","flag_image_omitted"],dropna=False)
          .agg(images=("image_id","size"),observations=("observation_id","nunique"),
               absolute_extent_matches=("absolute_extent_match","sum"),swapped_extent_matches=("swapped_extent_match","sum"),
               center_in_sorted_bounds=("center_in_sorted_bounds","sum"),
               sorted_bounds_translation_candidates=("sorted_bounds_translation_candidate","sum"),
               signed_origin_center_inside=("signed_origin_center_inside","sum")).reset_index())
    omit=omissions.loc[omissions.flag_observation_omitted].copy()
    extras=[k for k in ("observation_id","scene_id","dataset","product_type","vessel_candidate_group_id",
             "ais_mmsi","ais_imo","identity_mmsi","identity_imo","ais_vessel_name","ais_ship_type_group","mt_elaborated_type",
             "vessel_group_accepted_mmsi_count","vessel_group_accepted_imo_count","flag_identity_conflict",
             "flag_canonical_component_conflict") if k in obs]
    omit=omit.merge(obs[extras],on="observation_id",validate="one_to_one").merge(
        reconstruction[["observation_id","object_status","native_patch_candidate"]],on="observation_id",validate="one_to_one")
    native=q["df_image_geometry"].loc[q["df_image_geometry"].image_representation.eq("Patch"),["image_id","observation_id"]]
    char=q["df_image_characteristics"]
    keys=["image_id","image_width_px","image_height_px","image_area_px","decode_status","source_hash_status","flag_all_zero","nonfinite_value_count"]
    quality=q["df_image_research_eligibility"]
    qkeys=[k for k in ("image_id","flag_research_excluded","research_exclusion_reason") if k in quality]
    native=native.merge(char[keys],on="image_id",validate="one_to_one").merge(quality[qkeys],on="image_id",validate="one_to_one")
    require(native.observation_id.is_unique and set(native.observation_id)==ids,"Native patch linkage differs")
    omit=omit.merge(native,on="observation_id",validate="one_to_one")
    conflicts=obs.loc[obs.flag_identity_conflict.fillna(False),extras].copy()
    angular_groups=(ang.groupby(["split","product_type","orientation_status","geometry_status","heading_manual_availability",
                     "raw_course_available","candidate_heading_available","candidate_course_available","candidate_north_available"],dropna=False)
                    .size().rename("observations").reset_index())
    classes=pd.DataFrame(class_counts);class_frame=pd.DataFrame(class_rows)
    summary={"input_mode":source["identity"].get("input_mode","split"),"partitions":list(parts),"full_observations":len(obs),"retained_observations":len(membership),"selected_observations":len(selected),
             "omitted_observations":len(omit),"conflicting_identity_groups":int(conflicts.vessel_candidate_group_id.nunique()),
             "classification_singletons_selected":{f:int(classes.loc[classes.source_field.eq(f),"singleton_selected"].sum()) for f in FIELDS},
             "dual_fine_singletons":{p:int(class_frame.loc[class_frame.selected_vqa_image if p=="selected" else
                 class_frame.split.ne("omitted") if p=="retained" else class_frame.observation_id.notna(),"dual_fine_singleton_"+p].sum()) for p in ("all","retained","selected")},
             "angular_availability":{},"crop_status_counts":{str(k):int(v) for k,v in crop.crop_status.value_counts().items()},
             "corner_order_translation_candidates":int(((crop.x_order.eq("decreasing")|crop.y_order.eq("decreasing"))&crop.sorted_bounds_translation_candidate).sum()),
             "candidate_only":True}
    for label,pop in (("full",ang),("retained",ang.loc[ang.split.ne("omitted")]),("unresolved_full",ang.loc[~ang.flag_orientation_candidate]),
                      ("unresolved_retained",ang.loc[ang.split.ne("omitted")&~ang.flag_orientation_candidate])):
        summary["angular_availability"][label]={"observations":len(pop),
            "heading_manual":{str(k):int(v) for k,v in pop.heading_manual_availability.value_counts().items()},
            "raw_course_available":int(pop.raw_course_available.sum()),
            "candidate_heading_available":int(pop.candidate_heading_available.sum()),
            "candidate_course_available":int(pop.candidate_course_available.sum()),
            "candidate_north_available":int(pop.candidate_north_available.sum()),
            "status_counts":{str(k):int(v) for k,v in pop.orientation_status.value_counts().items()}}
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        classes.sort_values(["source_field","completed_selected","label"]).to_csv(stage/"classification_populations.csv",index=False)
        class_frame.to_csv(stage/"classification_observations.csv",index=False)
        mask=class_frame.selected_vqa_image & class_frame[[f+"_support_selected" for f in FIELDS]].eq(1).any(axis=1)
        class_frame.loc[mask].to_csv(stage/"singleton_observations.csv",index=False)
        omit.to_csv(stage/"omitted_observations_detail.csv",index=False)
        conflicts.to_csv(stage/"identity_conflicts.csv",index=False)
        ang.to_csv(stage/"angular_observations.csv",index=False)
        angular_groups.to_csv(stage/"angular_availability_by_status.csv",index=False)
        crop.to_csv(stage/"crop_coordinate_detail.csv",index=False)
        crop_groups.to_csv(stage/"crop_coordinate_summary.csv",index=False)
        curation_review.eligibility_csv_figures(stage)
        write_json(stage/"summary.json",summary)
        from .report_guidance import write_report_guide
        write_report_guide(stage,"eligibility",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print("Eligibility review:",dest.resolve(),flush=True)
    print(summary,flush=True)
    return dest
