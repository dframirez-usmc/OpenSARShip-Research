"""Pre-split read-only analytical review of verified current Enhancement products."""
from pathlib import Path
from collections import Counter,defaultdict
import tempfile
import json
import numpy as np
import pandas as pd
from .split_exports import digest,plain,require,verify_manifest,write_json
from .pipeline import load_tables,sha256_file
from . import acquisition as acq

VERSION="0.3.2"
SCHEMA="opensarship-population-review-v1"
WINDOWS=(30,60,120,180,300,600,1200,1800,3600)
FLAGS=("flag_heading_manual_disagreement","flag_motion_disagreement","flag_course_manual_disagreement","flag_temporal_disagreement",
       "flag_geometry_unverified","flag_manual_unavailable","flag_heading_unavailable","flag_vessel_ineligible")

def group_disagreements(records):
    """Original same-source category/type disagreement, not crosswalk or identity conflict."""
    rows=[]
    for group_field in ("canonical_observation_id","vessel_candidate_group_id"):
        groups=defaultdict(list)
        for record in records:
            key=record.get(group_field)
            if key is not None:groups[key].append(record)
        for key,items in sorted(groups.items()):
            for source in ("ais","marinetraffic"):
                for level in ("category","type"):
                    evidence=[]
                    for rec in items:
                        original=rec["taxonomy"]["original"][source]
                        value=(original.get("classification") or {}).get(level)
                        if original.get("informative") and value is not None:
                            evidence.append((rec["observation_id"],value))
                    labels=Counter(v for _,v in evidence)
                    rows.append({"group_field":group_field,"group_id":key,"source":source,"level":level,
                                 "group_observations":len(items),"observed_labels":len(evidence),
                                 "distinct_labels":len(labels),"disagreement":len(labels)>1,
                                 "labels_json":json.dumps(dict(labels),sort_keys=True),
                                 "evidence_json":json.dumps(evidence)})
    return pd.DataFrame(rows)

def temporal_sweep(ang):
    t=pd.to_numeric(ang.ais_sar_time_offset_sec,errors="coerce").abs()
    # Counterfactual only: all other checks unchanged, not a new annotation.
    ready=ang.angular_mode.isin(["aligned","reversed"])&ang.geometry_status.eq("candidate")&~ang.flag_vessel_ineligible.fillna(True)&~ang.flag_motion_disagreement.fillna(False)
    for flag in ("flag_identity_label_review","flag_observation_omitted"):
        if flag in ang:ready &= ~ang[flag].fillna(True)
    return pd.DataFrame([{"window_seconds":w,"all_known_within_window":int(t.le(w).sum()),
                          "all_known_outside_window":int(t.gt(w).sum()),"time_unavailable":int(t.isna().sum()),
                          "otherwise_eligible_within_window":int((ready&t.le(w)).sum()),
                          "otherwise_eligible_outside_window":int((ready&t.gt(w)).sum())} for w in WINDOWS])

def render_figures(ang,sweep,crop,stage):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(10,5))
    t=pd.to_numeric(ang.ais_sar_time_offset_sec,errors="coerce").dropna().abs()/60
    # Fixed upper range with an explicit overflow count; all values in CSV.
    ax.hist(t[t<=60],bins=np.arange(0,61,1),edgecolor="white")
    ax.axvline(2,color="red",linestyle="--",label="Former 120 s gate (diagnostic)")
    ax.set(title=f"AIS–SAR Absolute Time Offset (overflow >60 min: {(t>60).sum():,}; missing: {len(ang)-len(t):,})",
           xlabel="Absolute time difference (minutes)",ylabel="Observations")
    ax.axvline(10,color="orange",linestyle=":",label="600 s reference (diagnostic)")
    ax.legend();fig.tight_layout();fig.savefig(stage/"ais_sar_time_offsets.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(9,5))
    ax.plot(sweep.window_seconds/60,sweep.otherwise_eligible_within_window,marker="o")
    ax.axvline(2,color="red",linestyle="--",label="Former gate");ax.axvline(10,color="orange",linestyle=":",label="600 s reference");ax.legend();ax.set(xlabel="Absolute time threshold (minutes)",ylabel="Otherwise qualified observations",title="Orientation Coverage vs. Temporal Threshold")
    ax.grid(alpha=.25);fig.tight_layout();fig.savefig(stage/"temporal_window_sensitivity.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(10,5))
    err=pd.to_numeric(ang.heading_manual_error_deg,errors="coerce").dropna()
    ax.hist(err,bins=np.arange(0,181,5),edgecolor="white")
    for x in (30,150):ax.axvline(x,color="red",linestyle="--")
    ax.set(xlabel="Circular directed difference (degrees)",ylabel="Observations",title=f"AIS Heading vs. Manual Annotation (assessable: {len(err):,})")
    fig.tight_layout();fig.savefig(stage/"heading_manual_disagreement.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(9,5))
    subset=ang.dropna(subset=["ais_sar_time_offset_sec","heading_manual_axial_error_deg"])
    ax.scatter(subset.ais_sar_time_offset_sec.abs()/60,subset.heading_manual_axial_error_deg,s=5,alpha=.22)
    ax.axvline(2,color="red",linestyle="--",label="2 min diagnostic flag (not exclusion)");ax.axhline(30,color="orange",linestyle="--",label="30° reference");ax.legend()
    ax.set(xlabel="Absolute AIS–SAR time offset (minutes; linear)",ylabel="Axial heading–manual error (degrees)",title="Heading Disagreement vs. Temporal Offset")
    fig.tight_layout();fig.savefig(stage/"heading_error_vs_time.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(9,5))
    subset=ang.dropna(subset=["speed_knots","heading_course_true_error_deg"])
    ax.scatter(subset.speed_knots,subset.heading_course_true_error_deg,s=5,alpha=.2)
    ax.axvline(2.5,color="red",linestyle="--");ax.axhline(45,color="red",linestyle="--")
    ax.set(xlabel="AIS speed (knots)",ylabel="True heading–course difference (degrees)",title="Motion Agreement by Speed")
    fig.tight_layout();fig.savefig(stage/"motion_disagreement.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(10,5))
    counts=crop.crop_status.value_counts().sort_values()
    ax.barh(counts.index,counts.values);ax.bar_label(ax.containers[0],fmt="%d")
    ax.set(xlabel="Physical image records",title="Crop Registration after Sorted-Bounds Policy")
    ax.margins(x=.15);fig.tight_layout();fig.savefig(stage/"crop_registration.png",dpi=180);plt.close(fig)

def render_crop_samples(crop,obs,ang,chars,catalog,data_root,stage):
    """Stratified real-chip overlays on unchanged native pixels, before split."""
    import matplotlib.pyplot as plt
    from .geometry_review import decode_display
    from .image_geometry import valid_angle
    data_root=Path(data_root).resolve()
    selection=crop.loc[crop.crop_status.eq("offset_candidate")&~crop.flag_image_omitted].copy()
    selection=selection.merge(chars[["image_id","image_format","image_width_px","image_height_px","decode_status"]],on="image_id",validate="one_to_one")
    selection=selection.loc[selection.decode_status.eq("ok")]
    selection=selection.merge(catalog[["image_id","filepath","file_sha256","resolved_polarization"]],on="image_id",validate="one_to_one")
    selection=selection.merge(obs[["observation_id","sar_head_x","sar_head_y","sar_tail_x","sar_tail_y"]],on="observation_id",validate="many_to_one")
    selection=selection.merge(ang[["observation_id","manual_original_deg","manual_corrected_deg","manual_reversal_proposed","candidate_ais_image_heading_deg","candidate_ais_image_course_deg","candidate_north_image_deg","flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible"]],on="observation_id",validate="many_to_one")
    groups=["dataset","product_type","metadata_pass","representation","x_order","y_order"]
    selected=selection.sort_values("image_id").groupby(groups,dropna=False,sort=True).sample(n=1,random_state=42).sort_values(groups).head(48)
    index=[]
    for page,start in enumerate(range(0,len(selected),6),1):
        fig,axes=plt.subplots(2,3,figsize=(15,10),squeeze=False)
        for ax in axes.flat:ax.set_visible(False)
        for ax,(_,raw) in zip(axes.flat,selected.iloc[start:start+6].iterrows()):
            row=plain(raw.to_dict());ax.set_visible(True)
            path=Path(row["filepath"]).resolve()
            require(path.is_relative_to(data_root) and path.is_file(),"Unsafe/missing crop sample")
            content=path.read_bytes()
            import hashlib
            require(hashlib.sha256(content).hexdigest()==row["file_sha256"],"Crop sample source hash differs")
            try:
                display,note=decode_display(content,row["image_format"],row["representation"])
            except (ValueError,OSError,RuntimeError,NotImplementedError) as exc:
                ax.text(.5,.5,"Display unavailable\n"+str(exc),ha="center",va="center",wrap=True,transform=ax.transAxes)
                index.append({"observation_id":row["observation_id"],"image_id":row["image_id"],"page":page,"display_note":str(exc),"manual_endpoints_inside":None})
                continue
            h,w=display.shape[:2]
            require((w,h)==(row["image_width_px"],row["image_height_px"]),"Crop sample dimensions differ")
            x,y=row["crop_center_x_px"],row["crop_center_y_px"]
            ax.imshow(display,cmap="gray",origin="upper",interpolation="nearest")
            ax.scatter([(w-1)/2],[(h-1)/2],marker="+",color="white",s=60,label="Midpoint")
            ax.scatter([x],[y],marker="x",color="cyan",s=70,label="XML center")
            x0,y0=row["crop_origin_x_px"],row["crop_origin_y_px"]
            endpoints=[]
            for prefix in ("head","tail"):
                sx,sy=row.get("sar_"+prefix+"_x"),row.get("sar_"+prefix+"_y")
                endpoints.append((sx-x0,sy-y0) if sx is not None and sy is not None else None)
            inside=all(p is not None and 0<=p[0]<w and 0<=p[1]<h for p in endpoints)
            if inside:
                ax.plot([p[0] for p in endpoints],[p[1] for p in endpoints],color="magenta",linewidth=1.3,marker="o")
            for key,label,color,fraction in (("candidate_north_image_deg","N","white",.30),
                 ("candidate_ais_image_heading_deg","H","lime",.39),("candidate_ais_image_course_deg","C","orange",.34),
                 ("manual_original_deg","M","magenta",.27),("manual_corrected_deg","M*","yellow",.21)):
                angle=valid_angle(row.get(key))
                if angle is None:continue
                b=np.deg2rad(angle);length=min(w,h)*fraction
                dx,dy=np.sin(b)*length,-np.cos(b)*length
                flag={"H":"flag_heading_eligible","C":"flag_course_eligible","M":"flag_manual_orientation_eligible"}.get(label)
                held=(flag is not None and row.get(flag) is False) or (label=="M" and row.get("manual_reversal_proposed") is True)
                ax.annotate("",xy=(x+dx,y+dy),xytext=(x,y),arrowprops={"arrowstyle":"->","color":color,"lw":1.5,"linestyle":"--" if held else "-","alpha":.6 if held else 1.})
                ax.text(x+dx,y+dy,label+(" (held)" if held else ""),color=color,fontsize=9)
            ax.set(xlim=(-.5,w-.5),ylim=(h-.5,-.5),title=f"{row['dataset']} | {row['product_type']} | {row['representation']}\n{row['x_order']}, {row['y_order']} | {w}×{h} | endpoints inside: {inside}")
            ax.set_xlabel(f"XML center=({x:g}, {y:g}); assumed native axes")
            index.append({k:row[k] for k in ("observation_id","image_id","dataset","product_type","representation","x_order","y_order","crop_center_x_px","crop_center_y_px","crop_origin_x_px","crop_origin_y_px")}|{"page":page,"manual_endpoints_inside":inside,"display_note":note})
        fig.suptitle("Crop registration candidates — unchanged raster; axes not independently verified")
        fig.tight_layout();fig.savefig(stage/f"crop_registration_samples_{page:02d}.png",dpi=150);plt.close(fig)
    (pd.DataFrame(index) if index else pd.DataFrame(columns=["observation_id","image_id","page"])).to_csv(stage/"crop_registration_samples.csv",index=False)
    return len(index)


def build_population_review(root):
    from .preparation import latest_prepared
    from . import orientation_enhancements as oe, omitted_observations as om, observation_reconstruction as rec
    root=Path(root).resolve();cfg,_,_=latest_prepared(root)
    op,ang=oe.load_orientation(root,cfg)
    mp,omissions,image_omissions=om.load_omissions(root,cfg)
    recs=rec.load_observation_reconstruction(root)
    recpath=root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json"
    from . import vqa_quality, vqa, geometry_review, curation_review, donor_review
    identity={"schema":SCHEMA,"version":VERSION,"generator_sha256":sha256_file(Path(__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),
              "curation_report_sha256":sha256_file(Path(curation_review.__file__)),"donor_review_sha256":sha256_file(Path(donor_review.__file__)),"dimension_helper_sha256":sha256_file(Path(vqa_quality.__file__)),"answer_helper_sha256":sha256_file(Path(vqa.__file__)),
              "display_helper_sha256":sha256_file(Path(geometry_review.__file__)),
              "orientation_manifest_sha256":sha256_file(op/"manifest.json"),
              "omissions_manifest_sha256":sha256_file(mp/"manifest.json"),
              "reconstruction_manifest_sha256":sha256_file(recpath)}
    parent=root/"reports/population_review"/("v"+VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():verify_manifest(dest,SCHEMA);print("Verified report:",dest);return dest
    compiled=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    obs=compiled["df_compiled"];catalog=compiled["df_compiled_images"]
    require(set(obs.observation_id)==set(ang.observation_id)==set(omissions.observation_id)==set(recs.observation_id),"Population lineage differs")
    keys=[k for k in ("observation_id","dataset","product_type","metadata_pass","vessel_candidate_group_id","canonical_observation_id",
                      "identity_mmsi","identity_imo","flag_identity_conflict","ais_ship_type_group","mt_elaborated_type") if k in obs]
    ang=ang.merge(obs[keys],on="observation_id",validate="one_to_one").merge(
        omissions[["observation_id","flag_observation_omitted","flag_identity_label_review","flag_effective_identity_conflict","identity_history_status","identity_history_reason"]],on="observation_id",validate="one_to_one")
    crop=pd.read_parquet(op/"image_orientation_eligibility.parquet")
    require(len(crop)==len(image_omissions) and set(crop.image_id)==set(image_omissions.image_id),"Crop coverage differs")
    crop=crop.merge(image_omissions[["image_id","flag_image_omitted"]],on="image_id",validate="one_to_one")
    crop=crop.merge(obs[["observation_id","dataset","product_type","metadata_pass"]],on="observation_id",validate="many_to_one")
    crop["x_order"]=np.select([crop.crop_signed_delta_x.lt(0),crop.crop_signed_delta_x.gt(0),crop.crop_signed_delta_x.eq(0)],["decreasing","increasing","equal"],default="unavailable")
    crop["y_order"]=np.select([crop.crop_signed_delta_y.lt(0),crop.crop_signed_delta_y.gt(0),crop.crop_signed_delta_y.eq(0)],["decreasing","increasing","equal"],default="unavailable")
    crop["legacy_status"]=crop.crop_status
    # Previous ordering gate rejected any signed negative extent before checking center/size.
    crop.loc[crop.flag_crop_bounds_reordered,"legacy_status"]="corner_order_unverified"
    cg=crop.groupby(["dataset","product_type","metadata_pass","representation","legacy_status","crop_status","x_order","y_order","flag_image_omitted"],dropna=False).agg(images=("image_id","size"),observations=("observation_id","nunique")).reset_index()
    groups=group_disagreements([plain(r) for r in recs.to_dict("records")])
    gs=groups.groupby(["group_field","source","level"]).agg(groups=("group_id","size"),comparable_groups=("observed_labels",lambda s:int(s.ge(2).sum())),
                 disagreement_groups=("disagreement","sum")).reset_index()
    source_cross=[]
    for r in recs.to_dict("records"):
        t=plain(r)["taxonomy"]["source_disagreement"]
        source_cross.append({"observation_id":r["observation_id"],**t})
    cross=pd.DataFrame(source_cross)
    sweep=temporal_sweep(ang)
    q=load_tables(cfg,8,["df_image_geometry","df_image_characteristics","df_image_research_eligibility"])
    native=q["df_image_geometry"].loc[q["df_image_geometry"].image_representation.eq("Patch"),["observation_id","image_id"]]
    native=native.merge(q["df_image_characteristics"],on=["observation_id","image_id"],validate="one_to_one",suffixes=("","_char"))
    quality=q["df_image_research_eligibility"][["image_id","flag_research_excluded","research_exclusion_reason"]]
    native=native.merge(quality,on="image_id",validate="one_to_one")
    native=native.merge(recs[["observation_id","native_patch_candidate"]],on="observation_id",validate="one_to_one")
    failed=native.loc[~native.native_patch_candidate.fillna(False)].copy()
    failed=failed.merge(catalog[["image_id","file_sha256"]],on="image_id",validate="one_to_one")
    data_root=Path(cfg.data_root).resolve()
    def live_hash(row):
        path=Path(row.filepath).resolve()
        require(path.is_relative_to(data_root),"Native patch outside dataset root")
        try:return sha256_file(path) if path.is_file() else None
        except OSError:return None
    failed["live_sha256"]=[live_hash(row) for row in failed.itertuples()]
    failed["live_hash_matches_recorded"]=failed.live_sha256.eq(failed.file_sha256)
    ang["heading_manual_availability"]=np.select([ang.ais_true_heading_deg.notna()&ang.manual_original_deg.notna(),ang.ais_true_heading_deg.notna(),ang.manual_original_deg.notna()],["both","heading_only","manual_only"],default="neither")
    availability=ang.groupby(["flag_observation_omitted","flag_identity_label_review","heading_manual_availability"],dropna=False).size().rename("observations").reset_index()
    # Review-only dimension diagnostics use current pre-split effective labels.
    rec_lookup={r["observation_id"]:plain(r) for r in recs.to_dict("records")}
    ledger_lookup={r["observation_id"]:json.loads(r["label_omissions_json"]) for r in omissions.to_dict("records")}
    image_geom=defaultdict(list)
    for g in q["df_image_geometry"].loc[q["df_image_geometry"].image_representation.eq("Patch_Uint8")].to_dict("records"):
        g=plain(g);image_geom[g["observation_id"]].append({"benchmark":{"image_representation":"Patch_Uint8"},"geometry":g})
    dimension_rows=[]
    for raw in obs.to_dict("records"):
        row=plain(raw);oid=row["observation_id"]
        row.update(split="unassigned",reconstruction_record=rec_lookup[oid],label_omissions=ledger_lookup[oid],image_records=image_geom[oid])
        dimension_rows.append(vqa_quality.geometry_review(row))
    dimension_summary={"policy":"review only, pre-split; no imputation or new exclusion","counts":dict(Counter(f for d in dimension_rows for f in d["review_flags"])),"observations":dimension_rows}
    flag_counts={k:{"true":int(ang[k].eq(True).sum()),"false":int(ang[k].eq(False).sum()),"unavailable":int(ang[k].isna().sum())} for k in FLAGS}
    summary={"observations":len(ang),"images":len(crop),"identity_label_review_observations":int(ang.flag_identity_label_review.sum()),
             "native_patch_failures":len(failed),"primary_status":{str(k):int(v) for k,v in ang.orientation_status.value_counts().items()},
             "independent_flags":flag_counts,"crop_status":{str(k):int(v) for k,v in crop.crop_status.value_counts().items()},
             "legacy_crop_status":{str(k):int(v) for k,v in crop.legacy_status.value_counts().items()},
             "cross_source_comparable":int(cross.standard_crosswalk_comparable.sum()),
             "cross_source_disagreements":int(cross.standard_crosswalk_disagreement.sum()),
             "same_source_group_disagreement":plain(gs.to_dict("records")),
             "heading_manual_availability":plain(availability.to_dict("records"))}
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        ang.to_csv(stage/"orientation_observations.csv",index=False)
        availability.to_csv(stage/"angular_availability.csv",index=False)
        omissions.loc[omissions.flag_identity_label_review].to_csv(stage/"identity_label_omissions.csv",index=False)
        ang.loc[ang.flag_temporal_disagreement.eq(True)].to_csv(stage/"temporal_review.csv",index=False)
        ang.loc[ang.flag_heading_manual_disagreement.eq(True)].to_csv(stage/"heading_manual_review.csv",index=False)
        ang.loc[ang.flag_motion_disagreement.eq(True)].to_csv(stage/"motion_review.csv",index=False)
        ang.loc[ang.flag_identity_label_review].to_csv(stage/"identity_review.csv",index=False)
        sweep.to_csv(stage/"temporal_window_sensitivity.csv",index=False)
        crop.to_csv(stage/"crop_registration_detail.csv",index=False)
        cg.to_csv(stage/"crop_registration_summary.csv",index=False)
        groups.loc[groups.disagreement].to_csv(stage/"classification_group_disagreements.csv",index=False)
        gs.to_csv(stage/"classification_group_summary.csv",index=False)
        cross.to_csv(stage/"classification_cross_source.csv",index=False)
        failed.to_csv(stage/"native_patch_failures.csv",index=False)
        write_json(stage/"dimension_quality_review.json",dimension_summary)
        render_figures(ang,sweep,crop,stage)
        curation_review.build_diagnostics(stage,obs,ang,pd.read_parquet(op/"geometry_candidates.parquet"),crop)
        curation_review.population_csv_figures(stage)
        donor_review.write_donor_review(stage,recs,omissions)
        cm=ang.loc[ang.flag_course_manual_disagreement.eq(True)].copy()
        cm.to_csv(stage/"course_manual_conflicts.csv",index=False)
        curation_review.figure(stage,"course_manual_conflicts.png","C withheld for C–M disagreement by product",cm.product_type.value_counts())
        summary["crop_visual_samples"]=render_crop_samples(crop,obs,ang,q["df_image_characteristics"],catalog,cfg.data_root,stage)
        write_json(stage/"summary.json",summary)
        from .report_guidance import write_report_guide
        write_report_guide(stage,"population",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA);print("Population review:",dest.resolve(),flush=True);print(summary,flush=True)
    return dest
