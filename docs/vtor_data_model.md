# VTOR structural foundation — v0.18.0

This guide describes a standalone v0.18 component. For the integrated v0.19 workflow, use the [offline rebuild](v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset) and [current snapshot inventory](vtor_schema.md). The standalone commands below have different input requirements.

See the [approved decision register](v0.18_scientific_decision_register.md). This is a local, candidate-only catalog, not a newly adjudicated scientific dataset. Existing source IDs, grouping, omissions and imagery remain intact. No VQA/split generation, no canonical writes, no new identity promotion or measurement reconstruction.

## Run

Requires a verified finalized ETL, existing current Enhancements and PyArrow. The build verifies the golden source and current prepared checkpoint lineage, reads the full compiled population (including omitted records), and resolves the exact named unsplit input. It may create a missing unsplit input but never regenerates imagery. Existing full-footprint and compact ground-plane manifests are selected by exact input and parent lineage, verified and integrated. Missing matching products are explicitly reported as unavailable; ambiguous matches or corrupt matching manifests fail. Existing geometry and directional-recovery policies are not modified.

    python scripts/build_vtor.py --enhancement-version unsplit_v1
    python reports/generate_reports.py --diagnostic vtor --enhancement-version unsplit_v1
    python tools/validate_release.py --profile vtor --enhancement-version unsplit_v1 --publish --yes

Product: enhancements/metadata/vtor/v0.1.0/<fingerprint>/; report: reports/vtor/v0.1.0/<fingerprint>/. Flat typed Parquet relations, schema/policy/summary JSON, exact file manifest and staged verified publication. Every readback rechecks typed relation integrity and aggregate accounting, not only file hashes. Source checkpoint, input and raster manifest hashes define product identity. Do not publish row-level source records, IDs or coordinates.

## Interpretation

- Vessels are deterministic hypotheses derived from legacy candidate components, not verified unique physical vessels. Accepted membership remains null in this patch. The separate membership hash records exact membership; persistent reconciliation across changed components is future work.
- Time candidates reuse legacy canonical groups within candidate vessel and data-take. Missing times, repeated scenes, canonical conflicts or a full group span greater than 1200 s cause singleton review. No chaining or new grouping acceptance. Reference time is the midpoint of observed SAR times, not an AIS time or estimated location. Physical location remains unresolved.
- Preserve legacy identity edges and all cross-product candidate pairs; add within-vessel-candidate same-take comparisons. Report time difference, SAR center distance and AIS dimensional differences. Missing evidence is not a match or contradiction. Broader intrinsic candidate discovery across independent groups/dates, motion feasibility scoring, event acceptance and historical identifier interval inference are future patches.
- One AIS evidence record per source XML observation, even if unavailable; raw AIS-field payload hash groups identical recorded fields but is not a transmission ID. Raw XML leaves (including repeats and missing values) and normalization statuses remain traceable. Projected AIS coordinates have unresolved effective timestamps; do not equate them with physical locations.
- Static AIS/MT attributes retain separate source semantics. Source measurement values remain original; existing reconstruction provenance remains in its verified upstream artifact, not copied or newly adjudicated here.
- Native rasters retain image IDs; full and compact derivatives receive distinct IDs and explicit parent lineage; masks are auxiliary files rather than independent observations. Debug derivatives are ineligible. Withheld attempts remain represented even without an image. Eligibility scope remains independent of new candidate membership.
- The initial reports include population and representation counts, candidate group distributions, temporal and spatial separation, size disagreement, AIS code/navigation status, position availability, attribute availability and overlapping omission reasons. No calibrated association confidence or reliability claims.

## Acceptance

Validate exact canonical population conservation, all candidate/entity references, source XML and raster lineage, full temporal span, omission retention, schema and Parquet readback, manifest verification and aggregate-only publication. Counts are measured, not frozen to historical derived counts. Review local reports before introducing new identity or temporal matching rules. D15 is deferred; no new split or production VQA.
