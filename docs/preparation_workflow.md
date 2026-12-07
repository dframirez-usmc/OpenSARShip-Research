# Canonical preparation workflow (v0.10.0)

The normal user interface is `python scripts/setup_data.py`, or the equivalent `opensarship.prepare_dataset(root)` in a notebook. It converges on one exact preferred canonical corpus. The earlier CLI source selection, manual rename approval and repair phases are not required for ordinary use. Original downloads are retained and checked against the empirical, pinned hashes in `acquisition.py`.

## Data flow

1. Verify all three required ZIPs. Ask permission once before downloading missing or corrupt ZIPs; quarantine invalid existing ZIPs. Write checksum records in `downloads/`. Do not trust a self-generated checksum as proof of archive identity: compare to the pinned hashes.
2. Count all regular physical files and compare each expected canonical entry by exact relative path, size and SHA-256. Extra regular files and directories are reported separately, not treated as missing data. Always verify individual expected entries even when total counts match. Rebuild privately only if an expected file or directory is missing or an expected file has changed. Refuse unsafe filesystem entries such as symlinks rather than traverse or delete them. The original dataset remains available during private extraction and repair.
3. Extract and verify archive members, repair image extensions and XML losslessly, then verify the entire repaired input against the pinned manifest. Replay exactly the approved 92,677 filename changes and 41 README operations. One PDF is retained, 40 identical copies omitted. Verify canonical output bytes and paths before publication. No pre-rename scientific ETL is required: all decisions were previously reviewed against this exact data distribution.
4. Publish the canonical dataset and run a single final ETL. Keep the old tree in a unique `labels/recovered_datasets/run-*/dataset/` backup. On success retain it permanently, including all user additions and modified originals; its preservation receipt is saved alongside it. This can require a second corpus worth of disk space. On a complete existing corpus do not move extras: simply exclude them from scientific discovery. On ordinary exceptions, restore the previous tree or remove the newly published tree if there was no previous dataset. Abrupt process termination is not crash-atomic; preserve `prepare_work/` and inspect its `publication.json` / `verified.json`, original backup and staging trees. No concurrent writers are supported.
5. Verify strict reference population, pinned stable scientific associations and final file inventory; compare the required, committed full scientific reference. Store the final audit in `reports/preparation/run-*/final_audit/` and the final checkpoints in `outputs/prepared/run-*/`. `outputs/latest_prepared.json` is a checked receipt pointing to both. Reuse only if the current dataset matches, and code/config/dependency/checkpoint identities and fingerprints verify.

## Scientific ETL responsibilities

| Stage | Before canonical names | After canonical names |
|---|---|---|
| Inventory | Physical path/hash manifest | Full product and observation inventory |
| XML audit | Strict syntax verification and repair provenance | Verify document roles, coordinates and record counts |
| Metadata normalization | Not required for replay | Normalize source fields |
| Association | Pinned reviewed mapping | Recompute and validate source/observation links |
| Redundancy/vessel identity | Not required | Content similarity and grouping |
| Compiled tables | Do not build stale filepath catalog | Build final tables |
| Characterization | Structural decode checks on private rebuild only | Native geometry, content and eligibility |
| Population/taxonomy | Not required | Existing scientific summaries, no new taxonomy policy |

The manifest is an intentionally versioned row-level derivation of the approved filename audit, not a replacement for the scientific ETL. It pins paths, bytes and stable scientific association fingerprints. The final full reference was captured by the researcher and committed at `fe8c95d0ac1da6011c5dc520d5446df65e1ae79c`; its file inventory fingerprint matches the pinned preparation manifest. No new data fields or labels are inferred merely to satisfy expected counts.

## Supplementary metadata and future tasks

The separate vessel taxonomy enrichment API now runs after final physical and scientific validation. See [vessel taxonomy](vessel_taxonomy.md). Key supplementary records by observation ID, source product ID and original-source provenance, not transient absolute paths. Generated JSON must have its own schema/version and manifest. Prefer the separate `labels/` workspace. Unregistered additions inside `dataset/` are preserved but excluded by exact manifest membership, regardless of extension. The preparation workflow does not infer or ingest a supplementary schema yet. Build research views from the already normalized/associated canonical tables and enrichment outputs rather than repeating the complete ETL for each new task. Freeze TRAIN/TEST before generating task-specific labels. The existing `split_dataset(root)` uses the previously implemented benchmark policy; additional VQA and estimation labels are future work.

## Reset and repository cleanup

Retain `downloads/`, `dataset/`, and `labels/`. Retain both `docs/reference_snapshots/preparation_manifest.*` and the reviewed `standardized_consolidated.json` once created. Archive the original repair and rename provenance, the full audit used for reference capture and referenced checkpoint directories before deleting generated reports/outputs. Keep frozen benchmark lock/checkpoints if exact split membership must be preserved. Re-running normal setup recreates the reports and final ETL from the canonical dataset without re-extraction. Never delete unfinished transaction workspaces blindly.

The former `scripts/setup_opensarship_data.py` has moved to `src/opensarship/acquisition.py`. The older duplicate `src/opensarship/stages/master.py` has been removed; `compiled.py` is authoritative (`load_master` remains a compatibility alias). The retained debug CLIs delegate to shared source modules. Existing `research_methods.md`, `source_mapping.json` and other provenance documentation should remain under Git.
