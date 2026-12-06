# Changelog

## 0.4.0 — Lossless XML completion and filename audit

- Added exact, reversible GB2312 callsign placeholder repair with strict validation and existing byte-level provenance.
- Adopted confirmed stable script names `setup_opensarship_data.py` and `bugfix_opensarship_files.py`.
- Added `standardize_filenames.py`: fresh full ETL, collision-aware metadata-backed filename proposals, old/new image IDs, class-variation review, and no apply operation.
- Added parser compatibility for known whitespace-formatted class labels and explicit single-polarization JPEG groups, without semantic label changes.
- Preserved historical reference gates and original scientific methods; use fresh notebook output root `consolidated_v4`.
- Baseline reconstructed from the prior delivered ZIP and patch; GitHub HEAD and subsequent notebook renames were unavailable for verification.

## 0.3.0 — Structural harmonization

- Integrated stable setup and repair scripts into the consolidated 0.2.0 research repository.
- Added required RAR dependency and executable preflight, selected-source transactional extraction, compressed provenance manifest and reference population checks.
- Added image binary format inspection and byte-preserving extension corrections, conservative XML repair and original XML backup, audit-only mode and explicit lossy-text opt-in.
- Preserved prior research library and both notebooks; adapted source-directory resolution and original uint8 label spellings. New notebook output root avoids stale checkpoints.
- Added failure-injection, format and XML tests, and Windows/macOS/Linux CI matrix.
