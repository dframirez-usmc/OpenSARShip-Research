# Local analytical reports

Tracked entry point: `generate_reports.py`. Generated report-family directories are ignored and eligible for explicit cleanup. All methods live in `src/opensarship`; this interface never creates a split or edits scientific labels. See [architecture and review](../docs/architecture_review.md).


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
