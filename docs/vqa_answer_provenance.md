# VQA answer provenance — audited v0.13.5.post3 / VQA v0.4.0

Source-code audit of commit 0b4fca87531a04cda3728048ebf9ccc8767a47eb and the published v3 default validation. Not independent verification of every annotation. Source XML names refer to the normalized golden corpus. The source values, normalization statuses, completed taxonomy, reconstruction, orientation candidates and omission records remain available in their respective products. Default VQA uses Patch_Uint8 and observed-only answers.

## Registered observed tasks

| Source field | Original source and transformations | Final eligibility and formatting |
|---|---|---|
| ais_taxonomy_category | AISShipInformation/Ship_Type; source taxonomy interprets raw AIS byte via frozen historical ITU-R M.1371-5 (2014) dictionary; category of completed source classification | observed_source only; valid text; completed class support >=2 |
| ais_taxonomy_type | Same AIS byte, historical semantic type (not literal modern code or coarse ETL group) | Same provenance and support rule |
| marinetraffic_taxonomy_category | MarineTrafficInformation/Elaborated_type normalized text; frozen historical-label mapping to provider family | observed_source only; available category; class support >=2 |
| marinetraffic_taxonomy_type | Same historical provider label retained as type; grouped provider ID separate | observed_source only; valid text; class support >=2. Unmapped nonempty labels can still pass; review before final acceptance |
| ais_length_m | AISShipInformation/Length; finite positive meters; no scaling, averaging or cross-source substitution | eligible_ais_length and positive; 1 decimal meters |
| ais_width_m | AISShipInformation/Width; finite positive meters; no scaling | eligible_ais_width and positive; 1 decimal meters |
| mt_length_overall_m | MarineTrafficInformation/Length_overall; finite positive meters | eligible_mt_length and positive; 1 decimal meters |
| mt_width_extreme_m | MarineTrafficInformation/Width_extreme; finite positive meters; standardized field name from approved width migration | eligible_mt_width and positive; 1 decimal meters |
| sar_manual_length_m | SARShipInformation/Manual_Length; finite positive author-reported meters; not recalculated from head/tail | eligible_sar_manual_length; 1 decimal meters |
| ais_speed_over_ground_knots | AISShipInformation/Sog; normalize raw 0..1023, divide by ten, discard raw 1023; no temporal interpolation by this pipeline | finite 0..102.2 knots; 1 decimal knots; exploratory |
| derived_ais_image_course_deg | AISShipInformation/Cog; raw 0..3600, divide by ten, discard raw >=3600. Upstream local geographic Jacobian transforms true course into image frame; candidate only | Withheld: missing_value or geographic_to_image_frame_unverified |
| derived_ais_image_heading_deg | AISShipInformation/True_Head; raw 0..511, keep <360 degrees. Upstream geographic Jacobian transforms true heading into image frame; candidate only | Withheld: missing_value or geographic_to_image_frame_unverified |
| derived_sar_image_orientation_deg | SARShipInformation/Head_x, Head_y, Tail_x, Tail_y; directed angle = degrees(atan2(head_x-tail_x,tail_y-head_y)) modulo 360; identical points invalid. Upstream checks H/M agreement and proposes exact 180-degree reversal | Withheld: directional_adjudication_pending |
| mt_gross_tonnage | MarineTrafficInformation/Gross_tonnage; finite positive dimensionless enclosed-volume index | 1 decimal gross tonnage; exploratory; not mass |
| mt_deadweight_t | MarineTrafficInformation/Deadweight; finite positive metric tons | 1 decimal metric tons; exploratory; carrying capacity, not actual vessel mass |

All rows use the registered deterministic question. Text answers strip whitespace, replace underscores, apply aliases and selected acronym expansion (LNG, LPG, VLCC, ULCC, RO-RO/RORO), collapse whitespace, and sentence-case. Raw class value is short_label; numeric short_label is canonical serialized number and short_label_numeric preserves numeric value. Numeric answer is rounded to one decimal plus units; any future angle answer wraps after rounding. Null/invalid values do not generate answers.

## Taxonomy completion

Source-specific classification first; missing classifications may be filled from direct nonconflicting accepted MMSI/IMO identity donors with unanimous original informative static classification. No transitive-only, inferred donors, majority voting or copied voyage-specific qualifiers. Then a frozen semantic crosswalk may translate independent observed or same-vessel evidence from the other taxonomy; no chained cross-standard inference or invented provider IDs. Some translations provide category only. Observed classifications are not overwritten. Both observed and completed types count equally for per-field singleton support (unique observations with selected usable images, selected partitions pooled); only classification questions are suppressed, not whole observations. Default emission still requires observed_source. Cross-standard translations are not emitted in any current mode.

## Optional recovered TRAIN tasks

| Source field | Recovery |
|---|---|
| recovered_ais_taxonomy_category | Same-vessel unanimous original AIS donor classification, category |
| recovered_ais_taxonomy_type | Same-vessel unanimous original AIS donor classification, type |
| recovered_marinetraffic_taxonomy_category | Same-vessel unanimous original MT donor classification, category |
| recovered_marinetraffic_taxonomy_type | Same-vessel unanimous original MT donor classification, type |
| recovered_ais_length_m | Same-vessel AIS length consensus; spread <= max(1 m, 2% median) |
| recovered_ais_width_m | Same-vessel AIS width consensus; spread <= max(0.5 m, 2% median) |
| recovered_mt_length_overall_m | Same-vessel MT length consensus; spread <= max(1 m, 2% median) |
| recovered_mt_width_extreme_m | Same-vessel MT width consensus; spread <= max(0.5 m, 2% median) |

Static numeric recovery requires directly matching accepted identity, no group conflicts, original valid donor values, at least two distinct donor data-takes excluding recipient take, and agreement across all donor values. Result is median of take medians; no replacement of invalid-but-present observations and no cross-standard dimension copying. Length/width pair validity is checked for recovered tasks. Gross tonnage, deadweight and build year are also recovered in the Enhancement, but no recovered VQA questions for those fields exist. Manual length, dynamic AIS speed, heading and course are not recovered from other takes. All eight optional tasks require --include-recovered-train, TRAIN membership, nonempty donors all in TRAIN; recovered numeric tasks also require completed task eligibility. Wording explicitly identifies inferred same-vessel evidence. No recovered TEST answers. Default validation selects the observed-only product, even if other products exist.

## Directional adjudication and unresolved geometry

Upstream geography uses SAR center positions and scene corner metadata, local east/north Jacobian fitting and independent coarse corner consistency checks; true bearing vectors are mapped through the inverse Jacobian. GRD candidates only, SLC frame withheld. Compare circular H/M error before and after exact reversal, accept candidates within 15 degrees, require recorded absolute AIS-SAR offset <=120 seconds, quarantine >45-degree geographic H/C disagreement or inconsistent navigation status at >=5 knots. Course corroboration requires >=5 knots, <=15-degree H/C disagreement and compatible navigation status. All proposals remain unapproved for VQA. 3,717 candidates, 2,071 proposed reversals, zero approved in the post3 report. Corner-order diagnostic flags 62,040 images. Do not infer chip axis orientation solely from matching extents. No new directional labels or resampling are authorized by consolidation.

## Scientific limitations / recommended next review

- Individual observed AIS/MT regression gates are positive-value gates, not completed pair-validity gates. Thus a width greater than length may still be emitted individually despite reconstruction marking the pair invalid; review counts and consider withholding the affected fields. MT length >500 m / width >100 m flags are review-only under the existing split configuration. Do not silently impose new thresholds or replace source values.
- The speed question is exploratory and has no AIS-SAR temporal or rate-of-turn gate; no raw message history is available here to establish contemporaneous speed. Verify upper-end AIS saturation semantics and evaluate time offset before using as exact regression ground truth.
- A valid observed provider label can still be ambiguous or unmapped; review the mapping status and disagreements. Observed-only provenance is not verified ground truth.
- Pooled minimum two completed observations is not independent-vessel support or guaranteed TRAIN/TEST representation. Use classification_support.json emitted_by_partition to determine evaluable classes; 8 AIS and 13 MT singleton fine types withheld at the completed-label level.
- Do not conflate source agreement with independent accuracy. Manual SAR length may be dependent on AIS association; crop dimensions may expose a geometry prior.
- Collection context includes only collection characteristics (sensor, mode, product, polarization, incidence, spacing, representation). Structured metadata retains additional acquisition properties and derives grazing angle 90-incidence, SLC approximate ground spacing r/sin(incidence), native area r*a, azimuth/range ratio and approximate ground area. No target labels, paths, identity or answer-derived metadata should enter model-visible prompts. No source TIFF normalization is performed by VQA generation.
- Raw logs and actual Parquet rows remain local. Published aggregate evidence and audited source code establish generation policy, not independent label correctness or per-row audit of the full corpus.
