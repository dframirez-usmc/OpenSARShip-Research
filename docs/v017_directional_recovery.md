# v0.17.10 directional recovery and matched-product review (historical)

**Current policy:** see the [final v0.17 decision register](v0.17_scientific_decision_register.md). The v0.1.0 and v0.2.0 instructions below are historical; the final report version is v0.3.0, and the conditional candidate heading policy was restored with explicit researcher acceptance.

The v0.17.9 compact SLC algorithm is provisionally accepted; no crop or resampling changes. Multichannel radiometry is deferred.

Run `python tools/validate_release.py --profile directional-recovery --enhancement-version unsplit_v1 --publish --yes`. The optional Enhancements stage reuses verified unsplit and compact products. Reports: `reports/directional_recovery/v0.1.0/<fingerprint>/`. Review directional_observations.csv, directional_availability.csv/png, independent_geometry_gates.png, matched_frame_validation.csv/png, matched_length_diagnostics.png, measurement_quality.csv, manual_length_withheld.csv, heading_conflicts.csv, ais_message_disagreements.csv, location_donor_sample_paths.csv, and location_donor_*.png. The index contains exact relative native and compact paths for every rendered unconfirmed geographic association; missing same-polarization imagery is explicitly reported.

Manual endpoints independently establish a native pixel axis where registered and in frame. Local/corner thresholds 2°/6° are applied to direction candidates separately from positional residual; scale/shear, corner and local fit checks remain required. SLC geographic frame remains conditional. M is the primary axial evidence, H then C may support polarity, and strong moving C–M agreement with H conflict flags H rather than overwriting it. Uncorroborated M remains provisional. Native and ground vectors are distinct; angles are adjudicated in metric ground-plane space. Dynamic donor recovery uses only missing observed H/C from unique reciprocal same-take identity matches with overlapping scenes, distance <=100 m, SAR time difference <=30 s, donor AIS within 120 s of recipient SAR. No time filter for observed recipient H/C. No raw M or image bearings are copied, no geographic-only associations promoted, no recursive donor chains. Same AIS ID is not assumed independent or identical. Candidate labels are not yet automatically included in VQA; next integration must enforce per-image registration and donor split isolation.

Measurement quality omits only the manual SAR length VQA answer for the three explicitly reviewed records or a registered endpoint discrepancy >30 m AND >25% of manual length. The 11.71 m reviewed discrepancy is retained. Other fields, observations and canonical source remain unchanged. Unassessable discrepancies are not silently treated as errors. VQA output version 0.8.3 fingerprints this policy.

No empirical scale correction, no new split or imagery modification. Cross-product angular and length comparisons are corroboration diagnostics, not independent ground truth.

Additional outputs: directional_image_candidates.parquet stores image-level, frame-specific candidate values; direction_threshold_sensitivity.csv compares 1°/6°, 2°/2°, 2°/6°, and 5°/15° gates with and without position acceptance. diagnostic_sample_paths.csv indexes the manual-length discrepancy and heading-conflict overlay figures. Geographic donor figures fall back to differing polarization only if necessary and explicitly mark it. The direct CLI also supports --directional-recovery.

## v0.17.11 publication fix

The temporary report directory must have the same SHA-256 identity basename as the final directory; the v0.17.10 literal `product` stage failed final manifest verification after all analysis and rendering completed. The corrected transaction verifies the fingerprinted stage before renaming it and verifies the published directory again. Failed stages are cleaned up without publishing partial output. No cleanup or imagery rebuild is required; rerun the same validation command.

## v0.17.12 superseding policy

See [v0.17.12 scientific review](v0.17.12_scientific_review.md). Directional conflicts no longer automatically withhold valid frame-qualified H; conflicting C is held, with all raw values available for review. The reviewed multi-target observation is suppressed upstream (omissions v0.6.1). Reports are now under `reports/directional_recovery/v0.2.0/<fingerprint>/`. The unsplit lineage changes and imagery may rebuild; do not delete canonical data or create a new experimental split.

## v0.17.13–0.17.14 final reporting and closure

The current optional validation command remains:

```bash
python tools/validate_release.py --profile directional-recovery --enhancement-version unsplit_v1 --publish --yes
```

Reports: `reports/directional_recovery/v0.3.0/<fingerprint>/`. Read `zero_bearing_1kt.csv/png`, `native_ground_plane_endpoint_transfer.csv/png`, `ground_plane_image_eligibility.csv`, `ground_plane_image_eligibility_counts.csv`, `ais_message_navigation_population.csv`, `matched_measurement_quality.csv`, `matched_frame_status.csv`, `matched_manual_provenance_transitions.csv`, `candidate_withheld_measurements.csv`, `candidate_withheld_counts.csv`, `etl_observation_eligibility.csv`, `etl_image_eligibility.csv`, `data_taxonomy_inventory.csv`, and `temporal_vessel_candidate_links.csv` together with the existing diagnostic files. These outputs are evidence, not automatic production-label promotion.

On Windows the report generator uses extended paths for long fingerprinted directories; the ETL checkpoint readers must receive ordinary paths. v0.17.14 normalizes at that boundary and checks that the omission manifest belongs to the exact unsplit input. Do not relax relocation, integrity or manifest checks. No destructive cleanup is required for this correction. See the final validated run and deferred scope in the decision register.
