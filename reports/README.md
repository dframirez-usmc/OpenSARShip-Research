# Local analytical reports

Tracked entry point: `generate_reports.py`. Generated report-family directories are ignored and eligible for explicit cleanup. All methods live in `src/opensarship`; this interface never creates a split or edits scientific labels. See [architecture and review](../docs/architecture_review.md).


## VTOR validation reports

Run `python tools/validate_release.py` from the root to create a local receipt under `reports/validation/<run-id>/`. The [rebuild guide](../docs/v0.19_vtor_consolidation.md#interpret-the-receipt) explains the JSON and Markdown results. Add `--repeat` to that command for an independent reconstruction. Neither command runs this directory's analytical report generator.

The optional `--release` checks add `local.release` to the same evidence step. Check the number of frozen locks and exports before claiming split coverage. `--repeat` adds independent reconstruction results. Worker settings, peak process memory when available and loop throughput remain local.

The standalone `vtor`, `vtor-identity`, `vtor-graph` and `vtor-vessel` diagnostics below use their original v0.18 product selection. To inspect the current snapshot directly, [open it by receipt](../docs/v0.19_vtor_consolidation.md#read-a-snapshot). The historical version numbers below are examples. Select inputs that exist locally.

## Run every analytical report family

From the repository root, after successful enhancement and split generation:

```bash
python reports/generate_reports.py --diagnostic all --split-version v5 --per-stratum 2 --slc-ground-preview
```

This runs population, eligibility, geometry, TRAIN angular analysis and TRAIN visual review, resolving the existing split once and sharing verified geometry. No split is solved and no scientific data are modified. Each report prints its native absolute directory and includes its local interpretation README. The runner stops on the first failure; earlier verified report products remain available.

For final offline inspection of both partitions, explicitly use:

```bash
python reports/generate_reports.py --diagnostic all --split-version v5 --split both --per-stratum 2 --slc-ground-preview
```

This generates seven reports: population, eligibility, geometry, separate TRAIN and TEST angular reports, and separate TRAIN and TEST visual reviews. Default TRAIN-only partition-specific reports avoid examining TEST while adjusting scientific policy. Full-population reports still include the entire corpus or split where appropriate. The --per-stratum, --per-page, --seed, --grid-m, --review-mode, --candidates-only and --slc-ground-preview flags apply to visual review only. --input-dir can select an exact existing split instead of --split-version. --geometry-dir is not accepted in all mode because geometry is built or verified once from the selected split. Existing matching content-addressed reports are reused.


## Unsplit enhancements and existing VQA products (v0.15.4)

```bash
python reports/generate_reports.py --diagnostic all --enhancement-version v1 --per-stratum 2 --slc-ground-preview
python reports/generate_reports.py --diagnostic all --enhancement-version v1 --include-vqa --per-stratum 2 --slc-ground-preview
python reports/generate_reports.py --diagnostic vqa --enhancement-version v1
python reports/generate_reports.py --diagnostic all --split-version v5 --include-vqa --per-stratum 2 --slc-ground-preview
```

Enhancement mode builds/verifies only an intermediate unsplit input, not Phase 10, and uses the existing verified pre-split geometry fit. Population, eligibility, geometry, angular and visual reports refer to the unsplit population. No TRAIN/TEST assignment exists. The optional VQA report audits an existing matching product (all.parquet or train/test parquet) against its manifest and coverage. It does not create samples. If multiple matching VQA products exist, select the exact directory with --vqa-dir; if none exists, generate VQA separately first. A VQA-only report can also be run with --diagnostic vqa --vqa-dir PATH without resolving a current enhancement/split. --include-vqa is explicit so enhancement-only runs do not depend on VQA output. Reports are disposable local analytical products, including reports/vqa_review.

## v0.16 scientific curation

See [curation review](../docs/vqa_curation.md) and notebooks/Review_Curation.ipynb. Use `--diagnostic all --enhancement-version v2 --include-vqa` after the unsplit validation; use split v6 after independent splitting.

Geometry review v0.4.0: `--per-page 2` (default, maximum) gives four image panels, two observations with original/overlay plus text. `slc_ground_preview_*.png` in the same report directory compare native and approximate ground aspect; `review_index.csv` identifies each preview page. They are not resampled training chips. Population review includes identity_chronology.csv/png and motion_threshold_sensitivity.csv/png.

## v0.16.4 review

Use enhancement v4. Review `course_manual_conflicts.csv/png`, `static_donor_summary.csv/png`, `static_donor_sensitivity.csv/png`, and the detailed `static_donor_review.csv` in the population review. The donor sensitivity alternatives are read-only and not active recovery policies.

## v0.16.5

Use enhancement v5 (and new split v7 after review). `static_donor_sensitivity.csv/png` now reports active one-take gains relative to the legacy two-take rule, plus hypothetical further gains from doubled tolerance; the latter is not applied. See [current scientific policy](../docs/current_scientific_policy.md).

### VTOR graph (v0.18.2)

    python reports/generate_reports.py --diagnostic vtor-graph --enhancement-version unsplit_v1

See [graph design and review](../docs/vtor_graph.md). No split or VQA generation.

### VTOR vessel evidence (v0.18.3)

    python reports/generate_reports.py --diagnostic vtor-vessel --enhancement-version unsplit_v1

This local diagnostic reads verified VTOR parents. For the three review priorities, denominators and validation profile, see the [vessel-centered review procedure](../docs/vtor_vessel.md).
