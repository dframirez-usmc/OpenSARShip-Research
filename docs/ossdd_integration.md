# Improvement 7 — OpenSARShip-Ship Detection Dataset (OSSDD) integration

**Status: v0.21 feature complete; final v0.21.10 workstation validation passed (704 tests and all requested stages). v0.21.10.post1 consolidates documentation only.** No source-product registrations or physical geometry measurements have been accepted. The original OpenSARShip chips focus on a selected vessel; a detector requires spatial annotations for all labeled objects in a defined image region, including background and crowded contexts.

## Source and opportunity

Hammer et al., [OSSDD – a New Open Dataset for Sentinel-1 Ship Detection](https://arxiv.org/abs/2608.01963) (2026), describe a dataset built from OpenSARShip 1.0 with 15,197 SAR amplitude patches in VV/VH and 55,759 annotated ships. These are the paper's reported counts; verify the number of paired patches, single-band files, instances and splits independently from the actual downloaded revision. The [author-hosted Hugging Face dataset](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset) offers ZIP and WebDataset formats, GRD float TIFFs, axis-aligned/rotated boxes, binary masks and metadata. The card describes 700 × 700 train patches and 512 × 512 validation/test patches. Do not assume these contexts coincide with the small OpenSARShip classification chips or cover OpenSARShip 2.0/SLC.

The dataset card currently identifies its annotations, metadata and code as CC BY-NC-SA 4.0 (the prose uses an inconsistent short title; the SPDX-like tag and license identifier specify NonCommercial/ShareAlike). Confirm with authors before reuse beyond the stated terms. Underlying Sentinel imagery remains subject to Copernicus terms; see [publication and licensing](dataset_publication.md). Pin the exact dataset revision and license evidence before importing data.

## Optional OSSDD workstation setup and source validation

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
550,668 edges (confirmed by the v0.21.4 workstation run). NetworkX is an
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

## v0.21.5 native GRD registration and association candidates

**v0.21.5.post2:** the canonical artifact family includes the version directory
`enhancements/vtor/canonical/canonical_v1/<identity>`. Association validates
that exact writer layout and retains the Windows normalization below. The
registration regression now builds and opens genuine canonical/model artifacts
from synthetic source data, including actual TIFF bytes and verified manifests.

**v0.21.5.post1:** canonical component paths are normalized to the trusted
workspace filesystem namespace before hashing portable references. This fixes
the Windows ordinary/extended-length path mismatch reported during the
v0.21.5 synthetic TIFF regression test. Previously verified canonical and
structural OSSDD components remain valid; the real pilot can be rerun with
the same exact input paths.

The workstation v0.21.4 validation (commit `50d12808d63ad2fe726ef2a2457bf921b72003e3`)
passed 633 tests and reproduced 275,336 structural nodes and 550,668 edges.
The supplied original CSV contains 15,161 rows and 39 four-character filename
prefixes, with `file_name`, split, land fraction, class and descriptive text,
but no explicit full product identifier, window coordinates or geolocation.
Do not interpret either numeric filename segment as a pixel coordinate.

Run the pilot from the repository root using an exact existing component and
canonical/enhanced model (no download or rebuild):

```bash
python tools/validate_release.py --profile ossdd-association \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> \
  --ossdd-max-patches 128 --yes
```

The deterministic pilot cycles through prefix/split groups (not a random or
representative benchmark sample); omit the patch limit for the entire source
after pilot review. The search initially grouped explicitly same-polarization numerical
OpenSARShip-1 GRD `Patch` and `Patch_Cal` TIFFs by four-hex product UID
hypothesis. The Sentinel-1 full product name is preserved, including suffix
collisions. Neither filename similarity nor TIFF tags alone establish
correspondence. Each consumed TIFF is verified against the appropriate
immutable source inventory. Eight distinctive, spaced, strict 3×3 ordinal
anchors propose integer translation offsets with at least two matching
anchors. The entire contained chip must have positive affine correlation
≥ 0.999 and normalized residual ≤ 0.045. Exact pixel equality, correlation,
residual, support, overlap and offsets are retained. Low-texture, nonfinite,
complex, partial, resampled, reversed, non-affine or non-matching chips may
be missed. Anchor-frequency and candidate-count limits are explicit audit
fields. No exhaustive cross-product search or subpixel registration is
claimed; thresholds are initial engineering choices, not validated accuracy.

A coherent ordered XML crop extent (extent or extent+1), with an explicit
target center inside the native raster, supplies a **candidate** coordinate
for box interior testing after pixel registration. XML axis/origin convention
remains unverified. The candidate scene origin is XML upper-left minus the
registered chip offset. No assumed chip midpoint, nearest box, implicit AABB
to RBB index pairing, source center substitution, or physical conversion is
used. A detection can link to multiple candidate observations; an observation
can have distinct detections in multiple patches. Competing offsets, multiple
same-kind boxes, competing observations, inconsistent origin candidates,
incomplete patches, geometry flags and capped template searches preclude a
unique review candidate. Even unique candidates require overlay review;
absence of a match is not evidence of vessel absence.

Output: `enhancements/vtor/ossdd/associations/<identity>/`, bound to both
input manifests, the canonical component, implementation, policy and pilot
limit. The existing component and all canonical and enhanced outputs are
unchanged. Seven Parquet relations are available:

| Relation | Evidence |
|---|---|
| `patch_search` | All source patches, including unsearched ones; product UID candidates and origin conflicts |
| `template_inventory` | Native chip search candidates and anchor availability |
| `raster_search` | Band-level search status and cap/proposal accounting |
| `registrations` | Exact raster/observation lineage, translation and pixel concordance |
| `detection_candidates` | Explicit detection-to-registration-to-observation links with candidate status |
| `detection_status` | One status for every original detection; unmatched and pilot-unevaluated retained |
| `repeat_groups` | Distinct patches with unique review candidates for the same observation and box kind |

```python
from opensarship.ossdd.association import Catalog
c = Catalog(ROOT, association_path)
registrations = c.read("registrations")
candidates = c.read("detection_candidates")
repeat = c.read("repeat_groups")
graph = c.graph()  # candidate-only analytical graph, not a canonical write
```

The notebook `Register_OSSDD.ipynb` mirrors the workflow and includes a source-byte-verified patch, box, chip and translated-window preview for individual registration candidates. The pilot must first
establish template availability, real translation coverage, exact-pixel
support, XML anchor support, and origin consistency. Inspect a small
stratified collection of aligned overlays before running all patches or
accepting any measurement. Zero matches is a valid auditable search outcome,
not proof that the two datasets are unrelated. Existing labels, VQA, splits
and canonical fingerprints remain unchanged. No association is scientifically
accepted or promoted in this milestone.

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

## v0.21.6 independent box dimensions and axial orientation

The v0.21.5.post2 workstation run (commit
`cc65415d46735f1d2e0246fc40bf4abe21063e27`, run
`20261228T001913Z-1c9fa114`) passed all 644 tests and the association profile.
However, 65 of 128 pilot patches lacked a product UID candidate and 63 lacked
usable templates; there were zero registrations. This validates execution,
not correspondence. The native inventory commonly lacks a per-file
polarization label for numeric Patch/Patch_Cal. v0.21.6 keeps compatible
original GRD TIFF candidates irrespective of missing labels, decodes supported
scalar and two-channel numerical layouts with verified dimensions, and searches
each eligible channel against compatible OSSDD bands. An explicit single-band
label constrains the search; otherwise the observed pixel correspondence is
candidate evidence only. Product polarization membership is not TIFF channel
order. Channel indices, source labels, screening and per-band template
diagnostics are recorded in association schema v2; v1 remains readable.
Unsearched detections are distinguished from searched-but-unmatched detections.
The controlled pilot uses the same selection salt as v1. No full scene
resolution or registration acceptance is implied; review remains required.

Geometry is independent of any registration and covers all source rows
(55,120 AABB and 53,442 RBB in the verified acquisition). It measures:

- AABB coordinate extent dx, dy and dx × dy, without +1 pixel correction;
  no vessel axis or major/minor dimensions are inferred.
- RBB strict convex quadrilateral from the four distinct corners, ordered
  cyclically for evaluation only. Invalid shapes retain their original row.
  Record quadrilateral area, center, opposite-side means, vector closure
  errors and orthogonality. Only rectangle-like boxes yield major/minor
  side candidates (the larger/smaller of the two opposite-side means).
- Image axial angle clockwise from +x (right), with +y down, modulo 180°.
  It is not a directed heading, course, true-north bearing or motion estimate.
- Conditional rounding sensitivity assumes coordinate deviations of ±0.5 px:
  AABB axis extents ±1 px; RBB side means ±sqrt(2) px. Opposite vectors must
  close within 2 sqrt(2) px; orthogonality must be within the combined
  angular sensitivity of the two averaged side vectors. Major/minor bounded
  intervals, aspect bounds and axial angle sensitivity are recorded. A major
  minus minor difference ≤2 sqrt(2) px makes axis identity ambiguous and
  angle null; an unresolved minor interval gives no finite upper aspect
  bound. These are engineering sensitivity bounds, not confidence intervals
  or proof of the annotation process.
- Incomplete source patches, uncertain paired shapes, original geometry
  flags and center discrepancies under the same sensitivity assumption
  remain explicit. Flagged candidate values are retained for review, not
  silently clipped or repaired. AABBs and RBBs are not paired or deduplicated.

Run geometry alone, or geometry plus the same pilot:

```bash
python tools/validate_release.py --profile ossdd-geometry \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> \
  --ossdd-max-patches 128 --yes
```

Without the last two input options only geometry is run. The pilot option
limits registration only; all detections are measured. The standalone
`scripts/measure_ossdd.py --component <directory>` supports an explicit
`--nominal-spacing-m` for square spacing sensitivity on unflagged RBBs.
No nominal spacing is assumed by default and all verified-metric columns
are null. Nominal values are not ground truth, georeferenced dimensions,
or VQA labels. Independent replay compares sorted Parquet rows, schema,
summary and immutable component binding at
`enhancements/vtor/ossdd/geometry/<identity>/`. Use
`opensarship.ossdd.geometry.Catalog(ROOT, directory).read()` or
`notebooks/Measure_OSSDD.ipynb` for exploration. This feature does not modify
the original boxes, canonical data, model or existing benchmark. Require
workstation geometry coverage and registration/overlay review before
scientific promotion or v0.21.7 collection metadata recovery.

## v0.21.7 satellite collection metadata and transform candidates

### Workstation evidence from v0.21.6

Commit `78afb9a73e5620a3979f60cb22a4aa08fec3a2cc`, run
`20261228T011717Z-b7a99ad0`: 658 tests passed; 55,120 AABB and 53,442
RBB measurement rows, all RBBs rectangle-like. 48,704 RBB dimensions and
43,161 RBB image-axis candidates were unflagged. There were 5,797 near-square
axes withheld; 4,738 RBBs and 2,918 AABBs flagged. These are annotation counts.
The revised association pilot indexed 22,696 channel-template entries from
6,060 unlabeled canonical numerical raster candidates, searched 63 patches
with local product UID candidates, and found **zero registrations**; 65 of 128
patches had no local matching UID. No inference that the datasets are unrelated,
nor acceptance of observation associations or metric measurements.

### Offline header and product metadata evaluation

```bash
python tools/validate_release.py --profile ossdd-metadata \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> --yes
```

This evaluates all 15,161 patches and 45,483 raster header records from the
verified component (not a rehash of 14.4 GB of imagery). Existing acquisition,
component, geometry, association and base-model artifacts are unchanged.
The 10,666 earlier reported tagged rasters are **not** necessarily georeferenced:
GDAL no-data and descriptive tags are not coordinate mappings.

GeoTIFF interpretation follows the [OGC GeoTIFF 1.1 standard](https://docs.ogc.org/is/19-008r4/19-008r4.html).
Require a supported explicit model CRS (WGS84 longitude/latitude EPSG:4326 or
WGS84 UTM 32601–32660/32701–32760) and explicit PixelIsArea or PixelIsPoint
raster type. Interpret either scale/tiepoint or 2D affine matrix, never both;
multiple tiepoints must agree with the same affine. Reject singular,
ill-conditioned, incomplete and unsupported transforms, unknown CRS and
unresolved antimeridian coordinates. Do not interpolate GCP-only grids.
Normalize to zero-based pixel-center coordinates: area transforms are offset by
half a pixel in each axis; point transforms are not. Record six coefficients
[a,b,c,d,e,f] mapping (x,y) to (ax+by+c, dx+ey+f), outer corners, center,
two basis-vector lengths and determinant magnitude in declared model units.
Numerical inverse residual is an algebraic round-trip check, not accuracy
against geographic control points. Geographic units remain degrees, projected
grid metres remain projected—not verified ground distance or SAR range spacing.
A solitary SAR band header is only its own candidate. Two aligned headers with
the same explicit CRS/raster type and patch shape must agree at all four
corners before a paired candidate is recorded. Mask headers never supply
another raster's transform. Annotation-to-header coordinate convention itself
still needs verification; no source pixel-window offset or SLC transform is
inferred.

For product evidence, retain all compatible full canonical GRD product names
sharing the four-hex UID hypothesis, including collisions. An explicit full
product name in a recognized source metadata field or GDAL metadata item is a
source claim, not independent proof. Keep conflicting claims and unresolved
prefixes. Do not use numeric filename segments as pixel offsets. The exact
canonical product-name fields and available sensor fields are separately
represented; no source metadata is copied into patch/observation labels.

### Optional official catalogue metadata retrieval (no SAFE download)

The standalone script performs network requests only with explicit opt-in:

```bash
python scripts/recover_ossdd_metadata.py \
  --component enhancements/vtor/ossdd/components/<identity> \
  --base-model enhancements/vtor/models/canonical/<identity> \
  --lookup-cdse
```

The [CDSE OData catalogue documentation](https://documentation.dataspace.copernicus.eu/APIs/OData.html)
and [exact Sentinel-1 SAFE name example](https://documentation.dataspace.copernicus.eu/APIs/Others/ReleaseNotes.html)
support querying public `Products` with exact `Name eq '<full-id>.SAFE'`,
the Sentinel-1 collection and expanded Attributes. The query is restricted to
full candidate names, never a UID-only or nearest-acquisition fallback. No
Hugging Face/CDSE token, full scene, imagery asset, redirected URL, or
download is requested. Sequential queries have bounded timeout and one
transient-error retry. Network/unavailable, no exact-name, unexpected names,
multiple names and incomplete paginated responses remain explicit statuses.
The snapshot stores allowlisted catalogue identity/time/attribute evidence,
response SHA-256, exact query and UTC lookup time, without asset URLs.
Live provider availability is unverified in the development environment.

For a unique exact-name response with compatible name/timestamp (same
second), and consistent explicitly supplied name-derived identity attributes (orbit, platform, mode, product type and polarization), compare directly comparable orbit
number, relative orbit and pass direction fields; missing canonical values
become **catalogue candidates at the product level only**. Conflicts and
ambiguous attributes are retained. Range/azimuth spacing, incidence, PRF,
geolocation grid and processing parameters may require original SAFE
annotation documents; do not infer them from nominal product resolution.
A catalogue match establishes that a queried product name exists, not that the
OSSDD patch derives from it. Retrieve full scenes only after exact identity,
required metadata assets and explicit download approval are established.

The script prints the exact snapshot directory under
`enhancements/vtor/ossdd/cdse/<identity>/`. Replay without contacting CDSE:

```bash
python tools/validate_release.py --profile ossdd-metadata \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-base-model enhancements/vtor/models/canonical/<identity> \
  --ossdd-cdse-snapshot enhancements/vtor/ossdd/cdse/<identity> --yes
```

### Typed output and review

`enhancements/vtor/ossdd/metadata/<identity>/` binds exact component and
canonical/model manifests, implementation, policy and optional catalogue
snapshot. Independent offline replay compares every typed row and summary.

| Relation | Evidence |
|---|---|
| raster_transforms | Every raster, tag inventory, affine/CRS candidate, unsupported reasons |
| patch_metadata | Every patch, source claim/hypothesis and paired-header status; source identity/window/native transform null |
| product_candidates | All candidate patch/full-product links with basis |
| products | Name-derived acquisition fields, canonical field evidence, optional exact-name catalogue responses |
| metadata_fields | Every candidate product/field, original value/status, separate catalogue evidence, agreement/conflict/missing candidate |

Use `opensarship.ossdd.metadata.Catalog(ROOT, directory).read(relation)`
or `notebooks/Recover_OSSDD_Metadata.ipynb`. Review tag types by raster role,
unresolved affine reasons, paired-header agreement, exact catalogue matches,
time conflicts and missing-field candidates. Zero resolved OSSDD products,
native measurement transforms, accepted associations and verified physical
measurements remain deliberate non-promotion gates.


## v0.21.8 quantitative review

The v0.21.7 local validation at f36fc498091056c146dbd4dfb01677bbe7083c81
passed all 671 tests and metadata replay. Of 45,483 rasters only 10,666 masks
had ModelTransformation tags, all missing valid GeoKey directories; no SAR
affine was established. Of 15,161 patches, 2,579 had a unique local UID
candidate, 12,582 none. The explicit CDSE run found exact-name, time-consistent
catalogue records for all 20 local product hypotheses, with 60 comparable
field agreements and 460 unavailable comparisons. Zero patch-to-product
resolutions, native transforms, accepted associations or verified metric
measurements were established. A successful catalogue lookup is not a proof
that the OSSDD patch originated from that product.

Run the local-only review using exact pre-existing artifact paths:

```bash
python tools/validate_release.py --profile ossdd-review \
  --ossdd-component enhancements/vtor/ossdd/components/<identity> \
  --ossdd-geometry enhancements/vtor/ossdd/geometry/<identity> \
  --ossdd-association enhancements/vtor/ossdd/associations/<identity> \
  --ossdd-metadata enhancements/vtor/ossdd/metadata/<identity> --yes
```

The standalone `reports/review_ossdd.py --component ... --geometry ...
--association ... --metadata ...` accepts `--max-overlays 0..100` (default 24).
`notebooks/Review_OSSDD.ipynb` can generate or inspect the same local artifact.
No network call, full image download, registration rerun or canonical write.
All four parent manifests must bind the same OSSDD structural component;
association and metadata must also bind the same exact base/canonical model.

### Agreement methodology

Within each patch compare valid AABB extents with the axis-aligned envelope
of valid rectangle-like RBBs, in continuous native image coordinates, without
clipping or inclusive pixel corrections. Preserve every positive overlap
and all source annotation rows. A candidate is unique only when mutually
best by intersection-over-union (IoU), IoU >= 0.5 and its IoU exceeds each
alternative positive overlap on each side by at least 0.10. These are
diagnostic thresholds, not empirically calibrated identity criteria.
Ties, below-threshold overlaps, absent eligible boxes, and invalid geometry
remain distinct. Flagged geometry and incomplete or shape-inconsistent
patches cannot produce an unflagged pair. Compare source row indices only
after overlap selection; row indices do not establish correspondence.

Quantify IoU, envelope-center separation, signed x/y extent differences
(AABB minus RBB envelope), and AABB/envelope area ratio. This compares
two dependent source label representations, not independent ground truth.
The RBB envelope is not the vessel major/minor dimension. Geometry
quantiles are reported separately by source split, kind and flag cohort;
finite/null counts are explicit. Axial angles are image-frame modulo 180
degrees; linear quantiles are descriptive only, not circular estimators.

### Outputs and review limits

The content-addressed `reports/ossdd/<identity>/` directory includes:

- `summary.json`, `report.md`, manifest and nine Parquet relations:
  annotation overlaps, per-detection and per-patch review, coverage,
  geometry and agreement statistics, prefix coverage, cross-split
  byte duplicates, and overlay selection.
- CSV projections of coverage, geometry statistics, agreement statistics
  and prefix coverage; PNG coverage, geometry and agreement figures.
- Deterministic priority-stratified native VV/VH/mask overlays with original
  AABB and RBB outlines, source center marks and provenance. The visible
  mask is separate, not claimed co-registered; display stretch is not
  radiometric calibration. Sampling is diagnostic, not representative.
  The selected raster bytes are individually verified.
- Coverage distinguishes selected, searched and unsearched pilot patches;
  zero matches in a limited pilot does not establish absence of shared ships.
  Flags can overlap; their counts need not sum to the denominator.
- Prefix overlap is a possible shared-source signal, not proven scene
  leakage. SHA-256 equality is exact file-byte equality, not a perceptual
  or geospatial near-duplicate search. SAR and mask duplicate groups are
  separate; identical empty masks are not evidence of shared SAR imagery.

The review replays typed tables and summary against the verified parents,
checks the saved file hashes, and verifies selected raster bytes even on
warm reuse. An execution pass is not a scientific endorsement. Review
agreement/error tails, flagged overlays and split overlap before any
benchmark integration or label promotion (D16/D17 remain deferred).


## v0.21.9 mask concordance and research VQA candidates

The v0.21.8 workstation validation at 5316e549c086edeec4c85bd9bc204ca366fa8982
(run 20261228T025736Z-7f89fa76) passed all 678 tests and analytical review.
There were 48,698 unflagged unique review pairs (median envelope IoU 0.9231,
P05 0.75, median center residual 0 px, P95 0.7071 px), 4,736 flagged pairs
(median IoU 0.7941, median center residual 1.5811 px), 4,128 paired rows with
different source indices, 1,251 AABB/RBB count-disagreement patches, four
shared UID prefixes and zero cross-split exact SAR byte-duplicate groups.
The 128-patch association pilot searched 63 patches and registered none.
The selected overlays show some bright returns outside annotated boxes,
including ee88_1739_245, a known source-count-warning patch. Without
independent adjudication these are not verified ships or verified negatives.

The [OSSDD paper, sections 4.1 and 5](https://arxiv.org/html/2608.01963v1)
describes heuristic VH thresholding, connected components, manual review,
box extraction and final RBB rasterization. Small or narrow components,
merged neighboring signatures, ambiguous bright returns and certain strong
ship scatterers were excluded rather than assigned questionable boxes.
For center-cropped validation/test patches, AABBs and masks were cropped,
but any RBB with a vertex outside the crop was discarded. The 1,251
observed AABB/RBB row-count disagreement patches are entirely in test
(1,037/3,036) and validation (214/1,459), consistent with that procedure.
This aggregate finding does not explain every individual missing label.
In particular, the illustrated train patch is not a validation/test crop.

The official [OSSDD dataset card](https://huggingface.co/datasets/sylviaHoch/OpenSARShip-Ship-Detection-Dataset)
describes the 8-bit binary masks as representations of the rotated boxes,
not independent pixel-level hull labels. Do not count mask geometry as an
independent measurement or interpret foreground as physical hull coverage.

### Mask audit

Use the exact existing review product (including the chosen CDSE metadata
snapshot through its parent manifests):

```bash
python tools/validate_release.py --profile ossdd-candidates \
  --ossdd-review reports/ossdd/<identity> --yes
```

Standalone: `python reports/review_ossdd_candidates.py --review <directory>`.
The notebook `notebooks/Review_OSSDD_Candidates.ipynb` exposes the same API.
All original mask TIFFs are byte-verified against the source inventory;
the exact review is logically replayed from the component, geometry,
association and metadata parents. There is no new scene download or
registration. Mask comparisons require a common declared raster shape,
not a verified geographic transform. Missing, unreadable, nonbinary or
shape-inconsistent masks remain explicit statuses; a hash mismatch fails.
The supported binary encodings are 0/1 or 0/255 (including all-zero masks);
unknown grayscale or mixed nonzero encodings are not thresholded.

- Rasterize each convex four-corner RBB at integer pixel centers, including
  its boundary, clipping only the rasterization window to the patch. Take
  the union (no double counting) and compare foreground, overlap and
  mask-only/RBB-only pixels. Empty union has null IoU, not a perfect score.
  Rasterization differences may reflect rounding/convention rather than an
  annotation error.
- Label 8-connected foreground components. Record area (pixel count),
  centroid, occupied x/y pixel extent, touching boundary and all positive
  component/box intersections. A component may represent multiple boxes,
  a box may overlap multiple components, or either may lack correspondence.
  A mask-only component touching the validation/test patch boundary is
  separately marked as compatible with the documented crop policy, not
  a proven annotation defect; other mask-only components remain unresolved.
- Estimate a component's undirected moment principal axis only if its
  covariance eigenvalue ratio is at least 1.21 (standard-deviation ratio
  1.1), or if it is nondegenerate and rank one. Report principal and
  perpendicular occupied-square projected extents, not hull dimensions.
  Near-isotropic/point geometries have null axes and projected extents.
- Unique mask concordance requires exactly one positive component overlap
  for the RBB and exactly one RBB overlap for that component, pixel IoU >=
  0.80. This strict initial threshold is diagnostic, not empirically
  calibrated. Compare unique links' centroids, projected extents and
  undirected axial difference to the RBB geometry. Pixel-square extents
  and continuous box edge lengths are different conventions.

### Candidate-only VQA and leakage containment

The local research proposals use **RBB** longer/shorter continuous extents
in pixels and nonambiguous undirected image-frame axis modulo 180 degrees.
The question references the annotation-derived target center in native
pixel coordinates, rounded to one decimal; the exact center and source
VV/VH file IDs/hashes are kept. Mask PNG/TIFFs and boxes are not answer-bearing
image inputs. No rendered model images or crops are exported. SAR file
hashes are provenance references and must be verified on future consumption;
this audit rehashes masks, not all SAR TIFFs. Retain all RBB eligibility
rows and explicit blockers; only complete, shape-consistent patches with
unique unflagged AABB/RBB pairs and unique mask concordance enter dimension
candidate rows. Axis proposals additionally require a usable RBB axis.

Withhold all candidates from any prefix shared across source splits or
patch in an exact cross-split SAR-byte duplicate group. These safeguards do
not establish scene isolation, vessel isolation, or freedom from near
duplicates or cross-corpus leakage. Source split is provenance only; no
train/validation/test export, combined benchmark or canonical modification.
All proposals carry `review_only_cross_corpus_leakage_unresolved` and zero
accepted physical labels. No vessel count, length in meters, heading,
course, direction of motion, identity or inferred missing ships.

### Local report products

`reports/ossdd_candidates/<identity>/` includes hash-verified
`summary.json`, `report.md`, and five typed Parquet relations:
mask_patches, mask_components, mask_rbb_links, rbb_eligibility and
vqa_candidates. Summary covers mask and component populations,
concordance statistics, blockers, candidate support by split and task.
Replaying the same review verifies typed tables, original masks and summary;
production VQA authorization is a separate scientific decision (D16/D17).
All OSSDD build CLIs show formatted counts and grouped summaries by default;
`--json` restores JSON metrics output; machine-readable local receipts remain
unchanged. Preflight dry-run/auth/annotation-check behavior is unchanged.

## v0.21.10 final offline research review and next releases

### Workstation evidence and interpretation

The verified v0.21.9 receipt (commit `fed927b12875ec4b9bce5ed6642384162c679eec`,
run `20261228T034650Z-c0f0abfc`) passed 690 tests and the full native-mask
audit. All 15,161 masks were binary. Among 55,152 components, 92 overlapped
multiple RBBs, 1,678 were mask-only validation/test boundary candidates,
and 32 other components had no positive RBB overlap; 73 RBBs were fragmented
against masks. Among 8,584 high-concordance links, median radial center
difference was 1.41421 px; median mask minus RBB projected major/minor
extent was 1.41925/1.5629 px. These are selected-cohort annotation statistics,
not independent SAR segmentation or metric hull accuracy. A one-pixel
diagonal shift was the hypothesis tested in the final review. The 5,125 dimension and 4,885
axis candidates remain research-only; no cross-corpus association or labels
were accepted.

[Hammer et al., OSSDD (Sections 4.1, 4.2 and 5)](https://arxiv.org/abs/2608.01963)
describe omitted ambiguous bright signatures and merged adjacent vessel
returns, RBB-derived masks and crop-dependent removal of RBBs. Missing
annotations are potentially missing-not-at-random, not negative vessel
labels. Mask connectivity is dependent annotation evidence and may arise
from intersecting or touching rasterized boxes rather than SAR-return
mergers. An original chip may contain a real AIS-associated ship while
being unsuitable for image-derived quantitative geometry. No original
chip can be assigned an OSSDD exclusion flag without defensible spatial
correspondence and review.

### Accepted workstation diagnostic evidence

The final workstation run `20261228T054336Z-f372c260` tested commit
`af7f6b638bcd2532f04b542b435b10c5472f7c94` (v0.21.10); all 704 tests
passed with zero failures, errors or skips, and dependency, compilation
and `ossdd-final` stages passed. The verified report identity is
`6938c15f7baebdfae8e456b76c4c21a4dd4e03692082dbf5de54217167bc5697`.
The five supplied reports agreed; the JSON receipt metrics equal the
summary. See [Issue #20](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/20#issuecomment-8141285359).
This is software and diagnostic acceptance, not physical measurement
acceptance. The post1 documentation closeout changes no algorithm.

All 15,161 patches were evaluated at nine fixed offsets (136,449
patch-offset rows); 14,446 patches had finite paired IoU. In 53,283
signed comparisons (8,584 high-concordance), the median mask minus
RBB center was (−1, −1) px, in every split. For the same fixed
translation applied to the RBB vertices, not the mask or SAR image:

| Split | Native pooled IoU | Translated pooled IoU | Native median patch IoU | Translated median patch IoU |
| --- | ---: | ---: | ---: | ---: |
| All | 0.734024 | 0.921813 | 0.708861 | 0.946108 |
| Train | 0.743469 | 0.941454 | 0.708861 | 0.950464 |
| Validation | 0.696059 | 0.858129 | 0.683350 | 0.941149 |
| Test | 0.717194 | 0.885247 | 0.714882 | 0.930597 |

Median paired improvement is 0.221963 (P05 0.082083, P95 0.434554).
A one-based versus zero-based origin is a plausible explanation, not
established causation. Verify both annotations against independently
registered SAR pixels before adopting a versioned coordinate transform.
Translation alone preserves continuous RBB side lengths and axial angles;
raster clipping, center references, association and eligibility may change.
Do not silently shift coordinates or regenerate candidate QA rows. Among
53,442 RBB context rows, 159 link to merged mask components and 73 are
fragmented (possibly overlapping groups); these are dependent
annotation-context flags, not missing-vessel labels.

Scene plan: 20 distinct S1A IW GRDH VV/VH exact names and UUIDs, all
online in the saved catalogue snapshot, known summed size 35,003,686,326
bytes (35.00 GB / 32.60 GiB), 2,579 candidate patch links. These are
unverified patch-product hypotheses, not registrations. No SAFE
imagery was retrieved. No accepted associations or vessel labels,
verified physical measurements, or published benchmark rows.
Use the exact offline scene plan as the v0.22 acquisition starting
point; verify current availability/identity and disk space before transfer.

### Final report

Use `python tools/validate_release.py --profile ossdd-final --ossdd-candidates
reports/ossdd_candidates/<identity> --yes`. The exact previously verified
candidate and review parents are required (no implicit latest artifact).
The final builder verifies candidate hashes and schemas, replays all five
candidate relations and summary against original verified mask bytes and
bound review inputs, then recomputes the zero-offset mask statistics as
a conservation check. Test fixed offsets (dx,dy) in {-1,0,1} squared, adding
them to original RBB vertices in mask coordinates. The padded rasterization
preserves newly visible boundary pixels, clips, and never wraps. Per-patch
IoU and paired deltas (only when both IoUs are defined), pooled intersection
over union and split-stratified medians are distinct summaries; empty unions
are null. No per-instance fitting, offset selection, coordinate modification,
or candidate regeneration. Signed mask-minus-derived-RBB centroid x/y
differences cover exactly-one positive component and exactly-one contributing
RBB, including below-threshold links; high-concordance summary is separate.

The `rbb_context` relation conserves all RBBs; positive component link count,
merged/fragmented indicators, component edge contact and nearest other
annotated RBB centroid distance are context, not independently verified SAR
isolation or probabilities. The original dimension/axis eligibility is
unchanged; canonical observation ID is null. Mask-only components and source
crop warnings remain in the exact parent. The final report writes only to
`reports/ossdd_final/<identity>/`, with four typed Parquet relations,
`offset_summary.csv`, `scene_plan.csv`, `summary.json`, Markdown and a
hash manifest. Warm invocation replays the analysis and verifies the report.
The profile does not change the canonical, enhancement or candidate artifacts.

### Proposed next releases (not authorized as scientific promotion)

See the [v0.22 development handoff](v0.22_handoff.md) for the bounded pilot,
engineering requirements, and acceptance gates.

- **v0.22 — Original Sentinel-1 acquisition and registration:** take the
  offline scene plan from the final report, refresh CDSE product records,
  obtain user-authorized credentials without storing or logging secrets,
  estimate download and extraction space, select exact products/UUIDs,
  verify provider checksums where available and local hashes, safe staged
  extraction, and bind complete SAFE measurement TIFFs and annotation,
  calibration, noise, orbit/geolocation information to a separate VTOR
  source layer. Begin with a small GRD pilot. Match SLC/GRD siblings using
  platform, mode, orbit, data-take, overlapping acquisition times, swath
  and coverage, not a four-hex UID or guessed suffix. Use only acquired
  polarizations. Record source product, processing version, transform,
  native window and independent registration residuals. The
  [CDSE OData API](https://documentation.dataspace.copernicus.eu/APIs/OData.html)
  supports authenticated product retrieval; the
  [Sentinel-1 product specification](https://sentiwiki.copernicus.eu/web/s1-products)
  explains focused complex SLC versus detected ground-range GRD products.
  ESA GRD and locally converted SLC chips need not share the same pixel
  grid. Do not download or conflate other acquisitions automatically.
- **v0.23 — Observation certainty and scene context:** establish separate
  existence, identity association, isolation, completeness, geometry and
  directional evidence. Use accepted registration, independently measured
  SAR neighborhood/clutter and target separability, polarization comparison,
  AIS and manually reviewed positive/ambiguous cases. No uncalibrated
  pseudo-probability. Evaluate selection bias, missingness and confidence
  calibration by scene, vessel, size and crowding; retain nulls and source
  dependence. Never treat absent OSSDD labels as negatives.
- **v0.24 — Quantitative SAR vessel estimation:** independently validate
  metric transforms, sampling vs resolution, RBB/segmentation dimension
  uncertainty and source-specific biases, axial ambiguity versus directed
  heading, and motion hypotheses. Compare against accepted AIS/MT and
  independent held-out references. No hull truth from rasterized boxes.
- **v0.25 — Leakage-safe cross-corpus VQA:** move only separately approved
  measurement tasks into a benchmark after product/observation/vessel,
  overlap and near-duplicate grouping, independent gold-label review and
  reproducible split evaluation. Preserve historical benchmark snapshots.

The current scene plan contains one row per local product hypothesis.
Only exact unique names with consistent time/available identity evidence,
valid nonconflicting CDSE UUIDs and recorded online availability are marked
planned. Snapshot size is informational, including nulls; no storage or
download authorization, no external request, no inferred SLC siblings
or proof that any OSSDD patch is part of the named product.
