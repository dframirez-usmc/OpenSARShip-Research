# VTOR snapshot v4 relation inventory

The current [snapshot](v0.19_vtor_consolidation.md#read-a-snapshot) indexes **79 Parquet relations across seven layers**. Use `layer.relation` in `Catalog.read`, particularly for `blocking_audit`, `nodes` and `edges`, which occur in multiple layers. The separate measurement component holds the nested unsplit view returned by `Catalog.measurements()`. Its columns do not add to the relation count.

| Layer | Tables | Contents |
| --- | ---: | --- |
| `structural` | 17 | Full source roster, evidence, native and derived rasters |
| `identity` | 7 | Identity diagnostics, supporting evidence and candidate pairs |
| `graph` | 8 | Pair decisions, components, donors and graph topology |
| `vessel` | 18 | Product, encounter, association and supplemental graph evidence |
| `metadata` | 13 | Source projections, constraints, omissions and task decisions |
| `raster` | 11 | Native measurements, geometry and raster transforms |
| `recovery` | 5 | Candidate directions, measurements and cross-product checks |

The first four sections list the original 50 relations. The [additional 29 relations](#snapshot-projections) appear below. Some projections inherit their source columns and Arrow types. To inspect the exact schema without loading all data, use `catalog` from the snapshot example.

```python
import pyarrow.parquet as pq

for name, entry in sorted(catalog.index["relations"].items()):
    layer, table = name.split(".")
    schema = pq.read_schema(catalog.paths[layer] / (table + ".parquet"))
    print(name, entry["rows"], schema.names)
```

See the [model and review procedure](vtor_vessel.md). Each table below is a file in the indicated product. Names are scoped to the product. Keys are row identifiers or composite grains. Arrow types use s for UTF-8 strings, i for int64, f for float64 and b for boolean. The suffix ! means required. The three parent products use nullable Arrow fields and enforce logical keys during validation. The extension requires its primary keys even for empty typed relations. UTC values are ISO strings where normalized. Raw source time strings retain their original format.

## Structural parent (17 relations)

| Relation | Key or grain | Arrow fields |
|---|---|---|
| `vessels` | `vessel_id` | `vessel_id:s` `legacy_group_id:s` `status:s` `member_count:i` `membership_sha256:s` |
| `vessel_times` | `vessel_time_id` | `vessel_time_id:s` `vessel_id:s` `legacy_event_id:s` `data_take_group_id:s` `status:s` `start_utc:s` `end_utc:s` `reference_utc:s` `span_seconds:f` `member_count:i` `latitude:f` `longitude:f` |
| `observations` | `observation_id` | `observation_id:s` `xml_record_id:s` `scene_id:s` `vessel_candidate_id:s` `time_candidate_id:s` `accepted_vessel_id:s` `accepted_time_id:s` `sar_datetime_utc:s` `product_type:s` `data_take_group_id:s` `legacy_vessel_group_id:s` `legacy_event_id:s` `omitted:b` `evidence_json:s` |
| `source_records` | `xml_record_id` | `xml_record_id:s` `observation_id:s` `dataset:s` `relative_path:s` `ordinal:i` `source_sha256:s` `parsed_sha256:s` `raw_fields_json:s` `normalization_json:s` |
| `source_products` | `scene_id` | `scene_id:s` `data_take_group_id:s` `product_type:s` `metadata_json:s` |
| `data_takes` | `data_take_group_id` | `data_take_group_id:s` `metadata_json:s` |
| `vessel_identifiers` | `evidence_id` | `evidence_id:s` `observation_id:s` `vessel_candidate_id:s` `field:s` `value:s` `normalization_status:s` |
| `vessel_attributes` | `evidence_id` | `evidence_id:s` `observation_id:s` `vessel_candidate_id:s` `field:s` `numeric_value:f` `text_value:s` `normalization_status:s` |
| `ais_records` | `ais_record_id` | `ais_record_id:s` `observation_id:s` `xml_record_id:s` `ais_datetime_utc:s` `message_code:i` `mmsi:s` `heading_deg:f` `course_deg:f` `speed_knots:f` `navigation_status:i` `payload_sha256:s` `evidence_json:s` |
| `position_evidence` | `position_id` | `position_id:s` `observation_id:s` `time_candidate_id:s` `ais_record_id:s` `kind:s` `timestamp_utc:s` `latitude:f` `longitude:f` `frame:s` `status:s` |
| `sar_annotations` | `observation_id` | `observation_id:s` `head_x:f` `head_y:f` `tail_x:f` `tail_y:f` `manual_length_m:f` `evidence_json:s` |
| `identity_edges` | `edge_id` | `edge_id:s` `observation_id_a:s` `observation_id_b:s` `evidence_json:s` |
| `temporal_candidates` | `edge_id` | `edge_id:s` `observation_id_a:s` `observation_id_b:s` `same_take:b` `same_vessel_candidate:b` `same_mmsi:b` `same_imo:b` `identifier_conflict:b` `time_difference_seconds:f` `distance_m:f` `length_difference_m:f` `width_difference_m:f` `within_upper_bound:b` `status:s` `evidence_json:s` |
| `rasters` | `raster_id` | `raster_id:s` `observation_id:s` `native_image_id:s` `representation:s` `polarization:s` `kind:s` `relative_path:s` `sha256:s` `width_px:i` `height_px:i` `channel_count:i` `mask_path:s` `mask_sha256:s` `eligible:b` `evidence_json:s` |
| `raster_lineage` | `child_raster_id` | `child_raster_id:s` `parent_raster_id:s` `relation:s` |
| `raster_attempts` | `attempt_id` | `attempt_id:s` `native_image_id:s` `observation_id:s` `kind:s` `status:s` `reason:s` `evidence_json:s` |
| `eligibility` | `decision_id` | `decision_id:s` `entity_type:s` `entity_id:s` `scope:s` `eligible:b` `evidence_json:s` |

## Identity parent (7 relations)

| Relation | Key or grain | Arrow fields |
|---|---|---|
| `identity_pairs` | `observation_id_a, observation_id_b` | `observation_id_a:s` `observation_id_b:s` `vessel_id_a:s` `vessel_id_b:s` `same_vessel:b` `same_time:b` `same_take:b` `same_scene:b` `blocks:s` `mmsi_state:s` `imo_state:s` `name_state:s` `callsign_state:s` `name_similarity:f` `ais_type_state:s` `mt_type_state:s` `flag_state:s` `identity_cohort:s` `sar_dt_s:f` `ais_dt_s:f` `sar_distance_m:f` `ais_distance_m:f` `projected_distance_m:f` `ais_implied_speed_knots:f` `simultaneous_ais_position_difference:b` `same_dynamic_payload:b` `sog_a:f` `sog_b:f` `cog_a:f` `cog_b:f` `navigation_a:i` `navigation_b:i` `ais_ratio_relative:f` `mt_ratio_relative:f` `cross_ais_mt_length_ab_relative:f` `cross_ais_mt_length_ba_relative:f` `cross_ais_mt_width_ab_relative:f` `cross_ais_mt_width_ba_relative:f` `ais_length_m_abs:f` `ais_length_m_relative:f` `ais_width_m_abs:f` `ais_width_m_relative:f` `mt_length_overall_m_abs:f` `mt_length_overall_m_relative:f` `mt_width_extreme_m_abs:f` `mt_width_extreme_m_relative:f` `mt_gross_tonnage_abs:f` `mt_gross_tonnage_relative:f` `mt_deadweight_t_abs:f` `mt_deadweight_t_relative:f` `mt_year_built_abs:f` `mt_year_built_relative:f` |
| `group_pairs` | `vessel_id_a, vessel_id_b` | `vessel_id_a:s` `vessel_id_b:s` `observation_pair_count:i` `blocks:s` `both_identifier_agreement_pairs:i` `identifier_conflict_pairs:i` `same_take_pairs:i` `same_scene_pairs:i` `minimum_sar_distance_m:f` `minimum_ais_length_relative:f` `minimum_mt_length_relative:f` |
| `group_profiles` | `vessel_id` | `vessel_id:s` `status:s` `observations:i` `time_candidates:i` `data_takes:i` `distinct_imo:i` `distinct_mmsi:i` `distinct_name:i` `distinct_callsign:i` `same_scene_pairs:i` `overlapping_mmsi_intervals:b` `first_sar_utc:s` `last_sar_utc:s` |
| `identifier_intervals` | `vessel_id, field, value` | `vessel_id:s` `field:s` `value:s` `observations:i` `data_takes:i` `first_observed_utc:s` `last_observed_utc:s` |
| `position_residuals` | `observation_id` | `observation_id:s` `vessel_id:s` `time_id:s` `product_type:s` `ais_to_sar_dt_s:f` `ais_to_sar_signed_dt_s:f` `original_to_projected_m:f` `projected_to_sar_m:f` `original_to_sar_m:f` `match_distance_m:f` `sog_knots:f` `cog_deg:f` `heading_deg:f` `navigation_status:i` `position_accuracy:i` `dynamic_payload_sha256:s` `dynamic_payload_complete:b` |
| `static_support` | `observation_id, field` | `observation_id:s` `vessel_id:s` `field:s` `observed:b` `other_take_support:i` `other_take_value_count:i` `other_take_min:f` `other_take_max:f` `other_take_distinct_values:i` |
| `blocking_audit` | `block` | `block:s` `queries:i` `candidate_edges:i` `truncated_queries:i` `skipped_buckets:i` `skipped_records:i` |

## Graph parent (8 relations)

| Relation | Key or grain | Arrow fields |
|---|---|---|
| `pair_reviews` | `pair_id` | `pair_id:s` `observation_id_a:s` `observation_id_b:s` `vessel_id_a:s` `vessel_id_b:s` `legacy_blocks:s` `conditioned_fields:s` `exact_position_block:b` `identity_status:s` `mmsi_state:s` `imo_state:s` `name_state:s` `callsign_state:s` `name_similarity:f` `ais_type_state:s` `mt_type_state:s` `flag_state:s` `same_scene:b` `same_take:b` `same_time:b` `sar_dt_s:f` `sar_distance_m:f` `ais_dt_s:f` `ais_distance_m:f` `simultaneous_position_status:s` `same_dynamic_payload:b` `temporal_status:s` `temporal_disposition:s` `ais_length_m_relative:f` `ais_width_m_relative:f` `mt_length_overall_m_relative:f` `mt_width_extreme_m_relative:f` `mt_gross_tonnage_relative:f` `mt_deadweight_t_relative:f` `mt_year_built_relative:f` |
| `blocking_audit` | `field` | `field:s` `queries:i` `compatible_groups_examined:i` `truncated_queries:i` `selected_pairs:i` `new_pairs:i` |
| `components` | `component_id` | `component_id:s` `proposed_vessel_id:s` `status:s` `vessel_candidates:i` `observations:i` `distinct_imo:i` `distinct_mmsi:i` `mmsi_history:s` `repeated_scene:b` `simultaneous_position_difference:b` |
| `component_members` | `vessel_id` | `vessel_id:s` `component_id:s` `proposed_vessel_id:s` `status:s` |
| `historical_mmsi` | `component_id, mmsi` | `component_id:s` `mmsi:s` `first_observed_utc:s` `last_observed_utc:s` `observations:i` `unknown_timestamps:i` |
| `static_donors` | `recipient_id, evidence_id` | `recipient_id:s` `donor_id:s` `field:s` `evidence_id:s` `component_id:s` `scope:s` `donor_take_id:s` `donor_source_hash:s` |
| `nodes` | `node_id` | `node_id:s` `node_type:s` `source_table:s` `source_key:s` |
| `edges` | `edge_id` | `source_id:s` `target_id:s` `edge_id:s` `relation:s` `source_table:s` `source_key:s` `status:s` |

## Vessel extension (18 relations)

| Relation | Key or grain | Arrow fields |
|---|---|---|
| `product_details` | `scene_id` | `scene_id:s!` `mission:s` `mode:s` `orbit:i` `pass_direction:s` `slice_number:i` `start_utc:s` `stop_utc:s` `relative_orbit:i` `slice_count:i` `sample_type:s` `resolution_class:s` `first_line_utc:s` `last_line_utc:s` `processor:s` `range_spacing_m:f` `azimuth_spacing_m:f` `range_looks:f` `azimuth_looks:f` `width_px:i` `height_px:i` `range_sampling_mhz:f` `line_interval_s:f` `xml_status:s!` `xml_count:i!` |
| `product_documents` | `document_id` | `document_id:s!` `scene_id:s!` `dataset:s!` `relative_path:s!` `source_sha256:s!` `parsed_sha256:s!` `declared_product:s` `processing_time_raw:s` `swath:s` `calibration_raw:s` `calibration_factor_raw:s` |
| `metadata_sections` | `section_id` | `section_id:s!` `document_id:s!` `block:s!` `element:s!` `block_index:i!` `child_index:i!` `children:i!` |
| `product_bands` | `band_id` | `band_id:s!` `scene_id:s!` `section_id:s` `swath:s` `polarization:s` `band_names:s` `source:s!` |
| `patches` | `patch_id` | `patch_id:s!` `observation_id:s!` `xml_record_id:s!` `frame:s!` `upper_left_x:i` `upper_left_y:i` `lower_right_x:i` `lower_right_y:i` `center_x:i` `center_y:i` `bounds_status:s!` `negative_bounds:b` `reordered:b` `noise_block:b!` `interference:b` `interference_status:s!` `port:b` `port_status:s!` `multi_ship:b` `multi_ship_status:s!` |
| `patch_neighbors` | `link_id` | `link_id:s!` `patch_id:s!` `observation_id:s!` `evidence_id:s!` `status:s!` |
| `sar_details` | `observation_id` | `observation_id:s!` `xml_record_id:s!` `north_direction_deg:f` `chip_direction_deg:f` `incidence_angle_deg:f` `elevation_angle_deg:f` `slant_range_time_raw:f` `slant_status:s!` `manual_width_m:f` |
| `sar_ais_matches` | `observation_id` | `observation_id:s!` `xml_record_id:s!` `ais_record_id:s!` `projected_position_id:s!` `ais_minus_sar_s:f` `distance_error_m:f` `length_error_m:f` `length_error_rate:f` |
| `ais_details` | `ais_record_id` | `ais_record_id:s!` `xml_record_id:s!` `position_accuracy_code:i` `rotation_raw:f` `draught_raw:f` |
| `mt_snapshots` | `observation_id` | `observation_id:s!` `xml_record_id:s!` `retrieval_utc:s` `block_present:b!` |
| `raster_assets` | `raster_id` | `raster_id:s!` `patch_id:s!` `frame:s!` `storage_format:s` `dtype:s` `representation_role:s!` `source_link:s` `registration:s!` `origin_x_px:f` `origin_y_px:f` `footprint:s!` `attempt_id:s` `run_id:s` `radiometry:s` `interpolation:s` |
| `raster_bands` | `band_id` | `band_id:s!` `raster_id:s!` `channel_index:i!` `product_band_id:s` `mapping_status:s!` |
| `lineage_roles` | `link_id` | `link_id:s!` `child_raster_id:s!` `parent_raster_id:s!` `parent_role:s!` `run_id:s` `status:s!` |
| `encounters` | `encounter_id` | `encounter_id:s!` `vessel_time_id:s!` |
| `associations` | `decision_id` | `decision_id:s!` `association_id:s!` `curation_version:s!` `relation:s!` `child_type:s!` `child_id:s!` `parent_type:s!` `parent_id:s!` `evidence_table:s!` `evidence_key:s!` `status:s!` `reason:s!` `method:s!` `policy_version:s!` `score:f` `reviewer:s` `decided_utc:s` `supersedes:s` |
| `review_history` | `decision_id` | `decision_id:s!` `association_id:s!` `curation_version:s!` `relation:s!` `child_type:s!` `child_id:s!` `parent_type:s!` `parent_id:s!` `evidence_table:s!` `evidence_key:s!` `status:s!` `reason:s!` `method:s!` `policy_version:s!` `score:f` `reviewer:s` `decided_utc:s` `supersedes:s` |
| `nodes` | `node_id` | `node_id:s!` `node_type:s!` `source_table:s!` `source_key:s!` |
| `edges` | `edge_id` | `source_id:s!` `target_id:s!` `edge_id:s!` `relation:s!` `source_table:s!` `source_key:s!` `status:s!` |

## Snapshot projections

The following names use the layer prefix in the heading. The linked review sections describe how to interpret the values.

### [Metadata](v0.19_vtor_consolidation.md#metadata-review) · `metadata`

- Source attributes and grouping include `target_features`, `mt_taxonomy`, `group_members` and `constraint_edges`.
- Class and measurement evidence include `class_claims`, `class_completions`, `static_completions` and `completion_donors`.
- Eligibility and task policy include `identity_screening`, `image_eligibility`, `task_decisions`, `decision_reasons` and `label_omissions`.

### [Raster](v0.19_vtor_consolidation.md#raster-review) · `raster`

- Measurements include `raster_quality`, `channel_statistics`, `raster_geometry`, `sampling_geometry`, `target_image_summary` and `jpeg_review`.
- Geometry and orientation include `geometry_candidates`, `orientation_labels`, `image_orientation_eligibility` and `scene_diagnostics`.
- `raster_transforms` joins to `structural.raster_attempts` by `attempt_id`. A withheld attempt can lack an output raster.

### [Recovery](v0.19_vtor_consolidation.md#directional-recovery-reconciliation) · `recovery`

- Target and image evidence include `directional_observations`, `directional_image_candidates` and `measurement_quality`.
- Pair and donor evidence include `matched_frame_validation` and `location_donor_candidates`.

## Directed topology

The graph stores the referencing node first. Use predecessors for the inverse direction. Each keyed edge also stores its source relation, source key and status. A candidate edge preserves a hypothesis. Reading an edge in reverse leaves its status unchanged.

| Layer | From | Relation | To | Status |
|---|---|---|---|---|
| Graph | vessel_times.vessel_id | TIME_OF | vessels | candidate |
| Graph | vessel_times.data_take_group_id | TIME_IN_TAKE | data_takes | candidate |
| Graph | observations.vessel_candidate_id | VESSEL_CANDIDATE | vessels | candidate |
| Graph | observations.time_candidate_id | TIME_CANDIDATE | vessel_times | candidate |
| Graph | observations.scene_id | OBSERVED_IN | source_products | source |
| Graph | observations.xml_record_id | HAS_XML_RECORD | source_records | source |
| Graph | source_products.data_take_group_id | PRODUCT_IN_TAKE | data_takes | source |
| Graph | vessel_identifiers.observation_id | ASSERTED_BY | observations | source |
| Graph | vessel_identifiers.vessel_candidate_id | IDENTIFIER_SUPPORTS_CANDIDATE | vessels | candidate |
| Graph | vessel_attributes.observation_id | MEASURED_BY | observations | source |
| Graph | vessel_attributes.vessel_candidate_id | ATTRIBUTE_SUPPORTS_CANDIDATE | vessels | candidate |
| Graph | ais_records.observation_id | AIS_FOR_OBSERVATION | observations | source |
| Graph | ais_records.xml_record_id | AIS_FROM_XML | source_records | source |
| Graph | position_evidence.observation_id | POSITION_FOR_OBSERVATION | observations | source |
| Graph | position_evidence.time_candidate_id | POSITION_SUPPORTS_TIME | vessel_times | candidate |
| Graph | position_evidence.ais_record_id | POSITION_FROM_AIS | ais_records | source |
| Graph | sar_annotations.observation_id | ANNOTATION_FOR | observations | source |
| Graph | rasters.observation_id | RASTER_FOR | observations | source |
| Graph | raster_attempts.observation_id | ATTEMPT_FOR | observations | source |
| Graph | raster_attempts.native_image_id | ATTEMPT_NATIVE | rasters | source |
| Graph | eligibility | ELIGIBILITY_OF | observations or rasters | source |
| Graph | observations | LEGACY_IDENTITY, LEGACY_TEMPORAL | observations | candidate |
| Graph | observations | IDENTITY_REVIEW, TEMPORAL_REVIEW | observations | review outcome |
| Graph | rasters | derived_from, source_image_association | rasters | source catalog assertion |
| Graph | vessels | COMPONENT_REVIEW | components | component disposition |
| Graph | observations | POTENTIAL_STATIC_DONOR | vessel_attributes | support scope |
| Vessel | product_documents.scene_id | DESCRIBES_PRODUCT | source_products | source or candidate |
| Vessel | metadata_sections.document_id | SECTION_OF | product_documents | source |
| Vessel | product_bands.scene_id | BAND_OF_PRODUCT | source_products | source or candidate |
| Vessel | product_bands.section_id | BAND_METADATA | metadata_sections | source |
| Vessel | patches.observation_id | PRIMARY_TARGET | observations | source |
| Vessel | mt_snapshots.observation_id | MT_FOR_TARGET | observations | source |
| Vessel | mt_snapshots.xml_record_id | MT_FROM_XML | source_records | source |
| Vessel | sar_ais_matches.observation_id | MATCH_FOR_TARGET | observations | source |
| Vessel | sar_ais_matches.ais_record_id | MATCHED_RECORD | ais_records | source |
| Vessel | sar_ais_matches.projected_position_id | SOURCE_PROJECTION | position_evidence | source |
| Vessel | raster_bands.raster_id | CHANNEL_OF | rasters | source |
| Vessel | raster_bands.product_band_id | POSSIBLE_BAND | product_bands | candidate |
| Vessel | observations | TARGET_EVENT | vessel_times | candidate |
| Vessel | vessel_times | EVENT_ENCOUNTER | encounters | candidate |
| Vessel | encounters | ENCOUNTER_VESSEL | vessels | candidate |
| Vessel | rasters | REPRESENTS_PATCH | patches | candidate for standalone JPEG, otherwise source |
| Vessel | rasters | OUTPUT_OF | raster_attempts | source |
| Vessel | rasters | PARENT_ROLE | rasters | source for derivation, candidate for source-image association |
