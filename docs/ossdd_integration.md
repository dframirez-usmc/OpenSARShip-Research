# Improvement 7 — OpenSARShip-Ship Detection Dataset (OSSDD) integration

**Status: proposed.** No OSSDD imagery, masks, annotations or source-product registrations have been imported. The original OpenSARShip chips focus on a selected vessel; a detector requires spatial annotations for all labeled objects in a defined image region, including background and crowded contexts.

## Source and opportunity

Hammer et al., [OSSDD – a New Open Dataset for Sentinel-1 Ship Detection](https://arxiv.org/abs/2608.01963) (2026), describe a dataset built from OpenSARShip 1.0 with 15,197 SAR amplitude patches in VV/VH and 55,759 annotated ships. These are the paper's reported counts; verify the number of paired patches, single-band files, instances and splits independently from the actual downloaded revision. The [author-hosted Hugging Face dataset](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset) offers ZIP and WebDataset formats, GRD float TIFFs, axis-aligned/rotated boxes, binary masks and metadata. The card describes 700 × 700 train patches and 512 × 512 validation/test patches. Do not assume these contexts coincide with the small OpenSARShip classification chips or cover OpenSARShip 2.0/SLC.

The dataset card currently identifies its annotations, metadata and code as CC BY-NC-SA 4.0 (the prose uses an inconsistent short title; the SPDX-like tag and license identifier specify NonCommercial/ShareAlike). Confirm with authors before reuse beyond the stated terms. Underlying Sentinel imagery remains subject to Copernicus terms; see [publication and licensing](dataset_publication.md). Pin the exact dataset revision and license evidence before importing data.

## Proposed integration procedure

1. Inspect archive/shard manifests, dataset card, metadata CSV and annotation grammar; verify checksums, sizes, product/polarization presence and annotation counts. Download only after size and license review; store independently under proposed `downloads/ossdd/`. Preserve authors' original train/val/test split in source metadata. A new split for this project is not a replacement for their benchmark.
2. Build an OSSDD patch inventory keyed by original patch ID, source product or candidate product, window, polarization, dimensions and content hash. The published `metadata.csv` includes file name, split and land coverage/class; inspect actual filenames and source geolocation before assuming exact product/window identifiers exist. Prefer exact source-product and pixel-window matches. Use [Sentinel-1 enrichment](sentinel1_enrichment.md) and verified coordinate mappings to resolve offsets. Use correlation/registration only as documented supporting evidence when exact metadata is absent. Never match by vessel class alone.
3. Parse `Metadata_aabb`, `Metadata_rbb` and `Rotated_Masks`. Maintain native coordinates (top-left image origin as described in the card), declared box count, source line/instance index, format and native image dimensions. Verify actual endpoint inclusivity and angle convention before converting. A rotated rectangle should retain corners (or source geometry) and the documented angle definition; do not force incompatible OpenCV/YOLO angle conventions. Compute AABB only from verified geometry and record derivation. Binary masks are not automatically instance masks.
4. Register patch-to-source and classification-chip-to-source coordinate systems. Translate boxes only where the mapping is supported and validate pixel overlays. A larger scene may include many ships: link the OpenSARShip observation to one instance only where spatial/registration and acquisition evidence support a unique match. Preserve all other detected instances without assigning the central vessel's class or dimensions to them. GRD-to-SLC correspondence requires geometry-aware transformation and uncertainty validation; no direct reuse of GRD pixel coordinates in SLC.
5. Preserve unmatched, ambiguous, partial and out-of-bounds cases. For a crop intersecting a box, retain original full geometry and clipped geometry separately, with visible area fraction and truncation flag. Do not create a positive match from a nearest center without validated uncertainty; do not mark unlabeled regions as negatives unless the annotation coverage supports that claim.

## Annotation schema proposal

| Field group | Proposed representation |
| --- | --- |
| Patch | `ossdd_patch_id`, source revision, `scene_id` (nullable), source window/transform, polarization-specific image IDs, native dimensions, file hashes |
| Detection | `instance_id`, original annotation reference, native AABB, rotated corners/angle convention, optional mask reference, object category (`ship` unless more evidence) |
| Association | `observation_id` (nullable), match method, candidate IDs, registration residual, IoU/center distance, match status, clipping/truncation flags |
| Provenance | Source split, source URL, license, source/derived hashes, transform and schema version, review evidence |

Proposed output `enhancements/metadata/ossdd/v0.1.0/` contains patch/instance relations, transform manifests, observation links, audit summaries and contact sheets. Preserve original labels separately from derived COCO-style `[x,y,w,h]` (pixel units, explicit endpoint convention) and rotated-box exports. Pair VV/VH only after coordinate/shape verification. Do not modify canonical image filenames, existing annotations or source references.

## Benchmark design and acceptance

Report patch-level and instance-level counts, paired-band coverage, exact/ambiguous/no-match population, duplicate content/window overlap and cross-source split overlap. Use manually reviewed overlays for registration acceptance; verify every parsed box has valid positive extent and supported bounds, masks align with source chips, and transforms round-trip within pilot-defined tolerances. Keep a set of failure examples, including crowded port contexts and boundary targets. Use object-level precision/recall, AP at IoU thresholds, small-object strata and rotated AP as appropriate, recording score/IoU definitions. Do not equate AABB area with hull footprint or physical length.

A future unified benchmark must prevent leakage from overlapping windows, shared Sentinel-1 products/data takes, repeated known vessels and identical content across OSSDD and OpenSARShip. Preserve source split for reproducing the paper, then construct a distinct explicitly versioned joint split if feasible; do not alter the current frozen classification split. Evaluate detection, classification of matched instances, and later detection-conditioned VQA separately. Noncommercial/share-alike constraints must remain attached to adapted OSSDD annotations even if imagery is independently regenerated. The public-release gate is separate from research acceptance.

Sources checked 2026-12-07: [paper](https://arxiv.org/abs/2608.01963), [dataset card, schema and license](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset), [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
