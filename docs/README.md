# Documentation guide

Start with the [v0.20 workflow](v0.20_canonical_vtor.md) and the [quick start](../README.md#quick-start). The default validation now builds canonical VTOR, enhanced VTOR, unsplit VQA and finally the group-stratified benchmark. Earlier release guides document historical behavior and artifacts; their commands are not the current end-to-end workflow.

| Audience | Guide | Purpose |
| --- | --- | --- |
| All | [v0.20.3 scientific baseline](v0.20.3_scientific_baseline.md) | Verified counts, exact fingerprints, scientific limitations and release boundaries |
| All | [v0.20.2 independent benchmark audit](v0.20.2_benchmark_audit.md) | Standalone audit, statistics, figures and group diagnostics |
| All | [v0.20 canonical VTOR and stratified VQA benchmark](v0.20_canonical_vtor.md) | Current five-stage pipeline, exact model interfaces, test and acceptance plan |
| User | [Preparation workflow](preparation_workflow.md) | Installation-independent setup, reuse, recovery, data preservation |
| Developer | [Structural harmonization](structural_harmonization.md) | Repairs, filename normalization, controlled diagnostic transactions |
| Reviewer | [Reference snapshot](reference_snapshot.md) | Approved populations, exact fingerprints and reference capture |
| User/developer | [Validation](validation.md) | Acceptance and regression checklist |
| Researcher | [Research methods](research_methods.md) | Source papers, data dictionary and scientific interpretation |
| Researcher | [Vessel taxonomy](vessel_taxonomy.md) | Implemented independent taxonomy and completion policy |
| Researcher | [Observation reconstruction](observation_reconstruction.md) | Implemented initial evidence-linked observation and vessel graph; planned extensions |
| Researcher | [Sentinel-1 enrichment](sentinel1_enrichment.md) | Proposed exact source-product recovery, geometry, calibration and independent imagery |
| Researcher | [OSSDD integration](ossdd_integration.md) | Validated v0.21 source ingestion, VTOR evidence, native geometry, diagnostics and limits |
| Researcher | [v0.21 decision register](v0.21_scientific_decision_register.md) | Approved OSSDD policy, final validation and deferred scientific work |
| Researcher/developer | [v0.22 acquisition and registration](v0.22_sentinel1_registration.md) | Canonical and supplemental acquisition, registration evidence, integrity and validation |
| Researcher | [v0.22.14 final scientific closeout](v0.22.14_scientific_closeout.md) | Final workstation evidence, limitations, review queue and immutable component identities |
| Researcher/developer | [v0.23 decision register](v0.23_scientific_decision_register.md) and [operational guide](v0.23_sentinel1_enrichment.md) | Approved scientific policy and metadata-only inventory / read-only review |
| Researcher/developer | [v0.23.1 orbit and geometry](v0.23.1_orbit_and_geometry.md) | Family discovery, verified POEORB acquisition, independent geometric diagnostics and local validation |
| Researcher/developer | [v0.23 handoff](v0.23_handoff.md) | Starting prompt: additional Sentinel-1 products and geometric refinement |
| Researcher/developer | [v0.22 decision register](v0.22_scientific_decision_register.md) | Approved development policy and deferred decisions |
| Researcher/developer | [v0.22 handoff](v0.22_handoff.md) | Proposed original Sentinel-1 scene acquisition and registration plan; starting prompt |
| Researcher | [Research benchmarks](research_benchmarks.md) | Current stratified split, historical quality policy, proposed benchmark extensions |
| Researcher | [Visual question answering](visual_question_answering.md) | Implemented classification, regression and provisional directional VQA |
| Researcher | [VQA provenance](vqa_answer_provenance.md) and [directional curation](vqa_curation.md) | Field lineage and review |
| All | [Current scientific policy](current_scientific_policy.md) | VTOR verification scope, historical VQA baseline and candidate label policy |
| Developer | [v0.17 geometry handoff](v017_geometry_handoff.md) | Historical geometry feature specification and handoff |
| Researcher/developer | [v0.17 final scientific decision register](v0.17_scientific_decision_register.md) | Accepted decisions, validation statistics, limitations and deferred work |
| Researcher/developer | [Directional recovery](v017_directional_recovery.md) | Report paths, candidate policies and validation workflow |
| Release reviewer | [Dataset publication](dataset_publication.md) | Proposed release profiles, rights and provenance gate, Hub/Kaggle packaging |
| Researcher/developer | [VTOR structural foundation](vtor_data_model.md) | Normalized provisional catalog and local validation |
| Researcher/developer | [v0.18 decision register](v0.18_scientific_decision_register.md) | Approved VTOR architecture and open scientific decisions |
| Researcher/developer | [VTOR identity diagnostics](vtor_identity.md) | Multi-attribute candidate discovery and geographic consistency |
| Researcher/developer | [VTOR graph modeling](vtor_graph.md) | Parquet-backed NetworkX and conflict-aware entity review |
| Researcher/developer | [Vessel-centered review](vtor_vessel.md) and [schema inventory](vtor_schema.md) | Target, event, encounter and vessel hypotheses, source tracing and local validation |
| Developer/reviewer | [VTOR consolidation](v0.19_vtor_consolidation.md) | [Historical rebuild](v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset), runtime settings and D32–D43 |
| Researcher/developer | [v0.19 decision register](v0.19_scientific_decision_register.md) | Evidence boundaries and release checks |
| Researcher | [Future kinematic validation](vtor_kinematic_validation.md) | COG/SOG projection validation plan |

## Machine-readable inputs (do not consolidate into prose)

- `tests/reference_snapshots/preparation_manifest.csv.gz` and `.json`: pinned canonical path/byte transformation and population evidence.
- `tests/reference_snapshots/standardized_consolidated.json`: immutable pre-migration scientific fingerprint anchor.
- `tests/reference_snapshots/standardized_width.json`: current scientific reference, generated by the first successful v0.11.1 setup.
- `taxonomy/source_taxonomies_v2.json`: active AIS/MarineTraffic policy (taxonomy 0.2.3).
- `taxonomy/vessel_taxonomy_v1.json`, `taxonomy/observed_label_profile.json` and [legacy hybrid notes](taxonomy/legacy_hybrid_v1.md): compatibility and research history, not the current preferred label policy.
- `source_mapping.json`: original notebook-to-module derivation and source hashes.

These files are runtime or historical evidence. Editing documentation does not revise them.

## Maintenance conventions

Each research plan explicitly distinguishes implemented capabilities from proposals, identifies inputs, output schema, invariants, evaluation and acceptance gates. Prefer links rather than restating entire workflows. Place new labels and derived data in `enhancements/` and keep source references immutable. Version research products independently of software. Never commit source downloads, generated data or access credentials inadvertently. Before any external release, review the rights to **all** source-derived fields and artifacts, including public repository manifests and aggregate profiles.

For earlier migrations see the [width schema](width_migration.md), [layout](layout_migration.md) and [structural harmonization](structural_harmonization.md) guides. The [development strategy](development_strategy.md) covers local validation and GitHub evidence.
