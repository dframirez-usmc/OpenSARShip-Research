> v0.12.0 retains these approved scientific references. Historical standalone audit commands below are archival examples, not supported current entry points.

# Standardized dataset reference snapshot

## Origin and scope

Base code: GitHub `main` at `3882a6ceb08c0bf341291b1fc8b54a548a74cb01` (v0.5.0).
Observed successful local transaction: `run-c79ie120` (researcher-supplied execution log, 2026-12-06).
Approved pre-rename gzip audit SHA-256:
`7d6792b02740c9d42b6aecab0bf31c713a7acc3df60b0663a18e86abb9fc37e8`.
Reported post-rename gzip audit SHA-256:
`70109459a1daafd8c2b80fdaf1e18fcde13b49734c2b92246ade21d3e02f8c5e`.
These identify particular serialized audit artifacts, not portable content fingerprints. Compression timestamps and checkpoint metadata can differ in otherwise equivalent runs.

The observed transaction committed 92,677 filename changes plus 41 documentation operations (one relocated README, 40 duplicates removed). Its post-audit reports zero filename candidates and 1,264 retained class-variation review rows. The six historical count deviations are intentional, not failed mandatory structural checks.

| Metric | Original | Standardized consolidated |
| --- | ---: | ---: |
| Total files | 119700 | 119660 |
| OpenSARShip-1 files | 34161 | 34121 |
| Inferred JPEG polarization | 585 | 0 |
| ReadMe PDF copies | 41 | 1 |
| Strict XML parses | 143 | 174 |
| In-memory XML repairs | 31 | 0 |

The other 74 previously compared reference metrics matched. The physical catalog retains 119,485 images, 15,697 observations, 87 products, 26,679 standalone JPEGs, and 92,806 acquisition images. The normalized metadata log recognized 14 repaired callsign placeholders. The historical v0.5 run reported nine exclusions; the revised v0.6 policy retains the three shape-mismatch JPEGs. The approved reference confirms six native single-pixel exclusions, 119,479 eligible images, and 15,697 observations with at least one eligible representation. The single-pixel native observation has two 875 × 656 RGB renderings; benchmark eligibility separately excludes that observation. This corrects the earlier mistaken expected count of 15,696. Further benchmark/task-specific filters may reduce eligibility.

## Named profiles

`RunConfig(reference_profile=..., reference_policy=...)` selects expected counts independently of observed values. Never select the closest matching profile or update references automatically to silence warnings.

- `original`: original historical notebook counts, before physical XML repair and filename standardization.
- `repaired`: original counts with 174 strict XML parses and zero in-memory XML repairs; no filename standardization or README consolidation.
- `standardized`: repaired plus standardized names; 41 README copies retained.
- `standardized_consolidated`: fully standardized names and one README; research default.

The setup extractor retains its raw archive references. The filename script's default input profile is `repaired`; a full approved transaction selects the intended post-operation profile. For a fully standardized dataset, explicitly pass `--reference-profile standardized_consolidated` (or `standardized` without consolidation). A partial rename is not a fully standardized reference snapshot; use advisory mode and review its deviations. `reference_policy="strict"` rejects count deviations. `warn` reports them, `off` skips only reference comparisons. Structural invariants remain mandatory in all modes. Profile selection participates in checkpoint identity; use a new output root after the code/profile change.

## Historical reference capture (developer only)

The committed reference already exists. The following is provenance and diagnostic guidance, not a required setup step; normal setup verifies equivalence against it. Never overwrite it. Use the current `standardized_width.json` for new-schema audit comparisons.

After installing the corrected reference capture (v0.6 hotfix or v0.7), from the repository root:

```bash
python scripts/capture_reference.py \
    --transaction reports/filename_standardization/run-c79ie120 \
    --output tests/reference_snapshots/standardized_consolidated.json
```

The script reads the completed post-audit, checks the transaction result, verifies the full audit and proposal SHA-256, validates the eight ETL checkpoint receipts/ancestor hashes and expected checkpoint digests, and cross-checks compiled image IDs, source links, observation IDs, XML IDs, polarization and image SHA-256 against the audit. It verifies the applied image mapping and the 585 original inferred-VV decisions. It recomputes the v0.6 image-eligibility policy using the already verified characterization tables. No image files are decoded again or renamed. It refuses to overwrite an existing reference. The original local output directory referenced by the audit must still be available at its original path; checkpoint-only evidence is not a fresh filesystem scan.

The generated JSON contains counts and portable, deterministically sorted SHA-256 fingerprints of:

- dataset-relative paths, sizes and file contents;
- image/observation/XML/source associations, class/measurement values, polarization and literal JPEG integer tokens;
- observation data-take, canonical, vessel and split grouping memberships;
- image eligibility and shape-mismatch alternative links under the v0.6 rule.

It also records hashes of the approved transaction, image mapping, original audit and actual checkpoint artifacts. Inspect the JSON before committing it. The full historical reports remain local provenance and should be backed up independently. Retain the compact reference and documentation in version control where permitted, not the full image dataset, reports or checkpoint files. Review rights in even row-level manifests and source-derived metadata before public distribution; see [publication](dataset_publication.md).

## Validate a future standardized run

```bash
python scripts/standardize_filenames.py --audit-only \
    --reference-profile standardized_consolidated --reference-policy strict
# Substitute the newly created report directory, not the historical run.
python scripts/capture_reference.py \
    --audit reports/filename_standardization/run-NEW \
    --compare tests/reference_snapshots/standardized_consolidated.json
```

The first command performs a fresh complete ETL, source hash verification, and filename audit. It may exit 2 due to preserved class review flags even if no changes remain. Inspect its completed summary. The second compares the stable scientific fingerprints rather than the timestamps, absolute paths, or gzip bytes of independently generated checkpoints. A mismatch exits nonzero and identifies the affected digest block; investigate differences rather than overwrite the reference. Exact content/association checks are stronger than counts, but may reveal legitimate algorithm, dependency, or data-version changes; record and explicitly approve those as a new versioned baseline. The baseline does not fix a future benchmark TRAIN/TEST split; split membership and solver output must be frozen separately.

## Evidence to retain

- Successful setup `download_checksums.sha256`, `dataset_inventory_summary.json` and `extraction_manifest.csv.gz`.
- Structural repair run summaries, XML audit and applied repair logs, original XML backups.
- Original approved filename audit, committed transaction result/summary, applied image mapping, documentation consolidation manifest, and post-rename audit/summary.
- ETL checkpoint receipts and compressed checkpoints, especially compiled observation/image tables and characterization/eligibility data.

The full scientific reference is generated only from the user's actual successful run. v0.7 additionally includes a pinned preparation manifest derived from the approved pre-rename audit. The committed manifest has since been cross-checked against the final reference. Historically, the first successful capture from the fresh audit used `--audit reports/filename_standardization/run-fj16bfq8 --output tests/reference_snapshots/standardized_consolidated.json`. The `--compare` mode requires an existing reviewed JSON.

## v0.8 approved reference and user additions

The researcher supplied the final captured `standardized_consolidated.json` and committed it in `fe8c95d0ac1da6011c5dc520d5446df65e1ae79c`. Its file inventory fingerprint is identical to the canonical preparation manifest fingerprint (`3d6ff2b5d51f0a3d8b67682b468f8e75f9e8c9d29fcbe78b56d644bc18ee60aa`). The approved reference contains six excluded images, 119,479 eligible images, 15,697 observations with at least one eligible representation and zero shape-mismatch exclusions. No reference values have been changed. The normal setup now requires the committed reference and compares all scientific blocks.

As of v0.12.0, additional files/directories in an otherwise verified corpus cause setup to stop without deleting them. The physical audit lists their paths separately. A missing or altered canonical file is still an integrity failure requiring a private rebuild. The prior tree is retained in `archived/recovered_datasets/` rather than deleted.

## v0.8 workstation acceptance

The supplied fresh run `reports/preparation/run-3uuqdona/` completed the eight-stage ETL and reported `approved_reference_status: PASSED`, all four exact fingerprint blocks and 119,660/119,660 verified canonical files. Its final audit has zero filename candidates and 1,264 preserved semantic review records. A second invocation verified the ZIPs and canonical bytes and reused the existing ETL. This is the latest supplied full scientific acceptance evidence; it does not verify the subsequently introduced v0.10 taxonomy product.

## v0.11.1 width schema migration

The historical manifest and reference above remain immutable upstream anchors. Setup derives a new physical inventory from the exact verified XML transformation, and checks the old image-association digest by restoring only the historical header for the comparison. Observation grouping, eligibility and population fingerprints must match unchanged. The first successful current-schema ETL writes `tests/reference_snapshots/standardized_width.json` including per-XML old/new hashes. Future setup compares all current fingerprint blocks and the migration ledger. See [width schema migration](width_migration.md).
