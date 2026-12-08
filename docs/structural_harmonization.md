> Historical repair and transaction procedures below refer to v0.11.1 and earlier. Standalone mutation scripts were retired in v0.12.0. Use `setup_dataset.py` for supported preparation, not these historical commands. Preserve interrupted transaction journals and use the historical version only on an isolated recovery copy.

# Structural harmonization and filename standardization

**Improvements 1–3: implemented and locally validated.** This guide consolidates structural repair and filename standardization. Normal users should run the [canonical preparation workflow](preparation_workflow.md), which replays the already-reviewed operations. The individual repair/audit commands below are developer diagnostics, not steps required for a normal installation.

## Original distribution and observed repairs

Three primary archives contained 85 nested ZIPs and two RARs, yielding 119,700 files, 452 directories, and 3,615,669,653 bytes before repair. The RARs contribute 728 and 764 files. The original extraction inventory had 73,446 `.tif`, 19,360 `.png`, 26,679 `.jpg`, 174 `.xml` and 41 PDFs. Member CRC/size and SHA-256 evidence is retained in the extraction manifest; see [reference snapshot](reference_snapshot.md) for the final populations.

| Operation | Reviewed population | Rationale |
| --- | ---: | --- |
| Incorrect TIFF extension on PNG payload | 11,346 | Correct extension only, no image re-encoding |
| XML syntax/encoding repair | 31 files | Bounded byte-level edits and strict parse |
| Uppercase/normalize names, add supported polarization | 92,677 files | Consistency, preserve coordinate tokens and labels |
| README relocation/deduplication | 41 operations | Retain one byte-identical document, remove 40 duplicate copies |

Native precision, compressed bytes, coordinates and annotations are retained. The fullwidth-hyphen callsign repair reversibly transcodes exactly `A3 AD 20 A3 AD` within the Callsign field (GB2312 interpretation); it does not imply that the unknown original author encoding was independently proven. Known malformed closing tags and literal text delimiters are corrected. The 14 callsign placeholders are recognized as unavailable at normalization, not rewritten as invented identifiers. Original XML bytes and edit events are retained in the audit. Explicit `--allow-lossy-xml` is an older diagnostic option for ambiguous textual bytes, **not** used for the approved corpus.

## Filename grammar

Preserve original class semantics; replace whitespace in class names with underscores. Retain literal `_x`, `_y` coordinate tokens, visualization prefixes, and file extension matching actual binary content. Capitalize existing polarization suffixes; add a suffix only where a compatible single-polarization source supports it. Numerical Patch/Patch_Cal multiband files remain polarization-free. The four JPEG integer tokens (including leading zeros) stay unchanged; replace the redundant Y suffix on 585 reviewed single-VV JPEGs. All 30 of those cases originally flagged for image-content review were approved after workstation visual comparison. Rename 84 acquisition XML documents to `Metadata.xml`; keep `Ship.xml`. No label meaning is silently changed.

Case/Unicode-insensitive collisions and unsafe paths are rejected. Since image IDs derive from relative paths, a filename change changes image IDs; observation IDs, XML record associations and byte hashes are preserved. The approved old-to-new mapping and final association fingerprints prevent inadvertent pointer changes.

## Developer diagnostics

For a prestandardized development copy, retain the original setup reports and use an appropriate named [reference profile](reference_snapshot.md). Do not rerun a modifying diagnostic against a canonical dataset, and do not use a pre-rename audit against renamed paths. Use `--help` to inspect options. Close all concurrent writers before modifying data.

```bash
# Diagnostic only; requires compatible original setup reports.
python scripts/bugfix_opensarship_files.py --audit-only
python scripts/standardize_filenames.py --audit-only --reference-profile repaired
```

The repair audit distinguishes true binary format, extension, native decoding and XML validity, archives original XMLs, and records applied operations. An actual repair is performed only when `--audit-only` is omitted. The filename audit generates a full gzip audit plus compact acquisition/JPEG proposal CSVs, class-variation records and summary. `--from-audit` verifies original paths, sizes and hashes and reuses metadata-backed proposals; `--reuse-etl` additionally requires compatible checkpoint receipts. Keep literal tokens as strings (`dtype=str`) in CSV reads.

```bash
# Replace the placeholder with the actual pre-rename report directory.
AUDIT="reports/filename_standardization/run-REVIEWED"
python scripts/standardize_filenames.py --from-audit "$AUDIT" --review-jpegs
```

The paired sheets show original JPEG and associated Patch_Uint8 TIFF with common grayscale limits, native aspect ratios, dimensions, provenance and native similarity metrics. Cohorts are `inferred_vv_30` and `native_similarity_67`; their historical names do not establish actual counts for arbitrary input. The 30 overlap the 67. These are diagnostics of content, not separate ground truth for vessel class.

### Applying a reviewed development audit

For a deliberate transaction on a compatible **pre-rename copy only**, use the SHA-256 of the full compressed audit, not the compact CSV. A dry run and inspection are mandatory first. This is not needed for normal `setup_dataset.py`.

```bash
python scripts/standardize_filenames.py --apply --from-audit "$AUDIT" \
  --approve-sha256 YOUR_REVIEWED_AUDIT_SHA256 --scope all \
  --include-inferred-review --consolidate-readme
```

The transaction checks all approved source bytes, validates allowed naming rules, and stages originals under `rename_work/` before collision-safe publication. It verifies fresh post-rename ETL, final counts/hashes and original-to-new image associations before commit. By default the 30 inferred suffixes with content-review flags are deferred; the explicit flag above approves them. Unknown review flags and blocked destinations are not approved. Scope is explicit for diagnostics only. `transaction_plan.json`, `transaction_result.json`, `transaction_summary.json`, `applied_image_mapping.csv.gz`, and `post_rename_audit/` retain evidence. After any scoped transaction use a new audit. README consolidation records the original locations and retained `ReadMe.pdf` only when copies are identical in size and SHA-256.

Ordinary failures roll back. If interrupted, preserve staging and journals; after confirming no active writer and reviewing the recorded state, `python scripts/standardize_filenames.py --recover-rollback` can restore a verifiable uncommitted transaction. It refuses committed or ambiguous/mismatched states. Do not delete a workspace or overwrite its originals to resolve a conflict. A successful transaction with cleanup residue requires inspection, not automatic rollback.

## Quality is separate from preparation

Physical image files remain 119,485. Current research eligibility excludes the six native single-pixel images and retains the three shape-mismatch JPEGs as alternate crops. The benchmark additionally rejects the degenerate native observation. All 15,697 observations still have an eligible representation at the image-policy level because two larger RGB visualizations exist; they do not add native SAR information. The old conditional shape-mismatch exclusion policy (v0.5) is superseded. See [research benchmarks](research_benchmarks.md).

The test suite exercises nested ZIP/RAR failure handling, safe paths, lossless repair, case-only renames, collision checks, rollback and preservation. Full local successful preparation and idempotency are evidenced in [reference snapshot](reference_snapshot.md), not inferred from synthetic tests. Historical implementation details remain in Git and the changelog.
