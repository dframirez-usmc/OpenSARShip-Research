# Verification and local acceptance

## Current VTOR workflow

From the repository root, run `python tools/validate_release.py` to prepare or verify the existing golden dataset, construct the snapshot and independently check the source again. Use `python tools/validate_release.py --repeat` for the same checks plus a fresh temporary reconstruction. See the [runbook](v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset) for commands and the [preparation guide](preparation_workflow.md) for missing source files.

1. Open `reports/validation/<run-id>/validation_report.json`. Check `profile`, `commit`, `commit_verified`, `enhancement_version` and `state`. The default input is `unsplit_v1`. A completed successful run has four passing steps, including `vtor-rebuild-evidence`.
2. Check `metrics` in the last step. Verify source and scientific reference status and reconcile the complete roster with the processing cohort. An omitted target remains in the source roster.
3. Inspect `local.relations` and the component digests. Open the [retained snapshot](v0.19_vtor_consolidation.md#read-a-snapshot) using `local.rebuild_snapshot`. If `--repeat` ran, check the reproduction metrics and `local.independent_rebuild.imagery_crosswalk`.
4. Use the Markdown report for timings and the corresponding step log for failures. Confirm the tested commit and input before using a report. Never infer success from the latest pointer alone.

## Interpreting the checks

| Check | What it establishes |
| --- | --- |
| Software | `pip check`, pytest with JUnit output and compilation. CI covers Windows, macOS and Linux. |
| Canonical source | Exact approved inventory, file hashes, scientific accounting and preparation lineage. The default rebuild rejects a reference under review. |
| Coverage | The full roster includes 15,697 observations and 119,485 images from 119,660 files. Processing counts depend on the omission policy. |
| Snapshot | The [seven layers](vtor_schema.md) and the separate measurement component are verified against their manifests and parent relationships. |
| Repeat | Independent ETL, measurements, imagery and ordered relation values agree under the current software and environment. The two manifest hashes may differ. |
| Release | [Downstream checks](v0.19_vtor_consolidation.md#downstream-release-checks) against the verified snapshot. Inspect `local.release` to distinguish lock-only coverage from complete export checks. |

## Limits and downstream checks

A repeat pass does not establish label accuracy, cross-platform equivalence, adjudicated identities or frozen benchmark membership. Current candidate recovery stays separate from [production label policy](current_scientific_policy.md). The earlier v0.16 VQA and v0.17 geometry validations concern different products.

Run `python tools/validate_release.py --release --repeat` to include both checks. If no frozen split exists, only unsplit results are available. Use `--profile integrity` for read-only checks of an existing preparation. Use [benchmark validation](research_benchmarks.md) separately to check the frozen lock, membership, support and leakage. Use [VQA validation](visual_question_answering.md) to inspect sample and skip accounting. The [development strategy](development_strategy.md) explains when archive access, split authorization or publication applies.

A changed environment or relocated checkout can invalidate prepared checkpoints. Investigate discrepancies against the [approved references](reference_snapshot.md). Never regenerate a reference to hide a failed check. Follow [CONTRIBUTING](../CONTRIBUTING.md) and the [release gate](dataset_publication.md) before any promotion or distribution.

## Final v0.17 validation baseline

The [successful v0.17.14 directional-recovery run](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425) passed pip-check, 446 tests, compilation and full report evidence. See [decision register](v0.17_scientific_decision_register.md) for exact run/commit, counts and scope. Use the same directional-recovery profile to reproduce review artifacts; no new split or production VQA run is required for geometry closure. A successful report validates integrity and execution, not independent ground truth or model prediction accuracy. Source-code comments participate in the report identity hash; a documentation/comment-only change may require regenerating recovery reports without changing scientific algorithms.
