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

The researcher reproduced the approved file, scientific-association, grouping and eligibility fingerprints in v0.8.0; a second run reused the final ETL. Six native single-pixel files are excluded from predictive image selection; the associated observation is additionally ineligible for the current benchmark's native-image tasks. The three valid shape-mismatch JPEGs remain in the catalog. Image-level eligibility alone is not task eligibility. See [reference snapshot](docs/reference_snapshot.md) for exact evidence and definitions.

The proposed v0.18.3 [vessel-centered VTOR extension](docs/vtor_vessel.md) adds independent association review and raster-to-source tracing over the [validated v0.18.2 graph](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/14#issuecomment-7862701798). Workstation validation and scientific review are pending. See the [schema inventory](docs/vtor_schema.md) and [local notebook](notebooks/VTOR_Vessel_Review.ipynb).

The v0.17.14 geometry baseline remains in force. Its [final local validation](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425) passed 446 tests and directional recovery evidence. See the [scientific decision register](docs/v0.17_scientific_decision_register.md) for accepted methods and deferred work. Ground-plane SLC imagery and directional recovery are research candidates; production VQA integration, geographic-only donor promotion, combined length estimation and multichannel radiometry remain deferred. The canonical reference remains unchanged. Sentinel-1 download and OSSDD remain separate proposed work.

## Quick start

Use Python 3.10+ (3.11 recommended) in a fresh environment, and install a RAR-capable [7-Zip CLI](https://www.7-zip.org/). Standard Windows/macOS/Linux locations and PATH are searched automatically.

```bash
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python scripts/setup_dataset.py
python scripts/build_enhancements.py --offline
python scripts/experimental_split.py
python scripts/create_vqa_samples.py
```

Setup is the sole canonical writer. It verifies the three original archives, prepares the golden corpus, and builds or reuses scientific ETL. Subsequent commands require successful setup, validate source hashes and ETL lineage, and never repair or download source archives. The enhancement command builds independent AIS/MT classifications followed by observation reconstruction. The split command preserves historical TEST membership where available.

For an existing v0.11.0 dataset, follow the [width schema migration guide](docs/width_migration.md) before resetting reports or outputs. The migration is automatic in `setup_dataset.py` and `Setup_Dataset.ipynb`; original ZIPs are never edited.

Setup options: `--offline` prohibits downloads, `--yes` authorizes necessary downloads noninteractively, and `--sevenzip PATH` overrides discovery. There is one supported canonical destination; no source subset selection is required. Original archives remain in `downloads/` and are checked against empirical pinned hashes, not publisher-provided checksums.

### Local development validation

The deterministic validation harness replaces routine AI-mediated testing. Select the existing Python environment, review the clean checkout, and run:

    python tools/validate_release.py --profile unit-tests --dry-run
    python tools/validate_release.py --profile unit-tests
    python tools/validate_release.py --profile split-data --verify-reuse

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
| `Build_Enhancements.ipynb` | Generate and inspect source classifications, observation graph and recovered metadata |
| `Experimental_Split.ipynb` | Construct or reuse the frozen benchmark |
| `Create_VQA_Samples.ipynb` | Generate and inspect versioned VQA samples |
| `Exploratory_Data_Analysis.ipynb` | Inspect benchmark results and render publication figures |

## Data architecture

```text
Verified original archives -> canonical dataset -> validated scientific ETL
                                                -> supplementary metadata
                                                -> frozen research partitions
                                                -> task-specific datasets (VQA)
```

| Location | Responsibility |
| --- | --- |
| `downloads/` | Three pinned source ZIPs and checksum receipts |
| `dataset/` | Canonical source imagery, XML and documentation |
| `enhancements/` | Versioned supplementary metadata, source-scene enrichment (planned), ETL and research products |
| `archived/` | Preserved prior dataset trees |
| `enhancements/outputs/` | Intermediate ETL checkpoints and benchmark working state |
| `outputs/experimental_split/` | Final typed TRAIN/TEST exports, manifest and frozen lock |
| `outputs/vqa/` | Final versioned VQA datasets and coverage manifests |
| `reports/` | Audits and validation evidence |
| `src/opensarship/`, `scripts/`, `notebooks/` | Shared library and interfaces |
| `docs/` | Methods, policies, immutable references and development plans |

A finalized dataset must match the exact canonical file tree and hashes. Extras in an otherwise verified tree are refused rather than deleted. Setup can recover a damaged tree through verified staged replacement and archive the old tree; no downstream workflow repairs it. Preserve historical ETL and split locks until the new split has been verified. See [layout migration](docs/layout_migration.md).

## Documentation and development roadmap

[Documentation index](docs/README.md) is the navigation point. The roadmap separates completed implementation, pending local acceptance and proposed research:

| Topic | Status / guide |
| --- | --- |
| Improvements 1–3: format, filenames, XML | [Implemented and locally validated](docs/structural_harmonization.md) |
| Improvement 4: independent vessel taxonomies | [Implemented; full-corpus report validation complete](docs/vessel_taxonomy.md) |
| Improvement 5: observation-centric reconstruction | [Implemented; full-corpus reconstruction report validation complete](docs/observation_reconstruction.md) |
| Improvement 6: Sentinel-1 product enrichment | [Planned](docs/sentinel1_enrichment.md) |
| Improvement 7: OSSDD integration | [Planned](docs/ossdd_integration.md) |
| Research benchmarks | [Current static protocol; extensions planned](docs/research_benchmarks.md) |
| Metadata-derived VQA and quantitative tasks | [Implemented; local acceptance pending](docs/visual_question_answering.md) |
| Improvement 8: research-ready distribution | [Planned; rights clearance required](docs/dataset_publication.md) |

## VQA and versioned split inputs

The experimental split writes comprehensive TRAIN and TEST Parquet files under outputs/experimental_split. The new VQA script generates typed, compressed Parquet samples under outputs/vqa, with deterministic questions, image paths, collection context, source labels and coverage accounting. Use the existing v1 split or explicitly create a fresh v2 with a 100-second solver budget. See [VQA implementation](docs/visual_question_answering.md) for commands and evidence policy.

## Citation and data rights

Cite the originating [OpenSARShip research](docs/research_methods.md), applicable enrichment sources, and the versioned reconstruction and benchmark policy. This is an independent research project, not an official release from Shanghai Jiao Tong University, ESA, ITU or MarineTraffic.

The original imagery, extracted annotations, third-party data and our independently authored code/metadata can have different rights. Public download does not itself establish redistribution rights. Directly downloaded and reprocessed Copernicus Sentinel data have open-data terms with attribution; relabeling or recropping does not automatically clear rights in reused source selection, annotations, commercial provider metadata or OSSDD annotations. Review the [publication and licensing plan](docs/dataset_publication.md) before distributing data or even detailed source-derived manifests. No new license is granted by this README. The public-release roadmap is not legal clearance.

## Versioning

Features increment the minor version (`0.11.1` → `0.12.0`); bug fixes and minor/documentation improvements increment the patch version. Dataset references, taxonomy and other derived schemas, and benchmark membership have separate version identities. Do not change an approved reference simply because the software version changes. v1.0.0 is reserved until the intended research features and acceptance gates are complete. See [CHANGELOG.md](CHANGELOG.md).

For manual geographic-to-image geometry inspection, run `python reports/generate_reports.py --diagnostic review --split-version v2`. See [geometry review](docs/image_geometry.md#visual-review-v0133). PNGs and local CSV audit files remain under `reports/geometry_review/`.

Run `python tools/validate_release.py --profile angular --split-version v2 --publish` for observation-level TRAIN angular diagnostics. The revised visual review has a local metric grid and optional flat-sea SLC display preview.

See [orientation adjudication](docs/image_geometry.md#upstream-orientation-candidates-v0135) for the new pre-split enhancement, grid fix, and safe fresh split workflow.

For v0.13.5 post-release fixes, see [cleanup and omissions](docs/destructive_cleanup.md). `python scripts/destructive_cleanup.py --scope enhancements` previews a fresh downstream rebuild while preserving the golden dataset and active preparation lineage.

As of v0.13.5.post3, singleton classification suppression occurs during VQA generation only. See [classification support](docs/visual_question_answering.md#classification-support-v0135post3-vqa-v040).

### Core scripts (v0.13.5.post4)

The five entry points are `setup_dataset.py`, `build_enhancements.py`, `experimental_split.py`, `create_vqa_samples.py`, and `destructive_cleanup.py`. Diagnostic functions remain in the source library. Use `reports/generate_reports.py --diagnostic geometry|angular|review` with an existing split; no optimization is invoked. For the orientation Enhancement alone use `build_enhancements.py --orientation-only`. Validation profiles `unit-tests` and `split-data` replace `unit` and `benchmark` (legacy CLI aliases are accepted). See [VQA answer provenance](docs/vqa_answer_provenance.md).

For local classification populations, omission details, angular availability and crop convention diagnostics, run `python reports/generate_reports.py --split-version v4 --diagnostic eligibility`. See [eligibility review](docs/eligibility_review.md).

Historical v0.13.6 experimental VQA reused the frozen v3 input export: `python tools/validate_release.py --profile vqa --split-version v3 --publish`. This uses upstream completed classifications and static measurements in both partitions and emits provisional angular candidates. See [field-level provenance and known limitations](docs/vqa_answer_provenance.md).

### Reporting and annotation curation (v0.13.7)

Run `python reports/generate_reports.py --diagnostic population` after Enhancements; no split is needed. For split-linked diagnostics run `python reports/generate_reports.py --diagnostic eligibility|geometry|angular|review --split-version v4` (choose one diagnostic). Reports are read-only analytical outputs. See [architecture and review](docs/architecture_review.md). New omission policy requires a new split version; preserve historical v3.


## v0.15 comprehensive development workflow

    python tools/validate_release.py --profile full --enhancement-version v1 --split-version v5 --allow-new-split --publish --yes

All profiles now run unit checks. Full validates the canonical source via setup, generates enhancements, generates unsplit VQA, builds a separately named TRAIN/TEST split (100-second default MILP), and generates split VQA. Named unsplit input can be generated directly with `python scripts/create_vqa_samples.py --enhancement-version v1`. Reports include a local README describing how to inspect the figures. The reference fixtures are now in `tests/reference_snapshots/`. A generated, verified or hashed developmental product is not an approved golden release.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the repository's human-directed development, scientific design, validation evidence, branching and release acceptance protocol. See [Development strategy](docs/development_strategy.md) for operational details.

For partial pipelines, use ordered validation profiles such as `enhancements-VQA` or `enhancements-VQA-split-VQA`; see [development strategy](docs/development_strategy.md) for input selection and publication options.

## Current development state

See [current scientific policy](docs/current_scientific_policy.md) for the verified v0.16.4 baseline and v0.16.5 validation commands. [CONTRIBUTING](CONTRIBUTING.md) governs human-directed development. The next feature is [v0.17 Geometry Improvements](docs/v017_geometry_handoff.md), including actual ground-plane SLC resampling and consistent vector transforms. No approved golden release or resampled SLC raster product yet.
