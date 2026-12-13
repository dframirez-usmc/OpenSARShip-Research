# v0.16 directional curation and scientific review

New developmental baseline: preserve canonical source files and Phase 2–9; quarantine every identity-conflict observation and its images from research products, not from source or local forensic reports. Rebuild enhancements and create an independent split v6. Raw heading/course/annotation values are preserved. H/C/M decisions are independent. Manual alignment and reversal within 30° of H (or eligible C when H unavailable); >45° H–C difference with SOG >=2.5 knots withholds both. M remains unapproved when instruments conflict; hypothetical correction remains available for review. SOG <2.5 withholds C only; valid scalar SOG is retained. Time is diagnostic, not an exclusion. Existing geometry and crop gates remain; SLC not approved. Positional residual failures now preserve conditional angular diagnostics without relaxing acceptance. C corroboration <=15° regardless of speed; C used alone for M only when eligible.

## Review products

Population: heading_loss_breakdown.csv/png, heading_source_missingness.png, directional_availability.csv/png, directional_curation.csv, suspect_manual_axes.csv, heading_course_vs_manual.png, identity_conflict_details.csv, identity_conflict_groups.csv/png, identity_identifier_conflicts.png, dimension_agreement.csv/png, geometry_sensitivity.csv, geometry_position_vs_angle.png, geometry_rejection_reasons.png. The latter only compares fitted controls where angular diagnostics exist; no independent absolute truth. Angular plots use uniform 10° bins, including speed split at 2.5 knots; legacy aggregate bucket metrics retained. Eligibility and VQA tables have aggregate companion figures. VQA skip-reason/provenance heatmaps show actual emitted-product accounting. Review_Curation notebook loads exact report identity, no edits.

## Validation

Run enhancements-VQA with enhancement v2 first and inspect unsplit reports. Then run enhancements-VQA-split-VQA with v2, v6, --allow-new-split. Do not reuse v5 lock under changed omission policy. No destructive cleanup required if original v5 products are retained as historical developmental evidence. No golden promotion.

Source heading detail: heading_source_missingness.csv includes message type when recorded; course_manual_without_heading.csv enumerates exact C/M without H, valid_heading_loss_breakdown.png isolates valid source heading losses. Geometry_sensitivity_summary.csv counts residual failures that passed angular checks, not validated new labels. Scalar speed remains unchanged. VQA output version v0.7.0.

## v0.16.2 final curation review

H is retained during high-speed H/C disagreement; C is omitted beyond 45°. A single usable native M without reported H or usable C is retained as provisional_manual_uncorroborated (image crop checks still apply), never flipped without evidence. Identity history review accepts a single valid shared IMO with complete MMSIs, non-overlapping observed acquisition date ranges, consistent canonical identifiers and positive AIS lengths with spread not exceeding both 10 m and 10% symmetric difference. Other groups stay quarantined. These are conservative review heuristics, not external registry verification. Static donor rules still require independent takes and consensus. Raw identity grouping and split leakage constraints remain unchanged. Rebuild using enhancement v3, split v6 only after review. Geometry acceptance unchanged, no new training chips. SLC ground-preview PNGs in geometry_review/v0.4.0/<manifest identity>/ are display-aspect comparisons only.

## v0.16.4 — Course/manual conflict and dynamic validation

C must pass speed (>=2.5 kt), H/C (<=45°), and C/M (<=45°) checks. H-aligned M* takes precedence when available; otherwise compare C against the nearer original manual axis. A C rejected by this test does not reverse the native M when H is unavailable. The 30° M alignment gate remains unchanged, including for C-only references; no timestamp gate. H is never suppressed solely by C disagreement. Numeric donor rules remain unchanged while static_donor_review.csv, static_donor_summary.csv/png, and static_donor_sensitivity.csv/png quantify exact missing-field blockers and hypothetical one-take or double-tolerance recovery (not applied). Validation compares completion totals against verified current records, not historical enhancement counts. Rebuild using unsplit enhancement v4, then split v6 after review.

## v0.16.5 — Final donor review

See [current scientific policy](current_scientific_policy.md). One independent original donor take is now sufficient, preserving all identity, object, validity and numerical agreement rules. Single-take support is explicit in reconstruction and VQA review flags. Prior v0.16.4 data predict 515 additional numeric field recoveries, not 515 guaranteed VQA samples. Wider tolerances are not adopted. All directional and identity policies remain unchanged. Use v5 enhancement and new v7 split; v4/v6 remain verified history.
