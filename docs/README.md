# Documentation guide

Use the root [README](../README.md) for motivation, quick start and roadmap. Each guide below owns a distinct responsibility; historical release details belong in the [changelog](../CHANGELOG.md) rather than the current operating instructions.

| Audience | Guide | Purpose |
| --- | --- | --- |
| User | [Preparation workflow](preparation_workflow.md) | Installation-independent setup, reuse, recovery, data preservation |
| Developer | [Structural harmonization](structural_harmonization.md) | Repairs, filename normalization, controlled diagnostic transactions |
| Reviewer | [Reference snapshot](reference_snapshot.md) | Approved populations, exact fingerprints and reference capture |
| User/developer | [Validation](validation.md) | Acceptance and regression checklist |
| Researcher | [Research methods](research_methods.md) | Source papers, data dictionary and scientific interpretation |
| Researcher | [Vessel taxonomy](vessel_taxonomy.md) | Implemented independent taxonomy and completion policy |
| Researcher | [Observation reconstruction](observation_reconstruction.md) | Implemented initial evidence-linked observation and vessel graph; planned extensions |
| Researcher | [Sentinel-1 enrichment](sentinel1_enrichment.md) | Proposed exact source-product recovery, geometry, calibration and independent imagery |
| Researcher | [OSSDD integration](ossdd_integration.md) | Proposed detection/segmentation annotations and association |
| Researcher | [Research benchmarks](research_benchmarks.md) | Current fixed split, quality policy, proposed benchmark extensions |
| Researcher | [Visual question answering](visual_question_answering.md) | Proposed classification, regression and other metadata-grounded VQA |
| Release reviewer | [Dataset publication](dataset_publication.md) | Proposed release profiles, rights and provenance gate, Hub/Kaggle packaging |

## Machine-readable inputs (do not consolidate into prose)

- `reference_snapshots/preparation_manifest.csv.gz` and `.json`: pinned canonical path/byte transformation and population evidence.
- `reference_snapshots/standardized_consolidated.json`: approved scientific fingerprint reference.
- `taxonomy/source_taxonomies_v2.json`: active AIS/MarineTraffic policy (taxonomy 0.2.0).
- `taxonomy/vessel_taxonomy_v1.json`, `taxonomy/observed_label_profile.json` and [legacy hybrid notes](taxonomy/legacy_hybrid_v1.md): compatibility and research history, not the current preferred label policy.
- `source_mapping.json`: original notebook-to-module derivation and source hashes.

These files are runtime or historical evidence. Editing documentation does not revise them.

## Maintenance conventions

Each research plan explicitly distinguishes implemented capabilities from proposals, identifies inputs, output schema, invariants, evaluation and acceptance gates. Prefer links rather than restating entire workflows. Place new labels and derived data in `labels/` and keep source references immutable. Version research products independently of software. Never commit source downloads, generated data or access credentials inadvertently. Before any external release, review the rights to **all** source-derived fields and artifacts, including public repository manifests and aggregate profiles.

Documentation consolidation (v0.10.1): the former `filename_standardization.md` was merged into `structural_harmonization.md` because both describe the same source-preparation decisions and diagnostic transactions. The obsolete v0.2 validation instructions were replaced by a current acceptance checklist. Benchmark methods and quality scoring now live in `research_benchmarks.md`; the research data dictionary remains in `research_methods.md`.
