> Historical diagnostic workflow: v0.7 normal setup uses `scripts/setup_data.py` and a pinned replay manifest. The commands below are for developer investigation of pre-standardized datasets, not routine preparation.

# Filename standardization — v0.5.0

## Scope and provenance

This release reconciles the current checked-in GitHub `main` commit
`ad33421d9eb40085d1c1993b0abd956720a98845` (which predates the filename audit)
with the locally tested v0.4.0 package. It retains the checked-in script and
notebook filenames, `.vscode/settings.json`, and legacy `master.py` stage.
The package does not contain a replacement `.git` directory or any data.

The naming policy preserves physical image bytes, coordinate tokens, raw vessel
class meanings and the four literal JPEG integer tokens (including leading
zeros). Capitalize explicit polarization; add a missing visualization suffix
only with a compatible single-polarization source; replace repeated JPEG Y
suffix only with verified matching source polarization. Format known class
whitespace without reclassifying vessels. Numerical Patch/Patch_Cal multiband
files keep their original polarization-free naming convention. Acquisition XML
uses `Metadata.xml`; `Ship.xml` is unchanged. No new taxonomy, metadata fields or
vessel identifiers are introduced.

## Audit and paired review

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/standardize_filenames.py --audit-only
```

The default audit runs the full ETL phases 2–9 in a fresh output root, verifies
all file paths, native image decoding/hash coverage and strict XML parsing,
then plans portable collision-free filenames. `--from-audit <report-directory>`
reuses a completed v0.4+ report, independently verifies the entire current
source path/size/SHA-256 population, checks proposal/full-audit digests (legacy
v0.4 also reconciles every proposal with the complete audit), and generates
updated review reports. It does not rerun the ETL unless requested. With
`--reuse-etl`, all eight saved checkpoint hashes and current stage receipt
identities must match; incompatible code/configuration/dependencies fail.
This is not a claim that old-code ETL results reflect new quality rules.

```bash
AUDIT="reports/filename_standardization/run-tuf041_0"
python scripts/standardize_filenames.py --from-audit "$AUDIT" --review-jpegs
```

`jpeg_review/` includes 5 pairs/page in two overlapping cohorts:
`inferred_vv_30` (native-content review after inferred VV) and
`native_similarity_67` (all originally flagged native similarity cases).
The cohort labels reference the supplied snapshot; actual counts are driven by
rows in the supplied report. For each, original JPEG and associated Patch_Uint8
TIFF are read locally, SHA-256 checked and displayed with common 0–255 8-bit
grayscale, native aspect, dimensions, suffix provenance, and native nMAE/Pearson
where defined. No pixel data are re-encoded in the dataset. The comparison
manifest records every pair and page. Run **before renaming** if using the old
audit. The actual image binaries are not part of the repository ZIP.

Reports: `filename_summary.json` (complete audit SHA-256, checkpoint hashes),
`filename_audit.csv.gz` (full authoritative population), `filename_proposals.csv`
(compact review of changes/flags), `filename_proposals_acquisition.csv`,
`filename_proposals_uint8_jpegs.csv` (literal token fields and source paths),
`class_variation_review.csv` (observation-level class variations). The full
report separates `filename_confidence` and `association_confidence`; the
original review flags remain visible even if a spelling-only correction is
approved. CSV string tokens preserve leading zeros; read them with `dtype=str`.

## Controlled application

Ensure no concurrent notebook, setup, repair, antivirus-induced modifications
or other writers. Back up local data or retain the immutable downloads and
extraction manifest. Review the approved full gzip audit, then supply its
SHA-256 (not the compact CSV digest). Scope is explicit; `all` includes both
image distributions and acquisition XML. By default defer inferred JPEG
suffixes with content-review flags; `--include-inferred-review` approves them.
Case-only proposals with class/content flags do not imply reclassification or
scientific acceptance. Other unknown review flags and blocked destinations are
not approved. `--consolidate-readme` is optional and independent of image names.

```bash
python scripts/standardize_filenames.py --apply --from-audit "$AUDIT" \
  --approve-sha256 YOUR_REVIEWED_AUDIT_SHA256 --scope all \
  --include-inferred-review --consolidate-readme
```

The preflight verifies every file and the approved digest, re-derives permitted
format changes (including exact preservation of four JPEG tokens), checks
case-insensitive/Unicode path collisions and path lengths. Stage originals
under `rename_work/`, then exclusively publish targets with hard links when
possible or verified exclusive copies otherwise. This two-stage design supports
case-only changes on Windows. No other data should be accessed while a
transaction is in progress. The original files stay staged until a fresh
full ETL verifies the exact final path/hash population, image IDs, observation
and XML record IDs, class/geometry metadata, polarization and source image
links. A complete post-rename audit is generated and actual path/ID mapping is
stored in `applied_image_mapping.csv.gz`; `transaction_plan.json` records all
operations including PDFs. `transaction_summary.json` records success and the
new ETL output root. Ordinary failures roll back; the staging files are not
published if validation fails. Do not use outputs from an uncommitted run.

A hard kill can leave an incomplete private workspace (and temporarily absent
source paths). After confirming no active process and no external modifications,
use `python scripts/standardize_filenames.py --recover-rollback` to verify the
recorded original and published hashes and restore original names. The recovery
operation refuses a committed `verified.json` workspace or ambiguous/mismatched
files. Do not delete `rename_work/` until the outcome is established. If a
publication/rollback failure cannot be recovered safely, preserve the workspace,
plan, original downloads and reports for manual inspection. No filesystem
transaction can guarantee crash-proof rollback under media failure or competing
writers. A cleanup-pending committed run may require manual removal of verified
staging residue. Original downloads are never touched.

For independently scoped follow-up transactions, use the new successful
`post_rename_audit/` report; previous paths have changed. A combined all-scope
transaction minimizes full ETL repetitions. The existing benchmark is not
modified; use a new output root or the successful post-rename ETL output root in
`Finalize_Dataset_Split.ipynb` and `Exploratory_Data_Analysis.ipynb`.

## README consolidation

Consolidate only `ReadMe.pdf` files with identical size and SHA-256 within a
source distribution; refuse differing content. Retain one at the source root
(e.g. `dataset/OpenSARShip_1/ReadMe.pdf`). In the observed source, 41 identical
copies of 1,035,863 bytes become one, intentionally reducing physical file count
from 119,700 to 119,660 (40 duplicates, 41,434,520 bytes). Record original paths
and canonical destination in `reports/documentation_consolidation.json`; the
setup/extraction baseline stays unchanged. Later bugfix/filename runs validate
the manifest and adjusted count. A root-level document is not a scene. Historical
reference-count differences remain advisory with `reference_policy=warn`.

## Research-only quality policy

Physical image counts remain 119,485. Phase 8 adds
`df_image_research_eligibility` with reasons and alternate source IDs. Low-info
JPEGs and single-pixel images are excluded from research selection; shape
mismatch JPEGs are excluded only if the corresponding acquisition Patch_Uint8
is metadata linked, has matching observation/polarization, decodes successfully,
passes hash verification, area >=16, and is not low-information. If no valid
alternate exists, retain and flag the shape case. All other native similarity
review images remain subject to ordinary benchmark quality gates. This policy
is not part of filename renaming or setup. `load_research_images(cfg)` returns
explicitly eligible records; `load_compiled(cfg)` is the unfiltered physical
catalog. The benchmark combines the new flags with its preexisting usability
rules. Default Parquet image and dual-view exports are filtered to usable rows;
pass `include_unusable=True` for diagnostic exports. Task-specific training
samples should use `select_samples()`.

The 14 exact fullwidth-hyphen callsigns are recognized by metadata normalization
as repaired placeholders; their original XML text is preserved. This restores
the specific audit flag, not a semantic change to the generic missing-token
handling already present in v0.4.0.

## Verification limits

The supplied 119,700-row audit and 92,677 candidates were independently replayed:
65,998 acquisition/XML changes, 26,679 standalone JPEG changes, 30 deferred by
default and 41 identical PDF copies. Automated tests use synthetic files and
failure injection. The full SAR image binaries, native Windows filesystem and
actual post-rename full ETL are available only on the researcher's workstation;
no claim that they were exercised locally in this release. Use local testing
before pushing the ZIP contents to the checked-in branch.

For the fully standardized and README-consolidated corpus, use
`--reference-profile standardized_consolidated --reference-policy strict` for a
fresh acceptance audit. The default pre-rename profile is `repaired`. See
[reference capture](reference_snapshot.md) to preserve the verified association
and grouping fingerprints separately from serialized audit/checkpoint hashes.
