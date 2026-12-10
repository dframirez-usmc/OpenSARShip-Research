# v0.12.0 — Layout consolidation and acceptance

Baseline: accepted v0.11.1 at commit 283689627c8e624e5248379dbcb780f8cf306f0c. Canonical file-inventory digest: 1ae1fa494d810d091c41a23be151843aa3c199bf8bc406ee33a000c1b43bf810. No changes to pinned manifests, raw measurement semantics, identity policies, class mappings or benchmark objective.

## Layout

- downloads/: original three archives; unchanged.
- dataset/: exact golden source tree. Only setup may publish a replacement, after staged validation; later workflows fail closed.
- enhancements/metadata/: versioned metadata products. Current versions are vessel taxonomy 0.2.2 and observation reconstruction 0.1.2. The schema keys retain taxonomy terminology to avoid a needless data-contract rewrite.
- enhancements/outputs/: ETL, benchmark and EDA products.
- enhancements/sentinel1/: proposed location for complete SAFE archives and related derived products (not implemented).
- archived/recovered_datasets/: prior complete dataset trees.
- reports/: operational logs, preparation audits and transaction evidence, not research datasets.
- docs/: checked-in policies, reference manifests and historical methods.

Setup migrates known legacy labels/metadata and labels/recovered_datasets directories by same-volume rename, refusing destination collisions and unfinished metadata publication. Unrecognized legacy files remain untouched. Old outputs/ are not moved automatically because their checkpoints encode absolute paths. Preserve them until exact split membership has been imported and confirmed. Manually archive remaining labels and old outputs/reports after acceptance, not before. Do not remove source downloads, references, repair evidence or unfinished transaction journals. Setup refuses extras in a verified source tree; relocate user files explicitly outside dataset/ and retry.

## Ontology versus taxonomy

A taxonomy is a classification hierarchy. The two vessel type schemes remain source-specific taxonomies. The broader observation graph defines entities, relationships, attributes, units and evidence policies; it is an ontology-like conceptual model, not yet a formal OWL/RDF ontology. Retain existing schema keys and policy filenames. A formal ontology can be added separately without changing class IDs or scientific data.

## Local testing

Use a clean branch checkout or overlay with explicit tracked-file removals. Do not delete generated data. Close notebook kernels and other writers; preserve a backup of your old frozen lock and full metadata products.

    python -m pip install -r requirements.txt
    python -m pip check
    python -m pytest -q
    python -m compileall -q src scripts
    python scripts/setup_dataset.py --offline
    python scripts/setup_dataset.py --offline
    python scripts/build_enhancements.py --offline
    python scripts/build_enhancements.py --offline
    python scripts/experimental_split.py

Require 119,660 files, 119,485 images, 15,697 observations, 174 XML documents, all eight ETL stages and four reference fingerprints matching the committed reference. First setup rebuilds ETL under the new path; source files must remain byte-identical for a previously accepted dataset. Second setup must show Steps 1–4 and skip reprocessing.

Expect 1,481 AIS completions, 1,060 MT completions, 175 disagreements, 352 recovered static values including 61 MT widths. Repeat enhancement must verify existing products byte-for-byte. Verify old version artifacts remain intact.

If exactly one historical TEST membership is found under outputs/prepared or enhancements/outputs/prepared, the new benchmark imports and revalidates it. If multiple distinct memberships exist, use:

    python scripts/experimental_split.py --import-lock PATH_TO_APPROVED_STATIC_SPLIT_LOCK.json

If no historical lock is found, the existing solver will create a new split (do not mistake this for preservation). Check 1,212 TEST / 14,485 TRAIN, exact TEST IDs against the prior lock, zero prohibited overlap and successful feasibility checks. Keep prior locks. Inspect EDA in Exploratory_Data_Analysis.ipynb. Do not run concurrent writers.

## Return for acceptance

Return the latest preparation initial/final dataset validation and scientific validation JSON, the second-run console log, both enhancement summary/manifest JSON pairs, and the old/new frozen split lock files plus split feasibility and leakage reports. Do not send the full dataset.

## Removed tracked entry points

scripts/setup_data.py, scripts/split_dataset.py, scripts/harmonize_taxonomy.py, scripts/reconstruct_observations.py, scripts/bugfix_opensarship_files.py, scripts/standardize_filenames.py, scripts/capture_reference.py; notebooks/Setup_Data.ipynb, notebooks/Finalize_Dataset_Split.ipynb, notebooks/Harmonize_Vessel_Taxonomy.ipynb, notebooks/Reconstruct_Observations.ipynb; labels/README.md. Shared repair and scientific library modules remain.

## v0.14 final product boundary

New split exports are written to `outputs/experimental_split/` and VQA to `outputs/vqa/`. Both are immutable, manifest-addressed products. Split exports include an exact copy of the frozen lock. As of v0.15 setup automatically moves verified historical manifest-addressed task products to the corresponding outputs family. Conflicting destinations are refused; duplicate identical products are left alone. Legacy outputs/prepared trees are archived unchanged after successful setup, while active prepared checkpoints remain in their existing path. The tool rebuilds incompatible receipts rather than editing historical absolute-path provenance. Downstream cleanup targets developmental final products; archive any products of interest before deletion.


## Portable fingerprints versus local receipts

Canonical file inventories hash relative paths and file bytes, and scientific reference digests hash explicitly selected, sorted columns. These are portable and unaffected by relocating the repository or fixture directory if the underlying bytes and logical records match. Local ETL receipts bind absolute data/output paths, dependency versions, code and parent checkpoint byte hashes. Relocation can invalidate receipt reuse and serialized checkpoint hashes. Split/VQA manifests and Parquet files may inherit local-path-dependent fields or upstream checkpoint hashes; do not claim their raw-byte digests are machine-independent. Publish a separate portable logical fingerprint for final release products before declaring them golden. v0.15 moves the four tracked reference files to tests/reference_snapshots with identical Git blob IDs.
