# Improvement 5 — Observation-centric dataset reconstruction

**Status: v0.11.1 accepted; v0.12.0 layout and regenerated products pending local acceptance.** The canonical ETL already builds stable product-specific observation IDs, image links, candidate canonical/vessel groups and a provisional vessel-group index in the v0.10 taxonomy product. This plan formalizes them without treating uncertain identity or equivalent acquisition candidates as established truth. It is a prerequisite for coherent multi-image learning, metadata recovery, detection integration and leakage-controlled evaluation.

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

## Research design and extension plan

1. Load verified compiled tables, redundancy evidence, native image characteristics and the source-specific [taxonomy product](vessel_taxonomy.md). Export a normalized relation table for every image/observation/event/vessel association; validate keys, cardinalities and source coverage before aggregating.
2. Add versioned candidate-edge records (method, shared identifiers, temporal/spatial evidence, source rows, ambiguity and decision). Preserve known conflicts; do not use transitive membership alone to propagate labels. Retain uncertain alternative crop associations rather than delete otherwise valid images.
3. Create per-observation metadata views with links to original XML, image representations, acquisition fields and enrichment records. Keep individual image IDs and paths even for dual-polarization paired views. Generate a view selector by product type, representation, polarization and task eligibility, not a single hard-coded representative image.
4. Keep a separate vessel-level static-attribute evidence view and acquisition-level dynamic attribute view. For classification reuse the conservative direct donor rule; for dimensions compare repeated measurements in the same units and definition, account for conversion/rebuilds, time gaps, identifier ambiguity and source dependence. Do not propagate a position, heading, speed, timestamp, cargo hazard or SAR-derived measured length to another acquisition. A consensus value must retain its contributing records, method and uncertainty.
5. Validate missing-label completion with masked observed records, donor availability, coverage/conditional agreement and conflict counts; stratify by class/source/time gap. Preserve observed-only evaluation and prevent donor leakage across split boundaries. Do not call agreement independent ground truth.

## Planned output design

`enhancements/metadata/observation_reconstruction/v0.1.2/`: manifest, schema, product observations, image links, canonical-event memberships, candidate-vessel memberships, edge evidence, static/dynamic attribute tables, review and summary. Use sorted deterministic JSON or Parquet for larger relations; include canonical reference fingerprint, source policy and generator versions, exact hashes and rights lineage. Files are supplemental, not inserted into `dataset/`. Avoid absolute paths. A future reconstructed chip gets a distinct derived-image ID with explicit parent links; never replace the original ID.

## Acceptance gates

- All canonical source records and identifiers retained; every derived link has valid endpoints. No orphan IDs, duplicate primary keys, silent overwrites or unnoticed one-to-many joins.
- Full reference comparison remains unchanged; alternative relation policies are published as new versions.
- Audit direct/ambiguous/conflict edges and report group-size distributions. Show that image-level duplicates cannot cross the intended split constraint.
- Review repeated-vessel metadata recovery results before extending inference to new attributes. Preserve donor provenance; research tasks select whether imputed labels are allowed.
- Rights review applies to original coordinates, identity data, source-derived indices and labels as well as imagery. See [publication plan](dataset_publication.md).

## Implemented in software v0.11.0; current product 0.1.1

The current implementation consumes the approved canonical ETL and the already generated taxonomy v0.2.2. It does not modify either. Run `python scripts/build_enhancements.py --offline` after setup; the command revalidates the archives and canonical file checksums, reuses compatible ETL checkpoints, and publishes under `enhancements/metadata/observation_reconstruction/v0.1.2/`. The same API is used in `notebooks/Build_Enhancements.ipynb`. If the taxonomy artifact is absent, generate it first. No deletion of reports, outputs or labels is required. Repeated publication verifies the same version byte-for-byte or refuses to overwrite it; a changed policy needs a new product version.

### Generated relations and research views

- `products/*.json`: one file per source product, every original observation, image IDs, source XML ID, candidate group keys, both original and completed taxonomy views, identity evidence, dynamic observation attributes, and static-attribute evidence. Raw XML and normalized values remain distinct; identity/metadata do not constitute independently verified truth.
- `image_links.jsonl`: one row per physical representation, with portable dataset-relative path, file hash, source image ID, polarization, image characterization and exclusion policy. `product_index.json` records known acquisition attributes.
- `relations/*.jsonl`: original canonical-event, vessel, data-take and split-constraint memberships; vessel identity edges, cross-product candidate edges and strict split constraint edges from Phase 6. Edges retain original evidence and statuses. Group membership is not a proof of direct identity. Per-vessel observed static-field variation includes valid observation count, distinct data takes, min/max, range and median of take medians.
- `completion_audit.json`: every static value recovered, with donor observation IDs, original source values, acquisition times, data-take IDs, matching identity basis and consensus spread. `policy.json` documents thresholds. No values are written back into source XML or the compiled checkpoint.
- `cohorts.json`, `rough_ais_review.json`, `summary.json`: classification coverage, unusual object and image quality review, provisional AIS interpretations, observed and completed task candidate counts, missingness, measurement variation and holdout diagnostics. These are **review/task cohorts, not split assignments**.
- `manifest.json`: immutable artifact file hashes, approved reference fingerprints and exact taxonomy-manifest lineage.

### Static-attribute recovery policy

Only missing normalized values are candidates: AIS length/width; MT length overall/width extreme, gross tonnage, deadweight and year built. Do not conflate AIS and MT definitions; do not impute SAR manual length, geolocation, heading, speed, draught, acquisition time, sensor metadata or operational/cargo qualifiers. The existing numeric values remain visible if flagged invalid (e.g. width exceeds length or year built is after acquisition). Invalid original values are not automatically replaced. Do not infer from the previously inferred value of a peer. Use directly matching accepted MMSI or IMO, reject contradictory identifiers or any group flagged for identity conflict, and reject groups containing a reported non-vessel or ambiguous offshore structure.

For missing values, require at least one distinct donor data-take other than the recipient's entire data-take (v0.1.4). Every valid directly matched observed donor must agree within a field-specific screening tolerance: 1 m or 2% of the consensus (whichever is larger) for length, 0.5 m or 2% for width, 1 unit or 1% for tonnage/deadweight, and exact year agreement. Use the median of per-data-take medians (equal weight to each take); check the spread across all donor observations before accepting. Preserve the donor range and tolerance, not a fabricated uncertainty interval. A year must be plausible at recipient and donor acquisition. Completed geometry pairs with width exceeding length are review-only. These thresholds are initial conservative research policy, not calibrated physical tolerances. Single-take recovery is explicitly marked as lower-support evidence; two or more takes retain a separate support tier. Original values, identity checks and all tolerance checks remain unchanged. A holdout excludes the entire recipient take and reports conditional within-tolerance agreement and mean absolute error for original valid values; same-vessel reports can still be dependent. Inferred labels are not automatically eligible for the supervised benchmark.

### Classification-unlabeled and unusual-object cohorts (validated v0.10 run)

From the full uploaded v0.10 taxonomy reports, 15,115 observations have both completed classifications, 45 have MT only and 537 have neither. The 45 comprise 34 provisional vessel/structure mappings and 11 reported non-vessel records (eight navigation aids, two platforms, one aircraft). Provisional AIS candidate descriptions and, where meaningful, possible modern codes are emitted separately; the existing completed AIS classification is **not** replaced. A drilling jack-up is flagged as an ambiguous offshore structure; do not force it into a vessel label. Original object reports are not visually confirmed. These observations are excluded from the new *ship-task candidate masks*, not from the catalog; eventual open-set/negative examples require visual review.

The earlier complete filename audit links all 537 type-unlabeled observations to positive SAR manual-length annotations (19–398 m, median 82 m). AIS length/width are positive for 323/295; MT length/width for 294/294; 380 have AIS or MT length and 362 have a complete dimension pair from at least one of the two sources. These are availability counts, not measurement validity or final benchmark eligibility. 480 have accepted identity evidence, 57 do not; 383 candidate vessel groups represent this subset. The compiled full-corpus run will additionally measure tonnage, year, geometry and context availability, not inferred from the filename audit. Use these observations for appropriate quantitative tasks or qualitative inspection, not a supervised classification test set with invented targets. Do not reserve individual observations from a vessel already assigned to TRAIN as an independent test. All split memberships and original benchmark behavior are unchanged.

The new task candidate masks require a nondegenerate native Patch, native decode/hash verification and finite/nonzero data for that Patch, and appropriate source availability. They are intentionally preliminary; apply the existing task-specific benchmark quality, split, donor-lineage and outlier policies before constructing training or evaluation datasets. For observed-only evaluation use `*_observed` keys; for exploratory training, `*_completed` keys include inferred values with explicit provenance. Do not feed metadata fields, filenames, dimensions encoded in filenames, or identifiers to the model when those are targets or leak answers. Image paths and identity metadata are local provenance, not cleared-for-publication annotations.

### Library usage

```python
from pathlib import Path
from opensarship import (generate_observation_reconstruction,
                         load_observation_reconstruction,
                         select_reconstructed_images)
root = Path.cwd()
# Generate once after setup and taxonomy validation.
path, summary = generate_observation_reconstruction(root, offline=True)
df_observations = load_observation_reconstruction(root)
df_images = select_reconstructed_images(root, representation='Patch_Uint8',
                                        polarization='VV',
                                        task='sar_manual_length_observed')
# Resolve image paths with root / 'dataset' / dataset_relative_path.
# Join to the frozen split before selecting experimental examples.
```

The source-data reference is unchanged. Full-corpus static recovery counts, new task masks and the new artifact have not yet been validated on the researcher's workstation. No external registry data, new geolocation, hybrid taxonomy or VQA pairs are generated by this release. See [Sentinel-1 enrichment](sentinel1_enrichment.md) and [research benchmarks](research_benchmarks.md) for next stages.

The v0.11.0 full-corpus run validated 352 recovered static values across 89 observations. The v0.11.1 product uses the renamed MT width fields and the new source reference, but does not change the recovery policy. See [width migration](width_migration.md).

## Current policy

See [current scientific policy](current_scientific_policy.md) for identity-history adjudication and the v0.16.4 donor audit motivating the one-take change. Completion audit records `donor_support` and donor count. `static_recovery_support_counts` distinguishes single and multiple independent takes; no claim of independent ground truth.
