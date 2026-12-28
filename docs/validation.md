# Verification and local acceptance

## Current end-to-end workflow (v0.20)

Run `python tools/validate_release.py --mode canonical` to verify and construct the canonical model. Run `python tools/validate_release.py --mode enhanced --seed 42 --test-fraction 0.2` to run all five stages. Repeat identical enhanced settings to verify warm reuse. Use `--catalog-only` or `--skip-split` to stop earlier. See [v0.20 architecture and acceptance](v0.20_canonical_vtor.md) for the current invariants.

1. Open `reports/validation/<run-id>/validation_report.json`. Check exact commit, state, commit_verified and profile (`dataset-pipeline`). All requested steps must pass: four for canonical or early-stop enhanced mode, five for complete enhanced mode (including independent benchmark audit).
2. Open `dataset-pipeline.json` in the same run directory: inspect source counts, separate canonical/enhanced model paths, artifact hashes, stage timings, VQA counts, and final split coverage where applicable.
3. Verify that the canonical source/model digest is unchanged between canonical and enhanced runs, that train + test counts equal the unsplit VQA count, and that no protected component crosses partitions. Review classes that could not occur in both and the achieved TEST fraction.
4. Inspect the independent audit summary, full row reconciliation, acquisition overlap and class coverage. Repeat with the same options; compare all stable manifest digests using `--compare-receipt` in complete enhanced validation or the standalone audit with `--compare`. A comparison difference must be investigated even if the execution passed. Independent cold reconstruction is a separate acceptance check. The historical v0.19 `--profile vtor-rebuild --repeat` remains an explicit enhanced-snapshot diagnostic, not a new end-to-end split.

The default profile is local only. Keep detailed source-derived receipts local unless you explicitly choose to share them with the researcher.

## Interpreting the checks

| Check | What it establishes |
| --- | --- |
| Software | `pip check`, pytest with JUnit output and compilation. CI covers Windows, macOS and Linux. |
| Canonical source | Exact approved inventory, file hashes, scientific accounting and preparation lineage. The default rebuild rejects a reference under review. |
| Coverage | The full roster includes 15,697 observations and 119,485 images from 119,660 files. Processing counts depend on the omission policy. |
| Snapshot | The [seven layers](vtor_schema.md) and the separate measurement component are verified against their manifests and parent relationships. |
| Repeat | Identical v0.20 settings verify compatible, unchanged content-addressed products. An independent cold reconstruction remains separate. |
| Historical release diagnostic | [Downstream checks](v0.19_vtor_consolidation.md#downstream-release-checks) against the verified snapshot. Inspect `local.release` to distinguish lock-only coverage from complete export checks. |

## Limits and downstream checks

A repeat pass verifies recorded frozen membership when the exact split and row-level audit match; it does not establish label accuracy, cross-platform equivalence or independently adjudicated physical identities. Current candidate recovery stays separate from [production label policy](current_scientific_policy.md). The earlier v0.16 VQA and v0.17 geometry validations concern different products.

For the separate historical snapshot diagnostic, run `python tools/validate_release.py --profile vtor-rebuild --release --repeat`. If no frozen split exists, only unsplit results are available. Use `--profile integrity` for read-only checks of an existing preparation. Use [benchmark validation](research_benchmarks.md) separately to check the frozen lock, membership, support and leakage. Use [VQA validation](visual_question_answering.md) to inspect sample and skip accounting. The [development strategy](development_strategy.md) explains when archive access, split authorization or publication applies.

A changed environment or relocated checkout can invalidate prepared checkpoints. Investigate discrepancies against the [approved references](reference_snapshot.md). Never regenerate a reference to hide a failed check. Follow [CONTRIBUTING](../CONTRIBUTING.md) and the [release gate](dataset_publication.md) before any promotion or distribution.

## Current validated scientific baseline

See the [v0.20.3 dossier](v0.20.3_scientific_baseline.md) for the v0.20.2 workstation acceptance evidence, exact digests and independent benchmark characterization. A software-only maintenance patch does not imply a new corpus run or golden approval.

## Final v0.17 validation baseline

The [successful v0.17.14 directional-recovery run](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425) passed pip-check, 446 tests, compilation and full report evidence. See [decision register](v0.17_scientific_decision_register.md) for exact run/commit, counts and scope. Use the same directional-recovery profile to reproduce review artifacts; no new split or production VQA run is required for geometry closure. A successful report validates integrity and execution, not independent ground truth or model prediction accuracy. Source-code comments participate in the report identity hash; a documentation/comment-only change may require regenerating recovery reports without changing scientific algorithms.

## v0.21.0 OSSDD source validation

Acquire separately with `python scripts/setup_ossdd.py --prompt-token`, or use the pinned ZIP already present in `downloads/ossdd/`. Then run `python tools/validate_release.py --profile ossdd --yes` (use `--dry-run` to preview). This local-only profile runs software checks and verifies the pinned archive, source extraction and typed catalog offline. It emits `ossdd.json` with aggregate metrics, local artifact paths and digests; compare warm-repeat digests and inspect `summary.json` for coverage issues. No canonical rebuild, no publication and no scientific promotion. See [OSSDD integration](ossdd_integration.md).

For an already verified exact source catalog, run `python tools/validate_release.py --profile ossdd-vtor --ossdd-catalog <catalog-directory> --yes`. This local-only profile performs software checks and independent structural graph replay, with an optional `--ossdd-base-model <model-directory>` for explicit composition and `--verify-ossdd-source` for full source byte rehash. It emits `ossdd-vtor.json` and preserves the baseline model, source data and all benchmark outputs. No implied vessel or metric-geometry acceptance.


The local-only `ossdd-association` profile requires exact `--ossdd-component`
and `--ossdd-base-model` paths. Supply `--ossdd-max-patches 128` for the
recommended deterministic pilot; omit it for a full scan after pilot review.
It produces `ossdd-association.json`, verifies consumed raster bytes against
their bound inventories, compares content-addressed outputs on replay, and
does not modify source/canonical/benchmark data. A successful run is software
and candidate-evidence validation, not confirmation of scientific links.

The local-only `ossdd-geometry` profile emits `ossdd-geometry.json` for
all source detections from an exact `--ossdd-component`. Set
`--ossdd-base-model` and `--ossdd-max-patches 128` to append a repeatable
registration pilot using the v2 native-channel search; the limit does not
affect geometry coverage. Both steps are offline, content-addressed and
non-promoting. Geometry uses image-space evidence only by default; do not
interpret a software pass as calibrated dimensions or accepted associations.

The local-only `ossdd-metadata` profile requires the exact structural
`--ossdd-component` and `--ossdd-base-model`. It emits `ossdd-metadata.json`
for all patches and raster headers, candidate source products and canonical
metadata coverage. It is offline even when supplied with the exact optional
`--ossdd-cdse-snapshot`; no pilot limit or network query is permitted.
Run the standalone `recover_ossdd_metadata.py --lookup-cdse` only for an
explicit public metadata lookup, and then replay the resulting snapshot with
the validation profile. A software pass does not establish source-scene
identity or independent geospatial accuracy. Inspect unresolved CRS/affine
reasons, catalogue name/time checks, conflicts and field-level candidates.


## OSSDD analytical review (v0.21.8)

The local-only `ossdd-review` profile runs software checks followed by
`reports/review_ossdd.py` with exact `--ossdd-component`, `--ossdd-geometry`,
`--ossdd-association` and `--ossdd-metadata` artifact directories.
The detailed receipt is `ossdd-review.json` within the validation run;
its local paths identify the content-addressed report in `reports/ossdd`.
No acquisition, registration rerun, publication or canonical writes.
See [methodology and interpretation](ossdd_integration.md#v0218-quantitative-review).


## OSSDD candidate and mask concordance (v0.21.9)

The local-only `ossdd-candidates` validation profile accepts exactly
`--ossdd-review reports/ossdd/<identity>`. It verifies the previous review
and its bound parents, then audits each source mask and constructs
review-only native-pixel VQA candidate relations. The run receipt
`ossdd-candidates.json` records exact output paths and manifest hash.
No canonical writes, source downloads, training export or combined split.
See [methodology](ossdd_integration.md#v0219-mask-concordance-and-research-vqa-candidates).
For Git Bash, auto mode recognizes MSYS; `--progress never --color never`
gives plain completion lines. Machine receipts remain JSON; readable
console summaries replace deep JSON dumps; explicit CLI `--json` is available.

## OSSDD final offline diagnostics (v0.21.10)

The local-only `ossdd-final` profile takes exactly
`--ossdd-candidates reports/ossdd_candidates/<identity>` and runs the
software checks followed by `reports/finalize_ossdd.py`. The input is a
verified v0.21.9 candidate report; it replays candidate tables, hashes masks,
and checks the zero-offset baseline. The local `ossdd-final.json` receipt
identifies the immutable `reports/ossdd_final/<identity>` artifact,
`offset_summary.csv` and `scene_plan.csv`. This is a research diagnostic
and offline download plan only. No actual CDSE requests, source data changes,
physical label promotion or GitHub publication. See
[final review methodology](ossdd_integration.md#v02110-final-offline-research-review-and-next-releases).

### v0.21 closure

The full v0.21.10 workstation replay passed (704 tests, all four stages)
on commit `af7f6b638bcd2532f04b542b435b10c5472f7c94`, run
`20261228T054336Z-f372c260`. The final report and scope are recorded
[here](ossdd_integration.md#v02110-final-offline-research-review-and-next-releases).
v0.21.10.post1 is a documentation/version-only closeout; do not relabel
the prior receipt as a test of the post release. No new full corpus rebuild
or deletion is required merely to update documentation.

## v0.22 original Sentinel-1 pilot validation

Use the local-only `sentinel1-acquisition` profile with the exact
`--sentinel1-scene-plan` and `--sentinel1-selection first|pilot`. It
requires previously acquired verified source products and never contacts
CDSE, reads credentials, downloads or modifies canonical data. See the
[acquisition guide](v0.22_sentinel1_registration.md) for explicit separate
transfer authorization and receipt semantics.
