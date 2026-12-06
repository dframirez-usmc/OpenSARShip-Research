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

## Quality scale

| Evidence | Points |
|---|---:|
| Eligible AIS length and width | +2 |
| Eligible MarineTraffic length and width | +2 |
| Eligible AIS class | +1 |
| Eligible original MarineTraffic class | +1 |
| AIS/MarineTraffic length agreement within 2 m | +1 |
| AIS/MarineTraffic width agreement within 1 m | +1 |
| Accepted candidate identity | +1 |
| Composite high-quality metadata flag | +1 |
| Known interference | −1 |
| MarineTraffic geometry review flag | −1 |

Display score = max(0, min(10, sum of points)). Legacy signed score = 2 × sum of points. The optimizer retains signed score/20, equivalent to unbounded points/10. No crop-size, SAR-vs-AIS error, or JPEG similarity is scored. Agreement can reflect dependent annotation sources; do not equate the score with correctness. The high-quality flag is a composite and deliberately overlaps constituent criteria, exactly as in the supplied notebook.

## Split and experiment caveats

The static protocol connects candidate vessels, canonical observations and informative exact-content edges into components. An entire component is assigned to TRAIN or TEST. Acquisition overlap remains possible; the strict graph including acquisition constraints is connected in the prior analysis. The MILP preserves training support for each eligible class and targets exact TEST count. It can return a feasible incumbent with nonzero optimality gap; inspect `df_split_feasibility`. The historical 1,212 and 555 TEST counts derive from 30% of 4,040 and 1,850, respectively, not the authors' unpublished sample IDs. The new benchmark has a different selection policy and should not be described as exact replication.

Benchmark train-only median, chip geometry, and sensor-aware ridge baselines are retained for diagnostic comparisons, and publication visualization uses their frozen test predictions. They are not the papers' contour extraction method. The source chips' annotation-dependent extent can leak geometric information into image dimensions. Use controlled experiments, disclose resizing, padding, pixel spacing, modality and target definition, and avoid fitting transforms on TEST. The curated test selection may yield optimistic or shifted results compared with the entire operational population. Do not select hyperparameters on TEST. This repository prepares the future VQA dataset but does not generate or evaluate questions yet.
