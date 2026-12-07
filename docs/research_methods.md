# Research design and data dictionary

## Source research

Huang et al. report 11,346 chips from 41 Sentinel-1 images (abstract, Sections II–III) and analyze three-class tanker/container/bulk-carrier classification on 4,040 GRD samples with 70/30 partition (Sections V-B and VI-A). The original conclusion prints a different chip count; the abstract and dataset construction count are used here. Table I distinguishes resolution from spacing: GRD 20 × 22 m resolution, 10 × 10 m pixel spacing; SLC range resolution 2.7–3.5 m, azimuth resolution 22 m, 2.3 × 17.4 m pixel spacing. Section IV and Fig. 7 document raw, calibrated, grayscale, pseudocolor, Ship.xml and acquisition metadata; Section V-A explains geometric distortion, azimuth smearing and sidelobes. Manual SAR length is a measurement from the imagery rather than an independently established vessel length. AIS-reported zero length is missing, not a zero-meter vessel.

Li et al. report 34,528 chips from 87 scene products, with interference labels and elaborated type levels (Sections 2–3). Their geometric study uses 1,850 dual-pol IW GRD observations with AIS as reference and image processing followed by linear regression (Section 4). Tables 2–3 report preliminary mean relative errors averaged across polarizations of 7.73% length and 36.77% width, and final VV/VH errors of 6.84%/6.53% length, 9.47%/9.09% width. These are historical results, not performance measured by this package. The package retains separate AIS, MarineTraffic and manual SAR annotations and does not infer independent true labels from their agreement. The prior notebooks' actual local extracted archive count is 15,697 acquisition/product-specific observations, 92,806 acquisition-centric physical image files and 26,679 standalone JPEGs. Do not add paper counts to infer the local population, nor assume every paper sample is present in the downloaded archives.

## Data granularity

| Table | Key and purpose |
|---|---|
| `df_files` | Filesystem inventory, dataset-relative and absolute paths |
| `df_scenes` | `scene_id`, product metadata and acquisition identity |
| `df_observations` | `observation_id`, scene/product and ship chip center coordinates |
| `df_ships`, `df_ship_raw` | Normalized ship metadata and original XML field provenance |
| `df_compiled` | One row per product-specific observation, source labels and groups |
| `df_compiled_images` | `image_id`, one row per physical image, source file and content evidence |
| `df_compiled_canonical_groups` | Candidate canonical group summary |
| `df_image_characteristics` | Native decode, layout, dimensions, grayscale and image quality |
| `df_image_channel_statistics` | Per-channel/component numerical statistics |
| `df_observation_sampling_geometry` | Conditional sensor-aware sampling/geometry, not true GSD for all SLC chips |
| `df_mt_taxonomy` | Raw MarineTraffic label to proposed family/subtype mapping |
| `df_phase9_observation_eda` | Keyed EDA and taxonomy extension to compiled |
| `df_experimental_observations` | Compiled + EDA + task eligibility + fixed split + score |
| `df_experimental_images` | Image manifest and inherited observation split |
| `df_experimental_dual_views` | Paired images, shared observation/split, eligibility |
| `df_experimental_splits` | Authoritative per-observation static partition |
| `df_experiment_task_manifest` | Target fields, eligibility fields and permitted input policy |
| `df_experiment_class_vocabulary` | Class support and vocabulary flags |
| `df_few_shot_samples`, `df_few_shot_support` | Nested TRAIN-only episodes and feasibility |
| `df_regression_baseline_predictions`, `df_regression_baseline_metrics` | Frozen geometric baseline results |
| `df_phase11_figure_manifest` | Figure hashes, provenance tables and population |

Important target fields: `ais_ship_type_group` (broad AIS class); `mt_elaborated_type` (original elaborated MarineTraffic label); `proposed_family`, `proposed_subtype` (research taxonomy); `ais_length_m`, `ais_width_m` (AIS); `mt_length_overall_m`, `mt_breadth_extreme_m` (MarineTraffic); `sar_manual_length_m` (manual annotation, not a width source). Missing/invalid measurements remain missing. The four standalone JPEG filename integers are not accepted as verified physical dimensions. Interference unknown is not evidence of a clean scene. Review flags preserve suspicious metadata rather than silently deleting or imputing targets.

## Interpretation and planned experiments

Use the [benchmark guide](research_benchmarks.md) for the authoritative current scoring, split constraints and proposed experiment protocols. The original exploratory `proposed_family` and `proposed_subtype` fields are not the standards-aligned taxonomy. The independently versioned [AIS/MarineTraffic label product](vessel_taxonomy.md) preserves observed and completed labels without modifying benchmark targets. Same-vessel groups, canonical observations and physical images are different units; see [observation reconstruction](observation_reconstruction.md).

The literal third/fourth JPEG integer tokens match normalized AIS length/width wherever comparable in the previous complete filename audit (26,384 length and 26,131 width comparisons). This is source annotation provenance, not independent geometry truth. Do not use numeric filename values as predictive inputs. The sensor-aware geometry estimates are conditional; actual source acquisition geometry and independently generated chips are planned in [Sentinel-1 enrichment](sentinel1_enrichment.md).

## Source references

- Huang et al. (2018), [OpenSARShip: A Dataset Dedicated to Sentinel-1 Ship Interpretation](https://doi.org/10.1109/JSTARS.2017.2755672), IEEE JSTARS 11(1), 195–208.
- Li et al. (2017), [OpenSARShip 2.0: A large-volume dataset for deeper interpretation of ship targets in Sentinel-1 imagery](https://research.monash.edu/en/publications/opensarship-20-a-large-volume-dataset-for-deeper-interpretation-o/), BIGSARDATA.
- [Original project website](https://opensar.sjtu.edu.cn/). Source selection and licensing must be verified separately from the paper citation.
- `source_mapping.json` preserves the original notebook-to-module derivations and hashes.
