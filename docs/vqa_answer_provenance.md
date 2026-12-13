# OpenSARShip VQA answer provenance and scientific curation policy

Historical field-level audit: OpenSARShip v0.13.6; VQA output v0.5.0; registry v0.4.0. For current overrides see [current scientific policy](current_scientific_policy.md).
This is a source-code lineage audit, not independent verification of the authors' individual annotations. The validated post3 v3 input remains the immediate experimental source. The preceding observed-only policy is superseded for VQA generation; historical products remain immutable.

## 1. Scientific policy and order of operations

1. Preserve golden XML, physical imagery, source hashes, source identity evidence and original values.
2. Normalize original fields in Phase 4 (`stages/metadata.py`); retain raw XML fields and normalization status. Phase 6 (`stages/redundancy.py`) establishes direct accepted MMSI and IMO evidence, groups and conflicts; Phase 7 compiles observation records; Phase 8 characterizes images.
3. Before TRAIN/TEST partitioning, `build_enhancements.py` runs the independent source taxonomies, observation reconstruction, orientation candidates and observation/image omissions. Missing values are completed only from supported deterministic semantic translations or original evidence for the same vessel. No KNN, visually similar vessels, statistical imputation, regression from image dimensions, class averages, or chained inferred donors.
4. Source validity is not a guarantee of correctness. Preserve contradictory original values and flag for review. No arbitrary correction of a positive source length/width merely because the other dimension disagrees. Existing recovery donor screening remains conservative and is distinct from VQA review-only checks.
5. Freeze TRAIN/TEST membership with vessel/canonical grouping. The split export retains normalized original fields, completed taxonomy columns, the full reconstruction record, orientation record, image and quality records. Completion does not depend on split assignment. Vessel identity groups remain protected from split leakage. Donor membership is not a VQA eligibility rule; provenance remains available for separate stratified evaluation.
6. Generate a single question per selected image and canonical field using the completed records. The same selection rules apply to TRAIN and TEST. Suppress individual singleton classification labels only. Missing and invalid unrepairable targets remain null/withheld.
7. Direction correction is independent of static recovery; it has provisional, field-specific eligibility and no independently verified directional ground-truth claim.
8. Read back output Parquet, verify source observation/image identity, exact raw numeric or text label, formatted answer, provenance, donor IDs, review flags, and count conservation. Model-visible input is image pixels + collection_context + question, not target fields, review flags or donor IDs.

Raw XML field paths below refer to the standardized golden corpus; the approved width-schema migration changed legacy XML field names without changing their values. The original archives are retained. No new external vessel information is retrieved by this release.

## 2. Classification: four distinct canonical fields

### AIS broad category — ais_taxonomy_category
- XML: AISShipInformation/Ship_Type; raw_AISShipInformation__Ship_Type; normalized ais_ship_type_code and legacy ais_ship_type_group.
- Phase 4 parses the numeric code (0–99 normalized domain). The independent source taxonomy also parses the raw XML as a byte (0–255), so its historical lookup does not simply reuse the coarse ETL group.
- source_taxonomies.interpret_ais uses the frozen historical ITU-R M.1371-5 (2014) dictionary for acquisition-era interpretation. It preserves historical semantic code, category/type, current literal lookup (diagnostic only), modern equivalent, and reporting qualifiers. Reserved/unsupported codes do not invent a class.
- Original classification path: reconstruction_record.taxonomy.original.ais.classification.category.
- Completed path: reconstruction_record.taxonomy.completed.ais.classification.category. Original informative classification wins. Otherwise apply same-vessel static recovery, then a supported MT-to-AIS mapping from the frozen semantic crosswalk. Unmapped evidence remains unavailable. The resulting category can use modern-equivalent nomenclature when translated; record that provenance.
- Answer: completed category string, after singleton support gate and human-readable formatting. The question says enhanced AIS taxonomy, not that AIS broadcast an inferred label.

### AIS specific type — ais_taxonomy_type
- Same XML/code and historical mapping, but selects classification.type (specific semantic type, not an invented modern subtype). Category and type are counted separately.
- Completion uses the same original/same-vessel/cross-standard precedence. No inferred raw byte, hazard qualifier or unsupported type is fabricated. An unresolved type remains null even if a broad category is supported.
- Answer: completed type. Example: the standardized Search and rescue label becomes "Search and rescue vessel". This is a nomenclature transformation, not new visual evidence.

### MarineTraffic broad category — marinetraffic_taxonomy_category
- XML: MarineTrafficInformation/Elaborated_type; raw_MarineTrafficInformation__Elaborated_type; normalized mt_elaborated_type.
- source_taxonomies.interpret_mt looks up the historical text in the frozen provider-family mapping. Provider family is the category. Modern grouped IDs/names and candidate IDs are recorded separately; original provider numeric ID is not invented.
- Original path: reconstruction_record.taxonomy.original.marinetraffic.classification.category. Completed path: reconstruction_record.taxonomy.completed.marinetraffic.classification.category.
- Preserve informative original labels; when unavailable use original same-vessel labels, then a supported AIS-to-MT semantic crosswalk. Some AIS mappings support category only. No nearest-neighbor estimates.
- Answer: completed category after support gate. An unknown provider family can remain null even if the original fine type is present.

### MarineTraffic specific type — marinetraffic_taxonomy_type
- Same XML as the broad category; historical provider label is retained as classification.type. Modern grouped type is not substituted for the historical leaf.
- Completion follows the same priority. AIS-to-MT mapping is only the explicitly mapped semantic label; category-only mappings leave type null. Unmapped nonempty historical labels may remain observed fine types and need review.
- Answer: completed type after support gate. Example "LNG Tanker" becomes "Liquefied natural gas tanker". Source label is retained unmodified in short_label.
- Non-vessel reported objects and ambiguous Drilling Jack Up observations are excluded by the independent observation gate. Conflicting standards are review evidence, not a majority vote between taxonomies.

### Classification recovery details (both taxonomies)

The identity graph uses accepted 9-digit MMSIs (leading digit 2–7, not repeated-digit placeholders) and checksum-valid 7-digit IMO numbers (non-placeholder). A connected candidate group with multiple accepted MMSIs or multiple accepted IMOs is conflict-flagged. Recovery requires direct recipient-to-donor agreement on at least one accepted identifier and no contradiction on another jointly available identifier; transitive-only matches are not donors. All informative directly matched original labels participate in the agreement check. Original classifications must be unanimous and static/informative according to the source taxonomy policy. No majority voting, no inferred donors, no copying voyage-specific qualifiers. Taxonomy recovery can use a single agreeing original donor. Numeric recovery v0.1.4 requires at least one independent other data-take. These are strong identity candidates, not logically infallible proof of identity. Retain donor IDs, matching basis, acquisition times and source evidence.

Cross-standard translation is a one-way deterministic semantic map on the same observation, or on its directly recovered original-source view. A frozen snapshot prevents circular cross-translation. It is not identity recovery and never creates a new observed AIS message or provider ID. Crosswalks can be broader than source labels; provenance is cross_standard_translation, not observed_source. Ambiguous rough AIS proposals remain review-only. No source class is overwritten when informative.

VQA consumes the completed paths, not the raw XML or legacy grouping. Allowed provenance: observed_source (standardized original), same_vessel_observed_donors, cross_standard_translation. VQA retains donor IDs for both direct and translated recovery, and a taxonomy source-disagreement review flag where indicated by the existing crosswalk. No separate recovered_* questions are emitted. Legacy registry aliases are retained for compatibility only.

Class support: per exact completed label and field, unique observations with at least one selected eligible image, across requested partitions. Minimum two observations; no whole-observation deletion. This does not guarantee one independent vessel per partition or coverage in both partitions. singleton_image_accounting.json enumerates each singleton observation-field, original completed label/provenance, selected image count, suppressed image-question pairs, and the counterfactual legacy observed-only count. A singleton class is one observation in a particular taxonomy level, not one image. A vessel may contribute singleton labels to multiple fields.

## 3. Static vessel dimensions

Each field below is normalized as finite positive meters in metadata.py. Missing, empty, nonfinite, nonpositive or invalid numeric tokens are not usable measurements. Raw XML values, normalization status, original normalized values and completion evidence are retained. For four source dimensions, VQA prefers reconstruction_record.static_attributes[FIELD].completed.value with supported provenance. Original positive measurements with a contradictory paired geometry review can be retained with review flags; they are not silently substituted by the other source. No statistical length/width estimation is used for recovery.

### AIS length — ais_length_m
- XML AISShipInformation/Length; raw_AISShipInformation__Length; positive numeric meters. No multiplication or recomputation from the image. The value is the authors' AIS-reported length (not an independently measured radar length).
- Original: ais_length_m. Completed: static_attributes.ais_length_m.completed.value. Recovery: direct same-vessel original AIS lengths, agreement threshold max(1 m, 2% of consensus); see common recovery below.
- Answer: completed length if valid, otherwise supported positive original for review; one decimal meters. Example 310.44 -> 310.4 meters.

### AIS width — ais_width_m
- XML AISShipInformation/Width; raw_AISShipInformation__Width. Original positive numeric meters. No assumption that AIS width equals MT extreme width.
- Completed: static_attributes.ais_width_m.completed.value. Same-source recovery tolerance max(0.5 m, 2% of consensus).
- Answer: completed width, with original/recovered provenance, one decimal meters.

### MarineTraffic length — mt_length_overall_m
- XML MarineTrafficInformation/Length_overall; raw_MarineTrafficInformation__Length_overall. Length overall, positive numeric meters.
- Completed: static_attributes.mt_length_overall_m.completed.value. Same-vessel original MarineTraffic lengths only, tolerance max(1 m, 2%).
- Answer: one decimal meters. Simplified question wording "length" retains the exact length-overall source meaning.

### MarineTraffic width — mt_width_extreme_m
- XML MarineTrafficInformation/Width_extreme; raw_MarineTrafficInformation__Width_extreme. Extreme width, standardized field spelling from approved source migration. Positive numeric meters.
- Completed: static_attributes.mt_width_extreme_m.completed.value. Same-vessel original MarineTraffic widths only, tolerance max(0.5 m, 2%).
- 61 values were recovered in the post3 Enhancement report (full pre-split corpus). They were not used in the previous default observed-only VQA. Now eligible completed widths are selected in either partition. A recovered width fills a normalized missing value; it does not replace a valid original or estimate from AIS width or ship class. The recovery report contains actual donor evidence.

### Manual SAR length — sar_manual_length_m
- XML SARShipInformation/Manual_Length; normalized positive meters. The author's manually reported value is preserved, not recomputed from head/tail coordinates and not averaged with AIS or MT length.
- Existing eligible_sar_manual_length gate and finite positive answer. No same-vessel recovery because this is an observation-specific annotation. One decimal meters. The source author's measurement may depend on its image interpretation and association; not independent validation of AIS.

### Same-vessel static recovery algorithm

observation_reconstruction.static_candidate considers only non-conflicting, directly matched original evidence for the same vessel; recipient and donor objects must pass vessel-status checks. Accepted identifiers and agreement are necessary; no visual similarity, indirect-only graph links, population regression, cross-source copying or imputed donors. Exclude the recipient and every observation in its data-take. Require at least one distinct other donor data-take with valid original values. A single independent take carries the VQA review flag single_independent_donor_take; provenance stays same_vessel_observed_donors. For dimensional donors, the existing conservative valid_value function rejects an original length/width pair if width exceeds length. This is a donor-screening rule, not a universal law of vessel geometry. It is retained for now to avoid changing established recovery results; it may unnecessarily withhold recoveries for unusual broad vessels. Invalid-but-present normalized values are not replaced; raw invalid tokens which normalized to null can be completed from supported donor evidence, with their raw status preserved.

For donor take t calculate median(original donor values in t). Consensus is the median of those take medians. Require the maximum minus minimum of ALL donor observations <= max(absolute tolerance, relative tolerance * abs(consensus)). If not, no recovery. Retain actual donor values, dates, data-take IDs, identity-match basis, min/max, tolerance and provenance. This is consensus of repeated evidence about the same vessel, not a predicted physical measurement from unrelated samples. It is possible for identity reports or static dimensions to change (e.g. refit); no claim of certainty beyond the accepted metadata evidence. If exact physical identity is not established by the evidence or donors disagree, leave the value unavailable. The algorithm does not recover dynamic measurements across acquisitions.

## 4. Gross tonnage and deadweight

### Gross tonnage — mt_gross_tonnage
- XML MarineTrafficInformation/Gross_tonnage; raw_MarineTrafficInformation__Gross_tonnage. Positive finite numeric index of enclosed volume, not mass, no conversion to tons.
- Original normalized field plus static_attributes.mt_gross_tonnage.completed.value. Same-vessel MarineTraffic-only recovery, max(1 index unit, 1% of consensus), same algorithm as dimensions.
- Answer: one decimal gross tonnage, exploratory. Original or recovered provenance. Do not infer from length, width, deadweight or image intensity.

### Deadweight — mt_deadweight_t
- XML MarineTrafficInformation/Deadweight; raw_MarineTrafficInformation__Deadweight. Positive finite metric tons. Capacity for cargo, fuel, supplies etc., not actual mass/displacement or current load.
- Completed path static_attributes.mt_deadweight_t.completed.value; same-vessel MarineTraffic-only tolerance max(1 t, 1% of consensus).
- Answer: one decimal metric tons, exploratory. No statistical inference.

These are observation-associated vessel registry attributes, not image-level labels or ordinary AIS position report fields. Each observation's valid static value can be reused across all its eligible native, calibrated and grayscale representations, and polarizations; do not duplicate-count as separate vessel evidence. Across acquisitions only use the approved exact-identity recovery policy. Provider registry coverage, missing identifiers, vessel type, XML availability and source release differences are plausible reasons for missing values; the published aggregate cannot establish which dominates. Post3 observed-only answers: GT 14,366 / 30,558 images (47.01%); DWT 14,314 / 30,558 (46.84%). These are image-question counts, not observation prevalence. tonnage_availability.json now reports per split, source dataset and product original positive, raw present, normalization statuses, completed, recovered and selected image answers, plus eligible image coverage by representation. Source XML observations, not new Sentinel-1 acquisition products, supply these values. No external registry lookup or new full-scene download in this release.

## 5. Angles and motion

### AIS true heading (image-relative) — derived_ais_image_heading_deg
- XML AISShipInformation/True_Head -> ais_true_heading_raw (0..511 screening) -> ais_true_heading_deg (0..359 valid; discard >=360). No divide by ten. Geographic true heading is the bow's direction clockwise from true north.
- image_geometry fits a local pixel-to-east/north Jacobian from original SAR center_x/center_y and geolocated center_latitude/longitude within each scene; ECEF/local EN basis, no target-label fit. Use up to 24 neighbors within 30 km, minimum 13, independent inner 12-neighbor comparison; check control hull, conditioning <=20, target error <=3 px, median leave-one-out <=2 px, p90 <=5 px, scale relative error <=25%, axis cosine <=0.20, inner/outer direction <=5 deg, independent corner direction <=15 deg. Scene corners are used to resolve candidate orientation; minimum eight controls, margin 2 km and median error <=15 km. SLC candidate frame remains withheld; not a new slant-to-ground image product.
- Jacobian J maps source pixel-right/down increments into local east/north. For true bearing b, solve J*[dx,dy] = [sin(b),cos(b)] and angle = atan2(dx,-dy) in degrees mod 360. This is not a simple addition/subtraction of raw North_Direction. North_Direction is retained for diagnostics.
- Orientation record contains candidate_ais_image_heading_deg and candidate_preferred_heading_deg, manual comparison, temporal and motion flags. Heading and manual must agree within 15 deg directly or after exact reversal; recorded absolute AIS-SAR time offset <=120 s. At speed >=5 knots, >45 deg geographic C/H conflict or anchored/moored/aground navigation state quarantines. Corroboration requires <=15 deg C/H and compatible status.
- VQA v0.5.0 selects candidate_preferred_heading_deg only when flag_orientation_candidate and geometry_status=candidate, on native shape-compatible images (flag_patch_shape_match, xml_shape_status extent/extent_plus_one), never standalone JPEG. Provenance provisional_geographic_heading and provisional_chip_axes_unverified review flag. No assertion that the chip axes have been verified. No raw geographic angle is relabeled as an image angle. Answers in degrees clockwise from image up.

### Manual annotation heading — derived_sar_image_orientation_deg
- XML SARShipInformation/Head_x, Head_y, Tail_x, Tail_y -> sar_head_x/y, sar_tail_x/y; integer source pixel coordinates.
- M = degrees(atan2(head_x-tail_x, tail_y-head_y)) modulo 360, under source x-right/y-down assumption. Missing/coincident endpoints invalid.
- If M and fitted H agree within 15 deg, keep original M. If (M+180) modulo 360 agrees within 15 deg, propose exact reversal. Otherwise withhold. Never average H and M, and do not set M equal to H. Same temporal/motion gates as above.
- VQA uses orientation_record.manual_proposed_deg only for an adjudicated candidate and the same native shape gate. Provenance provisional_manual_aligned or provisional_manual_reversed. The original manual angle remains available. This is a directed heading, not axial modulo-180 orientation. No raw manual-only fallback while registration remains unresolved. This is intentionally conservative even though provisional emission is enabled.

### AIS motion course (image-relative) — derived_ais_image_course_deg
- XML AISShipInformation/Cog -> ais_course_over_ground_raw (0..3600 screening) -> ais_course_over_ground_deg = raw/10 for raw <3600. Geographic direction of ground velocity, distinct from bow direction.
- Transform using the same J and geometric gate, select orientation_record.candidate_ais_image_course_deg. Require recorded absolute AIS-SAR time offset <=120 s; independent of H/M agreement. Low speed (<2 knots or missing) is flagged, not automatically treated as heading. No use of another acquisition's course.
- VQA provenance provisional_geographic_course; same native shape gate and provisional axes review. No raw true-north angle passed off as image coordinates.

### AIS speed over ground — ais_speed_over_ground_knots
- XML AISShipInformation/Sog -> ais_speed_over_ground_raw (0..1023) -> raw/10 for raw <1023, valid 0..102.2 knots. Zero is valid. 1022 is the AIS upper-saturated encoding (102.2 knots or greater); retain numeric lower bound and flag ais_speed_saturation_review rather than pretend it is exact.
- VQA emits the original recorded speed, no recovery or temporal interpolation. Flag missing or >120 s recorded AIS-SAR offset as ais_speed_time_offset_review. Exploratory task; source may not reflect speed at SAR acquisition. One decimal knots.

### Why angular answers were zero in v0.4.0

The earlier target function had unconditional exclusions for all three directions: frame_unverified on heading/course and directional_adjudication_pending on manual. It did not consume the upstream candidate labels even if they passed adjudication. Post3 full-corpus candidates: 3,717; 2,071 proposed manual reversals; zero independently approved. Retained observations: 15,622, selected images 30,558, zero angular answers from 91,674 possible field-image pairs. The new experimental gate consumes already calculated candidates. It does NOT resolve the 62,040 corner-order failures or establish true chip handedness, and it does not certify the angles. Do not describe provisional experimental labels as independently verified test truth. Shape-compatible native images conditionally preserve raster axes; manual and fitted angles may share a coordinate convention error. Inspect PNGs and stratify evaluation by provisional provenance. Separate future validation is required for manual-only targets, SLC, and standalone JPEG mapping.

## 6. Additional geometry tasks and review diagnostics

ais_aspect_ratio = selected ais_length_m / selected ais_width_m; mt_aspect_ratio = selected mt_length_overall_m / selected mt_width_extreme_m. Both inputs must be finite positive. No inference of missing dimension. Unitless one-decimal answer, unrounded short_label_numeric, provenance derived_completed_aspect_ratio and union of any same-vessel donor IDs. Review width > length rather than automatically rejecting; broad craft, unusual vessels and dimension-definition differences are possible.

dimension_quality_review.json contains observation-level selected values and ratios:
- AIS L/W, MT L/W, AIS L/MT W and MT L/AIS W; flag ratios below one.
- AIS L/MT L, AIS L/manual L, MT L/manual L, AIS W/MT W; flag larger-to-smaller ratio >1.5.
- Review lengths >500 m, widths >100 m (including manual length threshold 500 m).
- From shape-compatible nominally assessable Patch_Uint8 geometry use conditional ground range and azimuth coverage in meters. Crop diagonal = sqrt(range coverage^2 + azimuth coverage^2). Flag values >1.25 times diagonal. Compare ratios; do not infer dimensions or discard from these flags. SLC ground range is conditional local flat-sea approximation. Crop padding and SAR scattering/shadow/motion make this an imperfect bound.
- Nonpositive/invalid values are withheld by numeric validation; no empirical lower/upper hard cutoff beyond existing validity. Review flags are engineering thresholds, not established population or vessel-specific bounds. No automatic source swapping or estimated "correct" dimensions. Pixel dimensions can be a useful geometric prior for later model baselines, not ground-truth imputation.
- This release computes additional review ratios from the existing frozen inputs during VQA preflight, before emitting answers; it does not modify the earlier reconstruction or frozen split. To use these flags in split optimization would require a separately versioned Enhancement and explicit policy decision.

## 7. Other AIS fields (not new VQA targets yet)

- ais_rate_of_turn_raw: AISShipInformation/Rot, original scale retained. Standard signed AIS ROT code -126..126 uses sign(code)*(abs(code)/4.733)^2 deg/min; -128 unavailable; +/-127 special qualitative/saturation indication (not an exact numeric rate). Must determine whether OpenSARShip XML stores signed code, unsigned byte or decoded rate before converting. Never derive ROT from COG; dynamic, no same-vessel static recovery.
- ais_navigation_status_code: AISShipInformation/Nav_Status; integer 0..15. ETL maps codes 0..8 to descriptions (under way, anchor, not under command, restricted maneuverability, constrained draught, moored, aground, fishing, sailing). 15 unavailable; remaining codes need acquisition-era semantics. A future classification task may be useful, but status is reported/operational, not reliably visible in a chip. No static completion.
- ais_course_over_ground_deg: original true-north course; already the input to derived_ais_image_course_deg. Do not register raw true-north course as an image-only answer without a verified north reference. Similarly ais_true_heading_deg is the source of the heading task, not a separate missing motion task.
- ais_draught_raw: AISShipInformation/Draught; unit unresolved in XML. Standard Message 5 uses decimeters, 0 unavailable and 255 meaning 25.5 m or greater. Need verify XML encoding/distribution before conversion. Draught changes with loading and is not a static length/width-like measurement; no same-vessel extrapolation across voyages. A side-looking SAR chip may not show underwater hull/draught.
- mt_year_built is already recoverable with exact year consensus and acquisition-year validity but not a registered VQA task.

References for encoding/physical semantics: USCG NAVCEN Class A position reports https://navcen.uscg.gov/ais-class-a-reports ; Class A static/voyage Message 5 https://www.navcen.uscg.gov/ais-class-a-static-voyage-message-5 ; MarineTraffic vessel characteristics https://support.marinetraffic.com/en/articles/9552750-vessel-characteristics . These specify the normal message/data semantics, not proof of the OpenSARShip XML encoding.

## 8. Final answer serialization and review

vqa.py REGISTRY has one active template per canonical field. Text answers strip whitespace, replace underscores, expand known acronyms LNG/LPG/VLCC/ULCC/RO-RO, apply explicit aliases, collapse whitespace and sentence case. Missing/unknown placeholders are rejected. Numeric answers are finite, valid, one decimal with units (aspect ratio unitless); angular values wrap after rounding. short_label retains original standardized text or canonical numeric serialization; short_label_numeric retains the unrounded numeric value; provenance and donor_observation_ids describe the selected completed target; review_flags and exploratory distinguish limitations. Exact source provenance remains in the hashed input record via observation_id and input_identity_sha256. The selected image and source hash are verified; no new radiometric transformations in VQA.

coverage.json includes per-field possible/created/skipped, observation counts and provenance counts, checked against readback. classification_support.json contains completed and actual emitted partition support. singleton_image_accounting.json, dimension_quality_review.json and tonnage_availability.json are local detailed diagnostics. The public validation reports only aggregate allowlisted counts, no individual donor identifiers or source records.

Immediate test: use existing v3 serialized inputs, run python tools/validate_release.py --profile unit-tests --publish, then python tools/validate_release.py --profile vqa --split-version v3 --publish. Output enhancements/tasks/vqa/v0.5.0/<fingerprint>/; v0.4.0 preserved. Do not rebuild Enhancements or split for this immediate test: orientation product identity currently hashes the whole vqa.py (bow helper dependency), so changing VQA code can create a new orientation fingerprint despite unchanged angular calculation. If rebuilding Enhancements later, re-export the same frozen membership and select the exact new serialized input directory; multiple eligible input fingerprints require explicit selection. No new solve is necessary. This dependency granularity is a known maintenance issue, not an instruction to delete historical products.

## v0.13.7 amendment

The omission Enhancement v0.4.0 sets effective identity-dependent labels to null with provenance omitted_identity_conflict and review_required=true. Source evidence is not mutated. VQA v0.6.0 consumes this ledger; corrected manual heading is omitted for identity-conflicted observations because correction relies on AIS; independent manual SAR length is retained. Orientation v0.2.0 stores sorted crop bounds, assumed native axes, independent tri-state disagreement flags, and effective corrected manual candidates. A reordered-bound center offset is not verified chip handedness. The 120 s temporal gate remains pending report-based calibration. See architecture_review.md for full current procedure.

As of v0.13.7, the general dimension-quality report is generated by `python reports/generate_reports.py --diagnostic population` before splitting, rather than during VQA. VQA still produces emission-specific coverage/tonnage/singleton accounting. Current commands and paths are in [architecture_review.md](architecture_review.md).

## Current v0.16 overrides

Use [current scientific policy](current_scientific_policy.md) for effective H/C/M, registration history, independent donor counts and versioned outputs. Same-IMO screened registration histories may be accepted despite changed MMSI. Historical directional gating descriptions above are superseded. Evaluate observed-only and recovered labels separately where scientific evaluation requires it.
