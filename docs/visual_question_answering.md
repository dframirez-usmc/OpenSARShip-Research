# Metadata-derived Visual Question Answering — v0.13.0

**Status: implemented, local acceptance pending.** Sentinel-1 full product recovery and OSSDD detection boxes are deferred. This release builds metadata-derived questions for existing target-centered ship chips; no model training or download is performed.

## Workflow

    python scripts/experimental_split.py
    python scripts/create_vqa_samples.py

The first command verifies the accepted v1 Phase 10 benchmark and produces two independent observation-level Parquet files. The second builds a VQA Parquet product from those serialized inputs, without consulting the original Pandas checkpoint or other split for labels. A new named benchmark is optional:

    python scripts/experimental_split.py --split-version v2 --allow-new-split
    python scripts/create_vqa_samples.py --split-version v2

This creates a distinct benchmark directory under the active prepared ETL. Default fresh-solve budget: 100 seconds. The time bar measures elapsed wall-clock budget, not solver convergence. It completes at the actual elapsed time if the solver returns early. Existing v1 membership and completed artifacts are not overwritten. Run subsequent v2 commands without --allow-new-split. To choose another budget, use --solver-time-limit-sec before the first solve. No implicit reoptimization of a completed version. The MILP retains the same objective, component constraints and 1,212 TEST target; time-limited feasible solutions are validated before publication.

    python scripts/create_vqa_samples.py --split train
    python scripts/create_vqa_samples.py --split test
    python scripts/create_vqa_samples.py --representations Patch_Uint8 Patch_Cal
    python scripts/create_vqa_samples.py --split train --include-recovered-train

Specify --input-dir PATH to select the exact input product if more than one versioned export exists. No most-recent heuristic. The CLI and Create_VQA_Samples.ipynb call the same library functions.

## Storage and lineage

    outputs/experimental_split/v0.1.0/v1/<identity-sha256>/
        train.parquet
        test.parquet
        manifest.json
    outputs/vqa/v0.2.0/<identity-sha256>/
        train.parquet
        test.parquet
        question_registry.json
        coverage.json
        metadata_coverage.json
        manifest.json

Parquet with Zstandard compression preserves typed scalar columns and supports efficient column projection, row groups, Pandas, Arrow and Hugging Face datasets. No pickle and no duplicated image bytes. Input rows contain all Phase 10 observation columns, source taxonomy columns, full reconstruction, complete per-observation physical image catalog (compiled, characterization, geometry, channel statistics and benchmark records) and dual-view records. Nested/heterogeneous values are canonical JSON columns documented by manifest; nulls are standardized and tuples become arrays. Image paths relative to dataset/ are authoritative for opening pixels; historical absolute paths are audit only. Both partitions share a schema and can be loaded separately; a single partition file plus its manifest is sufficient for an independent split-specific VQA run. The manifest includes artifact bytes hashes, separate membership fingerprints, phase-10, source reference and enhancement manifest identities, version and generator hashes. Version directories are immutable and content-addressed by lineage/configuration; existing artifacts are verified rather than overwritten. Same logical inputs with a different serialization environment may produce a new identity. These are integrity fingerprints, not signatures.

## VQA record contract

One sample per eligible selected image and nonmissing eligible source field. Default is all usable Patch_Uint8 images in their resolved polarization, including GRD and SLC, not all duplicate representations. Other representations, including raw/calibrated multiband files, can be selected explicitly. No assumption about TIFF band order. No image resize or normalization is performed at generation.

- image: relative path, image ID, source SHA-256, representation, format, width, height, channels, native axes, shape, dtype, complex flag, layout and polarization.
- question and answer: canonical one-per-field templates; numeric answers have one decimal and spelled-out units. Short label preserves exact source string or canonical numeric text; short_label_numeric is the unrounded numeric target for evaluation. Known label display aliases and acronym expansions do not change raw labels.
- source_field, source_fields, provenance, donor_observation_ids, template_id: audit and filtering information, not prompt inputs.
- collection_metadata: product ID, satellite, acquisition mode, product type/class, ground or slant range plane, polarization, actual available incidence/elevation, pixel spacing, looks, orbit direction, sample type, frequency, bandwidth, sampling rate and times. Unverified squint angle and metric spatial resolution placeholders are omitted. Derived grazing angle, approximate ground-range spacing (SLC: native slant spacing divided by sine of incidence), native and approximate ground sampling area, and azimuth-to-range spacing ratio are recorded when valid. The local flat-surface approximation is not a measured resolution. Pixel spacing is NOT resolution. Product resolution class is not measured resolution.
- collection_context: a deterministic sentence ordered by spacecraft, mode, product type, polarization, incidence angle, native range/azimuth sampling and chip representation/file format. Missing quantities are omitted; no placeholders or invented measurements. Identifiers, coordinates, labels, filename text, crop dimensions and other answer-derived metadata are never added to model-visible text.
- sample_id, observation_id, split, input_identity_sha256: immutable mapping to the input product and question registry. One image may yield many questions; these are not independent physical observations.

The source field registry is versioned in the code and exported as question_registry.json. Observed dimensions (AIS, MarineTraffic, manual SAR), source-specific broad vessel category/specific vessel type, AIS speed, derived manual bow direction and exploratory gross tonnage/deadweight are supported. Image-relative AIS course/heading templates are registered but intentionally skipped pending verification of North_Direction sign, raster handedness and projection. Their geographic originals remain in the split inputs. The bow direction uses atan2(head_x-tail_x, tail_y-head_y) modulo 360 degrees, clockwise from raster up; not true geographic heading, and not used for standalone JPEGs whose raster frame is unverified. Velocity, absolute heading, course, tonnage and deadweight can be poorly identifiable from a static chip; exploratory flags distinguish those tasks. No draught/ROT unit guess, identity, names, positions, flag or ship year targets. Non-vessel and ambiguous objects are excluded from ship questions.

Default labels are observed only. All three directional questions are withheld pending geometry approval. Taxonomy normalization is useful without filling missing observations. Optional recovered TRAIN questions explicitly identify inferred same-vessel donor evidence, never masquerade as source-reported facts. Require all donor IDs in the same TRAIN partition. Do not use cross-standard translations or inferred TEST labels. Full enhancement provenance is retained locally. Annotation agreement is not independent ground truth. Target-centered crop size itself can encode geometry; report a crop-size prior baseline and avoid conflating geometry priors with visual inference.

## Loading for model experiments

    from datasets import load_dataset
    ds = load_dataset("parquet", data_files={"train": str(output / "train.parquet"),
                                            "test": str(output / "test.parquet")})

Hugging Face datasets is optional for the consumer, not required for generation. Use streaming=True for sequential access when appropriate; map-style Arrow datasets allow random access. Runtime use opensarship.vqa.runtime_example(row, dataset_root) to obtain a verified-in-root image path and model-visible prompt (context + question), and answer. Decode Patch_Uint8 using an appropriate grayscale/three-channel processor; native complex or calibrated TIFFs require explicit representation-aware transformations and band-order verification. No automatic generic normalization is claimed. Build model-specific messages, chat templates and collator at runtime. The model must receive pixels and permitted context/question only, never file names or answer/provenance fields as user input.

## Coverage and acceptance

Before generation, the preflight counts selected-image/task pairs and predicted valid records. Fresh generation verifies every selected image's bytes against the frozen input hash. Coverage tracks the physical image population, selection exclusions, number of selected images and unique observations, per-field theoretical selected-image pairs, actual samples and skip reason counts. Every selected-image task pair is accounted for: possible = created + skipped. Total physical-image task pairs are recorded separately. Every output file is read back to validate row count, unique sample IDs, exact question template, split membership and TEST evidence tier; artifact hashes are verified on reuse. The local report includes all per-field skip reasons and the actual sample-level null count for each image and collection metadata field. Optional globally all-null nested fields are omitted from both output files; required image-loading/identity fields and partially populated fields remain. A single-partition generation may have a narrower schema. Short_label_numeric is intentionally null for categorical targets. GitHub only receives allowlisted aggregate sample and per-field coverage counts, selected skip-reason counts and hashes.

    python tools/validate_release.py --profile split-data --split-version v1 --verify-reuse --publish
    python tools/validate_release.py --profile vqa --split-version v1 --publish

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

See [architecture and review](architecture_review.md) for the new pre-split reporting entry point and v4 split instructions. The prior v3 and VQA v0.5.0 instructions describe historical products; the new split export version is v0.4.0 and VQA version is v0.6.0. Identity-dependent labels are explicitly omitted by the upstream null ledger; general dimension review is now a report, not a VQA output.

## Output layout (v0.14 onward)

Final products now live under `outputs/experimental_split/` and `outputs/vqa/`. The split export includes the original frozen lock. Historical products remain unchanged; rebuild explicitly from verified inputs. Product schema versions are independent of software release versions.


## Unsplit VQA from Enhancements (v0.15)

    python scripts/create_vqa_samples.py --enhancement-version v1

This reads current verified Phase 7–9 and enhancement products, uses the same physical image eligibility rules as experimental splitting, and writes an intermediate input in enhancements/vqa_inputs/v1/<identity>/all.parquet. It neither invokes Phase 10 nor assigns TRAIN/TEST membership. Final outputs/vqa/v0.6.0/<identity>/all.parquet contains the complete eligible VQA population; split is explicitly "all" (not train). The manifest records input mode and enhancement version; split lock and TEST membership hashes are null. Class rarity remains a VQA-level policy. No VQA artifact is golden by default.

    python tools/validate_release.py --profile vqa-unsplit --enhancement-version v1 --publish --yes

## Current v0.16 policy

See [directional curation and review](vqa_curation.md), which supersedes historical thresholds and identity omission descriptions above.

## Current operating instructions

See [current scientific policy](current_scientific_policy.md) for verified v0.16.4 v4/v6 and next v5/v7 commands, effective directional labels and one-take recovery. Historical commands and observed-only rules above describe earlier products. Single-take static answers remain inferred and flagged. No resampled SLC training product exists yet.
