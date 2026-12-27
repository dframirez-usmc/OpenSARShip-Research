# Improvement 7 — OpenSARShip-Ship Detection Dataset (OSSDD) integration

**Status: v0.21.4 structural VTOR component implemented; v0.21.3 standalone source catalog validated on the workstation. Full structural-component workstation replay pending.** No source-product registrations or physical geometry measurements have been accepted. The original OpenSARShip chips focus on a selected vessel; a detector requires spatial annotations for all labeled objects in a defined image region, including background and crowded contexts.

## Source and opportunity

Hammer et al., [OSSDD – a New Open Dataset for Sentinel-1 Ship Detection](https://arxiv.org/abs/2608.01963) (2026), describe a dataset built from OpenSARShip 1.0 with 15,197 SAR amplitude patches in VV/VH and 55,759 annotated ships. These are the paper's reported counts; verify the number of paired patches, single-band files, instances and splits independently from the actual downloaded revision. The [author-hosted Hugging Face dataset](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset) offers ZIP and WebDataset formats, GRD float TIFFs, axis-aligned/rotated boxes, binary masks and metadata. The card describes 700 × 700 train patches and 512 × 512 validation/test patches. Do not assume these contexts coincide with the small OpenSARShip classification chips or cover OpenSARShip 2.0/SLC.

The dataset card currently identifies its annotations, metadata and code as CC BY-NC-SA 4.0 (the prose uses an inconsistent short title; the SPDX-like tag and license identifier specify NonCommercial/ShareAlike). Confirm with authors before reuse beyond the stated terms. Underlying Sentinel imagery remains subject to Copernicus terms; see [publication and licensing](dataset_publication.md). Pin the exact dataset revision and license evidence before importing data.

## v0.21.4 workstation workflow

Install the optional OSSDD dependencies (included in the regular requirements):
`python -m pip install -r requirements.txt` or `python -m pip install -e ".[parquet,ossdd]"`.

Source revision: `46cee3d9e4ff8b4716e2ea5bbe2934e13cb36460`.
Publisher archive SHA-256: `a3954adc83680cef05ca5b5e534ea500f33b8512814a3ab5d47bdb6a3135e043`.
[Revision](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset/commit/46cee3d9e4ff8b4716e2ea5bbe2934e13cb36460) · [Archive fingerprint](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset/blob/main/ossdd.zip).
The root ZIP is approximately 14.4 GB. Allow sufficient space for the archive,
expanded source files, Hub cache and derived catalogs (the setup checks free
space before transfer and staged extraction). The default pipeline never
automatically downloads OSSDD.

```bash
python scripts/setup_ossdd.py --dry-run
python scripts/setup_ossdd.py --check-auth --prompt-token
python scripts/setup_ossdd.py --prompt-token
python scripts/setup_ossdd.py --anonymous
python scripts/setup_ossdd.py --check-annotations
python scripts/setup_ossdd.py --offline
python tools/validate_release.py --profile ossdd --yes
```

Choose **one** of the download commands. Use a Hugging Face read-only token
from [your account tokens](https://huggingface.co/settings/tokens) in the hidden
prompt (blank = anonymous), or omit the authentication flags to use `HF_TOKEN`
or an existing `hf auth login` credential, falling back to anonymous when none
is available. The token is only passed to the official Hub client and is not
persisted by this project. Never include tokens in CLI arguments, notebooks,
reports or GitHub issues. `--anonymous` explicitly disables credentials even
when logged in. `--yes` authorizes unattended transfer, not scientific
acceptance. Hugging Face Xet-backed transfers can benefit from authenticated
access; throughput depends on service quotas and network conditions. For
optional transfer tuning consult the [Hub download documentation](https://huggingface.co/docs/huggingface_hub/en/package_reference/file_download).
An invalid credential does not silently trigger an anonymous download.
The optional `--check-auth --prompt-token` command requests a transient token
and verifies it with the Hub identity endpoint, then checks access to the
exact pinned ZIP using file metadata (no archive/README transfer). Blank
input explicitly selects anonymous access. A successful token check prints
`Hugging Face authentication: PASSED (token accepted by Hub)`; a subsequent
`OSSDD pinned archive access: PASSED` confirms the metadata request succeeded
for the exact pinned revision, not that the full transfer has completed.
No username, token, request URL, or response body is logged. Errors provide
sanitized status codes and categories (401 invalid/expired credential,
403 permission, 404 pinned source unavailable, 429 throttling, network/OS
failure). Do not disable TLS verification. A failure to fetch the optional
README after successful archive access checks is reported as a warning and
does not block the ZIP download; an absent card hash remains null.
The Hub client manages transfer cache/resume. The previous v0.21.0 log
labelled a nonempty token authenticated before actually verifying it.
Normal absolute drive/UNC paths are now used at the Hub SDK boundary; local
extraction continues to use the repository's extended Windows paths.

The ZIP and upstream README (downloaded on first online acquisition) reside
under `downloads/ossdd/`, with a local source receipt. A manually downloaded
archive placed in that directory can be reused offline if its SHA-256 matches;
a missing upstream README is explicitly represented in the receipt as null.
Invalid archives or extracted trees are never silently overwritten or deleted.

### Resume after an annotation parsing failure

The v0.21.1 workstation run authenticated successfully, downloaded the pinned
14.41 GB archive, extracted and verified all 75,807 source files, then failed
on the first AABB file while cataloging 15,161 candidate patches. The supplied
source sample for patch `1aa1_0` proves that the AABB rows have five fields
(index and four coordinates), despite the upstream dataset card describing
an additional center pair. The matching RBB sample has eleven fields (index,
eight ordered corner coordinates, two explicit center coordinates). The
files contain eight AABB and six RBB objects, respectively; do not equate
their indices or force equal counts.

v0.21.2 accepts either complete coordinate-only rows (5 AABB / 9 RBB fields)
or rows with an explicit center pair (7 AABB / 11 RBB). Missing centers are
null source evidence, not calculated from the coordinates. Partial center
pairs, unknown extra fields, invalid count headers, duplicate indices and
nonfinite values remain errors. The source line and ordered coordinates are
preserved, and the catalog summary counts rows without source centers by kind.

The v0.21.2 workstation preflight checked 30,322 annotation members (15,161
of each kind). Twelve files failed only on declared-count mismatches; the
other files parsed 55,033 AABB and 53,355 RBB rows. Independent examination
of the twelve supplied files confirms six matching patch pairs with exactly
one missing one-based index per file, the same absent index in each pair.
Each kind declares 93 rows but has 87 valid rows. This is an observed source
discrepancy, not proof of why a row is absent, vessel correspondence, or a
license to infer a missing box.

v0.21.3 treats **only** a nonempty one-based set missing exactly one index
within the declared range as a warning. This applies separately to each
annotation kind; counts and identities are not reconciled across kinds.
All other count discrepancies remain fatal. Preserve all observed rows and
original indices. Catalog schema v2 stores `declared_count`,
`parsed_count`, `count_matches` and nullable `missing_instance_index` in
`annotation_files` and flags affected patches as incomplete using
`aabb_annotation_count_mismatch` or `rbb_annotation_count_mismatch`.
The absent declared index is diagnostic evidence, not a detection. No raw
source files are modified and no new physical measurements or training
eligibility decisions are made.

For an already downloaded archive, run:

```bash
python scripts/setup_ossdd.py --check-annotations
python scripts/setup_ossdd.py --offline
```

The first command reads only recognized annotation members from the local ZIP,
checks their CRCs and grammar, and aggregates failure counts and bounded
filename/line diagnostics, declared and parsed row totals for successfully parsed files, and bounded count-warning examples. It performs no network access, extraction, catalog
writes or full archive SHA-256 scan. `PASSED` and `PASSED_WITH_WARNINGS` exit zero; `FAILED` exits nonzero and takes precedence over warnings.
It is not an integrity or scientific acceptance receipt. The second command
rehashes the pinned archive, verifies the existing extracted source, and
builds the new content-addressed catalog without downloading or re-extracting
a verified source. Only proceed to catalog validation once the check passes.
There is no need to delete the archive, source tree or request a new token.

`enhancements/ossdd/source/<archive-sha256>/files/` contains the preserved
archive paths and bytes. Staged extraction rejects traversal, link and
case-collision hazards, verifies every member and hashes all extracted files.
`enhancements/ossdd/catalogs/<identity>/` holds typed Parquet tables
(`source_files`, `patches`, `rasters`, `annotation_files`, `detections`),
`summary.json`, and a manifest binding the precise source and parser identities.
Open the exact catalog directory printed by the setup:

```python
from opensarship.ossdd.catalog import Catalog
catalog = Catalog("enhancements/ossdd/catalogs/<identity>")
patches = catalog.read("patches").to_pandas()
rbb = catalog.read("detections", filters=[("annotation_kind", "=", "rbb")])
```

Every source file is retained, including unrecognized files; missing or
inconsistent patch roles and header/geometry flags are reported for review.
Unsupported count discrepancies, malformed annotation rows and nonfinite coordinates stop ingestion. Review count-warning patches before any downstream scientific acceptance.
AABB and RBB indices are separate source-scoped namespaces; no cross-kind
correspondence, metric measurements or geographic transforms are inferred.
Source splits are retained, not reused as the current VQA benchmark.
The completed workstation source-catalog run established actual filename conventions, counts and parser coverage; native dimensions and raw GeoTIFF tags are evidence only, not validated physical geometry.
The OSSDD profile performs software checks and offline verification/ingestion;
it does not publish logs or detailed evidence and never modifies `dataset/`.
Inspect the local `ossdd.json` and catalog `summary.json`; repeat for matching
digests. Do not compare reported ship counts as unique vessel counts.

See [the approved v0.21 decision register](v0.21_scientific_decision_register.md).

## v0.21.4 — Structural OSSDD VTOR component

The workstation v0.21.3 offline ingestion completed successfully: 75,807 verified
source files, 15,161 source patches (10,666 train, 1,459 val, 3,036 test), 45,483
rasters (10,666 with raw GeoTIFF tags), 55,120 AABB and 53,442 RBB rows.
15,155 patches are structurally complete; the same six patches have count
warnings. 17,863 AABB rows lack source centers; 3,183 annotation rows have
outside-pixel-center-bound flags and 1,313 touch pixel-center boundaries.
These are diagnostics, not calibrated endpoint conventions or exclusions.

Build from the exact verified source catalog path printed by ingestion. There
is no latest-directory discovery and no implicit rebuild or network access.

```bash
python scripts/build_ossdd_vtor.py --catalog "enhancements/ossdd/catalogs/<identity>"
python tools/validate_release.py --profile ossdd-vtor --ossdd-catalog "enhancements/ossdd/catalogs/<identity>" --yes
```

Use one command depending on whether software checks and a local receipt are
needed. Default component construction independently verifies the source
catalog manifest and all catalog relations, checks the pinned release and
extracted inventory manifest, reconciles file coverage, keys and relationships,
and verifies projected Parquet tables by replay from the exact catalog.
It does **not** rehash 75,807 source payloads on every component open. Add
`--verify-source` to the script (or `--verify-ossdd-source` to the validation
profile) for complete ZIP and extracted-file byte verification. Individual
source access via `Component.source_path(file_id)` checks the referenced bytes.

The component resides at `enhancements/vtor/ossdd/components/<identity>/`.
It binds the exact native catalog and extracted inventory, not copies of the
imagery or native annotation tables. It adds four typed relations:

| Relation | Meaning |
| --- | --- |
| `source_releases` | Pinned repository/revision/archive, source license, inventory and catalog identities |
| `patch_contexts` | Patch and metadata-file link; nullable source product, window and transform, unresolved registration and unevaluated observation association |
| `graph_nodes` | Namespaced release, source-file, patch, raster, annotation-file and detection nodes |
| `graph_edges` | Exact source relationships (file/patch/release, metadata, raster bytes, annotation bytes, detection origin and patch) |

All five native catalog relations remain accessible by reference. Native VV,
VH and binary masks remain distinct rasters; AABB/RBB detections have
independent IDs, and no mask-to-instance, AABB-to-RBB or detect-to-vessel
association is inferred. Metadata CSV and TIFF tags remain original evidence.
No Sentinel-1 product, scene, time, acquisition window or metric transform is
invented. The graph's unique node/edge identities and endpoint coverage are
verified explicitly; independent replay rejects logically changed graph
tables even if their manifest file hashes were recomputed. With the observed
workstation source roster, the expected component contains 275,336 nodes and
550,668 edges (confirmed on a synthetic scale projection, not the full real catalog). NetworkX is an
optional analytical view only.

```python
from opensarship.ossdd.vtor import Component
c = Component(ROOT, "enhancements/vtor/ossdd/components/<identity>")
patches = c.read("patches")
boxes = c.read("detections", filters=[("annotation_kind", "=", "rbb")])
contexts = c.read("patch_contexts")
graph = c.graph(node_types={"ossdd.patches", "ossdd.detections"})
```

To explicitly attach to a previously validated canonical or enhanced VTOR model,
supply its exact path as a second argument (replace both placeholders):

```bash
python scripts/build_ossdd_vtor.py --catalog "enhancements/ossdd/catalogs/<identity>" --base-model "enhancements/vtor/models/enhanced/<identity>"
```

The script prints the pointer-only composition under
`enhancements/vtor/ossdd/models/<identity>/`, separately binding both manifest
hashes. Reopen using `opensarship.ossdd.vtor.Model(ROOT, model_path)`.
`model.read("canonical.observations")`, `model.read("enhanced.metadata.target_features")`
(when enhanced mode is available), and `model.read("ossdd.detections")` use
their own namespaces; `model.graph(mode="canonical")` or enhanced mode
returns a disjoint union. No edges connect OSSDD to canonical observations,
vessels, times or scenes in this milestone. This intentionally leaves the
legacy model generator and fingerprint unchanged: no canonical or benchmark
rebuild is required, nor does the component alter existing VQA inputs.

The new notebook `Explore_OSSDD_VTOR.ipynb` mirrors the explicit build and
query workflow. Review the local component summary and `ossdd-vtor.json`,
and compare warm-run digests. Workstation structural acceptance precedes
v0.21.5 registration/spatial association.

## Proposed integration procedure (subsequent milestones)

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

The validated standalone catalog under `enhancements/ossdd/catalogs/<identity>/` is the starting point; subsequent content-addressed VTOR enrichment components will contain transform manifests, observation links, audit summaries and contact sheets. Preserve original labels separately from derived COCO-style `[x,y,w,h]` (pixel units, explicit endpoint convention) and rotated-box exports. Pair VV/VH only after coordinate/shape verification. Do not modify canonical image filenames, existing annotations or source references.

## Benchmark design and acceptance

Report patch-level and instance-level counts, paired-band coverage, exact/ambiguous/no-match population, duplicate content/window overlap and cross-source split overlap. Use manually reviewed overlays for registration acceptance; verify every parsed box has valid positive extent and supported bounds, masks align with source chips, and transforms round-trip within pilot-defined tolerances. Keep a set of failure examples, including crowded port contexts and boundary targets. Use object-level precision/recall, AP at IoU thresholds, small-object strata and rotated AP as appropriate, recording score/IoU definitions. Do not equate AABB area with hull footprint or physical length.

A future unified benchmark must prevent leakage from overlapping windows, shared Sentinel-1 products/data takes, repeated known vessels and identical content across OSSDD and OpenSARShip. Preserve source split for reproducing the paper, then construct a distinct explicitly versioned joint split if feasible; do not alter the current frozen classification split. Evaluate detection, classification of matched instances, and later detection-conditioned VQA separately. Noncommercial/share-alike constraints must remain attached to adapted OSSDD annotations even if imagery is independently regenerated. The public-release gate is separate from research acceptance.

Sources checked 2026-12-07: [paper](https://arxiv.org/abs/2608.01963), [dataset card, schema and license](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset), [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
