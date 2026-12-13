# Eligibility review (v0.13.5.post5)

Run with the existing verified v3 inputs and the Enhancements that produced them:

    python reports/generate_reports.py --split-version v4 --diagnostic eligibility

No MILP, source download, label modification or VQA generation. Both partitions and full verified upstream catalog are required. Local report path printed on completion:

    reports/eligibility_review/v0.1.0/<fingerprint>/

- classification_populations.csv: one row per source field and class, original vs completed full, retained and default selected image populations, TRAIN/TEST and provenance counts. Original means original standardized source classification, not raw provider strings or codes. Selected support is checked against the production VQA support routine.
- classification_observations.csv: original and completed labels/provenance, full/retained/selected support counts, dual fine singleton flags, partition, image selection.
- singleton_observations.csv: selected observations having at least one singleton class; filter dual_fine_singleton_selected for both fine types. The labels are withheld individually, never whole-observation omissions.
- omitted_observations_detail.csv: omission reasons, historical label and identity evidence, native Patch quality predicates.
- identity_conflicts.csv: all observations in conflicting accepted identity groups.
- angular_observations.csv: raw heading/course/manual availability, candidate image directions, status and partition. Unresolved population is the complement of flag_orientation_candidate, not a synonym for missing raw data.
- angular_availability_by_status.csv: joint availability by split, product and rejection status.
- crop_coordinate_detail.csv and crop_coordinate_summary.csv: signed x/y corner differences, absolute and swapped dimension checks, sorted-bounds and signed-origin center checks, grouped by dataset/product/representation/status and omitted image flag. A sorted-bounds translation candidate does not establish axes or handedness. Do not apply flips based on this report alone.
- summary.json and manifest.json: population accounting and output hashes.

The production VQA support policy counts completed labels across both selected partitions, not actual emitted answer support. Existing VQA classification_support.json separately reports emitted counts. The diagnostic does not recompute or change emitted answers. All detailed reports, including identifiers, are local and not published through GitHub. Share only appropriate aggregate summaries or deidentified excerpts. The destructive cleanup script recognizes this report family.

## Current v0.16 policy

See [directional curation and review](vqa_curation.md), which supersedes historical thresholds and identity omission descriptions above.
