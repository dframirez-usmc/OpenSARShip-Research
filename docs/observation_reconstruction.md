# Improvement 5 — Observation-centric dataset reconstruction

**Status: planned extension.** The canonical ETL already builds stable product-specific observation IDs, image links, candidate canonical/vessel groups and a provisional vessel-group index in the v0.10 taxonomy product. This plan formalizes them without treating uncertain identity or equivalent acquisition candidates as established truth. It is a prerequisite for coherent multi-image learning, metadata recovery, detection integration and leakage-controlled evaluation.

## Why reconstruct?

Several images can describe one target at one acquisition; multiple product types can describe the same acquisition; different acquisitions can observe the same vessel. Counting physical files as independent targets obscures sample size, and flattening all observations into vessel identities discards sensor and temporal information. Metadata imputation must likewise distinguish a static vessel attribute from a time-dependent measurement or reported operation.

## Entity model

| Entity | Key | Relationship and invariant |
| --- | --- | --- |
| Source product | `scene_id` | Exact original Sentinel-1 product and processing lineage |
| Mission data take | `data_take_group_id` | Shared acquisition context, possibly distinct GRD/SLC products |
| Product observation | `observation_id` | Stable source scene and target coordinates, one XML association |
| Image representation | `image_id` | Physical filepath/content identity, polarization, layout, crop extent |
| Candidate canonical event | `canonical_observation_id` | Candidate equivalent observations, retain members and pair evidence |
| Candidate vessel | `vessel_candidate_group_id` | Candidate identity across acquisitions; preserve direct evidence and conflict flags |
| Annotation | `annotation_id` | Versioned source/derivation linked to observation, image, event or vessel as appropriate |

The approved reference has 87 products, 57 data-take groups, 15,697 product observations, 12,731 candidate canonical groups, 8,734 candidate vessel groups and 119,485 images. These are counts of different entities, not nested independent sample counts. A candidate component can contain multiple identity relations; membership alone is not proof of a direct pair match. Keep the original grouping evidence and explicit accepted/ambiguous/conflicting edge statuses.

## Proposed processing

1. Load verified compiled tables, redundancy evidence, native image characteristics and the source-specific [taxonomy product](vessel_taxonomy.md). Export a normalized relation table for every image/observation/event/vessel association; validate keys, cardinalities and source coverage before aggregating.
2. Add versioned candidate-edge records (method, shared identifiers, temporal/spatial evidence, source rows, ambiguity and decision). Preserve known conflicts; do not use transitive membership alone to propagate labels. Retain uncertain alternative crop associations rather than delete otherwise valid images.
3. Create per-observation metadata views with links to original XML, image representations, acquisition fields and enrichment records. Keep individual image IDs and paths even for dual-polarization paired views. Generate a view selector by product type, representation, polarization and task eligibility, not a single hard-coded representative image.
4. Keep a separate vessel-level static-attribute evidence view and acquisition-level dynamic attribute view. For classification reuse the conservative direct donor rule; for dimensions compare repeated measurements in the same units and definition, account for conversion/rebuilds, time gaps, identifier ambiguity and source dependence. Do not propagate a position, heading, speed, timestamp, cargo hazard or SAR-derived measured length to another acquisition. A consensus value must retain its contributing records, method and uncertainty.
5. Validate missing-label completion with masked observed records, donor availability, coverage/conditional agreement and conflict counts; stratify by class/source/time gap. Preserve observed-only evaluation and prevent donor leakage across split boundaries. Do not call agreement independent ground truth.

## Proposed output

`labels/metadata/observation_reconstruction/v0.1.0/`: manifest, schema, product observations, image links, canonical-event memberships, candidate-vessel memberships, edge evidence, static/dynamic attribute tables, review and summary. Use sorted deterministic JSON or Parquet for larger relations; include canonical reference fingerprint, source policy and generator versions, exact hashes and rights lineage. Files are supplemental, not inserted into `dataset/`. Avoid absolute paths. A future reconstructed chip gets a distinct derived-image ID with explicit parent links; never replace the original ID.

## Acceptance gates

- All canonical source records and identifiers retained; every derived link has valid endpoints. No orphan IDs, duplicate primary keys, silent overwrites or unnoticed one-to-many joins.
- Full reference comparison remains unchanged; alternative relation policies are published as new versions.
- Audit direct/ambiguous/conflict edges and report group-size distributions. Show that image-level duplicates cannot cross the intended split constraint.
- Review repeated-vessel metadata recovery results before extending inference to new attributes. Preserve donor provenance; research tasks select whether imputed labels are allowed.
- Rights review applies to original coordinates, identity data, source-derived indices and labels as well as imagery. See [publication plan](dataset_publication.md).
