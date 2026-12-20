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
| Required original ZIP archives | 3 |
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

**Current development** · [VTOR consolidation](docs/v0.19_vtor_consolidation.md) compares a candidate Vessel–Time–Observation–Raster snapshot with the audited [vessel evidence model](docs/vtor_vessel.md). Use `vtor-build` to compare with the audit, `vtor-parity` to rehearse reconstruction and [`vtor-consumers`](docs/v0.19_vtor_consolidation.md#validate-snapshot-consumers) to verify the Catalog and unsplit VQA reader. Existing split and VQA workflows still use their established inputs.

## Quick start

Use Python 3.10+ (3.11 recommended) in a fresh environment, and install a RAR-capable [7-Zip CLI](https://www.7-zip.org/). Standard Windows/macOS/Linux locations and PATH are searched automatically.

```bash
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python scripts/setup_dataset.py
python scripts/build_enhancements.py --offline
```

Setup is the sole canonical writer. It verifies the three original archives, prepares the golden corpus, and builds or reuses scientific ETL. Subsequent commands require successful setup, validate source hashes and ETL lineage, and never repair or download source archives. The enhancement command builds independent AIS/MT classifications followed by observation reconstruction. Use [benchmark instructions](docs/research_benchmarks.md) and [VQA instructions](docs/visual_question_answering.md) only for downstream experiments.

For an existing v0.11.0 dataset, follow the [width schema migration guide](docs/width_migration.md) before resetting reports or outputs. The migration is automatic in `setup_dataset.py` and `Setup_Dataset.ipynb`; original ZIPs are never edited.

Setup options: `--offline` prohibits downloads, `--yes` authorizes necessary downloads noninteractively, and `--sevenzip PATH` overrides discovery. There is one supported canonical destination; no source subset selection is required. Original archives remain in `downloads/` and are checked against empirical pinned hashes, not publisher-provided checksums.

### Local development validation

Run from a clean checkout with the existing editable Python environment. For the VTOR comparison, follow the [audit and build procedure](docs/v0.19_vtor_consolidation.md). For software checks alone, use

    python tools/validate_release.py --profile unit-tests --dry-run
    python tools/validate_release.py --profile unit-tests

Commands are printed before execution, run without a shell, streamed to the native terminal, and retained in reports/validation/. The optional --publish flag sends only explicitly allowlisted aggregate evidence to the tested software release-series GitHub issue and commit status. No automatic Git synchronization, installations, or source changes. See [Development Strategy](docs/development_strategy.md) for VS Code Tasks, authentication, reporting, and recovery.

### Notebooks and library

Scripts and notebooks call the same shared APIs:

```python
from pathlib import Path
from opensarship import prepare_dataset, load_compiled, load_research_images

root = Path.cwd().parent if Path.cwd().name == 'notebooks' else Path.cwd()
config = prepare_dataset(root)
compiled = load_compiled(config)
df_observations = compiled['df_compiled']
df_images = load_research_images(config)
```

| Notebook | Purpose |
| --- | --- |
| `Setup_Dataset.ipynb` | Prepare and inspect the canonical catalog |
| `Build_Enhancements.ipynb` | Inspect verified VTOR classifications, donor evidence, task decisions and image records |
| `VTOR_Vessel_Review.ipynb` | Query vessel histories, events, raster ancestry and the induced graph from the same snapshot |
| `Experimental_Split.ipynb` | Construct or reuse the frozen benchmark |
| `Create_VQA_Samples.ipynb` | Generate and inspect versioned VQA samples |
| `Exploratory_Data_Analysis.ipynb` | Inspect benchmark results and render publication figures |

## Data architecture

| Location | Responsibility |
| --- | --- |
| `downloads/` | Three pinned source ZIPs and checksum receipts |
| `dataset/` | Canonical source imagery, XML and documentation |
| `enhancements/metadata/` | Verified metadata and content-addressed VTOR components |
| `enhancements/vtor/` | Measurement inputs, structural relations and candidate snapshot indexes |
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
