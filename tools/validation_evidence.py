"""Collect scientific evidence from verified local artifacts; no Git/network writes."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FINGERPRINTS = ("file_inventory", "image_associations", "observation_groups", "research_eligibility")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def membership_digest(ids):
    return hashlib.sha256(json.dumps(sorted(ids), separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def reference(root):
    from opensarship.preparation import REFERENCE
    return read_json(root / REFERENCE)


def integrity(root):
    from opensarship.preparation import require_finalized_dataset
    cfg, ref = require_finalized_dataset(root,return_scientific_audit=True)
    # Report measured current scientific evidence, not the historical snapshot.
    return {"metrics": {"canonical_files_verified": ref["counts"]["files"],
                        "physical_images": ref["counts"]["images"],
                        "observations": ref["counts"]["observations"],
                        "xml_files": ref["counts"]["xml_files"],
                        "canonical_source_verified": True,
                        "developmental_accounting_verified": True,
                        "scientific_reference_verified": ref["approved_reference_status"]=="PASSED"},
            "digests": {k: ref[k]["sha256"] for k in FINGERPRINTS},
            "local": {"etl_output": str(cfg.output_root),
                      "basis": "Exact source scan and current scientific accounting passed.",
                      "historical_comparison": ref["approved_reference_status"],
                      "reference_differences":ref["reference_differences"],"count_deltas":ref["count_deltas"]}}


def verify_completion_accounting(taxonomy, reconstruction, ts, os):
    """Check observed summary totals against manifest-verified records, not old counts."""
    from collections import Counter
    from opensarship.observation_reconstruction import STATIC_FIELDS, MINIMUM_INDEPENDENT_DONOR_TAKES
    n=len(reconstruction)
    require(len(taxonomy)==n and taxonomy.observation_id.is_unique and reconstruction.observation_id.is_unique,
            "Enhancement observation accounting differs")
    for source in ("ais","marinetraffic"):
        expected=Counter(taxonomy[source+"_taxonomy_provenance"])
        recorded=Counter(ts[source]["completion_provenance_counts"])
        require(expected==recorded and sum(recorded.values())==n,"Taxonomy completion accounting differs: "+source)
    disagreements=sum(bool(d["legacy_family_disagreement"]) for d in taxonomy.source_disagreement)
    require(disagreements==ts["source_disagreements"],"Classification disagreement accounting differs")
    actual={field:Counter() for field in STATIC_FIELDS}
    support=Counter()
    for record in reconstruction.to_dict('records'):
        fields=record['static_attributes']
        require(set(fields)==set(STATIC_FIELDS),"Static field coverage differs")
        for field,entry in fields.items():
            completed=entry["completed"];p=completed["provenance"]
            actual[field][p]+=1
            if p=="same_vessel_observed_donors":
                donors=completed.get("donors",[])
                takes={d["data_take_group_id"] for d in donors}
                require(entry["original"] is None and completed["value"] is not None
                        and None not in takes and len(takes)>=MINIMUM_INDEPENDENT_DONOR_TAKES
                        and record.get('data_take_group_id') not in takes
                        and len(takes)==completed["donor_data_take_count"],
                        "Invalid static recovery evidence: "+field)
                tier="single_independent_take" if len(takes)==1 else "multiple_independent_takes"
                require(completed.get("donor_support")==tier,"Static donor support tier differs: "+field)
                support[tier]+=1
    require(support==Counter(os["static_recovery_support_counts"]),"Static donor support accounting differs")
    require(set(os["static_attribute_provenance"])==set(actual),"Static summary field coverage differs")
    for field,counts in actual.items():
        require(counts==Counter(os["static_attribute_provenance"][field]) and sum(counts.values())==n,
                "Static completion accounting differs: "+field)


def enhancements(root, cfg=None, *, frames=None):
    from opensarship import source_taxonomies as tax, observation_reconstruction as rec
    from opensarship.pipeline import sha256_file
    # These readers validate file hashes, source reference, taxonomy lineage,
    # unique observation and image associations, and population counts.
    t = tax.load_vessel_taxonomy_labels(root)
    o = rec.load_observation_reconstruction(root)
    require(set(t.observation_id) == set(o.observation_id), "Enhancement observation coverage differs")
    base = root / "enhancements/metadata"
    tp = base / "vessel_taxonomy" / ("v" + tax.VERSION)
    op = base / "observation_reconstruction" / ("v" + rec.VERSION)
    ts, os = read_json(tp / "summary.json"), read_json(op / "summary.json")
    from opensarship.preparation import latest_prepared
    from opensarship.pipeline import load_tables
    if cfg is None:
        cfg,_,_=latest_prepared(root)
    current=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    obs,images=current["df_compiled"],current["df_compiled_images"]
    require(obs.observation_id.is_unique and images.image_id.is_unique and set(o.observation_id)==set(obs.observation_id),"Current compiled observation/image coverage differs")
    for s in (ts, os):
        require(s["observations"] == len(obs) and s["images"] == len(images),
                "Enhancement population differs from current ETL")
        require(s["products"] == o.scene_id.nunique(), "Enhancement source product coverage differs")
    def completions(source):
        counts = ts[source]["completion_provenance_counts"]
        return sum(counts.get(k, 0) for k in ("same_vessel_observed_donors", "cross_standard_translation"))
    counts = os["static_attribute_provenance"]
    metrics = {"observations": ts["observations"], "physical_images": ts["images"],
               "products": ts["products"], "ais_completions": completions("ais"),
               "mt_completions": completions("marinetraffic"),
               "classification_disagreements": ts["source_disagreements"],
               "static_values_recovered": sum(v.get("same_vessel_observed_donors", 0) for v in counts.values()),
               "mt_width_recovered": counts["mt_width_extreme_m"].get("same_vessel_observed_donors", 0),
               "enhancement_manifests_verified": True}
    # Developmental completion totals are measured outputs, not frozen source facts.
    verify_completion_accounting(t, o, ts, os)
    metrics["static_recoveries_single_take"]=os["static_recovery_support_counts"].get("single_independent_take",0)
    metrics["static_recoveries_multiple_takes"]=os["static_recovery_support_counts"].get("multiple_independent_takes",0)
    require(os["split_assignments_changed"] is False, "Reconstruction reports changed split")
    from opensarship.orientation_enhancements import load_orientation, STATES, CROP_STATES
    orientation_dir,labels=load_orientation(root,cfg)
    orient=read_json(orientation_dir/"summary.json")
    require(orient["observations"]==metrics["observations"] and orient["images"]==metrics["physical_images"],"Orientation population differs")
    require(sum(orient["status_counts"].values())==orient["observations"] and sum(orient["crop_status_counts"].values())==orient["images"],"Orientation coverage differs")
    require(set(labels.observation_id)==set(o.observation_id),"Orientation identity mismatch")
    metrics.update({"orientation_candidates":orient["candidate_count"],"orientation_reversals":orient["reversal_count"],"orientation_approved":orient["approved_directional_labels"]})
    metrics.update({"orientation_status_"+k:orient["status_counts"].get(k,0) for k in STATES})
    metrics.update({"orientation_crop_"+k:orient["crop_status_counts"].get(k,0) for k in CROP_STATES})
    metrics.update({"orientation_independent_"+k:v for k,v in orient.get("independent_eligibility_counts",{}).items()})
    metrics["orientation_reordered_bounds_candidates"]=orient["reordered_bounds_candidates"]
    metrics.update({"orientation_independent_"+k:v for k,v in orient["independent_flag_counts"].items()})
    from opensarship.omitted_observations import load_omissions, OBS_REASONS, IMAGE_REASONS
    omission_dir,omission_obs,omission_images=load_omissions(root,cfg)
    om=read_json(omission_dir/"summary.json")
    require(set(omission_obs.observation_id)==set(o.observation_id) and len(omission_images)==metrics["physical_images"],"Omission population differs")
    for k in ("omitted_observations","retained_observations","omitted_images","retained_images","singleton_rounds"): metrics[k]=om[k]
    metrics["identity_label_review_observations"]=om["identity_label_review_observations"]
    require(om["omitted_observations"]==int(omission_obs.flag_observation_omitted.sum()) and om["retained_observations"]+om["omitted_observations"]==len(omission_obs),"Observation omission accounting differs")
    require(om["omitted_images"]==int(omission_images.flag_image_omitted.sum()) and om["retained_images"]+om["omitted_images"]==len(omission_images),"Image omission accounting differs")
    if "identity_history_status" in omission_obs:
        metrics["identity_history_reinstated"]=int((omission_obs.identity_history_status.eq("plausible_registration_history")&~omission_obs.flag_observation_omitted).sum())
        metrics["identity_history_unresolved"]=int(omission_obs.flag_effective_identity_conflict.sum())
    metrics.update({"omission_observation_"+k:om["observation_reason_counts"].get(k,0) for k in OBS_REASONS})
    metrics.update({"omission_image_"+k:om["image_reason_counts"].get(k,0) for k in IMAGE_REASONS})
    if frames is not None:
        frames.update(taxonomy=t, reconstruction=o, omissions=omission_dir,
                      targets=omission_obs, images=omission_images, **current)
    return {"metrics": metrics, "digests": {"omissions_manifest":sha256_file(omission_dir/"manifest.json"),"taxonomy_manifest": sha256_file(tp / "manifest.json"),
                                           "reconstruction_manifest": sha256_file(op / "manifest.json"),
                                           "orientation_manifest":sha256_file(orientation_dir/"manifest.json")},
            "local": {"taxonomy_version": tax.VERSION, "reconstruction_version": rec.VERSION}}


def choose_membership(active, candidates, explicit=None, allow_new=False):
    """Select approved evidence without silently accepting conflicting locks."""
    from opensarship.layout import read_split_lock
    paths = sorted(set(Path(p).resolve() for p in candidates if Path(p).is_file()))
    active = Path(active).resolve()
    if active.is_file() and active not in paths:
        paths.append(active)
    selected = Path(explicit).resolve() if explicit else None
    if selected is not None and selected not in paths:
        paths.append(selected)
    by_path = {p: membership_digest(read_split_lock(p)["test_observation_ids"]) for p in paths}
    if selected is None:
        require(len(set(by_path.values())) <= 1,
                "Conflicting frozen memberships; explicitly identify the approved lock with --import-lock. No benchmark executed.")
        selected = active if active in by_path else (paths[0] if paths else None)
    if selected is None:
        require(allow_new, "No existing frozen lock. Explicitly authorize a fresh solve with --allow-new-split.")
        return {"membership_sha256": None, "selected_lock": None, "candidate_count": 0}
    require(active not in by_path or by_path[active] == by_path[selected],
            "Active lock differs from approved lock. Preserve both; reconcile manually before executing.")
    return {"membership_sha256": by_path[selected], "selected_lock": str(selected), "candidate_count": len(paths)}


def benchmark_plan(root, explicit=None, allow_new=False, split_version="v1"):
    from opensarship.preparation import latest_prepared
    from opensarship.pipeline import sha256_file
    cfg, _, _ = latest_prepared(root)
    from dataclasses import replace
    cfg=replace(cfg,benchmark_version=split_version)
    folder=cfg.checkpoint(10).parent
    active=folder/"static_split_lock.json"
    staged=folder/"import_split_lock.json"
    candidates = list((root / "outputs/prepared").glob("run-*/benchmark/static_split_lock.json"))
    candidates += list((root / "enhancements/outputs/prepared").glob("run-*/benchmark/static_split_lock.json"))
    if split_version!="v1":
        candidates=[active] if active.is_file() else []
    # An interrupted prior import is also an existing membership commitment.
    if staged.is_file():
        candidates.append(staged)
    result = choose_membership(active, candidates, explicit, allow_new)
    if staged.is_file():
        from opensarship.layout import read_split_lock
        require(membership_digest(read_split_lock(staged)["test_observation_ids"]) == result["membership_sha256"],
                "Staged import differs from selected membership; preserve artifacts and review")
    result["active_lock_sha256"] = sha256_file(active) if active.is_file() else None
    result["output_root"] = str(cfg.output_root)
    result["split_version"] = split_version
    print("Frozen membership preflight:", "preserve existing IDs" if result["membership_sha256"] else "explicitly authorized fresh solve", flush=True)
    return result


def benchmark(root, plan):
    from opensarship.preparation import latest_prepared
    from opensarship.pipeline import load_tables, sha256_file, _verify_checkpoint
    from opensarship.layout import read_split_lock
    cfg, _, _ = latest_prepared(root)
    require(str(cfg.output_root) == plan["output_root"], "Prepared output changed during benchmark")
    from dataclasses import replace
    cfg=replace(cfg,benchmark_version=plan.get("split_version","v1"))
    path = cfg.checkpoint(10).parent/"static_split_lock.json"
    lock = read_split_lock(path)
    digest = membership_digest(lock["test_observation_ids"])
    old_digest = plan["membership_sha256"]
    require(old_digest is None or digest == old_digest, "Frozen TEST membership changed")
    require(plan["active_lock_sha256"] is None or sha256_file(path) == plan["active_lock_sha256"],
            "Existing active lock bytes changed")
    receipt = _verify_checkpoint(cfg, 10)
    tables = load_tables(cfg, 10, ["df_experimental_splits", "df_phase10_readiness", "df_split_leakage_audit",
                                  "df_split_feasibility", "df_phase10_review_metrics"])
    split = tables["df_experimental_splits"]
    ready = tables["df_phase10_readiness"]
    leak = tables["df_split_leakage_audit"]
    feas = tables["df_split_feasibility"]
    require(len(feas) == 1 and len(ready) > 0 and ready.flag_matches_target.notna().all()
            and ready.flag_matches_target.eq(True).all(), "Benchmark readiness failed")
    require(len(leak) > 0 and leak.flag_required.notna().all() and leak.flag_required.eq(True).any(),
            "Required leakage audit missing")
    violations = int(leak.loc[leak.flag_required.eq(True), "cross_split_groups"].sum())
    require(violations == 0, "Required leakage constraints violated")
    ids = set(split.loc[split.split.eq("test"), "observation_id"])
    require(ids == set(lock["test_observation_ids"]), "Published TEST IDs differ from checkpoint")
    observations=load_tables(cfg,7,["df_compiled"])["df_compiled"]
    require(observations.observation_id.is_unique and split.observation_id.is_unique and set(split.observation_id)==set(observations.observation_id) and set(split.split)=={"train","test"} and len(ids)==lock["config"]["test_observations"],"Partition population differs from current ETL or frozen lock")
    exact = ready.loc[ready.check.eq("lock_exact_test_ids"), "observed"]
    require(len(exact) == 1 and int(exact.iloc[0]) == 0, "Exact membership readiness check failed")
    review = dict(zip(tables["df_phase10_review_metrics"].metric, tables["df_phase10_review_metrics"].value))
    row = feas.iloc[0]
    metrics = {"observations": len(split), "train_observations": int(split.split.eq("train").sum()), "test_observations": len(ids),
               "required_leakage_violations": violations, "readiness_passed": int(ready.flag_matches_target.sum()),
               "readiness_total": len(ready), "lock_exact_test_ids": int(exact.iloc[0]),
               "membership_preserved": old_digest is not None, "phase10_receipt_verified": True,
               "physical_images": int(review["physical_files"]), "usable_images": int(review["usable_image_files"]),
               "solver_status": int(row.solver_status)}
    if lock["config"].get("omissions_manifest_sha256"):
        from opensarship.split_exports import latest_partition, read_partition
        inputs=latest_partition(root,plan.get("split_version","v1"))
        for part in ("train","test"):
            data,manifest=read_partition(inputs,part)
            metrics["exported_"+part+"_observations"]=len(data)
            metrics["exported_"+part+"_images"]=sum(len(v) for v in data.image_records)
            require(metrics["exported_"+part+"_images"]==manifest["counts"][part]["images"],"Exported image count differs")
            if part=="test": require(set(data.observation_id)==ids,"Exported TEST membership differs")
    import math
    gap = lock.get("solver_gap")
    if isinstance(gap, (float, int)) and math.isfinite(gap):
        metrics["solver_gap"] = float(gap)
    return {"metrics": metrics, "digests": {"test_membership": digest, "split_lock": sha256_file(path),
                                           "phase10_checkpoint": receipt["checkpoint_sha256"]},
            "local": {"lock_path": str(path), "readiness": ready.to_dict("records"),
                      "leakage": leak.to_dict("records"), "benchmark_plan": plan}}


def vqa_evidence(root, split_version, enhancement_version=None):
    from opensarship.split_exports import latest_partition, verify_manifest
    from opensarship.vqa import SCHEMA, VERSION, REGISTRY, DEFAULT_REPRESENTATIONS, POLARIZATIONS, ANSWER_POLICY, ANSWER_PROVENANCE
    from opensarship.pipeline import sha256_file
    import pyarrow.parquet as pq
    root=Path(root)
    if enhancement_version:
        from opensarship.unsplit_inputs import build_unsplit_inputs
        inputs=build_unsplit_inputs(root,enhancement_version)
        parts=["all"]
    else:
        inputs=latest_partition(root,split_version)
        parts=["train","test"]
    parent=root/"outputs/vqa"/("v"+VERSION)
    from opensarship.split_exports import SCHEMA as INPUT_SCHEMA
    source=verify_manifest(inputs,INPUT_SCHEMA)
    matches=[]
    for directory in sorted(parent.iterdir()):
        if not directory.is_dir() or not (directory/"manifest.json").is_file():
            continue
        m=read_json(directory/"manifest.json")
        ident=m["identity"]
        if (ident["input_identity_sha256"]==source["identity_sha256"]
            and ident["splits"]==parts and ident["representations"]==list(DEFAULT_REPRESENTATIONS)
            and ident["polarizations"]==list(POLARIZATIONS) and not ident["include_recovered_train"]
            and ident.get("answer_policy")==ANSWER_POLICY
            and ident.get("quality_generator_sha256")==sha256_file(root/"src/opensarship/vqa_quality.py")
            and ident["generator_sha256"]==sha256_file(root/"src/opensarship/vqa.py")):
            matches.append(directory)
    require(len(matches)==1,"Expected one VQA product matching default validation policy")
    directory=matches[0]
    m=verify_manifest(directory,SCHEMA)
    cover=read_json(directory/"coverage.json")
    metadata=read_json(directory/"metadata_coverage.json")
    require(set(cover)==set(parts),"VQA partition coverage differs")
    metrics={"vqa_metadata_fields_removed":len(metadata["removed_all_null_fields"]),
             "vqa_metadata_fields_unavailable_omitted":len(metadata["excluded_unavailable_fields"])}
    from publish_validation import VQA_SKIP_REASONS
    from opensarship.vqa import CLASSIFICATION_FIELDS, CLASSIFICATION_SUPPORT_POLICY
    classification=read_json(directory/"classification_support.json")
    omitted_labels=read_json(directory/"classification_label_omissions.json")
    require(classification["policy"]==CLASSIFICATION_SUPPORT_POLICY and classification["selected_partitions"]==parts,"Classification policy differs")
    require(set(classification["fields"])==set(CLASSIFICATION_FIELDS),"Classification field coverage differs")
    require(len(omitted_labels)==sum(v["singleton_observations"] for v in classification["fields"].values()),"Singleton ledger population differs")
    require(all(row["effective_vqa_label"] is None and row["eligibility_provenance"]=="singleton_removal" for row in omitted_labels),"Invalid singleton ledger")
    for field,report in classification["fields"].items():
        for k in ("singleton_classes","singleton_observations","classes_emitted_both_partitions"):
            metrics[f"vqa_classification_{field}_{k}"]=report[k]
        require(all(not any(c["emitted_by_partition"].values()) for c in report["classes"] if c["singleton_removed"]),"Singleton emitted")
    singleton=read_json(directory/"singleton_image_accounting.json")
    require(len(singleton)==len(omitted_labels),"Singleton image ledger count differs")
    tonnage=read_json(directory/"tonnage_availability.json")["observation_groups"]
    for split,c in cover.items():
        metrics[f"{split}_vqa_legacy_singleton_pairs"]=sum(x["legacy_observed_only_suppressed_pairs"] for x in singleton if x["split"]==split)
        metrics[f"{split}_vqa_singleton_pairs"]=sum(x["suppressed_image_question_pairs"] for x in singleton if x["split"]==split)
        require(metrics[f"{split}_vqa_singleton_pairs"]==sum(x["skipped"].get("singleton_removal",0) for x in c["fields"].values()),"Singleton count differs")
        for field in ("mt_gross_tonnage","mt_deadweight_t"):
            for key in ("original_positive","completed_available","recovered","selected_image_answers"):
                metrics[f"{split}_vqa_{field}_{key}"]=sum(x.get(field+"_"+key,0) for x in tonnage if x["split"]==split)
            require(metrics[f"{split}_vqa_{field}_selected_image_answers"]==c["fields"][field]["created"],"Tonnage image count differs")
        null_counts=metadata["per_split"][split]
        require(all(v["null"]+v["non_null"]==c["samples"] for v in null_counts.values()),"Metadata coverage count differs")
        metrics[f"{split}_vqa_metadata_all_null_fields"]=sum(v["non_null"]==0 for v in null_counts.values())
        metrics[f"{split}_vqa_metadata_partial_null_fields"]=sum(v["non_null"]>0 and v["null"]>0 for v in null_counts.values())
        for name,v in null_counts.items():
            metrics[f"{split}_vqa_null_{name.replace('.','_')}"]=v["null"]
        for product,group in c["orientation_audit"].items():
            if product in ("GRD","SLC"):
                for k,v in group.items():
                    if v is not None:
                        metrics[f"{split}_vqa_orientation_{product}_{k}"]=v
        require(c["readback_verified"] and c["samples"]>0,"Empty or unverified VQA")
        require(c["possible_samples"]==c["samples"]+c["skipped_samples"],"VQA conservation differs")
        require(pq.ParquetFile(directory/(split+".parquet")).metadata.num_rows==c["samples"],"VQA row count differs")
        for field,row in c["fields"].items():
            require(field in REGISTRY and row["possible"]==row["created"]+sum(row["skipped"].values()),"VQA field accounting differs")
            for k,v in {"possible":row["possible"],"created":row["created"],"skipped":sum(row["skipped"].values())}.items():
                metrics[f"{split}_vqa_field_{field}_{k}"]=v
            require(sum(row["provenance"].values())==row["created"] and set(row["provenance"])<=set(ANSWER_PROVENANCE),"Provenance counts differ")
            metrics[f"{split}_vqa_field_{field}_observations"]=row["observations"]
            for prov,count in row["provenance"].items():
                metrics[f"{split}_vqa_field_{field}_provenance_{prov}"]=count
            for reason,count in row["skipped"].items():
                public_reason=reason if reason in VQA_SKIP_REASONS else "other"
                key=f"{split}_vqa_skip_{public_reason}"
                metrics[key]=metrics.get(key,0)+count
        require(sum(v for k,v in metrics.items() if k.startswith(f"{split}_vqa_skip_"))==c["skipped_samples"],"Published skip reasons do not conserve counts")
        for k in ("samples","possible_samples","skipped_samples","selected_images","observations_with_samples"):
            metrics[split+"_vqa_"+k]=c[k]
    metrics["vqa_readback_verified"]=True
    metrics["vqa_field_count"]=len(cover[parts[0]]["fields"])
    for part in parts:
        require(cover[part]["observations_with_samples"]<=source["counts"][part]["observations"],"VQA observation population exceeds input")
    digests={"vqa_manifest":sha256_file(directory/"manifest.json"),
             ("enhancement_input_manifest" if enhancement_version else "split_input_manifest"):sha256_file(inputs/"manifest.json")}
    if enhancement_version: digests["unsplit_membership"]=source["counts"]["all"]["membership_sha256"]
    else: digests["test_membership"]=source["identity"]["test_membership_sha256"]
    return {"metrics":metrics,"digests":digests,
            "local":{"vqa_directory":str(directory),"coverage":cover,"metadata_coverage":metadata}}


def geometry_evidence(root,split_version):
    from opensarship.image_geometry import build_geometry, SCHEMA, STAT_KEYS, REASONS, FIELDS
    from opensarship.split_exports import latest_partition, verify_manifest, read_json
    from opensarship.pipeline import sha256_file
    import pyarrow.parquet as pq
    inputs=latest_partition(root,split_version)
    directory=build_geometry(root,inputs)
    manifest=verify_manifest(directory,SCHEMA)
    require(manifest["candidate_only"] is True,"Geometry is not an approved label product")
    summary=read_json(directory/"summary.json")
    metrics={"geometry_scenes":summary["scene_count"],
             "geometry_corner_models_resolved":summary["corner_models_resolved"],
             "geometry_corner_controls_available":summary["corner_controls_available"]}
    for field,count in summary["field_coverage"].items():
        require(field in FIELDS,"Unexpected geometry field")
        metrics["geometry_available_"+field]=count
    total=0
    for split,report in summary["partitions"].items():
        n=report["metrics"]["observations"];total+=n
        require(sum(report["reasons"].values())==n,"Geometry status accounting differs")
        for key,value in report["metrics"].items():
            require(key in STAT_KEYS,"Unexpected geometry metric")
            metrics[f"{split}_geometry_{key}"]=value
        for reason,count in report["reasons"].items():
            require(reason in REASONS,"Unexpected geometry rejection reason")
            metrics[f"{split}_geometry_status_{reason}"]=count
    require(pq.ParquetFile(directory/"geometry_candidates.parquet").metadata.num_rows==total,"Geometry record count differs")
    return {"metrics":metrics,"digests":{"geometry_manifest":sha256_file(directory/"manifest.json"),
             "split_input_manifest":sha256_file(inputs/"manifest.json")},
             "local":{"geometry_directory":str(directory),"summary":summary}}


def angular_evidence(root,split_version):
    from opensarship.angular_analysis import build_angular_analysis, SCHEMA, allowed_metric_keys
    from opensarship.image_geometry import build_geometry
    from opensarship.split_exports import latest_partition, verify_manifest, read_json
    from opensarship.pipeline import sha256_file
    inputs=latest_partition(root,split_version)
    geometry=build_geometry(root,inputs)
    directory=build_angular_analysis(root,inputs,geometry,split="train")
    verify_manifest(directory,SCHEMA)
    summary=read_json(directory/"summary.json")
    require(summary["split"]=="train" and summary["candidate_only"] is True,"Unexpected angular analysis policy")
    require(set(summary["metrics"])<=allowed_metric_keys(),"Unexpected angular aggregate metric")
    require(summary["included_observations"]+summary["excluded_nonvessel_or_ambiguous"]==summary["input_observations"],"Angular population mismatch")
    return {"metrics":{**summary["metrics"],"angular_input_observations":summary["input_observations"],
                       "angular_included_observations":summary["included_observations"],
                       "angular_excluded_observations":summary["excluded_nonvessel_or_ambiguous"]},
            "digests":{"angular_manifest":sha256_file(directory/"manifest.json"),
                       "geometry_manifest":sha256_file(geometry/"manifest.json"),
                       "split_input_manifest":sha256_file(inputs/"manifest.json")},
            "local":{"angular_directory":str(directory),"summary":summary}}


def ground_plane_evidence(root,enhancement_version):
    from opensarship.pipeline import sha256_file
    from opensarship.ground_plane_review import build,resolve_source,SCHEMA
    from opensarship.unsplit_inputs import build_unsplit_inputs
    from opensarship.split_exports import verify_manifest
    inputs=build_unsplit_inputs(root,enhancement_version or "unsplit_v1")
    source=resolve_source(root,inputs)
    directory=build(root,inputs,source)
    verify_manifest(directory,SCHEMA)
    summary=read_json(directory/"summary.json")
    require(summary["candidate_only"] is True,"Unexpected ground-plane approval status")
    require(summary["rendered_comparisons"]>0 and summary["render_failures"]==0,"Ground-plane review rendering incomplete; see local render_failures.json")
    counts=read_json(source/"summary.json")["counts"]
    keys=("source_images","crop_plans","crop_plan_failures","same_take_identity_pairs","near_simultaneous_pairs","conditional_heading_conflicts","conditional_M_star","rendered_comparisons","rendered_pairs","render_failures","median_full_padding","median_compact_padding_predicted")
    metrics={"ground_plane_"+k:summary[k] for k in keys}
    metrics.update(ground_plane_candidate_images=counts.get("candidate",0),ground_plane_withheld_images=counts.get("withheld",0))
    require(metrics["ground_plane_candidate_images"]+metrics["ground_plane_withheld_images"]==summary["source_images"],"Ground-plane population mismatch")
    return {"metrics":metrics,"digests":{"ground_plane_manifest":sha256_file(source/"manifest.json"),"ground_plane_review_manifest":sha256_file(directory/"manifest.json")},"local":{"directory":str(directory),"summary":summary}}


def ground_plane_quality_evidence(root,enhancement_version):
    from opensarship.enhancements import build_enhancements
    from opensarship.ground_plane_manifest import verify_ground_manifest
    from opensarship.ground_plane_quality import REPORT_SCHEMA,verify_quality_pixels
    from opensarship.split_exports import verify_manifest
    from opensarship.pipeline import sha256_file
    products=build_enhancements(root,offline=True,ground_plane=True,enhancement_version=enhancement_version or "unsplit_v1")
    path,s=products["ground_plane_quality"];review,rs=products["ground_plane_quality_review"]
    valid_count=verify_quality_pixels(path);verify_manifest(review,REPORT_SCHEMA)
    require(s["candidate_only"] and rs["candidate_only"] and s["native_fallback_retained"],"Unexpected candidate policy")
    n=s["counts"].get("candidate",0);w=s["counts"].get("withheld",0)
    require(n+w==s["source_images"] and sum(s["crop_kinds"].values())==n,"Quality population mismatch")
    require(valid_count==n==s["vqa_geometry_eligible_images"],"Strict valid-pixel count mismatch")
    require(rs["rendered_comparisons"]>0,"No quality review figures")
    metrics={"quality_debug_saved_images":s["debug_saved_images"],"quality_vqa_geometry_eligible_images":s["vqa_geometry_eligible_images"],"quality_zero_padding_verified_images":valid_count,"quality_candidate_images":n,"quality_withheld_images":w,"quality_source_images":s["source_images"],
             "quality_square_images":s["crop_kinds"].get("square",0)+s["crop_kinds"].get("reduced_square",0),
             "quality_rectangle_images":s["crop_kinds"].get("rectangle",0),
             "quality_observations_with_candidate":s["observations_with_candidate"],
             "quality_observations_with_uint8_candidate":s["observations_with_uint8_candidate"],
             "quality_location_review_candidates":rs["location_review_candidates"],
             "quality_location_review_without_identity_agreement":rs["location_review_without_identity_agreement"],
             "quality_rendered_comparisons":rs["rendered_comparisons"],"quality_rendered_pairs":rs["rendered_pairs"]}
    return {"metrics":metrics,"digests":{"quality_manifest":sha256_file(path/"manifest.json"),"quality_review_manifest":sha256_file(review/"manifest.json")},
            "local":{"quality":str(path),"review":str(review),"summary":s,"review_summary":rs}}


def directional_recovery_evidence(root,enhancement_version):
    from opensarship.enhancements import build_enhancements
    from opensarship.directional_recovery import SCHEMA
    from opensarship.split_exports import verify_manifest
    from opensarship.pipeline import sha256_file
    path,s=build_enhancements(root,offline=True,directional_recovery=True,enhancement_version=enhancement_version or "unsplit_v1")["directional_recovery"]
    verify_manifest(path,SCHEMA)
    require(s["candidate_only"] and s["observations"]>0,"Recovery evidence incomplete")
    require(s["location_rendered"]<=s["location_unconfirmed"],"Donor figure accounting mismatch")
    return {"metrics":{"recovery_"+k:v for k,v in s.items() if k!="candidate_only"},"digests":{"directional_recovery_manifest":sha256_file(path/"manifest.json")},"local":{"directory":str(path),"summary":s}}

def vtor_evidence(root, enhancement_version):
    from opensarship.vtor import build, verify, METRIC_KEYS
    from opensarship.vtor_review import build_report
    from opensarship.pipeline import sha256_file
    path=build(root,enhancement_version or "unsplit_v1")
    verify(path)
    review=build_report(root,path)
    s=read_json(path/"summary.json")
    require(set(s)==set(METRIC_KEYS),"VTOR aggregate metric mismatch")
    return {"metrics":{"vtor_"+k:v for k,v in s.items()},
            "digests":{"vtor_manifest":sha256_file(path/"manifest.json"),"vtor_review_manifest":sha256_file(review/"manifest.json")},
            "local":{"directory":str(path),"report_directory":str(review),"summary":s}}


def vtor_identity_evidence(root, enhancement_version):
    from opensarship import vtor, vtor_identity
    from opensarship.vtor_identity_review import build_report
    from opensarship.vtor_review import build_report as structural_report
    from opensarship.pipeline import sha256_file
    product=vtor.build(root,enhancement_version or "unsplit_v1")
    path=vtor_identity.build(root,product)
    review=build_report(root,path,product)
    structural=structural_report(root,product)
    s=read_json(path/"summary.json")
    require(set(s)==set(vtor_identity.METRIC_KEYS),"VTOR identity aggregate metric mismatch")
    return {"metrics":{"vtor_identity_"+k:v for k,v in s.items()},
        "digests":{"vtor_manifest":sha256_file(product/"manifest.json"),"vtor_review_manifest":sha256_file(structural/"manifest.json"),
            "vtor_identity_manifest":sha256_file(path/"manifest.json"),"vtor_identity_review_manifest":sha256_file(review/"manifest.json")},
        "local":{"directory":str(path),"report_directory":str(review),"structural_report_directory":str(structural),"summary":s}}


def vtor_graph_evidence(root, enhancement_version):
    import time
    from opensarship import vtor, vtor_identity, vtor_graph
    from opensarship.vtor_graph_review import build_report
    from opensarship.pipeline import sha256_file
    product=vtor.build(root,enhancement_version or "unsplit_v1")
    identity=vtor_identity.build(root,product)
    path=vtor_graph.build(root,product,identity)
    start=time.perf_counter()
    graph=vtor_graph.load_graph(path)
    elapsed=time.perf_counter()-start
    s=read_json(path/"summary.json")
    require(set(s)==set(vtor_graph.METRIC_KEYS),"VTOR graph metric mismatch")
    require(graph.number_of_nodes()==s["graph_nodes"] and graph.number_of_edges()==s["graph_edges"],"Graph reload conservation differs")
    del graph
    review=build_report(root,path)
    print(f"VTOR full NetworkX graph reload: {elapsed:.2f}s",flush=True)
    return {"metrics":{"vtor_graph_"+k:v for k,v in s.items()},
            "digests":{"vtor_manifest":sha256_file(product/"manifest.json"),"vtor_identity_manifest":sha256_file(identity/"manifest.json"),
                       "vtor_graph_manifest":sha256_file(path/"manifest.json"),"vtor_graph_review_manifest":sha256_file(review/"manifest.json")},
            "local":{"directory":str(path),"report_directory":str(review),"summary":s,"graph_reload_seconds":elapsed}}


def build_evidence(root, version, run_id):
    from opensarship.preparation import require_finalized_dataset
    from opensarship.vtor_build import Stages
    from opensarship.vtor_comparison import validate

    stages = Stages()
    with stages("Canonical file hashes and scientific audit"):
        cfg, ref = require_finalized_dataset(root, return_scientific_audit=True)
    with stages("Enhancement metadata"):
        frames = {}
        enhanced = enhancements(root, cfg, frames=frames)
    return validate(root, version, run_id, cfg, {k: ref[k]["sha256"] for k in FINGERPRINTS},
                    enhanced["digests"], stages, frames)


def audit_evidence(root, version, run):
    """Keep detailed file paths and nested evidence out of the harness summary."""
    from opensarship.pipeline import sha256_file
    from opensarship.vtor_audit import capture

    dest = run / "vtor-baseline.json"
    require(not dest.exists(), "Audit output already exists. Use a new validation run.")
    source = integrity(root)
    enhanced = enhancements(root)
    data = capture(root, version, run, source, enhanced)
    data["integrity"] = source
    data["enhancement_metrics"] = enhanced["metrics"]
    write_json(dest, data)
    metrics = dict(source["metrics"], relations=len(data["relations"]),
                   checkpoint_tables=sum(len(p["tables"]) for p in data["checkpoints"].values()),
                   nested_fields=len(data["nested_fields"]), frozen_locks=len(data["locks"]),
                   generated_files=len(data["generated_files"]),
                   generated_bytes=sum(r["bytes"] for r in data["generated_files"]),
                   warnings=len(data["warnings"]))
    for warning in data["warnings"]:
        print("REVIEW", warning, flush=True)
    print(f"Private VTOR baseline\n\n{dest.resolve()}\n", flush=True)
    return {"metrics": metrics,
            "digests": {"baseline": data["baseline_sha256"], "audit_file": sha256_file(dest)},
            "local": {"baseline": str(dest), "warnings": data["warnings"], "cleanup_authorized": False}}


def rebuild(root, version, *, repeat=False):
    """One offline preparation, snapshot build and independent source check."""
    from opensarship import preparation, vtor_build as vb
    stages = vb.Stages()
    with preparation.canonical_preparation(root, stages) as (cfg, source, mode):
        before = {k:source[k]["sha256"] for k in FINGERPRINTS}
        snapshot = vb.build(root, version, stages=stages)
    with stages("Snapshot components and relation index"):
        index, paths = vb.components(root, snapshot)
        measurements = read_json(paths["measurements"]/"manifest.json")
        roster, cohort = index["roster"], index["cohort"]
        print("Verified snapshot:", snapshot, flush=True)
        print(f"Verified {len(index['relations'])} relations and {len(measurements['columns'])} measurement fields")
    if repeat:
        from opensarship import vtor_parity
        comparison = vtor_parity.validate(root, version, stages=stages, current=(index, paths, before))
    with stages("Independent canonical integrity"):
        result = integrity(root)
        metrics = result["metrics"]
        require(result["digests"] == before and metrics["scientific_reference_verified"]
                and Path(result["local"]["etl_output"]) == cfg.output_root
                and metrics["observations"] == roster["targets"] and metrics["physical_images"] == roster["native_images"],
                "Source, scientific reference, preparation or roster changed during rebuild")
        metrics.update(processing_targets=cohort["targets"], processing_images=cohort["images"],
                       relations_verified=len(index["relations"]), measurement_fields=len(measurements["columns"]))
        result["digests"].update(snapshot=vb.fingerprint(snapshot), **{k:v["sha256"] for k,v in index["components"].items()})
        if repeat:
            result["local"]["independent_rebuild"] = comparison
            metrics["reproduced_relations"] = comparison["relations_equal"]
            metrics["reproduced_measurement_fields"] = comparison["measurement_fields"]
        result["local"].update(rebuild_snapshot=vb.acq.ordinary_path(snapshot), stage_seconds=stages.seconds,
                               preparation=mode, relations={k:v["rows"] for k,v in index["relations"].items()})
        print(f"Verified {roster['targets']:,} targets | {cohort['targets']:,} processing targets | "
              f"{cohort['images']:,} processing images", flush=True)
    return result


def main():
    from validation_profiles import VTOR_PROFILES, VTOR_INPUTS
    parser = argparse.ArgumentParser(description=__doc__)
    checks = {"ground-plane": ground_plane_evidence, "ground-plane-quality": ground_plane_quality_evidence,
              "directional-recovery": directional_recovery_evidence, "vtor": vtor_evidence,
              "vtor-identity": vtor_identity_evidence, "vtor-graph": vtor_graph_evidence}
    parser.add_argument("kind", choices=["integrity", "enhancements", "benchmark-plan", "benchmark",
                        "geometry", "angular", "vqa", *checks, "vtor-vessel", "vtor-audit", *VTOR_PROFILES])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--import-lock", type=Path)
    parser.add_argument("--allow-new-split", action="store_true")
    parser.add_argument("--split-version",default="v1")
    parser.add_argument("--enhancement-version")
    for key in sorted(set(VTOR_INPUTS.values())):
        parser.add_argument("--"+key+"-run")
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    if args.repeat and args.kind != "vtor-rebuild":
        parser.error("--repeat requires vtor-rebuild")
    # Evidence outputs are confined to the local validation reports workspace.
    dest = args.output.resolve()
    require(dest.is_relative_to((ROOT / "reports/validation").resolve()), "Evidence output outside reports/validation")
    version = args.enhancement_version or "unsplit_v1"
    if args.kind == "benchmark-plan":
        result = benchmark_plan(ROOT, args.import_lock, args.allow_new_split,args.split_version)
    elif args.kind == "benchmark":
        require(args.plan is not None, "Benchmark plan required")
        result = benchmark(ROOT, read_json(args.plan))
    elif args.kind=="geometry":
        result=geometry_evidence(ROOT,args.split_version)
    elif args.kind=="angular":
        result=angular_evidence(ROOT,args.split_version)
    elif args.kind == "vtor-rebuild":
        result = rebuild(ROOT, version, repeat=args.repeat)
    elif args.kind == "vtor-replay":
        from opensarship.vtor_build import Stages
        from opensarship.vtor_consumers import replay
        result = replay(ROOT, version, args.consumer_run, Stages())
    elif args.kind == "vtor-consumers":
        from opensarship.vtor_consumers import validate
        result = validate(ROOT, version, args.parity_run)
    elif args.kind == "vtor-parity":
        from opensarship.vtor_parity import validate
        result = validate(ROOT, version, args.candidate_run)
    elif args.kind == "vtor-build":
        result = build_evidence(ROOT, version, args.baseline_run)
    elif args.kind == "vtor-audit":
        result = audit_evidence(ROOT, version, dest.parent)
    elif args.kind=="vtor-vessel":
        from opensarship.vtor_vessel_review import validate
        result=validate(ROOT, version)
    elif args.kind in checks:
        result = checks[args.kind](ROOT, args.enhancement_version)
    elif args.kind=="vqa":
        result=vqa_evidence(ROOT,args.split_version,args.enhancement_version)
    else:
        result = {"integrity": integrity, "enhancements": enhancements}[args.kind](ROOT)
    write_json(dest, result)
    if args.kind in VTOR_PROFILES:
        return
    print(f"Evidence collected: {args.kind}\n\n{dest.resolve()}\n", flush=True)


if __name__ == "__main__":
    main()
