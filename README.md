# OpenSARShip Research

**Reproducible SAR vessel understanding, from source imagery to research-ready experiments.**

This project reconstructs and validates the OpenSARShip collections as a consistent foundation for automatic target recognition (ATR), quantitative vessel characterization, object detection, and vision-language learning. It develops reusable metadata, standards-aligned labels, and leakage-controlled experimental protocols rather than training a particular model.

## Why this project exists

OpenSARShip provides an important connection between real Sentinel-1 synthetic aperture radar (SAR) imagery and vessel annotations. Its distributions, however, contain multiple representations of the same target, inconsistent filenames and metadata, differing acquisition geometries, and incomplete or potentially dependent reported classifications. Treating the files as independent labeled examples can inflate evaluation performance and obscure the physical basis for quantitative measurements.

The project addresses four research questions:

- **Reproducibility:** Can independent researchers recover the same imagery, metadata associations, and experimental partitions from the original distributions?
- **Scientific validity:** How much recognition and geometric estimation performance is attributable to actual SAR evidence rather than repeated vessels, crop-size priors, acquisition characteristics, or label provenance?
- **Multitask learning:** Can the same observation support classification at multiple resolutions, dimension estimation, object detection, and grounded visual question answering (VQA)?
- **Research reuse:** Can the reconstructed observations and independently produced annotations be shared with a clear chain of provenance and appropriate permissions?

The design preserves source bytes where possible, differentiates observed from derived metadata, distinguishes physical images from product-specific observations and candidate vessel identities, and separates immutable source preparation from research enrichment. Agreement between source labels is not independent ground truth. The aim is a transparent, testable scientific dataset, not merely a larger image directory.

## Current status

| Approved canonical population | Count |
| --- | ---: |
| Source ZIP archives for initial setup | 3 |
| Sentinel-1 products | 87 |
| Physical files | 119,660 |
| Acquisition-centric images | 92,806 |
| Standalone uint8 JPEGs | 26,679 |
| Physical images | 119,485 |
| Product-specific observations | 15,697 |
| Candidate canonical observation groups | 12,731 |
| Candidate vessel groups | 8,734 |
| Image-level eligible files | 119,479 |

The canonical catalog retains omitted observations. Eligibility depends on the research task. See the [reference snapshot](docs/reference_snapshot.md) for definitions and the [scientific policy](docs/current_scientific_policy.md) for production boundaries.

## Quick start

Run commands from the repository root in a clean checkout with the project's Python environment active. Install once with Python 3.10 or newer. The requirements file installs this checkout in editable mode with Parquet, test and notebook dependencies.

```bash
python -m pip install -r requirements.txt
```

### Rebuild from an existing golden dataset

If `dataset/` contains the approved files, run

```bash
python tools/validate_release.py
```

This starts the local `vtor-rebuild` workflow immediately using `unsplit_v1`. It checks dependencies, tests and compilation, verifies the source, builds or verifies the prepared ETL and VTOR snapshot, then checks source integrity again. No ZIP files, prior reports, backups, split, VQA export or GitHub publication are required. Keep other writers closed.

| Goal | Command |
| --- | --- |
| Preview without execution | `python tools/validate_release.py --dry-run` |
| Ask before starting | `python tools/validate_release.py --no-yes` |
| Include a [fresh independent reconstruction](docs/v0.19_vtor_consolidation.md#reproducibility) | `python tools/validate_release.py --repeat` |
| Check graph, VQA and available frozen splits locally | `python tools/validate_release.py --release` |
| Run both release and reproducibility checks | `python tools/validate_release.py --release --repeat` |
| Use one worker for constrained storage or memory | `python tools/validate_release.py --workers 1` |
| Verify existing source and preparation without rebuilding | `python tools/validate_release.py --profile integrity` |
| Check software only | `python tools/validate_release.py --profile unit-tests` |

Open `reports/validation/<run-id>/validation_report.md` for the result, snapshot location and timings. Use the matching JSON file to [open that snapshot in Python](docs/v0.19_vtor_consolidation.md#read-a-snapshot). The catalog includes omitted observations. The narrower measurement cohort carries no TRAIN/TEST assignment.

### First setup or archive-backed recovery

Only use this path to create or repair the source tree. Install a RAR-capable [7-Zip CLI](https://www.7-zip.org/) for extraction. Setup verifies the three original archives and can download missing archives with approval. Add `--offline` if all three are available locally. See [preparation and recovery](docs/preparation_workflow.md) and the [width migration guide](docs/width_migration.md) for older workspaces.

```bash
python scripts/setup_dataset.py
python tools/validate_release.py
```

### Other workflows

`scripts/build_enhancements.py --offline` runs the supporting metadata stages. `scripts/build_vtor_snapshot.py` builds from a finalized preparation. The validation command above coordinates preparation, snapshot construction and evidence collection.

The separate `--profile full` workflow includes archive-backed setup, [benchmark splitting](docs/research_benchmarks.md) and [VQA generation](docs/visual_question_answering.md). It may repair the source tree and requires an existing split lock or explicit authorization for a new split. See the [development strategy](docs/development_strategy.md) for workflow selection.

### Notebooks and library

Open [Explore_VTOR.ipynb](notebooks/Explore_VTOR.ipynb) or use the same read-only API from the repository root.

```python
from opensarship.vtor_queries import Catalog

catalog = Catalog.from_rebuild()
print(catalog.run_id, catalog.commit)
target = catalog.targets(scope="candidate").iloc[0].target_id
evidence = catalog.target(target)
```

Use `Catalog.from_rebuild(run="...")` to pin a [specific rebuild](docs/v0.19_vtor_consolidation.md#read-a-snapshot). For a separate unsplit VQA export run `python scripts/create_vqa_samples.py --vtor`.

| Notebook | Purpose |
| --- | --- |
| `Setup_Dataset.ipynb` | Prepare and inspect the canonical catalog |
| `Explore_VTOR.ipynb` | Inspect the relation inventory, metadata, vessel histories, events, raster ancestry, masks and induced graph |
| `Experimental_Split.ipynb` | Construct or reuse the frozen benchmark |
| `Create_VQA_Samples.ipynb` | Export and inspect unsplit VTOR samples or existing TRAIN/TEST partitions |
| `Exploratory_Data_Analysis.ipynb` | Inspect benchmark results and render publication figures |

## Data architecture

| Location | Responsibility |
| --- | --- |
| `downloads/` | Three pinned source ZIPs and checksum receipts |
| `dataset/` | Canonical source imagery, XML and documentation |
| `enhancements/metadata/` | Verified metadata and content-addressed VTOR components |
| `enhancements/vtor/` | Measurements, structural, metadata, raster and recovery tables, and snapshot indexes |
| `enhancements/imagery/` | Full and compact SLC rasters, masks and debug crops |
| `archived/` | Preserved prior dataset trees |
| `enhancements/outputs/` | Intermediate ETL checkpoints and benchmark working state |
| `outputs/experimental_split/` | Final typed TRAIN/TEST exports, manifest and frozen lock |
| `outputs/vqa/` | Final versioned VQA datasets and coverage manifests |
| `reports/` | Audits and validation evidence |
| `src/opensarship/`, `scripts/`, `notebooks/` | Shared library and interfaces |
| `docs/` | Methods, policies, immutable references and development plans |

A finalized dataset must match the exact canonical file tree and hashes. Extras in an otherwise verified tree are refused rather than deleted. Setup can recover a damaged tree through verified staged replacement and archive the old tree; no downstream workflow repairs it. Preserve historical ETL and split locks until the new split has been verified. See [layout migration](docs/layout_migration.md).

## Research and reporting

- Start with the [documentation index](docs/README.md) and [VTOR schema inventory](docs/vtor_schema.md).
- For split-independent summaries run `python reports/generate_reports.py --diagnostic population`. Use the [eligibility review](docs/eligibility_review.md) and [geometry review](docs/image_geometry.md) for existing split diagnostics.
- See [VQA provenance](docs/vqa_answer_provenance.md) and [classification support](docs/visual_question_answering.md#classification-support-v0135post3-vqa-v040) for label policy.

## Citation and data rights

Cite the originating [OpenSARShip research](docs/research_methods.md), applicable enrichment sources, and the versioned reconstruction and benchmark policy. This is an independent research project, not an official release from Shanghai Jiao Tong University, ESA, ITU or MarineTraffic.

The original imagery, extracted annotations, third-party data and our independently authored code/metadata can have different rights. Public download does not itself establish redistribution rights. Directly downloaded and reprocessed Copernicus Sentinel data have open-data terms with attribution; relabeling or recropping does not automatically clear rights in reused source selection, annotations, commercial provider metadata or OSSDD annotations. Review the [publication and licensing plan](docs/dataset_publication.md) before distributing data or even detailed source-derived manifests. No new license is granted by this README. The public-release roadmap is not legal clearance.

## Versioning

Features increment the minor version (`0.11.1` → `0.12.0`); bug fixes and minor/documentation improvements increment the patch version. Dataset references, taxonomy and other derived schemas, and benchmark membership have separate version identities. Do not change an approved reference simply because the software version changes. v1.0.0 is reserved until the intended research features and acceptance gates are complete. See [CHANGELOG.md](CHANGELOG.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [development strategy](docs/development_strategy.md) for branch, validation and acceptance procedures. Preserve historical receipts and split locks during migration.
