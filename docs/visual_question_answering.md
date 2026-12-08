# Metadata-derived Visual Question Answering and quantitative tasks

**Status: planned.** The current ETL and supplementary vessel taxonomy provide structured evidence for training/evaluation records, but no VQA generator, question-answer corpus or trained vision-language model is included. The objective is to convert reliable source-specific metadata into reproducible instruction-response tasks for SAR understanding while respecting what the imagery can actually support.

## Scientific motivation

An image classifier predicts a label from a fixed vocabulary; a vision-language model can be queried about vessel family, type, dimensions, and other supported attributes in natural language. A single image or synchronized multi-polarization view can support several tasks, but generated paraphrases do not create independent physical observations. The goal is controlled multitask learning, not maximization of triplet count through indiscriminate templating.

## Proposed task families

| Task | Example question | Target / policy |
| --- | --- | --- |
| Coarse vessel classification | What broad AIS vessel category is associated with this SAR target? | Original historical AIS or explicitly selected completed AIS taxonomy category |
| Fine-grained classification | What type of vessel is depicted in the SAR image, according to the associated vessel annotation? | Original MT detailed/grouped type or explicitly selected completed MT view; do not infer a finer type from a broad class |
| Hierarchical classification | Which broad class and specific type best describe the target? | A consistent path within one source-specific taxonomy |
| Length estimation | Estimate the vessel's reported overall length in meters. | A clearly specified valid positive MT LOA or AIS length; distinguish manual SAR-measured length |
| Width estimation | Estimate the vessel's reported width in meters. | Valid MT width or AIS width; no fabricated manual SAR width |
| Joint dimension estimation | Estimate the vessel's length and width in meters. | Same-source eligible length/width pair; report uncertainty/source in metadata |
| Derived geometry | Estimate its length-to-width ratio. | Compute from a valid pair in the same units/definition; record formula and rounding |
| Detection-grounded VQA | How many annotated ships are visible in this image region? | Future verified detection instances and explicit annotation coverage; not a count of XML records for the entire scene |
| Sensor/context tasks | Which polarization is supplied? | Verified polarization/allowed acquisition metadata; distinguish image-only inference from metadata reading |
| Additional vessel metadata | Estimate the vessel's gross tonnage, where supported by the SAR evidence. | Exploratory only: valid source-specific metadata, evidence of predictability and calibrated uncertainty required |

Questions must identify the intended measurement definition and evidence view where ambiguity matters. These examples are proposed templates, not existing task labels. Attributes such as vessel name, MMSI/IMO, flag, year built, ownership, reported speed/heading or cargo hazard may be poorly identifiable from a single SAR crop; do not assume these are valid visual ground-truth tasks merely because XML fields exist. Separate metadata-reading/retrieval tasks (if desired) from image-based prediction, with permitted context defined explicitly. Avoid personal or operational details in public model-visible inputs unless independently justified and rights-cleared.

## Proposed label generation pipeline

1. Use validated `df_compiled`, `df_compiled_images`, `df_image_characteristics`, eligibility/selection records, and versioned independent AIS/MT labels. Join by stable observation ID; future detection and sensor metadata use explicit registered links. Keep target fields, original values, evidence status and derivations separately. Do not use an alternate measurement to fill a source-specific target without labeling that change.
2. Freeze a benchmark (see [research benchmarks](research_benchmarks.md)) before generating triplets. Every image representation, synchronized pair and question template variant inherits its observation's split and applicable protected group. For completed labels require evaluation-safe donor provenance; no inference derived from held-out labels can become a training target. Maintain an observed-only benchmark and separate imputed-label sensitivity studies. Recompute any learned crosswalk within TRAIN rather than rely on a full-corpus fit.
3. Define a versioned task registry: question template IDs, target column(s), allowed inputs, eligibility predicate, label namespace/version, expected answer type, units, rounding, metrics and evidence policy. Use deterministic generation with an explicit seed. Generate only supported task/observation/view combinations; unsupported labels are omitted or form a deliberately designed abstention task, not fabricated positive labels.
4. Select a valid native or derived image representation per task. Preserve native aspect ratio and modality; define a deterministic, recorded processor for display RGB images or paired VV/VH views. Never transform dimensions/labels using test-target-dependent crops. Numerical inputs may require a different model/processor from display inputs. Use paired images only with verified shared observation and alignment; specify image order in the question/record where meaningful.
5. Render canonical questions and bounded paraphrase sets. Keep paraphrase family and semantic target identical, audit ambiguous wording, and normalize answer units/format. Consider training-only paraphrases or distinct held-out template families for robustness evaluation; avoid task-specific answer leakage in prompts, filenames or auxiliary context. Exact raw targets and generated answer text are both retained for scoring.
6. Validate all joins, source coverage, answer types, range and unit consistency, class namespace and hierarchy paths. Audit distribution by observations, physical images, tasks, answer classes, geometry bins, evidence tiers, and split. Report exact triplet count alongside independent observation/component count; use weighting or sampling controls to avoid dominating training with many views/paraphrases of a frequent vessel type.

## Proposed data format

Store task definitions and deterministic records under `enhancements/tasks/vqa/v0.1.0/` (proposed). Sharded JSONL or Parquet is preferable to one file per question at scale. Keep a manifest of source and label versions, split lock hash, template version, preprocessing settings, rights lineage and all shard hashes. A flattened export for a vision-language trainer may contain only allowed input and answer text; the authoritative annotation record retains the complete audit evidence.

Illustrative record (fictional values, not an OpenSARShip sample):

```json
{
  "example_id": "example-vqa-001",
  "observation_id": "illustrative-observation-id",
  "image_ids": ["illustrative-image-id"],
  "split": "train",
  "task_id": "mt_length_overall_m",
  "template_id": "length_m_v1",
  "question": "Estimate the vessel's reported overall length in meters.",
  "answer": "Approximately 120 m.",
  "target": {"value": 120.0, "unit": "m", "definition": "length_overall", "source": "marinetraffic", "provenance": "observed_source"},
  "input_policy": "sar_image_only",
  "label_version": "illustrative"
}
```

Identifiers, paths, source labels, measurements, provenance and split membership are audit fields, not automatically model inputs. For an instruction-tuning export, construct `messages` with image(s) and question in the user turn, answer in the assistant turn. Model-specific chat templating/tokenization and multi-image collation belong in experiment code, not the canonical source records. The export must keep a mapping from each model example back to its authoritative record.

## Evaluation plan

- Classification: normalized vocabulary match, per-class and macro metrics, hierarchical agreement, abstention and out-of-vocabulary rates. Preserve source-specific tasks; do not score an AIS broad answer against a MarineTraffic leaf as though they were the same target.
- Quantitative: parse numeric predictions and units, distinguish invalid/abstained responses, convert only documented units, calculate MAE/RMSE/relative error on valid positive references; report coverage and failure rates alongside errors. Specify tolerance thresholds before testing, not after observing results. Estimate uncertainty where possible rather than presenting reported dimensions as certain SAR measurements.
- Joint/grounded tasks: assess both requested attributes, geometry/box validity, and cross-answer consistency; for counts, account for partial annotation coverage and truncation.
- Compare supervised classifiers/regressors, crop-size-only baselines, image-only VLM, image + permitted acquisition metadata, and multi-view VLM. Match train/test groups and preprocessing wherever possible. Report per-observation aggregate results or group-aware confidence intervals, not a nominally larger independent sample size based on duplicated questions.

## Acceptance gates

All examples have a verified image link and eligible target; all units, splits, namespaces, and provenance validate; no protected group or template-derived label leak across partitions; deterministic regeneration produces the same logical records and hashes under a fixed policy; held-out scoring code and error handling are tested independently. Review samples and class/dimension distribution before training. Release only rights-cleared source/derived fields (see [publication](dataset_publication.md)); converting restricted metadata into prose or question-answer pairs does not itself clear the underlying rights.
