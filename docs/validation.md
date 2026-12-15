# Verification and local acceptance

**Current operating checklist.** The historical canonical reference is approved; v0.11.1 establishes the new width reference once through the verified migration. Routine maintenance does not regenerate an existing reference. See [reference snapshot](reference_snapshot.md) for reference identity and [preparation](preparation_workflow.md) for reset/recovery.

| Check | Procedure and expected outcome |
| --- | --- |
| Environment | `python -m pip check`; `python -m pytest -q`. CI is configured for Windows/macOS/Linux. Local unit tests do not establish full-corpus behavior or native RAR compatibility. |
| Physical corpus | `python scripts/setup_dataset.py --offline` when all three ZIPs are present. Three pinned hashes, 119,660 verified canonical files, no missing/changed entries. Extras in a verified tree are refused without deletion. |
| Scientific ETL | All eight readiness checks pass; compare counts and four portable fingerprint blocks with the approved reference. Inspect `scientific_validation.json`, `initial_dataset_validation.json`, `final_dataset_validation.json`, `xml_width_migration.json` and final audit. |
| Reuse | Run setup again: verify archive/source bytes, reuse compatible verified checkpoints. No re-extraction or rename needed. |
| Taxonomy | `python scripts/build_enhancements.py --offline`. Review summary, raw numeric distribution, crosswalk, completion, group index and review files. Verify 15,697 observation records, 87 products and 119,485 image associations. Repeat output must be identical. Full-corpus v0.10 generation and report consistency were confirmed (15,115 available AIS, 15,160 available MT). Do not interpret these as ground-truth accuracy. |
| Observation reconstruction | `python scripts/build_enhancements.py --offline` after taxonomy. Verify 15,697 observations, 119,485 images, 87 products, 57 data-takes, 12,731 canonical and 8,734 vessel groups; inspect `summary.json`, `completion_audit.json`, and `rough_ais_review.json`. Verify no split changes and distinguish original from recovered measurements. Full-corpus v0.11.0 reconstruction report validation succeeded; v0.11.1 was accepted; the v0.12.0 layout and regenerated products require local acceptance. |
| Benchmark | `python scripts/experimental_split.py`. Verify target count (1,212 TEST, 14,485 TRAIN for the current corpus), required group/content overlap zero, eligible TEST membership, solver status/gap, and class support. Compare static split lock and membership hash on repeat. See [benchmark methods](research_benchmarks.md). |
| EDA / exports | Open `notebooks/Exploratory_Data_Analysis.ipynb`; verify figure manifest, readiness, expected layouts and no raw-image failures. Inspect optional Parquet schemas and IDs against authoritative typed checkpoints. |

## Distinguish test scope

The software regression suite checks synthetic examples, typed checkpoint round-trip, exact hash/lineage validation, structural repairs, preparation rollback, extra-file preservation, mapping and completion policies, and split constraints. It is not model performance evaluation. The supplied v0.8 execution verified all canonical scientific fingerprints and reused the ETL on the second run. New label/enrichment products require their own acceptance and versioned reference; source fingerprint agreement alone does not validate new annotations.

Portable reference fingerprints intentionally exclude volatile paths/timestamps from scientific comparison. Serialized checkpoint bytes and execution paths can vary. Current checkpoint receipts include local paths and dependency identities: after relocation or scientific changes, rebuild rather than reuse incompatible outputs. If a reference discrepancy occurs, inspect source/code/versions and exact affected records. Never alter the approved baseline to silence warnings. Use `warn`/`off` only for explicitly labeled exploratory diagnostics, not canonical acceptance.

Before clearing work products preserve the split lock and exact memberships, taxonomy outputs, repair/rename provenance and approved references. A fixed seed alone is not sufficient to reproduce an interrupted or differently optimized solver run. Publication additionally requires the [rights/release gate](dataset_publication.md).


## v0.15 comprehensive workflow

See [development strategy](development_strategy.md) for full validation and [VQA](visual_question_answering.md) for unsplit versus partitioned VQA. Every validation profile includes software checks. A complete successful run is evidence for review, not automatic golden acceptance. Reference fixtures live under `tests/reference_snapshots/`.

The local evidence contract is implemented by the Python validation and publication tools. See [CONTRIBUTING.md](../CONTRIBUTING.md) for the development and release acceptance protocol.

## Current v0.16.5 acceptance

The verified v0.16.4 unsplit v4 and split v6 reports are documented in [current scientific policy](current_scientific_policy.md). Earlier fixed counts above refer to canonical or full assigned source populations, not effective exported research subsets. Use current record accounting, manifest verification, recovery donor support, and required leakage checks; historical enhancement completion counts are comparison evidence only. The proposed one-take recovery changes reconstruction lineage and needs a new v5 enhancement and v7 split. Keep v6 intact. See the current guide for exact commands.

## Final v0.17 validation baseline

The [successful v0.17.14 directional-recovery run](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425) passed pip-check, 446 tests, compilation and full report evidence. See [decision register](v0.17_scientific_decision_register.md) for exact run/commit, counts and scope. Use the same directional-recovery profile to reproduce review artifacts; no new split or production VQA run is required for geometry closure. A successful report validates integrity and execution, not independent ground truth or model prediction accuracy. Source-code comments participate in the report identity hash; a documentation/comment-only change may require regenerating recovery reports without changing scientific algorithms.
