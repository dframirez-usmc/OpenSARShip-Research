"""Local report interpretation guides, captured in immutable report manifests."""
import json
from pathlib import Path

GUIDES={
"vqa":"""Review emitted VQA data, not input image eligibility alone.
- **sample_coverage.png**: compare created versus skipped image/question pairs for each source field and partition. A large skipped population identifies availability or eligibility limits, not necessarily incorrect labels.
- **field_coverage.csv**: counts read back from the released-format Parquet and verified against the generator coverage; compare fields and partitions using their actual denominators.
- **answer_provenance.csv**: inspect observed, recovered, translated and provisional answer provenance. Candidate directional answers are not independent ground truth.
- **skip_reasons.csv**: use the generator accounting to identify missing labels, singleton suppression and direction eligibility limits.
- **summary.json**: verified product identity, counts and input mode. No sample generation, policy change or split creation occurs.""",
"population":"""Review the entire enhancement population, before any experimental split.
- **ais_sar_time_offsets.png**: inspect concentration and long tails relative to the former 120-second and illustrative 600-second thresholds (neither excludes labels). Missing times and overflow counts are not silently included.
- **temporal_window_sensitivity.png**: assess how the otherwise-qualified directional population changes as the timing threshold changes. More available labels do not prove greater correctness.
- **heading_manual_disagreement.png**: inspect near-alignment and approximately 180-degree clusters. The latter may indicate reversed manual endpoints or a convention mismatch.
- **heading_error_vs_time.png**: inspect whether disagreement increases with temporal offset; axial error removes bow/stern ambiguity. This is not a causal test.
- **motion_disagreement.png**: inspect low-speed course instability (2.5 knots) and large heading/course differences; course is motion, not bow orientation.
- **crop_registration.png** and **crop_registration_samples_*.png**: compare candidate sorted-bounds offsets and crop statuses. In sample figures compare the midpoint (+) with the projected XML center (x), vessel extent, and whether endpoints are inside the raster. A plausible overlay is not proven registration.
- **dimension_quality_review.json** and CSVs: inspect extreme or disagreeing dimensions, classification disagreements, identity-dependent label omissions, and image failures. Do not treat review flags as automatic exclusions or independent truth.""",
"review":"""Visual checks of candidate geographic-to-raster conventions. Open **review_index.csv** for the sample number, source, page, candidate geometry and crop status. **strata_coverage.csv** gives the population and sampled/rendered counts.
- **geometry_review_*.png**: compare each original raster and candidate-vector overlay. Inspect axis orientation, bow/stern ambiguity, center offsets, and scale. Pay special attention to unverified overlays and mismatch between vessel extent and the projected directions.
- **slc_ground_preview_*.png**, when requested: compare native pixel view with nominal ground-range sampling hypothesis; this is not a verified orthorectification.
- **render_failures.json**: inspect failed decodes or unsupported layouts.
Sampling is stratified for diversity, not proportional to population. Do not promote candidates to verified labels from visual plausibility alone.""",
"angular":"""Review angular relationships on the selected partition.
- **angular_relationships.png**: compare distributions of circular/axial errors and normalized relative bearings. A 180-degree mode can represent a bow/stern ambiguity; inspect sample counts and missing angles.
- **course_heading_by_speed.png**: percentages are normalized within speed bins, not across the entire corpus. Inspect whether low-speed bins exhibit greater heading/course disagreement.
- **angular_buckets.csv** contains grouped counts, denominators and missingness; **observation_angles.parquet** contains local observation-level evidence.
The angles are candidate transformations. Neither agreement nor a narrow distribution proves independent ground truth.""",
"geometry":"""Review the geographic-to-image candidate geometry and its availability across partitions.
- **scene_diagnostics.json**: inspect scene-specific controls and fitted models, including unresolved scenes.
- **geometry_candidates.parquet**: inspect candidate north/heading/course availability, status and compatible-image counts.
- **summary.json**: compare partition population and status counts; any candidate-only status is not acceptance of directional VQA labels.
No independent ground-control calibration is claimed.""",
"eligibility":"""Review the full source population versus retained partitions and VQA candidates.
- **classification_populations.csv**, **classification_observations.csv**, **singleton_observations.csv**: compare full/retained/selected class support and identify singleton suppression.
- **omitted_observations_detail.csv**, **identity_conflicts.csv**: inspect source annotation and observation/image exclusion reasons; unresolved identity conflicts exclude the observation and its images; plausible historical registrations are retained provisionally.
- **angular_availability_by_status.csv**, **angular_observations.csv**: examine missing and candidate directional labels.
- **crop_coordinate_summary.csv**, **crop_coordinate_detail.csv**: inspect candidate translations, ordered bounds, and unresolved crop geometry.
Counts refer to different populations; do not compare them as if all denominators were identical."""
}

def write_report_guide(stage,kind,identity):
    text="# OpenSARShip analytical report — "+kind+"\n\n"+GUIDES[kind]+("\n\n## v0.16 diagnostics\nInspect directional availability, heading source missingness and loss reasons, H–C versus H–M axial disagreement, identity group counts, dimensional agreement and conditional geometry residuals. CSVs retain exact counts and local observation evidence; plots may show top 30 groups. Time is diagnostic only. Quarantined imagery stays out of research outputs. Inspect identity_chronology.csv/png for observed MMSI dates and reasons; motion_threshold_sensitivity.csv/png compares 15/30/45-degree course thresholds. The geometry summary remains conditional. Review static_donor_summary.csv/png and static_donor_sensitivity.csv/png for current blockers and active single-take gains relative to the legacy two-take rule and hypothetical double-tolerance gains. static_donor_review.csv contains exact missing-field donor evidence; course_manual_conflicts.csv/png identifies the new C omission population." if kind=="population" else "\n\nEach CSV has a companion aggregate figure where applicable. Inspect exact CSV denominators; top-30 figures are not complete class inventories." if kind in ("eligibility","vqa") else "")
    text+="\n\n## Run identity and configuration\n\nThe following identity is recorded in manifest.json; hashes identify the exact input products and generation code.\n\n```json\n"+json.dumps(identity,indent=2,sort_keys=True)+"\n```\n\n"
    text+="## Files produced\n\n"+"\n".join("- "+p.name for p in sorted(Path(stage).iterdir()) if p.is_file())+"\n\nReview summary.json first. These local files can contain observation-level records and must not be posted to public issues.\n"
    (Path(stage)/"README.md").write_text(text,encoding="utf-8")
