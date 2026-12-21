# v0.18.1 — Multi-Attribute Vessel Entity Resolution and Spatiotemporal Consistency Analysis

This guide describes a standalone v0.18 component. For the integrated v0.19 workflow, use the [offline rebuild](v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset) and [current snapshot inventory](vtor_schema.md). The standalone commands below have different input requirements.

The researcher accepted the v0.18.0 structural foundation (455 tests, [full-corpus validation](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/14#issuecomment-7757861312)). This patch adds candidate discovery and diagnostics as a separate verified product of the structural manifest. It preserves all 17 structural tables, existing group membership, golden data, VQA, split and measurement policies. No new identity is accepted or merged.

## Candidate generation

Union of existing within-group comparisons and legacy temporal pairs, valid MMSI/IMO equality, normalized exact names/callsigns, source-specific AIS and MT length/width neighbors, MT GT/DWT neighbors, and same-data-take SAR-center neighbors within 1200 s. Name string similarity is evaluated for generated pairs, not a global fuzzy search. Missing values remain neutral. Multiple blocks can support a pair; no aggregate similarity score or automatic transitive merge is used. Report all supporting blocks and per-field agreement, missing and contradiction states.

Computational review defaults: joint dimension ratios within 1.10, GT/DWT ratios within 1.15, at most 12 distinct other candidate groups per observation per intrinsic block (best log-space Chebyshev-distance witness per group), same-take geographic search radius 750 m and at most 30 nearest observations per query, exact name/callsign buckets over 100 records skipped. Union across directed queries may return more than the per-query cap for a given observation. These choices are **candidate-generation parameters**, not acceptance/rejection or donor thresholds. Audit truncated queries, skipped buckets, and candidate edge counts. Non-generated pairs are unexamined, not negative matches; capped neighbor selection and tie ordering can miss matches. Current intrinsic blocking requires both fields in each block; other blocks can discover partially populated records. Cross-source measurements are compared separately on generated pairs, not fused. Same-scene pairs are retained as potentially contradictory evidence.

## Output

enhancements/metadata/vtor_identity/v0.1.0/<fingerprint>/ contains typed identity_pairs, group_pairs, group_profiles, identifier_intervals, position_residuals, static_support, and blocking_audit Parquet relations plus schema/policy/summary/manifest. Group pair summaries use minima from potentially different source pairs; inspect actual witnesses, do not interpret minima as a coherent single match. Observed identifier intervals use SAR timestamps of source assertions, not exact registration validity dates. Same-time distinct coordinates and implied average AIS displacement speed are diagnostics, not physical vetoes. Source position residuals use spherical distances; projected AIS time and Doppler semantics remain unresolved.

Static support counts missing normalized values with original evidence from other data-takes in the *existing* candidate group; not an approved recovery, reliability gate or independent measurement count. Distinct complete dynamic-payload fingerprints use exact recorded AIS dynamic fields excluding static and projected coordinates; completeness requires one nonempty raw leaf per selected field and accepted MMSI, normalized timestamp and position. This is raw payload completeness, not validation of every dynamic quantity or proof of independent transmissions. Do not promote any value.

Reports: reports/vtor_identity/v0.1.0/<fingerprint>/. Quantiles, zero-agreement accounting, conditional nonzero ECDFs, identity conflict cohorts, geographic residuals by product/navigation/SOG, dynamic payload duplication, potential static support and blocking truncation. Figures distinguish selected candidates from independent truth. Raw pair evidence stays local.

    python scripts/build_vtor_identity.py --enhancement-version unsplit_v1
    python reports/generate_reports.py --diagnostic vtor-identity --enhancement-version unsplit_v1
    python tools/validate_release.py --profile vtor-identity --enhancement-version unsplit_v1 --publish --yes

Future feature: [kinematic validation](vtor_kinematic_validation.md). No motion projection estimator, accepted position, COG/SOG confidence, new measurement eligibility, or experimental split changes yet.
