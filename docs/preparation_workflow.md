# Canonical preparation workflow

**Implemented.** Use `python scripts/setup_dataset.py` or `opensarship.prepare_dataset(root)` from a notebook. See [README](../README.md) for installation and flags. Normal preparation requires exactly the three original ZIPs and converges to the approved canonical corpus without manual rename approval, source selection or a pre-rename scientific ETL.

## Data flow and safety

1. Verify the three ZIPs against pinned empirical SHA-256 hashes. Ask permission before downloading missing/corrupt archives; quarantine invalid existing ZIPs. Write `downloads/download_checksums.csv` and `.sha256`. The original archives remain available for reproducibility.
2. Count all regular files, then verify each canonical expected path, size and SHA-256. Counts are not a substitute for individual validation. Extra regular files/directories are reported separately and excluded from source ETL. The exact reversible width migration is recognized separately; other missing/altered canonical entries require a private rebuild. Refuse symbolic links, junctions and special entries rather than follow or delete them.
3. On rebuild, extract/verify nested archive members, repair extensions and XML without lossy substitutions, verify the repaired input against the pinned manifest, replay 92,677 approved filename changes and 41 README operations, and verify final paths/bytes. The old dataset remains available during private construction. These are previously reviewed decisions for exact input bytes, not generic heuristics for an unseen archive revision. See [structural harmonization](structural_harmonization.md).
4. Normalize the verified MarineTraffic XML width tag in private staging, including existing intact historical datasets. Verify the transformed identities. See [width migration](width_migration.md). Publish the canonical tree; preserve any old tree under `archived/recovered_datasets/run-*/dataset/` with `preservation.json`. If scientific validation fails before commit, restore the original on ordinary exceptions. Keep a complete backup on successful replacement; no automatic deletion or label ingestion. Budget space for a second corpus. No concurrent writers. For an interrupted publication preserve `prepare_work/`, `publication.json`, `verified.json`, backup and staged data; investigate before manual recovery. Hard interruption, media failure or competing writers are not crash-atomic.
5. Run one final scientific ETL on the canonical paths, or reuse only compatible verified checkpoints. Compare the complete [approved reference](reference_snapshot.md) and its current width-standardized successor. `enhancements/outputs/latest_prepared.json` is a checked receipt pointing to the actual `enhancements/outputs/prepared/run-*/` checkpoint root and `reports/preparation/run-*/final_audit/`. The source file hashes are always rechecked; checkpoint reuse does not imply trusting an unchecked local directory.

## ETL responsibilities

| Console step | Stored phase | Scientific purpose |
| --- | ---: | --- |
| Inventory | 2 | Product, representation, target coordinates and file identity |
| XML audit | 3 | Strict parsing, roles, schema/coordinate correspondence |
| Metadata normalization | 4 | Raw fields, normalized values, provenance, invalid/missing flags |
| Association | 5 | Observation-to-XML and standalone-JPEG links |
| Redundancy | 6 | Content comparisons, candidate vessel and canonical groups |
| Compiled tables | 7 | Final observation and image catalogs |
| Characterization | 8 | Native decode, dimensions, sampling, content and eligibility |
| Population | 9 | Source-label summaries and original exploratory taxonomy |

These eight stages run only after canonical filenames are known. Pre-rename requirements are physical verification, repair, and pinned mapping replay. The optional standards-based taxonomy uses verified compiled tables; it does not rerun image characterization if the ETL is reusable. See [vessel taxonomy](vessel_taxonomy.md). New enrichment/task views should join via stable keys rather than replace canonical tables or write inside `dataset/`.

## Reports, diagnostics and reuse

- `initial_dataset_validation.json` distinguishes `canonical_complete` from `exact_matches`, listing missing/changed/unexpected paths and directories.
- `scientific_validation.json` records the portable reference counts and fingerprint comparison (`approved_reference_status: PASSED` on a successful fresh run).
- `final_audit/filename_audit.csv.gz` is the complete canonical audit; zero filename candidates are expected. The 1,264 retained class-variation flags are not missing renames.
- `enhancements/outputs/latest_prepared.json` points to verified final ETL lineage; use the shared preparation and loading APIs, not an arbitrary old checkpoint.

A read-only physical check without archive downloads or ETL:

```python
from pathlib import Path
from opensarship import audit_dataset
result = audit_dataset(Path.cwd())
assert result['canonical_complete']
```

## Safe reset

Retain `downloads/`, `dataset/`, `enhancements/`, and the committed reference files. Archive historic extraction, repair and rename receipts (including XML originals), final approved audit/checkpoints, and exact frozen split membership before clearing generated `reports/` or `enhancements/outputs/`. The ordinary workflow reconstructs reports and ETL without re-extracting an intact canonical dataset. Re-solving a benchmark is not guaranteed to reproduce the same membership; preserve its lock and parent artifacts. See [validation](validation.md). Do not clear transaction workspaces (`prepare_work/`, `setup_work/`, `fix_work/`, `rename_work/`) during an active or unresolved transaction.


v0.12.0 requires an exact source tree. Downstream workflows use `require_finalized_dataset`, not `prepare_dataset`. See [layout migration](layout_migration.md) for old workspaces and split locks.


## Recover after cleanup: canonical-only setup (v0.17.1)

When only the approved current dataset remains, a missing inventory checkpoint or stale latest_prepared.json is a derived-state failure, not proof of damaged sources. Run:

    python tools/validate_release.py --profile setup --canonical-only --publish --yes

Or directly: `python scripts/setup_dataset.py --canonical-only --offline`. This mode requires the committed scientific reference and exact current canonical paths and hashes, rejects missing/changed/extra files or pending XML migration, skips archive verification/download/extraction and legacy workspace migration, and creates a new Phase 2–9 ETL and final audit if the previous receipt is unavailable or incompatible. It publishes a new preparation pointer only after strict scientific validation. The existing run and pointer remain untouched on ETL failure; inspect the new preparation report. No source repair or golden promotion is authorized. Ordinary setup remains the separate archive-backed repair path. The integrity profile remains strictly read-only and never regenerates missing state.
