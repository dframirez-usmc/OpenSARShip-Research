# Verification and local acceptance checklist

## Version 0.2.0 development validation

The migrated algorithm unit tests and new regression tests cover lossless checkpoint serialization, quality-score equivalence, XML repair, Sentinel-1 product parsing, task selection, and the MILP problem builder. The new tests exercise reference policy handling, colored/plain status output, log formatting, and actual inventory-stage execution on a synthetic two-product dataset with a different population. The latter tests check structural readiness, reference deviations, exact checkpoint restoration, CSV suppression, named output paths and checkpoint reuse. The strict-reference test rejects the alternate population. The synthetic files are filename/inventory placeholders, not real SAR imagery or XML; later stages are not validated against those placeholders.

Full-dataset execution and rendering remain local acceptance tasks. The user's prior version was reported to work, including Parquet export; this environment has not independently retested the full dataset or Parquet export. No benchmark objective, eligibility logic or solver constraints were changed in this revision. The new reference comparisons distinguish population deviations from mandatory structural failures. All original audit tables are retained.

## Local acceptance

1. Install the package into a fresh conda environment and run `python -m pytest -q`.
2. Run Notebook 1 on a **new** output root. Inspect step-specific console output and checkpoint readiness tables. Reference observation count: 15,697; source physical files: 92,806; standalone JPEGs: 26,679. These are reference counts from the supplied vetted notebooks, not newly computed values. If different, verify the directory nesting and extracted archive versions before changing reference policy or adjusting the benchmark target.
3. Check `df_phase3_readiness` through `df_phase10_readiness` for all-true `flag_matches_target`. Compare compiled columns and key counts with the previous notebook exports, especially annotation availability, taxonomy class counts, native decode/quality flags, candidate-vessel groups and exact-content edges.
4. Verify exact split membership counts (1,212 TEST / 14,485 TRAIN with the reference corpus), zero required leakage constraints, zero component overlap, and all TEST members eligible. Review solver status, gap, and class support. Compare score using `test_metadata_quality_score_legacy` against the old output keyed by observation ID. Do not require the identical old TEST IDs: the optimizer may choose a different feasible incumbent even at fixed seed; this repository freezes the new result.
5. Rerun Notebook 1 without edits; completed stages must be reused, including the static split. Record the hash of `static_split_lock.json` and ensure it is unchanged.
6. Run Notebook 2. Confirm `df_phase11_readiness`, 16:9 PNG exports, figure hashes and the absence of raw-image read/decode failures. Compare key figure layouts with the original publication-visualization notebook. Verify the 0–10 plot axis and gallery score labels. Rerender as needed without altering any earlier checkpoint or split lock.
7. If optional Parquet is enabled, inspect the four output schemas, numeric values, row counts, identifiers and JSON-encoded collection-column sidecars. Prefer the authoritative JSON checkpoint for exact round-trip.

## Known design boundaries

This is a conservative library migration, not a rewrite of the validated algorithms. Stage modules intentionally retain their original procedural sections and many local helper functions. Full-dataset memory and runtime performance have not been profiled. Absolute data paths are retained for compatibility and relocation requires rebuilding in a new root. Existing caches assume source data are unchanged. There is no automatic file downloader, cross-release adapter, model training or VQA generator. The original static protocol is not acquisition-disjoint, and candidate identities/metadata agreement do not imply independently validated ground truth.

## v0.6 standardized reference

See [Standardized dataset reference snapshot](reference_snapshot.md) for the verified v0.5 local-run evidence, named reference profiles, capture and comparison commands. The historical v0.2 description above is retained for provenance. The v0.6 research eligibility policy retains shape-mismatch alternate crops, and excludes single-pixel/low-information imagery. Mandatory integrity checks and physical catalog counts remain unchanged.
