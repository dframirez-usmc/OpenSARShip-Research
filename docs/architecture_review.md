# v0.13.7 — Dataset curation and reporting boundaries

This document records the v0.13.7 design. For current commands and artifact versions see [VTOR reconstruction](v0.19_vtor_consolidation.md), [VQA](visual_question_answering.md) and [analytical reports](../reports/README.md). The original split and publication examples below belong to that earlier experiment.

## Responsibilities

- scripts/setup_dataset.py: source integrity, filesystem harmonization and structural ETL.
- scripts/build_enhancements.py: source taxonomy and same-vessel recovery, orientation and crop correspondence, label and image omissions.
- scripts/experimental_split.py: membership assignment, leakage checks and serialization only.
- scripts/create_vqa_samples.py: consume effective targets, omit flagged/null labels and render question-answer records.
- reports/generate_reports.py: human inspection, analytical tables and figures. No membership optimization or annotation mutation. Shared implementation in src/opensarship.
- tools: development validation and aggregate publication. notebooks: interactive workflows.

Generated reports are under explicitly allowlisted, ignored report-family directories. The tracked reports entry point and README are not cleanup targets.

## Label-level identity omission

Identity conflict means multiple accepted MMSI or IMO values in the connected identity group. This is different from same-source type disagreement across acquisitions, cross-source AIS/MT crosswalk disagreement, and class rarity. It is not proof all observations are incorrectly matched. Keep otherwise usable imagery and original metadata. Omission Enhancement v0.4.0 stores label_omissions_json with per-field effective_value null, provenance omitted_identity_conflict and review_required true. It omits AIS/MT classification, associated static/dynamic attributes, derived aspect ratios and AIS-dependent directional answers, including corrected manual heading. Independent manual SAR length remains eligible. Original manual coordinates/heading remain auditable. Canonical-component conflicts, known non-vessel/ambiguous objects and native patch quality exclusions remain observation-level gates. VQA v0.6.0 consumes the null ledger and does not fall back to original identity-dependent values. Split task eligibility excludes affected labels without removing the images. Effective nulls are separate from immutable original/completed evidence. Group leakage protection and TEST identity requirements remain intact.

## Directional adjudication

Independent tri-state review flags for heading/manual, motion and time disagreement; true means conflict, false means assessed without conflict, null means unavailable/not assessed. Primary status order: manual availability, raw heading availability, H/M disagreement (only if transformed heading exists), motion conflict, temporal availability/conflict, geographic geometry qualification, vessel eligibility. Counts may shift between primary reasons without changing the underlying measurements. Independent flag counts overlap. Geometry must be calculated before comparing angles, even though its status is reported later. Motion disagreement at speed >=5 knots means geographic H/C circular difference >45 degrees or navigation state anchored/moored/aground. It is a review heuristic, not proof AIS is wrong. Time threshold remains 120 seconds for the first validation; evaluate 30/60/120/180/300/600/1200/1800/3600 seconds in the report before changing it. Directly aligned manual candidates remain unchanged, reversed candidates use (M+180) mod 360; the corrected value is materialized, with original evidence preserved. VQA uses provisional heading/manual flags; course is independently assessed for geometry, time and motion conflict, without requiring manual agreement. These are not independently verified angular labels.

## Crop-coordinate registration

Default hypothesis: XML corner coordinates are unordered bounds; source x increases right, y down, chip axes unchanged. Compute absolute extents, require existing shape correspondence, subtract min(x0,x1), min(y0,y1), check local center within raster. Record signed deltas, reordered flag, origin and center offsets. Do not rotate/flip physical images. This repairs the reversed-bound assumption without claiming to verify handedness. Standalone JPEG and shape-unverified chips remain outside this candidate policy. VQA uses the serialized per-image crop status in addition to shape requirements. Source-frame geographic fit still needed for geographic bearings: local pixel-to-EN Jacobian, not inferred from crop bounds. Official Sentinel-1 annotation geolocation grids contain line/pixel/lat/lon; inspect retained acquisition XML or fetch the matching original annotation if needed, then verify correspondence to the exact source raster. No new external source download or SLC approval in this change.

## Local verification (preserve historical v3)

    git pull --ff-only
    python tools/validate_release.py --profile unit-tests --publish
    python tools/validate_release.py --profile enhancements --publish
    python reports/generate_reports.py --diagnostic population

The first report does not need a split; outputs reports/population_review/v0.1.0/<fingerprint>/:
- summary.json, angular_availability.csv, orientation_observations.csv
- classification_group_summary.csv, classification_group_disagreements.csv, classification_cross_source.csv
- identity_review.csv, identity_label_omissions.csv
- native_patch_failures.csv with recorded and live SHA-256 comparisons
- dimension_quality_review.json: pre-split, review-only dimension ratios and flags (formerly VQA output)
- crop_registration_detail.csv, crop_registration_summary.csv, crop_registration_samples.csv, crop_registration_samples_*.png
- temporal_review.csv, temporal_window_sensitivity.csv, heading_manual_review.csv, motion_review.csv
- ais_sar_time_offsets.png, temporal_window_sensitivity.png, heading_manual_disagreement.png, heading_error_vs_time.png, motion_disagreement.png, crop_registration.png.

Inspect source center versus midpoint, known asymmetric bow/stern features, arrow agreement and endpoints. Successful bounds matching is not proof of axes. No source images are resampled or modified. The 120-second gate is deliberately unchanged. No destructive cleanup required.

Once accepted, generate a separately named v4 split: python tools/validate_release.py --profile split-data --split-version v4 --allow-new-split --publish. Changed omission manifest and export version mean old v3 lock is not automatically reusable under current strict policy. Existing v3 artifacts remain untouched. This fresh solve can change TEST membership; no claim of equivalence. Then python tools/validate_release.py --profile vqa --split-version v4 --publish. New exports v0.4.0, VQA v0.6.0. Do not compare v3/v4 test metrics as if membership were identical. A future explicit re-export of the old membership under changed policy would require a checked migration of the lock.

Split-linked reports:

    python reports/generate_reports.py --diagnostic eligibility --split-version v4
    python reports/generate_reports.py --diagnostic geometry --split-version v4
    python reports/generate_reports.py --diagnostic angular --split-version v4
    python reports/generate_reports.py --diagnostic review --split-version v4 --per-stratum 2

Reports are local-only; validation publisher exposes approved aggregate counts.

VQA coverage, singleton image accounting and tonnage answer availability remain in the VQA product because they describe the actual emitted dataset, not a second upstream quality scan. General dimension review now lives in the pre-split population report.
