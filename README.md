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

The validated v0.20 scientific baseline contains **411,953** unsplit VQA samples across **17** tasks, partitioned into 329,811 TRAIN and 82,142 TEST samples, with zero violations of the implemented leakage constraints. See the [scientific baseline dossier](docs/v0.20.3_scientific_baseline.md) for evidence, counts, provenance, rare-class coverage, numerical limitations and reproducibility fingerprints. This is not an official golden release.

The canonical catalog retains omitted observations. Eligibility depends on the research task. See the [reference snapshot](docs/reference_snapshot.md) for definitions and the [scientific policy](docs/current_scientific_policy.md) for production boundaries.

## Quick start

Run commands from the repository root in a clean checkout with the project's Python environment active. Install once with Python 3.10 or newer. The requirements file installs this checkout in editable mode with Parquet, test and notebook dependencies.

```bash
python -m pip install -r requirements.txt
```

### v0.20.3 — Documentation Consolidation and Scientific Baseline Finalization

The current workflow runs the following five stages in order. Canonical mode stops after stage 2; Enhanced mode runs the entire pipeline unless a stop option is selected.

| Stage | Responsibility |
| --- | --- |
| 1. Canonical dataset preparation | Verify canonical file paths, bytes, and approved source reference; no automatic source repair |
| 2. Canonical ETL into VTOR graph data model | Parse, normalize and associate all original source records and rasters; publish a content-addressed canonical catalog with the complete file inventory and original XML |
| 3. Scientific data curation and enhancements | Join independent enhanced layers; preserve source evidence and apply omission flags without deleting canonical records |
| 4. Multitask VQA dataset generation | Generate the complete unsplit question–answer population from verified enhanced measurements |
| 5. Experimental split and benchmark construction | Assign protected vessel/content/donor components to TRAIN and TEST using seeded randomized multilabel stratification; partition the existing VQA rows |

If the exact approved `dataset/` tree exists, build and validate without archive access:

```bash
python tools/validate_release.py --mode canonical
python tools/validate_release.py --mode enhanced --seed 42 --test-fraction 0.2
```

The second command is the default. Every stage verifies its hashed inputs. Repeated invocations reuse compatible verified artifacts; previous snapshots and benchmark locks are not overwritten. Canonical VTOR is a golden **candidate** until explicitly approved. See the [v0.20 architecture, invariants and validation guide](docs/v0.20_canonical_vtor.md).

| Goal | Command |
| --- | --- |
| Preview without execution | `python tools/validate_release.py --dry-run` |
| Verify/build only canonical VTOR | `python tools/validate_release.py --mode canonical` |
| Build canonical and enhanced VTOR only | `python tools/validate_release.py --catalog-only` |
| Stop after unsplit VQA | `python tools/validate_release.py --skip-split` |
| Reduce resource usage | `python tools/validate_release.py --workers 1` |
| Check software only | `python tools/validate_release.py --profile unit-tests` |
| Check existing source and preparation | `python tools/validate_release.py --profile integrity` |

Complete enhanced validation also performs an independent, read-only benchmark audit and emits publication figures, statistical tables, reproducibility receipts and a targeted class/group diagnostic. Audit existing products without rebuilding: `python scripts/audit_benchmark.py --receipt reports/validation/<run-id>/dataset-pipeline.json`. See the [v0.20.2 benchmark audit guide](docs/v0.20.2_benchmark_audit.md).

Open `reports/validation/<run-id>/validation_report.md` and `dataset-pipeline.json` for the exact catalog/output locations, counts, fingerprints, timings and class-coverage results. This validation profile is local only. TRAIN retains all emitted classes; TEST coverage is best effort when leakage groups are indivisible. The benchmark does not claim acquisition disjointness or perfect physical-vessel identification.

### v0.21 — Validated optional OSSDD integration and research diagnostics

The final v0.21.10 workstation validation passed all 704 tests and all four
validation stages. The v0.21.10.post1 documentation closeout records the
[final evidence and limitations](docs/ossdd_integration.md#v02110-final-offline-research-review-and-next-releases)
and [decision register](docs/v0.21_scientific_decision_register.md). No
accepted cross-corpus associations, calibrated physical dimensions, or new
benchmark rows resulted. The [v0.22 handoff](docs/v0.22_handoff.md) proposes
separate original-scene acquisition and spatial registration.

The canonical v0.20.3 scientific baseline remains unchanged. Download and
verify the independent OSSDD source only when explicitly requested:

```bash
python scripts/setup_ossdd.py --dry-run
python scripts/setup_ossdd.py --check-auth --prompt-token
python scripts/setup_ossdd.py --prompt-token
# For an already downloaded archive, check annotation grammar and resume offline:
python scripts/setup_ossdd.py --check-annotations
python scripts/setup_ossdd.py --offline
python tools/validate_release.py --profile ossdd --yes
# From an exact already verified source catalog (replace the placeholder):
python scripts/build_ossdd_vtor.py --catalog "enhancements/ossdd/catalogs/<identity>"
```

The hidden prompt accepts a read-only Hugging Face User Access Token or a blank
response for anonymous access. Alternatively use an existing `hf auth login`
or `HF_TOKEN`, or pass `--anonymous` to bypass all credentials. Do not paste
tokens in commands or saved notebooks. The validation profile is offline and
local only. The access-only check confirms token identity and pinned archive access separately before any transfer; it does not guarantee completion of a subsequent transfer. The local annotation-only check reads the ZIP without a full source hash scan; it is diagnostic, not integrity validation. A narrowly recognized single missing-index deficit produces `PASSED_WITH_WARNINGS`; the source catalog preserves actual rows and marks affected patches incomplete. Review the warnings before downstream scientific use. Offline setup verifies and reuses the downloaded ZIP and extracted source. See [OSSDD integration](docs/ossdd_integration.md) for exact
revision, fingerprint, storage, authentication, scientific limitations and
staged milestones.

The structural component is opt-in and independently verified; it does not change
the canonical model or VQA/split products. Use `--base-model` with an exact
existing dataset model directory to publish an attachment. Use the
local-only `ossdd-vtor` validation profile with `--ossdd-catalog` for full
software checks and structural replay. No scene/observation association is inferred.

The `ossdd-geometry` profile measures every original detection in pixel
coordinates and retains questionable/degenerate boxes with explicit flags.
With a base model, it also reruns the registration pilot using native TIFF
channels without assuming band order:

```bash
python tools/validate_release.py --profile ossdd-geometry \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> \
  --ossdd-max-patches 128 --yes
```

Omit the base model and patch limit for geometry alone. No acquisition,
accepted vessel association, verified metric dimensions or benchmark write.

Audit all available OSSDD satellite and TIFF metadata (offline, no pilot limit):

```bash
python tools/validate_release.py --profile ossdd-metadata \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> --yes
```

For an explicit, metadata-only exact-name Copernicus Data Space catalogue
lookup, invoke `scripts/recover_ossdd_metadata.py --component <directory>
--base-model <directory> --lookup-cdse`. It saves a local snapshot; use
`--ossdd-cdse-snapshot <snapshot-directory>` on the validation profile for
offline replay. No full scenes, source-grid inference, or metadata promotion.

Generate native annotation agreement, coverage, anomalies and visual diagnostics from
four exact, already verified OSSDD artifacts (no downloads or new registration):

```bash
python tools/validate_release.py --profile ossdd-review \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-geometry enhancements/vtor/ossdd/geometry/<identity> \
  --ossdd-association enhancements/vtor/ossdd/associations/<identity> \
  --ossdd-metadata enhancements/vtor/ossdd/metadata/<identity> --yes
```

See `reports/ossdd/<identity>/report.md` and aggregate CSVs/figures.
Same-patch overlap is candidate agreement, not independent vessel truth.
See [review methodology](docs/ossdd_integration.md#v0218-quantitative-review).

Audit binary rotated-box masks and enumerate isolated native-pixel VQA proposals
from the exact existing analytical review:

```bash
python tools/validate_release.py --profile ossdd-candidates \
  --ossdd-review reports/ossdd/<identity> --yes
```

The report is local, **not a benchmark or accepted vessel-label export**.
It verifies all original mask bytes and replays the analytical review's typed
tables. No full scene downloads, new split or canonical writes. See
[mask concordance and candidate policy](docs/ossdd_integration.md#v0219-mask-concordance-and-research-vqa-candidates).

Final offline research diagnostics replay the exact v0.21.9 candidate
report, test fixed native mask offsets, retain context evidence, and produce
an exact-name CDSE scene retrieval plan without downloading imagery:

```bash
python tools/validate_release.py --profile ossdd-final \
  --ossdd-candidates reports/ossdd_candidates/<identity> --yes
```

See [final research diagnostics](docs/ossdd_integration.md#v02110-final-offline-research-review-and-next-releases).
No corrected annotations, accepted vessel associations, calibrated measurements
or benchmark output. No network access or source writes.

### v0.22 — Sentinel-1 original scene acquisition and spatial registration

v0.22.14 is feature-complete (2026-12-30). Workstation evidence covers the
87 canonical original GRD/SLC products and 26 separately inventoried
supplemental products (113 total). All 26 supplemental context checkpoints
completed; candidate evidence and unresolved reviews remain separate from
scientifically accepted registrations or labels. See the
[final scientific closeout](docs/v0.22.14_scientific_closeout.md) and
[v0.23 handoff](docs/v0.23_handoff.md).
Use the [bulk acquisition guide](docs/v0.22_sentinel1_registration.md#bulk-opensarship-v1v2-original-source-acquisition-v0222)
for exact catalogue discovery, bounded transfer and archive-only verification.
For same-take sibling nominations, original SAFE metadata recovery and independent
GRD registration candidates see [v0.22.12 consolidated spatial VTOR and supplemental acquisition](docs/v0.22_sentinel1_registration.md#v02212-consolidated-spatial-vtor-and-supplemental-acquisition).
For offline supplemental SAFE metadata and independent same-take geographic priors,
see [v0.22.13 supplemental correspondence](docs/v0.22_sentinel1_registration.md#v02213-supplemental-metadata-and-geographic-correspondence).
For offline supplemental image-context evidence and scientific closeout,
see [v0.22.14 closeout review](docs/v0.22_sentinel1_registration.md#v02214-supplemental-image-context-evidence-and-scientific-closeout).
For one-time local CDSE secret storage and automatic long-session renewal, see
[credential setup and continuation](docs/v0.22_sentinel1_registration.md#one-time-local-cdse-credentials-and-continuation-v0223).
The earlier three-product pilot remains available; start with an offline preview
and public metadata-only lookup from the exact earlier final review:

```bash
PLAN="reports/ossdd_final/<identity>/scene_plan.csv"
python scripts/acquire_sentinel1.py --scene-plan "$PLAN" --selection pilot --dry-run
python scripts/acquire_sentinel1.py --scene-plan "$PLAN" --selection pilot --catalogue
# Optional authenticated metadata-only probe; no imagery acquisition.
python scripts/acquire_sentinel1.py --scene-plan "$PLAN" --selection first --probe-access --prompt-auth
```

See [the acquisition and validation guide](docs/v0.22_sentinel1_registration.md)
for exact paths, authentication, separate download authorization, storage,
resume limitations and offline replay. No automatic transfer, registration,
identity merging, metric labels or changes to canonical data or VQA.

### v0.23 — Sentinel-1 multimodal data enrichment and geometric refinement

v0.23.0 adds independent metadata-only historical product discovery and
read-only v0.22 evidence diagnostics. See the [approved scientific decisions](docs/v0.23_scientific_decision_register.md)
and [operational guide](docs/v0.23_sentinel1_enrichment.md). No new payloads
are downloaded and no coordinates or labels are promoted in this milestone.
The eventual Enhanced ground-truth layer remains separate from canonical data.
v0.23.1 adds independent family-specific catalogue follow-up, bounded POEORB
acquisition and EOF validation, matched polarization grid diagnostics, and
optional independent trajectory/range-Doppler residual analysis. See
[workstation commands and safeguards](docs/v0.23.1_orbit_and_geometry.md).

v0.23.4 adds independent right-looking range-Doppler inversion, targeted
SLC band-center timing checks and context grid stratification. See the
[workstation evidence and commands](docs/v0.23.4_range_doppler.md).

v0.23.6 adds range-equivalent height attribution, exact SAFE IPF provenance
and optional checksum-pinned EGM96 geoid hypotheses. See the
[height attribution guide](docs/v0.23.6_height_attribution.md).

v0.23.7 adds the verified original SAFE terrain-height function, explicit
outer/nested processor lineage and independent height-hypothesis reconstruction.
See the [terrain reconciliation guide](docs/v0.23.7_terrain_reconciliation.md).

v0.23.8 adds the controlled common-height projection and supplemental
image-context comparison, with unchanged score and support policy and
scene-checkpoint reuse. See [experiment guide](docs/v0.23.8_context_geometry_experiment.md).
Independent DEM and coastline work is deferred.

v0.23.9 adds targeted common-height native SLC exact-pixel recovery and
an independent Enhanced context evidence review, without transferring labels.
See [native recovery and evidence review](docs/v0.23.9_common_height_recovery.md).

v0.23.11 records native recovery outcomes and adds historical nearby OCN
discovery, ERA5 wind and GlobCurrent current request planning and bounded
independent pilots. See [environmental context and validation](docs/v0.23.11_environment_context.md).

v0.23.15 adds an [offline D39 correspondence review workbench](docs/v0.23.15_enhanced_review_packet.md) with a scene-stratified visual pilot, original SAR imagery and displaced control figures. Review only; no promotion.

v0.23.14 adds [vessel-localized D39 evidence and corrected canonical motion diagnostics](docs/v0.23.14_vessel_localization.md), with raw annotation-origin sensitivity and original-image displaced controls.

v0.23.13 adds [offline environmental motion diagnostics and Enhanced validation planning](docs/v0.23.13_release_maturation.md), with deferred provider retries and unchanged canonical labels.

v0.23.12 adds [complete historical environmental corpus retrieval and observation-level candidates](docs/v0.23.12_environment_corpus.md), reusing validated pilot receipts.

### First setup or archive-backed recovery

Only use this path to create or repair the source tree. Install a RAR-capable [7-Zip CLI](https://www.7-zip.org/) for extraction. Setup verifies the three original archives and can download missing archives with approval. Add `--offline` if all three are available locally. See [preparation and recovery](docs/preparation_workflow.md).

```bash
python scripts/setup_dataset.py
python tools/validate_release.py
```

### Exact-product interfaces

```bash
python scripts/build_vtor_snapshot.py --mode canonical
python scripts/build_vtor_snapshot.py --mode enhanced
python scripts/create_vqa_samples.py --model "<enhanced model directory>"
python scripts/experimental_split.py --model "<enhanced model directory>" --vqa "<unsplit VQA directory>" --seed 42 --test-fraction 0.2
```

The standalone scripts use the same implementation as the end-to-end pipeline. Historical checkpoint readers remain available for research comparison; generating partitioned VQA directly or optimizing a fresh historical benchmark is retired.

### Notebooks and library

Use the exact model directory in the local validation receipt.

```python
from pathlib import Path
from opensarship.dataset_model import Catalog

root = Path.cwd()
catalog = Catalog(root, root / "enhancements/vtor/models/enhanced/<identity>")
files = catalog.read("canonical.source_files").to_pandas()
observations = catalog.read("canonical.observations").to_pandas()
curated = catalog.read("enhanced.structural.observations")
```

| Notebook | Purpose |
| --- | --- |
| `Setup_Dataset.ipynb` | Canonical source preparation/recovery and canonical model |
| `Explore_VTOR.ipynb` | Inspect explicit canonical/enhanced relations, source file evidence and graph |
| `Create_VQA_Samples.ipynb` | Export and inspect unsplit VQA |
| `Experimental_Split.ipynb` | Partition an exact completed unsplit VQA artifact |
| `Exploratory_Data_Analysis.ipynb` | Inspect the v0.20 benchmark and class coverage |

## Data architecture

| Location | Responsibility |
| --- | --- |
| `downloads/` | Three pinned source ZIPs and checksum receipts |
| `dataset/` | Canonical source imagery, XML and documentation |
| `enhancements/metadata/` | Verified metadata and content-addressed VTOR components |
| `enhancements/vtor/canonical/` | Complete immutable canonical VTOR catalog, source file inventory and raw XML |
| `enhancements/vtor/models/` | Exact canonical-only or enhanced model manifests |
| `enhancements/vtor/` | Independent enhanced measurement, structural, metadata, raster and recovery layers |
| `enhancements/imagery/` | Full and compact SLC rasters, masks and debug crops |
| `archived/` | Preserved prior dataset trees |
| `enhancements/outputs/` | Internal canonical ETL caches and historical benchmark state |
| `outputs/experimental_split/` | Final typed TRAIN/TEST VQA exports, manifest, assignments, coverage and frozen lock |
| `outputs/vqa/` | Final versioned VQA datasets and coverage manifests |
| `reports/` | Audits and validation evidence |
| `src/opensarship/`, `scripts/`, `notebooks/` | Shared library and interfaces |
| `docs/` | Methods, policies, immutable references and development plans |

A finalized dataset must match the exact canonical file tree and hashes. Extras in an otherwise verified tree are refused rather than deleted. Setup can recover a damaged tree through verified staged replacement and archive the old tree; no downstream workflow repairs it. Preserve historical ETL and split locks until the new split has been verified. See [layout migration](docs/layout_migration.md).

## Research and reporting

- Start with the [documentation index](docs/README.md) and [VTOR schema inventory](docs/vtor_schema.md).
- For historical split-independent diagnostics run `python reports/generate_reports.py --diagnostic population`. Use the [eligibility review](docs/eligibility_review.md) and [geometry review](docs/image_geometry.md) for existing split diagnostics.
- See [VQA provenance](docs/vqa_answer_provenance.md) and [classification support](docs/visual_question_answering.md#classification-support-v0135post3-vqa-v040) for label policy.

## Citation and data rights

Cite the originating [OpenSARShip research](docs/research_methods.md), applicable enrichment sources, and the versioned reconstruction and benchmark policy. This is an independent research project, not an official release from Shanghai Jiao Tong University, ESA, ITU or MarineTraffic.

The original imagery, extracted annotations, third-party data and our independently authored code/metadata can have different rights. Public download does not itself establish redistribution rights. Directly downloaded and reprocessed Copernicus Sentinel data have open-data terms with attribution; relabeling or recropping does not automatically clear rights in reused source selection, annotations, commercial provider metadata or OSSDD annotations. Review the [publication and licensing plan](docs/dataset_publication.md) before distributing data or even detailed source-derived manifests. No new license is granted by this README. The public-release roadmap is not legal clearance.

## Versioning

Features increment the minor version (`0.11.1` → `0.12.0`); bug fixes and minor/documentation improvements increment the patch version. Dataset references, taxonomy and other derived schemas, and benchmark membership have separate version identities. Do not change an approved reference simply because the software version changes. v1.0.0 is reserved until the intended research features and acceptance gates are complete. See [CHANGELOG.md](CHANGELOG.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [development strategy](docs/development_strategy.md) for branch, validation and acceptance procedures. Preserve historical receipts and split locks during migration.

For candidate-only spatial registration, run `python scripts/register_ossdd.py --component <verified-component> --base-model <verified-model> --max-patches 128`. See [OSSDD integration](docs/ossdd_integration.md#v0215-native-grd-registration-and-association-candidates) for the pilot, validation, limitations and repeat evidence.
