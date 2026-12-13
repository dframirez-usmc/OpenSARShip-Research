# v0.16 directional curation and scientific review

New developmental baseline: preserve canonical source files and Phase 2–9; quarantine every identity-conflict observation and its images from research products, not from source or local forensic reports. Rebuild enhancements and create an independent split v6. Raw heading/course/annotation values are preserved. H/C/M decisions are independent. Manual alignment and reversal within 30° of H (or eligible C when H unavailable); >45° H–C difference with SOG >=2.5 knots withholds both. M remains unapproved when instruments conflict; hypothetical correction remains available for review. SOG <2.5 withholds C only; valid scalar SOG is retained. Time is diagnostic, not an exclusion. Existing geometry and crop gates remain; SLC not approved. Positional residual failures now preserve conditional angular diagnostics without relaxing acceptance. C corroboration <=15° regardless of speed; C used alone for M only when eligible.

## Review products

Population: heading_loss_breakdown.csv/png, heading_source_missingness.png, directional_availability.csv/png, directional_curation.csv, suspect_manual_axes.csv, heading_course_vs_manual.png, identity_conflict_details.csv, identity_conflict_groups.csv/png, identity_identifier_conflicts.png, dimension_agreement.csv/png, geometry_sensitivity.csv, geometry_position_vs_angle.png, geometry_rejection_reasons.png. The latter only compares fitted controls where angular diagnostics exist; no independent absolute truth. Angular plots use uniform 10° bins, including speed split at 2.5 knots; legacy aggregate bucket metrics retained. Eligibility and VQA tables have aggregate companion figures. VQA skip-reason/provenance heatmaps show actual emitted-product accounting. Review_Curation notebook loads exact report identity, no edits.

## Validation

Run enhancements-VQA with enhancement v2 first and inspect unsplit reports. Then run enhancements-VQA-split-VQA with v2, v6, --allow-new-split. Do not reuse v5 lock under changed omission policy. No destructive cleanup required if original v5 products are retained as historical developmental evidence. No golden promotion.

Source heading detail: heading_source_missingness.csv includes message type when recorded; course_manual_without_heading.csv enumerates exact C/M without H, valid_heading_loss_breakdown.png isolates valid source heading losses. Geometry_sensitivity_summary.csv counts residual failures that passed angular checks, not validated new labels. Scalar speed remains unchanged. VQA output version v0.7.0.
