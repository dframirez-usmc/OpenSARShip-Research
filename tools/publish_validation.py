"""Opt-in publication of allowlisted aggregate validation evidence via GitHub CLI."""
from __future__ import annotations
import argparse
import json
import re
import shutil
from release_series import series, marker, legacy, matching_issue, version_at_commit
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "dframirez-usmc/OpenSARShip-Research"
ISSUE = 1
ISSUE_URL = f"https://github.com/{REPOSITORY}/issues/{ISSUE}"
from validation_profiles import PROFILES as FIXED_PROFILES, public_profile_valid, operations
PROFILES = set(FIXED_PROFILES) | {"unit","benchmark"}  # historical fixed profiles
STATES = {"PASSED", "FAILED", "BLOCKED", "CANCELLED"}
STEP_NAMES = {"pip-check", "pytest", "compile", "setup", "setup-evidence", "integrity-evidence",
              "enhancements", "enhancements-evidence", "benchmark-plan", "benchmark",
              "benchmark-evidence", "benchmark-repeat", "benchmark-repeat-evidence", "geometry-evidence", "angular-evidence", "vqa", "vqa-evidence", "vqa-unsplit", "vqa-unsplit-evidence", "ground-plane-evidence", "ground-plane-quality-evidence", "directional-recovery-evidence", "vtor-evidence", "vtor-identity-evidence", "vtor-graph-evidence"}
METRIC_KEYS = {"canonical_files_verified", "physical_images", "observations", "xml_files",
               "scientific_reference_verified", "canonical_source_verified", "developmental_accounting_verified", "products", "ais_completions", "mt_completions",
               "classification_disagreements", "static_values_recovered", "mt_width_recovered", "static_recoveries_single_take", "static_recoveries_multiple_takes",
               "enhancement_manifests_verified", "train_observations", "test_observations",
               "required_leakage_violations", "readiness_passed", "readiness_total",
               "lock_exact_test_ids", "membership_preserved", "phase10_receipt_verified",
               "usable_images", "solver_status", "solver_gap", "tests", "passed", "failed",
               "errors", "skipped", "vqa_readback_verified", "vqa_field_count"}
METRIC_KEYS |= {"recovery_"+k for k in ("observations","matched_pairs","strict_donor_pairs","location_unconfirmed","location_rendered","direction_frame_candidates","direction_without_position","manual_length_withheld","heading_conflicts","H_donor_recovered","C_donor_recovered","matched_frames_agree","manual_star_corroborated","manual_star_flipped")}
METRIC_KEYS |= {"quality_"+k for k in ("debug_saved_images","vqa_geometry_eligible_images","zero_padding_verified_images","candidate_images","withheld_images","source_images","square_images","rectangle_images","observations_with_candidate","observations_with_uint8_candidate","location_review_candidates","location_review_without_identity_agreement","rendered_comparisons","rendered_pairs")}
METRIC_KEYS |= {"ground_plane_"+k for k in ("source_images","crop_plans","crop_plan_failures","same_take_identity_pairs","near_simultaneous_pairs","conditional_heading_conflicts","conditional_M_star","rendered_comparisons","rendered_pairs","render_failures","median_full_padding","median_compact_padding_predicted","candidate_images","withheld_images")}
METRIC_KEYS |= {f"{s}_vqa_{k}" for s in ("train","test","all") for k in ("samples","possible_samples","skipped_samples","selected_images","observations_with_samples")}
from opensarship.vqa import REGISTRY, _schema, ANSWER_PROVENANCE
METRIC_KEYS |= {f"{s}_vqa_field_{field}_{k}" for s in ("train","test","all") for field in REGISTRY for k in ("possible","created","skipped","observations")}
METRIC_KEYS |= {f"{s}_vqa_field_{field}_provenance_{prov}" for s in ("train","test","all") for field in REGISTRY for prov in ANSWER_PROVENANCE}
METRIC_KEYS |= {f"{s}_vqa_{k}" for s in ("train","test","all") for k in ("legacy_singleton_pairs","singleton_pairs")}
METRIC_KEYS |= {f"{s}_vqa_{field}_{k}" for s in ("train","test","all") for field in ("mt_gross_tonnage","mt_deadweight_t") for k in ("original_positive","completed_available","recovered","selected_image_answers")}
VQA_SKIP_REASONS={"manual_length_inconsistent","course_manual_conflict","course_low_speed","course_speed_unavailable","course_unavailable","heading_unavailable","manual_unavailable","orientation_conflict","motion_conflict","reference_unavailable","geometry_unverified","identity_conflict","non_vessel_or_ambiguous","direction_motion_conflict","identity_conflict_label_omission","direction_time_unverified","singleton_removal","directional_adjudication_pending","non_vessel_or_ambiguous_object","unobserved_or_inferred_taxonomy","unavailable_label","missing_value","invalid_numeric","outside_valid_range","task_ineligible","orientation_frame_unverified","not_same_vessel_recovery","recovery_not_train_disjoint","recovery_ineligible","missing_missing","missing_absent","missing_empty","missing_nonpositive","missing_nonfinite","missing_invalid_numeric","missing_out_of_range","missing_present","missing_missing_token","missing_repeated","missing_invalid_time","missing_invalid_identifier","geographic_to_image_frame_unverified","other"}
METRIC_KEYS |= {f"{s}_vqa_skip_{reason}" for s in ("train","test","all") for reason in VQA_SKIP_REASONS}
METRIC_KEYS |= {"vqa_metadata_fields_removed","vqa_metadata_fields_unavailable_omitted"}
from opensarship.vqa import CLASSIFICATION_FIELDS
METRIC_KEYS |= {f"vqa_classification_{f}_{k}" for f in CLASSIFICATION_FIELDS for k in ("singleton_classes","singleton_observations","classes_emitted_both_partitions")}
METRIC_KEYS |= {f"{s}_vqa_metadata_{k}_null_fields" for s in ("train","test","all") for k in ("all","partial")}
METRIC_KEYS |= {f"{s}_vqa_null_{parent}_{field.name}" for s in ("train","test","all") for parent in ("image","collection_metadata") for field in _schema().field(parent).type}
METRIC_KEYS |= {f"{s}_vqa_null_short_label_numeric" for s in ("train","test","all")}
METRIC_KEYS |= {f"{s}_vqa_orientation_{p}_{k}" for s in ("train","test","all") for p in ("GRD","SLC") for k in ("observations","north_available","manual_available","heading_available","course_available","square_grd_comparisons","plus_median_circular_error_deg","minus_median_circular_error_deg")}
from opensarship.image_geometry import FIELDS, STAT_KEYS, REASONS
METRIC_KEYS |= {"geometry_scenes","geometry_corner_models_resolved","geometry_corner_controls_available"}
METRIC_KEYS |= {"geometry_available_"+field for field in FIELDS}
METRIC_KEYS |= {f"{s}_geometry_{k}" for s in ("train","test") for k in STAT_KEYS}
METRIC_KEYS |= {f"{s}_geometry_status_{reason}" for s in ("train","test") for reason in REASONS}
from opensarship.angular_analysis import allowed_metric_keys
METRIC_KEYS |= allowed_metric_keys() | {"angular_input_observations","angular_included_observations","angular_excluded_observations"}
from opensarship.orientation_enhancements import STATES as ORIENTATION_STATES, CROP_STATES
METRIC_KEYS |= {"orientation_candidates","orientation_reversals","orientation_approved"} | {"orientation_status_"+k for k in ORIENTATION_STATES} | {"orientation_crop_"+k for k in CROP_STATES}
from opensarship.omitted_observations import OBS_REASONS, IMAGE_REASONS
METRIC_KEYS |= {"omitted_observations","retained_observations","omitted_images","retained_images","singleton_rounds","exported_train_observations","exported_test_observations","exported_train_images","exported_test_images"} | {"omission_observation_"+k for k in OBS_REASONS} | {"omission_image_"+k for k in IMAGE_REASONS}
from opensarship.vtor import METRIC_KEYS as VTOR_METRICS
METRIC_KEYS |= {"vtor_"+k for k in VTOR_METRICS}
from opensarship.vtor_identity import METRIC_KEYS as VTOR_IDENTITY_METRICS
METRIC_KEYS |= {"vtor_identity_"+k for k in VTOR_IDENTITY_METRICS}
from opensarship.vtor_graph import METRIC_KEYS as VTOR_GRAPH_METRICS
METRIC_KEYS |= {"vtor_graph_"+k for k in VTOR_GRAPH_METRICS}
DIGEST_KEYS = {"vtor_graph_manifest","vtor_graph_review_manifest","vtor_identity_manifest","vtor_identity_review_manifest","vtor_manifest","vtor_review_manifest","enhancement_input_manifest","unsplit_membership","omissions_manifest","orientation_manifest","file_inventory", "image_associations", "observation_groups", "research_eligibility",
               "taxonomy_manifest", "reconstruction_manifest", "test_membership", "split_lock",
               "phase10_checkpoint", "vqa_manifest", "split_input_manifest", "geometry_manifest", "angular_manifest","ground_plane_manifest","ground_plane_review_manifest","quality_manifest","quality_review_manifest","directional_recovery_manifest"}


def public_markdown(report):
    """Build a public payload from explicit keys/types, never arbitrary local strings."""
    import math
    sha, profile, state, run_id = (report[k] for k in ("commit", "profile", "state", "run_id"))
    if not (re.fullmatch(r"[0-9a-f]{40}", sha) and public_profile_valid(profile) and state in STATES
            and re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", run_id)):
        raise ValueError("Invalid publication identity/state")
    if report.get("schema") != "opensarship-local-validation-v1" or report.get("commit_verified") is not True or report.get("origin_matches") is not True:
        raise ValueError("Only a verified, clean checkout of the intended repository can be published")
    lines = [f"### Local validation — {profile}: {state}", "",
             f"Commit: `{sha}`", f"Run: `{run_id}`", "",
             "| Step | State | Exit code | Seconds |", "|---|---|---:|---:|"]
    if "software_version" in report:
        series(report["software_version"])
        lines[4:4] = [f"Software: `{report['software_version']}`"]
        split = report.get("split_version", "v1")
        if not re.fullmatch(r"(?:split_)?v[1-9][0-9]*", split):
            raise ValueError("Invalid split version")
        lines[5:5] = [f"Experimental split: `{split}`"]
        if "enhancement_version" in report:
            enh=report["enhancement_version"]
            if not isinstance(enh,str) or not re.fullmatch(r"(?:unsplit_)?v[1-9][0-9]*",enh): raise ValueError("Invalid enhancement version")
            lines[6:6]=[f"Enhancement input: `{enh}`"]
    for step in report.get("steps", []):
        name, status = step["name"], step["state"]
        if name not in STEP_NAMES or status not in STATES | {"RUNNING", "PENDING"}:
            raise ValueError("Unknown step in publication report")
        code = step.get("exit_code")
        seconds = step.get("seconds")
        if code is not None and type(code) is not int:
            raise ValueError("Invalid exit code")
        if seconds is not None and (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0):
            raise ValueError("Invalid elapsed time")
        lines.append(f"| {name} | {status} | {code if code is not None else '—'} | {seconds if seconds is not None else '—'} |")
        for key, value in sorted(step.get("metrics", {}).items()):
            if key in METRIC_KEYS and type(value) in (int, float, bool) and math.isfinite(value):
                lines.append(f"| ↳ {key} | {value} | | |")
        for key, value in sorted(step.get("digests", {}).items()):
            if key in DIGEST_KEYS and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                lines.append(f"| ↳ {key} | `{value}` | | |")
    lines += ["", "Aggregate evidence only. Raw logs and data remain local. Researcher acceptance is separate."]
    return "\n".join(lines)


def public_payloads(report):
    """Split comprehensive evidence into bounded, independently attributable comments."""
    # Validate every step, even if a report is later separated into comments.
    full=public_markdown(report)
    ops=operations(report["profile"])
    if not {"vqa","vqa-unsplit"}<=set(ops) or "enhancement_version" not in report:
        if len(full.encode("utf-8"))>60000: raise ValueError("Public payload exceeds conservative GitHub comment size limit")
        return [full]
    detail_names={"vqa-unsplit-evidence","vqa-evidence"}
    summary=dict(report,steps=[{k:v for k,v in step.items() if k not in ("metrics","digests")}
                               if step["name"] in detail_names else step for step in report["steps"]])
    payloads=[public_markdown(summary)]
    for step in report["steps"]:
        if step["name"] not in detail_names or not step.get("metrics"): continue
        mode="unsplit enhancement input" if step["name"]=="vqa-unsplit-evidence" else "experimental TRAIN/TEST split"
        detail=public_markdown(dict(report,steps=[step]))
        detail=detail.replace("\n\n",f" — {mode}\n\n",1)
        payloads.append(detail)
    if any(len(body.encode("utf-8"))>60000 for body in payloads):
        raise ValueError("Public payload exceeds conservative GitHub comment size limit")
    return payloads


def gh_post(endpoint, payload):
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("GitHub CLI not found. Install gh and authenticate before publishing.")
    cmd = [gh, "api", "--hostname", "github.com", "--method", "POST", endpoint, "--input", "-"]
    print("GitHub request: POST", endpoint, flush=True)
    result = subprocess.run(cmd, input=json.dumps(payload), text=True, encoding="utf-8",
                            capture_output=True, shell=False, cwd=ROOT)
    if result.returncode:
        # Diagnostics stay local. Do not put stderr or credential output in a public comment.
        raise RuntimeError("GitHub CLI publication failed: " + result.stderr.strip())
    return json.loads(result.stdout)


def resolve_issue(version):
    if legacy(version):
        return ISSUE
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("GitHub CLI not found")
    result = subprocess.run([gh, "api", "--hostname", "github.com", "--paginate", "--slurp",
                             f"repos/{REPOSITORY}/issues?state=all&per_page=100"],
                            capture_output=True, text=True, encoding="utf-8", cwd=ROOT, check=True)
    issues = [issue for page in json.loads(result.stdout) for issue in page]
    number = matching_issue(version, issues)
    if number is not None:
        return number
    created = gh_post(f"repos/{REPOSITORY}/issues", {
        "title": f"{series(version)} - Local scientific validation",
        "body": marker(version) + "\n\nCommit-specific aggregate validation evidence. Raw logs and data remain local. Researcher acceptance is separate."
    })
    number = matching_issue(version, [created])
    if number is None:
        raise ValueError("Issue creation was not verified")
    return number


def publish(report_path, *, yes=False, dry_run=False, show_payload=False):
    report_path = Path(report_path).resolve()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    bodies = public_payloads(report)
    body = "\n\n---\n\n".join(bodies)
    version = report.get("software_version")
    if version is not None and version_at_commit(ROOT, report["commit"]) != version:
        raise ValueError("Report software version differs from tested commit")
    if report.get("split_version", "v1") != "v1" and version is None:
        raise ValueError("Versionless report cannot declare a non-default split")
    # Versionless historical reports retain the legacy destination.
    route = "legacy issue #1" if version is None or legacy(version) else series(version)
    print("Public destination:", route, "(release issue resolved or created after approval)", flush=True)
    if dry_run or show_payload or not yes:
        print("\n"+body,flush=True)
    else:
        print(f"{len(bodies)} sanitized GitHub comment(s); detailed evidence retained in the local validation report.",flush=True)
    if dry_run:
        return False
    if not yes and input("\nPublish this aggregate report publicly? [y/N] ").strip().lower() != "y":
        print("Publication declined. Local evidence retained.")
        return False
    receipt_path = report_path.with_name("publication_receipt.json")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
    import hashlib
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if receipt and receipt.get("body_sha256") != body_hash:
        raise ValueError("Existing publication receipt refers to different evidence")
    number = receipt.get("issue_number")
    if number is None:
        if receipt.get("comment_url"):
            if not re.fullmatch(re.escape(ISSUE_URL) + r"#issuecomment-\d+", receipt["comment_url"]):
                raise ValueError("Invalid legacy receipt")
            if version is not None and not legacy(version):
                raise ValueError("Legacy receipt cannot route a new release")
            number = ISSUE
        else:
            number = ISSUE if version is None else resolve_issue(version)
    elif type(number) is not int or number < 1:
        raise ValueError("Invalid issue receipt")
    if (version is None or legacy(version)) and number != ISSUE:
        raise ValueError("Legacy report receipt destination differs")
    if receipt.get("release_series", route) != route:
        raise ValueError("Receipt release series differs")
    issue_url = f"https://github.com/{REPOSITORY}/issues/{number}"
    urls=receipt.get("comment_urls", [receipt["comment_url"]] if receipt.get("comment_url") else [])
    if not isinstance(urls,list) or len(urls)>len(bodies) or any(not isinstance(url,str) or not re.fullmatch(re.escape(issue_url)+r"#issuecomment-\d+",url) for url in urls):
        raise ValueError("Invalid existing publication receipt")
    if receipt.get("complete"):
        if len(urls)!=len(bodies): raise ValueError("Incomplete publication receipt")
        print("Already published:", *urls, sep="\n")
        return True
    receipt.update(body_sha256=body_hash, issue_number=number, release_series=route)
    def save():
        tmp = receipt_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        tmp.replace(receipt_path)
    save()
    for payload in bodies[len(urls):]:
        posted=gh_post(f"repos/{REPOSITORY}/issues/{number}/comments", {"body":payload})
        url=posted["html_url"]
        if not re.fullmatch(re.escape(issue_url)+r"#issuecomment-\d+",url):
            raise ValueError("Unexpected GitHub comment URL")
        urls.append(url)
        receipt.update(comment_urls=urls, comment_url=urls[0], complete=False)
        save()
    state = {"PASSED": "success", "FAILED": "failure", "BLOCKED": "error", "CANCELLED": "error"}[report["state"]]
    ops=set(operations(report["profile"]))
    gh_post(f"repos/{REPOSITORY}/statuses/{report['commit']}",
            {"state": state, "context": "local/opensarship/" + report["profile"] + ("/" + report["split_version"] if report.get("split_version", "v1") != "v1" and ops.intersection({"split-data","geometry","angular","vqa"}) else "") + ("/enh-" + report["enhancement_version"] if ops.intersection({"vqa-unsplit","ground-plane","ground-plane-quality","directional-recovery","vtor","vtor-identity","vtor-graph"}) and "enhancement_version" in report else ""),
             "description": "Local validation " + report["state"].lower(),
             "target_url": receipt["comment_url"]})
    receipt["complete"] = True
    save()
    print("Published:", *urls, sep="\n", flush=True)
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, help="Default: latest local validation report")
    p.add_argument("--dry-run", action="store_true", help="Print exact public payload; no network call")
    p.add_argument("--yes", action="store_true", help="Explicitly authorize public publication without prompt")
    p.add_argument("--show-public-payload",action="store_true",help="Print sanitized GitHub tables even with --yes")
    args = p.parse_args()
    path = args.report
    if path is None:
        latest = json.loads((ROOT / "reports/validation/latest.json").read_text(encoding="utf-8"))
        path = ROOT / latest["report"]
    if not path.resolve().is_relative_to((ROOT / "reports/validation").resolve()):
        p.error("Report must reside under reports/validation")
    publish(path, yes=args.yes, dry_run=args.dry_run, show_payload=args.show_public_payload)


# Aggregate only: independent flags may overlap.
METRIC_KEYS |= {"identity_history_reinstated","identity_history_unresolved","identity_label_review_observations","orientation_reordered_bounds_candidates"} | {"orientation_independent_"+k for k in ("flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible","flag_heading_manual_disagreement","flag_motion_disagreement","flag_course_manual_disagreement","flag_temporal_disagreement","flag_geometry_unverified","flag_manual_unavailable","flag_heading_unavailable","flag_vessel_ineligible")}

if __name__ == "__main__":
    main()

