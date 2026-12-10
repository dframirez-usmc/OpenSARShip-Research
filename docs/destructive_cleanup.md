# Debug cleanup and omitted observations (v0.13.5.post3)

Stop all pipeline runs and close notebooks before cleanup. No source images, archives, Git files or active preparation checkpoints/audit are deleted. The active preparation pointer is a dependency, not a disposable report. The script refuses active/incomplete operations, tracked files, symlinks and reparse points, and only operates on allowlisted local paths.

    python scripts/destructive_cleanup.py --scope enhancements --prune-prepared
    python scripts/destructive_cleanup.py --scope enhancements --prune-prepared --apply

The first command previews every file and directory, with counts and logical file sizes. The active preparation audit is normally nested under run-*/final_audit; its entire parent run is preserved. The file inventory is checked again after confirmation. The second previews again and requires typing DELETE. Deletion is permanent. Scope reports removes validation, geometry_review and angular_analysis report families; downstream (default) also removes serialized split/VQA products and all Phase 10/11 versions (including locks); enhancements additionally deletes all supplementary metadata. Optional --prune-prepared deletes inactive current-layout prepared runs/audits only; the active Phase 2–9 and matching preparation audit remain. Unknown folders and archived/recovered datasets are deliberately not touched. No automatic cleanup runs on git pull or build. Reports in the active prepared checkpoint tree are retained because the preparation lineage must survive.

After cleanup:

    python tools/validate_release.py --profile unit-tests --publish
    python tools/validate_release.py --profile enhancements --publish
    python tools/validate_release.py --profile split-data --split-version v4 --allow-new-split --publish
    python reports/generate_reports.py --diagnostic review --split-version v4 --review-mode reversed
    python reports/generate_reports.py --diagnostic review --split-version v4 --review-mode quarantine
    python tools/validate_release.py --profile vqa --split-version v4 --publish

New fourth Enhancement, omitted_observations/v0.3.0/<fingerprint>, stores observation_eligibility.parquet, image_eligibility.parquet, omitted_observations.csv, policy.json, summary.json and manifest.json. Counts use observations, not repeated chips. Class rarity no longer omits observations. All otherwise eligible vessels are retained. Singleton filtering occurs only for individual classification VQA targets; completed taxonomy values/provenance remain intact. See the VQA documentation for the support policy. Explicit non-vessel/ambiguous structure categories, native-patch failures and identity/canonical conflicts are quarantined. Identity conflict is only evidence for review, not proof of an incorrect AIS match. Direction disagreements remain task-specific; no unverified directed labels enter VQA. Patch_RGB is mothballed due to visualization borders/color scales; original files remain intact. Native Patch/Cal, grayscale and standalone JPEG remain subject to quality gates.

Phase 10 retains all observations and image records for full leakage graph, readiness and audit. Omitted observations cannot become TEST or contribute usable task/image samples. Connected components containing omitted observations remain TRAIN-only (conservative). The split lock binds the omissions manifest; a fresh solve is required. Export v0.3.0 removes omitted observations, omitted/unusable images and rows with no usable image, and removes dual views whose members are excluded. The serialized TRAIN size may be smaller than the full audit assignment. TEST remains exactly 1,212 eligible observations if the solver is feasible. Existing full-corpus totals in validation represent audit rows; exported totals are reported separately. The orientation/geometry fit is still based on all original geographic controls and is reused from the upstream Enhancement for subsequent geometry reports. No new split-dependent fitting.


## v0.15 fresh developmental baseline

Downstream scope now also targets outputs/experimental_split, outputs/vqa and enhancements/vqa_inputs. Enhancements scope additionally removes supplementary metadata. Preserve downloads, dataset, active preparation and tracked reference fixtures. The script retains its explicit preview and DELETE confirmation. Save any developmental outputs or local evidence of interest before applying; deletion includes local validation reports, not GitHub comments.

    python scripts/destructive_cleanup.py --scope enhancements
    python scripts/destructive_cleanup.py --scope enhancements --apply
    python tools/validate_release.py --profile full --enhancement-version v1 --split-version v5 --allow-new-split --publish --yes
