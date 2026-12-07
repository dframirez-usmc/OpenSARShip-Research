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
python scripts/split_dataset.py
```

The first command always checks all three required original ZIPs against pinned SHA-256 hashes. It prompts before downloading missing or corrupt archives, retains the ZIPs under `downloads/`, and writes `downloads/download_checksums.csv` and `downloads/download_checksums.sha256`. A rejected download leaves the existing dataset unchanged. These checksums were measured on the researcher's original downloads, not independently published by the institution.

The command then verifies the complete canonical dataset against a checked-in preparation manifest. A matching dataset is reused without extraction or renaming; incomplete or noncanonical data are replaced only after a private, verified build. Do not store personal files or unregistered metadata additions in `dataset/`: it is a managed directory, and a successful replacement removes unrecognized files. Back up unique data before using the command. Use exclusive access; close notebooks and other dataset writers. Preserve `prepare_work/` after abrupt interruptions and inspect its publication journal before recovery.

The workflow repairs binary extensions and XML, replays the already-approved filename and README operations against exact verified source bytes, and runs one final eight-stage scientific ETL on canonical paths. It verifies all 119,660 file paths/hashes, stable image associations, strict population checks and, when available, the reviewed scientific reference JSON. It reuses compatible final ETL checkpoints only after verifying the actual dataset and checkpoint lineage. A missing approved full reference is explicitly reported as pending, not as an exact-reference pass.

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

For the first reviewed scientific reference, capture from the successful full audit using `--output`, not `--compare`:

```bash
python scripts/capture_reference.py --audit reports/filename_standardization/run-fj16bfq8 --output docs/reference_snapshots/standardized_consolidated.json
```

For a new preparation run, use its `reports/preparation/run-.../final_audit` directory instead. Review and commit the resulting JSON; comparison never creates or overwrites an approved reference. See [reference capture](docs/reference_snapshot.md) for provenance and explicit comparison. Preserve the original transaction and ETL evidence until this succeeds. The preparation manifest and its JSON companion are source-controlled; do not delete them. `reports/` and `outputs/` are reproducible work products, but an existing frozen split lock and benchmark outputs should be archived before deleting them if exact split membership matters. Keep all three original ZIPs and the reviewed reference JSON.

## Repository layout

```text
scripts/                     # thin CLI entry points
src/opensarship/              # shared preparation, ETL, benchmark and diagnostics
notebooks/                   # same public library entry points
docs/                                      # scientific methods and versioned references
```

The primary setup API is `opensarship.preparation.prepare_dataset`. The earlier repair and filename-audit scripts remain developer diagnostics; normal setup no longer depends on previous reports or manually selected stages. Do not use them to change the already canonical dataset.

- [Preparation workflow and invariants](docs/preparation_workflow.md)
- [Structural repair provenance](docs/structural_harmonization.md)
- [Filename standardization policy and diagnostics](docs/filename_standardization.md)
- [Scientific reference capture](docs/reference_snapshot.md)
- [Research methods](docs/research_methods.md)
- [Validation](docs/validation.md)

Supplementary JSON metadata, revised taxonomy, and new task-specific label generation are intentionally not implemented in this release. They require defined schemas and approved scientific policies. Keep them separate from immutable source preparation and key them by stable observation IDs.
