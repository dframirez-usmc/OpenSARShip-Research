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

The current software is v0.11.1. The researcher validated independent AIS and MarineTraffic taxonomy (0.2.0) and observation reconstruction (0.1.0) on all 15,697 observations. This patch standardizes MarineTraffic width terminology throughout the active XML, ETL, task labels and documentation without changing the measurements. It establishes a new derived reference and publishes taxonomy 0.2.1 and reconstruction 0.1.1. The new schema requires one fresh scientific ETL and local acceptance; historical results remain preserved. Sentinel-1 reconstruction, OSSDD transfer, new benchmark protocols, VQA generation and public dataset distribution are research plans, **not existing functionality**.

## Quick start

Use Python 3.10+ (3.11 recommended) in a fresh environment, and install a RAR-capable [7-Zip CLI](https://www.7-zip.org/). Standard Windows/macOS/Linux locations and PATH are searched automatically.

```bash
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python scripts/setup_data.py
python scripts/harmonize_taxonomy.py --offline
python scripts/reconstruct_observations.py --offline
python scripts/split_dataset.py
```

The first command after tests verifies the three original archives, prepares or verifies the canonical dataset and runs/reuses the final scientific ETL. It asks before large downloads. The taxonomy command is optional and creates a separate versioned label product. The reconstruction command consumes the verified taxonomy output and publishes an independent metadata graph, without modifying split assignments. The split command constructs or reuses the existing fixed benchmark; it does not silently substitute new taxonomy labels. See the [preparation guide](docs/preparation_workflow.md) and [acceptance checklist](docs/validation.md). Preparation may take an hour or longer on a fresh machine; source checksum validation is repeated on reuse.

For an existing v0.11.0 dataset, follow the [width schema migration guide](docs/width_migration.md) before resetting reports or outputs. The migration is automatic in `setup_data.py` and `Setup_Data.ipynb`; original ZIPs are never edited.

Setup options: `--offline` prohibits downloads, `--yes` authorizes necessary downloads noninteractively, and `--sevenzip PATH` overrides discovery. There is one supported canonical destination; no source subset selection is required. Original archives remain in `downloads/` and are checked against empirical pinned hashes, not publisher-provided checksums.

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
| `Setup_Data.ipynb` | Prepare and inspect the canonical catalog |
| `Harmonize_Vessel_Taxonomy.ipynb` | Generate and inspect independent vessel taxonomies |
| `Reconstruct_Observations.ipynb` | Generate and inspect the observation graph, metadata recovery and task masks |
| `Finalize_Dataset_Split.ipynb` | Construct or reuse the frozen benchmark |
| `Exploratory_Data_Analysis.ipynb` | Inspect benchmark results and render publication figures |

## Data architecture

```text
Verified original archives -> canonical dataset -> validated scientific ETL
                                                -> supplementary metadata
                                                -> frozen research partitions
                                                -> task-specific datasets [planned]
```

| Location | Responsibility |
| --- | --- |
| `downloads/` | Three pinned source ZIPs and checksum receipts |
| `dataset/` | Canonical source imagery, XML and documentation |
| `labels/` | Versioned supplementary data, research annotations, recovered dataset trees |
| `outputs/` | Generated ETL checkpoints, benchmark, figures |
| `reports/` | Audits and validation evidence |
| `src/opensarship/`, `scripts/`, `notebooks/` | Shared library and interfaces |
| `docs/` | Methods, policies, immutable references and development plans |

An existing canonical dataset is reused even with extra regular files. Only manifest-listed files enter the source ETL. On a required rebuild, the entire previous dataset is preserved; it is not silently deleted. See [preparation](docs/preparation_workflow.md) and [labels](labels/README.md). Retain the three ZIPs, canonical dataset, reference manifests, label products, and original transaction evidence. Before deleting `outputs/` or `reports/`, archive any frozen benchmark lock, important checkpoints and provenance. Never discard an unfinished transaction workspace blindly.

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
| Metadata-derived VQA and quantitative tasks | [Planned](docs/visual_question_answering.md) |
| Improvement 8: research-ready distribution | [Planned; rights clearance required](docs/dataset_publication.md) |

## Citation and data rights

Cite the originating [OpenSARShip research](docs/research_methods.md), applicable enrichment sources, and the versioned reconstruction and benchmark policy. This is an independent research project, not an official release from Shanghai Jiao Tong University, ESA, ITU or MarineTraffic.

The original imagery, extracted annotations, third-party data and our independently authored code/metadata can have different rights. Public download does not itself establish redistribution rights. Directly downloaded and reprocessed Copernicus Sentinel data have open-data terms with attribution; relabeling or recropping does not automatically clear rights in reused source selection, annotations, commercial provider metadata or OSSDD annotations. Review the [publication and licensing plan](docs/dataset_publication.md) before distributing data or even detailed source-derived manifests. No new license is granted by this README. The public-release roadmap is not legal clearance.

## Versioning

Features increment the minor version (`0.10.0` → `0.11.1`); bug fixes and minor/documentation improvements increment the patch version. Dataset references, taxonomy and other derived schemas, and benchmark membership have separate version identities. Do not change an approved reference simply because the software version changes. v1.0.0 is reserved until the intended research features and acceptance gates are complete. See [CHANGELOG.md](CHANGELOG.md).
