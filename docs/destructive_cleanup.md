# Cleanup and omitted observations

## VTOR development

Start with the [retirement review](v0.19_vtor_consolidation.md#review-retirement-readiness). Follow [controlled cleanup](v0.19_vtor_consolidation.md#controlled-cleanup) only for the single rehearsed product. Preserve the reviewed products and validation history. The legacy cleanup scopes can remove comparator inputs, reports and frozen locks. Do not run them during migration.

## Historical behavior

The v0.13–v0.15 cleanup utility supported reports, downstream outputs, enhancement artifacts and optional pruning of inactive preparation runs. Its confirmation prompt does not establish scientific recoverability. The original reset and split-generation recipes are preserved in Git history.

### Historical omission policy

The historical `omitted_observations/v0.3.0/<fingerprint>` product stores observation_eligibility.parquet, image_eligibility.parquet, omitted_observations.csv, policy.json, summary.json and manifest.json. Counts use observations, not repeated chips. Class rarity no longer omits observations. All otherwise eligible vessels are retained. Singleton filtering occurs only for individual classification VQA targets; completed taxonomy values/provenance remain intact. See the VQA documentation for the support policy. Explicit non-vessel/ambiguous structure categories, native-patch failures and identity/canonical conflicts are quarantined. Identity conflict is only evidence for review, not proof of an incorrect AIS match. Direction disagreements remain task-specific; no unverified directed labels enter VQA. Patch_RGB is mothballed due to visualization borders/color scales; original files remain intact. Native Patch/Cal, grayscale and standalone JPEG remain subject to quality gates.

Phase 10 retains all observations and image records for full leakage graph, readiness and audit. Omitted observations cannot become TEST or contribute usable task/image samples. Connected components containing omitted observations remain TRAIN-only (conservative). The split lock binds the omissions manifest. Export v0.3.0 removes omitted observations, omitted/unusable images and rows with no usable image, and removes dual views whose members are excluded. The serialized TRAIN size may be smaller than the full audit assignment. TEST remains exactly 1,212 eligible observations if the solver is feasible. Existing full-corpus totals in validation represent audit rows; exported totals are reported separately. The orientation/geometry fit is still based on all original geographic controls and is reused from the upstream Enhancement for subsequent geometry reports. No new split-dependent fitting.
