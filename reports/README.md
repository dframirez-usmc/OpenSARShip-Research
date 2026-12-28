# Local analytical reports

Tracked entry point: `generate_reports.py`. Generated report-family directories are ignored and eligible for explicit cleanup. All methods live in `src/opensarship`; this interface never creates a split or edits scientific labels. See [architecture and review](../docs/architecture_review.md).


## VTOR validation reports

Run `python tools/validate_release.py` from the root for the complete enhanced pipeline and independent benchmark audit. Use `--mode canonical` to verify only the canonical VTOR model. Inspect `reports/validation/<run-id>/validation_report.json`, `validation_report.md`, `dataset-pipeline.json` and, for complete enhanced mode, the benchmark audit report directory. The standalone command reuses exact products:

```bash
python scripts/audit_benchmark.py --receipt "reports/validation/<run-id>/dataset-pipeline.json"
```

Standalone reports are stored under `reports/benchmark_audit/<run-id>/`. Review `audit_summary.json`, `class_group_diagnostic.json`, `reproducibility_receipt.json`, statistics/provenance/skip tables and SVG/PNG figures. See the [audit guide](../docs/v0.20.2_benchmark_audit.md) and [validated scientific baseline](../docs/v0.20.3_scientific_baseline.md). The older `--profile vtor-rebuild --release --repeat` is a distinct snapshot diagnostic. Keep detailed reports private; neither local workflow invokes the historical analytical report generator below.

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


## OSSDD analytical review (v0.21.8)

Run `reports/review_ossdd.py --component ... --geometry ... --association ...
--metadata ...` using exact verified parent directories, or the
`ossdd-review` validation profile. Output under `reports/ossdd/<identity>/`
includes coverage/geometry/agreement/prefix CSVs, nine typed Parquet
relations, summary, manifest, Markdown and native diagnostic PNG overlays.
The report is local, not a new benchmark, and never modifies canonical data.
See [OSSDD review methodology](../docs/ossdd_integration.md#v0218-quantitative-review).


## OSSDD mask concordance and review-only VQA inventory (v0.21.9)

Use `python reports/review_ossdd_candidates.py --review reports/ossdd/<identity>`
or local validation profile `ossdd-candidates`. Five typed Parquet tables,
summary JSON and Markdown in `reports/ossdd_candidates/<identity>/` describe
mask components, RBB overlap, eligibility and native-pixel proposals.
No independent hull measurement or benchmark labels are established.

### OSSDD final diagnostics (v0.21.10)

Run `python reports/finalize_ossdd.py --candidates reports/ossdd_candidates/<identity>`
or local-only profile `ossdd-final`. It replays candidate evidence, evaluates
fixed native annotation-mask offsets, retains RBB context and signed centers,
and prepares an offline CDSE exact-name scene plan. Four typed Parquet
relations, two CSVs, JSON and Markdown are hashed in
`reports/ossdd_final/<identity>/`. No annotation, dataset, VQA or split changes.
