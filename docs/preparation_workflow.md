# Canonical preparation workflow

| Starting state | Command | Effect |
| --- | --- | --- |
| Existing exact golden tree, with or without derived products | `python tools/validate_release.py` | [Five-stage pipeline](v0.20_canonical_vtor.md); use `--mode canonical` to stop at canonical VTOR |
| Existing golden tree, preparation only | `python scripts/setup_dataset.py --canonical-only --offline` | Build or verify internal canonical ETL checkpoints without archive access |
| Existing finalized preparation, verification only | `python tools/validate_release.py --profile integrity` | Check current source and prepared state, leaving both intact |
| First setup or authorized source recovery | `python scripts/setup_dataset.py` | Verify three ZIPs, create or repair the canonical corpus as needed and prepare the ETL |

## Data flow and safety

The following steps describe **archive-backed setup** via the script or `opensarship.prepare_dataset(root)`. See the [installation instructions](../README.md#quick-start).

1. Verify the three ZIPs against pinned empirical SHA-256 hashes. Ask permission before downloading missing/corrupt archives; quarantine invalid existing ZIPs. Write `downloads/download_checksums.csv` and `.sha256`. The original archives remain available for reproducibility.
2. Count all regular files, then verify each canonical expected path, size and SHA-256. Counts are not a substitute for individual validation. Extra regular files/directories are reported separately and excluded from source ETL. The exact reversible width migration is recognized separately; other missing/altered canonical entries require a private rebuild. Refuse symbolic links, junctions and special entries rather than follow or delete them.
3. On rebuild, extract/verify nested archive members, repair extensions and XML without lossy substitutions, verify the repaired input against the pinned manifest, replay 92,677 approved filename changes and 41 README operations, and verify final paths/bytes. The old dataset remains available during private construction. These are previously reviewed decisions for exact input bytes, not generic heuristics for an unseen archive revision. See [structural harmonization](structural_harmonization.md).
4. Normalize the verified MarineTraffic XML width tag in private staging, including existing intact historical datasets. Verify the transformed identities. See [width migration](width_migration.md). Publish the canonical tree; preserve any old tree under `archived/recovered_datasets/run-*/dataset/` with `preservation.json`. If scientific validation fails before commit, restore the original on ordinary exceptions. Keep a complete backup on successful replacement; no automatic deletion or label ingestion. Budget space for a second corpus. No concurrent writers. For an interrupted publication preserve `prepare_work/`, `publication.json`, `verified.json`, backup and staged data; investigate before manual recovery. Hard interruption, media failure or competing writers are not crash-atomic.
5. Run one final scientific ETL on the canonical paths, or reuse only compatible verified checkpoints. Compare the complete [approved reference](reference_snapshot.md) and its current width-standardized successor. `enhancements/outputs/latest_prepared.json` is a checked receipt pointing to the actual `enhancements/outputs/prepared/run-*/` checkpoint root and `reports/preparation/run-*/final_audit/`. The source file hashes are always rechecked; checkpoint reuse does not imply trusting an unchecked local directory.

## ETL responsibilities

| ETL operation | Scientific purpose |
| --- | --- |
| Inventory | Product, representation, target coordinates and file identity |
| XML audit | Strict parsing, roles, schema/coordinate correspondence |
| Metadata normalization | Raw fields, normalized values, provenance, invalid/missing flags |
| Association | Observation-to-XML and standalone-JPEG links |
| Redundancy | Content comparisons, candidate vessel and canonical groups |
| Compiled tables | Final observation and image catalogs |
| Characterization | Native decode, dimensions, sampling, content and eligibility |
| Population | Source-label summaries and original exploratory taxonomy |

These eight internal ETL operations run only after canonical filenames are known and feed the canonical VTOR catalog during the same pipeline operation. Historical numeric checkpoint identifiers remain internal cache keys, not processing-stage names. Pre-rename requirements are physical verification, repair, and pinned mapping replay. The optional standards-based taxonomy uses verified compiled tables; it does not rerun image characterization if the ETL is reusable. See [vessel taxonomy](vessel_taxonomy.md). New enrichment/task views should join via stable keys rather than replace canonical tables or write inside `dataset/`.

## Reports, diagnostics and reuse

- `initial_dataset_validation.json` distinguishes `canonical_complete` from `exact_matches`, listing missing/changed/unexpected paths and directories.
- `scientific_validation.json` records reference counts and fingerprints. Check `approved_reference_status` because ordinary preparation can report a deviation for review. The VTOR rebuild requires `PASSED`.
- `final_audit/filename_audit.csv.gz` is the complete canonical audit; zero filename candidates are expected. The 1,264 retained class-variation flags are not missing renames.
- `enhancements/outputs/latest_prepared.json` points to verified final ETL lineage; use the shared preparation and loading APIs, not an arbitrary old checkpoint.

A read-only physical check without archive downloads or ETL:

```python
from pathlib import Path
from opensarship import audit_dataset
result = audit_dataset(Path.cwd())
assert result['exact_matches']
```

## Rebuild after cleanup

A missing preparation pointer or checkpoint can be recovered directly from a complete golden dataset. The default validator uses canonical-only preparation, which rejects missing, changed or extra entries and pending XML migration. It skips legacy layout migration and source repair. It can create a new preparation run and audit while retaining the original source files. The validator requires passing scientific reference checks before proceeding to VTOR.

Keep the approved references in the checkout. Existing preparation receipts bind local paths and checkpoint identities. For older workspaces see [layout migration](layout_migration.md) and [width migration](width_migration.md). Canonical mode creates no experimental split; Enhanced mode creates the benchmark only after unsplit VQA. Retain the relevant frozen lock if you need to reproduce earlier membership.
