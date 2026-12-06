# Filename standardization — audit release

## Scope and source provenance

This is a proposal-only milestone, not a dataset migration. No apply option is implemented, deliberately. The source code baseline is the previously delivered v0.3.0 repository plus its dependency-discovery patch. The live GitHub repository and HEAD were not accessible during this revision; the two supplied notebook filenames are the prior archive names. Preserve your checked-in notebook names and other local changes when merging this ZIP. The only notebook change is `consolidated_v4` instead of `consolidated_v3`.

Run from the repository root after structural fixes:

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/bugfix_opensarship_files.py --audit-only
python scripts/bugfix_opensarship_files.py
python scripts/bugfix_opensarship_files.py --audit-only
python scripts/standardize_filenames.py --audit-only
```

If the dataset is already extracted and its image extensions have been repaired, do not rerun setup. The new XML rule fixes the five remaining known documents without `--allow-lossy-xml`. A final structural audit should find zero candidates and zero unresolved defects. Keep prior reports and all original archives.

## Workflow

1. Inspect the three default source roots; reject nested archives, unknown extensions, symlinks/reparse points and XML files that cannot be strictly parsed. Check source population against the setup summary if present.
2. Invoke `opensarship.run_etl()` with a fresh output directory under `outputs/filename_audit/`. All eight existing ETL stages execute (inventory, XML audit, metadata, association, redundancy, compiled catalog, image characterization, population). Structural validation is mandatory; historical raw-reference counts are advisory by default (`--reference-policy warn`). No benchmark/MILP or publication notebook is executed.
3. Read the validated inventory, XML audit, compiled observation and image tables, document hashes and image characterization. Check that their union exactly covers the inventoried paths, that each image has its verified SHA-256 and source-image link, and that each image format agrees with its extension. Reconcile file stat snapshot and paths at end. Do not run concurrent writers; this is not a filesystem lock or defense against malicious changes that preserve timestamps.
4. Propose names and report collisions (including Unicode normalization and case-insensitive path equality) against all existing and proposed paths. Same-file case-only candidates are not a collision. Flag paths exceeding the legacy Windows length limit. All IDs in proposed columns describe the hypothetical complete proposal, including candidates that are blocked or require review; none are applied.

## Naming policy

| Representation | Policy |
|---|---|
| Patch / Patch_Cal | Preserve label meaning, coordinate tokens, and representation. Replace spaces only in the known exact class spellings with underscores; no polarization is invented for numerical multi-channel arrays. |
| Patch_RGB / Patch_Uint8 | Same rule, uppercase the explicit polarization; add missing suffix only when the verified scene has a single polarization and the compiled metadata agree. Preserve the `Visual_` prefix when present. |
| Standalone JPEG | Preserve the four original integer tokens (including leading zeros); uppercase the polarization. Replace `y<number>` only when it repeats integer 2 and the linked single-polarization source and metadata support the resolved polarization. Flag non-native content agreement for review. |
| Acquisition XML | Propose `Metadata.xml` only when strict XML audit identifies the acquisition role. |
| Ship XML and PDF | Preserve existing `Ship.xml` and `ReadMe.pdf`. |

No file contents, directories, target coordinates, image dimensions or class meanings change. AIS and MarineTraffic labels and dimensions are evidence in reports, not new filename targets. The known `Dredging`/`Dredging or underwater ops` and `Search`/`Search and Rescue vessel` differences remain distinct; affected observations receive explicit review flags. Do not insert vessel identity, dimensions or labels from competing annotation sources into filenames yet. Future application must preserve the original archive-member mapping, record exact old/new paths, handle case-only renames safely and rebuild all downstream checkpoints before scientific use.

The shared filename grammar now supports both original names and the proposed reversible whitespace-formatted spellings. The literal source class token is preserved as `filename_ship_type_raw` in inventory; the original research label is recovered for the existing comparison/association logic. The standalone grouping supports explicit single VV and HH as well as the old repeated-Y suffix. The same source-scene compatibility checks remain in force. Observation IDs are still based on scene and coordinates. Image IDs are path-derived and necessarily change when a file is renamed; the proposal includes both image IDs and corresponding old/new source-image IDs.

## Reports

`reports/filename_standardization/run-.../` contains:

- `filename_summary.json`: status and reason counts, ETL location and hashes of the eight checkpoints, proposal SHA-256, and explicit audit-only status.
- `filename_proposals.csv`: every changed-name candidate and every review/blocked row, including original/proposed actual dataset-relative paths and linked metadata.
- `filename_audit.csv.gz`: all files, including unchanged rows; use this for population and association verification.
- `class_variation_review.csv`: one row per affected observation with original label variants, Patch label, AIS group and MarineTraffic subtype.

`proposed` means the proposed name passed the audit rules, not approval to apply. `review` means manual review is needed; a candidate may be shown but must not be automatically applied. `blocked` means collision or another explicit blocker. `unchanged` means no name change is suggested. Exit 0 means audit completed without review/blocked rows; 2 means audit completed with review/blocked rows. Runtime/preflight failures raise and record an incomplete summary when the run directory exists. Keep the full audit and its checkpoint provenance. Do not feed proposed paths into notebooks until a future controlled application has occurred.

## Verification on supplied reports and files

The original post-repair inventory contained 119,700 physical files: 92,806 acquisition images, 26,679 standalone JPEGs, 174 XML documents and 41 PDFs. Report-derived filename counts: 60,036 source lowercase polarization suffixes, 1,376 missing visual suffixes, 26,094 JPEG lowercase suffixes, 585 repeated-Y JPEG suffixes, 13,294 source class names containing spaces. The 158 observations with multiple source class strings comprise 151 Dredging variations and 7 Search variations. Acquisition XML filenames include 41 `Metedata.xml`, 43 product-ID names and 3 `Metadata.xml`.

Replayed inventory computations from the actual uploaded path/size report (no source binary contents and no physical renames), before and after hypothetical formatting of all supported image names. Both runs passed inventory structural readiness with 87 products, 15,697 observations, 92,806 source images and 26,679 JPEGs, zero filename anomalies/coordinate collisions, and 158 class-variation observations. The candidate formatting changed 65,914 source image names and 26,679 JPEG names, with no case-folded path collision; mapped original versus hypothetical source observation/class/polarization and JPEG candidate source associations matched exactly. These are provisional inventory-level numbers, not full metadata-backed final proposals. The local full ETL is required before finalizing counts.

All five previously unresolved XML files were matched to original audit SHA-256, repaired using the shared parser and bugfix script, and independently parsed with strict UTF-8/XML. Their 1,577 ship records were preserved; all 20 edits were replayed exactly (14 GB2312 callsign fields, 3 literal less-than characters and 3 terminal closing tags), zero lossy replacements. Second inspection returned valid, no candidate. The source encoding interpretation is highly plausible and reversible but not historically provable; preserve original backup bytes.

The actual full 3.6 GB dataset and current GitHub HEAD were not accessible in this environment. Full ETL on the corrected corpus, its eight checkpoint validations, the complete metadata-backed filename report, and native Windows behavior need workstation verification. Automated CLI orchestration uses a synthetic fixture and a stubbed ETL; actual inventory replay exercises inventory computation but not stages 3–9. No filenames or source documents on the user's workstation have been modified here.
