# Standardized research benchmarks

**Current protocol (v0.20): seeded randomized, group-stratified VQA benchmark.** The experimental split runs only after unsplit VQA. Use `python tools/validate_release.py --mode enhanced --seed 42 --test-fraction 0.2` or the [exact-artifact interfaces](v0.20_canonical_vtor.md).

Protect canonical observation groups, vessel candidate groups, legacy vessel split groups, exact-content links, proposed strong-identifier components, emitted image checksums and answer donor observations before any allocation. The closure uses the whole canonical roster, including omitted intermediaries. Select indivisible groups with a seeded rare-class-first pass and approximately proportional randomized fill. TRAIN always retains every emitted classification label; TEST coverage and size are best effort. There is no MILP, optimizer, metadata-quality ranking, or per-question split. Explicitly report classes that cannot occur in both partitions under these constraints. The requested default TEST share is 20% of VQA-bearing observations, not 20% of files or questions.

The output contains `train.parquet`, `test.parquet`, `assignments.parquet`, `coverage.json`, `split_lock.json` and a hashed manifest. Only the split field changes; questions, answers, sample identifiers, source evidence and image references are conserved exactly. Train/test class coverage counts observations per source field. The model does not guarantee acquisition disjointness or true vessel identity disjointness beyond available evidence.

## Verified v0.20 scientific baseline

See the [baseline dossier](v0.20.3_scientific_baseline.md) for all 17 tasks, exact fingerprints and the independent audit: 15,668 observations, 411,953 emitted rows, 8,721 protected groups, 123 field-specific classes, 117 in both partitions, zero implemented leakage violations. The six TRAIN-only classes have only one group each. All 87 products and 57 data takes are shared across partitions, so this is not an acquisition-disjoint evaluation. Use group-aware model selection inside TRAIN, report TEST support and provenance separately, and keep the seed-42 lock frozen for comparisons.

## Historical v1 benchmark (read-only comparison)

The former static benchmark selected 1,212 TEST observations via MILP; its quality score and lock evidence are retained below for interpreting prior experiments. Fresh optimization is retired. Existing frozen products are not modified by the v0.20 pipeline.

### Quality score (implemented)

| Evidence | Points |
| --- | ---: |
| Eligible AIS length and width | +2 |
| Eligible MarineTraffic length and width | +2 |
| Eligible AIS class | +1 |
| Eligible original MarineTraffic class | +1 |
| AIS/MT length agreement within 2 m | +1 |
| AIS/MT width agreement within 1 m | +1 |
| Accepted candidate identity | +1 |
| Composite high-quality metadata flag | +1 |
| Known interference | −1 |
| MarineTraffic geometry review flag | −1 |

Displayed score = clip(sum, 0, 10); legacy signed score = 2 × sum; the historical optimizer used signed score / 20. The composite flag intentionally overlaps constituent criteria, as in the original notebook. No crop-size, SAR-vs-AIS error or JPEG similarity is scored. This score prioritizes available, mutually consistent metadata, not independently verified truth. The curated TEST population may have a different distribution and be easier or harder than operational imagery. Report both curated and natural-distribution performance where possible.

### Reproducibility artifacts

Historical prepared ETL stored the `v1` lock in `benchmark/static_split_lock.json` and other versions in `benchmark_versions/<split-version>/static_split_lock.json`. The lock records parent hashes, configuration, solver status, gap, SciPy version and exact TEST observation IDs. The export includes a copy of the lock. `df_experimental_splits` records each observation's assignment. Preserve the lock and parent checkpoint evidence when resetting outputs. The v0.12.0 wrapper can import a unique historical TEST membership and revalidate every current constraint; differing historical memberships require --import-lock. A seed alone does not guarantee the same feasible solution. Use `load_benchmark(config)` for existing tables, `select_samples(tables, split=..., task=..., representation=..., polarization=...)` for task-specific rows, and `export_benchmark_parquet(config)` for optional exports. `include_unusable=True` is diagnostic only. Review `df_phase10_readiness`, `df_split_feasibility`, task manifests, class support, component overlap and exact frozen membership. Use `render_eda(config)` or the EDA notebook for figures; do not rerun the optimizer simply to make new plots.

Six single-pixel files are excluded from the research image view; the benchmark also excludes the single-pixel native observation from predictive use even though two large RGB renderings exist. Three shape-mismatch JPEGs remain valid alternate representations. Inspect additional per-task eligibility (label validity, geometry, usable views, identity evidence). Image-level availability is not equivalent to task eligibility.

## Proposed benchmark extensions

| Protocol | Question | Required leakage constraint |
| --- | --- | --- |
| Legacy static | Comparability with existing results | Current candidate-vessel/canonical/content disjoint groups |
| New source-disjoint reduced | Generalization across acquisitions | Hold out data-take/product groups with explicit boundary exclusions or reduced subset; report retention and feasibility |
| Reconstructed fixed-context | Geometry without annotation-dependent crop extents | Same group partition, fixed-window derived chips and sensor metadata controls |
| Few-shot | Label efficiency by vessel family/type | TRAIN-only nested episodes; distinct vessel/event groups, report actual class support |
| Detection / joint detection-classification | Whole-context ship localization and matched type | Overlapping-window/product/component links, OSSDD split provenance |
| Multitask VQA | Classification/geometry from controlled inputs | All questions, views, captions, paraphrases and derivatives inherit observation/group split |

Treat these as separate versioned benchmarks; do not silently replace the existing lock. Select class vocabularies from TRAIN only or declare a fixed external ontology before training; singleton/unsupported classes remain TRAIN-only or are explicitly open-set. Preserve a held-out TEST; derive validation from TRAIN by groups, and tune hyperparameters, class weights, imputation rules and radiometric normalization on TRAIN/validation only. Any new test membership should have its own manifest and objective; never pick a TEST split based on model errors.

### Label provenance and leakage controls

- Define separate target fields for original AIS, original MT, and completed views; reported family/type disagreement does not invalidate either. Never present an inferred label as independent ground truth. For imputation experiments, use only training-side evidence to learn crosswalks; prevent any donor crossing split or use of held-out labels. The v0.10 taxonomy is a descriptive dataset-wide enrichment, not by itself an evaluation-safe imputation protocol.
- Remove filenames, original coordinates, encoded JPEG length/width, XML/metadata target fields, group IDs and identity information from model-visible features unless the protocol explicitly allows them. Separate image-only, image+allowed acquisition metadata, and metadata-only baselines. Use IDs only for joins and scoring.
- Disclose source crop-size priors: native image dimensions are potentially annotation-dependent, not a neutral image property. Keep a crop-only baseline, not just deletion of geometric cues. Compare fixed-window, aspect-preserving padded/resized, and native-geometry conditions. Avoid target-dependent cropping in the independently reconstructed benchmark.
- Do not distribute different polarizations/representations of a target across partitions. For overlapping detection windows connect source-pixel overlap and known identity evidence. Audit near duplicates as well as exact content; report uncertain identity coverage.

## Evaluation and reporting

For classification report macro-F1, balanced accuracy, per-class support/recall, confusion matrices, top-k as appropriate, hierarchical consistency and unknown/abstention coverage. Report both family and leaf performance separately per source and provenance tier. For length/width report MAE, RMSE, median absolute error, relative error only for positive valid targets, and errors by size, sensor mode and label source. Preserve AIS length/width vs MarineTraffic LOA/width vs manual SAR length as distinct target definitions, not interchangeable truth. Existing train-only median, chip geometry and sensor-aware ridge baselines are implemented; they are not replicas of the source papers' contour method. For detection see [OSSDD integration](ossdd_integration.md); for VQA see [task design](visual_question_answering.md).

Use confidence intervals resampled by independent component/vessel groups (not repeated image rows), predeclared random seeds, dependency versions, model preprocessing, train/validation selection and frozen test membership. Publish support by dataset, representation, product type, polarization, class, measurement range and evidence quality. Distinguish observation-level, image-level and question-level denominators. A benchmark release should include a schema, split/eligibility manifests, allowed model inputs, label/provenance policies, metrics scripts, exact content digests and rights clearance.

## Historical experimental baseline

[Current scientific policy](current_scientific_policy.md) records verified v0.16.4 split v6: 15,669 exported observations (14,457 TRAIN / 1,212 TEST), zero required leakage violations. Full source assignment includes omitted observations; do not conflate these denominators. Default new solve budget 100 seconds. v0.16.5 changes reconstruction manifest lineage; preserve v6 and validate a new v7 split.
