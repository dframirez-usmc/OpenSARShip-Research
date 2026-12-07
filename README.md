# OpenSARShip Research

Reproducible data acquisition, conservative structural harmonization, ETL, static benchmark assembly and exploratory analysis for fine-grained vessel classification and geometric parameter estimation. The original archives in `downloads/` are immutable; the research library and notebooks remain read-only with respect to the prepared `dataset/`.

## Quick start (Windows, macOS, Linux)

Use Python 3.11 (recommended) in the existing Conda environment or a new one. Run from the repository root:

```bash
conda create -n opensarship python=3.11 -y
conda activate opensarship
python -m pip install -r requirements.txt
python -m pip check
```

`requirements.txt` installs this package in editable mode plus notebook, Parquet and test extras. All Python dependency declarations are centralized in `pyproject.toml`, including `rarfile`, Pillow, tifffile, imagecodecs, numpy, pandas, scipy, matplotlib, tqdm and Jupyter dependencies. The external 7-Zip executable is not a pip package.

### 1. Install 7-Zip and verify the backend

Install a RAR-capable CLI from <https://www.7-zip.org/> or a platform package manager. Windows normally installs to `C:\Program Files\7-Zip\7z.exe`; manual PATH configuration is unnecessary for this location. On macOS, the official CLI or `brew install sevenzip` may be used. On Linux, choose a `7zip` package or official CLI with RAR support (some distribution builds omit the RAR handler).

```bash
python scripts/setup_opensarship_data.py --check-dependencies
```

The preflight searches PATH and common installation directories on Windows, macOS and Linux, runs the candidate's `i` information command, checks advertised RAR support, and initializes `rarfile` with the exact executable. It adds the verified executable directory to the Python process PATH if missing; no registry, user PATH or shell profile is modified. Each invocation repeats discovery. If installed elsewhere, specify `--sevenzip "C:/Program Files/7-Zip/7z.exe"` (or the appropriate absolute path). An explicit override is authoritative. Failed checks list attempted paths and reasons. Normal ZIP-only extraction does not require the backend; the explicit `--check-dependencies` command tests RAR support. Actual extraction also verifies the archive members. Missing/unusable RAR support prevents publication of a partial dataset.

### 2. Acquire and extract

```bash
python scripts/setup_opensarship_data.py --offline  # omit --offline for missing downloads
```

If any selected original archives are missing and networking is permitted, setup lists them and requests explicit download confirmation (default No). `--yes` explicitly authorizes an unattended download; `--offline` never downloads. Cached archives and dependency-only checks do not prompt.

Default selection: `OpenSARShip_1.zip`, `OpenSARShip_2.zip`, and `OpenSARShip_uint8.zip`. The combined distribution is omitted based on prior ZIP SHA-256 analysis and the researcher's confirmation of RAR checksums. `--sources 1 2`, `--sources uint8`, `--sources original`, or `--sources all` are supported. Explicitly selecting both the combined distribution and split distributions duplicates products. `--checksum-only` only acquires/hashes selected downloads; `--verify-hashes` (legacy alias `--verify-existing`) performs a full on-disk hash reread of the new staged output before publication. `--keep-nested` is a debugging option that retains successfully extracted compressed archives; omit it for the repair workflow.

**All-or-nothing setup:** the destination `dataset/` must be absent or empty. The reports directory must be fresh or contain only download checksum reports and a prior failure diagnostic. All selected archives and their nested ZIP/RAR members are extracted, CRC/size-checked, normalized, hashed and inventoried in `setup_work/`, outside the destination. On any error, an exception is raised and the staging tree is cleaned; no partial dataset is published. After all checks pass, the complete tree is moved into `dataset/` with a single same-volume directory rename (with retries for transient Windows locks). No partial-copy fallback is used. A permanent publication failure is a failure, not a success. Existing nonempty datasets are refused without deletion. Setup is deliberately not resumable: keep downloads, move aside dataset/reports to rebuild. Run one writer at a time. Hard kills/power loss may leave `setup_work/` and/or prepublished reports; inspect and remove stale work only after confirming no setup process is active. The complete dataset is never published in pieces. Filesystem permission failures can prevent temporary cleanup; this is logged loudly. Download files are retained on extraction failure.

Known source SHA-256 matches additionally require the observed reference population counts (87 nested products and 119,700 files for the default selection); unknown source versions are warned about, not rejected solely for differing from the locally observed hashes. All actual archive members are still verified. The locally recorded hashes are not publisher-authenticated signatures.

### 3. Structural repairs

```bash
python scripts/bugfix_opensarship_files.py --audit-only  # optional preview, no dataset changes
python scripts/bugfix_opensarship_files.py               # apply safe corrections
```

Run only after complete setup, before opening the notebooks. The script audits every TIFF/PNG/JPEG candidate and XML document before applying changes. It identifies TIFF/BigTIFF, PNG and JPEG using binary signatures, validates decoding with native TIFF arrays or Pillow, and fixes only mismatched extensions when the destination is unoccupied. Image stems, pixels, byte hashes, class labels and directory structure are unchanged. Unknown/corrupt/oversized images, missing codecs and path collisions are flagged; files are never dropped or re-encoded. No semantic taxonomy or observation reconstruction is added here.

The XML stage reuses the previously vetted ShipList repair logic: terminal `<\ShipList>` correction, bounded escaping of malformed scalar leaf text, strict reparsing and ship-record count conservation. Explicitly declared Chinese encodings (GB2312/GBK/GB18030/Big5 variants) can be transcoded losslessly if normal parsing fails and decoding round-trips exactly. Valid XML is not rewritten. The exact observed legacy callsign byte sequence `A3 AD 20 A3 AD` is reversibly transcoded from GB2312 to UTF-8 within `Callsign` only; the selected interpretation and exact byte edits are recorded. Other ambiguous malformed text bytes are preserved for review by default; `--allow-lossy-xml` explicitly authorizes the old targeted U+FFFD substitutions only in known textual fields. It never guesses a numeric value, invents fields, translates Chinese text, changes filenames, or uses a recovery-mode parser. Original modified XML files are backed up in one ZIP outside the dataset; exact before/after hashes and repair events are reported. Changes are individually safe, not an all-or-nothing transaction across the repair pass. Interrupted repairs can leave already-applied fixes; see the operation journal and rerun after reviewing. No concurrent writers.

Exit status: `0` means processing completed without unresolved defects; `2` means inspection completed but at least one defect remains for review; other failures raise an exception. Read `fix_summary.json`, `xml_audit.csv` and `image_audit.csv.gz` before continuing. A preview may return 2. If you deliberately authorize the prior lossy XML behavior after reviewing the audit:

```bash
python scripts/bugfix_opensarship_files.py --allow-lossy-xml
```

No new XML fields or dataset JSON metadata are created. Reports are external audit artifacts. Each fix invocation gets its own compact run directory in `reports/structural_fixes/` so previous audit evidence is not overwritten.

### 4. Metadata-driven filename standardization and review

```bash
python scripts/standardize_filenames.py --audit-only
```

Run after structural repairs have zero unresolved defects. The default is read-only and invokes the full ETL (inventory through population). It verifies all three nonredundant source roots. Existing v0.4 or later audit reports can be reused without a new ETL: every source path, file size and SHA-256 is rechecked. Generate the two JPEG review cohorts from an existing report before renaming:

```bash
AUDIT="reports/filename_standardization/run-tuf041_0"  # use your actual audit directory
python scripts/standardize_filenames.py --from-audit "$AUDIT" --review-jpegs
```

The command writes new compact reports and paginated native-aspect grayscale JPEG/TIFF pairs (actual local pixels, shared 0–255 scale). For a verified, unchanged, same-code ETL checkpoint set, add `--reuse-etl` to `--from-audit`. Old-code checkpoints are deliberately not reused as current results; prior source audits can still support a reviewed rename transaction.

Apply only after reviewing the audit and closing notebooks/other writers. Copy the approved full **gzip audit** SHA-256 (not the compact proposal CSV hash) from the new summary or compute it with `sha256sum "$AUDIT/filename_audit.csv.gz"` and compare to the reviewed copy. Supply the exact hash:

```bash
python scripts/standardize_filenames.py --apply --from-audit "$AUDIT" \
  --approve-sha256 YOUR_REVIEWED_AUDIT_SHA256 --scope all \
  --include-inferred-review --consolidate-readme
```

`--scope acquisition`, `--scope uint8`, `--scope documentation` and `--scope all` separate approval scopes. Without `--include-inferred-review`, inferred suffixes with a native-content review flag are deferred (30 in the supplied audit); class-variation flags do not block spelling-only changes. `--consolidate-readme` optionally retains one identical ReadMe per source root, with duplicate provenance. No images are deleted or re-encoded. Original files are staged outside `dataset/`; all selected changes are published exclusively and a fresh full ETL verifies the actual path/hash population, image identifiers, original observation and XML record associations and source-image links before commit. Ordinary errors roll back the transaction. After a hard interruption, preserve `rename_work/`; after verifying there are no concurrent writers, `python scripts/standardize_filenames.py --recover-rollback` restores a recorded uncommitted transaction. A verified transaction is already committed. See [filename standardization policy and reports](docs/filename_standardization.md).

Exit code 2 indicates review/deferred records, not a failed audit. Use the post-rename audit from a successful transaction for subsequent scopes; the pre-rename audit no longer matches current paths. Original downloads, setup baseline and all old repair reports remain immutable.

### 5. Research library and notebooks

```bash
python -m pytest -q
jupyter lab
```

Open `notebooks/Finalize_Dataset_Split.ipynb`. Defaults use the repository's `dataset/` and `outputs/consolidated_v6/`; edit paths if launched elsewhere. All three nonredundant sources are required for the original research ETL and benchmark. The setup script's subset option is not a promise that a subset supports this full research workflow. `RunConfig` auto-detects the complete normalized underscore layout or falls back to the legacy hyphen layout; explicit `dataset_paths` is supported. The previous canonical dataset keys remain unchanged. The uint8 directory capitalization/underscore changes are reversed only when reading the known source class labels, not as a new taxonomy.

```python
from pathlib import Path
from opensarship import RunConfig, run_etl, build_benchmark
cfg = RunConfig(data_root=Path("dataset"), output_root=Path("outputs/consolidated_v6"))
compiled = run_etl(cfg)
benchmark = build_benchmark(cfg, seed=42, test_observations=1212)
```

Open `notebooks/Exploratory_Data_Analysis.ipynb` using the same output root. Do not reuse the old checkpoint root after fixing XML or changing image extensions. The former in-memory XML repair flags now describe the current on-disk input; physically repaired XML may parse strictly and reference counts will differ. Original repair provenance remains in the external audit and backup. Reference comparisons are advisory by default (`reference_policy="warn"`); choose a named `reference_profile` independently of measured results. Mandatory structural checks are unchanged. Re-evaluate association/observation counts and the new split against the prior research results rather than claiming the split is identical. No new taxonomy, metadata enrichment, publication pipelines or benchmark optimization methods are introduced in this release. The phase-8 research eligibility table excludes single-pixel/low-information JPEGs and unusable decoded/hash-failed images. Shape-mismatch JPEGs remain associated with their original observation and source-image link; alternative crops are retained and flagged, not excluded merely for differing dimensions. `load_research_images(cfg)` returns the explicitly filtered catalog; `load_compiled(cfg)` retains all physical records. Benchmark `flag_image_usable` incorporates these exclusions; default Parquet image/dual-view exports contain usable rows only (`include_unusable=True` retains the diagnostic population). Set the notebook output root to the successful transaction’s `etl_output_root` to reuse its newly verified ETL.

## Setup and repair artifacts

```text
scripts/setup_opensarship_data.py
scripts/bugfix_opensarship_files.py
scripts/standardize_filenames.py
src/opensarship/                     # prior research library
notebooks/                           # two prior research notebooks
reports/
  download_checksums.csv
  download_checksums.sha256
  nested_archive_checksums.csv
  directory_normalization.csv
  extraction_manifest.csv.gz         # replaces archive_receipts_v1_4/
  dataset_inventory.csv              # original normalized extraction baseline
  dataset_inventory_summary.json
  structural_fixes/run-.../
    image_audit.csv.gz
    xml_audit.csv
    xml_originals.zip                # only when XML repairs are applied
    applied_repairs.csv              # apply runs, not audit-only runs
    dataset_inventory.csv            # post-repair inventory
    fix_summary.json
  filename_standardization/run-.../
    filename_summary.json
    filename_proposals.csv           # compact review
    filename_proposals_acquisition.csv
    filename_proposals_uint8_jpegs.csv
    filename_audit.csv.gz            # full authoritative audit
    jpeg_review/                     # optional comparison sheets and manifest
    post_rename_audit/                # apply runs, after full ETL
    applied_image_mapping.csv.gz     # actual old/new IDs and associations
    class_variation_review.csv
```

The old per-archive receipt folder made resumable extraction possible after nested ZIP/RAR deletion. It also stored each original archive member path, normalized path, size and SHA-256. Those details are valuable for reproducibility, but individual JSON files are no longer necessary because the new setup rebuilds transactionally. One compressed `extraction_manifest.csv.gz` preserves the same core lineage. Keep this file and the repair reports for research; they are not runtime data products for ordinary consumers. The original baseline is not overwritten by the repair script.

Repository version: **0.5.0**. Source baseline: GitHub `main` commit `ad33421d9eb40085d1c1993b0abd956720a98845`, reconciled with the researcher-tested v0.4.0 package. The checked-in branch predates v0.4.0. Preserve the checked-in notebook names, VS Code settings, and legacy master stage. This ZIP is a local-test release, not a remote commit or a replacement Git history. Generated downloads, dataset, reports, work and output directories are ignored.

## Version 0.2.0 — Notebook 1 usability revision

Use a **new output root** (`consolidated_v2`) for this version. Existing 0.1.0 outputs and frozen split locks are not modified or silently migrated. Checkpoint directories now use meaningful names (`inventory`, `xml_audit`, `metadata`, `association`, `redundancy`, `compiled`, `characterization`, `population`, `benchmark`, `visualization`). Compiled tables replace the former master tables: `df_compiled`, `df_compiled_images`, and associated `compiled_*` columns. The deprecated `load_master` helper is available only as a table-name compatibility alias for new checkpoints; it is not a migration utility. Legacy numeric lineage keys and the original notebook filenames remain internally for provenance.

### Configuration

```python
cfg = RunConfig(data_root=DATA_ROOT, output_root=OUTPUT_ROOT,
                reference_policy="warn", export_csv=False,
                progress_bars=True, color_logs=True)
```

- `reference_profile="standardized_consolidated"` (research default): fully standardized dataset with one identical source-level README. Other profiles are `original`, `repaired`, and `standardized` (without README consolidation). The filename audit CLI defaults to `repaired` for pre-standardization inputs. Full approved rename transactions select the expected post-transaction profile from the requested operation.
- `reference_policy="warn"` (default): reference deviations are reported as REVIEW; structural checks still have to pass. `"strict"` rejects differences from the documented snapshot. `"off"` skips reference comparisons only.
- `export_csv=False`: retain all checkpoint audit tables and manifests but omit duplicate CSV exports. `True` enables legacy CSV output. This setting is included in checkpoint identity; choose it before running.
- `progress_bars=True`: tqdm is used for filesystem traversal, XML replay/audit, content hashing, image decoding, JPEG comparisons, dual-view assembly and checkpoint writing. Some long vectorized operations cannot report a true percentage. They have elapsed-time stage messages; the MILP also has a dedicated elapsed-time heartbeat, not a fabricated completion estimate.
- `color_logs=True`: green PASSED, yellow REVIEW and red FAILED via ANSI terminal/notebook output. Set `False` for plain text logs.

### Reference snapshot versus structural integrity

`validation.py` preserves the original notebook-derived reference counts and adds named cleaned-data profiles based on the successful v0.5.0 transaction. See [reference snapshot capture](docs/reference_snapshot.md) for the observed counts and portable association/hash verification workflow. Selected reference metrics cover file inventories, representations, observations, XML repairs, metadata availability, image associations, redundancy, identity candidates, and image/label quality. For example, 4,027 source TIFFs lack standalone JPEG counterparts in the reference snapshot; this is a known subset relationship, not an incomplete required representation. The original reference also contains 31 repaired XML files, 1,449 observations without complete AIS geometry, and 1,273 without complete MarineTraffic geometry. Such defects are reported rather than erased. Corrected or alternate releases may have different counts; a match is not proof of identical contents. The pipeline retains read-only inputs, native file hashes, checkpoint integrity and split leakage checks.

Load audit tables without creating CSV files:

```python
from opensarship import load_tables
inventory = load_tables(cfg, "inventory", names=["df_inventory_reference", "df_inventory_readiness"])
print(inventory["df_inventory_reference"].to_string(index=False))
```

The fixed TEST target remains 1,212 by default. The original objective, eligibility, TRAIN class reservation, protected component grouping and seed remain unchanged. A different release may require an explicit different TEST target or further schema adaptation; no constraint is silently relaxed. Review the reported solver status and gap; the solve time limit excludes problem construction and downstream analysis.

## Repository organization

```text
src/opensarship/
  pipeline.py           # public orchestration, checkpoints, samples, EDA
  storage.py            # typed compressed JSON and optional Parquet export
  quality.py            # bounded score and legacy optimization weights
  selection.py          # reusable MILP objective and constraints
  products.py           # reusable Sentinel-1 product parser
  xml.py                # shared strict XML audit/repair parser
  runtime.py            # progress bars, logging and display isolation
  validation.py         # reference counts and structural checks
  stages/
    inventory.py        # 01–02: file and scene discovery, filename parsing
    xml_audit.py        # 03: XML repair and metadata schema audit
    metadata.py         # 04: raw and normalized ship/acquisition metadata
    association.py      # 05: metadata/image joins
    redundancy.py       # 06: content, identity, canonical groups and constraints
    compiled.py           # 07: observation and image compiled tables
    characterization.py # 08: native decoding, radiometry and sampling geometry
    population.py       # 09: taxonomy, support, statistical EDA
    benchmark.py        # 10: optimized fixed partition, task eligibility, baselines
    visualization.py    # 11: publication figures and read-only inspection
notebooks/              # two thin research entry points
tests/                  # local automated checks (no source archive required)
docs/                   # methods, data dictionary and original source mapping
```

The internal stage modules intentionally retain the original vetted procedural algorithms and cell ordering. The public functions execute each in a fresh Python namespace rather than sharing a mutable notebook kernel. This remains a conservative consolidation: low-level functions remain inside stage modules where they rely on stage-local state. Do not directly import/run internal stage modules; use the API. The modules are ordinary Python source, not serialized notebooks or dynamically downloaded code.

## Output and reproducibility

Each stage writes a typed, gzip-compressed JSON checkpoint (`opensarship_<stage>.json.gz`) and a compact JSON manifest. The original detailed audit DataFrames remain in the checkpoint. CSV exports are disabled by default; set `export_csv=True` to restore them. Each contains a header and one JSON record per DataFrame; exact dtype/index/tuple restoration is checked by the migrated stage validations. These are data-only files, with no pickle loading or writing. Use `load_tables(cfg, "inventory", names=[...])` or `load_benchmark(cfg)` rather than `pd.read_json` directly. CSVs are for human inspection, not lossless reloads. Checkpoints can contain absolute paths, so keep dataset and output roots stable. JSON is larger and slower than native Parquet on some workloads; only the selected tables are reconstructed by the reader. A full source run still requires substantial local disk and RAM, especially when loading the full image inventory and raw XML tables.

Optional flat Parquet files for analytical consumers (requires PyArrow):

```powershell
python -m pip install -e ".[parquet]"
```

```python
from opensarship import export_benchmark_parquet
paths = export_benchmark_parquet(cfg)
```

Mixed object columns are encoded as tagged JSON strings and listed in a schema sidecar. Numeric and ordinary text columns remain native. The typed checkpoint remains authoritative. Parquet export is optional and not used by either notebook. The dependency was unavailable in the development sandbox; test on your workstation before relying on it.

Each completed stage receives a receipt containing code fingerprints, software versions, config, parent hashes, and checkpoint hash. The static split lock records exact TEST observation IDs, the configuration and ancestor hashes, solver status and gap. A rerun verifies receipts and reuses completed artifacts; it refuses to silently replace a completed stage if code/config changes. Use a **new output root** for intentionally changed policies or a new source dataset snapshot. A fixed random seed is not a guarantee of the same MILP incumbent across solver versions/time limits; the persisted lock is the reproducibility authority. Source data are assumed immutable when resuming; source hashes are checked during original image/XML processing and when raw figures read selected images, not a full rescan on every cache hit. Use one writer at a time per output root. Do not use Python `-O` because the migrated research validations use assertions.

The publication figures are PNG/PDF/SVG at 16:9 in `visualization/figures_v3`, with a manifest and analysis tables. population and benchmark figures are generated without displaying them during ETL/assembly; Notebook 2 can display the saved artifacts. Old files from rerendering may remain in the figure folder; the current manifest is authoritative. The earlier frozen stages are read-only during EDA.

## Static benchmark

Default 1,212 TEST observations and, on the original 15,697-observation population, 14,485 TRAIN observations. All records remain in the global split; task-specific eligibility and image quality flags control actual training inputs. Optimization uses SciPy MILP, with exact TEST size, class reservation in TRAIN, usable grayscale and accepted identity for every TEST component member, and candidate-vessel/canonical/exact-content group separation. It prioritizes subtype coverage, secondary taxonomy coverage, annotation quality and mild dataset/product/subtype balance. **Not acquisition-disjoint**, and candidate vessel IDs are not verified physical identity. The quality-enriched TEST set is not a random population sample. No dedicated validation set is created. Create any model-tuning validation partition only from TRAIN, using group constraints.

The 0–10 display score divides the original signed weights by 2 and clips negative results to zero. `test_metadata_quality_score_legacy` retains the signed original values and is used internally in the unchanged optimizer objective (divided by 20). High-quality flag and hard eligibility remain unchanged. The score is not a probability and AIS/MarineTraffic agreement is not independent ground truth. See [research methods](docs/research_methods.md) for details and caveats.

## Future VQA / ML

```python
from opensarship import select_samples
train = select_samples(benchmark, split="train", task="mt_subtype_supported",
                       representation="Patch_Uint8", polarization="VV")
test = select_samples(benchmark, split="test", task="ais_length",
                      representation="Patch_Uint8", polarization="VV")
```

The task manifest enumerates valid task names and target columns. Every question, augmentation, representation and polarization of an observation must inherit its frozen split. Never use filenames, labels, AIS dimensions, annotation-derived crop size or other target-derived metadata as uncontrolled model features. Crop size is a potentially strong shortcut, and geometric baselines quantify its predictive information. No VQA question generation or VLM training is implemented yet.

## Verification status

The full archives are not supplied here. Automated tests use synthetic DataFrames and selected algorithm checks; mandatory structural assertions remain, with reference population assertions separated from integrity checks. Original outputs and counts are reference values, not newly measured results. See `docs/validation.md` for test coverage and local acceptance checks. The original papers and dataset archives are intentionally not included in the repository; confirm research-use terms and choose a code license before public redistribution.

## References

- Huang et al., *OpenSARShip: A Dataset Dedicated to Sentinel-1 Ship Interpretation*, IEEE JSTARS 11(1), 195–208 (2018). [DOI](https://doi.org/10.1109/JSTARS.2017.2755672), [IEEE](https://ieeexplore.ieee.org/document/8067489/).
- Li et al., *OpenSARShip 2.0: A Large-Volume Dataset for Deeper Interpretation of Ship Targets in Sentinel-1 Imagery* (2017). [IEEE](https://ieeexplore.ieee.org/document/8124929/).
- [OpenSAR project](https://opensar.sjtu.edu.cn/project.html) · [Data and codes](https://opensar.sjtu.edu.cn/DataAndCodes.html).
