# Structural harmonization release notes (0.3.0–0.4.0)

## Observed input baseline

The supplied successful v1.4 extraction reports record 3 primary archives, 85 nested ZIPs, 2 nested RARs, 119,700 files, 452 directories and 3,615,669,653 bytes. Extension-based counts: 73,446 `.tif`, 19,360 `.png`, 26,679 `.jpg`, 174 `.xml`, 41 `.pdf`. The RARs add 728 and 764 files. Maximum path length 202 UTF-16 units, no remaining ZIP/RAR archives and no reported errors. These are observed on the user's workstation, not from running this release. Source reference hashes are in `scripts/setup_opensarship_data.py`.

## Scope and invariants

- Setup stages every selected source outside the dataset destination, verifies member sizes and CRCs where available, compares all retained paths/sizes, and only publishes after all operations succeed. The optional full rehash rereads all retained files. SHA-256 and original member names remain in one compressed manifest. A failed run does not remove original downloads or an existing nonempty dataset.
- Image repairs change only incorrect extensions. Exact SHA-256 is verified before and after each move; names used by the original filename parser are preserved. Portable case/Unicode collision detection prevents accidental merges. Both native TIFF precision and original compressed JPEG/PNG bytes are retained. No pixel-level scientific correction is attempted.
- XML repairs reuse the bounded prior rules, with byte-level edits rather than whole-document reserialization. Known explicit Chinese encodings can be recovered losslessly. The exact observed callsign placeholder `A3 AD 20 A3 AD` is reversibly transcoded as GB2312 within the `Callsign` field. All other ambiguous bytes require opt-in for the prior textual replacement policy. Original XML bytes are archived and the repair journal records hashes. XML originals are outside dataset. No annotation schema changes.
- The original ETL must be rebuilt from the normalized/fixed dataset using a new checkpoint directory. The historical raw-reference counts are retained, and repair counts may change because the same repairs are now physical rather than in-memory. The current repair audit is the authoritative historical record of physical corrections. All existing research structural gates remain in force.

## Validation and limitations

The test suite includes synthetic nested ZIP and genuine stored RAR4 fixtures, simulated backend availability, corrupt nested archives, normalization conflicts, missing dependencies and downloads, injected publication failure, byte-preserving image extension corrections, collision protection, malformed XML syntax, explicit GB18030 recovery, opt-in lossy textual repair, and normalized source-layout configuration. The prior tests remain included. GitHub Actions has an OS matrix for Windows/macOS/Linux; executing CI is the user's responsibility. This release has not been run against the actual 3.6 GB extracted dataset or a real compressed RAR backend in this environment. The actual image/XML repair counts must be measured locally. Full atomicity across OS crashes or malicious concurrent filesystem writers is outside the guarantee; the publication operation is a single directory rename, not a partial tree copy. No existing dataset is deleted by setup. On ordinary extraction exceptions, the private staging tree is cleaned and the exception propagates; a permission-locked work directory may require manual cleanup.

## Intentional deferrals

Filename standardization is now a separate read-only audit; no actual stem renames are applied. No vessel taxonomy changes, new metadata fields, observation-centric reconstruction changes, Sentinel-1 metadata enrichment, OSSDD transfer, new benchmark objectives or HuggingFace/Kaggle packaging. Investigate unresolved defects and verify association integrity before extending the dataset.

## v0.5.0 compatibility

The repair script continues to preserve every image and XML file. It uses
`tqdm` progress bars, recognizes the explicit README consolidation manifest
when checking the original setup count, and refuses to operate with an
unfinished rename workspace. The metadata-stage callsign placeholder flag now
covers both the earlier lossy token and the exact fullwidth-hyphen form; no
additional XML rewriting is needed. See `filename_standardization.md` for the
independent, optionally applied rename transaction and research-use exclusions.
