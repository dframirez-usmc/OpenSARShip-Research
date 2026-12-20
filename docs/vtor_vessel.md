# VTOR v0.18.3 proposal — vessel-centered evidence and association review

**Recommendation.** Extend the existing graph with typed evidence and three independently reviewable membership links. Keep the legacy catalogs authoritative for the facts they already contain. A reviewer should be able to start from a vessel hypothesis, examine each candidate event, and explain why two chips at that event carry different measurements.

## A. Baseline and gap analysis

The [issue #14 validation](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/14#issuecomment-7862701798) tested v0.18.2 at `32df489db56cb0377c6f0443157ee383305206b8` on `v0.18-Vessel-Time-Observation-Raster`. Run `20261219T063810Z-1be8c19a` passed 472 tests. The [draft PR](https://github.com/dframirez-usmc/OpenSARShip-Research/pull/15) remains subject to scientific review. The 17 structural, seven identity and eight graph relations provide most of the model. The [schema inventory](vtor_schema.md) records their keys, fields, nullability and edge directions alongside 18 supplemental relations.

| Baseline population | Consequence for the patch |
|---|---|
| 15,697 product targets, 12,731 Time candidates, 8,734 candidate groups | Expect 15,697 patches, 12,731 singleton encounters and 41,159 candidate links for these exact inputs. These are derived expectations. |
| 119,485 native and 42,664 derived rasters, 60,928 attempts | Preserve 162,149 assets and all attempt outcomes. Keep 29 omitted targets and 30,856 omitted native rasters visible. |
| 776,600 nodes and 1,726,670 keyed edges | Rebuild the union with the supplemental topology. Compare exact identities and evidence pointers as well as counts. |
| 413,758 pair reviews, 115,583 new conditioned pairs, 7,652 truncated queries | Keep both blocking audits. Missing comparisons cannot establish nonidentity. |
| Zero multi-group components or clean merges, 20 contradictory, 16 historical and 332 unresolved components | Preserve old IDs. Adjudication starts with the source evidence for each component. |
| 52 temporal review pairs and eight held for component review, 183 simultaneous AIS position differences | Inspect witnesses separately. None authorizes a new event or an accepted position. |
| 2,479 potential donor links for 1,260 missing recipient fields | Count independent source observations and takes before evaluating applicability. Zero values transferred. |

These SHA-256 values identify the prior workstation manifests. They are evidence for comparison, never hard-coded acceptance gates.

| Product | Manifest SHA-256 |
|---|---|
| Structural | `2dc154aadaf6ec2a664054730d902666466d270a7176d01ab26f8ccbd4f6fc01` |
| Identity | `34aac15d5eeb24e7b71c3ae00731f42c7b92d65925e49fdccef330ea44a2c8e2` |
| Graph | `0c0a8b267ecab72cd1eedd5cfa3e4cec3c449c78a6f622137e4fb6f6f4a4f636` |
| Graph review | `4ae66808541b4494fb93462e6e5ca71de9c8e197fa7da501a8843a212b6bc364` |

### Compatibility matrix

| Logical concept | Disposition | Physical representation and cardinality |
|---|---|---|
| Vessel | Reuse, adjudication deferred | `vessels.vessel_id` identifies a candidate. Retain legacy group ID, membership hash, components, proposed survivor and history. An accepted hull ID remains nullable. |
| Encounter | New association | One deterministic encounter per event. This supplies a stable endpoint for independent review without introducing another grouping algorithm. Cross-take grouping remains deferred. |
| Physical observation | Reuse | `vessel_times.vessel_time_id` is the event candidate within one take. One or more targets may reference it. |
| Product target | Reuse through a view | `Catalog.targets` exposes `observations.observation_id` unchanged as `target_id`. A new encoding adds no target. |
| Acquisition and product | Reuse and typed extraction | One `data_takes` key per satellite, absolute orbit and take ID. Many full product identifiers and slices may belong to a take. Product details, XML occurrences, sections and bands extend `source_products`. |
| Source occurrence | Reuse | `source_records` keeps release, path, digests, XML ordinal, repeated raw fields and normalization. One occurrence per legacy target. Multiple metadata documents per product remain visible. |
| Patch | New association and extraction | One logical patch per target, including missing or invalid geometry. Neighbor claims require separate evidence. `patch_neighbors` starts empty. |
| Raster, channel and parent | Reuse and typed extraction | Each raster references one patch. Zero or more known channels per asset and one role row per contributing parent link. Existing imagery has a single immediate parent at most. Multi-parent traversal and cycle checks are supported. Creating fused imagery is deferred. |
| SAR, AIS and MT | Reuse and typed extraction | One SAR supplement, match, AIS supplement and MT presence row per target. Original values stay in the verified evidence relations. |
| Measurement applicability | Reuse, promotion deferred | Eligibility, conflicting claims, blocking omissions and potential static donors stay scoped to the original recipient and task. No imputation. |

### Directed graph

Arrows follow stored edges. Traverse predecessors from the vessel to its chips. Dashed arrows carry review hypotheses. The legacy direct candidate edges remain available in parallel.

```mermaid
flowchart BT
  V["Vessel candidate"] -->|COMPONENT_REVIEW| C["Identity component"]
  E["Singleton encounter"] -. ENCOUNTER_VESSEL .-> V
  T["Event / vessel_times"] -. EVENT_ENCOUNTER .-> E
  O["Product target / observations"] -. TARGET_EVENT .-> T
  P["Patch"] -->|PRIMARY_TARGET| O
  R["Raster"] -->|REPRESENTS_PATCH| P
  R -->|PARENT_ROLE| A["Parent raster"]
  B["Channel"] -->|CHANNEL_OF| R
  B -. POSSIBLE_BAND .-> PB["Product band"]
  PB -->|BAND_OF_PRODUCT| S["Source product"]
  O -->|OBSERVED_IN| S
  S -->|PRODUCT_IN_TAKE| D["Data-take"]
  T -. TIME_IN_TAKE .-> D
  O -->|HAS_XML_RECORD| X["XML occurrence"]
  M["SAR–AIS match"] -->|MATCH_FOR_TARGET| O
  M -->|MATCHED_RECORD| I["AIS occurrence"]
  I -->|AIS_FROM_XML| X
  M -->|SOURCE_PROJECTION| L["Projected position"]
  MT["MT snapshot"] -->|MT_FOR_TARGET| O
  H["SAR annotation"] -->|ANNOTATION_FOR| O
  F["Attribute claim"] -->|MEASURED_BY| O
```

## B. Evidence and imagery

- The builder verifies the prepared dataset and matches the phase receipts, omissions, unsplit manifest, current imagery and three parent manifests. Ambiguous parent chains stop automatic selection. Resolve the ambiguity by inspecting manifest identities. The lower-level `Parents(structural, identity, graph)` API is for explicitly selected verified paths and isolated tests.
- Product details retain reported sample spacing and resolution class separately. Neither implies a measured resolving power. Phase 4 metadata documents preserve dataset, relative path and digests. Section indices are zero-based block and child offsets in the parsed acquisition XML. They locate nested orbit vectors, SRGR, Doppler and tie-point grids without copying arrays. Processing and calibration tokens stay raw. Missing, ambiguous and inconsistent product declarations are reported.
- SAR endpoints keep head and tail order. Product pixel coordinates remain separate from conditional native offsets and transformed derivative points. The image convention uses x right, y down and clockwise image bearings from image-up for derived angles. Source North and Chip direction fields retain their original degrees. Both slant-time spellings are recognized. Its unit, unreported manual width, MT retrieval time and unresolved effective timestamps remain unknown.
- `ais_minus_sar_s` is the reported AIS UTC time minus the target SAR UTC time. A positive result means later AIS. Match distance and length errors remain source values in metres and relative error retains its original scale. Original AIS position, source projection and SAR center have distinct keys. Doppler-predicted and adjudicated positions are deferred. Duplicate AIS payloads flag possible dependence. Transmission identity, rotation conversion and draught rescaling are unresolved.
- Requested corners and negative or reversed bounds are preserved. Realized grid dimensions come from the raster. A native offset requires matching the primary Patch shape and XML extent or extent plus one, with center inside the crop. Axes remain conditional. The origin is the minimum x and y. Standalone JPEG registration remains unverified. The parent transform, crop plan, points and masks describe derivatives. Without a verified mask, valid footprint is unknown.
- Source samples, calibrated backscatter, pseudocolor and grayscale are representation roles. File format and dtype are separate. Zero-based channels link to product bands only as polarization candidates. Ambiguous mappings remain unresolved. Run IDs are the upstream processing manifest hashes. The extension retains all attempts including debug and withheld outcomes.
- `ChipNoise` tokens distinguish absent block, absent field, unknown, repeated, invalid, and valid zero or one. A multi-ship flag identifies no neighbor. Preserve raw values, units and conversion states through `source_records`, the Phase 4 normalization rules in `stages/metadata.py`, and the original acquisition XML.

## C. Association decisions

The candidate crosswalk and decision history use separate Arrow tables. Source assertions keep their original keys. A stable association ID hashes the typed relation and endpoints. A decision ID covers its evidence, reason, method, policy, version, status, optional score, reviewer, time and superseded decision. The initial history is empty. The normal builder cannot ingest adjudications.

`Catalog.review_snapshot` returns a new Arrow ledger and active decision table for offline review. Pass the earlier ledger as `history` to append. Each change references the latest decision on the same link in the selected curation version. Rejecting or retiring a link preserves prior rows. Reassigning children for a split or merge retires old accepted links before creating replacements. Replay checks provenance, duplicate IDs, version-specific cardinality and target-event compatibility. Accepted decisions require explicit authorization and remain confined to a separate preview. Promoting a reviewed snapshot to the scientific catalog requires future approval. Alternative encounters, new physical hull allocation and migration across revised source snapshots remain deferred.

The inclusive 1,200 s gate applies to the entire event SAR span. It prevents chaining and excludes repeated scenes and missing timestamps from multi-target events. Existing singleton fallbacks remain visible. This gate is separate from the source collection window of ±10 minutes and imposes no lifetime on hull identity. Retain the existing strong-identifier component rules, whole-group conflict checks, historical MMSI evidence, v0.17 donor gates, directional policy and omission handling. No new spatial cutoff, motion projection, COG/SOG validation, dynamic sharing, image regeneration, split or VQA changes.

## D. Python use

The [notebook](../notebooks/VTOR_Vessel_Review.ipynb) demonstrates both directions of traversal. Run in an editable environment at the repository root.

```python
from pathlib import Path
from opensarship import vtor_vessel as vv
from opensarship.vtor_queries import Catalog

root = Path.cwd()
parents = vv.resolve(root, "unsplit_v1")
product = vv.build(root, parents)
c = Catalog(product, parents)
targets = c.targets(scope="candidate")
row = targets.iloc[0]
history = c.vessel_history(row.vessel_id, scope="candidate")
comparison = c.event_comparison(row.event_id, scope="candidate")
source = c.source_evidence(row.target_id)
if not source["rasters"].empty:
    ancestry = c.raster_ancestry(source["rasters"].iloc[0].raster_id)
unresolved = c.unresolved_associations()
conflicts = c.identity_conflicts()
assert c.targets(scope="accepted").empty
small = vv.load_graph(product, parents, node_types={"vessels", "encounters", "vessel_times"}, check=True)
```

Qualified names such as `identity.blocking_audit`, `graph.blocking_audit`, `graph.edges` and `vessel.edges` select the intended product. The combined MultiDiGraph preserves parallel keyed edges and source pointers. Full verification compares each row against its reconstruction and every node and keyed relationship against both persisted layers. A subgraph checks its induced topology only.

## E. Local acceptance procedure

Use the validated v0.18.2 parents in a clean working tree. Run the last two commands separately for the individual build and diagnostic, or use the validation profile alone after installation. All commands work in Windows Conda.

```text
python -m pip install -e ".[parquet,dev]"
python tools/validate_release.py --profile vtor-vessel --enhancement-version unsplit_v1 --yes
python scripts/build_vtor_vessel.py --enhancement-version unsplit_v1
python reports/generate_reports.py --diagnostic vtor-vessel --enhancement-version unsplit_v1
```

If no matching parents exist, use the existing `python scripts/build_vtor_graph.py --enhancement-version unsplit_v1` after checking the workstation data. The extension itself never refreshes an earlier product. It stages and verifies new directories before atomic publication on local disk. The validation profile rejects external publication. Review total runtime, graph reload time and available process peak memory in the local validation receipt. A full graph can consume substantially more memory than its Parquet files.

- The product lives in `enhancements/metadata/vtor_vessel/v0.1.0/<fingerprint>/`. Its independently versioned schema, policy, summary, manifests and Parquet files describe the supplemental layer.
- The report lives in `reports/vtor_vessel/v0.1.0/<fingerprint>/`. Keep records, coordinates, raw XML, figures, local paths and notebook outputs private.

| Priority | Review products | Decision supported |
|---|---|---|
| 1 | `population_conservation.csv`, `events_and_review.png`, `event_overlap.csv`, `component_review.csv`, `association_review.csv` | Confirm unchanged source IDs, group sizes, zero accepted links and GRD/SLC event overlap. Examine unresolved and held cases. |
| 2 | `measurement_evidence.png`, `event_pair_residuals.csv`, `residuals.csv`, `measurement_disagreement.csv`, `source_dependence.csv`, `payload_coverage.csv` | Distinguish pairwise separations from target match errors. Compare within-event measurement ranges and repeated AIS payloads with their own denominators. |
| 3 | `patch_and_lineage.png`, `patch_quality.csv`, `product_mapping.csv`, `channel_mapping.csv`, `lineage_coverage.csv`, `attempts.csv`, `omissions.csv`, `attribute_missingness.csv` | Review ambiguous mappings, missing evidence, failed attempts and masks before downstream use. |

**Pending researcher decisions.** Review technical acceptance separately for v0.18.2 and this extension. Confirm the singleton encounter convention and independent link histories. Reserve cross-take grouping, actual merges or splits, historical identity adjudication, static transfers, promotion of uncertain geometry or band mappings and any downstream label changes for separate evidence-based decisions. D15 remains deferred. D23 and D31 keep kinematic validation outside v0.18.
