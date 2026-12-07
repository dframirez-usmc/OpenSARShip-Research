# OpenSARShip Research

Reproducible preparation, metadata ETL, and frozen experimental dataset assembly for OpenSARShip. The supported physical corpus consists of OpenSARShip 1, OpenSARShip 2 and standalone uint8 JPEGs. All three original ZIP archives are required. There is one canonical prepared dataset, not a user-selected subset.

## Install

Use Python 3.10 or later (3.11 recommended) and a fresh Conda environment. Install a RAR-capable 7-Zip CLI from <https://www.7-zip.org/> or your OS package manager. The library searches PATH and standard Windows/macOS/Linux installation locations. RAR extraction requires the actual RAR handler, not merely the package name. A normal Windows installation at `C:\Program Files\7-Zip\7z.exe` needs no manual PATH edit.

```bash
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
```

## Normal workflow

```bash
python scripts/setup_data.py
python scripts/harmonize_taxonomy.py  # optional supplementary vessel labels
python scripts/split_dataset.py
```

The first command always checks all three required original ZIPs against pinned SHA-256 hashes. It prompts before downloading missing or corrupt archives, retains the ZIPs under `downloads/`, and writes `downloads/download_checksums.csv` and `downloads/download_checksums.sha256`. A rejected download leaves the existing dataset unchanged. These checksums were measured on the researcher's original downloads, not independently published by the institution.

The command then counts the physical files and verifies every expected relative path, byte size and SHA-256 against the checked-in preparation manifest. A complete canonical corpus is reused without extraction or renaming even if additional regular files or directories exist. Extras are listed separately in `reports/preparation/run-*/initial_dataset_validation.json`, left in place, and excluded from the scientific source inventory. Counts alone never establish integrity: an extra file could conceal a missing or corrupted expected file.

If an expected path is missing or altered, build a complete replacement privately. Preserve the entire previous tree (including modified files, new annotations, and unrecognized files) under `labels/recovered_datasets/run-*/dataset/` on successful replacement; roll it back on ordinary scientific-validation failure. The backup is not an active label dataset, and is never automatically deleted. This may require space for a second complete corpus. Use exclusive access; close notebooks and other dataset writers. Preserve `prepare_work/` after abrupt interruptions and inspect its publication journal before recovery. Symbolic links, junctions, and nonregular entries encountered during the complete physical audit cause a safe failure instead of being followed or deleted.

The workflow repairs binary extensions and XML, replays the already-approved filename and README operations against exact verified source bytes, and runs one final eight-stage scientific ETL on canonical paths. It verifies all 119,660 file paths/hashes, stable image associations, strict population checks and the committed scientific reference JSON. It reuses compatible final ETL checkpoints only after verifying the actual canonical dataset and checkpoint lineage. The reviewed reference is required and cross-checked against the preparation manifest.

The second command invokes the same preparation library if needed and creates/reuses the existing fixed 1,212-observation TEST benchmark (seed 42, solver limit 120 seconds). It does not alter the original experimental methods. Related representations stay in protected observation/vessel/content groups. A full acquisition-disjoint split remains infeasible under the previously observed strict grouping; the existing benchmark protocol is not an acquisition-disjoint guarantee.

Optional setup flags are limited to `--yes` (authorize missing/corrupt archive downloads without prompting), `--offline` (forbid network download) and `--sevenzip PATH` (override automatic discovery). No flags are needed to select the canonical destination. No source subset is supported by the normal workflow.

## Notebooks

The same public APIs are used by scripts and notebooks:

```python
from pathlib import Path
from opensarship import prepare_dataset, split_dataset, load_compiled, load_research_images

root = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
config = prepare_dataset(root)
compiled = load_compiled(config)
df_observations = compiled["df_compiled"]
df_images = load_research_images(config)
# When ready to construct the experimental split:
config, benchmark = split_dataset(root)
```

- `notebooks/Setup_Data.ipynb`: prepare and inspect the canonical catalog.
- `notebooks/Finalize_Dataset_Split.ipynb`: prepare/reuse and assemble the frozen benchmark.
- `notebooks/Exploratory_Data_Analysis.ipynb`: load the frozen benchmark and render publication figures; no automatic splitting.

The physical catalog includes 119,485 images and 15,697 observations. The image-level policy retains shape-mismatch alternate crops and excludes six single-pixel files (119,479 eligible files). All 15,697 observations still have at least one image-level eligible representation because two larger RGB renderings exist for the degenerate native observation. The benchmark separately rejects that observation for predictive use. Task-specific filters may reduce populations further.

## Reference capture and reset

The reviewed reference `docs/reference_snapshots/standardized_consolidated.json` is included and must not be overwritten. The exact canonical file inventory matches the pinned preparation manifest. For a fresh preparation run, the final scientific comparison is in `reports/preparation/run-*/scientific_validation.json`; `initial_dataset_validation.json` records canonical verification and all extra paths. See [reference capture](docs/reference_snapshot.md) for provenance and explicit comparison.

`reports/` and `outputs/` are reproducible work products, but archive the original repair and rename provenance, approved audit/checkpoints, and any existing frozen split lock and benchmark outputs before deleting them if exact historical reproducibility matters. Keep all three original ZIPs, the canonical dataset, the reviewed reference files and `labels/`. Never discard unfinished transaction workspaces blindly.

## User additions and labels

`labels/` is a separate local workspace for supplementary metadata and task-specific annotations. Its contents (except its README) are ignored by Git and are not automatically ingested. The optional v0.9.0 taxonomy enrichment creates a versioned source-preserving JSON product; see [Vessel taxonomy harmonization](docs/vessel_taxonomy.md). Prefer this directory for new JSON, CSV, Parquet, and related data products. Arbitrary additional files in `dataset/` are tolerated when all expected files are intact; these additions do not enter the canonical ETL or alter the approved fingerprints. See [labels/README.md](labels/README.md) for the storage convention.

For a read-only physical verification from Python, without downloads or ETL:

```python
from opensarship.preparation import audit_dataset
result = audit_dataset(root)
assert result['canonical_complete']
```

This checks the expected file paths and byte hashes and lists extras, but does not validate the original ZIPs or scientific ETL. The normal `setup_data.py` workflow validates all of those.

## Repository layout

```text
scripts/                     # thin CLI entry points
src/opensarship/              # shared preparation, ETL, benchmark and diagnostics
notebooks/                   # same public library entry points
docs/                        # scientific methods and versioned references
labels/                      # local supplementary data and recovered datasets
```

The primary setup API is `opensarship.preparation.prepare_dataset`. The earlier repair and filename-audit scripts remain developer diagnostics; normal setup no longer depends on previous reports or manually selected stages. Do not use them to change the already canonical dataset.

- [Preparation workflow and invariants](docs/preparation_workflow.md)
- [Structural repair provenance](docs/structural_harmonization.md)
- [Filename standardization policy and diagnostics](docs/filename_standardization.md)
- [Scientific reference capture](docs/reference_snapshot.md)
- [Research methods](docs/research_methods.md)
- [Validation](docs/validation.md)

Supplementary JSON metadata, revised taxonomy, and new task-specific label generation are intentionally not implemented in this release. They require defined schemas and approved scientific policies. Keep them separate from immutable source preparation and key them by stable observation IDs.
