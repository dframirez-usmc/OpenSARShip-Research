# Metadata-derived visual question answering

## Current workflow

In v0.20, VQA always runs on the enhanced **unsplit** model after scientific curation and before experimental splitting. The default five-stage validation performs both operations in order. Stop after VQA with:

```bash
python tools/validate_release.py --mode enhanced --skip-split
```

For exact-artifact reuse, use the enhanced model path recorded in `dataset-pipeline.json`:

```bash
python scripts/create_vqa_samples.py --model "<enhanced model directory>"
python scripts/experimental_split.py --model "<enhanced model directory>" --vqa "<unsplit VQA directory>"
```

The first script produces `outputs/vqa/v0.8.3/<identity>/all.parquet` from the model's verified measurements. The second partitions those rows, preserving their sample IDs, questions, answers and provenance. A canonical-only model cannot generate VQA because its omission decisions are unevaluated. The default representation and scientific label policies are unchanged; the experimental partitioning policy is new. Previously generated partitioned VQA artifacts remain available for historical research comparison, not as inputs to the new pipeline.

See the [v0.20 architecture and validation guide](v0.20_canonical_vtor.md) and [current benchmark protocol](research_benchmarks.md).


## Storage and lineage

    outputs/vqa/v0.8.3/<identity-sha256>/
        all.parquet
        question_registry.json
        coverage.json
        metadata_coverage.json
        classification_support.json
        classification_label_omissions.json
        singleton_image_accounting.json
        tonnage_availability.json
        manifest.json
    outputs/experimental_split/v0.20.0/<identity-sha256>/
        train.parquet
        test.parquet
        assignments.parquet
        coverage.json
        split_lock.json
        manifest.json

Parquet with Zstandard compression preserves typed scalar and nested columns and supports efficient column projection. Source images are referenced by verified dataset paths, not duplicated. The unsplit VQA inputs refer to an exact enhanced VTOR measurement manifest. The final benchmark binds the exact canonical, enhanced and unsplit VQA manifests and preserves all sample fields except the split designation. Version directories are content-addressed by lineage/configuration and hashed artifacts; existing products are verified rather than overwritten.

## VQA record contract

One sample per eligible selected image and nonmissing eligible source field. Default is all usable Patch_Uint8 images in their resolved polarization, including GRD and SLC, not all duplicate representations. Other representations, including raw/calibrated multiband files, can be selected explicitly. No assumption about TIFF band order. No image resize or normalization is performed at generation.

- image: relative path, image ID, source SHA-256, representation, format, width, height, channels, native axes, shape, dtype, complex flag, layout and polarization.
- question and answer: canonical one-per-field templates; numeric answers have one decimal and spelled-out units. Short label preserves exact source string or canonical numeric text; short_label_numeric is the unrounded numeric target for evaluation. Known label display aliases and acronym expansions do not change raw labels.
- source_field, source_fields, provenance, donor_observation_ids, template_id: audit and filtering information, not prompt inputs.
- collection_metadata: product ID, satellite, acquisition mode, product type/class, ground or slant range plane, polarization, actual available incidence/elevation, pixel spacing, looks, orbit direction, sample type, frequency, bandwidth, sampling rate and times. Unverified squint angle and metric spatial resolution placeholders are omitted. Derived grazing angle, approximate ground-range spacing (SLC: native slant spacing divided by sine of incidence), native and approximate ground sampling area, and azimuth-to-range spacing ratio are recorded when valid. The local flat-surface approximation is not a measured resolution. Pixel spacing is NOT resolution. Product resolution class is not measured resolution.
- collection_context: a deterministic sentence ordered by spacecraft, mode, product type, polarization, incidence angle, native range/azimuth sampling and chip representation/file format. Missing quantities are omitted; no placeholders or invented measurements. Identifiers, coordinates, labels, filename text, crop dimensions and other answer-derived metadata are never added to model-visible text.
- sample_id, observation_id, split, input_identity_sha256: immutable mapping to the input product and question registry. One image may yield many questions; these are not independent physical observations.

The source field registry is versioned in the code and exported as question_registry.json. Observed dimensions (AIS, MarineTraffic, manual SAR), source-specific broad vessel category/specific vessel type, AIS speed, derived manual bow direction and exploratory gross tonnage/deadweight are supported. Image-relative AIS course/heading templates are registered but intentionally skipped pending verification of North_Direction sign, raster handedness and projection. Their geographic originals remain in the split inputs. The bow direction uses atan2(head_x-tail_x, tail_y-head_y) modulo 360 degrees, clockwise from raster up; not true geographic heading, and not used for standalone JPEGs whose raster frame is unverified. Velocity, absolute heading, course, tonnage and deadweight can be poorly identifiable from a static chip; exploratory flags distinguish those tasks. No draught/ROT unit guess, identity, names, positions, flag or ship year targets. Non-vessel and ambiguous objects are excluded from ship questions.

Default labels are observed only. All three directional questions are withheld pending geometry approval. Taxonomy normalization is useful without filling missing observations. Historical optional recovered TRAIN questions were explicitly marked. The v0.20 exporter uses the existing unsplit observed-answer policy; any recorded donor links are protected at final partitioning. Do not use cross-standard translations as observed truth. Full enhancement provenance is retained locally. Annotation agreement is not independent ground truth. Target-centered crop size itself can encode geometry; report a crop-size prior baseline and avoid conflating geometry priors with visual inference.

## Loading for model experiments

    from datasets import load_dataset
    ds = load_dataset("parquet", data_files={"train": str(output / "train.parquet"),
                                            "test": str(output / "test.parquet")})

Hugging Face datasets is optional for the consumer, not required for generation. Use streaming=True for sequential access when appropriate; map-style Arrow datasets allow random access. Runtime use opensarship.vqa.runtime_example(row, dataset_root) to obtain a verified-in-root image path and model-visible prompt (context + question), and answer. Decode Patch_Uint8 using an appropriate grayscale/three-channel processor; native complex or calibrated TIFFs require explicit representation-aware transformations and band-order verification. No automatic generic normalization is claimed. Build model-specific messages, chat templates and collator at runtime. The model must receive pixels and permitted context/question only, never file names or answer/provenance fields as user input.

## Coverage and acceptance

Before generation, the preflight counts selected-image/task pairs and predicted valid records. Fresh generation verifies every selected image's bytes against the frozen input hash. Coverage tracks the physical image population, selection exclusions, number of selected images and unique observations, per-field theoretical selected-image pairs, actual samples and skip reason counts. Every selected-image task pair is accounted for: possible = created + skipped. Total physical-image task pairs are recorded separately. Every output file is read back to validate row count, unique sample IDs, exact question template, split membership and TEST evidence tier; artifact hashes are verified on reuse. The local report includes all per-field skip reasons and the actual sample-level null count for each image and collection metadata field. Optional globally all-null nested fields are omitted from both output files; required image-loading/identity fields and partially populated fields remain. A single-partition generation may have a narrower schema. Short_label_numeric is intentionally null for categorical targets. GitHub only receives allowlisted aggregate sample and per-field coverage counts, selected skip-reason counts and hashes.

The full profile additionally includes VQA. Existing research results remain private/local, with no redistribution implied. The exact counts are established by your first local full-corpus run, not guessed here.

Evaluation: report class-normalized accuracy and macro metrics, numeric MAE/RMSE and relative errors on valid targets, source-specific tasks separately, coverage/failure rates, independent observations and protected component counts. Compare image-only and image+collection context, and crop-size-only baselines. Do not treat duplicated question/image views as independent examples. Review source definitions and rights before publication.

## v0.13.1 coordinate-frame and object policy

The source papers' axial orientation definition is distinct from the 0–360 degree directed bow angle. We have not verified the sign/handedness of XML North_Direction or the mapping from geographic bearing to delivered pixels. The diagnostic in coverage.json compares heading plus/minus North_Direction to the manual bow on nominally square GRD observations. These are diagnostic residuals, not evidence of an independent georeferencing calibration. SLC requires verified projection and anisotropic sampling geometry; no automatic conversion is performed. Do not infer heading from course or vice versa. Obtain the author's ReadMe definition or independently verified control points before enabling these targets. The primary manual orientation still assumes the source-raster axis convention; standalone JPEGs remain excluded for orientation. The known non-vessel and ambiguous offshore structure cohort is excluded from all vessel questions, but the source and enhancements stay comprehensive for future open-set/negative-class studies. No destructive filtering of the golden dataset or metadata.

## v0.13.2 local image geometry candidates

See [image geometry enhancement](image_geometry.md). Run the geometry profile separately to characterize local geolocation controls and derive candidate image-relative bearings without changing the frozen split or the accepted v0.2.0 VQA records. The geometry product is explicitly candidate-only until raster mapping is reviewed.

## Classification support (v0.13.5.post3; VQA v0.4.0)

The omission Enhancement v0.3.0 no longer excludes observations for singleton classes. During VQA preflight, count exact completed class values independently for AIS and MarineTraffic broad categories and fine-grained types (all registered text classification tasks). One vote per observation with at least one selected eligible image, across the requested input partitions. Observed, same-vessel recovered, and cross-standard translated labels count equally. Missing/invalid labels do not count. Withhold only classification targets whose total support is below two; preserve original taxonomy values, provenance and all unaffected VQA tasks. Recovered questions share support with the ordinary field; existing observed-only TEST and opt-in, same-partition-donor TRAIN emission policies remain unchanged. The minimum is two observations in the selected population, not two in each partition or a guarantee of independent vessels or both-partition representation. A standalone TRAIN/TEST run computes support from only its requested partition(s); both-partition generation is recommended for the benchmark. The pooled rule uses completed TEST class availability for this fixed dataset-curation decision, not for training answers or donor recovery. `classification_support.json` records completed and actual emitted observation counts by field, class and partition; `classification_label_omissions.json` records the original completed label/provenance and null effective label with eligibility_provenance=singleton_removal. Coverage counts actual skipped image-question pairs separately. Existing input and output fingerprints are preserved; fresh omission Enhancement and split are required.

See [VQA answer provenance](vqa_answer_provenance.md) for a field-by-field source-code audit of the validated v3 product, including optional recovered tasks and scientific limitations.

## v0.13.6 completed-label policy

VQA v0.5.0 supersedes the earlier observed-only and recovered-TRAIN-only policy. See [detailed answer lineage](vqa_answer_provenance.md). Both partitions consume pre-split completed records, with separate provenance and review flags. Directional answers are explicitly provisional on shape-compatible native chips; no geographic bearing is mislabeled as an image angle. Separate recovered questions are no longer emitted. The legacy include-recovered-train flag is accepted but has no effect. Two new aspect ratio tasks are available. Existing v3 serialized inputs can be used directly; no solve required.

## v0.13.7 reporting and effective-label omissions

The [earlier architecture review](architecture_review.md) describes the v0.6.0 VQA product. See the [current storage layout](#storage-and-lineage) for the active versions. The omission ledger records excluded labels separately from the original evidence.

## Output layout (v0.14 onward)

Final products now live under `outputs/experimental_split/` and `outputs/vqa/`. The current split export includes an independent frozen membership lock. Historical products remain unchanged; rebuild explicitly from verified inputs. Product schema versions are independent of software release versions.


## Current operating instructions

Use the [current workflow](#current-workflow) above. The old partitioned VQA workflow is retired; earlier experiments describe historical releases. See [scientific policy](current_scientific_policy.md) for donor support and label eligibility. VTOR recovery candidates and debug crops are separate from this VQA product.
